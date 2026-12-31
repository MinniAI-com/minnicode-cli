"""
Session persistence: the conversation is written to disk after every turn
so a closed terminal, a crash or a Ctrl+C at the prompt never loses the
context that was built up. `minni --continue` picks up the latest session
for the current working root; `minni --resume <id>` picks a specific one.

One JSON file per session under <root>/.minni_code/sessions/. Nothing here is
sent anywhere; it is the same message list the backend already saw.
"""

import hashlib
import json
import os
import re
import secrets
import time
from pathlib import Path
from typing import Optional

from minni_code.core import atomic, filelock
from minni_code.core.config import USER_CONFIG_DIR
from minni_code.engine import lineage

SESSIONS_DIR = USER_CONFIG_DIR / "sessions"
MAX_SESSIONS_KEPT = 50

# YYYYmmdd-HHMMSS plus four random characters. The suffix exists because two
# sessions started in the same second produced the same id and silently
# overwrote each other's transcript; the strict shape exists
# because the id is used to build a file path.
# 4 to 8 hex chars: older ids carry 4 (token_hex(2)), which collided about
# once in 50 draws inside one second; new ids carry 8.
_SESSION_ID = re.compile(r"^\d{8}-\d{6}(?:-[a-z0-9]{4,8})?$")


def new_session_id() -> str:
    return time.strftime("%Y%m%d-%H%M%S") + "-" + secrets.token_hex(4)


def valid_session_id(session_id: str) -> bool:
    return bool(_SESSION_ID.match(str(session_id or "")))


def _path(session_id: str, sessions_dir: Path) -> Path:
    # A session id reaches this from a filename, a CLI flag, or the "id" field
    # inside a session file: '../../escaped' wrote outside the sessions
    # directory entirely before this check.
    if not valid_session_id(session_id):
        raise ValueError(f"Invalid session id {session_id!r}")
    return sessions_dir / f"{session_id}.json"


class SavedElsewhere(Exception):
    """Another window saved this conversation since this process read or wrote it."""


KNOWN_KEY = "read_as"  # a Known in what load returns; never in a file


class Known:
    """A session's file as one window last read or wrote it: its time, size and number on the
    disk, and what it held. Two windows with one conversation would write over each other
    otherwise."""

    def __init__(self) -> None:
        self.on_disk: Optional[tuple] = None
        self.held = ""

    @staticmethod
    def look(path: Path) -> tuple:
        found = os.stat(path)
        return found.st_mtime_ns, found.st_size, found.st_ino

    @staticmethod
    def digest(text: str) -> str:
        return hashlib.sha256(text.encode("utf-8", "surrogatepass")).hexdigest()

    def note(self, on_disk: tuple, text: str) -> None:
        self.on_disk, self.held = on_disk, self.digest(text)

    def refuse_if_changed(self, path: Path) -> None:
        try:
            if self.on_disk is None or self.look(path) == self.on_disk:
                return
            # Copied, or touched by a backup: the same words are the same conversation.
            same = self.digest(path.read_text(encoding="utf-8")) == self.held
        except (OSError, ValueError):
            return  # taken away, or not to be read: writing it loses nothing
        if not same:
            raise SavedElsewhere(path.stem)


def go_on_apart(session_id: str) -> str:
    """A new id for this window's own copy of a conversation, with its title and its agents."""
    new = new_session_id()
    if session_id in _TITLES:
        _TITLES[new] = _TITLES[session_id]
    lineage.seed(new, lineage.saved(session_id))
    return new


# The title a session was first given, by id: kept through /compact, which drops the message
# it came from (otherwise a session's title became /init's own instruction).
_TITLES: dict = {}


