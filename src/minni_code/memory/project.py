"""
The user's own memory layers: project MINNI.md, MINNI.local.md, user MINNI.md and nested
MINNI.md files, plus the /init template and /remember's section append. Moved as is from
memory.py; the assembly order lives in loader.py.

The project file follows a small template (project_template) that /init writes
and /remember appends to by section. Everything is capped: a runaway memory
file must not crowd out the conversation.
"""

import json
import os
from pathlib import Path

from minni_code.core import atomic, filelock
from minni_code.memory import notes_trust

MAX_MEMORY_FILE_CHARS = 12_000
MAX_USER_MEMORY_CHARS = 4_000
MAX_NESTED_MEMORY_CHARS = 4_000
PROJECT_MEMORY_MAX_LINES = 120  # /status warns above this

# Claude Code's CLAUDE.local.md, applied to MinniCode: a project memory file
# that lives next to the committed one but never gets committed itself, for
# per-machine notes (local paths, a developer's own scratch). "MINNI.md" ->
# "MINNI.local.md"; a custom memory_file name gets the same treatment.
LOCAL_MEMORY_SUFFIX = ".local.md"

# /spawn's worktrees live in .minnicode/worktrees/. Before 0.8.0 /spawn excluded the whole
# .minnicode/ folder, which would silently keep every OnDemandMemory module out of git; that
# exact line is narrowed wherever it is found.
WORKTREES_EXCLUDE = ".minnicode/worktrees/"
OLD_WORKTREES_EXCLUDE = ".minnicode/"
# The per-machine parts of the project memory: local modules, their manifest, and the
# verbatim archive copies /memory apply takes before a split.
LOCAL_EXCLUDES = (
    ".minnicode/OnDemandMemory/local/",
    ".minnicode/local-manifest.json",
    ".minnicode/archive/",
)


def update_exclude(path, add) -> bool:
    """Add each line once to a git exclude file and narrow an old whole-folder `.minnicode/`
    line to `.minnicode/worktrees/`. Every other line, and the file's line endings, are kept.
    True when an old line was narrowed."""
    path = Path(path)
    existing = ""
    if path.is_file():
        # newline="": keep \r\n visible, so the file is written back with its own endings.
        with open(path, encoding="utf-8", errors="replace", newline="") as f:
            existing = f.read()
    newline = "\r\n" if "\r\n" in existing else "\n"
    lines = []
    narrowed = False
    for line in existing.splitlines():
        if line == OLD_WORKTREES_EXCLUDE:
            line = WORKTREES_EXCLUDE
            narrowed = True
        if line == WORKTREES_EXCLUDE and line in lines:
            continue  # the narrowed line once, never twice
        lines.append(line)
    for line in add:
        if line not in lines:
            lines.append(line)
    text = newline.join(lines) + newline if lines else ""
    if text != existing:
        path.parent.mkdir(parents=True, exist_ok=True)
        atomic.write_text(path, text)
    return narrowed


# Section order for MINNI.md. Everything a coding agent needs each session and
# nothing it can read from the code in one tool call.
PROJECT_SECTIONS = (
    "Overview",
    "Commands",
    "Layout",
    "Conventions",
    "Gotchas",
    "Active context",
    "Notes",
)

# Where each enforceable /remember kind lands in MINNI.md. "note" is not
# here on purpose: plain /remember text and /remember note text now save a
# memory (memorydir.write_memory) instead of appending to a MINNI.md section.
REMEMBER_KINDS = {
    "gotcha": "Gotchas",
    "rule": "Conventions",
    "convention": "Conventions",
    "next": "Active context",
    "command": "Commands",
}


def project_template(project_name: str) -> str:
    return (
        f"# {project_name}\n\n"
        "## Overview\n"
        "One or two lines: what this project is and who it is for.\n\n"
        "## Commands\n"
        "- run: \n- test: \n- lint: \n\n"
        "## Layout\n"
        "Pointers, not a tree: where the entry point, the core logic and the tests live.\n\n"
        "## Conventions\n"
        "Only what differs from the language's defaults (style, patterns, naming).\n\n"
        "## Gotchas\n"
        "Non-obvious behaviour that has cost time before.\n\n"
        "## Active context\n"
        "What is in flight and the next steps, one line per item. The only section that "
        "changes often; history goes to a saved memory, not here.\n\n"
        "## Notes\n"
    )


