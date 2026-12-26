"""Skills: the user's and the project's own instructions, plain Markdown files loaded only when
needed.

A skill lives in <MinniCode home>/skills/<name>.md (the user's, every project) or
.minnicode/skills/<name>.md (the project's, read through the tool jail). Typing /name, or a
message holding one of its trigger words, appends it to the user's message once per session,
fenced and neutralized like an OnDemandMemory file. It is text only: it grants no tool,
approval or setting, and with no skills every request is unchanged.

Claude Code's own skills and commands are read the same way (for MinniCode opened
from Claude Code): ~/.claude/skills/<name>/SKILL.md and ~/.claude/commands/<name>.md (the
user's), .claude/skills/<name>/SKILL.md and .claude/commands/<name>.md (the project's, through
the tool jail). Read only, text only, after MinniCode's own: a MinniCode skill of the same name
wins. Only the description and the body are used; Claude Code's other frontmatter (allowed
tools, model) grants nothing here.

A plugin's skills come last (custom/plugins): only a plugin the person said yes to,
whose files are still what they said yes to. A name already taken is the plugin's name, a dash
and the skill's (`superpowers-brainstorming`). A plugin's skill longer than CAP_CHARS delivers its
first CAP_CHARS and the file's path, so the model reads the rest with read_file; the
person's own skills keep the cap as it is.

A skill the project brings (.minnicode/skills/, .claude/skills/, .claude/commands/ in the repo)
loads only once the user said yes to exactly that text (notes_trust.py), in every mode: it is
instructions the model follows, written by whoever wrote the repo.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass

from minni_code.core import claude_host
from minni_code.core import config as config_module
from minni_code.memory import loader
from minni_code.tools.fs import ToolError

PROJECT_DIR = ".minnicode/skills"
CLAUDE_SKILLS = ".claude/skills"
CLAUDE_COMMANDS = ".claude/commands"
CAP_CHARS = 4_000  # the project module cap (memory/routes.py MODULE_CAP_CHARS)
_NAME = re.compile(r"^[a-z0-9][a-z0-9-]{0,39}$")
_NOTES = {
    "user": "(a skill from your own skills folder)",
    "project": "(a skill written by the project, not by MinniCode)",
    "claude-user": "(a skill from your Claude Code folder, not written by MinniCode)",
    "claude-project": "(a skill from the project's Claude Code folder, not by MinniCode)",
    "plugin": "(a skill from the plugin {plugin}, not written by MinniCode)",
}
_WHERE = {
    "user": "yours",
    "project": "project",
    "claude-user": "Claude Code, yours",
    "claude-project": "Claude Code, project",
    "plugin": "plugin {plugin}",
}


@dataclass
class Skill:
    name: str
    source: str  # "user", "project", "claude-user", "claude-project" or "plugin"
    path: str
    description: str = ""
    words: tuple = ()
    body: str = ""
    problem: str = ""  # why it is skipped; empty when usable
    shadowed_by: str = ""
    plugin: str = ""  # the plugin's name, for a plugin's skill
    rest_at: str = ""  # a plugin's long skill: the file holding the rest

    @property
    def where(self) -> str:
        return _WHERE[self.source].format(plugin=self.plugin)

    @property
    def label(self) -> str:
        return f"skill/{self.name}"


def _builtins() -> set:
    from minni_code.cli.input import RUN_COMMANDS, SLASH_COMMANDS

    return {c.lstrip("/") for c in (*SLASH_COMMANDS, *RUN_COMMANDS)} | {"quit", "trust", "skills"}


def _parse(text: str) -> tuple[str, tuple, str]:
    """(description, trigger words, body). Frontmatter keys other than these two are
    ignored."""
    text = text.replace("\r\n", "\n").lstrip("﻿")
    description, words, body = "", (), text
    if text.startswith("---\n"):
        end = text.find("\n---", 4)
        if end != -1:
            head, body = text[4:end], text[end + 4 :]
            for line in head.split("\n"):
                key, _, value = line.partition(":")
                key, value = key.strip().lower(), value.strip()
                if key == "description":
                    description = loader.one_line(value)[:200]
                elif key == "words":
                    words = tuple(
                        w.strip().lower() for w in value.split(",") if w.strip() and len(w) < 60
                    )
    return description, words, body.strip()


def _load(name: str, source: str, path: str, read) -> Skill:
    stem = name[:-3]
    skill = Skill(stem, source, path)
    if not _NAME.match(stem):
        skill.problem = "skipped: the name must be lowercase letters, digits and dashes, up to 40"
        return skill
    try:
        text = read(path)
    except (OSError, ToolError) as e:
        skill.problem = f"skipped: {loader.one_line(e)}"
        return skill
    skill.description, skill.words, skill.body = _parse(text)
    if not skill.description and source.startswith("claude"):
        # Claude Code shows a command's first line when it has no description.
        first = skill.body.splitlines()[0].lstrip("# ") if skill.body else ""
        skill.description = loader.one_line(first)[:200]
    if len(skill.body) > CAP_CHARS:
        skill.problem = f"skipped: longer than {CAP_CHARS:,} characters"
    return skill


def _read(path: str) -> str:
    with open(path, encoding="utf-8", errors="replace") as f:
        return f.read()


def _user_skills() -> list:
    folder = config_module.USER_CONFIG_DIR / "skills"
    if not folder.is_dir():
        return []
    return [
        _load(entry.name, "user", str(entry), _read)
        for entry in sorted(folder.iterdir())
        if entry.name.endswith(".md") and entry.is_file() and not entry.is_symlink()
    ]


def _project_skills(root: str) -> list:
    from minni_code.memory.compile import _safe

    try:
        folder = _safe(root, PROJECT_DIR)
    except ToolError:
        return []  # outside the root, a reserved folder or a link: never read
    if not os.path.isdir(folder):
        return []

    def read(rel: str) -> str:
        return _read(_safe(root, rel))

    out = []
    for name in sorted(os.listdir(folder)):
        rel = f"{PROJECT_DIR}/{name}"
        if name.endswith(".md") and os.path.isfile(os.path.join(folder, name)):
            out.append(_load(name, "project", rel, read))
    return out


def _claude_user_skills() -> list:
    base = claude_host.user_dir()
    out = []
    folder = base / "skills"
    if folder.is_dir() and not folder.is_symlink():
        for entry in sorted(folder.iterdir()):
            skill_md = entry / "SKILL.md"
            if entry.is_dir() and not entry.is_symlink() and skill_md.is_file():
                if not skill_md.is_symlink():
                    out.append(_load(entry.name + ".md", "claude-user", str(skill_md), _read))
    folder = base / "commands"
    if folder.is_dir() and not folder.is_symlink():
        for entry in sorted(folder.iterdir()):
            if entry.name.endswith(".md") and entry.is_file() and not entry.is_symlink():
                out.append(_load(entry.name, "claude-user", str(entry), _read))
    return out


def _claude_project_skills(root: str) -> list:
    from minni_code.memory.compile import _safe

    def read(rel: str) -> str:
        return _read(_safe(root, rel))

    out = []
    try:
        folder = _safe(root, CLAUDE_SKILLS)
    except ToolError:
        folder = None
    if folder and os.path.isdir(folder):
        for name in sorted(os.listdir(folder)):
            rel = f"{CLAUDE_SKILLS}/{name}/SKILL.md"
            try:
                path = _safe(root, rel)
            except ToolError:
                continue  # a link or a reserved place: never read
            if os.path.isfile(path):
                out.append(_load(name + ".md", "claude-project", rel, read))
    try:
        folder = _safe(root, CLAUDE_COMMANDS)
    except ToolError:
        folder = None
    if folder and os.path.isdir(folder):
        for name in sorted(os.listdir(folder)):
            rel = f"{CLAUDE_COMMANDS}/{name}"
            if name.endswith(".md") and os.path.isfile(os.path.join(folder, name)):
                out.append(_load(name, "claude-project", rel, read))
    return out


NOT_ALLOWED = "not loaded: waiting for your yes to this project's text"


def project_files(root: str) -> list:
    """The project's skill files that would load, relative to the root (for notes_trust)."""
    found = _project_skills(root) + _claude_project_skills(root)
    return [s.path for s in found if not s.problem]


