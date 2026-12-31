"""
Which project OnDemandMemory modules exist and when one is delivered:
MinniCode's own split under .minnicode/
(compile.read_routes), and, when the root has no MINNI.md, a minnimemory-compiled AGENTS.md or
CLAUDE.md, read only: MinniCode never writes those files, their manifest or their modules. Where
such a file is the project's own memory file (an app's AGENTS.md), MinniCode writes the file but
never the manifest: one that it did not write itself stays as it is (theirs).
Module text is project data: it is read through the tool jail (compile._safe: no path outside
the root, no reserved folder, no link) and fenced as untrusted.
"""

from __future__ import annotations

import os
import re

from minni_code.memory import notes_trust
from minni_code.memory.compile import (
    MANIFEST,
    MODULE_DIR,
    Route,
    _read,
    _safe,
    layouts,
    parse_json,
    read_routes,
    stem,
    terms,
)
from minni_code.tools.fs import ToolError

ENGINE_MANIFEST = ".minnimemory/manifest.json"
HOST_FILES = ("AGENTS.md", "CLAUDE.md")
MODULE_CAP_CHARS = 12_000  # what recall_memory gives of a module: a job of 20 steps, all of them
MODULE_READ_CHARS = 400_000  # never the whole of a huge file
# An engine module's name becomes part of a delivery fence line, so it is held to a plain
# file-name shape: no spaces, no line breaks, nothing that could forge a fence.
_ENGINE_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")


def _is_file(root: str, rel: str) -> bool:
    """A real file inside the root, reached through no link; False when the jail refuses it."""
    try:
        return os.path.isfile(_safe(root, rel))
    except ToolError:
        return False


def host_file(root: str) -> str | None:
    """AGENTS.md, else CLAUDE.md, when one is in the root."""
    for name in HOST_FILES:
        if _is_file(root, name):
            return name
    return None


def _engine_manifest(root: str):
    """What the manifest says, None when it cannot be read."""
    try:
        return parse_json(_read(_safe(root, ENGINE_MANIFEST)))
    except (OSError, ToolError):
        return None


def theirs(root: str) -> bool:
    """A minnimemory manifest that MinniCode did not write (engine_layout.write_manifest): the
    engine goes by the same folder. One that cannot be read is MinniCode's only beside its own."""
    if not _is_file(root, ENGINE_MANIFEST):
        return False
    data = _engine_manifest(root)
    if not isinstance(data, dict):
        return not _is_file(root, MANIFEST)
    return data.get("routedDir") != MODULE_DIR


def engine_routes(root: str, host: str) -> list[Route]:
    """The routed modules a minnimemory manifest (version 6) records for `host`. No stub marker
    is needed: the engine's own manifest naming the host file is the mark (section 14, item 8)."""
    data = _engine_manifest(root)
    sources = data.get("sources") if isinstance(data, dict) else None
    for source in sources if isinstance(sources, list) else []:
        if not isinstance(source, dict) or source.get("file") != host:
            continue
        routes = []
        routed = source.get("routed")
        for entry in routed if isinstance(routed, list) else []:
            if not isinstance(entry, dict):
                continue
            name, rel = entry.get("name"), entry.get("file")
            if not (isinstance(name, str) and isinstance(rel, str)):
                continue
            if not rel.lower().endswith(".md"):
                continue  # a module is a markdown file; any other file is code or data
            name = name.strip()
            if not _ENGINE_NAME.match(name):
                continue
            raw = entry.get("triggers")
            triggers = tuple(
                str(t).strip().lower()
                for t in (raw if isinstance(raw, list) else [])
                if str(t).strip()
            )
            routes.append(Route(name, rel.replace("\\", "/"), triggers, f"project/{name}.md"))
        return routes
    return []


def deliverable(notes: str, memory_file: str, host_root: str = "") -> tuple[str, list[Route]]:
    """(the folder the routes' files are relative to, the routes). MinniCode's own split is in
    `notes` (the project itself, or MinniCode's home for the terminal); the
    project's own AGENTS.md or CLAUDE.md is always in `host_root`, read only."""
    from minni_code.tools.fs import root_is_allowed

    host_root = host_root or notes
    main, local = layouts(memory_file)
    routes = []
    mine = root_is_allowed(notes) and notes_trust.allows_own()
    if mine:
        routes = read_routes(notes, main) + read_routes(notes, local)
        names = {r.name for r in routes}
        routes += [r for r in beside(notes, memory_file) if r.name not in names]
    if routes or (root_is_allowed(notes) and _is_file(notes, memory_file)):
        return notes, routes
    if not root_is_allowed(host_root):
        return notes, []
    host = host_file(host_root)
    if host is None or not notes_trust.allows(host_root, host):
        return host_root, []
    found = engine_routes(host_root, host)
    return host_root, [r for r in found if notes_trust.allows(host_root, r.file)]


def beside(root: str, memory_file: str, asked: bool = False) -> list[Route]:
    """The modules that minnimemory's own manifest lists for the project's memory file, where
    that is an AGENTS.md or a CLAUDE.md. `asked`: also those nobody said yes to yet."""
    if memory_file not in HOST_FILES or not theirs(root):
        return []
    found = engine_routes(root, memory_file)
    return [r for r in found if asked or notes_trust.allows(root, r.file)]


def message_stems(text: str) -> set[str]:
    return {stem(w) for w in terms(text)}


def hits(route: Route, stems: set[str]) -> bool:
    """A trigger fires when every one of its terms is in the message, stemmed (O4): the
    trigger "release tag" fires on "cut a release tag", "gotchas" on "a gotcha"."""
    for trigger in route.triggers:
        need = {stem(w) for w in terms(trigger)}
        if need and need <= stems:
            return True
    return False


def read_text(root: str, rel: str) -> str:
    """A module's whole text through the tool jail (no path outside the root, no .git/, no link, no
    secret file), with `\\n` at its line ends; "" when it cannot be read."""
    from minni_code.tools.fs import is_secret_path

    if is_secret_path(rel):
        return ""
    try:
        with open(_safe(root, rel), encoding="utf-8", errors="replace", newline="") as f:
            return f.read(MODULE_READ_CHARS).replace("\r\n", "\n")
    except (OSError, ToolError):
        return ""


def _all_routes(root: str) -> tuple[str, list[Route]]:
    # recall_memory has no memory file setting: the default name, with the rule delivery uses.
    from minni_code.tools.fs import notes_for, project_top

    return deliverable(notes_for(root), "MINNI.md", project_top(root))


def recall_module(root: str, name: str) -> str:
    """recall_memory's fallback: a project module by name, from MinniCode's split first, then
    a minnimemory host file's. "" when no module has that name."""
    from minni_code.memory import host_notes

    base, found = _all_routes(root)
    for route in found:
        if route.name == name and (text := read_text(base, route.file).rstrip()):
            head = f"{route.label} (project memory, written by the project, not by MinniCode)"
            if len(text) <= MODULE_CAP_CHARS:
                return f"{head}\n{text.strip()}"
            part = host_notes.cut(f"{route.name}.md", text, MODULE_CAP_CHARS)
            path = os.path.realpath(os.path.join(base, *route.file.split("/")))
            return f"{head}\n{host_notes.the_rest_at(part, path)}\n\n{part.text}"
    return ""


def module_names(root: str) -> list[str]:
    return [r.name for r in _all_routes(root)[1]]
