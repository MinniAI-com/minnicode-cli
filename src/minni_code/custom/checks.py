"""Must-hold rules: a standing instruction the code enforces, so it holds on a model that
follows instructions less well.

A standing instruction (custom/instructions.py) may carry checks in its frontmatter:

    forbid_command: git push --force   the run_shell call is refused (as written, and as the
                                       shell reads it, shell.flatten); a pattern without * ? [
                                       matches anywhere in the command, else it is a glob
    forbid_edit: migrations/*          a file tool writing a matching path (relative to the
                                       root, forward slashes) is refused
    require_command: ruff check        before the turn ends, a matching command ran after the
                                       last edit, else the model is told and goes on
    require_tests: yes                 the same for run_tests

A check only tightens: a refusal here comes before approval, so it can refuse what the
approval rules would allow and never allows what they refuse. The model is told which rule and
why, in one line. The end-of-turn reminder goes in at most MAX_NUDGES times a turn.
"""

from __future__ import annotations

import fnmatch
import os
from dataclasses import dataclass
from typing import Optional

KINDS = ("forbid_command", "forbid_edit", "require_command", "require_tests")
MAX_NUDGES = 2
_EDITS = frozenset(
    {"write_file", "edit_file", "multi_edit", "replace_lines", "move_file", "delete_file"}
)
_PATH_ARGS = ("path", "new_path")


@dataclass
class Rule:
    kind: str
    pattern: str
    name: str  # the instruction's name
    text: str  # the instruction's first line


# This turn's edits and runs, in order: ("edit", path) or ("run", command). Reset per turn.
_TURN: list = []
# Rules that fired this session, for /instructions check: [(name, kind, what)].
FIRED: list = []
# Require rules the turn's end reminded the model of this session, by name (one per reminder).
REMINDED: list = []


def start_turn() -> None:
    _TURN.clear()


def clear_session() -> None:
    _TURN.clear()
    FIRED.clear()
    REMINDED.clear()


def rules(cfg) -> list:
    from minni_code.custom import instructions, roles

    out = []
    for item in instructions.active(cfg):
        first = item.text.splitlines()[0][:120] if item.text else ""
        for kind, pattern in item.checks:
            out.append(Rule(kind, pattern, item.name, first))
    return out + roles.check_rules(cfg)  # a role's check, as in a fleet


def _matches(pattern: str, text: str) -> bool:
    pattern, text = pattern.strip().lower(), text.strip().lower()
    if not pattern:
        return False
    if not any(c in pattern for c in "*?["):
        return pattern in text
    return fnmatch.fnmatchcase(text, pattern)


def _paths(root: str, args) -> list:
    if not isinstance(args, dict):
        return []
    found = [args.get(k) for k in _PATH_ARGS if args.get(k)]
    edits = args.get("edits")
    for edit in edits if isinstance(edits, list) else []:
        if isinstance(edit, dict) and edit.get("path"):
            found.append(edit["path"])
    out = []
    for path in found:
        full = os.path.normpath(os.path.join(root, os.path.expanduser(str(path))))
        try:
            rel = os.path.relpath(full, root)
        except ValueError:  # another drive
            rel = full
        out.append(rel.replace("\\", "/"))
    return out


def before_tool(cfg, name: str, args) -> Optional[str]:
    """Why this call is refused by a must-hold rule, or None."""
    if name != "run_shell" and name not in _EDITS:
        return None
    for rule in rules(cfg):
        if rule.kind == "forbid_command" and name == "run_shell":
            from minni_code.tools.shell import flatten

            command = str((args or {}).get("command") or "")
            if any(_matches(rule.pattern, t) for t in (command, flatten(command))):
                FIRED.append((rule.name, rule.kind, command[:120]))
                return (
                    f"refused by your standing instruction {rule.name} ({rule.text}): commands "
                    f"matching '{rule.pattern}' never run. Do it another way or ask the user."
                )
        if rule.kind == "forbid_edit" and name in _EDITS:
            for rel in _paths(cfg.root, args):
                if _matches(rule.pattern, rel):
                    FIRED.append((rule.name, rule.kind, rel))
                    return (
                        f"refused by your standing instruction {rule.name} ({rule.text}): files "
                        f"matching '{rule.pattern}' are not changed. Ask the user."
                    )
    return None


def record(cfg, name: str, args, failed: bool) -> None:
    """After a call ran: what the end-of-turn checks look at."""
    if failed:
        return
    if name in _EDITS:
        for rel in _paths(cfg.root, args):
            _TURN.append(("edit", rel))
    elif name == "run_shell":
        _TURN.append(("run", str((args or {}).get("command") or "")))
    elif name == "run_tests":
        _TURN.append(("run", "\0run_tests"))


def unmet(cfg) -> list:
    """(Rule, message) for each require rule this turn has not met. Nothing when this turn
    changed no file."""
    last_edit = max((i for i, (kind, _) in enumerate(_TURN) if kind == "edit"), default=-1)
    if last_edit < 0:
        return []
    after = [what for kind, what in _TURN[last_edit + 1 :] if kind == "run"]
    out = []
    for rule in rules(cfg):
        if rule.kind == "require_command" and not any(
            _matches(rule.pattern, cmd) for cmd in after if cmd != "\0run_tests"
        ):
            out.append(
                (
                    rule,
                    f"Your standing instruction {rule.name} ({rule.text}) needs a command "
                    f"matching '{rule.pattern}' run after your last edit. Run it now and report "
                    "the result, or say in one line why it cannot run.",
                )
            )
        if rule.kind == "require_tests" and "\0run_tests" not in after:
            out.append(
                (
                    rule,
                    f"Your standing instruction {rule.name} ({rule.text}) needs run_tests after "
                    "your last edit. Run the tests now and report the result, or say in one line "
                    "why they cannot run.",
                )
            )
    return out