def _plugin_skills() -> list:
    from minni_code.custom import plugins

    return plugins.skills()


def find(root: str) -> list:
    """Every skill file, usable or not, with what shadows it: built-in commands win, then
    the user's skills, then the project's, then Claude Code's (the user's, the project's),
    then the plugins' (a taken name becomes `<plugin>-<name>`)."""
    builtins = _builtins()
    taken: dict = {}
    found = (
        _user_skills()
        + _project_skills(root)
        + _claude_user_skills()
        + _claude_project_skills(root)
        + _plugin_skills()
    )
    from minni_code.memory import notes_trust

    for skill in found:
        if skill.problem:
            continue
        if skill.source in ("project", "claude-project") and not notes_trust.allows(
            root, skill.path
        ):
            skill.problem = NOT_ALLOWED
            continue
        if skill.source == "plugin" and (skill.name in builtins or skill.name in taken):
            renamed = f"{skill.plugin}-{skill.name}"
            if _NAME.match(renamed) and renamed not in builtins and renamed not in taken:
                skill.name = renamed
        if skill.name in builtins:
            skill.shadowed_by = f"the built-in /{skill.name}"
        elif skill.name in taken:
            first = taken[skill.name]
            skill.shadowed_by = (
                "your skill" if first.source == "user" else f"the {first.where} skill"
            )
        else:
            taken[skill.name] = skill
    return found


