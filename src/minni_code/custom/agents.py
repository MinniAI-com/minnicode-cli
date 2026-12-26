"""Saved agents: a reusable
specialist. Standing instructions, the tool groups it may use, and up to three of the user's own
skills; the terminal works as one through /agent and --agent (custom/roles.py). One JSON file each
(custom/library.py): MinniCode's built-ins in builtin_agents/, the user's own in `<home>/agents/`.
An agent only narrows: a child agent's tools are what it has today intersected with its agent's
groups. Its file may also name up to four of the user's own MCP servers (`mcp`,
agent_servers.py) and recommend how its work is checked (`check`, agent_check.py)."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Optional

from minni_code import extensions
from minni_code.core import child_agent, config, tool_records
from minni_code.custom import agent_check, agent_servers, library

KEYS = ("name", "title", "about", "instructions", "tools", "skills", "mcp", "check")
INSTRUCTIONS_CHARS = 2000
# The folders of MinniCode's home that are the terminal's. In any other, an app may keep a file that
# names an agent.
OWN_FOLDERS = frozenset(
    "agents archived chrome locks logs mcp memory plugins projects reports sessions skills".split()
)
MAX_FILE_BYTES = 1_000_000
MAX_SKILLS = 3
# What each group lets an agent use, from each tool's record (tool_records.Tool.child). `read` is
# always on. A tool in no group is either refused to every child (rules.REFUSED_TOOLS,
# rules.HELP_TOOLS), a room tool, or in ALWAYS (tests/custom/test_child_agent_tools.py fails on
# a new tool in none of them).
GROUP_ORDER = ("read", "edit", "tests", "shell", "web")
_IN_A_GROUP = sorted(
    (t for t in tool_records.TOOLS if isinstance(t.child, tool_records.Group)),
    key=lambda t: (GROUP_ORDER.index(t.child.name), t.child.place),
)
TOOL_GROUPS = {
    group: frozenset(t.name for t in _IN_A_GROUP if t.child.name == group) for group in GROUP_ORDER
}
# Planning a task, loading a tool's schema and asking the person (ask_user: a child's question
# goes to the developer): no reach of their own.
ALWAYS = tool_records.names(lambda t: t.child == tool_records.ALWAYS) | {"load_tools"}
GROUP_WORDS = {
    "read": "read files, search, git status and diff, recall memory",
    "edit": "write, edit, move and delete files, save memory",
    "tests": "run the project's tests",
    "shell": "run commands (which can also change files)",
    "web": "read web pages and search the web (each asks)",
}
# Each tool an agent may be given on its own, in the order the Agents tab lists them, with its
# plain words. An agent's `tools` names a whole group, or single tools of one; `read` is always
# on whole.
TOOL_WORDS = {t.name: t.child.words for t in _IN_A_GROUP}


@dataclass(frozen=True)
class Agent:
    name: str
    title: str
    about: str
    instructions: str
    tools: Optional[tuple]  # groups and single tools (normal_tools); None: every tool today
    skills: tuple
    builtin: bool = False
    # ((server, tools or None), ...): the user's own MCP servers it may use.
    mcp: tuple = ()
    # The check its work wants, in plan.json's verify form ("tests", "review", "skip" or
    # {"check": ...}); None: it recommends none. Not in the snapshot, so no pin changes.
    check: object = None


def user_skills() -> dict:
    """The user's own usable skills by name (never a project's or Claude Code's)."""
    from minni_code.custom import skills

    return {s.name: s for s in skills._user_skills() if not s.problem}


