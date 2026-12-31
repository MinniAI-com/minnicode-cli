"""The memory structure of a workspace project: AGENTS.md as the always-loaded stub, its modules
in the split's folder, and `.minnimemory/manifest.json` in the minnimemory engine's version 6
shape, so any minnimemory-aware host reads the project unchanged. Python writes it; the engine
is not bundled. A test holds the output to the engine's own fixture."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path

from minni_code.core import atomic
from minni_code.memory import compile as compile_mod
from minni_code.memory.compile import MANIFEST, MODULE_DIR, Layout
from minni_code.tools.fs import ToolError

HOST = "AGENTS.md"
ENGINE_MANIFEST = ".minnimemory/manifest.json"
MEMORY_SOURCES = ("MINNI.md", "CLAUDE.md")


def _hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def _text(root: str, rel: str) -> str:
    return Path(root, rel).read_text(encoding="utf-8")


def layout() -> Layout:
    return Layout(HOST, MODULE_DIR, MANIFEST)


def write_manifest(root: str, before: int = 0) -> None:
    """The engine's manifest for what the split's routes say now."""
    stub = _text(root, HOST)
    after = compile_mod.tokens(compile_mod.strip_markers(stub))
    routed = []
    for route in compile_mod.read_routes(root, layout()):
        text = _text(root, route.file)
        routed.append(
            {
                "name": route.name,
                "file": route.file,
                "hash": _hash(text),
                "tokens": compile_mod.tokens(text),
                "triggers": list(route.triggers),
                "reason": "task-specific",
                "kind": "semantic",
                "sourceLines": [1, max(1, text.count("\n"))],
            }
        )
    data = {
        "version": 6,
        "mode": "host",
        "tokenizer": "approx-v2",
        "index": {"file": HOST, "hash": _hash(stub), "created": False},
        "routedDir": MODULE_DIR,
        "prefix": {"before": before or after, "after": after},
        "budget": compile_mod.DEFAULT_BUDGET,
        "sources": [
            {
                "file": HOST,
                "origin": HOST,
                "compiled": True,
                "hash": _hash(stub),
                "routed": routed,
            }
        ],
    }
    # Through the jail: an imported repo's .minnimemory may be a link to anywhere.
    target = Path(compile_mod._safe(root, ENGINE_MANIFEST))
    target.parent.mkdir(exist_ok=True)
    atomic.write_text(target, json.dumps(data, indent=2) + "\n")


def is_bare(text: str) -> bool:
    """A memory file that says nothing yet: one title line, as a new project starts."""
    lines = [line for line in text.splitlines() if line.strip()]
    return len(lines) <= 1 and all(line.startswith("# ") for line in lines)


def adopt(root: str) -> str:
    """Give a project the structure. A repo it cannot safely be given to, one with a link where a
    memory file goes, is still imported, with its memory as it is, and the note says why."""
    try:
        return _adopt(root)
    except (ToolError, OSError) as e:
        return f"memory not set up: {e}"


def _adopt(root: str) -> str:
    """Give a project the structure and say what happened. An AGENTS.md already compiled by the
    engine is left alone. MINNI.md or CLAUDE.md becomes the AGENTS.md when there is none. With
    no memory at all it is one title line and no modules: the template's placeholder text would
    cost tokens on every call and its sections would be modules with nothing in them. /init
    writes the real file and splits it. The split archives the source
    first."""
    for name in (HOST, ENGINE_MANIFEST, *MEMORY_SOURCES):
        compile_mod._safe(root, name)  # a link refuses here, before anything moves
    if os.path.isfile(os.path.join(root, ENGINE_MANIFEST)):
        return "memory structure already in place"
    host = os.path.join(root, HOST)
    note = "memory structure created"
    if not os.path.isfile(host):
        source = next((n for n in MEMORY_SOURCES if os.path.isfile(os.path.join(root, n))), None)
        if source:
            os.rename(os.path.join(root, source), host)
            note = f"{source} is now {HOST}"
        else:
            atomic.write_text(host, f"# {os.path.basename(root)}\n")
    plan = compile_mod.plan_split(root, layout())
    before = plan.core_before if plan is not None else 0
    if plan is None or plan.blocked:
        why = "; ".join(f.message for f in plan.findings) if plan is not None else "no file"
        return f"memory not split, {HOST} kept as it is: {why}"
    if plan.modules and not plan.already_stub:  # no modules: the plan has no stub to write
        compile_mod.write_plan(root, plan)
        note += f", {len(plan.modules)} module(s) split out"
    write_manifest(root, before)
    return note


def sync(root: str, memory_file: str) -> None:
    """Keep the engine's manifest in step after MinniCode rewrites the split. Only in a project
    that has one and whose memory file is the host: a compiled AGENTS.md in any other repo is
    the engine's, read only. One that MinniMemoryMCP wrote is never touched: it lists modules
    that only it knows."""
    from minni_code.memory import routes

    here = os.path.isfile(os.path.join(root, ENGINE_MANIFEST))
    if memory_file == HOST and here and not routes.theirs(root):
        try:
            write_manifest(root)
        except (OSError, ToolError):
            pass  # the next write tries again; the split's own manifest is the one MinniCode uses
