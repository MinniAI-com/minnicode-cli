"""Which files of the project a command or an MCP tool changed, and what they held before it.

Neither says what it writes, so git is asked just before it runs and just after. A file git calls
changed or untracked has text no commit holds, so it is read before the command and kept in memory;
one that is as its commit has it needs no copy, since git still holds it. Git is only read: nothing
is staged, stashed or committed, and nothing is written in the project.

What is not seen: files outside the project, files git ignores, the folders tools fill
(node_modules, .venv), a folder inside with a git of its own, and what a program that was left
running writes later. What is seen and not kept (too large, a secrets file) is named with the
reason.
"""

from __future__ import annotations

import hashlib
import os
import secrets
import stat
import subprocess
import time
from dataclasses import dataclass, field
from typing import Optional

from minni_code.core import tool_records
from minni_code.engine.history import GONE, Change, _state_of, named
from minni_code.tools import git, shell
from minni_code.tools.fs import NOISE_DIRS, ToolError, _resolve, file_key, is_secret_path

# One file, everything kept for one command, and how many files are read for it. The others are
# still looked at, so one that changes is named.
MAX_FILE_BYTES = 5 * 1024 * 1024
MAX_KEPT_BYTES = 50 * 1024 * 1024
MAX_FILES = 2_000
# A project git cannot list in this time is left out for the rest of the session: this runs twice
# around every command.
GIT_SECONDS = 5
# A file changed this close to a look may change again within one tick of its clock, so its times
# alone do not say that it is the same (git's own rule for its index).
_JUST_NOW = 2_000_000_000

# Never the person's text. `build` and `dist` can be, so they count when git does not ignore them.
_FILLED_BY_TOOLS = NOISE_DIRS - {"build", "dist"}

TOO_LARGE = f"larger than {MAX_FILE_BYTES // (1024 * 1024)} MB"
TOO_MUCH = f"more than {MAX_KEPT_BYTES // (1024 * 1024)} MB to keep at once"
TOO_MANY = f"more than {MAX_FILES:,} files at once"
SECRET = "a secrets file, which MinniCode never opens"
NOT_A_FILE = "a link or a folder with its own git"
NOT_READ = "MinniCode could not read it"
NOT_OURS = "in a place MinniCode never writes"

NO_GIT = "This folder has no git"
IGNORED = "Git ignores this folder"
HOSTILE = "This project's own git config names a program for git to run"
SLOW = "This project is too large to check around each command"


@dataclass
class _Held:
    """One file git has no copy of, as it is before the command."""

    stamp: Optional[tuple]  # what its folder says of it; None: it is not there
    data: Optional[bytes] = None
    why: str = ""  # why its bytes are not kept
    mode: Optional[int] = None
    sure: bool = False  # it had been left alone long enough for `stamp` to be proof


@dataclass
class Look:
    """The project just before a command."""

    root: str
    head: str
    at: int
    held: dict = field(default_factory=dict)  # path: _Held
    inner: set = field(default_factory=set)  # folders with a git of their own


@dataclass
class Found:
    """What changed while a command ran. Paths start at the project, with forward slashes."""

    changes: list = field(default_factory=list)  # Change: /undo can put these back
    lost: list = field(default_factory=list)  # (path, why not)
    new: set = field(default_factory=set)
    deleted: set = field(default_factory=set)
    in_git: list = field(default_factory=list)  # another commit is checked out, and they are its
    head: str = ""  # the commit before, when `in_git` has any


class NotSeen(Exception):
    """Nothing can be said about what a command changes here. The text says why."""


def _full(root: str, path: str) -> str:
    return os.path.join(root, *path.split("/"))


def _lstat(root: str, path: str) -> Optional[os.stat_result]:
    try:
        return os.lstat(_full(root, path))
    except (OSError, ValueError):
        return None


def _stamp(st: Optional[os.stat_result]) -> Optional[tuple]:
    return st and (st.st_size, st.st_mtime_ns, st.st_ctime_ns, st.st_ino)


def _touched(st: os.stat_result) -> int:
    """When the file was last written, or (not on Windows) moved or linked here."""
    return max(st.st_mtime_ns, st.st_ctime_ns)


def _place(root: str) -> str:
    """Where `root` is inside its repository: "" at the top, else "sub/folder/"."""
    here = top = os.path.realpath(root)
    while not os.path.lexists(os.path.join(top, ".git")):
        above = os.path.dirname(top)
        if above == top:
            raise NotSeen(NO_GIT)
        top = above
    rel = os.path.relpath(here, top).replace("\\", "/")
    return "" if rel == "." else rel + "/"


