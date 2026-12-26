"""How the model is told of its tools: which schemas a request carries in full, and the line each
other tool gets. The schemas and the lines themselves are in core/tool_records.py."""

from minni_code.core import tool_records

TOOL_SCHEMAS = [
    tool.schema for tool in tool_records.TOOLS if tool.line != tool_records.WITH_A_SERVER
]
# Sent only when the user has a usable MCP server: with none
# configured, a request carries TOOL_SCHEMAS alone and nothing changes.
MCP_TOOL_SCHEMAS = [
    tool.schema for tool in tool_records.TOOLS if tool.line == tool_records.WITH_A_SERVER
]

EVERY_TOOL = frozenset(t["function"]["name"] for t in TOOL_SCHEMAS + MCP_TOOL_SCHEMAS)

# name -> "safe" (auto-runs) or "risky" (requires confirmation)
DANGER_CLASS = tool_records.each(lambda tool: tool.risk)


# ---- the core set and the catalogue -------------------------------------------------------
# A request carries the full schema only for the tools most coding tasks use; the rest are
# named, with their parameters and one line each, in load_tools' description, which is fixed
# for the whole session. The model calls a catalogued tool by name as it is, or calls
# load_tools first for its full instructions. The tool list never changes mid-session on the
# claude provider, so its resumed session (and Claude's prompt cache) holds; NVIDIA and
# OpenRouter also get a loaded tool's schema in later requests, for a structured call. There the
# tool list sits before the conversation, so each tool that joins it makes the provider read the
# whole conversation again as new.
CORE_TOOLS = tool_records.names(lambda tool: tool.line == tool_records.IN_FULL)

# The one line of each tool outside the core set, written by hand: whole sentences that say when
# to use it. The words an argument may take are not here: signature() reads them from the schema,
# so they cannot drift. A tool an extension adds with no line here gets its first sentence.
CATALOGUE_LINES = {
    tool.name: tool.line
    for tool in tool_records.TOOLS
    if tool.line not in (tool_records.IN_FULL, tool_records.WITH_A_SERVER)
}


def _first_sentence(text: str) -> str:
    text = " ".join(str(text or "").split())
    for end in (". ", "; "):
        cut = text.find(end)
        if 0 < cut < 90:
            return text[:cut]
    if len(text) <= 90:
        return text.rstrip(" .")
    return text[:90].rsplit(" ", 1)[0].rstrip(" ,;:(")


def signature(fn: dict) -> str:
    """How a tool is called, on one line: `manage_memory(action=list|edit, name?)`. The fixed
    words an argument takes come from its schema."""
    props = (fn.get("parameters") or {}).get("properties") or {}
    required = set((fn.get("parameters") or {}).get("required") or [])
    args = []
    for name, prop in props.items():
        words = "|".join(str(word) for word in prop.get("enum") or [])
        args.append(name + ("" if name in required else "?") + (f"={words}" if words else ""))
    return f"{fn['name']}({', '.join(args)})"


def _line(fn: dict) -> str:
    return CATALOGUE_LINES.get(fn["name"]) or _first_sentence(fn.get("description"))


def catalogue(schemas: list) -> str:
    """One line per tool outside the core set: its call shape and what it is for."""
    return "\n".join(
        f"{signature(t['function'])}: {_line(t['function'])}"
        for t in schemas
        if t["function"]["name"] not in CORE_TOOLS
    )


def load_tools_schema(schemas: list) -> dict:
    return {
        "type": "function",
        "function": {
            "name": "load_tools",
            "description": (
                "More tools you can call by name like any other (? = optional, a|b = one of these "
                "words). Call "
                "load_tools with their names first when you need a tool's full instructions.\n"
                + catalogue(schemas)
            ),
            "parameters": {
                "type": "object",
                "properties": {"names": {"type": "array", "items": {"type": "string"}}},
                "required": ["names"],
            },
        },
    }


def full_instructions(schemas: list, names: list) -> str:
    """load_tools' answer: each named tool's description and JSON parameters. Another agent's
    name for a tool (tool_args.ours) gets ours."""
    import json

    from minni_code.core import tool_args

    by_name = {t["function"]["name"]: t["function"] for t in schemas}
    parts, unknown = [], []
    for name in names or []:
        fn = by_name.get(str(name))
        if fn is None:
            meant = tool_args.ours(name, by_name)
            if meant:
                parts.append(f"{name} is {meant} here.")
                fn = by_name[meant]
        if fn is None:
            unknown.append(str(name))
            continue
        params = json.dumps(fn.get("parameters") or {}, separators=(",", ":"))
        parts.append(f"{fn['name']}: {fn.get('description', '')}\nparameters: {params}")
    if unknown:
        parts.append("Not a MinniCode tool: " + ", ".join(unknown))
    return "\n\n".join(parts) or "Name one or more tools from the list."
