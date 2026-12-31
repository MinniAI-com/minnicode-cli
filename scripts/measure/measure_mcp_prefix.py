"""Offline measurement: what configured MCP servers add to every request's prefix (the system prompt
plus the tool schemas), in tokens (characters / 4, `llm.providers.estimate_tokens`), under the built
design (B: one line per server plus the two fixed tools) against the same servers' tools sent as
native tool schemas in every request (A: computed here, never built). Also what B delivers once, in
the conversation, the first time a task uses a server. No model call, no network.

    python scripts/measure/measure_mcp_prefix.py [tool list .json ...]
    (default: the saved lists in MinniCode's home, mcp/cache/*.json)

A saved list is what MinniCode writes after starting a server, `{"key": ..., "tools": [...]}`;
the server's name is the file's name.
"""

import json
import os
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
# The saved lists are read from the user's home; the base prompt is measured with no user
# memory and no servers, so the rest runs on a fresh, empty home.
REAL_HOME = Path(os.environ.get("MINNI_CODE_HOME") or Path.home() / ".minni_code")
os.environ["MINNI_CODE_HOME"] = tempfile.mkdtemp(prefix="minni_measure_")
os.environ["MINNI_CODE_TOKEN_STORE"] = "file"  # never the keychain of the person who runs this

from minni_code.core.config import Config  # noqa: E402
from minni_code.llm.providers import estimate_tokens  # noqa: E402
from minni_code.mcp import tools as mcp_tools  # noqa: E402
from minni_code.memory import load_system_prompt  # noqa: E402
from minni_code.tools.schemas import MCP_TOOL_SCHEMAS, TOOL_SCHEMAS  # noqa: E402

# A one-line description of the kind a user writes.
DESCRIPTION = "the team's issue tracker: read and comment on issues in our project"


def tokens(obj) -> int:
    return len(json.dumps(obj)) // 4


def load(paths) -> dict:
    lists = {}
    for path in paths:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        found = data.get("tools") if isinstance(data, dict) else data
        if isinstance(found, list):
            lists[Path(path).stem] = [t for t in found if isinstance(t, dict) and t.get("name")]
    return lists


def native(name: str, tools: list) -> list:
    """Option A: each tool as its own function schema, in every request."""
    return [
        {
            "type": "function",
            "function": {
                "name": f"{name}__{t['name']}",
                "description": t.get("description") or "",
                "parameters": t.get("inputSchema") or {"type": "object", "properties": {}},
            },
        }
        for t in tools
    ]


def costs(lists: dict, names: list) -> tuple:
    """(B, A): tokens these servers add to every request."""
    if not names:
        return 0, 0
    specs = [SimpleNamespace(name=n, description=DESCRIPTION) for n in names]
    block = "\n\n" + mcp_tools.render_block(specs)  # joined to the prompt with a blank line
    b = len(block) // 4 + tokens(MCP_TOOL_SCHEMAS)
    a = sum(tokens(native(n, lists[n])) for n in names)
    return b, a


def main(argv: list) -> int:
    paths = argv or sorted((REAL_HOME / "mcp" / "cache").glob("*.json"))
    lists = load(paths)
    if not lists:
        print("No saved tool lists: start a server once with /mcp start, or pass .json files.")
        return 1
    cfg = Config(provider="nvidia", model=None, root=tempfile.mkdtemp(prefix="minni_root_"))
    base = estimate_tokens([{"role": "system", "content": load_system_prompt(cfg)}], TOOL_SCHEMAS)
    print(f"Base prefix, no MCP servers: {base:,} tokens\n")
    print("| server | tools | A: native schemas, every request | B: list delivered once, on use |")
    print("|---|---|---|---|")
    by_size = sorted(lists, key=lambda n: -len(lists[n]))
    for name in by_size:
        listed = len(mcp_tools._list_block(name, lists[name])) // 4
        print(
            f"| {name} | {len(lists[name])} | {tokens(native(name, lists[name])):,} | {listed:,} |"
        )
    print("\n| servers configured, none used | B adds | A adds | B prefix | A prefix |")
    print("|---|---|---|---|---|")
    sets = [[]] + [[n] for n in by_size] + ([by_size] if len(by_size) > 1 else [])
    for names in sets:
        b, a = costs(lists, names)
        label = ", ".join(names) if names else "none"
        print(f"| {label} | {b:,} | {a:,} | {base + b:,} | {base + a:,} |")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
