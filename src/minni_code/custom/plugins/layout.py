"""Plugins already on this computer, read where they are.

A plugin is Claude Code's layout as it is: `.claude-plugin/plugin.json`, `skills/<name>/SKILL.md`,
`commands/<name>.md`, an MCP list (`.mcp.json`, or `mcpServers` in plugin.json), Claude Code's
agents (`agents/<name>.md`) and MinniCode's own library parts (`minnicode/agents`, an app's kinds,
`steps`, the library's JSON), and parts MinniCode never uses (`hooks/`, scripts). Only the
files MinniCode would use are read, and their names and bytes make the plugin's digest: the yes
is pinned to it. A hook file is never opened,
only named as not used. Nothing here writes, and nothing here runs a program.
"""

from __future__ import annotations

import hashlib
import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal, Optional, Protocol

from minni_code.core import claude_host

Source = Literal["claude", "minnicode"]
MANIFEST = ".claude-plugin/plugin.json"
MCP_FILE = ".mcp.json"
INSTALLED = "installed_plugins.json"
MAX_FILE_BYTES = 1_000_000  # a file MinniCode would use, bigger than this, is not read
MAX_PARTS = 200  # skills or commands read from one plugin
# The library's own JSON a plugin may carry, copied only on the person's /plugins copy.
LIBRARY = "minnicode"  # its folder: <kind>/<name>.json, of any kind an app keeps
MAX_KINDS = 20
PLUGIN_ROOT = "${CLAUDE_PLUGIN_ROOT}"
SOURCE_LABELS = {"claude": "Claude Code", "minnicode": "added to MinniCode"}
# Named on the card as not used, from whether the folder or key exists: never opened.
NOT_USED_FOLDERS = (
    ("hooks", "hooks (never run)"),
    ("scripts", "scripts (never run)"),
    ("bin", "programs (never run)"),
)


@dataclass(frozen=True)
class Parts:
    skills: tuple = ()  # the skill files' paths in the plugin: skills/<n>/SKILL.md, commands/<n>.md
    mcp: tuple = ()  # the MCP servers' names
    agents: tuple = ()  # Claude Code's agents: agents/<n>.md
    library: tuple = ()  # MinniCode's library JSON: minnicode/<kind>/<n>.json
    not_used: tuple = ()  # hooks, scripts: named only, never read further


@dataclass(frozen=True)
class Found:
    id: str  # "<plugin>@<marketplace>" for Claude Code's
    name: str
    version: str
    author: str
    source: Source
    path: Path
    digest: str
    parts: Parts
    description: str = ""
    where: str = ""  # Claude Code's marketplace name
    files: tuple = ()  # every file the digest covers, as paths in the plugin
    mcp_files: tuple = ()  # the files of those that list MCP servers
    on: bool = False  # said yes to, and the files are still what was said yes to
    changed: bool = False  # said yes to, and a file changed since: off until asked again
    new: bool = False  # not shown before (plugins_seen.json)
    problem: str = ""

    @property
    def skill_names(self) -> list:
        return [skill_name(rel) for rel in self.parts.skills]

    @property
    def library_names(self) -> list:
        """ "agent reviewer": what /plugins copy would offer the library."""
        out = [f"agent {Path(rel).stem}" for rel in self.parts.agents]
        for rel in self.parts.library:
            kind, name = rel.split("/")[1], Path(rel).stem
            out.append(f"{kind[:-1]} {name}")
        return out

    def card(self) -> str:
        """The terminal's card: what the plugin is, where it is, what it would add and what is
        never used. Plain text; the caller prints it without markup."""
        head = f"{self.name}"
        if self.version:
            head += f" {self.version}"
        if self.author:
            head += f" by {self.author}"
        source = SOURCE_LABELS[self.source]
        head += f" ({source}{', ' + self.where if self.where else ''})"
        lines = [head]
        if self.description:
            lines.append(f"  {self.description}")
        lines.append(f"  At: {self.path}")
        names = self.skill_names
        lines.append(
            "  Skills it would add: " + (", ".join(f"/{n}" for n in names) if names else "none")
        )
        lines.append(
            "  MCP servers it would offer in /mcp, each on its own yes: "
            + (", ".join(self.parts.mcp) if self.parts.mcp else "none")
        )
        if self.library_names:
            lines.append(
                "  For your library, copied only on /plugins copy: " + ", ".join(self.library_names)
            )
        lines.append(
            "  Not used: " + (", ".join(self.parts.not_used) if self.parts.not_used else "nothing")
        )
        if self.problem:
            lines.append(f"  ! {self.problem}")
        elif self.on:
            lines.append(f"  On. /plugins off {self.name} stops using it.")
        elif self.changed:
            lines.append(
                f"  Off: a file changed since your yes. /plugins on {self.name} to look again."
            )
        else:
            lines.append(f"  Off. /plugins on {self.name} to use it.")
        return "\n".join(lines)


