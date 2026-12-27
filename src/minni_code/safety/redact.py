"""Nothing credential-shaped leaves in a text MinniCode shows, records or sends: the one redaction
the reports, the helper, the terminal's Chrome, the project memory audit and an app's records all
use. `redact` takes a key out of a text; `clean` makes one capped line of it."""

from __future__ import annotations

import re

from minni_code import extensions
from minni_code.cli import ui
from minni_code.core import crashreport
from minni_code.memory.compile import _CREDENTIAL

# An install prints registry URLs and config: a password in a URL, a token= value.
_IN_OUTPUT = re.compile(
    r"((?:token|auth|password|passwd|secret|api[_-]?key)[\"']?\s*[=:]\s*)\S+"
    r"|(://[^/\s:@]+:)[^/\s@]+(?=@)",
    re.IGNORECASE,
)


def _tail_pattern() -> re.Pattern:
    """A key cut short at the very end of a text, which the full patterns' minimum lengths no
    longer match: each key prefix memory.compile._CREDENTIAL knows, any part of its body, then
    the end; and a URL's password cut before its "@" (a port, up to five digits, is not one).
    Not after a letter or digit, so "task-" is no "sk-" key."""
    starts = []
    for part in _CREDENTIAL.pattern.split("|"):
        found = re.fullmatch(r"([\w\[\]-]+?)(\[[^\]]+\])\{\d+,?\d*\}", part)
        if found:
            starts.append(found[1] + found[2] + "*")
    return re.compile(
        r"(?<![A-Za-z0-9])(?:" + "|".join(starts) + r")\Z|(://[^/\s:@]+:)(?!\d{1,5}\Z)[^/\s@]*\Z"
    )


_TAIL = _tail_pattern()


def _cut_tail(text: str) -> str:
    return _TAIL.sub(lambda m: (m[1] or "") + "[redacted]", text, count=1)


def clean_output(text: str) -> str:
    """A command's output with no password in a URL and no token= value."""
    text = _IN_OUTPUT.sub(lambda m: (m.group(1) or m.group(2)) + "[redacted]", text)
    return crashreport.redact(text)


# A key, or a password with the name or the address it is known by. A value ends at a quote or a
# bracket here: in a minified file `token:` is followed by thousands of characters of code.
_WHOLE = re.compile(
    r"(?i:(?:(?:token|auth|password|passwd|secret|api[_-]?key)[\"']?\s*[=:]|Bearer\s)\s*"
    r"[\"'`]?[^\s\"'`,;<>(){}\[\]]+)"
    r"|://[^/\s:@]+:[^/\s@]+@|" + _CREDENTIAL.pattern
)
_LOOK = 10_000  # no key is longer


def part(text: str, start: int, end: int) -> str:
    """text[start:end], with [redacted] for a key that the cut would split: nothing knows half a
    key as a key, so no later cleaning would find it. A key that is whole in it stays."""
    out, at = [], start
    for found in _WHOLE.finditer(text, max(0, start - _LOOK), end + _LOOK):
        a, b = found.span()
        if b > at and a < end and (a < start or b > end):
            out += [text[at : max(a, at)], "[redacted]"]
            at = min(b, end)
    return "".join(out) + text[at:end]


def redact(text: str) -> str:
    """Nothing credential-shaped: setup output's redaction (clean_output), the
    room's (memory.compile._CREDENTIAL), and a key a cut left at the end (_TAIL)."""
    text = extensions.keys().redact(text)
    return _cut_tail(_CREDENTIAL.sub("[redacted]", clean_output(text)))


def clean(text, cap: int) -> str:
    """One line with nothing credential-shaped, at most `cap` characters: redacted before it
    is cut, and again where it is cut."""
    text = redact(" ".join(ui.sanitize(str(text or "")).split()))
    if len(text) <= cap:
        return text
    if cap < 4:
        return ""
    room = n = cap - 3
    while True:
        head = _cut_tail(text[:n].rstrip())
        if len(head) <= room:
            return head + "..."
        n = max(0, n - (len(head) - room))
