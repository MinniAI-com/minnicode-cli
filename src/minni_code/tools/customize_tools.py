"""customize: every customization and every setting, changed by asking (custom/changes.py says
when it asks first).

kind     name             value                         scope
setting  the setting key  its value (JSON or text)      user, or project (.minnicode.json)
identity -                identity.md text              user, or project (notes folder)
instruction a name (opt.) the rule                      user or project
skill    the skill name   its Markdown                  user, or project (.minnicode/skills/)
profile  the profile name its JSON                      user only
role     the agent name   its JSON (Agents tab form)    user only
hook     -                one hook's JSON; remove: its run line   user only
tool     the tool name    off or on                     user or project

action: set (default), remove, or undo (puts the last change's file back). The result says what
changed and where; /instructions shows it in force.
"""

from __future__ import annotations

import json
import os
from typing import Optional

from minni_code.tools.fs import ToolError

_PER_FOLDER = frozenset({"auto_mode", "allowed_commands"})  # kept per folder in the user config


def _cfg(root: str):
    from minni_code.tools.instruction_tools import _cfg as bound

    return bound(root)


def _write(path: str, text: str, what: str, key: Optional[tuple] = None) -> None:
    from minni_code.core import atomic
    from minni_code.custom import changes

    changes.remember(path, what, key)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    atomic.write_text(path, text, private=_in_home(path))


def _in_home(path: str) -> bool:
    from minni_code.core import config as config_module

    home = os.path.realpath(str(config_module.USER_CONFIG_DIR))
    return os.path.realpath(path).startswith(home + os.sep)


def _remove(path: str, what: str) -> bool:
    from minni_code.custom import changes

    if not os.path.isfile(path):
        return False
    changes.remember(path, what)
    os.remove(path)
    return True


def _project_file(cfg) -> str:
    from minni_code.core.config import PROJECT_CONFIG_NAME, host_root

    return os.path.join(host_root(cfg), PROJECT_CONFIG_NAME)


def _json_file(path: str) -> dict:
    try:
        with open(path, encoding="utf-8-sig") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _set_key(cfg, path: str, key: str, value, what: str) -> None:
    from minni_code.core import filelock
    from minni_code.custom.changes import MISSING

    with filelock.locked(path):
        data = _json_file(path)
        old = data.get(key, MISSING)
        if value is None:
            data.pop(key, None)
        else:
            data[key] = value
        _write(path, json.dumps(data, indent=2) + "\n", what, (key, old, data.get(key, MISSING)))


def _setting(cfg, name: str, value, scope: str, action: str) -> str:
    from minni_code.core import config as config_module
    from minni_code.custom import changes

    key = str(name or "").strip()
    secretish = key.lower().endswith(("key", "_token", "password", "secret"))
    if key in changes.NEVER or secretish:
        raise ToolError(
            f"{key} is not changed by asking: keys and sign-ins go through /settings, and "
            "which repo text you trust through MinniCode's own question."
        )
    if key in changes.MODEL_KEYS:
        raise ToolError(
            "The model is changed with switch_model (or /model), which asks before a paid one."
        )
    if not changes.known_setting(key):
        raise ToolError(changes.unknown_setting(key))
    if scope == "project" and changes.user_only(key):
        raise ToolError(f"{key} is yours to set, never a project's: use scope user.")
    path = str(config_module.USER_CONFIG_PATH) if scope == "user" else _project_file(cfg)
    new = None if action == "remove" else changes.coerce(key, value)
    if key in _PER_FOLDER and scope == "user":
        folder = config_module._root_key(config_module.host_root(cfg))
        table = _json_file(path).get(key)
        table = dict(table) if isinstance(table, dict) else {}
        if new is None:
            table.pop(folder, None)
        else:
            table[folder] = new
        _set_key(cfg, path, key, table, f"{key} for this folder")
    else:
        _set_key(cfg, path, key, new, f"setting {key}")
    if key in changes.SAFETY_KEYS:
        changes.mark_narrowing()  # undoing a safety setting's change asks, whichever way it went
    if hasattr(cfg, key) and key not in _PER_FOLDER and new is not None:
        try:
            setattr(cfg, key, new)
        except (TypeError, ValueError, AttributeError):
            pass
    if key == "auto_mode":
        cfg.auto_mode = bool(new)
    if new is None:
        return f"Setting {key} is back to its default (removed from {path})."
    return f"Setting {key} is now {json.dumps(new)}, in {path}."


