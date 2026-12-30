"""
Search, jailed to root: `search_files` greps file contents and/or lists files by
name, `glob` finds files by path pattern (newest first), and `repo_map` gives a
compact outline of the whole project so a small model can find code without
reading whole files. None of them walk .git/, .minni_code/ or the noise folders,
and secret-looking files are never opened.
"""

import fnmatch
import os
import re
import time
from typing import Optional

from minni_code.tools.fs import (
    NOISE_DIRS,
    ToolError,
    _reads,
    _resolve,
    is_secret_path,
    may_be_credential_file,
    missing_dir,
    one_line,
    outline_entries,
    refused_location,
)

MAX_RESULTS = 50
MAX_FILE_BYTES = 1_000_000  # skip anything this big -- almost certainly not source
# One line of the result, cut around its match, and the whole result. A minified file is one line of
# 360,000 characters: four of them were 1.4 million characters from one search, more than any
# model's window, and every later request carried them again.
MAX_LINE_CHARS = 400
BEFORE_MATCH = 150
MAX_RESULT_CHARS = 20_000
MAX_CONTEXT_LINES = 5
NAMED_FILES = 5  # file names offered when a content search finds nothing
# A content search with this few matches, and no context asked for, shows the lines after
# each one: on long free-Nemotron runs the model searched for a definition and then read the
# lines under it, two model calls (each resending the whole conversation) where one does. It
# never set `context` itself.
FEW_HITS = 3
FEW_HITS_BEFORE = 2
FEW_HITS_AFTER = 30
_SKIP_DIRS = NOISE_DIRS
_OUTPUT_MODES = ("content", "files", "count")
# A search walks at most this long and this many folders. A glob of "**/*innicode*" from the
# OS temp folder can walk for over ten minutes and the turn never ends; a search that stops
# says where it stopped and what to search instead.
WALK_SECONDS = 20.0
WALK_FOLDERS = 20_000


class _Walk:
    """(dirpath, filenames) under start, noise folders and refused folders pruned, in a
    stable order. _resolve checks only the start; a search from the home folder would walk
    into .aws/ and .ssh/ and return their contents, so every folder on the
    way down is judged by fs.refused_location too, and so is a file that is a link or has the
    name of a credential file. Stops after WALK_SECONDS or WALK_FOLDERS; `stopped` is then the
    number of folders searched, and `note()` says so."""

    def __init__(self, start: str):
        self.start = start
        self.stopped: Optional[int] = None

    def __iter__(self):
        deadline = time.monotonic() + WALK_SECONDS
        for count, (dirpath, dirnames, filenames) in enumerate(os.walk(self.start), 1):
            if count > WALK_FOLDERS or time.monotonic() > deadline:
                self.stopped = count - 1
                return
            # Only the named noise folders are skipped: .github and friends hold real
            # project files, which skipping every dot-folder would make unsearchable.
            dirnames[:] = sorted(
                d
                for d in dirnames
                if d not in _SKIP_DIRS and refused_location(os.path.join(dirpath, d)) is None
            )
            files = [
                f
                for f in filenames
                if not (
                    (os.path.islink(os.path.join(dirpath, f)) or may_be_credential_file(f))
                    and refused_location(os.path.join(dirpath, f))
                )
            ]
            yield dirpath, sorted(files)

    def note(self) -> str:
        if self.stopped is None:
            return ""
        return (
            f"\n[stopped after searching {self.stopped:,} folders: this folder is too big to "
            "search whole. Search a smaller folder, the one the file is most likely in, or "
            "ask the person where it is]"
        )


def _walk(start: str) -> _Walk:
    return _Walk(start)


def _noted(walk, text: str) -> str:
    """`text` with the walk's stop note, when it stopped early."""
    return _capped(text) + (walk.note() if isinstance(walk, _Walk) else "")


def _rel(root: str, full: str) -> str:
    # Forward slashes always -- os.sep is "\" on Windows, and a model quoting a
    # returned path straight back into a tool-call argument (e.g.
    # {"path": "src\main.py"}) produces invalid JSON ("\m" isn't a legal
    # escape), forcing a wasted retry.
    try:
        rel = os.path.relpath(full, root)
    except ValueError:  # another drive on Windows
        rel = full
    if rel.startswith(".."):
        rel = full  # outside the working root: give the absolute path back
    return one_line(rel.replace(os.sep, "/"))


