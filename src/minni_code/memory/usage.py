"""
The use log of saved memories: one
small `usage.json` per scope, beside the memories, so memory upkeep can tell a memory that is
used from one that is not, and scripts/measure/memory_use.py can count both.

    {"sessions": 41,
     "memories": {"test-command": {"recalls": 7, "last_session": 39, "last": "2026-12-08T10:15Z",
                                   "since": 12}}}

Names, counts, dates and a fixed reason word only, never a memory's text. `sessions` counts new
sessions of this project (session_life.start_session decides what counts: never a resume, a `-p`
run or a child agent or a run). `since` is the session count when the log first saw the memory, so a
memory saved before the log existed is not taken for one unused since the first session. A
name no longer on disk is dropped the next time the file is written; an unreadable file reads
as empty and is written again. The user tier keeps recalls and dates only: it has no project
whose sessions it could count; since memory delivery (memory/delivery.py) it counts the sessions
started on this computer, so a memory delivered in too many of them can be told.

`delivered` counts the times MinniCode attached the memory to a message on its trigger words,
apart from `recalls` (the model asked for it): a delivery shows a trigger matched, not that the
memory was wanted. `delivered_in` holds the session counts of its latest deliveries, for the
"too broad" mark (broad).
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from minni_code.core import filelock
from minni_code.memory import memorydir

FILE = "usage.json"
REASONS = ("files gone", "command no longer runs", "not used")
# A memory delivered in BROAD_SESSIONS or more of the last BROAD_WINDOW sessions fires too
# often to mean anything: /memory marks it so the person can narrow its triggers. A fixed count,
# not a share, so a new project's first few sessions do not trip it.
BROAD_WINDOW = 30
BROAD_SESSIONS = 8


@dataclass
class Use:
    recalls: int = 0
    last_session: Optional[int] = None
    last: str = ""
    since: Optional[int] = None
    put_away: str = ""  # the date memory upkeep put it away
    reason: str = ""  # why, one of REASONS
    brought_back: str = ""  # the date /memory keep brought it back
    back_from: str = ""  # the reason it had been put away for, when brought back (REASONS)
    delivered: int = 0  # times attached to a message on its triggers (memory/delivery.py)
    delivered_in: list = field(default_factory=list)  # session counts of the latest deliveries


@dataclass
class Usage:
    sessions: int = 0
    memories: dict = field(default_factory=dict)  # name -> Use

    def of(self, name: str) -> Optional[Use]:
        return self.memories.get(name)


def path(root: str, scope: str = "project") -> Path:
    return memorydir._base(root, scope) / FILE


def _count(value) -> Optional[int]:
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None


def _counts(value) -> list:
    if not isinstance(value, list):
        return []
    return [n for n in value if _count(n) is not None][-BROAD_WINDOW:]


def _word(value, allowed=None) -> str:
    text = str(value or "") if isinstance(value, str) else ""
    if allowed is not None:
        return text if text in allowed else ""
    return text if memorydir._parse_stamp(text) else ""


def _parse(data) -> Usage:
    if not isinstance(data, dict):
        return Usage()
    usage = Usage(sessions=_count(data.get("sessions")) or 0)
    memories = data.get("memories")
    if not isinstance(memories, dict):
        return usage
    for name, entry in memories.items():
        if not (
            isinstance(name, str) and memorydir.SLUG_RE.match(name) and isinstance(entry, dict)
        ):
            continue
        usage.memories[name] = Use(
            recalls=_count(entry.get("recalls")) or 0,
            last_session=_count(entry.get("last_session")),
            last=_word(entry.get("last")),
            since=_count(entry.get("since")),
            put_away=_word(entry.get("put_away")),
            reason=_word(entry.get("reason"), REASONS),
            brought_back=_word(entry.get("brought_back")),
            back_from=_word(entry.get("back_from"), REASONS),
            delivered=_count(entry.get("delivered")) or 0,
            delivered_in=_counts(entry.get("delivered_in")),
        )
    return usage


def read(root: str, scope: str = "project") -> Usage:
    """The use log; an absent, unreadable or malformed file reads as empty."""
    try:
        text = path(root, scope).read_text(encoding="utf-8")
    except (OSError, ValueError):
        return Usage()
    try:
        return _parse(json.loads(text))
    except ValueError:
        return Usage()


def _on_disk(root: str, scope: str) -> set:
    names = {m["name"] for m in memorydir.list_memories(root, scope)}
    if scope == "project":
        names |= {m["name"] for m in memorydir.list_archived(root)}
    return names


def _write(root: str, scope: str, usage: Usage) -> None:
    from minni_code.core import atomic

    keep = _on_disk(root, scope)
    memories = {}
    for name in sorted(usage.memories):
        if name not in keep:
            continue
        use = usage.memories[name]
        entry: dict = {"recalls": use.recalls}
        for key in (
            "last_session",
            "last",
            "since",
            "put_away",
            "reason",
            "brought_back",
            "back_from",
        ):
            value = getattr(use, key)
            if value not in (None, ""):
                entry[key] = value
        if use.delivered:
            entry["delivered"] = use.delivered
            entry["delivered_in"] = list(use.delivered_in)[-BROAD_WINDOW:]
        memories[name] = entry
    data = {"sessions": usage.sessions, "memories": memories}
    target = path(root, scope)
    target.parent.mkdir(parents=True, exist_ok=True)
    atomic.write_text(target, json.dumps(data, indent=1, sort_keys=True) + "\n")


def _now() -> str:
    return memorydir._stamp(datetime.now(timezone.utc))


def update(root: str, scope: str, change) -> Usage:
    """Read, `change(usage)`, write, under the memory folder's lock (the one write_memory holds)."""
    memorydir._refuse_reparse_memory_dir(root, scope)
    with filelock.locked_in_home(memorydir._base(root, scope)):
        usage = read(root, scope)
        change(usage)
        _write(root, scope, usage)
        return usage


