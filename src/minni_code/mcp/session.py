"""The MCP servers of this process's session. One registry per working root, made on first use,
like the todo list and the /spawn runs: the tool loop has the config, not the session state.
A /spawn child gets no MCP. A child agent gets only the user's own
servers its agent names, as Start pinned them: the orchestrator hands the grant down in
the child's environment (core/child_agent.told), and a server whose settings changed since Start is
refused."""

import json
import os
import re
import threading
from typing import Optional

from minni_code.core import child_agent as children
from minni_code.mcp.servers import Registry, ServerSpec, spec_key

_registry: Optional[Registry] = None
# An app's Tools tab lists the servers on its own thread, during a turn too: one registry only.
_lock = threading.Lock()

# A child agent's grant, set by the program that started it, from the pin, never by a
# model: {"task": <task id>, "servers": [{"server", "tools" (null for all), "key"}]}.
MAX_GRANTED = 4
MAX_TOOLS = 32
_NAME = re.compile(r"[a-z0-9-]{1,32}")
_KEY = re.compile(r"[0-9a-f]{64}")
_TOOL = re.compile(r"[A-Za-z0-9_.:-]{1,64}")
NO_GRANT = "MCP servers are not available to this child agent: its role names none"
NOT_GRANTED = "MCP server {name} is not one your role may use"
NOT_YOURS = (
    "MCP server {name} is not one of the developer's own servers, so no child agent may use it"
)
CHANGED = "your settings for {name} changed since Start; edit the plan to approve them again"
# The grant of a run nobody watches: each ticked tool's digest.
TOOL_CHANGED = (
    "{name}.{tool} changed since it was approved to run with nobody watching, so it does not run"
)
TOOL_NOT_GRANTED = "{name}.{tool} is not one of the tools your role may use on {name}"


def _key(root: str) -> str:
    return os.path.normcase(os.path.realpath(root))


def registry(root: str) -> Registry:
    global _registry
    with _lock:
        if _registry is None or _key(_registry.root) != _key(root):
            if _registry is not None:
                _registry.stop_all()
            _registry = Registry(root)
        return _registry


def reset() -> None:
    """Stop every server and read the configuration again on next use (/trust, tests)."""
    global _registry
    with _lock:
        if _registry is not None:
            _registry.stop_all()
        _registry = None


def is_spawn_child() -> bool:
    """A /spawn child or a child agent. Neither starts the github server at launch or gets
    the browser of the app that started it; a child agent may still have a grant (child_agent,
    grant)."""
    return bool(os.environ.get("MINNI_RUN_PARENT") or children.is_child())


def is_run_child() -> bool:
    """A /spawn child: no MCP at all."""
    return bool(os.environ.get("MINNI_RUN_PARENT"))


def child_agent() -> bool:
    return children.is_child() and not is_run_child()


def _entry(raw) -> Optional[tuple]:
    if not isinstance(raw, dict):
        return None
    name, key, tools = raw.get("server"), raw.get("key"), raw.get("tools")
    if not isinstance(name, str) or not _NAME.fullmatch(name):
        return None
    if not isinstance(key, str) or not _KEY.fullmatch(key):
        return None
    if tools is not None:
        if (
            not isinstance(tools, list)
            or len(tools) > MAX_TOOLS
            or not all(isinstance(t, str) and _TOOL.fullmatch(t) for t in tools)
        ):
            return None
        tools = frozenset(tools)
    digests = raw.get("digests")
    if digests is not None:
        # Of a run nobody watches: exactly one digest for each tool it lists, and a list of them.
        if (
            tools is None
            or not isinstance(digests, dict)
            or set(digests) != set(tools)
            or not all(isinstance(d, str) and _KEY.fullmatch(d) for d in digests.values())
        ):
            return None
        digests = dict(digests)
    return name, {"tools": tools, "key": key, "digests": digests}


def grant() -> Optional[dict]:
    """This child agent's grant, or None: outside a child agent, in a /spawn child, with no
    grant, or one that does not hold together (then nothing is granted)."""
    if not child_agent():
        return None
    try:
        raw = json.loads(children.told("MCP") or "null")
    except ValueError:
        return None
    if not isinstance(raw, dict) or not isinstance(raw.get("task"), str):
        return None
    listed = raw.get("servers")
    if not isinstance(listed, list) or not listed or len(listed) > MAX_GRANTED:
        return None
    servers = {}
    unattended = raw.get("unattended", False)
    if not isinstance(unattended, bool):
        return None
    for item in listed:
        entry = _entry(item)
        if entry is None or entry[0] in servers:
            return None
        if unattended != (entry[1]["digests"] is not None):
            return None  # only a run nobody watches names a digest, and then for every tool
        servers[entry[0]] = entry[1]
    return {"task": raw["task"], "servers": servers, "unattended": unattended}


def refusal(spec: ServerSpec) -> Optional[str]:
    """Why this process may not use the server, or None. Only a child agent is limited here;
    elsewhere trust (/trust) decides, as before."""
    if not child_agent():
        return None
    granted = grant()
    if granted is None:
        return NO_GRANT
    if spec.builtin or spec.source != "user":
        return NOT_YOURS.format(name=spec.name)
    entry = granted["servers"].get(spec.name)
    if entry is None:
        return NOT_GRANTED.format(name=spec.name)
    if spec_key(spec) != entry["key"]:
        return CHANGED.format(name=spec.name)
    return None


def granted_now(name) -> bool:
    """A child agent's server in this session's registry that its grant names, unchanged since
    Start: Start approved starting it. False outside a child agent, where starting asks."""
    if not child_agent() or grant() is None or not isinstance(name, str):
        return False
    with _lock:
        current = _registry
    if current is None or name not in current.names():
        return False
    spec = current.server(name).spec
    return spec.trusted and refusal(spec) is None


def tool_allowed(server: str, tool) -> bool:
    """Whether this process may see and call the tool: always outside a child agent; inside,
    only a tool its grant lists for the server (every tool when the grant lists none)."""
    if not child_agent():
        return True
    granted = grant()
    entry = granted["servers"].get(server) if granted else None
    if entry is None:
        return False
    return entry["tools"] is None or tool in entry["tools"]


def tool_changed(server: str, tool: dict) -> Optional[str]:
    """In a run nobody watches, why a ticked tool may not run: its description or schema differ from
    what was approved (U8, again at the call). None elsewhere and when it is unchanged."""
    granted = grant()
    entry = granted["servers"].get(server) if granted else None
    if entry is None or entry["digests"] is None:
        return None
    from minni_code.mcp.servers import tool_digest

    name = tool.get("name")
    if entry["digests"].get(name) != tool_digest(tool):
        return TOOL_CHANGED.format(name=server, tool=name)
    return None


def log_suffix() -> str:
    """A child agent's server logs apart from the developer's own:
    logs/mcp-<server>-<run>-<task>.log."""
    granted = grant()
    if granted is None:
        return ""
    run = re.sub(r"[^A-Za-z0-9-]", "-", children.run_id())[:60]
    task = re.sub(r"[^A-Za-z0-9-]", "-", granted["task"])[:60]
    return f"-{run}-{task}"


def available(root: str) -> list[ServerSpec]:
    """The servers the model may use: configured and trusted; none in a /spawn child; in a
    child agent only the user's own servers its grant names, unchanged since Start."""
    if is_run_child():
        return []
    servers = registry(root).servers() if not child_agent() or grant() else []
    return [s.spec for s in servers if s.spec.trusted and refusal(s.spec) is None]
