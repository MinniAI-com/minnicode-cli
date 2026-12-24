"""
Memory capture's setting and its first-start question.

`memory_capture` is the person's own setting (config.USER_ONLY_KEYS), kept in MinniCode's home and
read from it each time. In the trial it is "off" or "propose": capture proposes memories from
earlier sessions, and nothing enters the index until the person accepts one. "on" (writing
without an accept) is not built. Unset reads as off until the first-start question is answered;
any other stored value that is not an "off" word reads as "propose", never as more, and is
reported as unknown.

The question is asked once, at the first new session of the person's own, the way Memory
sources' is (memory_sources.py): the terminal's menu or Desktop's choice card
(cli/commands.offer_memory_capture). "Not now" is the default, and closing the question saves it,
so nobody is opted in by pressing Enter.
"""

from __future__ import annotations

SETTING = "memory_capture"
MODES = ("off", "propose")
OFF_WORDS = frozenset({"off", "false", "no", "none", "0", ""})
WORDS = {"propose": "propose memories (trial)", "off": "off"}

ASK = "Try memory capture? It is in trial."
WHY = (
    "At the start of a session, MinniCode looks at your earlier sessions in the project and "
    "proposes up to 3 memories each: a test, lint or build command that passed twice, a file you "
    "worked on, or a sentence you wrote. No model call. Nothing is saved until you accept it "
    "(/memory proposed). /settings, Memory capture, changes this."
)
ROWS = [
    ("off", "Not now"),
    ("propose", "Propose memories (trial)"),
]


def mode_of(raw) -> tuple:
    """(mode, known): the mode a stored value means, and whether it was one of ours."""
    if raw is None or raw is False:
        return "off", True
    if raw is True:
        return "propose", False
    text = str(raw).strip().lower()
    if text in OFF_WORDS:
        return "off", True
    return "propose", text == "propose"


def mode() -> str:
    return mode_of(_raw())[0]


def is_set() -> bool:
    return _raw() is not None


def unknown_value():
    """The stored value when it is not one this version knows, else None."""
    raw = _raw()
    return None if mode_of(raw)[1] else raw


def set_mode(value: str) -> str:
    from minni_code.core import config as config_module

    value = str(value or "").strip().lower()
    if value not in MODES:
        raise ValueError(f"memory_capture is one of: {', '.join(MODES)}")
    config_module._merge_user_config(config_module.USER_CONFIG_PATH, {SETTING: value})
    return value


def _raw():
    from minni_code.core import config as config_module

    return config_module._read_json(config_module.USER_CONFIG_PATH).get(SETTING)
