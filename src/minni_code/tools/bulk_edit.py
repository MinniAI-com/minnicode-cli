"""One change in every file a pattern matches: multi_edit's `files`.

The pattern becomes the list of files first (`spread`), before any rule or approval, so every check
that judges a multi_edit file by file judges these the same way, /undo keeps each, and the person
sees the names. A file the tools refuse is left out and named, never a reason to stop the rest.
"""

from __future__ import annotations

import difflib
import os
import re
from typing import Callable, Optional

from minni_code.core import tool_records
from minni_code.tools import fs, search
from minni_code.tools.fs import ToolError

MAX_FILE_BYTES = 5 * 1024 * 1024
MAX_FILES = 5_000

SECRET = "a secrets file"
LINK = "a link"
NOT_TEXT = "not UTF-8 text"
TOO_LARGE = "larger than 5 MB"
OPEN = "unsaved changes in the editor"
OWN = "MinniCode's own folder"
REFUSED = "MinniCode never writes there"
READ_ONLY = "read-only"

TOP, END = "top", "end"
# What has to stay the first thing in a file: a program's name, an encoding, a document's type.
_FIRST_LINE = re.compile(r"\ufeff?(?:#!|<\?|<!doctype\b)[^\n]*(?:\n|\Z)", re.IGNORECASE)
_CODING = re.compile(r"[ \t\f]*#.*?coding[:=][ \t]*[-\w.]+[^\n]*(?:\n|\Z)")
_SHOWN = 20  # names in what the model reads, for each group
_LINE = 72  # characters, about, in a line of names the person reads


class Bulk(list):
    """The edits of one multi_edit, a file each, and what the pattern came to."""

    bulk = True

    def __init__(self, edits, pattern: str, matched: int, same: list, left: list):
        super().__init__(edits)
        self.pattern, self.matched = pattern, matched
        self.same = same  # nothing to change in them
        self.left = left  # (path, why)

    def head(self) -> str:
        return f"{_count(len(self))} of the {self.matched:,} that match {self.pattern}"

    def groups(self) -> list[tuple[str, list]]:
        """(what they are, their names) of every file the pattern matched."""
        reasons: dict = {}
        for path, why in self.left:
            reasons.setdefault(why, []).append(path)
        found = [("Files", [e["path"] for e in self]), ("Nothing to change in", self.same)]
        found += [(f"Left out, {why}", paths) for why, paths in reasons.items()]
        return [(what, paths) for what, paths in found if paths]

    def names(self) -> list[str]:
        """Every file by its name, for the approval, in lines that fit a narrow window. Each line
        starts with what its files are, so none reads as a line of the diff beside it."""
        lines = []
        for what, paths in self.groups():
            line = ""
            for path in map(fs.one_line, paths):
                if line and len(line) + len(path) > _LINE:
                    lines.append(line)
                    line = ""
                line = f"{line}, {path}" if line else f"{what}: {path}"
            lines.append(line)
        return lines


def _count(n: int) -> str:
    return f"{n:,} file{'' if n == 1 else 's'}"


def _some(paths: list) -> str:
    more = len(paths) - _SHOWN
    return ", ".join(map(fs.one_line, paths[:_SHOWN])) + (f" and {more:,} more" if more > 0 else "")


def _matching(root: str, patterns: list) -> list[str]:
    regexes = [search._glob_regex(p) for p in patterns]
    walk = search._walk(os.path.realpath(root))
    found = []
    for folder, names in walk:
        for name in names:
            rel = os.path.relpath(os.path.join(folder, name), walk.start).replace(os.sep, "/")
            if any(r.match(rel) for r in regexes):
                found.append(rel)
    if walk.stopped is not None:
        raise ToolError(
            "this folder is too big to find every file in: start the pattern with the folder "
            "that holds them. Nothing was changed."
        )
    return sorted(found)


