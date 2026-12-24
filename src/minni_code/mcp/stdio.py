"""A stdio MCP server: a program MinniCode starts, speaking newline-delimited JSON-RPC on its
stdin and stdout.

No shell is involved: the command is resolved with `shutil.which` (so `npx` finds `npx.cmd` on
Windows) and started from an argument list. A line on stdout that is not JSON-RPC (a server
that logs to stdout) is written to the server's log and skipped, never a failure. stderr goes to
the same log, through the key redaction, never into the conversation."""

import json
import queue
import subprocess
import sys
import threading
from pathlib import Path
from typing import Callable, Optional

from minni_code.core.crashreport import redact
from minni_code.mcp.client import Connection, McpError, encode
from minni_code.tools.shell import _kill_tree, own_group

LOG_LIMIT_BYTES = 1_000_000


class Log:
    """`logs/mcp-<server>.log` in MinniCode's home: appended, redacted, rotated at 1 MB to
    one `.1` copy."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._lock = threading.Lock()
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            if path.stat().st_size > LOG_LIMIT_BYTES:
                path.replace(path.with_name(path.name + ".1"))
        except OSError:
            pass

    def write(self, line: str) -> None:
        text = redact(line.rstrip("\r\n")) + "\n"
        with self._lock:
            try:
                with open(self.path, "a", encoding="utf-8", newline="\n") as f:
                    f.write(text)
            except OSError:
                pass


class StdioTransport:
    def __init__(
        self,
        argv: list[str],
        env: dict,
        cwd: str,
        name: str,
        log: Log,
        on_exit: Callable[[str], None],
    ) -> None:
        self.log = log
        self._on_exit = on_exit
        # Only the writer thread touches stdin: a server that stops reading blocks it, never
        # a request's timeout or Esc, nor the reader's ping reply.
        self._outbox: queue.SimpleQueue = queue.SimpleQueue()
        self._write_failed = False
        self._stopping = False
        popen_kwargs = {}
        if sys.platform == "win32":
            popen_kwargs["creationflags"] = (
                subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW
            )
        else:
            popen_kwargs["start_new_session"] = True
        try:
            self.proc = subprocess.Popen(
                argv,
                cwd=cwd,
                env=env,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                **popen_kwargs,
            )
        except OSError as e:
            raise McpError(f"MCP server {name} could not start: {e}") from e
        own_group(self.proc)
        self.connection = Connection(self._send, name)
        threading.Thread(target=self._write_stdin, daemon=True).start()
        threading.Thread(target=self._read_stdout, daemon=True).start()
        threading.Thread(target=self._read_stderr, daemon=True).start()

    def _send(self, message: dict) -> None:
        try:
            data = encode(message) + b"\n"
        except McpError as e:
            raise McpError(f"MCP server {self.connection.name}: {e}") from None
        if self._stopping or self._write_failed or self.proc.poll() is not None:
            raise McpError(f"MCP server {self.connection.name} is not running")
        self._outbox.put(data)

    def _write_stdin(self) -> None:
        while True:
            data = self._outbox.get()
            if data is None:
                break
            try:
                self.proc.stdin.write(data)
                self.proc.stdin.flush()
            except (OSError, ValueError):
                self._write_failed = True
                break
        try:
            self.proc.stdin.close()
        except (OSError, ValueError):
            pass

    def _read_stdout(self) -> None:
        for raw in self.proc.stdout:
            line = raw.decode("utf-8", errors="replace").strip()
            if not line:
                continue
            try:
                message = json.loads(line)
            except ValueError:
                message = None
            if isinstance(message, dict) and message.get("jsonrpc") == "2.0":
                self.connection.receive(message)
            else:
                self.log.write(f"stdout: {line}")
        try:
            code: Optional[int] = self.proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            code = None
        reason = "stopped" if self._stopping else f"the server exited (code {code})"
        self.connection.close(reason)
        if not self._stopping:
            self._on_exit(reason)

    def _read_stderr(self) -> None:
        for raw in self.proc.stderr:
            self.log.write(raw.decode("utf-8", errors="replace"))

    def stop(self) -> None:
        self._stopping = True
        self._outbox.put(None)  # the writer closes stdin once it is free
        _kill_tree(self.proc)
        try:
            self.proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            pass
        self.connection.close("stopped")