def _read_capped(path: str, cap: int) -> str:
    """At most `cap` characters of a file, stripped, the truncation marked. Reads cap + 1
    characters, never the whole file: a huge file costs nothing."""
    if not path or not os.path.isfile(path):
        return ""
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            text = f.read(cap + 1).strip()
    except OSError:
        return ""
    if len(text) > cap:
        text = text[:cap] + "\n[...memory file truncated...]"
    return text


def _read_in_root(root: str, rel: str, cap: int) -> str:
    """A project memory file, read through the memory jail (compile._safe: the tool jail plus
    a refusal of any symlink or junction on the way, even one pointing inside the root), never
    a secrets file, capped. "" when it is absent or refused: a refused file is simply not
    loaded."""
    from minni_code.memory.compile import _safe
    from minni_code.tools.fs import ToolError, is_secret_path

    if is_secret_path(rel):
        return ""
    try:
        full = _safe(root, rel)
    except ToolError:
        return ""
    return _read_capped(full, cap)


def load_project_memory(root: str, memory_file: str) -> str:
    """Contents of the project memory file, or "" if there is none."""
    from minni_code.tools.fs import root_is_allowed

    if not root_is_allowed(root) or not notes_trust.allows_own():
        return ""
    return _read_in_root(root, memory_file, MAX_MEMORY_FILE_CHARS)


def local_memory_file(memory_file: str) -> str:
    """ "MINNI.md" -> "MINNI.local.md" (a name ending in something other than
    ".md" just gets the suffix appended)."""
    name = str(memory_file)
    if name.endswith(".md"):
        name = name[: -len(".md")]
    return f"{name}{LOCAL_MEMORY_SUFFIX}"


def load_local_memory(root: str, memory_file: str) -> str:
    """Contents of the local (per-machine, uncommitted) project memory file,
    or "" if there is none."""
    from minni_code.tools.fs import root_is_allowed

    if not root_is_allowed(root) or not notes_trust.allows_own():
        return ""
    return _read_in_root(root, local_memory_file(memory_file), MAX_MEMORY_FILE_CHARS)


def load_host_memory(root: str) -> tuple[str, str] | None:
    """(name, text) of the project's own agent notes, AGENTS.md else CLAUDE.md, for a root with
    no MINNI.md. Read only: MinniCode never writes, splits or audits these files.
    The file is found by
    routes.host_file, through the tool jail, so a link is never followed and /memory apply
    names the same file this loads."""
    from minni_code.memory import routes
    from minni_code.tools.fs import root_is_allowed

    if not root_is_allowed(root):
        return None
    name = routes.host_file(root)
    if name is None or not notes_trust.allows(root, name):
        return None
    text = _read_in_root(root, name, MAX_MEMORY_FILE_CHARS)
    return (name, text) if text else None


def ensure_local_excluded(root: str, memory_file: str) -> bool:
    """Add the local memory file, the local modules, their manifest and the archive to
    .git/info/exclude so a hand `git add -A` never sweeps them into a commit, without ever
    creating .git or .git/info: if the repo (or its info/ folder) doesn't exist yet, this is a
    no-op. Also narrows an old `.minnicode/` line (update_exclude). Best effort, a courtesy and
    not the jail (fs.RESERVED_DIRS already refuses every tool inside .git/). True when an old
    `.minnicode/` line was narrowed, so the caller can say so."""
    exclude_dir = os.path.join(root, ".git", "info")
    try:
        if os.path.isdir(exclude_dir):
            return update_exclude(
                os.path.join(exclude_dir, "exclude"),
                [local_memory_file(memory_file), *LOCAL_EXCLUDES],
            )
    except OSError:
        pass
    return False