def _git(root: str, args: list, given: Optional[bytes] = None) -> subprocess.CompletedProcess:
    try:
        return git.run_bytes(root, args, GIT_SECONDS, given)
    except subprocess.TimeoutExpired:
        raise NotSeen(SLOW) from None
    except git.HostileRepo:
        raise NotSeen(HOSTILE) from None
    except (ToolError, OSError, ValueError) as e:
        raise NotSeen(str(e).rstrip(".")) from None


def _paths(listing: bytes, prefix: str) -> list:
    names = [os.fsdecode(name) for name in listing.split(b"\0") if name]
    return [name[len(prefix) :] for name in names if name.startswith(prefix)]


def _status(root: str) -> tuple[str, dict, list]:
    """(the commit checked out, {path: (blob, mode) as that commit has it} for every tracked file
    that differs from it, the untracked files)."""
    prefix = _place(root)
    if prefix and _git(root, ["check-ignore", "-q", "."]).returncode == 0:
        raise NotSeen(IGNORED)
    done = _git(
        root,
        ["status", "--porcelain=v2", "--branch", "-z", "--untracked-files=all"]
        + ["--no-renames", "--no-ahead-behind", "--", "."],
    )
    if done.returncode != 0:
        said = done.stderr.decode("utf-8", "replace").strip()
        raise NotSeen(said.splitlines()[0].rstrip(".") if said else NO_GIT)
    head, tracked, untracked = "", {}, []
    for entry in done.stdout.split(b"\0"):
        kind, _, rest = entry.partition(b" ")
        if kind == b"#" and rest.startswith(b"branch.oid "):
            head = rest.split(b" ")[1].decode("ascii", "replace")
        elif kind == b"?":
            untracked += _paths(rest, prefix)
        elif kind in (b"1", b"u"):
            # XY, submodule, then the modes and the blobs: of a conflict, "ours" is the commit's.
            ours = kind == b"u"
            fields = rest.split(b" ", 9 if ours else 7)
            mode, blob = (fields[3], fields[7]) if ours else (fields[2], fields[5])
            for path in _paths(fields[-1], prefix):
                if not fields[1].startswith(b"S"):
                    tracked[path] = (blob.decode("ascii", "replace"), int(mode, 8))
    untracked = [p for p in untracked if not _FILLED_BY_TOOLS.intersection(p.split("/")[:-1])]
    return head, tracked, [p for p in untracked if p not in tracked]


def _originals(root: str, blobs: dict) -> dict:
    """{path: its bytes as a checkout writes them} for {path: blob}: with the line endings and
    filters of this project's settings, which is what the file held before."""
    if not blobs:
        return {}
    git._refuse_hostile_config(root)  # a filter named in the project's own config is a program
    ask = "".join(f"{blob}\n" for blob in blobs.values()).encode()
    sizes = _git(root, ["cat-file", "--batch-check"], ask).stdout.split(b"\n")
    wanted, room = [], MAX_KEPT_BYTES
    for (path, blob), line in zip(blobs.items(), sizes, strict=False):
        size = int(line.split()[-1]) if line.split()[1:2] == [b"blob"] else MAX_FILE_BYTES + 1
        if size <= MAX_FILE_BYTES and size <= room and "\n" not in path:
            wanted.append((path, blob))
            room -= size
    # git gives the size from before the filters, so it cannot say where a file ends: a question
    # nobody else can know is asked after each, and its answer marks the end.
    mark = secrets.token_hex(16)
    asked = b"".join(
        blob.encode() + b" " + os.fsencode(path) + b"\n" + f"{mark} x\n".encode()
        for path, blob in wanted
    )
    parts = _git(root, ["cat-file", "--batch", "--filters"], asked).stdout.split(
        f"\n{mark} missing\n".encode()
    )
    if len(parts) != len(wanted) + 1:
        return {}
    return {path: part.partition(b"\n")[2] for (path, _), part in zip(wanted, parts, strict=False)}