def _starts_at(content: str) -> int:
    """Where text can go at the top: after a #! line, an encoding line, <?xml, <?php, a doctype."""
    at = 0
    first = _FIRST_LINE.match(content)
    if first:
        at = first.end()
    elif content.startswith("\ufeff"):
        at = 1
    coding = _CODING.match(content, at)
    return coding.end() if coding else at


def added(content: str, text: str, at: str) -> str:
    """`content` with `text` as lines of its own at the top or the end, or as it is when the
    text is already there."""
    newline = "\r\n" if "\r\n" in content else "\n"
    block = fs._match_newlines(content, text)
    block += "" if block.endswith("\n") else newline
    if at == TOP:
        here = _starts_at(content)
        head, rest = content[:here], content[here:]
        if (rest if rest.endswith("\n") else rest + newline).startswith(block):
            return content
        gap = newline if head.strip("\ufeff") and not head.endswith("\n") else ""
        return head + gap + block + rest
    whole = content if not content or content.endswith("\n") else content + newline
    if whole.endswith(block) and (len(whole) == len(block) or whole[-len(block) - 1] == "\n"):
        return content
    return whole + block


def _changed(content: str, edit: dict) -> str:
    """`content` after one edit. Exact text only: over many files nobody reads each near match."""
    if edit.get("at"):
        return added(content, edit["new_text"], edit["at"])
    old = fs._match_newlines(content, edit["old_text"])
    return content.replace(old, fs._match_newlines(content, edit["new_text"]))


def _read(root: str, path: str) -> tuple[str, str]:
    """(the file's real path, its text). Raises ToolError with why it is left out."""
    if fs.is_secret_path(path):
        raise ToolError(SECRET)
    if path.split("/")[0] == fs.MINNICODE_DIR:
        raise ToolError(OWN)
    if os.path.islink(os.path.join(root, *path.split("/"))):
        raise ToolError(LINK)
    try:
        full = fs._resolve_write(root, path)
    except fs.ReadOnlyFile:
        raise ToolError(READ_ONLY) from None
    except ToolError:
        raise ToolError(REFUSED) from None
    try:
        fs._refuse_unsaved(path, full)
    except ToolError:
        raise ToolError(OPEN) from None
    try:
        if os.path.getsize(full) > MAX_FILE_BYTES:
            raise ToolError(TOO_LARGE)
        with open(full, "rb") as f:
            data = f.read()
        if b"\0" in data:
            raise ToolError(NOT_TEXT)
        return full, data.decode("utf-8")
    except UnicodeDecodeError:
        raise ToolError(NOT_TEXT) from None
    except OSError as e:
        raise ToolError(e.strerror or "it cannot be read") from None


def asked(name: str, args) -> bool:
    """This call is one change over a pattern, not edits file by file."""
    tool = tool_records.BY_NAME.get(name)
    return bool(tool and tool.pattern and isinstance(args, dict) and args.get(tool.pattern))