def _cut(line: str, match: Optional[re.Match] = None) -> str:
    """The line, or MAX_LINE_CHARS of it around the match, with how much was left out."""
    if len(line) <= MAX_LINE_CHARS:
        return line
    from minni_code.safety import redact

    start = max(0, match.start() - BEFORE_MATCH) if match else 0
    start = min(start, len(line) - MAX_LINE_CHARS)
    end = start + MAX_LINE_CHARS
    return (
        ("..." if start else "")
        + redact.part(line, start, end)
        + ("..." if end < len(line) else "")
        + f" [cut: this line has {len(line):,} characters]"
    )


def _capped(text: str) -> str:
    if len(text) <= MAX_RESULT_CHARS:
        return text
    shown = text[:MAX_RESULT_CHARS].rpartition("\n")[0] or text[:MAX_RESULT_CHARS]
    return (
        f"{shown}\n[...capped at {MAX_RESULT_CHARS:,} characters, there is more: narrow the "
        "pattern, the glob or the path, or list the files with output files...]"
    )


def _read_lines(full: str) -> Optional[list[str]]:
    try:
        if os.path.getsize(full) > MAX_FILE_BYTES:
            return None
        with open(full, encoding="utf-8", errors="replace") as f:
            return f.read().splitlines()
    except OSError:
        return None


@_reads
def search_files(
    root: str,
    glob: str = "*",
    pattern: str = None,
    path: str = ".",
    max_results: int = MAX_RESULTS,
    case_insensitive: bool = False,
    context: int = None,
    output: str = "content",
) -> str:
    start = _resolve(root, path)
    if os.path.isfile(start):
        # A file named as the path is searched on its own: a small model asked for
        # search_files(path="app.py") and took "No such directory" as "the file is not there"
        # (qwen2.5-coder 7b).
        walk = [(os.path.dirname(start), [os.path.basename(start)])]
        glob = "*"
    elif os.path.isdir(start):
        walk = _walk(start)
    else:
        raise missing_dir(path, start)
    if output not in _OUTPUT_MODES:
        raise ToolError(f"output must be one of {', '.join(_OUTPUT_MODES)}, got {output!r}")
    show_body = context is None and output == "content"
    try:
        context = max(0, min(int(context or 0), MAX_CONTEXT_LINES))
    except (TypeError, ValueError) as e:
        raise ToolError(f"context must be a number of lines, got {context!r}") from e
    try:
        compiled = (
            re.compile(pattern, re.IGNORECASE if case_insensitive else 0) if pattern else None
        )
    except re.error as e:
        raise ToolError(f"Invalid regex {pattern!r}: {e}") from e

    results: list[str] = []
    # Files whose name is what the pattern spells: a model given "fix calc.py" grepped the
    # contents for "calc\.py", got no matches, then listed the folder to find it: two calls
    # before the read.
    named: list[str] = []
    capped = f"\n[...capped at {max_results} results...]"
    few: list[tuple[str, list[str], dict]] = []  # kept while the matches are FEW_HITS or less
    used = 0  # characters in the results so far
    total_hits = 0
    for dirpath, filenames in walk:
        for name in filenames:
            if not fnmatch.fnmatch(name, glob or "*"):
                continue
            full = os.path.join(dirpath, name)
            rel = _rel(root, full)

            if compiled is None:
                results.append(rel)
                if len(results) >= max_results:
                    return _capped("\n".join(results)) + capped
                continue

            if is_secret_path(name):
                continue  # never grep a secrets file's contents into the conversation
            if len(named) < NAMED_FILES and (
                compiled.fullmatch(name) or compiled.fullmatch(rel.replace("\\", "/"))
            ):
                named.append(rel)
            lines = _read_lines(full)
            if lines is None:
                continue
            found = ((i, compiled.search(line)) for i, line in enumerate(lines))
            hits = {i: match for i, match in found if match}
            if not hits:
                continue
            total_hits += len(hits)
            if show_body and total_hits <= FEW_HITS:
                few.append((rel, lines, hits))
            if output == "files":
                results.append(rel)
            elif output == "count":
                results.append(f"{rel}: {len(hits)}")
            else:
                shown = _with_context(rel, lines, hits, context)
                results.extend(shown)
                used += sum(map(len, shown))
            if len(results) >= max_results:
                return _capped("\n".join(results[:max_results])) + capped
            if used > MAX_RESULT_CHARS:
                return _capped("\n".join(results))

    if show_body and 0 < total_hits <= FEW_HITS:
        out: list[str] = []
        for rel, lines, hits in few:
            out.extend(_with_body(rel, lines, hits, out))
        note = (
            f"({total_hits} match{'es' if total_hits > 1 else ''}: the lines after each are shown"
        )
        return _noted(walk, note + "; read_file for more)\n" + "\n".join(out))
    if results:
        return _noted(walk, "\n".join(results))
    if named:
        return _noted(
            walk,
            "(no matches in file contents)\n"
            f"The pattern is a file's name, not its contents: {', '.join(named)}. "
            "Read it with read_file.",
        )
    return _noted(walk, "(no matches)")