def problems(raw) -> list[str]:
    if not isinstance(raw, dict):
        return ["an agent must be a JSON object"]
    if library.unsavable(raw):
        return [library.UNSAVABLE.format(word="agent")]
    found: list[str] = []
    for key in raw:
        if key == "model":
            found.append("an agent has no model of its own yet; it uses the plan's")
        elif key not in KEYS:
            found.append(f"an agent has no {key!r}; it holds only {', '.join(KEYS)}")
    found += KIND.name_problems(raw.get("name"))
    # An agent goes by its name alone: a title is still read from an older file, and ignored.
    found += library.text_problems(raw, "title", library.TITLE_CHARS, "", needed=False)
    found += library.text_problems(raw, "about", library.ABOUT_CHARS, "", needed=False)
    found += library.text_problems(raw, "instructions", INSTRUCTIONS_CHARS, "")
    tools = raw.get("tools")
    if tools is not None:
        if not isinstance(tools, list) or not all(isinstance(t, str) for t in tools):
            found.append("tools must be a list of tool groups and tools")
        else:
            unknown = [t for t in tools if not known_tool(t)]
            if unknown:
                found.append(
                    f"there is no tool or tool group {unknown[0]!r}; the groups are "
                    + ", ".join(GROUP_ORDER)
                )
            if len(set(tools)) != len(tools):
                found.append("tools names a tool or group twice")
    wanted = raw.get("skills", [])
    if not isinstance(wanted, list) or not all(isinstance(s, str) for s in wanted):
        found.append("skills must be a list of your skills' names")
    elif len(wanted) > MAX_SKILLS:
        found.append(f"an agent may preload at most {MAX_SKILLS} skills")
    elif wanted:
        have = user_skills()
        for name in wanted:
            if name not in have:
                found.append(f"you have no skill named {name} in your own skills folder")
    found += agent_servers.problems(raw.get("mcp"))
    if "check" in raw:
        found += [f"check: {p}" for p in agent_check.verify_problems(raw["check"])]
    return found


def parse(raw: dict, builtin: bool = False) -> Agent:
    found = problems(raw)
    if found:
        raise library.LibraryError(found)
    tools = raw.get("tools")
    return Agent(
        name=raw["name"],
        title=raw["name"],
        about=str(raw.get("about") or "").strip(),
        instructions=raw["instructions"].strip(),
        tools=None if tools is None else normal_tools(tools),
        skills=tuple(raw.get("skills", [])),
        builtin=builtin,
        mcp=agent_servers.entries(raw.get("mcp")),
        check=raw.get("check"),
    )


KIND = library.Kind(
    word="agent", called="an agent", folder="agents", problems=problems, parse=parse
)


def to_dict(agent: Agent) -> dict:
    out = {
        "name": agent.name,
        "title": agent.name,  # an older MinniCode needs one; it is the name
        "about": agent.about,
        "instructions": agent.instructions,
    }
    if agent.tools is not None:
        out["tools"] = list(agent.tools)
    if agent.skills:
        out["skills"] = list(agent.skills)
    if agent.mcp:
        out["mcp"] = agent_servers.to_file(agent.mcp)
    if agent.check is not None:
        out["check"] = agent.check
    return out


def find(name: str) -> Optional[Agent]:
    return KIND.find(name)


def save_raw(raw, overwrite: bool = False) -> Agent:
    raw = from_message(raw)
    return KIND.write(to_dict(parse(raw)) if isinstance(raw, dict) else raw, overwrite)


def used_by(name: str) -> list:
    """What names the agent: what the extension keeps, or, with none plugged in, the files an app
    left in MinniCode's home (no broken links). Only ever a reason to refuse."""
    found = list(extensions.current().agent_used_by(name))
    if found:
        return found
    for path in _apps_files():
        try:
            text = path.read_text(encoding="utf-8")
            raw = json.loads(text) if '"agent"' in text else None
        except (OSError, ValueError, RecursionError):
            continue
        if _names_agent(raw, name):
            found.append(f"{path.parent.name.removesuffix('s')} {path.stem}")
    return found


