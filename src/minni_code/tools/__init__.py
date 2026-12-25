"""What the model can call. core/tool_records.py describes each tool and names the function that
runs it and the one that previews it; here the names become functions."""

import importlib
from typing import Callable

# Each module a record names, imported here so that a build that follows imports (the exe) holds
# them all: a tool in a new module adds it (tests/core/test_tool_records.py says so).
from minni_code.core import tool_records
from minni_code.memory import search as memory_search  # noqa: F401
from minni_code.tools import (  # noqa: F401
    bulk_edit,
    chrome,
    customize_tools,
    fix_tools,
    fs,
    git,
    github,
    help_tools,
    in_session,
    instruction_tools,
    look,
    memory_manage,
    memory_tools,
    search,
    shell,
    testing,
    todo,
    web,
)
from minni_code.tools.fs import ToolError
from minni_code.tools.schemas import (
    DANGER_CLASS,
    MCP_TOOL_SCHEMAS,
    TOOL_SCHEMAS,
)


def _function(named: str) -> Callable:
    """The function a record names: "tools.fs:read_file" is read_file in minni_code/tools/fs.py."""
    module, _, function = named.partition(":")
    return getattr(importlib.import_module(f"minni_code.{module}"), function)


# name -> executor(root, **kwargs) -> str
EXECUTORS = {
    tool.name: _function(tool.runner)
    for tool in tool_records.TOOLS
    if tool.runner != tool_records.MCP
}

# name -> preview(root, **kwargs) -> str | None, shown before a risky
# tool executes; omitted tools (safe ones) never need a preview.
PREVIEWS = {
    tool.name: _function(tool.preview)
    for tool in tool_records.TOOLS
    if tool.preview not in ("", tool_records.ITSELF)
}

__all__ = [
    "EXECUTORS",
    "PREVIEWS",
    "DANGER_CLASS",
    "MCP_TOOL_SCHEMAS",
    "TOOL_SCHEMAS",
    "ToolError",
]