def _identity(cfg, value: str, scope: str, action: str) -> str:
    from minni_code.custom import levels

    path = levels.user_file() if scope == "user" else levels.project_file(cfg)
    if not path:
        raise ToolError("This session has no project notes folder: use scope user.")
    if action == "remove":
        if not _remove(path, f"identity.md ({scope})"):
            return f"There was no identity.md at {path}."
        return f"Removed {path}: MinniCode's own identity text is back for that level."
    _, problems = levels.parse(str(value or ""), path)
    if problems:
        raise ToolError(
            "Not saved: "
            + "; ".join(p for _, p in problems)
            + ". Identity text goes under these headings, one per line: # IDENTITY, "
            "# WHAT YOU KNOW, # WHAT YOU DO NOT KNOW, # TONE (end one with + to add to "
            "MinniCode's text instead of replacing it), # HARD BOUNDARY + (add only)."
        )
    _write(path, str(value).strip() + "\n", f"identity.md ({scope})")
    return f"Wrote {path}."


def _instruction(cfg, name: str, value: str, scope: str, action: str) -> str:
    from minni_code.custom import changes, instructions

    if action == "remove":
        for item in instructions.find(cfg):
            if item.name == str(name or "").strip():
                changes.remember(item.path, f"instruction {item.name}")
                os.remove(item.path)
                return f"Removed the standing instruction {item.name} ({item.path})."
        raise ToolError(f"No standing instruction named {name!r}.")
    try:
        saved = instructions.save(cfg, str(value or ""), scope, name=str(name or ""))
    except ValueError as e:
        raise ToolError(f"Not saved: {str(e).rstrip('.')}.") from None
    changes.created(saved.path, f"instruction {saved.name}")
    return f"Saved the standing instruction {saved.name} in {saved.path}."


def _skill(cfg, name: str, value: str, scope: str, action: str) -> str:
    from minni_code.core import config as config_module
    from minni_code.custom import changes, skills
    from minni_code.memory import notes_trust

    name = changes.check_name(name, "A skill")
    if scope == "user":
        path = str(config_module.USER_CONFIG_DIR / "skills" / f"{name}.md")
    else:
        path = os.path.join(cfg.root, skills.PROJECT_DIR, f"{name}.md")
    if action == "remove":
        if not _remove(path, f"skill {name}"):
            raise ToolError(f"No skill {name} at {path}.")
        return f"Removed the skill {name} ({path})."
    text = str(value or "").strip()
    if isinstance(changes.parse_value(text), (dict, list)):
        raise ToolError(
            "A skill is Markdown, not JSON: the steps as plain text, optionally after a "
            "frontmatter block with description: and words: lines."
        )
    if not text or len(text) > skills.CAP_CHARS:
        raise ToolError(f"A skill is 1 to {skills.CAP_CHARS:,} characters of Markdown.")
    _write(path, text + "\n", f"skill {name}")
    if scope == "project":
        # The user approved this exact text: it loads without asking again (notes_trust.py).
        sha = notes_trust._sha(path)
        top_rel = notes_trust._rel(notes_trust._top(cfg), path) if notes_trust._GATE else None
        if sha and top_rel:
            notes_trust.answer(cfg, {top_rel: sha}, True)
    return f"Saved the skill /{name} in {path}."


def _profile(cfg, name: str, value: str, action: str) -> str:
    from minni_code.custom import changes, profiles

    name = changes.check_name(name, "A profile")
    path = os.path.join(profiles.folder(), f"{name}.json")
    if action == "remove":
        if not _remove(path, f"profile {name}"):
            raise ToolError(f"No profile {name}.")
        return f"Removed the profile {name} ({path}); it is gone from the next session or /clear."
    text = value if isinstance(value, str) else json.dumps(value)
    _write(path, text.strip() + "\n", f"profile {name}")
    found = profiles.load(path)
    if found.problem:
        changes.take_back()
        raise ToolError(f"Not saved: {found.problem}.")
    return f"Saved the profile {name} in {path}; it applies from the next session or /clear."


def _role(cfg, name: str, value: str, action: str) -> str:
    from minni_code.custom import agents, changes
    from minni_code.custom.library import LibraryError

    name = changes.check_name(name, "A role")
    path = str(agents.KIND.user_dir() / f"{name}.json")
    if action == "remove":
        try:
            changes.remember(path, f"role {name}")
            agents.delete(name)
        except LibraryError as e:
            changes._UNDO.pop()
            raise ToolError(f"Not removed: {'; '.join(e.problems).rstrip('.')}.") from None
        return f"Removed the role {name}."
    raw = changes.parse_value(value)
    if not isinstance(raw, dict):
        raise ToolError("A role is a JSON object: name, title, instructions, tools, skills, check.")
    raw["name"] = name
    changes.remember(path, f"role {name}")
    try:
        agents.save_raw(raw, overwrite=True)
    except LibraryError as e:
        changes._UNDO.pop()
        raise ToolError(f"Not saved: {'; '.join(e.problems).rstrip('.')}.") from None
    return f"Saved the role {name} in {path}; /agent {name} works as it."