def nested_memory_files(
    root: str, memory_file: str, touched_rel_path: str
) -> list[tuple[str, str]]:
    """Claude Code loads a subdirectory's CLAUDE.md the first time a file in
    that directory is read or edited; this is the same idea for MinniCode.

    For a root-relative path like "src/api/x.py", walks its parent
    directories from the nearest one up to (but NOT including) the root, and
    returns [(rel_path_of_MINNI.md, contents)] for every MINNI.md that
    exists along the way, nearest directory first. The root's own MINNI.md
    is never included -- it is already in the system prompt. A path that
    resolves outside the root, or IS the root itself, returns []. Every
    returned rel path uses forward slashes."""
    from minni_code.tools.fs import root_is_allowed

    if not root_is_allowed(root):
        return []
    real_root = os.path.realpath(root)
    full = os.path.abspath(os.path.join(root, touched_rel_path))
    real_full = os.path.realpath(full)
    try:
        if os.path.commonpath([real_full, real_root]) != real_root:
            return []
    except ValueError:  # different drives on Windows -- definitely outside
        return []

    rel = os.path.relpath(real_full, real_root).replace("\\", "/")
    if rel in (".", ""):
        return []

    # Every segment but the last (the touched file, or the touched
    # directory's own name) is a candidate directory, nearest first.
    dir_parts = rel.split("/")[:-1]
    results = []
    for depth in range(len(dir_parts), 0, -1):
        dir_rel = "/".join(dir_parts[:depth])
        candidate = os.path.join(root, dir_rel, memory_file)
        if os.path.isfile(candidate) and notes_trust.allows(root, f"{dir_rel}/{memory_file}"):
            content = _read_in_root(root, f"{dir_rel}/{memory_file}", MAX_NESTED_MEMORY_CHARS)
            if content:
                results.append((f"{dir_rel}/{memory_file}", content))
    return results


def load_user_memory(path) -> str:
    return _read_capped(str(path), MAX_USER_MEMORY_CHARS) if path else ""


def project_memory_line_count(root: str, memory_file: str) -> int:
    path = os.path.join(root, memory_file)
    if not os.path.isfile(path):
        return 0
    with open(path, encoding="utf-8", errors="replace") as f:
        return sum(1 for _ in f)


def append_to_section(path: str, project_name: str, section: str, line: str) -> None:
    """Append `- line` under `## section` of the memory file, creating the
    file from the template or the section if missing. Existing text is never
    rewritten, only extended."""
    # Two MinniCode processes appending at once lost one line.
    with filelock.locked_in_home(path):
        if not os.path.isfile(path):
            # The terminal's notes folder is made on its first save (config._home_notes).
            os.makedirs(os.path.dirname(path), exist_ok=True)
            atomic.write_text(path, project_template(project_name).replace("\n", os.linesep))
        from minni_code.memory.compile import LIST_START, is_stub_text

        # Read and write without newline translation, and keep the file's own line ending: an LF
        # module must not turn CRLF on Windows after one /remember.
        with open(path, encoding="utf-8", errors="replace", newline="") as f:
            text = f.read()
        newline = "\r\n" if "\r\n" in text else "\n"
        text = text.replace("\r\n", "\n")
        header = f"## {section}"
        entry = f"- {line.strip()}"
        # A split stub ends with the OnDemandMemory list; nothing is ever written below it. Any
        # other file is extended exactly as before (limit is its end).
        limit = text.find("\n" + LIST_START) if is_stub_text(text) else -1
        limit = len(text) if limit == -1 else limit
        if header not in text[:limit]:
            tail = "\n" + text[limit:].lstrip("\n") if limit < len(text) else ""
            text = text[:limit].rstrip("\n") + f"\n\n{header}\n{entry}\n" + tail
        else:
            # Insert at the end of that section: before the next "## " header or the list.
            start = text.index(header) + len(header)
            nxt = text.find("\n## ", start)
            if nxt == -1 or nxt > limit:
                nxt = limit
            body = text[start:nxt].rstrip("\n")
            text = text[:start] + body + f"\n{entry}\n" + text[nxt:]
        atomic.write_text(path, text.replace("\n", newline))


COPIED_MARK = "copied-from-project.txt"
_COPY_FILES = ("MINNI.local.md", ".minnicode/manifest.json", ".minnicode/local-manifest.json")
_COPY_DIR = ".minnicode/OnDemandMemory"