def spread(root: str, args: dict, refuses: Optional[Callable] = None) -> dict:
    """multi_edit's arguments with the files its pattern matches as `edits`. `refuses(path)` is why
    a rule of the person's or of a child agent's keeps this file out, or None. Raises ToolError when
    the call does not say one change, or no file would change."""
    patterns, new, old, at = (args.get(k) for k in ("files", "new_text", "old_text", "at"))
    patterns = [str(p).strip() for p in (patterns if isinstance(patterns, list) else [patterns])]
    if args.get("edits"):
        raise ToolError("give edits, or files with one change for all of them, not both.")
    if not isinstance(new, str) or (not old and not at) or (old and at):
        raise ToolError(
            "files needs new_text, and either old_text (the exact text it replaces, everywhere in "
            'each file) or at ("top" or "end", where it is added).'
        )
    if at and (at not in (TOP, END) or not new):
        raise ToolError('at is "top" or "end", and new_text is the text to add there.')
    shown = ", ".join(patterns)
    paths = _matching(root, patterns)
    if not paths:
        raise ToolError(
            f"no file matches {shown}. The pattern starts at the working folder, like src/**/*.py."
        )
    if len(paths) > MAX_FILES:
        raise ToolError(f"{shown} matches {len(paths):,} files. Name a smaller part of them.")
    edit = {"new_text": new, "old_text": old or "", **({"at": at} if at else {})}
    edits, same, left = [], [], []
    for path in paths:
        try:
            _full, content = _read(root, path)
        except ToolError as e:
            left.append((path, str(e)))
            continue
        if _changed(content, edit) == content:
            same.append(path)
            continue
        why = refuses(path) if refuses else None
        if why:
            left.append((path, why))
        else:
            edits.append({"path": path, **edit})
    found = Bulk(edits, shown, len(paths), same, left)
    if not edits:
        why = "the text is already there" if at else "none of them holds old_text exactly"
        why = why if same else "each one was left out"
        raise ToolError(
            f"{_count(len(paths))} match {shown}, and nothing was changed: {why}.\n"
            + "\n".join(f"{what}: {_some(names)}" for what, names in found.groups())
        )
    return {"edits": found}


def preview_multi_edit(root: str, edits: list = None, **change) -> str:
    """The change in the first file and the name of every other one: it is the same in all."""
    if change.get("files"):
        edits = spread(root, {"edits": edits, **change})["edits"]
    if not getattr(edits, "bulk", False):
        return fs.preview_multi_edit(root, edits)
    path = edits[0]["path"]
    _full, content = _read(root, path)
    diff = difflib.unified_diff(
        content.splitlines(keepends=True),
        _changed(content, edits[0]).splitlines(keepends=True),
        fromfile=f"a/{fs.one_line(path)}",
        tofile=f"b/{fs.one_line(path)}",
    )
    # A file's last line without a line break must not take the next row of the diff into itself.
    rows = "".join(line if line.endswith("\n") else line + "\n" for line in diff)
    return "\n".join([f"The same change in {edits.head()}.", *edits.names(), rows])


def multi_edit(
    root: str,
    edits: list = None,
    files: str = None,
    old_text: str = None,
    at: str = None,
    new_text: str = None,
) -> str:
    """fs.multi_edit, or the one change in every file of a Bulk. A file that changed since the
    preview is read again; one that cannot be written is named, and the others are done. The turn
    loop has made a Bulk of `files` before any check, so here it is a call from elsewhere."""
    if files:
        change = {"files": files, "old_text": old_text, "at": at, "new_text": new_text}
        edits = spread(root, {"edits": edits, **change})["edits"]
    if not getattr(edits, "bulk", False):
        return fs.multi_edit(root, edits)
    fs.refuse_hidden_key(root, "multi_edit", {"edits": edits})
    done, broken = [], []
    same, left = list(edits.same), list(edits.left)
    for edit in edits:
        path = edit["path"]
        try:
            full, content = _read(root, path)
            new_content = _changed(content, edit)
            if new_content == content:
                same.append(path)
                continue
            fs._write_raw(full, new_content)
        except (ToolError, OSError) as e:
            left.append((path, str(getattr(e, "strerror", None) or e)))
            continue
        done.append(path)
        problem = fs.syntax_problem(path, new_content)
        if problem and not fs.syntax_problem(path, content):
            named = fs.one_line(path)
            broken.append(f"SYNTAX ERROR in {named}: {problem}. Fix it before running tests.")
    if not done:
        reasons = "; ".join(f"{fs.one_line(path)}: {why}" for path, why in left[:_SHOWN])
        raise ToolError(f"no file was changed. {reasons}".strip())
    found = Bulk([{"path": p} for p in done], edits.pattern, edits.matched, same, left)
    lines = [f"Changed {found.head()}, all in one step."]
    lines += [f"{what}: {_some(names)}" for what, names in found.groups()]
    return "\n".join(lines + broken[:5])