def _with_body(rel: str, lines: list[str], hits: dict, prior: list[str]) -> list[str]:
    """Few matches: FEW_HITS_BEFORE lines before each and FEW_HITS_AFTER after, numbered like
    read_file's numbered view so an edit can quote it; `--` between groups."""
    out: list[str] = []
    last = -2
    for i in hits:
        lo = max(0, i - FEW_HITS_BEFORE)
        hi = min(len(lines) - 1, i + FEW_HITS_AFTER)
        if (out or prior) and lo > last + 1:
            out.append("--")
        for j in range(max(lo, last + 1), hi + 1):
            sep = ":" if j in hits else "-"
            out.append(f"{rel}{sep}{j + 1}{sep} {_cut(lines[j], hits.get(j)).rstrip()}")
        last = max(last, hi)
    return out


def _with_context(rel: str, lines: list[str], hits: dict, context: int) -> list[str]:
    """grep-style: `path:n: line` for a match, `path-n- line` around it, `--`
    between groups that do not touch."""
    if not context:
        return [f"{rel}:{i + 1}: {_cut(lines[i], match).strip()}" for i, match in hits.items()]
    out: list[str] = []
    last = -2
    for i in hits:
        lo, hi = max(0, i - context), min(len(lines) - 1, i + context)
        if out and lo > last + 1:
            out.append("--")
        for j in range(max(lo, last + 1), hi + 1):
            sep = ":" if j in hits else "-"
            out.append(f"{rel}{sep}{j + 1}{sep} {_cut(lines[j], hits.get(j)).rstrip()}")
        last = max(last, hi)
    return out


# --- glob ----------------------------------------------------------------------

MAX_GLOB_RESULTS = 100


_CHARS = re.compile(r"\[([!^]?)([^\]/]+)\]")


def _glob_regex(pattern: str) -> re.Pattern:
    """`**/` = any folders (or none), `**` = anything, `*` = within one name,
    `?` = one character. A pattern with no slash matches the file name at any
    depth, so `*.py` finds every Python file."""
    pattern = pattern.replace("\\", "/")
    if pattern.startswith("./"):
        pattern = pattern[2:]
    if "/" not in pattern:
        pattern = "**/" + pattern
    return re.compile(_glob_body(pattern) + r"\Z")


def _glob_body(pattern: str) -> str:
    """The regex text for one glob pattern. `{py,js}` is either of them and `[02468]` one of
    these characters, as a shell writes it
    (otherwise `game/**/*.{py,js,html}` answers "(no matches)" in a folder holding all three,
    and the model goes on believing it)."""
    out, i = [], 0
    while i < len(pattern):
        close = pattern.find("}", i)
        if pattern[i] == "{" and close > i and "," in pattern[i:close]:
            choices = pattern[i + 1 : close].split(",")
            out.append("(?:" + "|".join(_glob_body(c) for c in choices) + ")")
            i = close + 1
        elif pattern.startswith("**/", i):
            out.append("(?:.*/)?")
            i += 3
        elif pattern.startswith("**", i):
            out.append(".*")
            i += 2
        elif pattern[i] == "*":
            out.append("[^/]*")
            i += 1
        elif pattern[i] == "?":
            out.append("[^/]")
            i += 1
        elif chars := _CHARS.match(pattern, i):
            # Or the brackets themselves: a folder is really called `[id]` in some projects.
            some = "".join("-" if c == "-" else re.escape(c) for c in chars.group(2))
            one = f"[{'^' if chars.group(1) else ''}{some}]"
            try:
                re.compile(one)
            except re.error:
                one = "(?!)"  # [c-a] is no range
            out.append(f"(?:{re.escape(chars.group(0))}|(?!/){one})")
            i = chars.end()
        else:
            out.append(re.escape(pattern[i]))
            i += 1
    return "".join(out)


