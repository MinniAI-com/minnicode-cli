"""
Undo for file changes made by the agent. Before write_file / edit_file /
multi_edit runs, the file's current bytes (or the fact that it did not
exist) are kept here, and after it what the file holds then; /undo puts the
newest turn's files back. Git is not involved, so this works on uncommitted
work and on files the repo does not track. What a command or an MCP tool
changed is found by command_changes.py, which does need git, and recorded here.

A file that no longer holds what MinniCode left in it is left alone: someone
else wrote in it since, and old bytes put over it would throw that away. Its
steps are kept for /undo force, which saves a copy of the file first.
"""

import difflib
import hashlib
import os
from collections import Counter
from dataclasses import dataclass, field
from typing import Optional

from minni_code.core import atomic, copies, read_only
from minni_code.tools.fs import ToolError, _resolve, file_key

# How many steps are kept. A turn goes whole or not at all: half of one could not be taken back
# as a turn, so the newest turn is never cut, however many files it changed.
MAX_ENTRIES = 50
# Nor more than this much of what files held before: older turns go first, whole.
MAX_BYTES = 200 * 1024 * 1024
GONE = "gone"  # a file's state when there is none

NOTHING = "Nothing to undo: no file changes recorded in this session."
NOTHING_SINCE = (
    "Nothing to undo: no file changed since this session was opened again. What /undo needs is not "
    "kept when MinniCode closes."
)
CHANGED_SINCE = (
    "{path} was left as it is: it changed after MinniCode's last edit of it, and putting the old "
    "version back would throw that away."
)


def _norm(path: str) -> str:
    """A path as the app spells it: forward slashes, no leading ./"""
    text = str(path).replace("\\", "/")
    return text[2:] if text.startswith("./") else text


def _state_of(data: Optional[bytes]) -> str:
    return GONE if data is None else hashlib.sha256(data).hexdigest()


LONG_NAME = 120


def one_name(path) -> str:
    """A file's name inside a line of text: on that one line, its middle left out when it is long.
    A name may hold line breaks, and what came after one read as a line of its own, to the person
    and to the model."""
    from minni_code.cli.ui import sanitize

    name = " ".join(sanitize(" ".join(str(path).split())).split())
    half = (LONG_NAME - 3) // 2
    return name if len(name) <= LONG_NAME else f"{name[:half]}...{name[-half:]}"


def named(paths, shown: int = 8) -> str:
    """'a.py, b.py and 12 more'"""
    paths = [one_name(path) for path in paths]
    more = len(paths) - shown
    if more <= 0:
        return ", ".join(paths)
    return f"{', '.join(paths[:shown])} and {more:,} more"


def _within(root: str, full: str) -> bool:
    base = os.path.realpath(root)
    return os.path.normcase(full).startswith(os.path.normcase(base).rstrip(os.sep) + os.sep)


@dataclass
class Change:
    """One file's part of an undo step."""

    root: str  # what `path` starts at: the project, or the notes' folder (/memory apply)
    path: str
    before: Optional[bytes]  # None: the file was not there
    after: Optional[str] = None  # what it held when the step was done; None: never settled
    mode: Optional[int] = None  # its permission bits, for one that has to be made again
    # Changed while a command or an MCP tool ran (command_changes.py): its own work, or the
    # person's typing at that moment, or a file moved in from a place nobody keeps. So /undo
    # saves what it holds before the old version goes back.
    by_command: bool = False
    # A digest of `before` when its bytes are not needed: a later change of the same turn, which
    # goes back with the first one.
    held: str = ""

    def was(self) -> str:
        return self.held or _state_of(self.before)


@dataclass
class _Turn:
    start: int  # position() when it began
    ran: Counter = field(default_factory=Counter)  # what it ran that no undo takes back
    lost: list = field(default_factory=list)  # (path, why): changed by a command, not kept
    unseen: list = field(default_factory=list)  # why what a command changed is not known
    request: str = ""  # what the person typed, for a message to the model


def kept_line(folder: str) -> str:
    return (
        "A command changed some of these, so what they said until now is kept for "
        f"{copies.DAYS} days in {folder}"
    )


