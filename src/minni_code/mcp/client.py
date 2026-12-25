"""JSON-RPC 2.0 for MCP, independent of how the bytes travel.

A transport hands every message it reads to `Connection.receive` and gives the connection a
`write` callable. Requests are matched to answers by id. The server may ask things of MinniCode
too: a ping is answered, everything else (sampling, roots, elicitation) gets "method not
found", since v1 offers tools only. Notifications run on their own thread, so a handler may
send a request without waiting on the reader that delivered it."""

import json
import threading
import time
from typing import Callable, Optional

METHOD_NOT_FOUND = -32601
POLL_S = 0.1  # how often a wait looks for Esc
# A server may finish a call it is told to stop, or have finished it with the answer on its way:
# a model that reads only "did not answer" asks again, and a write happens twice.
MAY_BE_DONE = (
    ", so MinniCode told it to stop. It may still have done it: check before you call it again"
)


class McpError(Exception):
    """An MCP server failed, refused or did not answer. The message is fit to show. `code` and
    `data` are the JSON-RPC error's own, when the server answered with one."""

    def __init__(self, *args, code=None, data=None) -> None:
        super().__init__(*args)
        self.code = code
        self.data = data


def encode(message: dict) -> bytes:
    """One message as UTF-8 JSON. Text that is not valid Unicode (a lone surrogate from the
    model's JSON) is a clean refusal, never a raw exception."""
    try:
        return json.dumps(message, ensure_ascii=False).encode("utf-8")
    except UnicodeEncodeError:
        raise McpError(
            "the message holds text that is not valid Unicode (a lone surrogate), so it was "
            "not sent"
        ) from None


class _Waiter:
    def __init__(self) -> None:
        self.done = threading.Event()
        self.result: Optional[dict] = None
        self.error: Optional[str] = None
        self.code = None
        self.data = None


class Connection:
    def __init__(self, write: Callable[[dict], None], name: str) -> None:
        self._write = write
        self.name = name
        self._lock = threading.Lock()
        self._pending: dict[int, _Waiter] = {}
        self._next_id = 0
        self.closed: Optional[str] = None
        self.on_notification: Optional[Callable[[str, dict], None]] = None

    def request(
        self,
        method: str,
        params: Optional[dict] = None,
        timeout: float = 30,
        poll: Optional[Callable[[], None]] = None,
    ) -> dict:
        """Send a request and wait for its answer. `poll` is called while waiting; whatever it
        raises (Esc's interrupt.Interrupted) tells the server the request is cancelled and
        then stops the wait. So does the time limit: the server would work on otherwise."""
        waiter = _Waiter()
        with self._lock:
            if self.closed:
                raise McpError(f"MCP server {self.name}: {self.closed}")
            self._next_id += 1
            rid = self._next_id
            self._pending[rid] = waiter
        message = {"jsonrpc": "2.0", "id": rid, "method": method}
        if params is not None:
            message["params"] = params
        try:
            self._write(message)
            if not self._wait(waiter, timeout, poll, rid):
                if method != "initialize":  # the one request the protocol lets nobody cancel
                    self._cancel_soon(rid)
                late = f"MCP server {self.name} did not answer {method} within {timeout:g} s"
                raise McpError(late + (MAY_BE_DONE if method == "tools/call" else ""))
        finally:
            with self._lock:
                self._pending.pop(rid, None)
        if waiter.error is not None:
            why = f"MCP server {self.name}: {waiter.error}"
            raise McpError(why, code=waiter.code, data=waiter.data)
        return waiter.result or {}

    def _wait(self, waiter: _Waiter, timeout: float, poll, rid: int) -> bool:
        if poll is None:
            return waiter.done.wait(timeout)
        deadline = time.monotonic() + timeout
        while not waiter.done.is_set():
            left = deadline - time.monotonic()
            if left <= 0:
                return False
            try:
                poll()
            except BaseException:
                self._cancel_soon(rid)
                raise
            waiter.done.wait(min(POLL_S, left))
        return True

    def _cancel_soon(self, rid: int) -> None:
        """Fire and forget: a hung server must not hold Esc, or the turn."""
        threading.Thread(target=self._cancel, args=(rid,), daemon=True).start()

    def _cancel(self, rid: int) -> None:
        try:
            self.notify("notifications/cancelled", {"requestId": rid})
        except Exception:
            pass

    def notify(self, method: str, params: Optional[dict] = None) -> None:
        message = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            message["params"] = params
        self._write(message)

    def receive(self, message: dict) -> None:
        method = message.get("method")
        if method is None:
            self._answer(message)
        elif "id" in message:
            self._serve(message)
        elif self.on_notification is not None:
            handler = self.on_notification
            params = message.get("params") or {}
            threading.Thread(target=handler, args=(method, params), daemon=True).start()

    def close(self, reason: str) -> None:
        """The other end is gone: every waiting request fails with `reason`."""
        with self._lock:
            if self.closed:
                return
            self.closed = reason
            pending = list(self._pending.values())
        for waiter in pending:
            waiter.error = reason
            waiter.done.set()

    def _answer(self, message: dict) -> None:
        with self._lock:
            waiter = self._pending.get(message.get("id"))
        if waiter is None:
            return  # an answer nobody waits for any more (it timed out)
        error = message.get("error")
        if error is not None:
            said = error if isinstance(error, dict) else {}
            waiter.code, waiter.data = said.get("code"), said.get("data")
            waiter.error = str(said.get("message") or error)
        else:
            result = message.get("result")
            waiter.result = result if isinstance(result, dict) else {}
        waiter.done.set()

    def _serve(self, message: dict) -> None:
        if message.get("method") == "ping":
            reply = {"jsonrpc": "2.0", "id": message["id"], "result": {}}
        else:
            reply = {
                "jsonrpc": "2.0",
                "id": message["id"],
                "error": {"code": METHOD_NOT_FOUND, "message": "MinniCode offers tools only"},
            }
        try:
            self._write(reply)
        except McpError:
            pass
