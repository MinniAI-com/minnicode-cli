"""Every customization and every setting, changed by asking.

One tool, `customize`, makes the change itself. When it asks first (`needs_yes`):
- a project-level change: it lands in the project's notes folder or the repository, so the user
  says yes to the exact text;
- a change that loosens safety: a USER_ONLY_KEYS setting, a hook (it runs commands later), and
  turning a tool back on;
- any change after this session read outside text (a web page, a search, an MCP result), so a
  page can never change how MinniCode works.
Any other user-level change the user asked for applies at once, shows what changed and where,
and `undo` (the tool's, or /instructions undo) puts the file back as it was.

Credentials and the trust record itself are never set this way: keys go through /settings, and
`trusted_notes` only through the question MinniCode asks (notes_trust.py).
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from typing import Optional

from minni_code import extensions

KINDS = ("setting", "identity", "instruction", "skill", "profile", "role", "hook", "tool")
ACTIONS = ("set", "remove", "undo")
NEVER = frozenset(
    {
        "openrouter_api_key",
        "nvidia_api_key",
        "anthropic_api_key",
        "api_key",
        "backend_url",
        "trusted_backend_hosts",
        "trusted_notes",  # only MinniCode's own question writes the trust record
        "github_not_now",
    }
)
# Settings that loosen what MinniCode may do: changing one by asking needs a yes. Every
# USER_ONLY_KEYS setting is written to the user's own config only, asked or not.
SAFETY_KEYS = frozenset(
    {
        "admin_mode",
        "auto_mode",
        "auto_mode_guard",
        "allowed_commands",
        "auto_approve_all",
        "auto_approve_edits",
        "auto_approve_commands",
        "local_cloud_fallback",
        "local_port",
        "use_claude",
        "user_memory_path",
        "helper_reads_errors",
        "helper_fixes",
        "helper_sends_reports",
        "reports_ai_reading",
        "protected_paths",
        "test_command",  # run_tests runs it later, unasked
        "tools_off",  # set as a whole list it can turn tools back on
    }
)
# Settings that exist only in the files (no Config field), so a name is checked against them too.
FILE_ONLY_KEYS = frozenset(
    {
        "default_agent",
        "discipline_profile",
        "always_on_budget_tokens",
        "tools_off",
        "admin_mode",
        "github_prompt",
        "helper_reads_errors",
        "helper_fixes",
        "helper_sends_reports",
        "reports_ai_reading",
        "memory_sources",
        "memory_upkeep",
        "memory_delivery",
        "memory_capture",
    }
)
_INTERNAL = frozenset(
    {
        "root",
        "memory_root",
        "gate_notes",
        "provider_pinned",
        "untrusted_project_keys",
        "keys_note",
        "agent",
    }
)
# The model is switched by switch_model or /model, which ask before a paid one.
MODEL_KEYS = frozenset({"provider", "model", "fallback_models"})
_NAME = re.compile(r"^[a-z0-9][a-z0-9-]{0,47}$")


MISSING = object()  # a key the file did not have


@dataclass
class Done:
    path: str
    before: Optional[bytes]  # None: the file did not exist
    what: str
    narrows: bool = False  # the change tightened something, so undoing it loosens: it asks
    after: Optional[bytes] = None  # what the change left in the file (settle)
    settled: bool = False
    # A change of one key of a JSON file: (key, its value before, its value after).
    key: Optional[tuple] = None


_UNDO: list = []


def reset() -> None:
    _UNDO.clear()


def _snapshot(path: str) -> Optional[bytes]:
    try:
        with open(path, "rb") as f:
            return f.read()
    except FileNotFoundError:
        return None


def remember(path: str, what: str, key: Optional[tuple] = None) -> None:
    """Call before writing `path`: what undo puts back. `key` when one key of it changes."""
    _UNDO.append(Done(path, _snapshot(path), what, key=key))


def mark_narrowing() -> None:
    """The last change tightened something (a tool off, an enforced rule, a hook)."""
    if _UNDO:
        _UNDO[-1].narrows = True


def created(path: str, what: str) -> None:
    """A file a save just created: undo removes it."""
    _UNDO.append(Done(path, None, what))


def done_lines() -> list:
    """This session's changes, newest first, for /instructions."""
    return [f"{d.what} ({d.path})" for d in reversed(_UNDO)]


def settle() -> None:
    """The change just made is done: what its file holds now is MinniCode's own."""
    for done in _UNDO:
        if not done.settled:
            done.after, done.settled = _snapshot(done.path), True


