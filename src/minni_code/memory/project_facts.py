"""What MinniCode keeps about a project without being asked, so a project worked on many times
is found and known in a new session. A home held two saved memories after 63 sessions: the
prompt's one line telling the model to remember on its own was followed once.

Two parts, both small:

- `folders_here`: the names of the launch folder's own folders, for the ENVIRONMENT turn, so a
  project the person names ("webshop") is found without a search.
- `due` and `NUDGE`: once a session, at the end of a turn that did real work in a project with
  almost nothing saved, the model is asked to save what it found out. It saves through
  `save_memory` like any other save, so every check there still applies.
"""

from __future__ import annotations

import os

from minni_code.memory import memorydir

# Folder names listed, and how much of a long one.
MAX_FOLDERS = 24
MAX_NAME = 40
# Never a project: caches and installed packages.
SKIPPED = frozenset({"node_modules", "__pycache__", "venv", "env"})

# A project with this many saved memories is not asked about again.
ENOUGH = 3
# Tool calls in the turn that count as real work (an edit counts by itself).
WORK_CALLS = 5
# What one nudge may add.
MAX_SAVES = 3

NUDGE = (
    "One more step before this turn ends. Almost nothing is saved about this project, so the "
    "next session here starts blank.\n"
    f"If this turn taught you facts worth keeping, call save_memory with scope project, once "
    f"per fact, at most {MAX_SAVES}: where the thing the user works on lives (full path), how "
    "to run or test it, a gotcha you hit, a decision the user made. One or two plain sentences "
    "each, with real names and paths, readable by someone who has not seen this conversation.\n"
    "Save only what you saw or the user said, nothing guessed, and nothing a saved memory or "
    "the project's notes already hold. If nothing qualifies, save nothing.\n"
    "Then end with one short line. Do not repeat your answer."
)
SAID = "(little is saved about this project -- asking the model to keep what it learned)"


def folders_here(root: str) -> str:
    """The names of root's own folders, one line, or "" when there are none or it cannot be
    read. Names only: no file, nothing hidden, no link followed, no name shaped like a fence."""
    try:
        with os.scandir(root) as entries:
            names = sorted(
                (
                    e.name
                    for e in entries
                    if e.is_dir(follow_symlinks=False)
                    and not e.name.startswith(".")
                    and e.name not in SKIPPED
                    and e.name.isprintable()
                    and "==" not in e.name  # never text shaped like a fence of the prompt
                ),
                key=str.lower,
            )
    except OSError:
        return ""
    if not names:
        return ""
    shown = [n if len(n) <= MAX_NAME else n[: MAX_NAME - 3] + "..." for n in names[:MAX_FOLDERS]]
    more = len(names) - len(shown)
    return ", ".join(shown) + (f" (+{more} more)" if more > 0 else "")


def saved(root: str) -> int:
    """How many memories are saved for this project (not the user's own tier)."""
    directory = memorydir.on_demand_dir(root, "project")
    if not directory.is_dir():
        return 0
    return sum(1 for p in directory.glob("*.md") if memorydir.SLUG_RE.match(p.stem))


def saved_this_turn(messages: list[dict]) -> bool:
    """The model already called save_memory in these messages."""
    for message in messages:
        for call in message.get("tool_calls") or []:
            if (call.get("function") or {}).get("name") == "save_memory":
                return True
    return False


def due(root: str, stats: dict, turn: list[dict], calls: int, read_outside: bool) -> bool:
    """Ask now? Once a session (`stats`), only after real work, only while little is saved, and
    never after the session read outside text: a save would then ask the person, and a question
    they did not cause is worse than a blank start."""
    if stats.get("facts_nudged") or read_outside:
        return False
    if calls < WORK_CALLS and not stats.get("files_changed_this_turn"):
        return False
    if saved_this_turn(turn):
        return False
    try:
        return saved(root) < ENOUGH
    except OSError:
        return False
