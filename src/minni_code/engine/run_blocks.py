"""The commands in a reply that the person can run with /run.

Desktop draws a Run button on such a block. The
terminal cannot draw a button, so it prints a line under the reply naming /run, and /run runs
the command. The rules for which block counts are the same in both: one line, in a shell
language this computer runs, not too long, and no character the person cannot see. Nothing
here runs anything: `commands_in` only reads text. The model never runs a command this way;
only the person's /run does.
"""

from __future__ import annotations

import os
import re
import unicodedata
from dataclasses import dataclass
from typing import Optional

MAX_RUN_CHARS = 2000  # a longer command is read in an editor, not run from a hint
MAX_HINTS = 3  # the lines printed under a reply; /run <n> still reaches the others

POWERSHELL = "powershell"
POSIX = "posix"
CMD = "cmd"

_KINDS = {
    "powershell": POWERSHELL,
    "pwsh": POWERSHELL,
    "ps1": POWERSHELL,
    "ps": POWERSHELL,
    "bash": POSIX,
    "sh": POSIX,
    "shell": POSIX,
    "zsh": POSIX,
    "console": POSIX,
    "cmd": CMD,
    "bat": CMD,
    "batch": CMD,
}

# A fenced block as a model writes one: the fence at the start of a line (up to three spaces
# in), a language word, the body, the same fence closing it.
_FENCE = re.compile(
    r"^[ ]{0,3}(?P<fence>`{3,}|~{3,})[ \t]*(?P<lang>[\w+#.-]*)[^\n]*\n"
    r"(?P<body>.*?)"
    r"^[ ]{0,3}(?P=fence)[ \t]*$",
    re.DOTALL | re.MULTILINE,
)

# The replies MinniCode writes itself are not the model's reply (session_life._shell_escape and the
# memory loader's acknowledgements).
_SCRIPTED = ("Noted.",)


@dataclass(frozen=True)
class Command:
    line: str
    kind: str  # POWERSHELL, POSIX or CMD


def kinds_here(windows: Optional[bool] = None) -> tuple:
    """The kinds of command this computer's terminal can run: PowerShell and Command Prompt
    on Windows, the Unix shell elsewhere."""
    windows = (os.name == "nt") if windows is None else windows
    return (POWERSHELL, CMD) if windows else (POSIX,)


def _hidden(line: str) -> bool:
    """A control character would press a key the reply does not show; a format character
    (zero width, a right-to-left mark) or a line separator makes the line read differently
    from what would run."""
    return any(unicodedata.category(ch) in ("Cc", "Cf", "Zl", "Zp") for ch in line)


def runnable_line(code: str, language: str, windows: Optional[bool] = None) -> Optional[Command]:
    """The command a block holds, or None: not a shell language this computer runs, more than
    one line, empty, too long, or a character the person cannot see."""
    kind = _KINDS.get((language or "").lower())
    if kind is None or kind not in kinds_here(windows):
        return None
    line = code.strip("\r\n")
    if not line.strip() or "\n" in line or "\r" in line:
        return None
    if len(line) > MAX_RUN_CHARS or _hidden(line):
        return None
    return Command(line, kind)


def commands_in(text: str, windows: Optional[bool] = None) -> list:
    """The runnable commands in a reply, in the order they appear."""
    found = []
    for block in _FENCE.finditer(text or ""):
        command = runnable_line(block.group("body"), block.group("lang"), windows)
        if command is not None:
            found.append(command)
    return found


def last_reply(messages: list) -> str:
    """The text of the model's latest reply: the last assistant message with words of its own."""
    for message in reversed(messages or []):
        if message.get("role") != "assistant":
            continue
        content = message.get("content")
        if isinstance(content, str) and content.strip() and content.strip() not in _SCRIPTED:
            return content
    return ""


def hint_lines(commands: list, width: int = 80) -> list:
    """The lines under a reply that name /run: one per command, each cut to fit `width` with
    an ellipsis, so none wraps (the reply above shows each command whole)."""
    lines = []
    for number, command in enumerate(commands[:MAX_HINTS], start=1):
        lead = ("/run" if number == 1 else f"/run {number}") + " runs: "
        room = max(10, width - len(lead))
        shown = command.line if len(command.line) <= room else command.line[: room - 1] + "…"
        lines.append(lead + shown)
    more = len(commands) - MAX_HINTS
    if more > 0:
        lines.append(f"/run {MAX_HINTS + 1} to /run {len(commands)} run the others")
    return lines


def pick(commands: list, arg: str) -> tuple:
    """(command, None) for `/run` or `/run <n>`, or (None, why not)."""
    if not commands:
        return None, (
            "The last reply has no one-line command to run. /run runs a single line from a "
            "shell block; copy anything longer into your own terminal."
        )
    text = (arg or "").strip()
    if not text:
        return commands[0], None
    if not text.isdigit() or not 1 <= int(text) <= len(commands):
        many = "1" if len(commands) == 1 else f"1 to {len(commands)}"
        return None, f"usage: /run [number]. The last reply has {many}."
    return commands[int(text) - 1], None