@dataclass
class Undone:
    """What an undo did with each file, and what it could not reach."""

    back: list = field(default_factory=list)
    left: list = field(default_factory=list)  # changed since: untouched, kept for /undo force
    failed: list = field(default_factory=list)  # (path, why)
    copies: dict = field(default_factory=dict)  # path: where what it held until now is kept
    ran: Counter = field(default_factory=Counter)
    lost: list = field(default_factory=list)  # (path, why) a command changed and nobody kept
    unseen: list = field(default_factory=list)
    kept: str = ""  # the folder with what the files a command changed held until now

    def about_commands(self) -> list[str]:
        """What the person reads about the files a command or an MCP tool changed."""
        said = []
        if self.kept:
            said.append(kept_line(self.kept))
        reasons: dict = {}
        for path, why in self.lost:
            reasons.setdefault(why, []).append(path)
        for why, paths in reasons.items():
            stay = "stays as it is" if len(paths) == 1 else "stay as they are"
            said.append(f"{named(paths)} {stay}, changed by a command: {why}.")
        return said


class FileHistory:
    """A stack of undo steps. Each step is a group of Change; a tool's change is a group of
    one, a /memory apply or restore is one group of many. begin_turn marks where each of the
    person's inputs began, and undo takes a turn's steps back together."""

    def __init__(self):
        self._stack: list[list[Change]] = []
        # Entries dropped off the bottom by MAX_ENTRIES. position() counts them, so a mark
        # taken early (a checkpoint) still means the same place after the stack trims.
        self.trimmed = 0
        self._turns = [_Turn(0)]
        # The steps of files an undo left alone, each with the position it was taken back to.
        self._left: list[tuple[int, Change]] = []
        # An app's review (review.Review): told of every path just before it changes.
        self.review = None
        # What a command changes (command_changes.Watch), from the first one on.
        self.watch = None
        self._newest: Optional[_Turn] = None  # the last message to the model
        self._stopped = False  # and it did not run to its end
        self.reopened = False  # the session was, so what came before it is not here

    def __len__(self) -> int:
        return len(self._stack)

    # -- recording --------------------------------------------------------------------------

    def begin_turn(self) -> int:
        """The person's next input starts here. Returns its mark, a position()."""
        last, now = self._turns[-1], self.position()
        if last.start != now or last.ran or last.lost:
            self._turns.append(_Turn(now))
        return now

    def begin_request(self, text: str) -> None:
        """This turn is a message to the model. It counts as stopped until end_request."""
        self._newest, self._stopped = self._turns[-1], True
        self._newest.request = " ".join(str(text).split())

    def end_request(self, finished: bool) -> None:
        self._stopped = not finished

    def note_ran(self, what: str, unseen: str = "") -> None:
        """This turn ran something whose effects no undo can take back in full ("command").
        `unseen`: why not even the files it changed are known."""
        turn = self._turns[-1]
        turn.ran[what] += 1
        if unseen and unseen not in turn.unseen:
            turn.unseen.append(unseen)

    def record(self, changes: list[Change], lost: list) -> None:
        """What a command changed, found after it ran: one undo step, already settled."""
        if self.review is not None:
            for change in changes:
                self.review.note_was(change.path, change.before)
        steps = self._stack[max(0, self._turns[-1].start - self.trimmed) :]
        earlier = {c.path: c for group in steps for c in group if c.by_command}
        for change in changes:
            was = change.was()
            if change.path in earlier and earlier[change.path].after == was:
                change.before, change.held = None, was
        self._push(changes)
        self._turns[-1].lost += lost

    @staticmethod
    def _read(root: str, path: str) -> Optional[bytes]:
        full = _resolve(root, path)
        if not os.path.isfile(full):
            return None
        with open(full, "rb") as f:
            return f.read()

    def _capture(self, root: str, path: str) -> Optional[Change]:
        try:
            return Change(root, path, self._read(root, path))
        except (ToolError, OSError):
            return None

    def _now(self, change: Change) -> Optional[str]:
        """What the file holds now, or None when that cannot be read (a folder of that name)."""
        try:
            data = self._read(change.root, change.path)
            if data is None and os.path.lexists(_resolve(change.root, change.path)):
                return None
        except (ToolError, OSError):
            return None
        return _state_of(data)

    def _push(self, group: list[Change]) -> None:
        if not group:
            return
        self._stack.append(group)
        while len(self._stack) > MAX_ENTRIES or self._bytes() > MAX_BYTES:
            # The oldest turn goes whole; the newest one never does.
            end = next((t.start for t in self._turns if t.start > self.trimmed), None)
            if end is None:
                break
            del self._stack[: end - self.trimmed]
            self.trimmed = end
            self._turns = [t for t in self._turns if t.start >= end]

    def _bytes(self) -> int:
        return sum(len(c.before) for group in self._stack for c in group if c.before)

    def _note_review(self, root: str, paths: list[str]) -> None:
        if self.review is not None:
            for path in paths:
                self.review.note_before_write(path)

    def snapshot(self, root: str, path: str) -> None:
        """Record the file's state right now. Never raises: a snapshot
        failure must not block the edit the user just approved."""
        self.snapshot_group(root, [path])

    def snapshot_group(self, root: str, paths: list[str]) -> None:
        """Record several files as one undo step. Never raises."""
        self._note_review(root, paths)
        self._push([e for e in (self._capture(root, p) for p in paths) if e])

    def settle(self, steps: int = 1) -> None:
        """The newest `steps` are done, the person's own hooks after them included: what each
        file holds now is what MinniCode left in it."""
        for group in self._stack[len(self._stack) - steps :] if steps > 0 else []:
            for change in group:
                change.after = self._now(change)

    def stopped(self, steps: int = 1) -> None:
        """The tool that took the newest `steps` was stopped while it ran: those that changed
        nothing go, and the rest are settled as they are."""
        while steps > 0 and self.drop_if_unchanged():
            steps -= 1
        self.settle(steps)

    def untouched(self) -> list[Change]:
        """The newest change of every file that still holds what MinniCode left in it. Taken
        before a formatter runs, for `resettle` after it."""
        newest = {file_key(c.root, c.path): c for g in self._stack for c in g}
        return [c for c in newest.values() if c.after and c.after == self._now(c)]

    def resettle(self, changes: list[Change]) -> None:
        """A formatter MinniCode ran is done: what it made of these files is MinniCode's too."""
        for change in changes:
            change.after = self._now(change)

    def discard(self, count: int) -> None:
        """Drop the `count` most recent snapshots (a tool that failed after
        being snapshotted changed nothing, so there is nothing to undo)."""
        if count > 0:
            del self._stack[-count:]

    def drop_if_unchanged(self) -> bool:
        """Drop the newest undo step when every file in it is still as recorded (a command that
        failed before writing anything), so the next /undo is not a no-op. True when dropped."""
        if not self._stack:
            return False
        if any(self._now(c) != c.was() for c in self._stack[-1]):
            return False
        self._stack.pop()
        return True

    def forget(self) -> None:
        """Drop every step and keep positions (an app's branch switch): the bytes
        recorded belong to the other branch, and putting them back would write that branch over
        this one. Every mark taken before now is no longer available."""
        self.trimmed += len(self._stack)
        self._stack, self._left = [], []
        self._turns = [_Turn(self.trimmed)]

    # -- putting back -----------------------------------------------------------------------

    def position(self) -> int:
        """Where the stack is, counting what was trimmed off: a checkpoint's mark."""
        return self.trimmed + len(self._stack)

    def mark_available(self, mark: int) -> bool:
        """False once the steps after `mark` were trimmed off: it can no longer be restored."""
        return mark >= self.trimmed

    def _last_turn(self) -> Optional[int]:
        """The index of the newest turn that changed a file or ran something, or None."""
        end = self.position()
        for i in range(len(self._turns) - 1, -1, -1):
            turn = self._turns[i]
            if turn.start < end or turn.ran or turn.lost:
                return i
            end = min(end, turn.start)
        return None

    def undo(self, force: bool = False) -> Undone:
        """Take the newest turn back: every file it changed, together. A file that changed since
        is left alone (Undone.left), and `force` puts it back too, after a copy of it as it is
        now. With nothing newer to take back, `force` does that for the files earlier undos left.
        A turn that only ran something takes nothing back, and is said once (Undone.ran)."""
        waiting = [mark for mark, _ in self._left]
        i = self._last_turn()
        if force and waiting and (i is None or self.position() <= max(waiting)):
            changes, self._left = [c for _, c in self._left], []
            return self._put_back(changes, self.position(), force=True)
        if i is None:
            raise ToolError(NOTHING_SINCE if self.reopened else NOTHING)
        if self._turns[i] is not self._newest:
            self._stopped = False  # the person went back past it: not asked again
        turn = self._turns[i]
        ran, turn.ran = turn.ran, Counter()
        done = self._take_back(turn.start, force)
        done.ran, done.unseen = ran, turn.unseen
        return done

    def earlier_request(self) -> Optional[tuple[str, str]]:
        """(the request the next undo() takes back, the newest one) when the newest was stopped
        and there is nothing of it to take back, else None."""
        i = self._last_turn()
        if i is None or not self._stopped or self._turns[i] is self._newest:
            return None
        return self._turns[i].request, self._newest.request

    def more_to_undo(self) -> bool:
        return self._last_turn() is not None

    def restore_to(self, mark: int) -> Undone:
        """Put every file changed since `mark` (a position()) back, and drop those steps."""
        if not self.mark_available(mark):
            raise ToolError("That checkpoint is too old to restore.")
        return self._take_back(mark, force=False)

    def _take_back(self, mark: int, force: bool) -> Undone:
        keep = max(0, mark - self.trimmed)
        changes = [c for group in self._stack[keep:] for c in group]
        del self._stack[keep:]
        lost = [pair for t in self._turns if t.start >= mark for pair in t.lost]
        self._turns = [t for t in self._turns if t.start <= mark] or [_Turn(mark)]
        for turn in self._turns:
            if turn.start == mark:
                turn.lost = []
        done = self._put_back(changes, mark, force)
        done.lost = list(dict.fromkeys(lost))
        return done

    def _put_back(self, changes: list[Change], mark: int, force: bool) -> Undone:
        """Each file in `changes` (oldest first) as it was before the first of them. One that
        stays keeps its steps in _left."""
        done, folder, kept = Undone(), None, None
        for mine in reversed(self._by_file(changes)):
            first, path, now = mine[0], mine[0].path, self._now(mine[0])
            try:
                if now != _state_of(first.before):
                    if not self._still_ours(now, mine):
                        if not force:
                            done.left.append(path)
                            self._keep_left(mark, mine)
                            continue
                        if now != GONE:
                            folder = folder or copies.new_folder()
                            held = self._read(first.root, path)
                            done.copies[path] = copies.keep(folder, path, held)
                    elif now != GONE and any(c.by_command for c in mine):
                        kept = kept or copies.new_folder(copies.FOR_A_WHILE)
                        copies.keep(kept, path, self._read(first.root, path))
                        done.kept = str(kept)
                    self._restore(first)
                done.back.append(path)
            except (ToolError, OSError) as e:
                done.copies.pop(path, None)
                done.failed.append((path, str(getattr(e, "strerror", None) or e)))
                self._keep_left(mark, mine)
        done.back.reverse()
        done.left.reverse()
        return done

    def _keep_left(self, mark: int, changes: list[Change]) -> None:
        # Oldest first: an earlier turn's steps come before a later one's, whichever was undone
        # first (sorted keeps the order of equal marks).
        self._left = sorted(self._left + [(mark, c) for c in changes], key=lambda pair: pair[0])

    @staticmethod
    def _by_file(changes: list[Change]) -> list[list[Change]]:
        files: dict = {}
        for change in changes:
            key = file_key(change.root, change.path) or (change.root, _norm(change.path))
            files.setdefault(key, []).append(change)
        return list(files.values())

    @staticmethod
    def _still_ours(now: Optional[str], changes: list[Change]) -> bool:
        """The file holds what MinniCode left in it, and nobody wrote in it between two of its
        own edits either: those lines would go with the old bytes as well."""
        states = [c.was() for c in changes[1:]] + [now]
        pairs = zip(changes, states, strict=True)
        return all(c.after is not None and c.after == state for c, state in pairs)

    @staticmethod
    def _restore(change: Change) -> None:
        """The file as it was before `change`."""
        full = _resolve(change.root, change.path)
        if change.by_command and not _within(change.root, full):
            raise ToolError("its folder is a link to a place outside the project now")
        if change.before is None:
            if os.path.isfile(full):
                read_only.remove(full)
            return
        os.makedirs(os.path.dirname(full), exist_ok=True)
        made = not os.path.lexists(full)
        atomic.write_bytes(full, change.before, put_back=True)
        if made and change.mode is not None and os.name == "posix":
            os.chmod(full, change.mode)

    def undo_path(self, path: str) -> str:
        """One file back to how it was before the session first changed it. The steps that
        touched it stay (so positions keep their meaning) but now hold that first state. Raises
        when the file changed since MinniCode's last edit: it is left alone. Returns the folder
        with what it held until now when a command had changed it, else ""."""
        mine = self._changes_of(path)
        if not mine:
            raise ToolError(f"No recorded change to {path} in this session.")
        now, first, kept = self._now(mine[0]), mine[0].before, ""
        if now != _state_of(first):
            if not self._still_ours(now, mine):
                raise ToolError(CHANGED_SINCE.format(path=path))
            if now != GONE and any(c.by_command for c in mine):
                kept = str(copies.new_folder(copies.FOR_A_WHILE))
                copies.keep(kept, path, self._read(mine[0].root, path))
            self._restore(mine[0])
        self._left = [(m, c) for m, c in self._left if not any(c is x for x in mine)]
        for change in mine:
            change.before, change.after, change.held = first, _state_of(first), ""
        return kept

    # -- what changed -----------------------------------------------------------------------

    def _changes_of(self, path: str) -> list[Change]:
        """Every kept change of one file, oldest first, those an undo left alone included."""
        rows = [((mark, 0), c) for mark, c in self._left]
        rows += [((self.trimmed + i, 1), c) for i, g in enumerate(self._stack) for c in g]
        rows.sort(key=lambda row: row[0])
        return [c for _, c in rows if _norm(c.path) == _norm(path)]

    def last_paths(self) -> list[str]:
        """The files the next undo() takes back."""
        i = self._last_turn()
        return [] if i is None else self.paths_since_position(self._turns[i].start)

    def paths_since_position(self, position: int) -> list[str]:
        """paths_since for a position() mark, which survives the stack trimming."""
        return self.paths_since(max(0, position - self.trimmed))

    def has_path(self, path: str) -> bool:
        return bool(self._changes_of(path))

    def paths_since(self, index: int) -> list[str]:
        """Distinct paths changed since the stack had `index` entries, in
        first-changed order (for the per-turn "changed:" line)."""
        return list(dict.fromkeys(c.path for group in self._stack[index:] for c in group))

    def every_path(self) -> list[str]:
        """Every file with a change kept, those an undo left alone included."""
        return list(dict.fromkeys([*(c.path for _, c in self._left), *self.paths_since(0)]))

    def diff_from_first_snapshot(self, path: str) -> str:
        """A unified diff from the file as it was before this session first changed it to
        the file now. For /diff on files git cannot diff (untracked, or no repo at all)."""
        recorded = self._changes_of(path)
        before = recorded[0].before if recorded else b""  # None: the session created the file
        now = self._capture(recorded[0].root, path) if recorded else None
        after = now.before if now and now.before is not None else b""
        a = (before or b"").decode("utf-8", "replace").splitlines(keepends=True)
        b = after.decode("utf-8", "replace").splitlines(keepends=True)
        lines = difflib.unified_diff(
            a, b, "/dev/null" if before is None else f"a/{path}", f"b/{path}"
        )
        return "".join(line if line.endswith("\n") else line + "\n" for line in lines).strip()

    def describe(self) -> str:
        if not self._stack:
            return "(no file changes recorded)"
        recent = [", ".join(c.path for c in g) for g in self._stack[-5:]][::-1]
        return f"{len(self._stack)} change(s) undoable; most recent first: " + ", ".join(recent)