class Watch:
    """One session's looks. What was read for one command is kept for the next, so a file that did
    not change is read once."""

    def __init__(self):
        self._read: dict = {}  # path: _Held
        self._slow = False
        self.told = False  # the person was told once that nothing is seen here

    def before(self, root: str) -> Look:
        """Raises NotSeen when git cannot say what a command changes here."""
        if self._slow:
            raise NotSeen(SLOW)
        try:
            head, tracked, untracked = _status(root)
        except NotSeen as e:
            self._slow = str(e) == SLOW
            raise
        look = Look(root, head, time.time_ns())
        names = [*tracked, *(p for p in untracked if not p.endswith("/"))]
        look.inner = {p for p in untracked if p.endswith("/")}
        room = MAX_KEPT_BYTES
        for path in names[:MAX_FILES]:
            held = look.held[path] = self._hold(root, path, room, look.at)
            room -= len(held.data or b"")
        for path in names[MAX_FILES:]:
            st = _lstat(root, path)
            sure = st is None or look.at - _touched(st) > _JUST_NOW
            look.held[path] = _Held(_stamp(st), why=TOO_MANY, sure=sure)
        self._read = {path: held for path, held in look.held.items() if held.data is not None}
        return look

    def _hold(self, root: str, path: str, room: int, now: int) -> _Held:
        st = _lstat(root, path)
        if st is None:
            return _Held(None)
        stamp, sure = _stamp(st), now - _touched(st) > _JUST_NOW
        if not stat.S_ISREG(st.st_mode):
            return _Held(stamp, why=NOT_A_FILE, sure=sure)
        if is_secret_path(path):
            return _Held(stamp, why=SECRET, sure=sure)
        if st.st_size > MAX_FILE_BYTES:
            return _Held(stamp, why=TOO_LARGE, sure=sure)
        if st.st_size > room:
            return _Held(stamp, why=TOO_MUCH, sure=sure)
        mode, was = stat.S_IMODE(st.st_mode), self._read.get(path)
        if was is not None and was.sure and was.stamp == stamp:
            return _Held(stamp, was.data, mode=mode, sure=True)
        try:
            with open(_full(root, path), "rb") as f:
                return _Held(stamp, f.read(), mode=mode, sure=sure)
        except OSError:
            return _Held(stamp, why=NOT_READ, sure=sure)

    def after(self, look: Look) -> Found:
        """What changed since `look`."""
        found = Found()
        head, tracked, untracked = _status(look.root)
        moved = head != look.head
        for path, held in look.held.items():
            self._compare(look, found, path, held)
        clean, fresh = {}, []
        for path, (blob, mode) in tracked.items():
            if path in look.held:
                continue
            if moved and not self._recent(look, path):
                continue  # the commit changed under it, and nobody wrote in the file
            if not blob.strip("0"):
                fresh.append(path)
            elif stat.S_ISREG(mode):
                clean[path] = (blob, stat.S_IMODE(mode))
            else:
                self._lose(look, found, path, NOT_A_FILE)
        fresh += [
            p
            for p in untracked
            if p not in look.held and p not in look.inner and self._recent(look, p)
        ]
        self._from_git(look, found, clean)
        for path in fresh:
            why = TOO_MANY if len(fresh) > MAX_FILES else ""
            self._compare(look, found, path, _Held(None, why=why))
        if moved and set(look.head) <= set("0123456789abcdef"):
            self._in_git(look, found, head)
        return found

    @staticmethod
    def _recent(look: Look, path: str) -> bool:
        """Written, moved here or deleted since the look: not one that git only lists anew,
        because it was ignored or committed until now."""
        st = _lstat(look.root, path.rstrip("/"))
        return st is None or _touched(st) > look.at - _JUST_NOW

    def _from_git(self, look: Look, found: Found, clean: dict) -> None:
        """Files that were as their commit has them, and are not any more."""
        many = len(clean) > MAX_FILES
        try:
            held = {} if many else _originals(look.root, {p: b for p, (b, _) in clean.items()})
        except (NotSeen, ToolError, subprocess.SubprocessError):
            held = {}
        for path, (_blob, mode) in clean.items():
            data = held.get(path)
            why = TOO_MANY if many else SECRET if is_secret_path(path) else ""
            why = why or ("" if data is not None else TOO_LARGE)
            before = _Held((), None if why else data, why, 0o755 if mode & 0o100 else None)
            self._compare(look, found, path, before)

    def _compare(self, look: Look, found: Found, path: str, held: _Held) -> None:
        """Add `path` to what was found when it no longer holds what it held."""
        st = _lstat(look.root, path)
        if held.stamp == _stamp(st) and (held.sure or held.data is None):
            return
        if held.why:
            self._lose(look, found, path, held.why, was_there=held.stamp is not None)
            return
        there, secret = held.stamp is not None, is_secret_path(path)
        if st is not None and (secret or not stat.S_ISREG(st.st_mode)):
            why = SECRET if secret else NOT_A_FILE
            self._lose(look, found, path, why, was_there=there)
            return
        if not there and st is not None and st.st_size > MAX_FILE_BYTES:
            self._lose(look, found, path, TOO_LARGE, was_there=False)
            return
        try:
            now = GONE if st is None else self._digest(look, path)
        except OSError:
            self._lose(look, found, path, NOT_READ, was_there=there)
            return
        if now == _state_of(held.data):
            return
        if not self._reachable(look, path):
            self._lose(look, found, path, NOT_OURS, was_there=there)
            return
        found.changes.append(Change(look.root, path, held.data, now, held.mode, by_command=True))
        self._name(found, path, held.stamp is not None, st is not None)

    def _lose(self, look: Look, found: Found, path: str, why: str, was_there: bool = True) -> None:
        found.lost.append((path, why))
        self._name(found, path, was_there, _lstat(look.root, path.rstrip("/")) is not None)

    @staticmethod
    def _name(found: Found, path: str, was_there: bool, is_there: bool) -> None:
        if not was_there:
            found.new.add(path)
        elif not is_there:
            found.deleted.add(path)

    @staticmethod
    def _reachable(look: Look, path: str) -> bool:
        """/undo writes through the file tools' own check, so what that refuses is not promised."""
        try:
            _resolve(look.root, path)
        except (ToolError, OSError):
            return False
        return True

    @staticmethod
    def _digest(look: Look, path: str) -> str:
        found = hashlib.sha256()
        with open(_full(look.root, path), "rb") as f:
            while chunk := f.read(1 << 20):
                found.update(chunk)
        return found.hexdigest()

    def _in_git(self, look: Look, found: Found, head: str) -> None:
        """The files a checkout, a pull or a commit took to another commit. Git has both versions,
        and old bytes put back would write one branch over another, so /undo leaves them."""
        listed = _git(
            look.root,
            ["diff", "--name-only", "-z", "--no-renames", look.head, head, "--", "."],
        )
        if listed.returncode != 0:
            return
        known = {c.path for c in found.changes} | {path for path, _ in found.lost}
        names = [p for p in _paths(listed.stdout, _place(look.root)) if p not in known]
        found.in_git = [p for p in names if p not in look.held and self._recent(look, p)]
        found.head = look.head