def _repo_files(root: str) -> list[str]:
    """The split's files in the repo, relative, read through the memory jail: no link, nothing
    outside the root (compile._safe). A refused one is left out."""
    from minni_code.memory.compile import _safe
    from minni_code.tools.fs import ToolError

    found = []
    for rel in _COPY_FILES:
        try:
            if os.path.isfile(_safe(root, rel)):
                found.append(rel)
        except ToolError:
            pass
    try:
        top = _safe(root, _COPY_DIR)
    except ToolError:
        return found
    for here, dirs, files in os.walk(top):
        dirs[:] = [d for d in dirs if not os.path.islink(os.path.join(here, d))]
        for name in files:
            rel = os.path.relpath(os.path.join(here, name), root).replace("\\", "/")
            try:
                if os.path.isfile(_safe(root, rel)):
                    found.append(rel)
            except ToolError:
                pass
    return found


def _engine_stub(root: str) -> bool:
    """A workspace project's AGENTS.md that MinniCode Desktop wrote (memory/engine_layout.py),
    with something in it. Any other AGENTS.md is the project's own and only ever read."""
    from minni_code import workspace
    from minni_code.memory import engine_layout

    if workspace.project_for(root) is None:
        return False
    if not os.path.isfile(os.path.join(root, engine_layout.ENGINE_MANIFEST)):
        return False
    text = _read_in_root(root, engine_layout.HOST, MAX_MEMORY_FILE_CHARS * 4)
    return bool(text) and not engine_layout.is_bare(text)


def copy_due(root: str, notes: str, memory_file: str = "MINNI.md") -> str:
    """The repo file copy_home would copy (the user is asked first), or "" when there is none
    or it was already copied or declined."""
    from minni_code.memory import engine_layout
    from minni_code.tools.fs import ToolError, root_is_allowed

    if not root_is_allowed(root) or os.path.realpath(root) == os.path.realpath(notes):
        return ""
    mark = os.path.join(notes, COPIED_MARK)
    if os.path.exists(mark) or os.path.exists(os.path.join(notes, memory_file)):
        return ""
    try:
        if load_project_memory(root, memory_file):
            return memory_file
        return engine_layout.HOST if _engine_stub(root) else ""
    except (ToolError, OSError):
        return ""


def decline_copy(root: str, notes: str) -> None:
    """The user said no: marked, so it is not asked again."""
    from minni_code.memory.compile import _write

    os.makedirs(notes, exist_ok=True)
    _write(notes, COPIED_MARK, f"Not copied from {os.path.realpath(root)}: you said no\n")


def copy_home(root: str, notes: str, memory_file: str = "MINNI.md") -> str:
    """Once per project, after a yes (commands.offer_copy_home): the repo's
    own MinniCode notes, copied byte for byte into the notes
    folder in MinniCode's home, once. A MINNI.md and its
    split, or Desktop's AGENTS.md stub and its split (its manifest names MINNI.md as the source
    from then on). Nothing in the repo changes. The mark file makes it once: a home copy the
    user deletes is not brought back. Returns what happened, or "" when nothing did."""
    from minni_code.memory.compile import _read_bytes, _write, _write_bytes, parse_json
    from minni_code.tools.fs import ToolError

    source = copy_due(root, notes, memory_file)
    if not source:
        return ""
    try:
        _write_bytes(notes, memory_file, _read_bytes(root, source))
        for rel in _repo_files(root):
            data = _read_bytes(root, rel)
            if rel == ".minnicode/manifest.json" and source != memory_file:
                manifest = parse_json(data.decode("utf-8", errors="replace"))
                if isinstance(manifest, dict):
                    manifest["source"] = memory_file
                    _write(notes, rel, json.dumps(manifest, indent=2) + "\n")
                    continue
            _write_bytes(notes, rel, data)
        _write(notes, COPIED_MARK, f"Copied from {os.path.realpath(root)}\n")
    except (ToolError, OSError) as e:
        return f"This project's notes were not copied to MinniCode's home: {e}"
    return (
        f"Copied this project's {source} to MinniCode's home ({notes}). MinniCode reads and "
        "writes that copy from now on; the file in the project is left as it is."
    )