def take_back() -> None:
    """Put the last change's file back at once: the change itself turned out not to work."""
    _restore(_UNDO.pop())


def _restore(done: Done) -> None:
    from minni_code.core import atomic, read_only

    if done.before is None:
        try:
            read_only.remove(done.path)
        except FileNotFoundError:
            pass
        return
    from minni_code.tools.customize_tools import _in_home

    # Owner-only again when it is in MinniCode's home, as it was written (a restore with the
    # default mode would widen the file on macOS and Linux).
    atomic.write_bytes(done.path, done.before, private=_in_home(done.path), put_back=True)


def _restore_key(done: Done) -> bool:
    """Only the key the change set, in a file that changed since: a setting typed by hand or made
    in /settings meanwhile stays. False when that key was changed again as well."""
    from minni_code.core import atomic, filelock
    from minni_code.tools.customize_tools import _in_home, _json_file

    if done.key is None:
        return False
    key, old, new = done.key
    with filelock.locked(done.path):
        data = _json_file(done.path)
        if data.get(key, MISSING) != new:
            return False
        if old is MISSING:
            data.pop(key, None)
        else:
            data[key] = old
        text = json.dumps(data, indent=2) + "\n"
        atomic.write_text(done.path, text, private=_in_home(done.path))
    return True


CHANGED_SINCE = (
    "Not undone: {path} changed after {what}, so it stays as it is. /instructions undo force puts "
    "the old version back and keeps a copy of this one."
)


def undo(force: bool = False) -> str:
    """Put the last change's file back. The line to show. A file that changed since stays as it
    is, and so does its step, for `force` (/instructions undo force), which copies it first."""
    from minni_code.core import copies, toolresult

    if not _UNDO:
        return "Nothing to undo: no customization was changed this session."
    last, kept = _UNDO[-1], ""
    now = _snapshot(last.path)
    if now == last.before:
        pass  # it was put back by hand
    elif last.settled and now == last.after:
        _restore(last)
    elif not _restore_key(last):
        if not force:
            return toolresult.Failure(CHANGED_SINCE.format(path=last.path, what=last.what))
        if now is not None:
            copy = copies.keep(copies.new_folder(), os.path.basename(last.path), now)
            kept = f" What it said until now is kept in {copy}"
        _restore(last)
    else:
        kept = " What else changed in the file since stays."
    _UNDO.pop()
    if kept.startswith(" What else"):
        return f"Undid: {last.what} (in {last.path}).{kept}"
    return f"Undid: {last.what} ({last.path} is as it was).{kept}"


def user_only(key: str) -> bool:
    from minni_code.core import config

    return config.user_only(key)


def loosens(key: str) -> bool:
    """A setting that loosens what MinniCode may do: the engine's own, or the extension's."""
    own = extensions.current().own_settings().get(key)
    return key in SAFETY_KEYS or bool(own and own.loosens)


def normalize(args) -> Optional[tuple]:
    """(action, kind, scope, name) exactly as customize reads them, or None when any is not
    one MinniCode knows. The gate and the tool both use this, so they cannot read a call
    differently ("Scope": "Project" is the project)."""
    if not isinstance(args, dict):
        return None
    action = str(args.get("action") or "set").strip().lower()
    kind = str(args.get("kind") or "").strip().lower()
    scope = str(args.get("scope") or "user").strip().lower()
    if action not in ACTIONS or scope not in ("user", "project"):
        return None
    if action != "undo" and kind not in KINDS:
        return None
    return action, kind, scope, str(args.get("name") or "").strip()


def needs_yes(args, read_outside: bool, cfg=None, not_asked: Optional[str] = None) -> Optional[str]:
    """Why this customize call asks first, or None when it applies at once. Fails closed on
    anything unreadable or that loosens: undoing a tightening, removing an enforced rule or a
    hook, a safety setting, a tool back on. `not_asked` is why the request may not be the
    user's own (safety.not_from_user): then even a plain user-level change asks."""
    read = normalize(args)
    if read is None:
        return "the change is not readable"
    action, kind, scope, name = read
    if read_outside:
        return "this session read outside text (a page, a search or an MCP result)"
    if action == "undo":
        if _UNDO and _UNDO[-1].narrows:
            return f"undoing {_UNDO[-1].what} loosens what MinniCode may do"
        return not_asked
    if kind == "hook":
        return "a hook runs a command later" if action == "set" else "removing a hook"
    if kind == "instruction" and action == "remove" and _enforced(cfg, name):
        return "removing a rule MinniCode enforces"
    if scope == "project":
        return "a change for this project: you approve the exact text"
    if kind == "setting" and loosens(name):
        return "a setting that changes what MinniCode may do"
    if kind == "tool" and str(args.get("value") or "").strip().lower() == "on":
        return "turning a tool back on"
    return not_asked