def session_started(root: str) -> int:
    """One more session of this project; every memory not yet in the log is counted from now.
    The new count."""

    def change(usage: Usage) -> None:
        usage.sessions += 1
        for name in _on_disk(root, "project"):
            use = usage.memories.setdefault(name, Use())
            if use.since is None:
                use.since = usage.sessions

    count = update(root, "project", change).sessions
    try:  # the user tier counts every session started here; never worth failing a start for

        def one_more(usage: Usage) -> None:
            usage.sessions += 1

        update(root, "user", one_more)
    except Exception:  # noqa: BLE001
        pass
    return count


def delivered(root: str, slug: str, scope: str) -> None:
    """MinniCode attached a saved memory to a message on its trigger words. Never raises: a
    log must not fail a turn."""
    try:

        def change(usage: Usage) -> None:
            use = usage.memories.setdefault(slug, Use())
            use.delivered += 1
            if usage.sessions not in use.delivered_in:
                use.delivered_in = (use.delivered_in + [usage.sessions])[-BROAD_WINDOW:]
            if scope == "project" and use.since is None:
                use.since = usage.sessions

        update(root, scope, change)
    except Exception:  # noqa: BLE001 - the delivery has already happened
        pass


def broad(use: Optional[Use], sessions: int) -> bool:
    """Whether the memory was delivered in BROAD_SESSIONS or more of the last BROAD_WINDOW
    sessions: its triggers are too wide to mean anything."""
    if use is None:
        return False
    recent = {n for n in use.delivered_in if n > sessions - BROAD_WINDOW}
    return len(recent) >= BROAD_SESSIONS


def recalled(root: str, slug: str, scope: str) -> None:
    """A recall_memory hit on a saved memory. Never raises: a log must not fail a recall."""
    try:

        def change(usage: Usage) -> None:
            use = usage.memories.setdefault(slug, Use())
            use.recalls += 1
            use.last = _now()
            if scope == "project":
                use.last_session = usage.sessions
                if use.since is None:
                    use.since = usage.sessions

        update(root, scope, change)
    except Exception:  # noqa: BLE001 - the recall has already succeeded
        pass


def mark(root: str, names: list, *, reason: str = "", brought_back: bool = False) -> None:
    """Record memories put away (with the reason) or brought back, for /memory and the
    measurement. Never raises: the files have already moved."""
    try:
        stamp = _now()

        def change(usage: Usage) -> None:
            for name in names:
                use = usage.memories.setdefault(name, Use())
                if brought_back:
                    use.brought_back = stamp
                    use.back_from = use.reason or use.back_from
                    use.put_away, use.reason = "", ""
                    # Counted again from now: it was out of the index while away.
                    use.since, use.last_session = usage.sessions, None
                else:
                    use.put_away, use.reason = stamp, reason if reason in REASONS else ""

        update(root, "project", change)
    except Exception:  # noqa: BLE001
        pass
