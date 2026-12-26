"""Whether this process is a child agent: this engine, started by a program that runs several agents
on one plan. What a child may do is in safety/child_rules.py.

The program sets MINNI_<NAME>_CHILD to the run's id, with a name of its own, and tells the child
what it may use in variables of the same name: MINNI_<NAME>_TOOLS, _MCP, _PLUGINS, _NOTES, _OUTSIDE
and _TASK_LIST. Any name counts, so the child of an older or a newer program is held to the same
rules. No model sets one.

With more than one name in the environment every name's limits hold: a second one never opens what
the first one closed."""

import os
import re
from typing import Optional

VARIABLE = re.compile(r"MINNI_([A-Z]+)_CHILD")


def _names() -> list:
    """The names in the variables that say this is a child: one, or none."""
    found = [VARIABLE.fullmatch(v) for v in sorted(os.environ) if os.environ[v]]
    return [match.group(1) for match in found if match]


def run_id() -> str:
    """The id of the run this child belongs to, or "" when this is no child."""
    names = _names()
    return os.environ.get(f"MINNI_{names[0]}_CHILD", "") if names else ""


def is_child() -> bool:
    return bool(_names())


def marks() -> dict:
    """What a command of this child gets, so that a MinniCode it starts is held to the same rules:
    that it is a child, its tools, and that it read outside. Never a grant: those are this child's.
    """
    parts = ("CHILD", "TOOLS", "OUTSIDE")
    every = [f"MINNI_{name}_{part}" for name in _names() for part in parts]
    return {name: os.environ[name] for name in every if name in os.environ}


def told(part: str) -> Optional[str]:
    """What the program said about `part` ("TOOLS", "MCP"): None when it said nothing, and
    outside a child. Of several names the strictest counts: it read outside when one says so, it
    has the tools that all who name some name, and a grant only when all give the same one."""
    said = [os.environ.get(f"MINNI_{name}_{part}") for name in _names()]
    if len(set(said)) < 2:
        return said[0] if said else None
    if part == "OUTSIDE":
        return "1" if "1" in said else None
    if part == "TOOLS":
        named = [set(tools.split(",")) for tools in said if tools is not None]
        return ",".join(sorted(set.intersection(*named)))
    return ""
