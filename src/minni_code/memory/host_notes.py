"""The project's notes as they go into the system prompt: MinniCode's own MINNI.md, or without one
the project's AGENTS.md, else CLAUDE.md. Whole when the model has room for them, else up to the end
of a section, and then the model is told which lines it has and what stands in the others, and the
person once."""

from __future__ import annotations

import hashlib
import json
import os
import re
from pathlib import Path
from typing import Callable, NamedTuple, Optional

from minni_code.core import atomic
from minni_code.memory import notes_trust

# The notes ride along with every request, so they get a tenth of what the model can take at once.
# 49,000 characters then fit whole from 128,000 tokens on, which nearly every hosted model has.
SHARE = 0.10
CHARS_PER_TOKEN = 4
# What every model got before, and still gets however small it is.
LEAST_CHARS = 12_000
# What the model can take at once, (provider, model) to tokens: llm/limits.taken_at_once, handed in
# by the engine (engine/session_life.py), since memory does not reach up to it.
window_of: Optional[Callable[[Optional[str], Optional[str]], int]] = None
_LEFT_SHOWN = 20  # sections named of those that were left out
_TITLE_CHARS = 60
_HEADING = re.compile(r"(#{1,6})[ \t]+(.*?)[ \t#]*$")
_CODE_FENCE = re.compile(r" {0,3}(`{3,}|~{3,})")
# Said once, in the header of notes that have on-demand files. "What a message needs rides on it"
# made Haiku say "not in my notes" of a line that stood in the rest of the file.
PARTS_LINE = (
    "Beside a message may stand the sections of them that share its words: project/deploy.md:12-30 "
    "is lines 12 to 30 of deploy. When they do not answer all of it, or before you do work of "
    'which they show one step, open the rest with recall_memory("deploy")'
)


class HostNotes(NamedTuple):
    name: str
    text: str  # what is loaded
    shown: int = 0  # its last line's number in the file, 0 when all of it is loaded
    lines: int = 0
    left: str = ""  # the sections that are not loaded, with their lines

    @property
    def part(self) -> str:
        """ "lines 1 to 298 of 476", or "" for a file that is loaded whole."""
        return f"lines 1 to {self.shown} of {self.lines}" if self.shown else ""


class _Heading(NamedTuple):
    at: int  # its place in the text
    line: int
    level: int
    title: str


def room(cfg) -> int:
    """How many characters of notes this session's model has room for."""
    if window_of is None:
        return LEAST_CHARS
    window = window_of(getattr(cfg, "provider", None), getattr(cfg, "model", None))
    return max(LEAST_CHARS, int(window * SHARE) * CHARS_PER_TOKEN)


def load(root: str, cfg=None) -> Optional[HostNotes]:
    """The notes of a root with no MINNI.md. Read only: MinniCode never writes, splits or audits
    these files. The file is found by routes.host_file, through the tool jail, so a link is never
    followed and /memory apply names the same file this loads."""
    from minni_code.memory import routes
    from minni_code.memory.compile import _safe
    from minni_code.tools.fs import ToolError, is_secret_path, root_is_allowed

    if not root_is_allowed(root):
        return None
    name = routes.host_file(root)
    if name is None or is_secret_path(name) or not notes_trust.allows(root, name):
        return None
    try:
        with open(_safe(root, name), encoding="utf-8", errors="replace") as f:
            text = f.read()
    except (OSError, ToolError):
        return None
    return _fitted(name, text, cfg)


def own(root: str, name: str, cfg) -> Optional[HostNotes]:
    """MinniCode's own notes about the project (MINNI.md, or its local twin), by the same rule. The
    list of the on-demand files, which stands at their end, is always loaded."""
    from minni_code.memory.project import read_own_notes

    return _fitted(name, read_own_notes(root, name), cfg)


def _fitted(name: str, text: str, cfg) -> Optional[HostNotes]:
    if not text.strip():
        return None
    if len(text.strip()) <= LEAST_CHARS or len(text.strip()) <= room(cfg):
        return HostNotes(name, text.strip())
    return cut(name, text.rstrip(), room(cfg))


def headings(text: str) -> list:
    """Its Markdown headings; a # in a code block is none."""
    found, at, fence = [], 0, ""
    for number, line in enumerate(text.split("\n"), 1):
        mark = _CODE_FENCE.match(line)
        if mark and not fence:
            fence = mark.group(1)
        elif mark and mark.group(1)[0] == fence[0] and len(mark.group(1)) >= len(fence):
            fence = ""
        elif not fence and (m := _HEADING.match(line)):
            found.append(_Heading(at, number, len(m.group(1)), m.group(2).strip()))
        at += len(line) + 1
    return found


