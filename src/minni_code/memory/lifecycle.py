"""
One rulebook for every saved memory: whose a memory is, and whether it is still good. Memory
upkeep, delivery, corrections, the save guards and the front ends ask here instead of each
reading the file's `by` line themselves, so they cannot disagree. Pure functions: no file is
written and no model is called.

`whose` gives one of four answers. `judge` is upkeep's whole rule, in one place: why a memory
should be put away now, or None.

Only the file format reads and writes the `by` line itself: `memorydir` when it parses or
renders a file and when the person's own save is signed, and `signing` when it signs what the
person saved before signing (tests/memory/test_memory_lifecycle.py holds every other file to
this module).
"""

from __future__ import annotations

import os
import re
from enum import Enum
from typing import TYPE_CHECKING, Literal, Optional

if TYPE_CHECKING:
    from datetime import datetime

    from minni_code.memory import usage

Reason = Literal["files gone", "command no longer runs", "not used"]

# Starting guesses, to be reset from scripts/measure/memory_use.py.
FADE_DAYS = 30
FADE_SESSIONS = 30
# Sessions in which a command could not run, after its last pass, before a memory naming it is
# put away.
NO_LONGER_RUNS = 2
_SHORTEST_COMMAND = 4  # a shorter string is too common to stand for a command


class Whose(str, Enum):
    PERSON = "person"  # by: you, and MinniCode signed it as the person saved it
    OUTSIDE = "outside"  # not signed as it is: written or changed outside MinniCode
    MODEL = "model"  # by: model, signed
    UNKNOWN = "unknown"  # no `by`, signed (saved before provenance, or with Memory sources off)


def whose(meta: dict) -> Whose:
    """Whose this memory is. Signed or not is read only from what parse_memory_file set
    (signing.SIGNED), never from the file's own lines. Every file MinniCode writes is signed,
    so any file found unsigned is OUTSIDE, whatever its `by` says; with no key only a
    `by: you` file is marked unsigned. A `by` line with any other word counts as no `by`."""
    from minni_code.memory import signing

    by = meta.get("by")
    if by == "you":
        return Whose.PERSON if meta.get(signing.SIGNED) is True else Whose.OUTSIDE
    if meta.get(signing.SIGNED) is False:
        return Whose.OUTSIDE
    if by == "model":
        return Whose.MODEL
    return Whose.UNKNOWN


def says_you(meta: dict) -> bool:
    """The file says the person saved it (`by: you`), signed or not: what a front end shows as
    "by you", and what an edit carries over. Never a reason to trust it: that is whose()."""
    return meta.get("by") == "you"


def captured(meta: dict) -> bool:
    """Memory capture proposed it (`via: capture`, memory/proposals.py), and it is the model's as
    MinniCode signed it: a fixed template, never the person's own words about it."""
    return whose(meta) is Whose.MODEL and meta.get("via") == "capture"


# The line MinniCode writes on every note the model saves (memorydir.origin_fields): the person's
# own words it was saved on, or NOT_SAID. A note with no such line is from before 0.26.0, or was
# never the model's.
SAID = "said"
NOT_SAID = "-"


def asked_for(meta: dict) -> str:
    """The person's own words ("remember that I prefer tabs") this note was saved on, or "". Its
    name and description are then theirs too; its text is the model's. Taken only from a file
    MinniCode signed as it is, so no other program and no tool of the model's can claim them."""
    said = str(meta.get(SAID) or "")
    return said if said not in ("", NOT_SAID) and signed(meta) else ""


def unasked(meta: dict) -> bool:
    """The model saved it and the person did not ask for it in so many words: no later prompt
    quotes it, not even its name. It is counted, and search_memory finds it."""
    return bool(meta.get(SAID)) and not asked_for(meta)


def signed(meta: dict) -> bool:
    """MinniCode signed the file as it is: a rewrite of it (triggers, keep) signs it again, and
    one it did not sign is never signed by a rewrite."""
    from minni_code.memory import signing

    return meta.get(signing.SIGNED) is True


def never_the_models(meta: dict, sources_off: bool = False) -> bool:
    """Whether the model may never rewrite it, and a correction tells the person instead of
    asking the model: every memory but the model's own, and one that holds the person's own
    words (asked_for), which only a new request of theirs changes. With Memory sources off
    (`sources_off`) no save records `by`, so there a memory with none cannot be told from the
    model's and only one that says `by: you` counts."""
    found = whose(meta)
    if asked_for(meta):
        return True
    if found is Whose.MODEL:
        return False
    return found is not Whose.UNKNOWN or not sources_off


def changed_outside(meta: dict, has_key: bool) -> bool:
    """parse_memory_file found it unsigned, in a home that signs (has_key): the index leaves it
    out, whatever its `by` says. With no key nothing is signed, so nothing is told apart."""
    from minni_code.memory import signing

    return whose(meta) is Whose.OUTSIDE and meta.get(signing.SIGNED) is False and has_key


# --- the evidence: is it still good ---------------------------------------------------------

# What reads as a path: at least one folder separator and a file name with an extension
# (src/x/y.py, docs\a.md, C:\proj\file.txt). A bare name (README.md) or a folder (src/) is not
# checked: too many words look like one, and a memory with no path is never stale.
_URL = re.compile(r"\b[a-z][a-z0-9+.-]*://\S+", re.IGNORECASE)
_PATH = re.compile(
    r"(?<![\w./\\~$%-])"
    r"((?:[A-Za-z]:[\\/]|/)?(?:[\w.-]+[\\/])+[\w-][\w.-]*\.[A-Za-z0-9]{1,8})"
    r"(?![\w\\/])"
)


