"""Override levels for the identity block.

The identity block (interface P2) is four fixed sub-blocks: the identity sentence with HARD
BOUNDARY, WHAT YOU KNOW, WHAT YOU DO NOT KNOW and TONE. A user writes `identity.md` with any of
these headings, one per line as `# NAME`:

    # IDENTITY          the opening sentence (P2's first sub-block, before HARD BOUNDARY)
    # WHAT YOU KNOW +   a heading ending in `+` adds to MinniCode's text instead of replacing it
    # TONE

HARD BOUNDARY only takes `+`: it says what the code enforces, and replacing it would leave the
model looking for ways round a refusal that still happens. Any other heading is refused with a
line in /instructions, so P2 stays four sub-blocks (no others).

Levels, applied in order: MinniCode's own text, then the user's (`<home>/memory/identity.md`),
then the model's profile (custom/profiles.py), then the project's (`identity.md` in the
project's notes folder in MinniCode's home; the terminal only, never a file in the
repository). A replace drops everything below it for that slot; an add stacks. The result is
worked out once and pinned until the next session or /clear (`unpin`), so the system prompt
stays byte-identical through a session.
With no file at either level the prompt is MinniCode's own, byte for byte.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Optional

INSTRUCTIONS_START = "<!-- minnimemory:instructions -->"
INSTRUCTIONS_END = "<!-- /minnimemory:instructions -->"
FILE_NAME = "identity.md"
CAP_CHARS = 4_000  # the user memory cap (memory/project.py MAX_USER_MEMORY_CHARS)
IDENTITY = "IDENTITY"
HARD_BOUNDARY = "HARD BOUNDARY"
SLOTS = (IDENTITY, HARD_BOUNDARY, "WHAT YOU KNOW", "WHAT YOU DO NOT KNOW", "TONE")
ADD_ONLY = (HARD_BOUNDARY,)
LEVELS = ("built-in", "user", "profile", "project")
_SKIP = "\0skip"  # under a refused heading: its lines are dropped


@dataclass
class Piece:
    """One slot's text from one level."""

    slot: str
    level: str
    path: str
    add: bool  # True: added to the text below it; False: replaces it
    text: str


@dataclass
class Resolved:
    text: str  # the whole always-loaded file, markers stripped
    pieces: list = field(default_factory=list)  # the Pieces in force, every slot
    problems: list = field(default_factory=list)  # (path, problem) for a line or file skipped
    files: list = field(default_factory=list)  # (level, path) of every file read
    profile: str = ""  # the model profile in force (custom/profiles.py), or ""
    discipline: str = "full"  # the discipline profile (custom/changes.py), interface P3

    @property
    def customized(self) -> bool:
        return any(p.level != "built-in" for p in self.pieces)


_PINNED: dict = {}


def unpin() -> None:
    """Forget the pinned result: the next system prompt reads the files again."""
    from minni_code.custom import roles

    _PINNED.clear()
    roles.reset()


def user_file() -> str:
    from minni_code.memory.memorydir import user_memory_dir

    return str(user_memory_dir() / FILE_NAME)


def project_file(cfg) -> Optional[str]:
    """The project's identity.md, only in the terminal's notes folder in MinniCode's home."""
    notes = getattr(cfg, "memory_root", "") if cfg is not None else ""
    return os.path.join(notes, FILE_NAME) if notes else None


def split_builtin(raw: str) -> tuple[dict, str]:
    """({slot: text}, the rest from the discipline block on) of MinniCode's AlwaysOnMemory.md."""
    cut = raw.index(INSTRUCTIONS_START)
    head, rest = raw[:cut], raw[cut:]
    slots, current, lines = {}, IDENTITY, []
    for line in head.splitlines():
        if line.strip() in SLOTS and line.strip() != IDENTITY:
            slots[current] = "\n".join(lines).strip()
            current, lines = line.strip(), []
        else:
            lines.append(line)
    slots[current] = "\n".join(lines).strip()
    return slots, rest