def _end(text: str, headings: list, limit: int) -> int:
    """Where to stop: at the end of the largest kind of section that still gives the model half of
    what it has room for. A file with no such place is cut after a paragraph, else after a line."""
    for level in range(1, 7):
        ends = [h.at for h in headings if h.level <= level and h.at <= limit]
        if ends and ends[-1] >= limit / 2:
            return ends[-1]
    for sign in ("\n\n", "\n"):
        end = text.rfind(sign, 0, limit) + 1
        if end >= limit / 2:
            return end
    return limit


def cut(name: str, text: str, limit: int) -> HostNotes:
    """`text` up to the end of a section within `limit`, and the names of the others. The list of
    the on-demand files stands at the end of a file that was split, and is always loaded."""
    from minni_code.memory.compile import list_region

    first, until = list_region(text) or (len(text), len(text))
    found = [h for h in headings(text) if not first <= h.at < until]
    end = _end(text, found, limit)
    shown = text[:end].rstrip()
    last, lines = shown.count("\n") + 1, text.count("\n") + 1
    left = _left(found, end, last, lines)
    listed = f"\n\n{text[first:until].strip()}" if end <= first < until else ""
    return HostNotes(name, shown.lstrip("\n") + listed, last, lines, left)


def _left(headings: list, end: int, last: int, lines: int) -> str:
    """ "Layout (lines 299 to 351), Gotchas (lines 352 to 380)": what stands in the rest."""
    from minni_code.memory.loader import one_line

    behind = [h for h in headings if h.at >= end]
    top = min((h.level for h in behind), default=0)
    parts = [(h.title, h.line) for h in behind if h.level == top]
    if not parts or parts[0][1] > last + 2:  # the cut section's own rest comes first
        before = [h for h in headings if h.at < end]
        parts.insert(0, (f"the rest of {before[-1].title}" if before else "the rest", last + 1))
    named = []
    for n, (title, first) in enumerate(parts[:_LEFT_SHOWN]):
        until = parts[n + 1][1] - 1 if n + 1 < len(parts) else lines
        named.append(f"{one_line(title)[:_TITLE_CHARS]} (lines {first} to {until})")
    more = len(parts) - _LEFT_SHOWN
    return ", ".join(named) + (f" and {more} more" if more > 0 else "")


def header(notes: HostNotes, root: str, cfg) -> str:
    """The line above the notes. It names the file first and says how much of it stands there:
    Haiku answered "I can't see a CLAUDE.md" while quoting it from under a header that did
    neither, and "the notes say nothing about merging" with the rule in a part that was cut."""
    opening = (
        f"PROJECT MEMORY ({notes.name}, the project's own agent notes, written by the "
        "project, not by MinniCode; MinniCode's memory commands never change it). "
    )
    from minni_code.memory.compile import LIST_START

    if LIST_START in notes.text:
        opening += f"It names on-demand files. {PARTS_LINE}. "
    if not notes.shown:
        return (
            f"{opening}The text below is {notes.name} from its first line to its last, already "
            "loaded: answer from it without reading the file again"
        )
    return f"{opening}{the_rest(notes, root, cfg)}"


def the_rest(notes: HostNotes, root: str, cfg) -> str:
    """What is not loaded, and how to read it."""
    same = os.path.realpath(root) == os.path.realpath(cfg.root)
    return the_rest_at(
        notes, notes.name if same else os.path.join(os.path.realpath(root), notes.name)
    )


def the_rest_at(notes: HostNotes, path: str) -> str:
    return (
        f"The text below is only {notes.part} of {notes.name}. Not loaded: {notes.left}. "
        "When a question or a change may touch one of these, or the text below does not answer, "
        f"read those lines first with read_file (path {path}, start_line {notes.shown + 1}). Never "
        "say that the notes do not mention something before you looked there"
    )


TOO_LONG = (
    "{name} is too long for this model to load completely. MinniCode has {part} and can read the "
    "rest when needed."
)
_TOLD_FILE = "long_notes.json"  # folder: what the person was told of, in MinniCode's home


def line_for_person(cfg) -> str:
    """Said once for the same text and the same cut, or ""."""
    from minni_code.core import config as config_module

    root = config_module.host_root(cfg)
    notes = own(config_module.mem_root(cfg), cfg.memory_file, cfg) or load(root, cfg)
    if notes is None or not notes.shown:
        return ""
    mark = hashlib.sha256(f"{notes.lines}\n{notes.text}\n{notes.left}".encode()).hexdigest()
    path = Path(config_module.user_home_dir()) / _TOLD_FILE
    try:
        told = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        told = {}
    told = told if isinstance(told, dict) else {}
    key = config_module._root_key(root)
    if told.get(key) == mark:
        return ""
    told[key] = mark
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        atomic.write_text(path, json.dumps(told))
    except OSError:
        pass  # said again next time
    return TOO_LONG.format(name=notes.name, part=notes.part)
