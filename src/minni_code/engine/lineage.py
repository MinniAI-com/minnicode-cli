"""The session's lineage for the side panel's Summary (gaps.md row 6): the last commit and each
agent that worked in this session with how long it worked.

`minnicode serve` records it from the turn loop's typed events (core/events.py): each turn's
seconds go to the main agent, and each delegate_task call is one helper run, on the session's
model. It is kept per session id and written into the saved session file (sessions.save, key
`lineage`), so a chat opened again shows the same agents and times. Nothing here ever reaches the
model's messages: the system prompt stays byte-identical.

Names, models and seconds only: never a task, a prompt or a result."""

from __future__ import annotations

import math
import threading
import time
from typing import Optional

MAX_HELPERS = 50  # helper runs kept per session; the oldest go first
MAX_SUBJECT_CHARS = 200
HELPER_NAME = "Helper"
_HELPER_TOOL = "delegate_task"

_LOCK = threading.Lock()
_BY_SESSION: dict[str, dict] = {}


def _blank() -> dict:
    return {"main_seconds": 0.0, "helpers": []}


def _entry(session_id: str) -> dict:
    return _BY_SESSION.setdefault(str(session_id), _blank())


def _seconds(value) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return 0.0
    return number if math.isfinite(number) and number > 0 else 0.0


def seed(session_id: str, saved) -> None:
    """What a saved session file held (its `lineage`), unless this process already keeps one
    for that id. A file without it, or with a broken one (any shape), gives nothing, and this
    never raises: it runs inside sessions.load, which lists and resumes chats."""
    if not session_id or not isinstance(saved, dict):
        return
    raw = saved.get("helpers")
    helpers = []
    for item in raw if isinstance(raw, list) else []:
        if not isinstance(item, dict):
            continue
        helpers.append(
            {
                "name": str(item.get("name") or HELPER_NAME)[:60],
                "model": str(item.get("model") or "")[:200],
                "seconds": _seconds(item.get("seconds")),
                "running": False,  # a saved run is over: the process that ran it has gone
            }
        )
    with _LOCK:
        if str(session_id) in _BY_SESSION:
            return
        _BY_SESSION[str(session_id)] = {
            "main_seconds": _seconds(saved.get("main_seconds")),
            "helpers": helpers[-MAX_HELPERS:],
        }


def saved(session_id: str) -> Optional[dict]:
    """The `lineage` a save writes for this session, or None when nothing was recorded."""
    with _LOCK:
        entry = _BY_SESSION.get(str(session_id))
        if not entry or (not entry["main_seconds"] and not entry["helpers"]):
            return None
        return {
            "main_seconds": round(entry["main_seconds"], 3),
            "helpers": [
                {"name": h["name"], "model": h["model"], "seconds": round(h["seconds"], 3)}
                for h in entry["helpers"]
            ],
        }


def turn_ended(session_id: str, seconds) -> None:
    with _LOCK:
        _entry(session_id)["main_seconds"] += _seconds(seconds)


def helper_started(session_id: str, call_id: str, model: str) -> None:
    with _LOCK:
        helpers = _entry(session_id)["helpers"]
        helpers.append(
            {
                "name": HELPER_NAME,
                "model": str(model or "")[:200],
                "seconds": 0.0,
                "running": True,
                "call_id": str(call_id or ""),
                "started": time.monotonic(),
            }
        )
        del helpers[:-MAX_HELPERS]


def helper_finished(session_id: str, call_id: str, seconds) -> None:
    with _LOCK:
        helpers = _entry(session_id)["helpers"]
        for helper in reversed(helpers):
            if helper.get("running") and helper.get("call_id") == str(call_id or ""):
                helper["running"] = False
                helper["seconds"] = _seconds(seconds)
                helper.pop("started", None)
                return


def is_helper(name: str) -> bool:
    return name == _HELPER_TOOL


def agents(session_id: str, model: str, running: bool, now: Optional[float] = None) -> list:
    """The `lineage` message's agents: the main agent first, then each helper run in order.
    seconds are whole seconds; a running helper counts up to now."""
    now = time.monotonic() if now is None else now
    with _LOCK:
        entry = _BY_SESSION.get(str(session_id)) or _blank()
        rows = [
            {
                "name": "MinniCode",
                "model": str(model or ""),
                "kind": "main",
                "seconds": int(entry["main_seconds"]),
                "running": bool(running),
            }
        ]
        for helper in entry["helpers"]:
            live = bool(helper.get("running"))
            seconds = now - helper.get("started", now) if live else helper["seconds"]
            rows.append(
                {
                    "name": helper["name"],
                    "model": helper["model"],
                    "kind": "helper",
                    "seconds": int(max(0.0, seconds)),
                    "running": live,
                }
            )
    return rows


def last_commit(root: str) -> Optional[dict]:
    """The commit checked out here as {"hash": short, "subject": its first line}, or None when
    the folder is not a git repository, has no commit yet, or git cannot be asked. Read with
    the repo's safe git runner (hooks off); never raises."""
    from minni_code.tools import git

    try:
        done = git._run_git(
            root, ["log", "-1", "--no-show-signature", "--format=%h%x00%s"], timeout=10
        )
    except Exception:  # noqa: BLE001 - the summary never breaks a session
        return None
    if done.returncode != 0:
        return None
    text = (done.stdout or "").strip("\r\n")
    if "\x00" not in text:
        return None
    short, subject = text.split("\x00", 1)
    short = short.strip()
    if not short:
        return None
    subject = subject.splitlines()[0].strip() if subject.strip() else ""
    return {"hash": short[:40], "subject": subject[:MAX_SUBJECT_CHARS]}