def _title(session_id: str, messages: list, path: Path) -> str:
    known = _TITLES.get(session_id)
    if known:
        return known
    title = ""
    try:  # a resumed session: the title it was saved with
        title = str(json.loads(path.read_text(encoding="utf-8")).get("title") or "")
    except (OSError, ValueError, AttributeError):
        pass
    if not title:
        from minni_code.engine import transcript  # late: the terminal's screen comes with it

        for message in messages:
            if message.get("role") == "user":
                title = transcript.user_title(message.get("content"))
                if title:
                    break
    if title:
        _TITLES[session_id] = title
    return title


def _turns(messages: list) -> int:
    """Your turns: user messages other than the ENVIRONMENT turn MinniCode adds (it counted as
    one of yours, so a session resumed as "2 earlier turn(s)" after one)."""
    from minni_code.memory import loader

    return sum(1 for m in messages if m.get("role") == "user" and not loader.is_environment_turn(m))


_HEAD_MAX = 4096  # a HEAD or a worktree's .git file is one short line; more is not git's


def _read_short(path: Path) -> str:
    with open(path, encoding="utf-8", errors="replace") as f:
        return f.read(_HEAD_MAX).strip()


def branch_of(root) -> str:
    """The branch checked out at `root` (or the repo above it), read from git's own HEAD file
    with no git process, as save runs at every step: "" for a folder outside a repo, a detached
    HEAD, or anything unreadable. A worktree's `.git` is a file naming its gitdir. Never raises."""
    try:
        text = str(root or "")
        if not text:
            return ""
        here = Path(text)
        for folder in (here, *here.parents):
            dotgit = folder / ".git"
            if dotgit.is_dir():
                head = dotgit / "HEAD"
            elif dotgit.is_file():
                line = _read_short(dotgit)
                if not line.startswith("gitdir:"):
                    return ""
                gitdir = Path(line[len("gitdir:") :].strip())
                head = (gitdir if gitdir.is_absolute() else folder / gitdir) / "HEAD"
            else:
                continue
            ref = _read_short(head)
            prefix = "ref: refs/heads/"
            return ref[len(prefix) :].strip() if ref.startswith(prefix) else ""
        return ""
    except Exception:  # noqa: BLE001 - a save never fails because of its branch
        return ""


def save(
    session_id: str,
    cfg,
    messages: list[dict],
    usage: dict,
    sessions_dir: Optional[Path] = None,
    calls: Optional[list] = None,
    interrupted_at: int = 0,
    interrupted: Optional[dict] = None,
    capture: Optional[dict] = None,
    delivered: Optional[list] = None,
    known_files: Optional[dict] = None,
    typed_here: bool = True,
    known: Optional[Known] = None,
) -> Path:
    sessions_dir = sessions_dir or SESSIONS_DIR
    sessions_dir.mkdir(parents=True, exist_ok=True)
    payload = {
        "id": session_id,
        "root": cfg.root,
        "provider": cfg.provider,
        "model": cfg.model,
        "branch": branch_of(cfg.root),
        "updated": time.strftime("%Y-%m-%d %H:%M:%S"),
        "turns": _turns(messages),
        "usage": usage,
        "messages": messages,
    }
    path = _path(session_id, sessions_dir)
    title = _title(session_id, messages, path)
    if title:
        payload["title"] = title
    if calls:
        payload["calls"] = calls
    # What a later capture reads (engine/capture_fields.py): MinniCode's record of the session,
    # never the model's, never changed by compaction, and never sent anywhere.
    if capture is not None:
        payload["capture"] = capture
        # How it ran (a chat, -p, a child agent): capture learns from a chat only.
        from minni_code.engine import capture_fields

        payload[capture_fields.RUN_KEY] = capture_fields.run_kind(typed_here)
    # The saved memories this session already delivered on their triggers (memory/delivery.py),
    # so a resume does not deliver them again. Labels only, never a memory's text.
    if delivered:
        payload["memory_delivered"] = delivered
    # The files it read or wrote itself, each with a digest of what it saw
    # (AutoApprove.known_files): a resume may replace these while they still hold that.
    if known_files is not None:
        payload["known_files"] = known_files
    # Saved inside a running turn: if the next save never comes, the turn was cut (a crash, a
    # closed window) at this step, and cut_turn.mend says so on the next start.
    if interrupted_at:
        payload["interrupted_at_step"] = int(interrupted_at)
        payload.update(interrupted or {})
    # The agents that worked and their times (lineage.py), for a front end's summary; never sent
    # to the model.
    found = lineage.saved(session_id)
    if found:
        payload["lineage"] = found
    text = json.dumps(payload, indent=1)
    with filelock.locked(sessions_dir / "sessions"):
        if known is not None:
            known.refuse_if_changed(path)
        new = not path.exists()
        atomic.write_text(path, text)  # a crash never leaves half a file
        if known is not None:
            known.note(known.look(path), text)
    if new:  # saved after every call: the other sessions' files are read once, not each time
        _prune(sessions_dir)
    return path