def parse(text: str, path: str) -> tuple[list, list]:
    """(Pieces, problems) from one identity.md. Text before the first heading is skipped."""
    pieces, problems = [], []
    current, add, lines = None, False, []

    def close():
        if current == _SKIP:
            return
        if current is None:
            if "\n".join(lines).strip():
                problems.append((path, "text before the first heading was skipped"))
            return
        body = "\n".join(lines).strip()
        if body:
            pieces.append(Piece(current, "", path, add, body))

    for line in text.replace("\r\n", "\n").lstrip("﻿").split("\n"):
        stripped = line.strip()
        if stripped.startswith("#") and not stripped.startswith("#!"):
            close()
            name = stripped.lstrip("#").strip()
            add = name.endswith("+")
            name = name.rstrip("+").strip().upper()
            lines = []
            if name not in SLOTS:
                problems.append(
                    (path, f"'{name}' is not an identity heading; use {', '.join(SLOTS)}")
                )
                current = _SKIP
                continue
            if name in ADD_ONLY and not add:
                problems.append((path, f"{name} can only be added to: write '# {name} +'"))
                current = _SKIP
                continue
            current = name
            continue
        if current is None and not lines and not stripped:
            continue
        lines.append(line)
    close()
    return pieces, problems


def _read(path: str) -> tuple[Optional[str], Optional[str]]:
    """(text, problem)."""
    try:
        if os.path.islink(path):
            return None, "skipped: a link"
        with open(path, encoding="utf-8", errors="replace") as f:
            text = f.read(CAP_CHARS + 1)
    except FileNotFoundError:
        return None, None
    except OSError as e:
        return None, f"skipped: {e.strerror or e}"
    if len(text) > CAP_CHARS:
        return None, f"skipped: longer than {CAP_CHARS:,} characters"
    return text, None


def resolve(cfg=None) -> Resolved:
    """MinniCode's identity block with the user's and the project's identity.md applied."""
    from minni_code.custom import changes
    from minni_code.memory import loader
    from minni_code.memory.compile import strip_markers

    user, project = user_file(), project_file(cfg)
    chosen_discipline = changes.discipline(cfg)
    key = (user, project, chosen_discipline)
    if key in _PINNED:
        return _PINNED[key]
    raw = (loader.memory_dir() / "AlwaysOnMemory.md").read_text(encoding="utf-8")
    raw = changes.apply_discipline(raw, chosen_discipline)
    builtin, rest = split_builtin(raw)
    chosen = {slot: [Piece(slot, "built-in", "", False, builtin[slot])] for slot in SLOTS}
    out = Resolved(text="", discipline=chosen_discipline)
    from minni_code.custom import profiles

    # A model's profile (custom/profiles.py) sits between the user's file and the project's,
    # chosen by the model this resolution happens on: at session start or /clear.
    profile = profiles.for_model(getattr(cfg, "model", "") if cfg is not None else "")
    out.profile = profile.name if profile else ""
    sources = [("user", user, None)]
    if profile:
        sources.append(("profile", profile.path, profile.identity))
    sources.append(("project", project, None))
    for level, path, given in sources:
        if not path:
            continue
        text, problem = (given, None) if given is not None else _read(path)
        if problem:
            out.problems.append((path, problem))
        if text is None:
            continue
        out.files.append((level, path))
        pieces, problems = parse(text, path)
        out.problems += problems
        for piece in pieces:
            piece.level = piece.level or level
            piece.text = loader.neutralize(piece.text)
            if piece.add:
                chosen[piece.slot].append(piece)
            else:
                chosen[piece.slot] = [piece]
    out.pieces = [p for slot in SLOTS for p in chosen[slot]]
    if not out.customized:
        out.text = strip_markers(raw)
    else:
        blocks = ["\n\n".join(p.text for p in chosen[IDENTITY])]
        for slot in SLOTS[1:]:
            blocks.append(slot + "\n" + "\n\n".join(p.text for p in chosen[slot]))
        out.text = strip_markers("\n\n".join(blocks) + "\n\n" + rest)
    _PINNED[key] = out
    return out
