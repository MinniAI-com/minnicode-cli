"""Plugins: the ones the person already uses in Claude Code, used in place after one yes, so they
need no second install.

A plugin is a folder of text and configuration MinniCode already knows how to use: its skills
become skills (custom/skills.py), its MCP servers are offered through the existing import path
(mcp/external.py), one yes each. It is never code loaded into the engine and never adds a tool;
its hooks and scripts are never run and its hooks file is never opened.

Nothing loads before the person said yes to exactly the files shown: the yes is kept in
`<home>/plugins.json` with a digest of those files (layout.digest_of), and a plugin whose files
changed since is off until asked again. The gate is the same in every front end. A fleet child
(and so a pipeline step) gets only the plugins its fleet's pin names, at the pinned digest
(`MINNI_FLEET_PLUGINS`); a /spawn child and a
`-p` run get none, and a role never preloads a plugin's skill (roles read only the person's own
skills).
"""

from __future__ import annotations

import dataclasses
import json
import re
from pathlib import Path

from minni_code.custom.plugins import added, layout, state
from minni_code.custom.plugins.layout import (
    MANIFEST,
    PLUGIN_ROOT,
    ClaudeFinder,
    Found,
    Parts,
    manifest_of,
    skill_name,
    snapshot,
)

__all__ = ["Found", "Parts", "PluginRefused", "found", "turn_on", "turn_off", "skills"]


class PluginRefused(ValueError):
    """A plugin that is not turned on or off; the message says why."""


def finders() -> list:
    return [ClaudeFinder(), added.MinnicodeFinder()]


# A fleet child (safety/child_rules.ENV; a pipeline's steps run as one), a /spawn run child, and the
# plugins a fleet's pin grants its children: named here, not imported, since custom/ sits below
# the fleet.
FLEET_CHILD_ENV = "MINNI_FLEET_CHILD"
RUN_CHILD_ENV = "MINNI_RUN_PARENT"
GRANT_ENV = "MINNI_FLEET_PLUGINS"
_DIGEST = re.compile(r"[0-9a-f]{64}")


@dataclasses.dataclass(frozen=True)
class Grant:
    """Which plugins reach this process. `every`: a session the person drives, where each plugin
    that is on in plugins.json does. Otherwise only `pinned` (plugin id to the digest its files
    must still hash to): a fleet child's grant from its fleet's pin, or nothing."""

    every: bool = False
    pinned: tuple = ()

    def digest_for(self, plugin: Found) -> str | None:
        """The digest this plugin's files must hash to here, or None when it may not load."""
        if self.every:
            entry = state.load().get(plugin.id) or {}
            digest = entry.get("digest")
            return digest if entry.get("on") is True and isinstance(digest, str) else None
        return dict(self.pinned).get(plugin.id)

    @property
    def none(self) -> bool:
        return not self.every and not self.pinned


def parse_grant(raw: str) -> tuple:
    """`MINNI_FLEET_PLUGINS`'s ((id, digest), ...): a JSON list of {"id", "digest"}. Anything
    that does not hold together grants nothing, never part of it."""
    try:
        items = json.loads(raw or "[]")
    except ValueError:
        return ()
    if not isinstance(items, list):
        return ()
    out = []
    for item in items:
        if not isinstance(item, dict):
            return ()
        pid, digest = item.get("id"), item.get("digest")
        if not isinstance(pid, str) or not pid or not isinstance(digest, str):
            return ()
        if not _DIGEST.fullmatch(digest):
            return ()
        out.append((pid, digest))
    return tuple(out)


def grant_here() -> Grant:
    """A session the person drives: every plugin that is on. A fleet child: only what its
    fleet's pin grants. A /spawn run and a `-p` run: none."""
    import os

    from minni_code.tools import shell

    if shell.ONE_SHOT or os.environ.get(RUN_CHILD_ENV):
        return Grant()
    if os.environ.get(FLEET_CHILD_ENV):
        return Grant(pinned=parse_grant(os.environ.get(GRANT_ENV, "")))
    return Grant(every=True)


def scan() -> tuple:
    """(every plugin found, notes about lists that could not be read). Each plugin's on,
    changed and new come from what the person said and saw."""
    saved = state.load()
    known = state.seen()
    out, notes = [], []
    for finder in finders():
        try:
            items, more = finder.installed()
        except OSError as e:
            items, more = [], [f"plugins could not be listed: {e}"]
        notes += more
        for item in items:
            entry = saved.get(item.id) or {}
            yes = entry.get("on") is True and isinstance(entry.get("digest"), str)
            on = yes and entry["digest"] == item.digest and not item.problem
            new = not on and state.fingerprint(item.id, item.digest) not in known
            out.append(dataclasses.replace(item, on=on, changed=yes and not on, new=new))
    return out, notes