def active(root: str) -> dict:
    return {s.name: s for s in find(root) if not s.problem and not s.shadowed_by}


def resolve_command(root: str, text: str):
    """(skill, the task to send) for a typed /name [args], or None when it names no skill."""
    if not text.startswith("/"):
        return None
    name, _, args = text[1:].partition(" ")
    skill = active(root).get(name)
    if skill is None:
        return None
    args = args.strip()
    task = f"Use the skill {name} for this: {args}" if args else f"Follow the skill {name}."
    return skill, task


REST_NOTE = (
    "(its first {cap:,} characters; the rest is in {path}: read it with read_file when the "
    "task needs it)"
)


def _fenced(skill: Skill) -> str:
    note = _NOTES[skill.source].format(plugin=skill.plugin)
    if skill.rest_at:
        note += "\n" + REST_NOTE.format(cap=CAP_CHARS, path=skill.rest_at)
    return (
        f"\n\n{loader.MEMORY_FENCE}{skill.label} ===\n{note}\n"
        f"{loader.neutralize(skill.body)}\n{loader.MEMORY_END}"
    )


def for_message(root: str, text: str, loaded: set, typed: Skill | None = None):
    """(text to append to the user's message, labels delivered): the typed skill and every
    skill whose trigger words the message holds, each once per session. Costs no request."""
    wanted = [typed] if typed is not None else []
    for skill in active(root).values():
        if skill.words and loader._word_hit(skill.words, text) and skill not in wanted:
            wanted.append(skill)
    out, labels = "", []
    for skill in wanted:
        key = loader.DELIVERED + skill.label
        if key in loaded:
            continue
        loaded.add(key)
        labels.append(skill.label)
        out += _fenced(skill)
    return out, labels


def listing(root: str, loaded: set | None = None) -> list:
    """Lines for /skills."""
    found = find(root)
    if not found:
        return [
            "No skills yet. A skill is a Markdown file in "
            f"{config_module.USER_CONFIG_DIR / 'skills'} (yours) or {PROJECT_DIR}/ (this "
            "project's), or a Claude Code skill or command (.claude/skills/<name>/SKILL.md, "
            ".claude/commands/<name>.md, here or in your own Claude Code folder); type /<name> "
            "to use one."
        ]
    lines = []
    for s in found:
        where = s.where
        if s.problem:
            lines.append(f"  {s.name}.md ({where}) {s.problem}")
            continue
        line = f"  /{s.name} ({where}) {s.description or '(no description)'}"
        if s.words:
            line += f"  words: {', '.join(s.words)}"
        if s.shadowed_by:
            line += f"  shadowed by {s.shadowed_by}"
        elif loaded and loader.DELIVERED + s.label in loaded:
            line += "  (loaded this session)"
        lines.append(line)
    return lines