def _apps_files() -> list:
    """The small JSON files in the folders of MinniCode's home that are not the terminal's own."""
    try:
        folders = [e for e in sorted(config.user_home_dir().iterdir()) if e.is_dir()]
    except OSError:
        return []
    files = [f for e in folders if e.name not in OWN_FOLDERS for f in sorted(e.glob("*.json"))]
    return [f for f in files if f.is_file() and f.stat().st_size <= MAX_FILE_BYTES]


def _names_agent(raw, name: str) -> bool:
    rows = [raw, *(raw.get("roles") or [])] if isinstance(raw, dict) else []
    return any(isinstance(row, dict) and row.get("agent") == name for row in rows)


def delete(name: str) -> None:
    """Refused while something names it."""
    KIND.remove(name, used_by(name))


def archive(name: str) -> None:
    """Out of every list and picker, kept to restore; refused while something names it, as
    a delete is."""
    KIND.archive(name, used_by(name))


def restore(name: str) -> None:
    KIND.restore(name)


def known_tool(entry: str) -> bool:
    return entry in TOOL_GROUPS or grouped(entry) is not None


def normal_tools(entries) -> tuple:
    """An agent's tools in one form: `read`, then each group in GROUP_ORDER, whole when every
    one of its tools is named, else the tools named, in TOOL_WORDS order. Unknown names drop."""
    named = set(entries)
    out = ["read"]
    for group in GROUP_ORDER[1:]:
        tools = group_tools(group)
        if group in named or all(t in named for t in tools):
            out.append(group)
        else:
            out += [t for t in tools if t in named]
    return tuple(out)


def group_tools(group: str) -> tuple:
    return tuple(t for t in TOOL_WORDS if t in TOOL_GROUPS[group])


def expand(entries) -> frozenset:
    """Every tool `entries` gives: `read` always, a group's tools, a single tool."""
    out = set(TOOL_GROUPS["read"])
    for entry in entries:
        if entry in TOOL_GROUPS:
            out |= TOOL_GROUPS[entry]
        elif grouped(entry) is not None:
            out.add(entry)
    return frozenset(out)


def words(entries) -> str:
    """What `entries` lets a role do, for its brief or prompt: a group's words, or a tool's."""
    return "; ".join(GROUP_WORDS.get(e) or TOOL_WORDS.get(e, e) for e in normal_tools(entries))


# -- in the child ------------------------------------------------------------------------------


def allowed_tools() -> Optional[frozenset]:
    """The tools this child agent may use, from the program that started it; None when
    no agent narrows it. An unknown name gives nothing, so a garbled value leaves only `read`."""
    raw = child_agent.told("TOOLS")
    if raw is None:
        return None
    return expand(raw.split(","))


def grouped(tool_name: str) -> Optional[str]:
    for group, names in TOOL_GROUPS.items():
        if tool_name in names:
            return group
    return None


def leaves_out(tool_name: str) -> bool:
    """True when this child's agent was not given this tool, alone or in its group. A tool in no
    group (room tools, ALWAYS) is not the agent's to take away; refused tools are refused
    before."""
    allowed = allowed_tools()
    if allowed is None:
        return False
    return grouped(tool_name) is not None and tool_name not in allowed


# -- as an app's Agents tab sends one -----------------------------------------------------------


def from_message(raw) -> dict:
    """The file's form of an agent as the app sends it: no tools key for every tool, no skills
    key for none. Anything else is passed on for `problems` to refuse."""
    if not isinstance(raw, dict):
        return raw
    out = {k: v for k, v in raw.items() if not (k == "tools" and v is None)}
    if out.get("skills") == []:
        out.pop("skills")
    if out.get("mcp") == []:
        out.pop("mcp")
    elif "mcp" in out:
        out["mcp"] = agent_servers.from_message(out["mcp"])
    check = out.pop("check", None)
    if isinstance(check, dict) and check.get("mode") == "check":
        out["check"] = {"check": check.get("command", "")}
    elif isinstance(check, dict):
        out["check"] = check.get("mode")
    elif check is not None:
        out["check"] = check  # not the app's form: problems refuses it
    return out