# -- what the person reads --------------------------------------------------------------------


def by_reason(lost: list) -> dict:
    """{why: [paths]} for (path, why) pairs, in their order."""
    out: dict = {}
    for path, why in lost:
        out.setdefault(why, []).append(path)
    return out


def lines(found: Found, can_undo: bool = True) -> list[str]:
    """What the screen says after the command, or nothing when no file changed."""
    said = []
    paths = [c.path for c in found.changes]
    kinds = (
        ("changed", [p for p in paths if p not in found.new and p not in found.deleted]),
        ("new", [p for p in paths if p in found.new]),
        ("deleted", [p for p in paths if p in found.deleted]),
    )
    if paths:
        listed = "; ".join(f"{kind}: {named(names)}" for kind, names in kinds if names)
        back = f" /undo puts {'it' if len(paths) == 1 else 'them'} back." if can_undo else ""
        said.append(f"While it ran, {listed}.{back}")
    for why, names in by_reason(found.lost).items():
        tail = f", and /undo cannot put that back: {why}" if can_undo else ""
        said.append(f"While it ran, also changed: {named(names)}{tail}.")
    if found.in_git:
        said.append(
            f"Git is on another commit now, which changed {named(found.in_git)}. /undo leaves "
            f"that to git: the commit before was {found.head[:9]}."
            if can_undo
            else f"Git is on another commit now, which changed {named(found.in_git)}."
        )
    return said


def not_seen(why: str) -> str:
    """Said once a session, at the first command that could change something."""
    return (
        f"{why}, so MinniCode cannot see which files a command changes here, and /undo cannot put "
        "them back."
    )


# -- around one call --------------------------------------------------------------------------


class Around:
    """One command or MCP call, from the look just before it to the line on the screen."""

    def __init__(self, history):
        self.history = history
        self.watch = history.watch = history.watch or Watch()
        self.why = ""  # why nothing can be said about it
        self.look: Optional[Look] = None
        self._files: set = set()

    def begin(self, root: str) -> None:
        try:
            self.look = self.watch.before(root)
        except NotSeen as e:
            self.why = str(e)

    def end(self) -> list[str]:
        """Records what changed as one undo step, and returns what to say about it."""
        found = None
        if self.look is not None:
            try:
                found = self.watch.after(self.look)
            except NotSeen as e:
                self.why = str(e)
        one_shot = shell.ONE_SHOT  # a -p run ends with this turn: there is no /undo in it
        if found is not None:
            self.history.record(found.changes, found.lost)
            self._files = {file_key(c.root, c.path) for c in found.changes}
            return lines(found, can_undo=not one_shot)
        if self.watch.told or one_shot:
            return []
        self.watch.told = True
        return [not_seen(self.why)]

    def recorded(self, change: Change) -> bool:
        """This call's own step has `change`'s file, with what the command made of it."""
        return file_key(change.root, change.path) in self._files


def may_change_files(name: str, args) -> bool:
    """A command that only reads needs no look (tools/shell.only_reads)."""
    if name not in tool_records.RUNS_COMMANDS:
        return name == "mcp_call"
    command = args.get("command") if isinstance(args, dict) else None
    return name != "run_shell" or not shell.only_reads(str(command or ""))
