"""
Memory sources: how much
MinniCode records about where each saved memory came from (memorydir.Origin). The user's own
setting (config.USER_ONLY_KEYS), asked once at first use, changed in /settings. Unset reads as
trimmed. Read from the user's config each time, so a change in Settings reaches an open session.
"""

import os
from typing import Optional

from minni_code.core import config as config_module
from minni_code.memory import memorydir

SETTING = "memory_sources"

ASK = "How much should MinniCode record about where each memory came from?"
WHY = (
    "A few lines on each saved memory, so an old one, or one saved after reading the web, can "
    "be told apart. Nothing is added to every turn. /settings, Memory sources, changes this."
)
ROWS = [
    ("trimmed", "Trimmed  when, who, which session, outside mark (recommended)"),
    ("full", "Full     also the model, the first save and fleet agents"),
    ("off", "Off      only the mark for a memory saved after outside reading"),
]
WORDS = {"trimmed": "trimmed", "full": "full", "off": "off (outside mark only)"}


def level() -> str:
    return memorydir.level_of(_raw())


def is_set() -> bool:
    return str(_raw() or "").strip().lower() in memorydir.LEVELS


def set_level(value: str) -> str:
    value = memorydir.level_of(value)
    config_module._merge_user_config(config_module.USER_CONFIG_PATH, {SETTING: value})
    return value


def _raw():
    return config_module._read_json(config_module.USER_CONFIG_PATH).get(SETTING)


def due() -> bool:
    """Whether the first-use question is still to be asked: unset, a person to ask, not a fleet
    or run child, not a rig (MINNICODE_NO_NOTICES)."""
    from minni_code.core import notices
    from minni_code.safety import child_rules as fleet_rules

    if is_set() or fleet_rules.is_child() or os.environ.get("MINNI_RUN_PARENT"):
        return False
    return not os.environ.get(notices.NO_NOTICES_ENV)


def offer(console, reader) -> Optional[str]:
    """The question, once: the terminal's menu or the app's choice card. Enter takes trimmed;
    closing it saves trimmed too, so it is never asked again. The saved level, or None when
    nothing was asked."""
    if not due():
        return None
    from minni_code.cli.commands import _styled_header

    picked = reader.choose(ROWS, default="trimmed", header=_styled_header(console, ASK, WHY) + "\n")
    saved = set_level(picked if picked in memorydir.LEVELS else "trimmed")
    console.print(f"[dim]Memory sources: {WORDS[saved]}. /settings changes it.[/dim]")
    return saved
