"""The package's layers, and a ratchet on the imports that break them.

A module may import its own layer and any layer below it. An import that reaches up, at the
top of a file or inside a function, is counted per file and per target, and the counts on
record are in tests/repo/layers_baseline.json. The test fails when a count grows or a new one
appears, and also when one shrinks, so the record is lowered in the same change and cannot
grow back. After removing an upward import:

    .venv\\Scripts\\python tests\\repo\\test_layers.py --write
"""

import ast
import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent.parent
SRC = ROOT / "src"
PACKAGES = ("minni_code",)
# {first folder of a file's path: the record of its package}
BASELINES = {"minni_code": pathlib.Path(__file__).with_name("layers_baseline.json")}

# Lowest first. A name is a module or a package directly under one of PACKAGES, or `package.module`
# for a module that sits in a folder of a higher layer: the terminal's screen and input are in
# cli/ with the rest of the terminal, and everything below the front ends may use them.
LAYERS = [
    (
        "foundation",
        "files, locks, config, keys, the event log: no agent, no screen",
        "extensions core _generated engine.editor_context cli.cursor_rows cli.logo cli.clipboard "
        "cli.whole_words",
    ),
    (
        "screen",
        "what the terminal draws and reads",
        "cli.ui cli.event_fields cli.input",
    ),
    (
        "capabilities",
        "what an agent can do and know: tools, the approval policy, memory, MCP",
        """tools safety memory mcp workspace custom help engine.attachments engine.history
        engine.lineage engine.look_handoff""",
    ),
    (
        "model",
        "calls to a model and what they cost",
        "llm engine.compaction cli.model_search cli.contextview",
    ),
    (
        "engine",
        "the turn loop and sessions",
        "engine",
    ),
    (
        "front ends",
        "the terminal's commands and screens, install and account",
        "cli account install support winicon __main__ __init__",
    ),
]

LEVEL = {name: level for level, (_, _, names) in enumerate(LAYERS) for name in names.split()}
LAYER_NAME = [title for title, _, _ in LAYERS]


def _unit(module: str) -> str:
    parts = module.split(".")
    if len(parts) > 2 and f"{parts[1]}.{parts[2]}" in LEVEL:
        return f"{parts[1]}.{parts[2]}"
    return parts[1] if len(parts) > 1 else "__init__"


def _imports(path: pathlib.Path, module: str) -> list:
    """Every module of ours this file imports, anywhere in it."""
    package = module if path.name == "__init__.py" else module.rsplit(".", 1)[0]
    found = []
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            found += [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            base = node.module or ""
            if node.level:
                up = package.split(".")
                up = up[: len(up) - (node.level - 1)]
                base = ".".join(up + ([base] if base else []))
            if base in PACKAGES:
                found += [f"{base}.{alias.name}" for alias in node.names]
            else:
                # `from minni_code.cli import ui` is an import of cli.ui, not of all of cli.
                found += sorted({_named(base, alias.name) for alias in node.names})
    return [name for name in found if name.startswith(tuple(p + "." for p in PACKAGES))]


def _named(base: str, name: str) -> str:
    whole = f"{base}.{name}"
    return whole if _unit(whole) != _unit(base) else base


def modules() -> dict:
    """Each source file's module name, by its path from the repo's top."""
    out = {}
    for path in sorted(p for name in PACKAGES for p in (SRC / name).rglob("*.py")):
        rel = path.relative_to(SRC)
        module = ".".join(rel.with_suffix("").parts)
        if module.endswith(".__init__"):
            module = module[: -len(".__init__")]
        out[rel.as_posix()] = (path, module)
    return out


def upward() -> dict:
    """{"file -> unit": count} for every import that reaches a higher layer."""
    counts = {}
    for rel, (path, module) in modules().items():
        mine = LEVEL[_unit(module)]
        for name in _imports(path, module):
            target = _unit(name)
            if LEVEL.get(target, mine) > mine:
                key = f"{rel} -> {target}"
                counts[key] = counts.get(key, 0) + 1
    return dict(sorted(counts.items()))


def test_every_module_has_a_layer():
    units = {_unit(module) for _, module in modules().values()}
    units |= {unit.split(".")[0] for unit in units}  # a folder with layered modules has its own too
    missing = sorted(units - set(LEVEL))
    assert not missing, f"give these a layer in tests/repo/test_layers.py: {missing}"
    gone = sorted(set(LEVEL) - units)
    assert not gone, f"no longer in src/, remove from LAYERS: {gone}"


def test_no_new_import_reaches_a_higher_layer():
    recorded = {}
    for path in set(BASELINES.values()):
        recorded |= json.loads(path.read_text(encoding="utf-8"))
    now = upward()
    grew = [
        f"{key}: {now[key]} (recorded {recorded.get(key, 0)})"
        for key in now
        if now[key] > recorded.get(key, 0)
    ]
    assert not grew, (
        "a lower layer imports a higher one. Move the code down, or pass "
        "what it needs in as an argument:\n  " + "\n  ".join(grew)
    )
    shrank = [
        f"{key}: {now.get(key, 0)} (recorded {recorded[key]})"
        for key in recorded
        if now.get(key, 0) < recorded[key]
    ]
    assert not shrank, (
        "fewer upward imports than recorded: run python tests/repo/test_layers.py --write\n  "
        + "\n  ".join(shrank)
    )


if __name__ == "__main__":
    if "--write" in sys.argv:
        for path in set(BASELINES.values()):
            mine = {k: n for k, n in upward().items() if BASELINES[k.split("/")[0]] == path}
            path.write_text(json.dumps(mine, indent=1) + "\n", encoding="utf-8", newline="\n")
    by_pair = {}
    for key, count in upward().items():
        source, target = key.split(" -> ")
        low = LAYER_NAME[
            LEVEL[_unit(".".join(pathlib.PurePosixPath(source).with_suffix("").parts))]
        ]
        pair = f"{low} -> {LAYER_NAME[LEVEL[target]]}"
        by_pair[pair] = by_pair.get(pair, 0) + count
    for pair, count in sorted(by_pair.items(), key=lambda item: -item[1]):
        print(f"{count:5d}  {pair}")
    print(f"{sum(by_pair.values()):5d}  upward imports in all")
