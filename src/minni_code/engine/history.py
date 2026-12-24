"""
Undo for file changes made by the agent. Before write_file / edit_file /
multi_edit runs, the file's current bytes (or the fact that it did not
exist) are pushed here; /undo pops the most recent change and restores it.
Git is not involved, so this works on uncommitted work and on files the
repo does not track.
"""

import difflib
import os

from minni_code.core import atomic
from minni_code.tools.fs import ToolError, _resolve

MAX_ENTRIES = 50


def _norm(path: str) -> str:
    """A path as the app spells it: forward slashes, no leading ./"""
    text = str(path).replace("\\", "/")
    return text[2:] if text.startswith("./") else text


class FileHistory:
    """A stack of undo entries. Each entry is a group of (path, previous bytes or None); a
    tool's change is a group of one, a /memory apply or restore is one group of many, so one
    /undo reverts it whole."""

    def __init__(self):
        self._stack: list[list[tuple[str, bytes | None]]] = []
        # Entries dropped off the bottom by MAX_ENTRIES. position() counts them, so a mark
        # taken early (a checkpoint) still means the same place after the stack trims.
        self.trimmed = 0
        # The Desktop app's review (review.Review): told of every path just before it changes.
        self.review = None

    def __len__(self) -> int:
        return len(self._stack)

    @staticmethod
    def _capture(root: str, path: str) -> tuple[str, bytes | None] | None:
        try:
            full = _resolve(root, path)
        except ToolError:
            return None
        previous = None
        if os.path.isfile(full):
            try:
                with open(full, "rb") as f:
                    previous = f.read()
            except OSError:
                return None
        return (path, previous)

    def _push(self, group: list[tuple[str, bytes | None]]) -> None:
        if group:
            self._stack.append(group)
            extra = len(self._stack) - MAX_ENTRIES
            if extra > 0:
                del self._stack[:extra]
                self.trimmed += extra

    def _note_review(self, root: str, paths: list[str]) -> None:
        if self.review is not None:
            for path in paths:
                self.review.note_before_write(path)

    def snapshot(self, root: str, path: str) -> None:
        """Record the file's state right now. Never raises: a snapshot
        failure must not block the edit the user just approved."""
        self._note_review(root, [path])
        entry = self._capture(root, path)
        self._push([entry] if entry else [])

    def snapshot_group(self, root: str, paths: list[str]) -> None:
        """Record several files as one undo step. Never raises."""
        self._note_review(root, paths)
        self._push([e for e in (self._capture(root, p) for p in paths) if e])

    def position(self) -> int:
        """Where the stack is, counting what was trimmed off: a checkpoint's mark."""
        return self.trimmed + len(self._stack)

    def mark_available(self, mark: int) -> bool:
        """False once the steps after `mark` were trimmed off: it can no longer be restored."""
        return mark >= self.trimmed

    def restore_to(self, root: str, mark: int) -> list[str]:
        """Put every file changed since `mark` (a position()) back, newest change first, and drop
        those steps. Returns the paths restored."""
        if not self.mark_available(mark):
            raise ToolError("That checkpoint is too old to restore.")
        keep = max(0, mark - self.trimmed)
        paths: list[str] = []
        while len(self._stack) > keep:
            group = self._stack.pop()
            for path, previous in reversed(group):
                self._restore(root, path, previous)
                if path not in paths:
                    paths.append(path)
        return paths

    def undo_path(self, root: str, path: str) -> None:
        """One file back to how it was before the session first changed it. The steps that
        touched it stay (so positions keep their meaning) but now hold that first state."""
        want = _norm(path)
        first = None
        found = False
        for group in self._stack:
            for p, previous in group:
                if _norm(p) == want:
                    first, found = previous, True
                    break
            if found:
                break
        if not found:
            raise ToolError(f"No recorded change to {path} in this session.")
        self._restore(root, path, first)
        self._stack = [
            [(p, first if _norm(p) == want else prev) for p, prev in g] for g in self._stack
        ]

    def forget(self) -> None:
        """Drop every step and keep positions (Desktop's branch switch): the bytes
        recorded belong to the other branch, and putting them back would write that branch over
        this one. Every mark taken before now is no longer available."""
        self.trimmed += len(self._stack)
        self._stack = []

    def last_paths(self) -> list[str]:
        """The paths the newest undo step holds (what /undo is about to put back)."""
        return [p for p, _ in self._stack[-1]] if self._stack else []

    def paths_since_position(self, position: int) -> list[str]:
        """paths_since for a position() mark, which survives the stack trimming."""
        return self.paths_since(max(0, position - self.trimmed))

    def has_path(self, path: str) -> bool:
        want = _norm(path)
        return any(_norm(p) == want for g in self._stack for p, _ in g)

    @staticmethod
    def _restore(root: str, path: str, previous: bytes | None) -> str:
        full = _resolve(root, path)
        if previous is None:
            if os.path.isfile(full):
                os.remove(full)
            return f"Undid creation of {path} (file removed)."
        os.makedirs(os.path.dirname(full), exist_ok=True)
        atomic.write_bytes(full, previous)
        return f"Restored {path} to its state before the last change."

    def undo(self, root: str) -> str:
        if not self._stack:
            raise ToolError("Nothing to undo: no file changes recorded in this session.")
        group = self._stack.pop()
        messages = [self._restore(root, path, previous) for path, previous in reversed(group)]
        if len(group) == 1:
            return messages[0]
        return f"Undid {len(group)} file changes: " + ", ".join(p for p, _ in group) + "."

    def discard(self, count: int) -> None:
        """Drop the `count` most recent snapshots (a tool that failed after
        being snapshotted changed nothing, so there is nothing to undo)."""
        if count > 0:
            del self._stack[-count:]

    def drop_if_unchanged(self, root: str) -> bool:
        """Drop the newest undo step when every file in it is still as recorded (a command that
        failed before writing anything), so the next /undo is not a no-op. True when dropped."""
        if not self._stack:
            return False
        for path, previous in self._stack[-1]:
            current = self._capture(root, path)
            if current is None or current[1] != previous:
                return False
        self._stack.pop()
        return True

    def paths_since(self, index: int) -> list[str]:
        """Distinct paths changed since the stack had `index` entries, in
        first-changed order (for the per-turn "changed:" line)."""
        seen: list[str] = []
        for group in self._stack[index:]:
            for path, _ in group:
                if path not in seen:
                    seen.append(path)
        return seen

    def diff_from_first_snapshot(self, root: str, path: str) -> str:
        """A unified diff from the file as it was before this session first changed it to
        the file now. For /diff on files git cannot diff (untracked, or no repo at all)."""
        recorded = [prev for g in self._stack for p, prev in g if p == path]
        before = recorded[0] if recorded else b""  # None: the session created the file
        now = self._capture(root, path)
        after = now[1] if now and now[1] is not None else b""
        a = (before or b"").decode("utf-8", "replace").splitlines(keepends=True)
        b = after.decode("utf-8", "replace").splitlines(keepends=True)
        lines = difflib.unified_diff(
            a, b, "/dev/null" if before is None else f"a/{path}", f"b/{path}"
        )
        return "".join(line if line.endswith("\n") else line + "\n" for line in lines).strip()

    def describe(self) -> str:
        if not self._stack:
            return "(no file changes recorded)"
        recent = [", ".join(p for p, _ in g) for g in self._stack[-5:]][::-1]
        return f"{len(self._stack)} change(s) undoable; most recent first: " + ", ".join(recent)