def load(session_id: str, sessions_dir: Optional[Path] = None) -> dict:
    sessions_dir = sessions_dir or SESSIONS_DIR
    path = _path(session_id, sessions_dir)
    if not path.is_file():
        raise FileNotFoundError(f"No session '{session_id}' under {sessions_dir}")
    on_disk = Known.look(path)  # before it is read: a save between the two counts as another's
    text = path.read_text(encoding="utf-8")
    data = json.loads(text)
    if not isinstance(data, dict):
        raise ValueError(f"Session file '{path.name}' is not a session object")
    data["id"] = path.stem  # trust the filename, not the contents
    data[KNOWN_KEY] = Known()
    data[KNOWN_KEY].note(on_disk, text)
    # Kept for the next save of this session, so reopening a chat never drops its lineage.
    try:
        lineage.seed(data["id"], data.get("lineage"))
    except Exception:  # noqa: BLE001 - a broken lineage never stops a chat listing or loading
        pass
    return data


def _worktree(root) -> str:
    """The folder's name when `root` is in a project's .minnicode/worktrees, else ""."""
    parts = [p.lower() for p in Path(str(root or "")).parts]
    for i in range(len(parts) - 2):
        if parts[i] == ".minnicode" and parts[i + 1] == "worktrees":
            return parts[i + 2]
    return ""


def is_agents(data: dict) -> bool:
    """A saved session of a child agent, not the developer's: listed among them, they would push
    real sessions out. It ran in a worktree, and its file says that no person typed in it. The
    developer's own "New task on a branch" is in a worktree too, and is not hidden with the
    agents, or a closed one could not be found again."""
    from minni_code.engine import capture_fields

    folder = _worktree(data.get("root"))
    if not folder:
        return False
    run = data.get(capture_fields.RUN_KEY)
    return agent_folder(folder) or bool(run) and run not in capture_fields.PERSONS


def agent_folder(name: str) -> bool:
    """A worktree of this name is an agent's: a /spawn run's (r_<id>), or one that the program
    which started this engine knows as its own."""
    from minni_code import extensions
    from minni_code.workspace import worktrees

    return bool(worktrees.AGENT_FOLDER.match(name)) or extensions.current().agent_folder(name)


def list_sessions(
    sessions_dir: Optional[Path] = None, limit: int = 10, children: bool = False
) -> list[dict]:
    """Newest first; each entry has id, root, updated, turns, provider, model, branch ("" in a
    older session file, which has none). A child agent's
    own session is left out unless `children`."""
    sessions_dir = sessions_dir or SESSIONS_DIR
    if not sessions_dir.is_dir():
        return []
    out = []
    for path in sessions_dir.glob("*.json"):
        if not valid_session_id(path.stem):
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(data, dict):
            continue
        if not children and is_agents(data):
            continue
        entry = {k: data.get(k) for k in ("root", "updated", "turns", "provider", "model")}
        entry["branch"] = str(data.get("branch") or "")
        # The id comes from the FILENAME, never from the file's own contents:
        # the two can disagree, and only one of them is a real path.
        entry["id"] = path.stem
        out.append(entry)
    out.sort(key=lambda s: s.get("id") or "", reverse=True)
    return out[:limit]


