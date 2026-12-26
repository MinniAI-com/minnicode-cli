"""
Memory capture in its trial: at the start of a new session of the person's
own, before the prompt is built, earlier sessions of the project are read and what they teach is
proposed. No model call: memory/capture.py's checks find the facts and `rule_pick` picks.

Nothing here writes into the index. A proposal is a signed memory file in
`OnDemandMemory/.proposed/`, outside the index, recall and delivery. Only the person's Accept moves
one into the index (`by: model`, `via: capture`, `keep: yes`, signed, its line ending
"(captured)"); Drop removes it and keeps its name and hashed words on the forgotten list for 30
days, so the same fact is not proposed again. Undo withdraws the last batch's open proposals.
A proposal nobody answers in 30 days is dropped.

`capture.json`, beside `usage.json`, holds per session the save time it was read at, the batches,
the forgotten list and the counts. When it cannot be read, capture does nothing rather than start
over. Project tier only. Never deletes a memory, never changes one in the index.
"""

from __future__ import annotations

import hashlib
import json
import re
import secrets
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Optional

from minni_code.core import atomic, filelock
from minni_code.memory import capture, capture_setting, lifecycle, memorydir, signing

PROPOSED_DIR = ".proposed"
STATE_FILE = "capture.json"
SESSIONS_PER_START = 2
OPEN_DAYS = 30
FORGOTTEN_DAYS = 30
BATCHES_KEPT = 10
NEAR = 0.8  # a near copy shares 4 in 5 words, both ways
_DAY = 86400
_TYPE = {capture.CHECK: "project", capture.PLACE: "reference", capture.PREFERENCE: "user"}
_KIND_OF_PREFIX = {"check": capture.CHECK, "place": capture.PLACE, "pref": capture.PREFERENCE}
_WORDS = re.compile(r"[a-z0-9][a-z0-9_.-]{2,}")
_SESSION_ID = re.compile(r"^\d{8}-\d{6}(?:-[a-z0-9]{4,8})?$")  # engine/sessions._SESSION_ID
_CONFIRMS = ("", "not idle an hour", "too little work")
COUNTS = ("proposed", "accepted", "dropped", "expired", "withdrawn")

Reader = Callable[[str], list]  # root -> [capture.Session], the engine's (capture_fields)


def proposed_dir(root: str) -> Path:
    return memorydir.on_demand_dir(root, "project") / PROPOSED_DIR


def _state_path(root: str) -> Path:
    return memorydir._base(root, "project") / STATE_FILE


def _lock(root: str):
    return filelock.locked_in_home(memorydir._base(root, "project"))


# --- capture.json -------------------------------------------------------------------------------


def _fresh() -> dict:
    return {
        "version": 1,
        "salt": secrets.token_hex(8),
        "read": {},
        "batches": [],
        "forgotten": [],
        "counts": {k: 0 for k in COUNTS},
    }


def _read_state(root: str) -> Optional[dict]:
    """The state, a fresh one when there is none yet, or None when the file is there and cannot
    be read: then capture does nothing rather than start over and propose everything again."""
    path = _state_path(root)
    if not path.exists():
        return _fresh()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or data.get("version") != 1 or not data.get("salt"):
        return None
    for key, empty in (("read", {}), ("batches", []), ("forgotten", []), ("counts", {})):
        if not isinstance(data.get(key), type(empty)):
            data[key] = empty
    for k in COUNTS:
        data["counts"][k] = int(data["counts"].get(k) or 0)
    return data


def _write_state(root: str, state: dict) -> None:
    path = _state_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic.write_text(path, json.dumps(state, indent=1))


# --- the forgotten list -------------------------------------------------------------------------


def _hashed(state: dict, text: str) -> list:
    salt = str(state["salt"])
    words = sorted(set(_WORDS.findall(str(text or "").lower())))
    return [hashlib.sha256(f"{salt}:{w}".encode()).hexdigest()[:16] for w in words]


def _near(a: set, b: set) -> bool:
    if not a or not b:
        return False
    shared = len(a & b)
    return shared >= NEAR * len(a) and shared >= NEAR * len(b)


