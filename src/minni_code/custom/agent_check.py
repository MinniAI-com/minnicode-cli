"""What the `check` of a saved agent's file may say (custom/agents.py): "tests", "skip", "review",
or {"check": "<command>"}, the command one plain line, or MinniCode's own checks by name
(`minnicode check links json`). Only the form is judged here; nothing is run."""

from __future__ import annotations

import re
from typing import Optional

# A check is held to what a test command typed in an app is.
MAX_CHECK_CHARS = 500
# C0 and C1 controls (U+0085 among them), the Unicode line and paragraph separators, and the
# bidi embeddings, overrides and isolates, which show a command in another order than it runs.
CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f\u2028\u2029\u202a-\u202e\u2066-\u2069]")
PREFIX = ("minnicode", "check")
# Each check's name and what it checks, in the words the plan view and the agent's brief use.
CHECKS = {
    "links": "local links and images in Markdown and HTML point at files that exist",
    "placeholders": "no placeholder text is left in (lorem ipsum, TODO, TBD, [insert ...])",
    "contrast": "text and background colours set together in CSS meet WCAG AA (4.5:1)",
    "json": "every JSON file is valid JSON",
}


def built_in(command) -> Optional[list[str]]:
    """The checks a command names, in order and once each; None when it is not one of
    MinniCode's checks (any other command, which runs in a shell)."""
    if not isinstance(command, str):
        return None
    words = command.split()
    if [w.lower() for w in words[:2]] != list(PREFIX):
        return None
    return list(dict.fromkeys(w.lower() for w in words[2:]))


def built_in_problems(command) -> list[str]:
    """Why a `minnicode check` command cannot run; empty for one that can, or any other command."""
    named = built_in(command)
    if named is None:
        return []
    listed = ", ".join(CHECKS)
    if not named:
        return [f"name at least one of MinniCode's checks after minnicode check: {listed}"]
    unknown = [n for n in named if n not in CHECKS]
    if unknown:
        return [f"MinniCode has no check named {unknown[0]}; its checks are {listed}"]
    return []


def check_problems(command) -> list[str]:
    """Why a step's own check command cannot run; empty when it can. Checked when a plan or a
    playbook is read, when the user sets it, and again just before it runs."""
    if not isinstance(command, str) or not command.strip():
        return ["a check command cannot be empty"]
    if len(command) > MAX_CHECK_CHARS:
        return [f"a check command can be at most {MAX_CHECK_CHARS} characters"]
    if CONTROL.search(command):
        return ["a check command must be one line, with no control or text-direction characters"]
    return built_in_problems(command)


def verify_problems(value) -> list[str]:
    """Why a verify value from JSON is not "tests", "skip", "review" or {"check": "..."}."""
    if value in ("tests", "skip", "review"):
        return []
    if isinstance(value, dict) and set(value) == {"check"}:
        return check_problems(value["check"])
    return ['verify must be "tests", "skip", "review" or {"check": "<command>"}']