SEARCH_QUERY_MAX = 200
SEARCH_LIMIT_MAX = 50
SNIPPET_CHARS = 120


def saved_title(data: dict) -> str:
    """A saved session's title: the one it was saved with, else its first real user message."""
    title = str(data.get("title") or "")
    if title:
        return title
    from minni_code.engine import transcript  # late: the terminal's screen comes with it

    for message in data.get("messages") or []:
        if isinstance(message, dict) and message.get("role") == "user":
            title = transcript.user_title(message.get("content"))
            if title:
                return title
    return ""


def _searchable_texts(messages: list) -> list[str]:
    """What a search reads of a conversation: your messages and the model's replies, as the
    transcript shows them. Never a tool call or result, which can hold a file's contents, nor
    the ENVIRONMENT turn or the memory files delivered inside a message, which are MinniCode's."""
    from minni_code.engine import nudges, transcript
    from minni_code.memory import loader

    texts = []
    for message in messages:
        if not isinstance(message, dict) or message.get("role") not in ("user", "assistant"):
            continue
        content = message.get("content")
        if loader.is_environment_turn(message) or (
            isinstance(content, str)
            and (nudges.is_nudge(content) or content.strip() == loader.ENV_ACK)
        ):
            continue
        if isinstance(content, str):
            parts = [content]
        elif isinstance(content, list):
            parts = [
                p.get("text")
                for p in content
                if isinstance(p, dict)
                and p.get("type") == "text"
                and isinstance(p.get("text"), str)
            ]
        else:
            continue
        for part in parts:
            text = transcript.user_text(part) if message["role"] == "user" else part
            if text.strip():
                texts.append(text)
    return texts