@_reads
def glob(root: str, pattern: str, path: str = ".") -> str:
    """Files whose path (relative to `path`) matches `pattern`, newest first."""
    if not pattern or not str(pattern).strip():
        raise ToolError("pattern is required, e.g. 'src/**/*.ts' or '*.py'")
    start = _resolve(root, path)
    if not os.path.isdir(start):
        raise missing_dir(path, start)
    regex = _glob_regex(str(pattern).strip())
    found: list[tuple[float, str]] = []
    walk = _walk(start)
    for dirpath, filenames in walk:
        for name in filenames:
            full = os.path.join(dirpath, name)
            if not regex.match(os.path.relpath(full, start).replace(os.sep, "/")):
                continue
            try:
                mtime = os.path.getmtime(full)
            except OSError:
                continue
            found.append((mtime, _rel(root, full)))
    if not found:
        return _noted(walk, "(no matches)")
    found.sort(key=lambda item: (-item[0], item[1]))
    paths = [rel for _, rel in found[:MAX_GLOB_RESULTS]]
    if len(found) > MAX_GLOB_RESULTS:
        paths.append(
            f"[...{len(found) - MAX_GLOB_RESULTS} more; narrow the pattern, or for one change in "
            "all of them call multi_edit with files...]"
        )
    return _noted(walk, "\n".join(paths))


# --- repo_map ------------------------------------------------------------------

SOURCE_EXTENSIONS = {
    ".py", ".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs", ".go", ".rs", ".java", ".kt",
    ".cs", ".rb", ".php", ".swift", ".c", ".h", ".cpp", ".hpp", ".scala", ".lua", ".ps1",
    ".sh", ".gd",
}  # fmt: skip
DEFAULT_MAP_CHARS = 8000
MAX_MAP_CHARS = 20000
MAX_SYMBOLS_PER_FILE = 12


@_reads
def repo_map(root: str, path: str = ".", max_chars: int = DEFAULT_MAP_CHARS) -> str:
    """One line per source file: its path, line count and main symbols. Files
    changed most recently come first, since that is usually where the work is.
    Capped at max_chars so a big project stays a cheap first look."""
    start = _resolve(root, path)
    if not os.path.isdir(start):
        raise missing_dir(path, start)
    try:
        budget = max(500, min(int(max_chars or DEFAULT_MAP_CHARS), MAX_MAP_CHARS))
    except (TypeError, ValueError) as e:
        raise ToolError(f"max_chars must be a number, got {max_chars!r}") from e

    files: list[tuple[float, str, str]] = []
    walk = _walk(start)
    for dirpath, filenames in walk:
        for name in filenames:
            if os.path.splitext(name)[1].lower() not in SOURCE_EXTENSIONS or is_secret_path(name):
                continue
            full = os.path.join(dirpath, name)
            try:
                files.append((os.path.getmtime(full), _rel(root, full), full))
            except OSError:
                continue
    if not files:
        return _noted(walk, "(no source files found)")
    files.sort(key=lambda item: (-item[0], item[1]))

    lines: list[str] = []
    used = 0
    for _, rel, full in files:
        source_lines = _read_lines(full)
        if source_lines is None:
            continue
        symbols = [text for _, text in outline_entries(rel, "\n".join(source_lines), top_only=True)]
        more = len(symbols) - MAX_SYMBOLS_PER_FILE
        shown = ", ".join(symbols[:MAX_SYMBOLS_PER_FILE]) + (f", +{more} more" if more > 0 else "")
        line = f"{rel} ({len(source_lines)} lines)" + (f": {shown}" if shown else "")
        if used + len(line) + 1 > budget:
            lines.append(
                f"[...{len(files) - len(lines)} more files; repo_map a subfolder or use glob...]"
            )
            break
        lines.append(line)
        used += len(line) + 1
    return _noted(walk, "\n".join(lines))