def found() -> list:
    return scan()[0]


def get(name: str, plugins=None) -> Found:
    """The plugin `name` means: its id (`superpowers@superpowers-marketplace`) or its name when
    one plugin has it. Raises PluginRefused."""
    plugins = found() if plugins is None else plugins
    name = (name or "").strip()
    hits = [p for p in plugins if p.id == name] or [p for p in plugins if p.name == name]
    if not hits:
        raise PluginRefused(f"No plugin named {name}: /plugins lists the ones found.")
    if len(hits) > 1:
        raise PluginRefused(
            f"{name} names {len(hits)} plugins: use one's id, " + " or ".join(p.id for p in hits)
        )
    return hits[0]


def turn_on(plugin_id: str, *, shown: str) -> str:
    """Use a plugin from now on. `shown` is the digest of the card the person said yes to: a
    plugin whose files are no longer what was shown is refused, not turned on."""
    plugin = get(plugin_id)
    if plugin.problem:
        raise PluginRefused(f"{plugin.name} cannot be used: {plugin.problem}")
    if not shown or plugin.digest != shown:
        raise PluginRefused(
            f"{plugin.name} changed since it was shown: look at it again (/plugins), then say "
            "yes to what it holds now."
        )
    state.save_on(
        plugin.id, plugin.digest, name=plugin.name, source=plugin.source, path=str(plugin.path)
    )
    state.mark_seen([state.fingerprint(plugin.id, plugin.digest)])
    names = ", ".join(f"/{n}" for n in plugin.skill_names) or "none"
    said = f"Using the plugin {plugin.name}. Its skills: {names}."
    if plugin.parts.mcp:
        said += " Its MCP servers are offered in /mcp, each on its own yes; none was added."
    return said


def turn_off(plugin_id: str) -> str:
    plugin = get(plugin_id)
    state.save_off(plugin.id)
    return f"Stopped using the plugin {plugin.name}. Nothing in its folder was changed."


def contents(plugin: Found):
    """An on plugin's files as they were said yes to, or None (what copied.py copies)."""
    return _contents(plugin)


def _contents(plugin: Found, grant: Grant | None = None):
    """The bytes of a plugin's files, read again and checked against what this process may load
    (the person's yes, or a fleet pin's digest): None when they no longer match (changed since),
    so nothing changed is ever delivered."""
    wanted = (grant or Grant(every=True)).digest_for(plugin)
    if wanted is None:
        return None
    digest, contents, problem = snapshot(plugin.path, plugin.files)
    if problem or digest != wanted:
        return None
    return contents


def _description(text: str) -> str:
    text = text.strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in "\"'":
        text = text[1:-1].strip()
    return text


def skills() -> list:
    """The only way a plugin's text reaches a session: the skills of every plugin this process
    may load (grant_here) whose files are unchanged, as custom/skills.Skill with source
    "plugin". A skill longer than the cap carries its first CAP_CHARS and the file's path, for
    read_file."""
    grant = grant_here()
    if grant.none:
        return []
    from minni_code.custom import skills as skills_mod
    from minni_code.memory import loader

    out = []
    for plugin in found():
        if grant.every and not plugin.on:
            continue
        contents = _contents(plugin, grant)
        if contents is None:
            continue
        for rel in plugin.parts.skills:
            name = skill_name(rel)
            path = str(Path(plugin.path) / rel)
            skill = skills_mod.Skill(name, "plugin", path, plugin=plugin.name)
            if not skills_mod._NAME.match(name):
                skill.problem = (
                    "skipped: the name must be lowercase letters, digits and dashes, up to 40"
                )
                out.append(skill)
                continue
            text = contents[rel].decode("utf-8", errors="replace")
            description, words, body = skills_mod._parse(text)
            skill.description, skill.words = _description(description), words
            if not skill.description and body:
                first = body.splitlines()[0].lstrip("# ")
                skill.description = loader.one_line(first)[:200]
            if len(body) > skills_mod.CAP_CHARS:
                body, skill.rest_at = body[: skills_mod.CAP_CHARS], path
            skill.body = body
            out.append(skill)
    return out