def _snippet(text: str, at: int, length: int) -> str:
    """About SNIPPET_CHARS of `text` around the match at `at`, on one line, with "..." where it
    was cut."""
    from minni_code.cli import ui

    start = max(0, at - (SNIPPET_CHARS - length) // 3)
    end = min(len(text), start + SNIPPET_CHARS)
    start = max(0, end - SNIPPET_CHARS)
    piece = " ".join(ui.sanitize(text[start:end]).split())
    return ("..." if start > 0 else "") + piece + ("..." if end < len(text) else "")


def search(query: str, limit: int = 20, sessions_dir: Optional[Path] = None) -> list[dict]:
    """Saved sessions whose title or messages hold every word of `query`, ignoring case, newest
    first: the sessions list_sessions lists, each with a snippet around the first word's first
    match in a message (empty when only the title matched). An app's Ctrl+K palette asks it,
    since the page cannot read session files."""
    words = str(query or "").strip()[:SEARCH_QUERY_MAX].lower().split()
    if not words:
        return []
    try:
        limit = max(1, min(int(limit), SEARCH_LIMIT_MAX))
    except (TypeError, ValueError):
        limit = SEARCH_LIMIT_MAX
    sessions_dir = sessions_dir or SESSIONS_DIR
    hits = []
    for entry in list_sessions(sessions_dir, limit=MAX_SESSIONS_KEPT):
        try:
            data = load(entry["id"], sessions_dir)
            title = saved_title(data)
            messages = data.get("messages")
            texts = _searchable_texts(messages if isinstance(messages, list) else [])
            turns = int(entry.get("turns") or 0)
        except (OSError, ValueError, AttributeError, TypeError):
            continue  # a file that does not load is not a hit, nor a reason to fail the search
        lowered = [title.lower()] + [t.lower() for t in texts]
        if not all(any(w in t for t in lowered) for w in words):
            continue
        snippet = ""
        for text, low in zip(texts, lowered[1:], strict=True):
            at = low.find(words[0])
            if at >= 0:
                snippet = _snippet(text, at, len(words[0]))
                break
        hits.append(
            {
                "id": entry["id"],
                "root": str(entry.get("root") or ""),
                "title": title,
                "updated": str(entry.get("updated") or ""),
                "turns": turns,
                "snippet": snippet,
            }
        )
        if len(hits) >= limit:
            break
    return hits


def latest_for_root(root: str, sessions_dir: Optional[Path] = None) -> Optional[dict]:
    sessions_dir = sessions_dir or SESSIONS_DIR
    root_norm = os.path.normcase(os.path.realpath(root))
    for entry in list_sessions(sessions_dir, limit=MAX_SESSIONS_KEPT):
        if entry.get("root") and os.path.normcase(os.path.realpath(entry["root"])) == root_norm:
            return load(entry["id"], sessions_dir)
    return None


def _prune(sessions_dir: Path) -> None:
    """Keeps the newest MAX_SESSIONS_KEPT of the developer's sessions and, apart, of child
    agents' sessions, so the agents never push the developer's own sessions out."""
    from minni_code.engine import capture_fields

    files = sorted(sessions_dir.glob("*.json"), key=lambda p: p.name, reverse=True)
    if len(files) <= MAX_SESSIONS_KEPT:
        return  # nothing to prune, and no file read on every save
    mine, agents, pictures, unread = [], [], {}, False
    for path in files:
        try:
            text = path.read_text(encoding="utf-8")
            pictures[path] = set(_PICTURE.findall(text))
            data = json.loads(text)
        except (OSError, ValueError):
            data, unread = None, True
        data = data if isinstance(data, dict) else {}
        # A file saved before it said how it ran, in a worktree, may be an agent's: counted apart,
        # it pushes none of the developer's out.
        unknown = _worktree(data.get("root")) and not data.get(capture_fields.RUN_KEY)
        (agents if unknown or is_agents(data) else mine).append(path)
    for stale in mine[MAX_SESSIONS_KEPT:] + agents[MAX_SESSIONS_KEPT:]:
        try:
            stale.unlink()
            pictures.pop(stale, None)
        except OSError:
            pass
    if not unread:  # what a file that cannot be read names is not known
        _drop_pictures(sessions_dir, set().union(*pictures.values()))


# A picture's name in MinniCode's own folder (engine/attachments.py), by what is in it, so two
# conversations can have the same one.
_PICTURE = re.compile(r"(?:pasted-[0-9a-f]{12}|[0-9a-f]{16})\.(?:png|jpe?g|gif|webp)")
# One that is newer may be in a conversation that runs and is not saved, or not yet.
_PICTURE_KEPT_S = 24 * 3600


def _drop_pictures(sessions_dir: Path, named: set, only: Optional[set] = None) -> None:
    """The pictures no saved conversation names any more, or of these `only`."""
    try:
        found = list((sessions_dir.parent / "attachments").iterdir())
    except OSError:
        return
    for picture in found:
        if not _PICTURE.fullmatch(picture.name) or picture.name in named:
            continue
        try:
            old = time.time() - picture.stat().st_mtime > _PICTURE_KEPT_S
            if picture.name in only if only is not None else old:
                picture.unlink()
        except OSError:
            pass


def delete(session_id: str, sessions_dir: Optional[Path] = None) -> None:
    """Take one saved conversation away, and the pictures only it had. ValueError and OSError as
    from _path and unlink."""
    sessions_dir = sessions_dir or SESSIONS_DIR
    path = _path(session_id, sessions_dir)
    had = set(_PICTURE.findall(path.read_text(encoding="utf-8", errors="replace")))
    path.unlink()
    if had:
        try:
            others = [p.read_text(encoding="utf-8") for p in sessions_dir.glob("*.json")]
        except (OSError, ValueError):
            return
        _drop_pictures(sessions_dir, set(_PICTURE.findall("\n".join(others))), only=had)
