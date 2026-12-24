"""Roles in the terminal: work as one of the agents Desktop's Agents tab keeps.

The files are custom/agents.py's, unchanged: MinniCode's built-ins
(custom/builtin_agents/) and the user's own in `<home>/agents/`; never a repository's. A role
is chosen by `minnicode --agent <name>`, by the `default_agent` setting (a project may set it: a
role only narrows what the session may do), or by `/agent <name>` in a session (`/agent off` goes
back to none).

What a role does here, as in a fleet:
- its instructions are in the system prompt under ROLE, as the user's words (a built-in's as
  MinniCode's), after the identity and before the standing instructions;
- `tools` narrows the session to those groups and single tools (agents.TOOL_GROUPS, `read`
  always on): a grouped tool the role was not given is not offered and is
  refused; a tool in no group keeps its own approval rules;
- `skills` are preloaded under the role, fenced as delivered skills;
- `check` (the fleet's meaning): "tests" asks for run_tests after the last edit, and
  {"check": "<command>"} asks for that command, before the turn ends (custom/checks.py);
- a `model` key is refused, as in Desktop. Its MCP servers are not narrowed here yet.
"""

from __future__ import annotations

OFF = ("off", "none", "")


def find(name: str):
    """The agent named, or None (a broken file is None too)."""
    from minni_code.custom import agents
    from minni_code.custom.library import LibraryError

    name = str(name or "").strip().lower()
    if name in OFF:
        return None
    try:
        return agents.find(name)
    except LibraryError:
        return None


_CURRENT: dict = {}  # name -> the agent, read once until reset(): asked per tool, per round


def reset() -> None:
    _CURRENT.clear()


def current(cfg):
    name = str(getattr(cfg, "agent", "") or "").strip().lower()
    if name not in _CURRENT:
        _CURRENT[name] = find(name)
    return _CURRENT[name]


def listing() -> list:
    """(name, title, about, builtin, problem) for /agent."""
    from minni_code.custom import agents

    out = []
    for listed in agents.KIND.load_all():
        item = listed.item
        if item is None:
            out.append((listed.name, "", "", False, "; ".join(listed.problems or ["unreadable"])))
        else:
            out.append((item.name, item.title, item.about, item.builtin, ""))
    return out


def prompt_block(cfg) -> str:
    """The ROLE block for the system prompt, or ''."""
    from minni_code.custom import agents
    from minni_code.memory import loader

    role = current(cfg)
    if role is None:
        return ""
    whose = "from MinniCode" if role.builtin else "in the user's own words"
    lines = [f"ROLE ({role.title}), {whose}: work as this for the whole session.", ""]
    lines.append(loader.neutralize(role.instructions))
    if role.tools is not None:
        lines.append("Your role may use only: " + agents.words(role.tools) + ".")
    text = "\n".join(lines)
    for skill in _skills(role):
        text += (
            f"\n\n{loader.MEMORY_FENCE}skill/{skill.name} ===\n"
            "(a skill from your own skills folder, preloaded by the role)\n"
            f"{loader.neutralize(skill.body)}\n{loader.MEMORY_END}"
        )
    return text


def _skills(role) -> list:
    from minni_code.core.config import USER_CONFIG_DIR
    from minni_code.custom import skills

    found = []
    for name in role.skills:
        path = USER_CONFIG_DIR / "skills" / f"{name}.md"
        if path.is_file() and not path.is_symlink():
            skill = skills._load(f"{name}.md", "user", str(path), skills._read)
            if not skill.problem:
                found.append(skill)
    return found


def leaves_out(cfg, tool_name: str) -> bool:
    """True when this session's role was not given this tool, alone or in its group."""
    from minni_code.custom import agents

    role = current(cfg)
    if role is None or role.tools is None:
        return False
    return agents.grouped(tool_name) is not None and tool_name not in agents.expand(role.tools)


def check_rules(cfg) -> list:
    """The role's check as must-hold rules (custom/checks.Rule)."""
    from minni_code.custom import agent_check
    from minni_code.custom.checks import Rule

    role = current(cfg)
    if role is None or role.check is None:
        return []
    label = f"role {role.name}"
    if role.check == "tests":
        return [Rule("require_tests", "run_tests", label, role.title)]
    command = str(role.check.get("check") or "").strip() if isinstance(role.check, dict) else ""
    # MinniCode's own checks are no command to type: an app runs them (agent_check.py).
    if not command or tuple(command.split()[:2]) == agent_check.PREFIX:
        return []
    return [Rule("require_command", command, label, role.title)]