class Finder(Protocol):
    def installed(self) -> tuple: ...  # (list of Found, notes)


def skill_name(rel: str) -> str:
    """skills/<name>/SKILL.md and commands/<name>.md are both /<name>."""
    parts = rel.split("/")
    return parts[1] if parts[0] == "skills" else parts[-1][:-3]


def read_bytes(path: Path) -> bytes:
    """One file MinniCode would use: never through a link, never a big one."""
    if path.is_symlink():
        raise OSError("a link, never followed")
    with open(path, "rb") as f:
        data = f.read(MAX_FILE_BYTES + 1)
    if len(data) > MAX_FILE_BYTES:
        raise OSError(f"larger than {MAX_FILE_BYTES:,} bytes")
    return data


def _json(data: bytes) -> dict:
    try:
        found = json.loads(data.decode("utf-8-sig"))
    except (ValueError, UnicodeDecodeError):
        return {}
    return found if isinstance(found, dict) else {}


def _text(value) -> str:
    return " ".join(value.split())[:200] if isinstance(value, str) else ""


def _author(value) -> str:
    if isinstance(value, dict):
        return _text(value.get("name"))
    return _text(value)


def _inside(root: Path, rel: str) -> Optional[str]:
    """A path the manifest names, as a path in the plugin; None when it leaves the plugin."""
    if not isinstance(rel, str) or not rel.strip():
        return None
    clean = rel.strip().replace("\\", "/")
    while clean.startswith("./"):
        clean = clean[2:]
    if clean.startswith("/") or ":" in clean or ".." in clean.split("/"):
        return None
    return clean


def _real_file(root: Path, rel: str) -> bool:
    path = root / rel
    return path.is_file() and not path.is_symlink()


def _listed(root: Path, folder: str, suffix: str) -> list:
    """The real files `<folder>/*<suffix>` of the plugin, sorted, at most MAX_PARTS."""
    path = root / folder
    if not path.is_dir() or path.is_symlink():
        return []
    names = [e for e in sorted(os.listdir(path)) if e.endswith(suffix)][:MAX_PARTS]
    return [f"{folder}/{e}" for e in names if _real_file(root, f"{folder}/{e}")]


def library_files(root: Path) -> tuple:
    """(Claude Code's agent files, MinniCode's library files), by name only."""
    agents = _listed(root, "agents", ".md")
    top, library = root / LIBRARY, []
    if top.is_dir() and not top.is_symlink():
        for kind in sorted(os.listdir(top))[:MAX_KINDS]:
            library += _listed(root, f"{LIBRARY}/{kind}", ".json")
    return tuple(agents), tuple(library)


def used_files(root: Path, manifest: dict) -> tuple:
    """(skill files, MCP files) MinniCode would use, as paths in the plugin. Only names are
    looked at here; nothing is opened."""
    skills = []
    folder = root / "skills"
    if folder.is_dir() and not folder.is_symlink():
        for entry in sorted(os.listdir(folder))[:MAX_PARTS]:
            sub = folder / entry
            if (
                sub.is_dir()
                and not sub.is_symlink()
                and _real_file(root, f"skills/{entry}/SKILL.md")
            ):
                skills.append(f"skills/{entry}/SKILL.md")
    folder = root / "commands"
    if folder.is_dir() and not folder.is_symlink():
        for entry in sorted(os.listdir(folder))[:MAX_PARTS]:
            if entry.endswith(".md") and _real_file(root, f"commands/{entry}"):
                skills.append(f"commands/{entry}")
    mcp = []
    if _real_file(root, MCP_FILE):
        mcp.append(MCP_FILE)
    named = (
        _inside(root, manifest.get("mcpServers"))
        if isinstance(manifest.get("mcpServers"), str)
        else None
    )
    if named and named not in mcp and _real_file(root, named):
        mcp.append(named)
    return tuple(skills), tuple(mcp)


def not_used(root: Path, manifest: dict, extra: tuple = ()) -> tuple:
    """What the plugin has that MinniCode never uses, from names only. `extra`: what was left
    out when it was added (hooks, never copied)."""
    out = list(extra)
    for folder, label in NOT_USED_FOLDERS:
        if label in out:
            continue
        if (root / folder).exists() or (folder == "hooks" and "hooks" in manifest):
            out.append(label)
    if "lspServers" in manifest:
        out.append("language servers (never run)")
    return tuple(out)


def digest_of(contents: dict) -> str:
    """SHA-256 over the name and bytes of every file MinniCode would use."""
    h = hashlib.sha256()
    for rel in sorted(contents):
        data = contents[rel]
        h.update(rel.encode("utf-8") + b"\0" + str(len(data)).encode("ascii") + b"\0" + data)
    return h.hexdigest()