def paths_in(text: str) -> list[str]:
    """What in `text` reads as a file path, URLs left out."""
    return _PATH.findall(_URL.sub(" ", str(text or "")))


def _under(path: str, top: str) -> bool:
    try:
        return os.path.commonpath([os.path.normcase(path), os.path.normcase(top)]) == (
            os.path.normcase(top)
        )
    except ValueError:  # another drive
        return False


def project_paths(text: str, root: str) -> list[str]:
    """The paths `text` names under the project, made absolute. A path outside it (another
    folder, the system, a `..` that climbs out) is not the project's and is never checked."""
    from minni_code.tools.fs import project_top

    tops = [os.path.realpath(t) for t in {root, project_top(root)}]
    found = []
    for raw in paths_in(text):
        if os.name != "nt":
            if re.match(r"[A-Za-z]:", raw):  # C:/x is a Windows path, not a folder here
                continue
            raw = raw.replace("\\", "/")
        for top in tops:
            full = os.path.normpath(raw if os.path.isabs(raw) else os.path.join(top, raw))
            if _under(full, top):
                found.append(full)
    return found


def files_gone(text: str, root: str) -> bool:
    """The memory names at least one path under the project, and every one is missing. Only
    asks whether each exists; nothing is opened."""
    paths = project_paths(text, root)
    return bool(paths) and not any(os.path.exists(p) for p in paths)


def gone_at_save(meta: dict, text: str, root: str, scope: str) -> list[str]:
    """The missing project files a save names, when the next start would put it away at once
    for them (judge's "files gone"): the model's own memory, in the project tier, naming at least
    one project file and every one missing. [] for any other save, which is never refused for
    this."""
    if scope != "project" or whose(meta) is not Whose.MODEL or meta.get("keep") == "yes":
        return []
    paths = project_paths(text, root)
    if not paths or any(os.path.exists(p) for p in paths):
        return []
    return paths


def no_longer_runs(meta: dict, text: str, commands: dict) -> Optional[str]:
    """The command this memory names that later sessions say no longer runs, or None.
    `commands` is contradict.history's {command: Runs}. The memory holds the command word for
    word, between word boundaries; it passed (exit 0) in a saved session; and after that pass and
    after the memory was last saved it could not run in NO_LONGER_RUNS sessions, with no pass
    since. Only commands that really ran are looked for; nothing in a memory is guessed to be one.
    A memory with no saved date, or a pass pruned from the saved sessions, stays."""
    from minni_code.memory import memorydir

    stamp = memorydir._parse_stamp(meta.get("saved"))
    if stamp is None or not commands:
        return None
    saved = stamp.timestamp()
    for command in sorted(commands, key=len, reverse=True):
        runs = commands[command]
        if len(command) < _SHORTEST_COMMAND or not runs.passed or not runs.could_not_run:
            continue
        if not _holds(text, command):
            continue
        since = max(max(runs.passed), saved)
        if sum(1 for at in runs.could_not_run if at > since) >= NO_LONGER_RUNS:
            return command
    return None


def _holds(text: str, command: str) -> bool:
    pattern = r"(?<![\w-])" + re.escape(command) + r"(?![\w-])"
    return re.search(pattern, text) is not None


def _fact_in_line(meta: dict, content: str) -> bool:
    """The index line is the whole fact (write_memory's FACT_WORDS case): never recalling it
    says nothing about its use."""

    def flat(value) -> str:
        return " ".join(str(value or "").split()).rstrip(" .").lower()

    body, line = flat(content), flat(meta.get("description"))
    return bool(body) and (body == line or body in line)


def sessions_since_use(name: str, use: "usage.Usage") -> Optional[int]:
    """Sessions of this project since the memory was last recalled, or since the log first saw
    it when never recalled. None when the log has not seen it yet."""
    entry = use.of(name)
    if entry is None:
        return None
    ref = entry.last_session if entry.recalls and entry.last_session is not None else entry.since
    return None if ref is None else max(0, use.sessions - ref)


# The fixed line a delivered memory carries when the evidence says it may be wrong. MinniCode's
# words, never the memory's.
GONE = "The file it names is gone from the project, so it may be out of date."


def warning(meta: dict, content: str, root: str) -> Optional[str]:
    """`judge`'s warn: the line a memory upkeep never moves carries when the evidence says it
    may be wrong, or None. The model's own, unkept, is put away by `judge` instead."""
    if whose(meta) is Whose.MODEL and meta.get("keep") != "yes":
        return None
    if files_gone(f"{meta.get('description', '')}\n{content}", root):
        return GONE
    return None


def judge(
    meta: dict,
    content: str,
    use: "usage.Usage",
    now: "datetime",
    root: str,
    commands: Optional[dict] = None,
) -> Optional[Reason]:
    """Why this project memory should be put away now, or None to leave it. Only the model's
    own, never one marked `keep: yes` or saved on the person's own words. `commands`:
    contradict.history, read once a start."""
    from minni_code.memory import memorydir

    if whose(meta) is not Whose.MODEL or meta.get("keep") == "yes" or asked_for(meta):
        return None
    text = f"{meta.get('description', '')}\n{content}"
    if files_gone(text, root):
        return "files gone"
    if commands and no_longer_runs(meta, text, commands):
        return "command no longer runs"
    if _fact_in_line(meta, content):
        return None
    age = memorydir._age_days(meta, now)
    if age is None or age <= FADE_DAYS:
        return None
    since = sessions_since_use(str(meta.get("name") or ""), use)
    if since is None or since < FADE_SESSIONS:
        return None
    return "not used"
