"""The user's own scripts on session events.

`<home>/hooks.json`, the user's only (a repository's hooks are not read: they would need a trust
approval first, which MinniCode does not have yet):

    {"hooks": [
      {"on": "after_edit", "match": "*.py", "run": "ruff format {path}", "timeout_s": 10},
      {"on": "before_tool", "tool": "run_shell", "match": "git push*", "run": "check.cmd"},
      {"on": "session_start", "run": "git fetch"},
      {"on": "finish", "run": "echo done"}
    ]}

A hook runs in the working root through the same gate as run_shell (shell.check_command: the
refused folders and files), with the scrubbed environment (shell.child_env), in the system's
shell, for at most `timeout_s` seconds (default 10, at most 60). `before_tool` refuses the call
when the hook exits non-zero or times out, with its last line; the other events show one line
and the session carries on. The target (the edited file for after_edit, the call's command or
path for before_tool) is always in the MINNI_HOOK_TARGET variable; `{path}` puts it in the
command line, quoted, only when it holds plain path characters, and the hook is refused
otherwise (the target comes from the model's call).
"""

from __future__ import annotations

import fnmatch
import json
import os
import re
import subprocess
from dataclasses import dataclass
from typing import Optional

FILE_NAME = "hooks.json"
EVENTS = ("session_start", "before_tool", "after_edit", "finish")
DEFAULT_TIMEOUT_S = 10
MAX_TIMEOUT_S = 60
MAX_HOOKS = 20


@dataclass
class Hook:
    on: str
    run: str
    match: str = ""
    tool: str = ""
    timeout_s: int = DEFAULT_TIMEOUT_S


def path() -> str:
    from minni_code.core.config import user_home_dir

    return str(user_home_dir() / FILE_NAME)


def load() -> tuple[list, list]:
    """(hooks, problems). A missing file is no hooks."""
    where = path()
    try:
        if os.path.islink(where):
            return [], [f"{FILE_NAME}: skipped, a link"]
        with open(where, encoding="utf-8") as f:
            data = json.load(f)
    except FileNotFoundError:
        return [], []
    except (OSError, ValueError) as e:
        return [], [f"{FILE_NAME}: skipped, {e}"]
    items = data.get("hooks") if isinstance(data, dict) else None
    if not isinstance(items, list):
        return [], [f'{FILE_NAME}: skipped, it needs {{"hooks": [...]}}']
    hooks, problems = [], []
    for n, item in enumerate(items[:MAX_HOOKS], 1):
        if not isinstance(item, dict):
            problems.append(f"{FILE_NAME} hook {n}: skipped, not an object")
            continue
        on, run = str(item.get("on") or ""), str(item.get("run") or "").strip()
        if on not in EVENTS or not run or "\n" in run:
            problems.append(
                f"{FILE_NAME} hook {n}: skipped, 'on' is one of {', '.join(EVENTS)} and 'run' "
                "is one command line"
            )
            continue
        try:
            timeout = max(1, min(int(item.get("timeout_s") or DEFAULT_TIMEOUT_S), MAX_TIMEOUT_S))
        except (TypeError, ValueError):
            timeout = DEFAULT_TIMEOUT_S
        hooks.append(
            Hook(on, run, str(item.get("match") or ""), str(item.get("tool") or ""), timeout)
        )
    return hooks, problems


TARGET_ENV = "MINNI_HOOK_TARGET"
# A target put into the command line itself: only plain path characters, so nothing in it is
# read by the shell (a target comes from the model's call: a path, or a whole command). Any
# other target reaches the hook only as MINNI_HOOK_TARGET.
_PLAIN = re.compile(r"^[A-Za-z0-9 ._/:+,=@~-]{1,400}$")


def _quote(value: str) -> str:
    return '"' + value + '"'


@dataclass
class Ran:
    hook: Hook
    code: Optional[int]  # None: it did not run (refused, timed out)
    last: str  # its last line of output, or why it did not run


def _run(root: str, hook: Hook, target: str = "") -> Ran:
    from minni_code.tools.fs import ToolError
    from minni_code.tools.shell import check_command, child_env

    command = hook.run
    if "{path}" in command:
        if target and not _PLAIN.match(target):
            return Ran(
                hook,
                None,
                f"refused: the target has characters a shell reads; use %{TARGET_ENV}% or "
                f"${TARGET_ENV} in the hook instead of {{path}}",
            )
        command = command.replace("{path}", _quote(target))
    try:
        check_command(root, command)
    except ToolError as e:
        return Ran(hook, None, f"refused: {e}")
    env = child_env()
    env[TARGET_ENV] = target
    try:
        done = subprocess.run(
            command,
            shell=True,
            cwd=root,
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=hook.timeout_s,
            stdin=subprocess.DEVNULL,
        )
    except subprocess.TimeoutExpired:
        return Ran(hook, None, f"stopped after {hook.timeout_s} s")
    except OSError as e:
        return Ran(hook, None, f"did not start: {e}")
    lines = [ln for ln in (done.stdout + "\n" + done.stderr).splitlines() if ln.strip()]
    return Ran(hook, done.returncode, lines[-1][:200] if lines else "")


def run_event(root: str, event: str, tool: str = "", target: str = "") -> list:
    """Run every hook for this event whose tool and match fit; [Ran]."""
    hooks, _ = load()
    out = []
    for hook in hooks:
        if hook.on != event or (hook.tool and hook.tool != tool):
            continue
        if hook.match and not fnmatch.fnmatchcase(target.lower(), hook.match.lower()):
            continue
        out.append(_run(root, hook, target))
    return out


def before_tool(root: str, name: str, target: str) -> Optional[str]:
    """Why a before_tool hook refuses this call, or None."""
    for ran in run_event(root, "before_tool", name, target):
        if ran.code != 0:
            why = ran.last or f"exit code {ran.code}"
            return f"refused by your hook '{ran.hook.run}': {why}"
    return None


def line(ran: Ran) -> str:
    status = "ok" if ran.code == 0 else (f"exit {ran.code}" if ran.code is not None else "")
    said = f": {ran.last}" if ran.last else ""
    return f"(hook {ran.hook.on}: {ran.hook.run} {status}{said})".replace("  ", " ")
