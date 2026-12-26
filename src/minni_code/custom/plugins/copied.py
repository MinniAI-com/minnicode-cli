"""A plugin's agents, copied into the person's own on their word (`/plugins copy <name>`).

Claude Code's agents (`agents/<name>.md`, frontmatter and instructions) are each turned into a
MinniCode agent (instructions cut to the 2,000 cap, Claude Code's tools mapped to tool groups,
which only narrow; a `model` dropped and said so), and MinniCode's own (`minnicode/agents`, JSON)
are taken as they are. Each goes through the saved agents' own checks and is never written over
one of the person's. Only a plugin that is on, and only the bytes the yes was pinned to
(plugins.contents), are copied. A part of another kind is named and left where it is.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Callable, Optional

from minni_code.custom import agents, library, plugins

# Claude Code's tool names, as MinniCode's tool groups. Any other is dropped and said so.
CLAUDE_TOOLS = {
    "Read": "read",
    "Grep": "read",
    "Glob": "read",
    "LS": "read",
    "Edit": "edit",
    "MultiEdit": "edit",
    "Write": "edit",
    "NotebookEdit": "edit",
    "Bash": "shell",
    "BashOutput": "shell",
    "KillShell": "shell",
    "WebFetch": "web",
    "WebSearch": "web",
}


def _frontmatter(text: str) -> tuple:
    """({key: value}, body) of a markdown file with a `---` block of `key: value` lines."""
    lines = text.lstrip("\ufeff").splitlines()
    if not lines or lines[0].strip() != "---":
        return {}, text
    front = {}
    for i, line in enumerate(lines[1:], start=1):
        if line.strip() == "---":
            return front, "\n".join(lines[i + 1 :])
        key, sep, value = line.partition(":")
        if sep and key.strip():
            value = value.strip()
            if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
                value = value[1:-1]
            front[key.strip()] = value
    return {}, text


def _slug(text: str) -> str:
    out = "".join(c if c.isalnum() and c.isascii() else "-" for c in text.strip().lower())
    while "--" in out:
        out = out.replace("--", "-")
    return out.strip("-")[: library.NAME_CHARS].rstrip("-")


def agent_from_markdown(text: str, fallback: str) -> tuple:
    """(the agent's JSON, notes): a Claude Code agent as a MinniCode agent."""
    front, body = _frontmatter(text)
    notes = []
    name = _slug(front.get("name") or fallback)
    instructions = body.strip()
    if len(instructions) > agents.INSTRUCTIONS_CHARS:
        instructions = instructions[: agents.INSTRUCTIONS_CHARS].rstrip()
        notes.append(f"instructions cut to {agents.INSTRUCTIONS_CHARS:,} characters")
    raw = {"name": name, "instructions": instructions}
    about = " ".join(str(front.get("description") or "").split())
    if about:
        raw["about"] = about[: library.ABOUT_CHARS]
    if front.get("tools"):
        groups, dropped = set(), []
        for tool in (t.strip() for t in front["tools"].replace(";", ",").split(",")):
            if not tool:
                continue
            if tool in CLAUDE_TOOLS:
                groups.add(CLAUDE_TOOLS[tool])
            else:
                dropped.append(tool)
        raw["tools"] = [g for g in agents.GROUP_ORDER if g in groups] or ["read"]
        if dropped:
            notes.append("tools MinniCode has no group for were left out: " + ", ".join(dropped))
    if front.get("model"):
        notes.append(f"its model ({front['model']}) was dropped: an agent uses the plan's model")
    return raw, notes


def save_agent(raw) -> str:
    """Save one agent through the saved agents' own checks; the name it was saved under."""
    return agents.save_raw(raw).name


def offered(plugin) -> list:
    """(kind, path in the plugin) of every part /plugins copy would copy."""
    out = [("agents", rel) for rel in plugin.parts.agents]
    out += [(rel.split("/")[1], rel) for rel in plugin.parts.library]
    return out


def copy(name: str, savers: Optional[dict[str, Callable]] = None) -> list:
    """Copy an on plugin's parts into the person's own; one line each, what was copied or why
    not. `savers` is what saves each kind ("agents" alone when not given): a part of any other
    kind is left out and said so. Raises plugins.PluginRefused when the plugin is off or changed
    since the yes."""
    savers = {"agents": save_agent} if savers is None else savers
    plugin = plugins.get(name)
    if not plugin.on:
        raise plugins.PluginRefused(
            f"Say yes to {plugin.name} first (/plugins on {plugin.name}): only a plugin you use "
            "is copied."
        )
    contents = plugins.contents(plugin)
    if contents is None:
        raise plugins.PluginRefused(
            f"{plugin.name} changed since your yes: look at it again (/plugins on {plugin.name})."
        )
    lines = []
    parts = offered(plugin)
    if not parts:
        return [f"{plugin.name} has nothing to copy into your library."]
    order = [*savers]  # a kind that names another is copied after it
    parts.sort(key=lambda part: order.index(part[0]) if part[0] in savers else len(order))
    for kind, rel in parts:
        word = kind[:-1]
        stem = Path(rel).stem
        if kind not in savers:
            lines.append(f"{word} {stem}: not copied, the terminal keeps agents only")
            continue
        text = contents[rel].decode("utf-8", errors="replace")
        notes = []
        try:
            if rel.startswith("agents/"):
                raw, notes = agent_from_markdown(text, stem)
            else:
                raw = json.loads(text)
            saved = savers[kind](raw)
        except json.JSONDecodeError as e:
            lines.append(f"{word} {stem}: not copied: not valid JSON ({e.msg}, line {e.lineno})")
            continue
        except (ValueError, OSError) as e:  # every library's refusal is a ValueError
            lines.append(f"{word} {stem}: not copied: {e}")
            continue
        said = f"{word} {saved}: copied into your library"
        if notes:
            said += " (" + "; ".join(notes) + ")"
        lines.append(said)
    return lines
