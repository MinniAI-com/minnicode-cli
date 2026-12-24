"""MinniCode opened from Claude Code, and where Claude Code keeps its own files.

Claude Code marks the shells it starts: the Claude desktop app's terminal panel sets
TERM_PROGRAM=claude-desktop and CLAUDE_CODE_LAUNCHED_BY_SESSION_IDS, and the
`claude` CLI sets CLAUDECODE=1 (and CLAUDE_CODE_ENTRYPOINT) for the commands it runs. Any one of
them means the person has Claude Code open beside MinniCode, so its Claude subscription is the
natural first choice. This only picks defaults; it grants nothing.
"""

from __future__ import annotations

import os
from pathlib import Path

PANEL_TERM_PROGRAM = "claude-desktop"
_MARKERS = ("CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT", "CLAUDE_CODE_LAUNCHED_BY_SESSION_IDS")
# Tests point this at an empty folder so a developer's own ~/.claude is never read.
DIR_ENV = "MINNICODE_CLAUDE_DIR"


def inside_claude_code(environ=None) -> bool:
    env = os.environ if environ is None else environ
    if env.get("TERM_PROGRAM", "") == PANEL_TERM_PROGRAM:
        return True
    return any(env.get(name, "").strip() not in ("", "0") for name in _MARKERS)


def user_dir() -> Path:
    """Claude Code's own folder for this user (~/.claude): its skills and commands."""
    override = os.environ.get(DIR_ENV, "").strip()
    return Path(override) if override else Path.home() / ".claude"
