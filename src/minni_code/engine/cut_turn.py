"""A turn that was ended from outside: the window closed, the program was killed, the power went.

The session file is written when the request is sent, at each step, when the model's reply is in
and after each call (session_life._step_saver), with the step it was at and when the request was
sent. Reopening one that never got its last save (`mend`) gives every call of the open step an
answer, so the next request is valid, and says to the person and to the model which step was cut
and which files changed on disk since the request, with git or without.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from typing import Optional

from minni_code.core import toolresult
from minni_code.engine.history import one_name
from minni_code.memory import project_facts
from minni_code.tools import one_look
from minni_code.tools.fs import NOISE_DIRS

# What the session file holds beside `interrupted_at_step`.
SINCE = "interrupted_since"  # when the request was sent
WAITING = "interrupted_waiting"  # typed while it worked, and not taken yet

# Folders that tools fill. `build` and `dist` can hold the person's work.
_FILLED_BY_TOOLS = NOISE_DIRS - {"build", "dist"}
_OF_THE_SYSTEM = frozenset({".DS_Store", "Thumbs.db"})
_MAX_FOUND = 2000
SHOWN = 8  # files named on the screen
_TOLD = 40  # and to the model

NOT_KNOWN = (
    "MinniCode was closed before this call came back, so what it did is not known: all of it, a "
    "part or nothing. Look before you do it again."
)
NOT_STARTED = "Not done: MinniCode was closed before this call started."


@dataclass
class Cut:
    """What a reopened session says about the turn that was cut."""

    step: int
    call: str = ""  # the call that was open, as the screen names it
    request: str = ""  # what the person had asked for
    looked: bool = False  # the folder could be compared with the time of the request
    files: list = field(default_factory=list)  # changed since, newest first
    more: bool = False  # not every file was looked at

    def named(self, most: int, quoted: bool = False) -> str:
        names = [one_name(name) for name in self.files[:most]]
        if quoted:  # to the model a name is a name, never a sentence of the note
            names = ['"' + name.replace('"', "'") + '"' for name in names]
        left = len(self.files) - most
        return ", ".join(names) + (f" and {left} more" if left > 0 else "")

    def for_model(self) -> str:
        from minni_code.engine import agent

        during = f"step {self.step}" + (f", while {self.call} ran" if self.call else "")
        parts = [
            f"{agent.FAILED_START}MinniCode was closed during {during}. "
            "The steps above were kept, anything after them was not."
        ]
        if self.files:
            parts.append(
                f"Changed on disk since that request was sent: {self.named(_TOLD, True)}. Read "
                "what is there before you say what is done or do a step again."
            )
        elif self.looked and not self.more:
            parts.append("No file in this folder changed since that request was sent.")
        if self.more:
            parts.append("The folder is too large to look through, so files may be missing here.")
        return " ".join(parts) + ")"

    def for_person(self) -> tuple[str, list]:
        """(the line that says so, the lines under it)."""
        during = f"step {self.step}" + (f", while {self.call} ran" if self.call else "")
        under = [f'Your request: "{self.request}"'] if self.request else []
        if self.files:
            under.append(f"Changed on disk since you sent it: {self.named(SHOWN)}")
        elif self.looked and not self.more:
            under.append("No file in this folder changed since you sent it.")
        if self.more:
            under.append("The folder is too large to look through, so there may be more.")
        under.append("Everything up to there is kept, and the model knows it. Type continue.")
        return f"MinniCode was closed in the middle of your last request, at {during}.", under


def waiting(saved: Optional[dict]) -> list:
    """What the person typed while the cut turn worked and it never took, in their own words: it
    goes back where they type, and is never sent by itself."""
    from minni_code.engine import transcript

    texts = (transcript.user_text(str(text)) for text in (saved or {}).get(WAITING) or [])
    return [text for text in texts if text]


def _changed_since(root: str, since: float) -> tuple[list, bool]:
    """(the files in the folder written or moved here since then, newest first; whether some were
    not looked at). A deleted file cannot be seen."""
    found, more = [], False
    since -= 0.05  # a disk's clock runs a little behind
    try:
        for here, dirs, files in one_look.walk(root):
            dirs[:] = [d for d in dirs if d not in _FILLED_BY_TOOLS]
            for name in files:
                if name in _OF_THE_SYSTEM:
                    continue
                path = os.path.join(here, name)
                try:
                    st = os.lstat(path)
                except OSError:
                    continue
                touched = max(st.st_mtime, st.st_ctime)
                if touched >= since:
                    found.append((touched, os.path.relpath(path, root).replace(os.sep, "/")))
            if len(found) > _MAX_FOUND:
                raise one_look.TooMany
    except one_look.TooMany:
        more = True
    return [name for _, name in sorted(found, reverse=True)], more


def _request(messages: list) -> str:
    """The person's own words of the request that was cut, on one line."""
    from minni_code.engine import transcript

    titles = (
        transcript.user_title(m.get("content"), 200)
        for m in reversed(messages)
        if m.get("role") == "user"
    )
    return next((title for title in titles if title), "")


def _open_calls(messages: list) -> list:
    """The calls of the newest round that have no result yet, in their order."""
    answered = set()
    for message in reversed(messages):
        if message.get("role") == "tool":
            answered.add(message.get("tool_call_id"))
        elif message.get("role") == "assistant":
            return [c for c in message.get("tool_calls") or [] if c.get("id") not in answered]
    return []


def _label(call: dict) -> str:
    from minni_code.cli import ui

    asked = call.get("function") or {}
    try:
        args = json.loads(asked.get("arguments") or "{}")
    except (TypeError, ValueError):
        args = {}
    label = " ".join(ui.tool_label(str(asked.get("name") or ""), args).split())
    return label if len(label) <= 120 else label[:117] + "..."


def _answered(messages: list) -> bool:
    """The reply to the person was in, and only a question of MinniCode's own was open."""
    from minni_code.engine import nudges

    last = messages[-1] if messages else {}
    if last.get("role") == "user" and str(last.get("content") or "").startswith(
        (nudges.UNVERIFIED_NUDGE[:40], project_facts.NUDGE[:40])
    ):
        messages.pop()
        last = messages[-1] if messages else {}
    return last.get("role") == "assistant" and not last.get("tool_calls")


def mend(messages: list, saved: dict, root: str) -> Optional[Cut]:
    """Close what a cut turn left open in `messages`, and what to say about it. None when the
    saved session was not cut, or its answer was already there."""
    try:
        step = int(saved.get("interrupted_at_step") or 0)
    except (TypeError, ValueError):
        step = 0
    if step < 1 or _answered(messages):
        return None
    open_calls = _open_calls(messages)
    for n, call in enumerate(open_calls):
        said = toolresult.Failure(NOT_STARTED if n else NOT_KNOWN)
        messages.append(toolresult.message(call.get("id"), said))
    since = saved.get(SINCE)
    looked = isinstance(since, (int, float)) and since > 0
    files, more = _changed_since(root, since) if looked else ([], False)
    cut = Cut(
        step,
        _label(open_calls[0]) if open_calls else "",
        _request(messages),
        looked,
        files,
        more,
    )
    messages.append({"role": "assistant", "content": cut.for_model(), "tool_calls": None})
    return cut