def _is_forgotten(state: dict, name: str, text: str) -> bool:
    words = set(_hashed(state, f"{name} {text}"))
    for entry in state["forgotten"]:
        if not isinstance(entry, dict):
            continue
        if entry.get("name") == name or _near(words, set(entry.get("words") or [])):
            return True
    return False


def _add_forgotten(state: dict, name: str, text: str, now: float) -> None:
    state["forgotten"] = [e for e in state["forgotten"] if e.get("name") != name]
    state["forgotten"].append({"name": name, "words": _hashed(state, f"{name} {text}"), "at": now})


def remember_forgotten(root: str, name: str, text: str) -> None:
    """A memory the person forgot or dropped: not proposed again for FORGOTTEN_DAYS. Never
    raises: a forget must not fail on this list."""
    try:
        with _lock(root):
            state = _read_state(root)
            if state is None:
                return
            _add_forgotten(state, name, text, time.time())
            _write_state(root, state)
    except Exception:  # noqa: BLE001
        pass


def forgotten(root: str, now: Optional[float] = None) -> list:
    """[(name, days left)] on the forgotten list, newest first."""
    now = time.time() if now is None else now
    state = _read_state(root) or {"forgotten": []}
    out = []
    for e in sorted(state["forgotten"], key=lambda e: -float(e.get("at") or 0)):
        left = FORGOTTEN_DAYS - int((now - float(e.get("at") or 0)) // _DAY)
        if left > 0 and e.get("name"):
            out.append((str(e["name"]), left))
    return out


def clear_forgotten(root: str) -> int:
    with _lock(root):
        state = _read_state(root)
        if state is None:
            return 0
        n = len(state["forgotten"])
        state["forgotten"] = []
        _write_state(root, state)
    return n


# --- proposals ----------------------------------------------------------------------------------


def _read_file(path: Path) -> tuple:
    text = path.read_text(encoding="utf-8", errors="replace")
    meta, content = memorydir.parse_memory_file(text)
    return text, meta, content


def kind_of(name: str) -> str:
    return _KIND_OF_PREFIX.get(str(name).split("-", 1)[0], "")


def _files(root: str) -> list:
    """[(path, meta, content)] of every readable proposal file, MinniCode's or not."""
    folder = proposed_dir(root)
    if not folder.is_dir() or folder.is_symlink():
        return []
    out = []
    for path in sorted(folder.glob("*.md")):
        if not memorydir.SLUG_RE.match(path.stem):
            continue
        try:
            _, meta, content = _read_file(path)
        except Exception:  # noqa: BLE001 - one bad file never hides the rest
            continue
        out.append((path, meta, content))
    return out


def not_ours(root: str) -> list:
    """The names in `.proposed/` that MinniCode did not write as they are (a program or a hand
    edit): never listed as a proposal and never accepted. A repo's `npm test` can write there,
    and a planted file listed beside
    MinniCode's own proposals would read as MinniCode's."""
    return [p.stem for p, meta, _ in _files(root) if not lifecycle.captured(meta)]


def list_open(root: str) -> list:
    """The open proposals, newest first: {name, kind, line, text, session, saved}. Only files
    MinniCode wrote as they are (`lifecycle.captured`: signed, `via: capture`); see not_ours."""
    out = []
    for path, meta, content in _files(root):
        if meta.get("name") != path.stem or not lifecycle.captured(meta):
            continue
        out.append(
            {
                "name": path.stem,
                "kind": kind_of(path.stem),
                "line": str(meta.get("description") or ""),
                "text": content.strip(),
                "session": str(meta.get("session") or ""),
                "saved": str(meta.get("saved") or ""),
            }
        )
    out.sort(key=lambda r: (r["saved"], r["name"]), reverse=True)
    return out


def _known(root: str) -> list:
    """[(name, text)] of the project tier: the index, the put-away memories and the proposals."""
    out = []
    folders = (
        memorydir.on_demand_dir(root, "project"),
        memorydir.archived_dir(root),
        proposed_dir(root),
    )
    for folder in folders:
        if not folder.is_dir():
            continue
        for path in folder.glob("*.md"):
            try:
                _, meta, content = _read_file(path)
            except Exception:  # noqa: BLE001
                out.append((path.stem, ""))
                continue
            out.append((path.stem, f"{meta.get('description', '')}\n{content}"))
    return out


def _stage(root: str, c: capture.Candidate, now: float) -> bool:
    """Write one proposal, signed. False when its name or text cannot be a memory."""
    try:
        slug = memorydir.validate_slug(c.name)
    except Exception:  # noqa: BLE001
        return False
    if memorydir.credential_reason(c.line, c.text) or memorydir.unsafe_text_reason(c.line):
        return False
    meta = {
        "name": slug,
        "description": c.line,
        "type": _TYPE[c.kind],
        "saved": datetime.fromtimestamp(now, timezone.utc).strftime("%Y-%m-%dT%H:%MZ"),
        "by": "model",
        "via": "capture",
    }
    if c.triggers:
        meta["triggers"] = ", ".join(c.triggers)
    if _SESSION_ID.match(c.session or ""):
        meta["session"] = c.session
    folder = proposed_dir(root)
    folder.mkdir(parents=True, exist_ok=True)
    from minni_code.core.config import is_reparse_point

    if is_reparse_point(folder):
        return False
    atomic.write_text(
        folder / f"{slug}.md", signing.sign(memorydir.render_memory_file(meta, c.text))
    )
    return True


def _saved_at(stamp: str) -> Optional[float]:
    try:
        return datetime.strptime(stamp, "%Y-%m-%dT%H:%MZ").replace(tzinfo=timezone.utc).timestamp()
    except ValueError:
        return None


def _expire(root: str, state: dict, now: float) -> None:
    for row in list_open(root):
        at = _saved_at(row["saved"])
        if at is not None and now - at > OPEN_DAYS * _DAY:
            try:
                (proposed_dir(root) / f"{row['name']}.md").unlink()
                state["counts"]["expired"] += 1
            except OSError:
                pass
    state["forgotten"] = [
        e
        for e in state["forgotten"]
        if isinstance(e, dict) and now - float(e.get("at") or 0) < FORGOTTEN_DAYS * _DAY
    ]


# --- at a session's start -----------------------------------------------------------------------


def at_session_start(
    root: str, sessions: Reader, test_command: str = "", now: Optional[float] = None
) -> list:
    """Propose what up to SESSIONS_PER_START earlier sessions teach, newest first. The names
    proposed. Only with `memory_capture` at "propose". Never raises: capture must not stop a
    session from starting."""
    try:
        if capture_setting.mode() != "propose":
            return []
        memorydir._refuse_reparse_memory_dir(root, "project")
        with _lock(root):
            return _run(root, sessions, test_command, time.time() if now is None else now)
    except Exception:  # noqa: BLE001
        return []


def _run(root: str, sessions: Reader, test_command: str, now: float) -> list:
    state = _read_state(root)
    if state is None:
        return []
    _expire(root, state, now)
    every = list(sessions(root))
    ids = {s.id for s in every}
    # Only the person's own clean chats confirm a project check: never a session that read
    # outside text, a child agent's, a `-p` run's or one on a provider capture does not read.
    history = [s for s in every if capture.skip_reason(s, now) in _CONFIRMS]
    read = {k: v for k, v in state["read"].items() if k in ids}
    due = [
        s
        for s in sorted(history, key=lambda s: s.id, reverse=True)
        if not capture.skip_reason(s, now) and read.get(s.id) != s.last_saved
    ][:SESSIONS_PER_START]
    known = _known(root)
    names: list = []
    for s in due:
        found = capture.candidates(s, history, root, test_command, tuple(known))
        fresh = [
            c
            for c in found.candidates
            if c.name not in names and not _is_forgotten(state, c.name, c.text)
        ]
        for c in capture.rule_pick(fresh):
            if _stage(root, c, now):
                names.append(c.name)
                known.append((c.name, c.text))
        read[s.id] = s.last_saved
    state["read"] = read
    if names:
        state["batches"] = (state["batches"] + [{"at": now, "names": names}])[-BATCHES_KEPT:]
        state["counts"]["proposed"] += len(names)
    _write_state(root, state)
    return names


def start_line(names: list) -> str:
    n = len(names)
    if not n:
        return ""
    noun = "memory" if n == 1 else "memories"
    return (
        f"Memory capture (trial) proposed {n} {noun} from earlier sessions: "
        f"{', '.join(names)}. /memory proposed to accept or drop them."
    )


# --- the person's answers -----------------------------------------------------------------------


def _open_path(root: str, name) -> Path:
    from minni_code.tools.fs import ToolError

    slug = memorydir.validate_slug(name)
    path = proposed_dir(root) / f"{slug}.md"
    if not path.is_file():
        raise ToolError(f"no proposed memory named {slug}.")
    return path


def accept(root: str, name) -> str:
    """Move a proposal into the project's memory: `by: model`, `via: capture`, `keep: yes`,
    signed. Refused when MinniCode did not write the file as it is now. Raises ToolError."""
    from minni_code.memory import memory_sources
    from minni_code.tools.fs import ToolError

    memorydir._refuse_reparse_memory_dir(root, "project")
    with _lock(root):
        path = _open_path(root, name)
        text, meta, content = _read_file(path)
        if signing.key() is not None and not signing.verify(text):
            raise ToolError(
                f"{path.stem} was changed outside MinniCode, so it is not accepted; drop it."
            )
        if not lifecycle.captured(meta):
            raise ToolError(f"{path.stem} is not a proposal from memory capture; drop it.")
        saved = memorydir.on_demand_dir(root, "project") / path.stem
        if saved.with_suffix(".md").exists() or memorydir.archived_path(root, path.stem).exists():
            raise ToolError(f"a memory named {path.stem} is already saved; drop the proposal.")
        triggers = [t.strip() for t in str(meta.get("triggers") or "").split(",") if t.strip()]
        said = memorydir.write_memory(
            root,
            path.stem,
            meta["description"],
            meta["type"],
            content,
            triggers=triggers or None,
            scope="project",
            origin=memorydir.Origin(
                by="model", session=str(meta.get("session") or ""), via="capture"
            ),
            level=memory_sources.level(),
            keep=True,
        )
        path.unlink()
        state = _read_state(root)
        if state is not None:
            state["counts"]["accepted"] += 1
            _write_state(root, state)
    return f"accepted {path.stem}: {said}; it stays until you forget it"


def drop(root: str, name) -> str:
    """Remove a proposal, and keep it from being proposed again for FORGOTTEN_DAYS."""
    with _lock(root):
        path = _open_path(root, name)
        try:
            _, meta, content = _read_file(path)
            words = f"{meta.get('description', '')} {content}"
        except Exception:  # noqa: BLE001 - a broken proposal is still dropped
            words = ""
        path.unlink()
        state = _read_state(root)
        if state is not None:
            _add_forgotten(state, path.stem, words, time.time())
            state["counts"]["dropped"] += 1
            _write_state(root, state)
    return f"dropped {path.stem}; it is not proposed again for {FORGOTTEN_DAYS} days"


def last_batch(root: str) -> list:
    """The last batch's proposals that are still open: what undo would withdraw."""
    state = _read_state(root)
    if state is None or not state["batches"]:
        return []
    folder = proposed_dir(root)
    names = state["batches"][-1].get("names") or []
    return [n for n in names if memorydir.SLUG_RE.match(str(n)) and (folder / f"{n}.md").is_file()]


def undo(root: str) -> str:
    """Withdraw the last batch's proposals that are still open."""
    with _lock(root):
        state = _read_state(root)
        if state is None or not state["batches"]:
            return "nothing to undo: memory capture has proposed nothing yet."
        batch = state["batches"].pop()
        gone = []
        for name in batch.get("names") or []:
            path = proposed_dir(root) / f"{name}.md"
            if memorydir.SLUG_RE.match(str(name)) and path.is_file():
                path.unlink()
                gone.append(name)
        state["counts"]["withdrawn"] += len(gone)
        _write_state(root, state)
    if not gone:
        return (
            "the last batch has no open proposals left; accepted ones stay (/forget removes one)."
        )
    return f"withdrew {len(gone)} proposal{'' if len(gone) == 1 else 's'}: {', '.join(gone)}"
