"""Learning from corrections.

When the user corrects MinniCode the same way twice in a session ("no, use uv" and later "I told
you, use uv"), the terminal offers once to keep it as a standing instruction. Nothing is saved
without the user's yes, and the rule is the user's own words. The test is lexical and is a
guess: a message that reads like a correction, sharing most of its words with an earlier one,
or one that says it was said before ("again", "I told you", "I said").
"""

from __future__ import annotations

import re
from typing import Optional

_CORRECTION = re.compile(
    r"^\s*(no\b|nope\b|don'?t\b|do not\b|stop\b|never\b|always\b|please (don'?t|do not|always|"
    r"never)\b|i (told|said|asked)\b|again\b|why did you\b|you (should|shouldn'?t|need to)\b|"
    r"wrong\b|not like that\b|instead\b)",
    re.I,
)
# "again" only when it opens the message ("again, use uv"): "try the check again" and "open it
# again" ask for an action, and must not be offered as standing instructions.
_REPEATED = re.compile(r"^\s*again\b|\b(i told you|i said|i asked|as i said|like i said)\b", re.I)
_STOP = frozenset(
    "the a an to of and or in on it is you i me my this that be use do don dont not no never "
    "always please again told said with for".split()
)
OVERLAP = 0.5
MAX_CHARS = 300

_SEEN: list = []  # this session's corrections, as word sets
_OFFERED: list = []  # word sets already offered: never asked twice about the same thing


def reset() -> None:
    _SEEN.clear()
    _OFFERED.clear()


def words(text: str) -> set:
    """The words of `text` that count for overlap: lowercase, two characters or more, stop words
    dropped (also memory/correction.py's)."""
    return {w for w in re.findall(r"[a-z0-9]{2,}", text.lower()) if w not in _STOP}


def _close(a: set, b: set) -> bool:
    return bool(a and b) and len(a & b) / min(len(a), len(b)) >= OVERLAP


def is_correction(text: str) -> bool:
    return bool(_CORRECTION.match(text or "")) and len(text) <= MAX_CHARS


def repeated(text: str) -> Optional[str]:
    """The rule to offer (the user's own message) when this correction repeats one, else None.
    Records the correction either way."""
    if not is_correction(text):
        return None
    said = words(text)
    again = any(_close(said, seen) for seen in _SEEN) or (
        bool(_REPEATED.search(text)) and bool(said)
    )
    _SEEN.append(said)
    if not again or any(_close(said, done) for done in _OFFERED):
        return None
    _OFFERED.append(said)
    return " ".join(text.split())
