"""What went wrong, kept on the user's machine: `logs/events.jsonl` in MinniCode's home.

One JSON line per event: the time, the version, a kind ("error" for every error shown on screen
through ui.print_error, plus "session", "update", "overflow" and "crash") and a short message.
Never a prompt, a reply, a tool's arguments, a file's contents or a key: messages go through
the crash report's key redaction, the user's profile path becomes "~", invisible characters
(zero-width, text-direction, soft hyphens, fillers) go (so a key split by one is whole again,
and redacted), a line break
becomes " | " (so a reader, and a report's own-words cut, can tell where the first line ended),
other control characters become a space, and only plain fields are kept. Nothing is sent
anywhere; `minnicode report` bundles the newest events into a file the user can read and attach
to a support request.

The log is capped at MAX_BYTES; the previous one is kept as events.1.jsonl. Writing it never
raises: a log that cannot be written must never stop the work it describes.
"""

from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path
from typing import Any

from minni_code import __version__

FILE_NAME = "events.jsonl"
ROTATED_NAME = "events.1.jsonl"
MAX_BYTES = 1_000_000
MAX_MESSAGE = 300
MAX_FIELD = 80
LINE_BREAK = " | "
_ANSI = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]|\x1b\][^\x07]*\x07?")
# Every invisible character, taken out with no space, so a key or a name split by one is whole
# again: the format characters (Unicode's Cf, as of Unicode 16, written out so every Python reads
# the same list; it holds the zero-width, text-direction and joiner ones minniai.com refuses, its
# validation._HIDDEN, and the soft hyphen), and the fillers and joiners that draw nothing.
_INVISIBLE = (
    (0x00AD, 0x00AD),
    (0x034F, 0x034F),
    (0x0600, 0x0605),
    (0x061C, 0x061C),
    (0x06DD, 0x06DD),
    (0x070F, 0x070F),
    (0x0890, 0x0891),
    (0x08E2, 0x08E2),
    (0x115F, 0x1160),
    (0x17B4, 0x17B5),
    (0x180B, 0x180F),
    (0x200B, 0x200F),
    (0x202A, 0x202E),
    (0x2060, 0x2064),
    (0x2066, 0x206F),
    (0x3164, 0x3164),
    (0xFEFF, 0xFEFF),
    (0xFFA0, 0xFFA0),
    (0xFFF9, 0xFFFB),
    (0x110BD, 0x110BD),
    (0x110CD, 0x110CD),
    (0x13430, 0x1343F),
    (0x1BCA0, 0x1BCA3),
    (0x1D173, 0x1D17A),
    (0xE0001, 0xE0001),
    (0xE0020, 0xE007F),
)
HIDDEN = re.compile("[" + "".join(f"{chr(a)}-{chr(b)}" for a, b in _INVISIBLE) + "]")
_LINE_BREAKS = re.compile(r"\s*[\r\n\N{LINE SEPARATOR}\N{PARAGRAPH SEPARATOR}]+\s*")
_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f]")


def _logs_dir() -> Path:
    from minni_code.core.config import user_home_dir

    return user_home_dir() / "logs"


def unhome(text: str) -> str:
    """The user's profile path, which names them, written as "~"."""
    home = str(Path.home())
    if home and len(home) > 3:
        text = re.sub(re.escape(home), "~", text, flags=re.IGNORECASE)
    return text


def scrub(text: str, limit: int = MAX_MESSAGE) -> str:
    """One short line with no key, no profile path and no terminal control."""
    from minni_code.core.crashreport import redact

    text = HIDDEN.sub("", _ANSI.sub("", str(text or "")))
    text = _CONTROL.sub(" ", _LINE_BREAKS.sub(LINE_BREAK, text.strip()))
    text = redact(" ".join(unhome(text).split()))
    return text[:limit]


def record(kind: str, message: str = "", **fields: Any) -> None:
    """Append one event. Only str, int, float, bool and None fields are kept."""
    try:
        event = {
            "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "v": __version__,
            "kind": scrub(kind, 24),
            "message": scrub(message),
        }
        for name, value in fields.items():
            if isinstance(value, bool) or value is None or isinstance(value, (int, float)):
                event[name] = value
            elif isinstance(value, str):
                event[name] = scrub(value, MAX_FIELD)
        folder = _logs_dir()
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / FILE_NAME
        try:
            if path.stat().st_size >= MAX_BYTES:
                os.replace(path, folder / ROTATED_NAME)
        except FileNotFoundError:
            pass
        with open(path, "a", encoding="utf-8", newline="\n") as f:
            f.write(json.dumps(event, ensure_ascii=False) + "\n")
    except Exception:  # noqa: BLE001 - see the module docstring
        pass


def recent(limit: int = 200) -> list[dict]:
    """The newest events, oldest first, across the rotated file and the current one."""
    events: list[dict] = []
    folder = _logs_dir()
    for name in (ROTATED_NAME, FILE_NAME):
        try:
            lines = (folder / name).read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        for line in lines:
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if isinstance(event, dict):
                events.append(event)
    return events[-limit:]
