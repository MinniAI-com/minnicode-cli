"""
Memory upkeep: at the start of a new
session, before the system prompt is built, a project memory the model saved that names only
files that are gone, or that nobody recalled for a long time, is put away: moved to
`OnDemandMemory/.archived/`, out of the index, kept until /forget. No model call.

`due` is the whole rule, in one place (memory/lifecycle.py's `judge`, the one rulebook), and
takes what it judges as arguments. Only this module moves a memory file, and it has no function
that deletes one or changes its text: putting away is a move, and bringing back is a move plus
the one frontmatter line `keep: yes`.

Never put away: a memory the person saved (`by: you`, /remember) or one with no `by` (saved
before provenance, or with memory sources off), one marked `keep: yes`, a user-tier memory, and,
for "not used", one whose index line is the whole fact (the model never needs to recall it).
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Literal, Optional

from minni_code.core import filelock
from minni_code.memory import memorydir, signing, usage

# The rule and its evidence live in memory/lifecycle.py, the one rulebook; kept here by name.
from minni_code.memory.lifecycle import (  # noqa: F401 - upkeep's names, as before
    FADE_DAYS,
    FADE_SESSIONS,
    Reason,
    Whose,
    files_gone,
    paths_in,
    project_paths,
    says_you,
    sessions_since_use,
    signed,
    whose,
)
from minni_code.memory.lifecycle import judge as due

State = Literal["active", "stale", "archived"]

MAX_PUT_AWAY = 5
SETTING = "memory_upkeep"


def _read(path) -> tuple[dict, str]:
    return memorydir.parse_memory_file(path.read_text(encoding="utf-8", errors="replace"))


@dataclass(frozen=True)
class Row:
    name: str
    description: str
    origin: str
    recalls: int
    sessions_since_use: Optional[int]
    state: State
    reason: Optional[Reason]
    scope: str = "project"
    outside: bool = False
    by_you: bool = False  # the file says the person saved it, signed or not (lifecycle.says_you)

    def use(self) -> str:
        if not self.recalls:
            return "never used"
        times = f"used {self.recalls} time{'' if self.recalls == 1 else 's'}"
        if self.scope != "project" or self.sessions_since_use is None:
            return times
        ago = self.sessions_since_use
        when = "this session" if ago == 0 else f"{ago} session{'' if ago == 1 else 's'} ago"
        return f"{times}, last {when}"

    def detail(self) -> str:
        parts = [self.origin, self.use()]
        if self.state == "stale":
            parts.append("the files it names are gone")
        if self.state == "archived" and self.reason:
            parts.append(f"put away: {self.reason}")
        return ", ".join(parts)

    def line(self) -> str:
        return f"- {self.name}: {self.description} ({self.detail()})"


def rows(root: str, scope: str = "project", *, archived: bool = False) -> list[Row]:
    """One row per saved memory of `scope` (or per put-away one, with `archived`): what /memory
    shows. A memory whose named files are all gone is "stale" until upkeep puts it away."""
    use = usage.read(root, scope)
    now = datetime.now(timezone.utc)
    if archived:
        metas = memorydir.list_archived(root) if scope == "project" else []
        folder = memorydir.archived_dir(root)
    else:
        metas = memorydir.list_memories(root, scope)
        folder = memorydir.on_demand_dir(root, scope)
    out = []
    for meta in metas:
        name = meta["name"]
        entry = use.of(name)
        state: State = "archived" if archived else "active"
        reason: Optional[Reason] = None
        if archived:
            reason = entry.reason if entry and entry.reason in usage.REASONS else None
        elif scope == "project":
            try:
                _, content = _read(folder / f"{name}.md")
            except Exception:  # noqa: BLE001 - listing never fails on one file
                content = ""
            if files_gone(f"{meta.get('description', '')}\n{content}", root):
                state = "stale"
        out.append(
            Row(
                name=name,
                description=meta.get("description", ""),
                origin=memorydir.describe_origin(meta, now),
                recalls=entry.recalls if entry else 0,
                sessions_since_use=sessions_since_use(name, use) if scope == "project" else None,
                state=state,
                reason=reason,
                scope=scope,
                outside=meta.get("outside") == "yes",
                by_you=says_you(meta),
            )
        )
    return out


def enabled() -> bool:
    """The user's `memory_upkeep` setting; on unless set to false."""
    from minni_code.core import config as config_module

    return config_module.memory_upkeep()


def _move(source, target) -> None:
    from minni_code.core.config import is_reparse_point

    target.parent.mkdir(parents=True, exist_ok=True)
    if is_reparse_point(target.parent):
        raise OSError(f"'{target.parent}' is a junction or symlink")
    os.replace(source, target)


