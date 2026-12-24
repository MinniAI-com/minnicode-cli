"""The `mcp` field of a saved agent's file (custom/agents.py): which of the user's own MCP servers
it names, up to four, each with an optional list of its tools. Only the form is checked and kept
here: the terminal's roles do not use the field, and mcp/session.py enforces what a child agent
was granted."""

from __future__ import annotations

import re
from typing import Optional

from minni_code.mcp import session as mcp_session

MAX_SERVERS = mcp_session.MAX_GRANTED
MAX_TOOLS = mcp_session.MAX_TOOLS
TOOL = re.compile(r"[A-Za-z0-9_.:-]{1,64}")
BROWSER_NAME = "browser"  # an app's own browser takes this name, so no agent may name it
BROWSER = "browser is Desktop's own MinniBrowser, which no fleet agent uses"


def user_servers() -> dict:
    """The user's own servers by name, from their config.json alone: never a project's
    .minnicode.json, a repo's .mcp.json, Claude Code's list or Desktop's browser."""
    from minni_code.mcp import servers

    return {s.name: s for s in servers.user_specs() if s.name != BROWSER_NAME}


def tools_problem(name: str, tools) -> Optional[str]:
    if tools is None:
        return None
    if (
        not isinstance(tools, list)
        or not tools
        or not all(isinstance(t, str) and TOOL.fullmatch(t) for t in tools)
    ):
        return f"the tools for {name} must be a list of its tools' names, or left out for all"
    if len(tools) > MAX_TOOLS:
        return f"an agent may name at most {MAX_TOOLS} tools of {name}"
    if len(set(tools)) != len(tools):
        return f"the tools for {name} name one twice"
    return None


def problems(value, have: Optional[dict] = None) -> list[str]:
    """Why an agent's `mcp` field cannot be saved: up to MAX_SERVERS of the user's own servers,
    each with an optional list of its tools."""
    if value is None:
        return []
    if not isinstance(value, list):
        return ["mcp must be a list of your MCP servers"]
    if len(value) > MAX_SERVERS:
        return [f"an agent may use at most {MAX_SERVERS} MCP servers"]
    have = user_servers() if have is None else have
    found: list[str] = []
    seen: set = set()
    for item in value:
        if not isinstance(item, dict) or not isinstance(item.get("server"), str):
            found.append('each MCP server is {"server": its name, "tools": [its tools]}')
            continue
        extra = sorted(set(item) - {"server", "tools"})
        if extra:
            found.append(f"an MCP server of an agent has no {extra[0]!r}")
            continue
        name = item["server"]
        if name in seen:
            found.append(f"mcp names {name} twice")
            continue
        seen.add(name)
        if name == BROWSER_NAME:
            found.append(BROWSER)
        elif name not in have:
            found.append(f"you have no MCP server named {name} in your own settings")
        why = tools_problem(name, item.get("tools"))
        if why:
            found.append(why)
    return found


def entries(value) -> tuple:
    """((server, tools tuple or None), ...) from a checked `mcp` field."""
    out = []
    for item in value or []:
        tools = item.get("tools")
        out.append((item["server"], None if tools is None else tuple(tools)))
    return tuple(out)


def as_list(pairs) -> list[dict]:
    """The message's and the snapshot's form: tools null for every tool."""
    return [
        {"server": name, "tools": None if tools is None else list(tools)} for name, tools in pairs
    ]


def to_file(pairs) -> list[dict]:
    """The agent file's form: no tools key for every tool."""
    return [
        {"server": name} if tools is None else {"server": name, "tools": list(tools)}
        for name, tools in pairs
    ]


def from_message(value):
    """The file's form of what the app sends; anything malformed is passed on for `problems`."""
    if not isinstance(value, list):
        return value
    out = []
    for item in value:
        if isinstance(item, dict) and "tools" in item and item["tools"] is None:
            item = {k: v for k, v in item.items() if k != "tools"}
        out.append(item)
    return out