def _enforced(cfg, name) -> bool:
    """Whether the standing instruction `name` has an enforced part; unknown counts as yes."""
    from minni_code.custom import instructions

    if cfg is None:
        return True
    for item in instructions.find(cfg):
        if item.name == str(name or "").strip():
            return bool(item.checks)
    return False


def parse_value(value):
    """A setting's value: JSON when it parses (true, 3, [..]), else the text."""
    if not isinstance(value, str):
        return value
    try:
        return json.loads(value)
    except ValueError:
        return value


def check_name(name: str, what: str) -> str:
    name = str(name or "").strip().lower()
    if not _NAME.match(name):
        raise ValueError(f"{what} needs a name: lowercase letters, digits and dashes")
    return name


def known_setting(key: str) -> bool:
    import dataclasses

    from minni_code.core.config import USER_ONLY_KEYS, Config

    fields = {f.name for f in dataclasses.fields(Config)} - _INTERNAL
    names = fields | FILE_ONLY_KEYS | set(USER_ONLY_KEYS) | set(extensions.current().own_settings())
    return key in names and key not in NEVER and not key.endswith(("_saved", "_from"))


def _json(path: str) -> dict:
    try:
        with open(path, encoding="utf-8-sig") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def file_settings(cfg, key: str) -> list:
    """[user value, project value] of a setting kept only in the files, each None when unset.
    The project's value comes from its .minnicode.json: only narrowing settings read it."""
    from minni_code.core import config as config_module

    found = [_json(str(config_module.USER_CONFIG_PATH)).get(key)]
    root = getattr(cfg, "root", "") if cfg is not None else ""
    project = None
    if root:
        try:
            top = config_module.host_root(cfg)
        except Exception:  # noqa: BLE001 - a stand-in cfg: the root itself
            top = root
        project = _json(os.path.join(top, config_module.PROJECT_CONFIG_NAME)).get(key)
    return found + [project]


def tools_off(cfg) -> set:
    """Tools the user or the project turned off (customize kind tool): both lists count."""
    out = set()
    for listed in file_settings(cfg, "tools_off"):
        if isinstance(listed, list):
            out |= {str(t) for t in listed if t != "customize"}
    return out


DISCIPLINE = ("full", "routing", "none")
# Interface P3's routing profile: the rules on what to load (ids 5, 15, 16, 22, 23, 26).
ROUTING_RULES = (5, 15, 16, 22, 23, 26)
# The order the discipline block lists its first section.
CONTEXT_RULES = (5, 15, 16, 17, 18, 19, 20, 21, 22, 23, 24, 25, 26)
NL = chr(10)


def discipline(cfg) -> str:
    """The discipline profile in force: the project's choice, else the user's, else full."""
    user, project = file_settings(cfg, "discipline_profile")
    for value in (project, user):
        if isinstance(value, str) and value.strip().lower() in DISCIPLINE:
            return value.strip().lower()
    return "full"


def apply_discipline(raw: str, profile: str) -> str:
    """AlwaysOnMemory.md with the discipline block cut to `profile`. The markers stay."""
    from minni_code.custom.levels import INSTRUCTIONS_END, INSTRUCTIONS_START

    if profile == "full" or INSTRUCTIONS_START not in raw or INSTRUCTIONS_END not in raw:
        return raw
    head, rest = raw.split(INSTRUCTIONS_START, 1)
    block, tail = rest.split(INSTRUCTIONS_END, 1)
    if profile == "none":
        return head + INSTRUCTIONS_START + NL + INSTRUCTIONS_END + tail
    lines, kept, n, section = block.split(NL), [], 0, 0
    for line in lines:
        if line.startswith("### "):
            section += 1
            if section > 1:
                break
        if line.startswith("- ") and section == 1:
            rule = CONTEXT_RULES[n] if n < len(CONTEXT_RULES) else None
            n += 1
            if rule not in ROUTING_RULES:
                continue
        kept.append(line)
    return head + INSTRUCTIONS_START + NL.join(kept).rstrip() + NL + INSTRUCTIONS_END + tail