def _hook(cfg, value, action: str) -> str:
    from minni_code.custom import changes, hooks

    path = hooks.path()
    data = _json_file(path)
    items = data.get("hooks") if isinstance(data.get("hooks"), list) else []
    if action == "remove":
        run = str(value or "").strip()
        kept = [h for h in items if not (isinstance(h, dict) and h.get("run") == run)]
        if len(kept) == len(items):
            raise ToolError(f"No hook runs {run!r}.")
        _write(path, json.dumps({"hooks": kept}, indent=2) + "\n", "hooks.json")
        return f"Removed the hook that ran {run!r} from {path}."
    hook = changes.parse_value(value)
    if not isinstance(hook, dict):
        raise ToolError('A hook is a JSON object: {"on": ..., "run": ..., "match": ...}.')
    items = [h for h in items if not (isinstance(h, dict) and h.get("run") == hook.get("run"))]
    items.append(hook)
    _write(path, json.dumps({"hooks": items}, indent=2) + "\n", "hooks.json")
    changes.mark_narrowing()  # a before_tool hook can refuse calls: undoing it loosens
    found, problems = hooks.load()
    if problems:
        changes.take_back()
        raise ToolError("Not saved: " + "; ".join(problems))
    return f"Added the hook ({hook.get('on')}: {hook.get('run')}) to {path}."


def _tool(cfg, name: str, value: str, scope: str) -> str:
    from minni_code.core import config as config_module
    from minni_code.custom import changes
    from minni_code.tools.schemas import TOOL_SCHEMAS

    tool = str(name or "").strip()
    if tool not in {t["function"]["name"] for t in TOOL_SCHEMAS}:
        raise ToolError(f"There is no tool named {tool!r}.")
    if tool == "customize":
        raise ToolError("customize itself stays on: it is how settings are changed back.")
    off = str(value or "off").strip().lower() != "on"
    path = str(config_module.USER_CONFIG_PATH) if scope == "user" else _project_file(cfg)
    listed = _json_file(path).get("tools_off")
    listed = [str(t) for t in listed] if isinstance(listed, list) else []
    listed = sorted(set(listed) | {tool}) if off else [t for t in listed if t != tool]
    _set_key(cfg, path, "tools_off", listed, f"{tool} {'off' if off else 'on'}")
    if off:
        changes.mark_narrowing()
    return f"{tool} is now {'off' if off else 'on'} ({path}, tools_off)."


def customize(
    root: str,
    kind: str = "",
    action: str = "set",
    name: str = "",
    value=None,
    scope: str = "user",
) -> str:
    from minni_code.custom import changes

    read = changes.normalize({"action": action, "kind": kind, "scope": scope, "name": name})
    if read is None:
        raise ToolError(
            f"action is set, remove or undo; kind one of {', '.join(changes.KINDS)}; "
            "scope user or project."
        )
    action, kind, scope, name = read
    if action == "undo":
        return changes.undo()
    if scope == "project" and kind in ("profile", "role", "hook"):
        raise ToolError(f"A {kind} is yours, in MinniCode's home: use scope user.")
    cfg = _cfg(root)
    try:
        done = _apply(cfg, kind, action, name, value, scope)
    except ValueError as e:
        raise ToolError(f"Not saved: {str(e).rstrip('.')}.") from None
    finally:
        changes.settle()
    return done + " /instructions shows what is in force; customize action undo reverts this."


def _apply(cfg, kind, action, name, value, scope) -> str:
    if kind == "setting":
        done = _setting(cfg, name, value, scope, action)
    elif kind == "identity":
        done = _identity(cfg, value, scope, action)
    elif kind == "instruction":
        done = _instruction(cfg, name, value, scope, action)
    elif kind == "skill":
        done = _skill(cfg, name, value, scope, action)
    elif kind == "profile":
        done = _profile(cfg, name, value, action)
    elif kind == "role":
        done = _role(cfg, name, value, action)
    elif kind == "hook":
        done = _hook(cfg, value, action)
    else:
        done = _tool(cfg, name, value, scope)
    return done


def preview_customize(
    root: str, kind: str = "", action: str = "set", name: str = "", value=None, scope="user"
) -> str:
    shown = value if isinstance(value, str) else json.dumps(value)
    head = f"customize {kind} {name}".strip() + f" ({scope}): {action}"
    return head + (f"\n{shown}" if shown and shown != "null" else "")