def _with_root(value, root: str):
    if isinstance(value, str):
        return value.replace(PLUGIN_ROOT, root)
    if isinstance(value, list):
        return [_with_root(v, root) for v in value]
    if isinstance(value, dict):
        return {k: _with_root(v, root) for k, v in value.items()}
    return value


def mcp_servers() -> list:
    """(plugin, server name, raw entry) of each MCP server an on, unchanged plugin lists, with
    `${CLAUDE_PLUGIN_ROOT}` as the plugin's folder: candidates for the import cards only, never
    started or written here. Only in a session the person drives: a child imports nothing."""
    if not grant_here().every:
        return []
    out = []
    for plugin in found():
        if not plugin.on or not plugin.mcp_files and not plugin.parts.mcp:
            continue
        contents = _contents(plugin)
        if contents is None:
            continue
        manifest = manifest_of(contents) if MANIFEST in contents else {}
        for name, raw in layout.mcp_servers(contents, plugin.mcp_files, manifest):
            out.append((plugin, name, _with_root(raw, str(plugin.path))))
    return out


def new(plugins=None) -> list:
    plugins = found() if plugins is None else plugins
    return [p for p in plugins if p.new and not p.problem]


def mark_seen(plugins) -> None:
    state.mark_seen([state.fingerprint(p.id, p.digest) for p in plugins])


def offer_line(plugins=None) -> str:
    """The terminal's one line at a session's start when there is something new: never a
    question. "" when there is nothing to offer."""
    fresh = [p for p in new(plugins) if p.source == "claude"]
    if not fresh:
        return ""
    count = len(fresh)
    said = f"Found {count} plugin{'s' if count != 1 else ''} you already use in Claude Code"
    changed = sum(1 for p in fresh if p.changed)
    if changed:
        said += f" ({changed} changed since your yes, off until you look again)"
    return said + ": /plugins"


def view(plugins=None, notes=None, notice: str = "") -> dict:
    """The fields of the app's `plugins` message: the same card /plugins prints, as data."""
    if plugins is None:
        plugins, notes = scan()
    return {
        "plugins": [
            {
                "id": p.id,
                "name": p.name,
                "version": p.version,
                "author": p.author,
                "description": p.description,
                "source": p.source,
                "where": p.where,
                "path": str(p.path),
                "digest": p.digest,
                "on": p.on,
                "changed": p.changed,
                "new": p.new,
                "problem": p.problem,
                "skills": p.skill_names,
                "mcp": list(p.parts.mcp),
                "not_used": list(p.parts.not_used),
                "library": p.library_names,
            }
            for p in plugins
        ],
        "notes": list(notes or []),
        "notice": notice,
    }


# --- added plugins and lists (custom/plugins/added.py) ------------------------------------------


def add(source: str) -> Found:
    """Add a plugin from a git address, a folder or a list (`name@list`): copied into
    `<home>/plugins/<name>/` and off until turn_on. Raises PluginRefused."""
    try:
        new_id = added.add(source)
    except added.AddRefused as e:
        raise PluginRefused(f"Nothing was added: {e}") from e
    return get(new_id)


def update(name: str) -> str:
    plugin = get(name)
    try:
        _, changed = added.update(plugin.id)
    except added.AddRefused as e:
        raise PluginRefused(f"{plugin.name} was not updated: {e}") from e
    if not changed:
        return f"{plugin.name} is up to date."
    if plugin.on:
        return (
            f"Updated {plugin.name}. Its files changed, so it is off until you look at it again: "
            f"/plugins on {plugin.name}."
        )
    return f"Updated {plugin.name}. It is off: /plugins on {plugin.name} to look at it."


def remove(name: str) -> str:
    """Delete an added plugin's folder under `<home>/plugins/`; refuses Claude Code's."""
    plugin = get(name)
    try:
        added.remove(plugin.id)
    except added.AddRefused as e:
        raise PluginRefused(str(e)) from e
    state.save_off(plugin.id)
    return f"Removed the plugin {plugin.name}: its copy in MinniCode's home is deleted."


def list_add(url: str) -> str:
    try:
        name = added.list_add(url)
    except added.AddRefused as e:
        raise PluginRefused(f"No list was added: {e}") from e
    return f"Added the list {name}: /plugins browse {name} shows its plugins."


def list_remove(name: str) -> str:
    try:
        name = added.list_remove(name)
    except added.AddRefused as e:
        raise PluginRefused(str(e)) from e
    return f"Removed the list {name}. Plugins installed from it stay until you remove them."