def snapshot(root: Path, files) -> tuple:
    """(digest, {path: bytes}, problem): every used file read once, so what is checked is what
    is delivered. A file that cannot be read is a problem, and the plugin cannot be turned on."""
    contents, problem = {}, ""
    for rel in files:
        try:
            contents[rel] = read_bytes(root / rel)
        except OSError as e:
            problem = problem or f"{rel} could not be read: {e}"
            contents[rel] = b"\0unreadable"
    return digest_of(contents), contents, problem


def mcp_servers(contents: dict, files, manifest: dict) -> list:
    """(name, raw entry) of each MCP server the plugin lists, in its .mcp.json, a file the
    manifest names, or the manifest's own `mcpServers`."""
    out: dict = {}
    tables = []
    if isinstance(manifest.get("mcpServers"), dict):
        tables.append(manifest["mcpServers"])
    for rel in files:
        data = _json(contents.get(rel, b""))
        inner = data.get("mcpServers")
        tables.append(inner if isinstance(inner, dict) else data)
    for table in tables:
        for name, raw in table.items():
            if isinstance(name, str) and name.strip() and isinstance(raw, dict):
                if raw.get("command") or raw.get("url") or raw.get("httpUrl"):
                    out.setdefault(name, raw)
    return list(out.items())


def read_plugin(
    root: Path,
    *,
    plugin_id: str,
    source: Source,
    fallback_name: str,
    version: str = "",
    where: str = "",
    extra_files: tuple = (),
    left_out: tuple = (),
) -> tuple:
    """(Found, {path: bytes}) for one plugin folder."""
    problem = ""
    manifest: dict = {}
    if _real_file(root, MANIFEST):
        try:
            manifest = _json(read_bytes(root / MANIFEST))
        except OSError as e:
            problem = f"{MANIFEST} could not be read: {e}"
    skills, mcp = used_files(root, manifest)
    agents, library = library_files(root)
    files = tuple(f for f in (MANIFEST,) if _real_file(root, f)) + skills + mcp + agents + library
    files += extra_files
    digest, contents, unread = snapshot(root, files)
    problem = problem or unread
    servers = mcp_servers(contents, mcp, manifest)
    parts = Parts(
        skills=skills,
        mcp=tuple(name for name, _ in servers),
        agents=agents,
        library=library,
        not_used=not_used(root, manifest, left_out),
    )
    found = Found(
        id=plugin_id,
        name=_text(manifest.get("name")) or fallback_name,
        version=_text(manifest.get("version")) or version,
        author=_author(manifest.get("author")),
        source=source,
        path=root,
        digest=digest,
        parts=parts,
        description=_text(manifest.get("description")),
        where=where,
        files=files,
        mcp_files=mcp,
        problem=problem,
    )
    return found, contents


def manifest_of(contents: dict) -> dict:
    return _json(contents.get(MANIFEST, b""))


@dataclass
class ClaudeFinder:
    """Claude Code's installed plugins: each `installPath` in its installed_plugins.json, read
    in place (`claude_host.user_dir()`). Its user-scope installs only, and none that Claude Code's
    settings.json turns off (enabledPlugins). Read only."""

    notes: list = field(default_factory=list)

    def base(self) -> Path:
        return claude_host.user_dir() / "plugins"

    def installed(self) -> tuple:
        base = self.base()
        listed = base / INSTALLED
        if not listed.is_file():
            return [], []
        notes = []
        try:
            data = _json(read_bytes(listed))
        except OSError as e:
            return [], [f"Claude Code's plugin list ({listed}) could not be read: {e}"]
        plugins = data.get("plugins")
        if not isinstance(plugins, dict):
            return [], [
                f"Claude Code's plugin list ({listed}) is in a form MinniCode does not read"
            ]
        enabled = {}
        settings = claude_host.user_dir() / "settings.json"
        if settings.is_file():
            try:
                found = _json(read_bytes(settings)).get("enabledPlugins")
                enabled = found if isinstance(found, dict) else {}
            except OSError:
                enabled = {}
        out = []
        for key, installs in plugins.items():
            if not isinstance(key, str) or not isinstance(installs, list):
                continue
            if enabled.get(key) is False:
                continue  # turned off in Claude Code
            install = next(
                (
                    i
                    for i in installs
                    if isinstance(i, dict)
                    and i.get("scope", "user") == "user"
                    and isinstance(i.get("installPath"), str)
                ),
                None,
            )
            if install is None:
                continue
            root = Path(install["installPath"])
            name, _, market = key.partition("@")
            if not root.is_dir() or root.is_symlink():
                notes.append(f"{key}: Claude Code lists it at {root}, which is not a folder")
                continue
            found, _ = read_plugin(
                root,
                plugin_id=key,
                source="claude",
                fallback_name=name,
                version=_text(install.get("version")),
                where=market,
            )
            out.append(found)
        return out, notes
