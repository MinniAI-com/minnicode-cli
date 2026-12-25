"""What only a person at the keyboard may do.

A program that runs on the person's computer can start `minnicode` and send it commands through a
pipe. `/remember`, `/trust` or `/auto on` sent that way is not the person's word: what it saves is
read by every later session, or lets a command run without a question. `session_life.run_session`
sets `AutoApprove.typed_here` once, from the terminal itself (`person_types`), and two places ask:

- `session_life.handle_input`, where every typed line enters: `refusal` for a slash command. Every
  command is in `_SCRIPT_MAY` or in `_ONLY_TYPED`, and tests/safety/test_typed_here.py fails for a
  new one that is in neither.
- `engine/agent._execute_tool`: `tool_refusal` for the tools that change MinniCode on the person's
  request, and for a file tool that writes the project's notes, whatever approval mode is on and
  whatever a pipe answers to a question.

The engine behind an app's window has no terminal and never sets this: there the window is the
person's keyboard. A program that makes itself a terminal gets
through, as memory/signing.py says of one that reads the signing key: it has the person's powers.
"""

from __future__ import annotations

import os
import sys
from typing import Optional

from minni_code.core import tool_records

# Set for a command in a window of its own (tools/shell.py), whose input is a terminal: a MinniCode
# started there was started by a command, not by the person.
IN_A_WINDOW = "MINNICODE_IN_A_WINDOW"

REFUSED = (
    "Nothing was changed: {what} only counts when a person types it in MinniCode, and this came "
    "from a script or a pipe."
)
TOOL_REFUSED = (
    "Nothing was changed. This message came from a script or a pipe, not from a person at the "
    "keyboard, and only a person can ask for this change. Tell them to start minnicode and ask "
    "for it there."
)

_ANY = None  # every form of the command only reads, answers or works in this session
_HELP = ("help", "--help", "-h")
# The slash commands a script may send, with the first words that only read.
_SCRIPT_MAY = {
    "/help": _ANY,
    "/status": _ANY,
    "/diff": _ANY,
    "/run": _ANY,
    "/undo": _ANY,
    "/test": _ANY,
    "/plan": _ANY,
    "/go": _ANY,
    "/review": _ANY,
    "/clear": _ANY,
    "/compact": _ANY,
    "/cost": _ANY,
    "/usage": _ANY,
    "/topup": _ANY,
    "/star": _ANY,
    "/context": _ANY,
    "/worktree": _ANY,
    "/cd": _ANY,
    "/models": ("", "list"),
    "/model": _ANY,  # for this session; the saved choice is /settings'
    "/provider": _ANY,
    "/sessions": _ANY,
    "/resume": _ANY,
    "/continue": _ANY,
    "/skills": _ANY,
    "/agent": _ANY,  # a role only narrows, and is not saved
    "/attach": _ANY,
    "/paste": _ANY,
    "/update": _ANY,
    "/fleet": _ANY,
    "/spawn": _ANY,
    "/exit": _ANY,
    "/quit": _ANY,
    "/mcp": ("", "tools", "stop", *_HELP),
    "/plugins": ("", "browse", *_HELP),
    "/instructions": ("", "check"),
    "/auto": ("status",),
}
# These save something a later session reads or obeys, take it away, or give rights.
_ONLY_TYPED = frozenset(
    {
        "/init",
        "/remember",
        "/forget",
        "/reflect",
        "/settings",
        "/trust",
        "/approve",
        "/report",  # it is sent on the person's Send, which a pipe could answer
    }
)
# /memory shows a memory by its name, so here the words that change something are named.
_MEMORY_CHANGES = ("apply", "restore", "keep", "undo-capture", "review")
_MEMORY_BARE = ("proposed", "forgotten")  # alone they list
# The tools that change MinniCode on the person's request. save_memory is not one: with nobody at
# the keyboard it keeps the model's own note, which later sessions only count.
TOOLS = tool_records.names(lambda tool: tool.person)


def person_types() -> bool:
    """Whether this process's input is a person's keyboard: a real terminal, and not the window
    MinniCode opened for a command."""
    try:
        return sys.stdin.isatty() and not os.environ.get(IN_A_WINDOW)
    except (AttributeError, ValueError, OSError):
        return False


def _memory_reads(words: list) -> bool:
    if not words:
        return True
    if words[0] in _MEMORY_CHANGES:
        return False
    if words[0] in _MEMORY_BARE:
        return len(words) == 1
    return words[0] != "triggers" or len(words) <= 2


def refusal(auto, text: str, skill: bool = False) -> Optional[str]:
    """Why this typed line is not run, or None. `skill`: the line names one of the person's
    skills, which is an ordinary message to the model."""
    if getattr(auto, "typed_here", True) or text[:1] != "/" or skill:
        return None
    words = text.split()
    command, rest = words[0], words[1:]
    if command == "/memory":
        may = _memory_reads(rest)
    elif command in _SCRIPT_MAY:
        first = _SCRIPT_MAY[command]
        may = first is _ANY or (rest[0] if rest else "") in first
    else:
        may = command not in _ONLY_TYPED  # "Unknown command", as for a person
    return None if may else REFUSED.format(what=command)


def tool_refusal(auto, name: str, args, root: str = "", paths=()) -> Optional[str]:
    """Why the model's call is not run, or None: it changes MinniCode for later sessions, and
    nobody at the keyboard asked for it. `paths`: the files the call changes. The project's
    notes (MINNI.md in MinniCode's home) are in every later session's prompt."""
    if getattr(auto, "typed_here", True):
        return None
    if name in tool_records.CHANGES_FILES:
        from minni_code.tools import fs

        mine = any(fs.in_notes(os.path.join(root, os.path.expanduser(str(p)))) for p in paths)
        return TOOL_REFUSED if mine else None
    if name not in TOOLS:
        return None
    if name == "manage_memory" and isinstance(args, dict) and args.get("action") == "list":
        return None
    return TOOL_REFUSED