def budget(cfg) -> int:
    """The always-loaded token budget /instructions measures against (interface O6): the
    user's always_on_budget_tokens, else 2,000."""
    user, _ = file_settings(cfg, "always_on_budget_tokens")
    if isinstance(user, int) and not isinstance(user, bool) and 500 <= user <= 50_000:
        return user
    return 2_000


_TRUE = ("true", "yes", "on", "1")
_FALSE = ("false", "no", "off", "0")
# Settings kept only in the files, with the shape each takes (FILE_ONLY_KEYS).
_FILE_SHAPES = {
    "default_agent": str,
    "discipline_profile": DISCIPLINE,
    "always_on_budget_tokens": (500, 50_000),
    "tools_off": list,
    "admin_mode": bool,
    "helper_reads_errors": bool,
    "helper_fixes": bool,
    "helper_sends_reports": bool,
    "reports_ai_reading": ("ask", "always", "never"),
    "memory_sources": ("trimmed", "full", "off"),
    "memory_upkeep": bool,
    # "all" is not a choice: an unknown value would read as "mine" (memory/delivery.py).
    "memory_delivery": ("mine", "off"),
    # "on" is not built in the trial: an unknown value reads as "propose" (capture_setting.py).
    "memory_capture": ("propose", "off"),
}


def _shape(key: str):
    import dataclasses

    from minni_code.core.config import Config

    if key in _FILE_SHAPES:
        return _FILE_SHAPES[key]
    own = extensions.current().own_settings().get(key)
    if own is not None:
        return own.shape
    if key == "theme":
        from minni_code.cli import ui

        return tuple(ui.THEMES)
    for field in dataclasses.fields(Config):
        if field.name == key:
            default = field.default
            if default is dataclasses.MISSING and field.default_factory is not dataclasses.MISSING:
                default = field.default_factory()
            if isinstance(default, bool):
                return bool
            if isinstance(default, int):
                return (0, None)
            if isinstance(default, list):
                return list
            return str
    return None  # a user-only key with no Config field: taken as given


def coerce(key: str, value):
    """The value as the setting takes it, or ValueError naming what it takes. A setting with a
    value MinniCode would only ignore at load is refused here, so the change says so."""
    shape = _shape(key)
    value = parse_value(value)
    if shape is None:
        return value
    if shape is bool:
        if isinstance(value, bool):
            return value
        if str(value).strip().lower() in _TRUE + _FALSE:
            return str(value).strip().lower() in _TRUE
        raise ValueError(f"{key} is true or false")
    if shape is list:
        if isinstance(value, str):
            value = [part.strip() for part in value.split(",")]
        if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
            raise ValueError(f"{key} is a list of text")
        return [v.strip() for v in value if v.strip()]
    if shape is str:
        if not isinstance(value, (str, int, float)) or isinstance(value, bool):
            raise ValueError(f"{key} is text")
        return str(value).strip()
    if isinstance(shape, tuple) and shape and isinstance(shape[0], str):
        if str(value).strip().lower() not in shape:
            raise ValueError(f"{key} is one of {', '.join(shape)}")
        return str(value).strip().lower()
    low, high = shape
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value != int(value):
        raise ValueError(f"{key} is a whole number")
    value = int(value)
    if value < low or (high is not None and value > high):
        top = f" to {high:,}" if high is not None else " or more"
        raise ValueError(f"{key} is {low:,}{top}")
    return value


def setting_names() -> list:
    import dataclasses

    from minni_code.core.config import USER_ONLY_KEYS, Config

    names = {f.name for f in dataclasses.fields(Config)} | FILE_ONLY_KEYS | set(USER_ONLY_KEYS)
    names |= set(extensions.current().own_settings())
    return sorted(n for n in names if known_setting(n))


def unknown_setting(key: str) -> str:
    """The refusal for a name that is no setting, with the likely ones first."""
    import difflib

    names = setting_names()
    parts = [p for p in re.split(r"[_ ]+", key.lower()) if len(p) > 3]
    close = difflib.get_close_matches(key.lower(), names, 3, 0.5)
    close += [n for n in names if any(p[:5] in n for p in parts) and n not in close]
    head = f"There is no setting named {key!r}."
    if close:
        head += f" Did you mean {', '.join(close[:4])}?"
    return head + " Settings: " + ", ".join(names) + "."
