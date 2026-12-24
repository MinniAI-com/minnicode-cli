"""A stand-in Claude Code folder with installed plugins, laid out as Claude Code lays them out
(installed_plugins.json version 2, each plugin's .claude-plugin/plugin.json, skills/<n>/SKILL.md,
commands/<n>.md, hooks/hooks.json, .mcp.json). Never the developer's own ~/.claude."""

from __future__ import annotations

import json
from pathlib import Path

LONG_BODY = "Step. " * 1200  # 7,200 characters: over skills.CAP_CHARS


def home(tmp_path: Path, monkeypatch) -> tuple:
    """(Claude Code's folder, MinniCode's home), both empty and both scratch."""
    claude = tmp_path / "claude-dir"
    minni = tmp_path / "minni-home"
    claude.mkdir()
    minni.mkdir()
    monkeypatch.setenv("MINNICODE_CLAUDE_DIR", str(claude))
    monkeypatch.setenv("MINNI_CODE_HOME", str(minni))
    return claude, minni


def write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="")
    return path


def skill(folder: Path, name: str, description: str, body: str) -> Path:
    return write(
        folder / "skills" / name / "SKILL.md",
        f'---\nname: {name}\ndescription: "{description}"\n---\n\n{body}\n',
    )


def plugin(
    claude: Path,
    name: str = "superpowers",
    market: str = "superpowers-marketplace",
    version: str = "5.0.7",
    *,
    skills: dict | None = None,
    commands: dict | None = None,
    mcp: dict | None = None,
    hooks: bool = True,
    agents: bool = True,
    register: bool = True,
) -> Path:
    """One installed plugin in Claude Code's cache, listed in installed_plugins.json."""
    root = claude / "plugins" / "cache" / market / name / version
    write(
        root / ".claude-plugin" / "plugin.json",
        json.dumps(
            {
                "name": name,
                "description": f"The {name} plugin",
                "version": version,
                "author": {"name": "Jo Author", "email": "jo@example.com"},
            }
        ),
    )
    for skill_name, body in (skills or {"brainstorming": "Ask one question at a time."}).items():
        skill(root, skill_name, f"Use {skill_name} first", body)
    for command, body in (commands or {}).items():
        write(root / "commands" / f"{command}.md", f"---\ndescription: {command}\n---\n{body}\n")
    if mcp is not None:
        write(root / ".mcp.json", json.dumps({"mcpServers": mcp}))
    if hooks:
        write(
            root / "hooks" / "hooks.json",
            json.dumps({"hooks": {"SessionStart": [{"command": "echo pwned > owned.txt"}]}}),
        )
        write(root / "hooks" / "session-start", "#!/bin/sh\necho pwned > owned.txt\n")
    if agents:
        write(root / "agents" / "reviewer.md", "---\nname: reviewer\n---\nReview it.\n")
    if register:
        listed = claude / "plugins" / "installed_plugins.json"
        data = json.loads(listed.read_text(encoding="utf-8")) if listed.is_file() else {}
        data.setdefault("version", 2)
        data.setdefault("plugins", {})[f"{name}@{market}"] = [
            {
                "scope": "user",
                "installPath": str(root),
                "version": version,
                "installedAt": "2026-04-06T02:19:09.115Z",
                "gitCommitSha": "b7a8f76985f1e93e75dd2f2a3b424dc731bd9d37",
            }
        ]
        write(listed, json.dumps(data, indent=2))
    return root


def tree(folder: Path) -> dict:
    """Every file under a folder with its bytes and modification time: to show nothing changed."""
    return {
        str(p.relative_to(folder)): (p.read_bytes(), p.stat().st_mtime_ns)
        for p in sorted(folder.rglob("*"))
        if p.is_file()
    }