def _commands(root: str, metas: list, sessions) -> dict:
    """The saved sessions' commands (contradict.history over `sessions(root)`), read only when
    some memory is the model's own and not kept, so could be put away for one. {} without a
    reader or on any failure."""
    if sessions is None:
        return {}
    if not any(whose(m) is Whose.MODEL and m.get("keep") != "yes" for m in metas):
        return {}
    try:
        from minni_code.memory import contradict

        return contradict.history(sessions(root))
    except Exception:  # noqa: BLE001 - upkeep never stops a start
        return {}


def at_session_start(root: str, *, put_away: bool = True, sessions=None) -> list[str]:
    """Count a new session of this project; then, with `put_away`, put away what `due` names,
    oldest first, at most MAX_PUT_AWAY, and rebuild the index. The names put away. Never raises:
    upkeep must not stop a session from starting. `sessions`: the engine's reader of the
    project's saved sessions (capture_fields.project_commands), passed in so memory never
    imports the engine; without it "command no longer runs" is not judged."""
    try:
        usage.session_started(root)
    except Exception:  # noqa: BLE001
        return []
    if not put_away:
        return []
    moved: list = []
    reasons: dict = {}
    try:
        memorydir._refuse_reparse_memory_dir(root, "project")
        with filelock.locked_in_home(memorydir._base(root, "project")):
            use = usage.read(root, "project")
            now = datetime.now(timezone.utc)
            folder = memorydir.on_demand_dir(root, "project")
            candidates = []
            metas = memorydir.list_memories(root, "project")
            commands = _commands(root, metas, sessions)
            for meta in metas:
                try:
                    _, content = _read(folder / f"{meta['name']}.md")
                except Exception:  # noqa: BLE001
                    continue
                reason = due(meta, content, use, now, root, commands)
                if reason:
                    candidates.append((meta.get("saved") or "", meta["name"], reason))
            for _saved, name, reason in sorted(candidates)[:MAX_PUT_AWAY]:
                if memorydir.archived_path(root, name).exists():
                    continue  # an older copy is put away under this name: leave both as they are
                try:
                    _move(folder / f"{name}.md", memorydir.archived_path(root, name))
                except OSError:
                    continue
                moved.append(name)
                reasons[name] = reason
            if moved:
                memorydir.rebuild_index(root, "project")
    except Exception:  # noqa: BLE001
        pass
    for reason in usage.REASONS:
        names = [n for n in moved if reasons[n] == reason]
        if names:
            usage.mark(root, names, reason=reason)
    return moved


def put_away_line(names: list) -> str:
    """The one passing line, only when something moved."""
    n = len(names)
    if not n:
        return ""
    noun = "memory" if n == 1 else "memories"
    return f"Put away {n} {noun} this project no longer uses: /memory archived"


def keep(root: str, name) -> str:
    """/memory keep: bring a put-away memory back, or mark a saved one, with `keep: yes`, so
    upkeep never puts it away again. Raises ToolError with the reason."""
    from minni_code.tools.fs import ToolError

    slug = memorydir.validate_slug(name)
    memorydir._refuse_reparse_memory_dir(root, "project")
    active = memorydir.on_demand_dir(root, "project") / f"{slug}.md"
    away = memorydir.archived_path(root, slug)
    with filelock.locked_in_home(memorydir._base(root, "project")):
        if away.is_file() and active.is_file():
            raise ToolError(
                f"a memory named {slug} is saved and another was put away; /forget {slug} "
                "deletes the saved one first."
            )
        source = away if away.is_file() else active
        if not source.is_file():
            if memorydir.on_demand_dir(root, "user").joinpath(f"{slug}.md").is_file():
                raise ToolError(f"{slug} is a user memory; those are never put away.")
            raise ToolError(f"no memory named {slug}.")
        try:
            meta, content = _read(source)
        except (OSError, ToolError) as e:
            raise ToolError(f"could not keep {slug}: {e}") from None
        if not memorydir._well_formed(meta, slug):
            raise ToolError(f"could not keep {slug}: its file is not a well-formed memory.")
        meta["keep"] = "yes"
        text = memorydir.render_memory_file(meta, content)
        if signed(meta):  # signed again only what MinniCode had signed
            text = signing.sign(text)
        try:
            memorydir._atomic_write(source, text)
            if source == away:
                _move(away, active)
            memorydir.rebuild_index(root, "project")
        except OSError as e:
            raise ToolError(f"could not keep {slug}: {e}") from None
    if source == away:
        usage.mark(root, [slug], brought_back=True)
        return f"brought back {slug}; it stays from now on"
    return f"kept {slug}; it is never put away"
