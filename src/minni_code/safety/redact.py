"""Nothing credential-shaped leaves in a text MinniCode shows, records or sends: the one redaction
the reports, the helper, the terminal's Chrome, the project memory audit and an app's records all
use. `redact` takes a key out of a text; `clean` makes one capped line of it. `hide` is for what a
command printed, on its way to the model: only what is a key goes, and the rest stays word for
word. What a key looks like is in core/key_shapes.py, for all of them."""

from __future__ import annotations

import re
from collections import Counter

from minni_code import extensions
from minni_code.cli import ui
from minni_code.core import crashreport, key_shapes
from minni_code.memory.compile import _CREDENTIAL

# An install prints registry URLs and config: a password in a URL, a token= value. Only the names
# are looked for, and then each one's value: a pattern of both at once took the second name in
# `{"token": "a"},{"token": "b"}` for the end of the first value, and "b" stayed readable.
_NAME = r"""(?:token|auth|password|passwd|secret|api[_-]?key)\\*["']?\s*[=:]"""
_QUOTED = r"""(?P<quote>\\*["'`])(?:(?!(?P=quote))[^\n]){0,4000}(?P=quote)"""
_NAMED = re.compile(_NAME + r"\s*|(?P<url>://[^/\s:@]+:)(?=[^/\s@]+@)", re.IGNORECASE)
_VALUE = re.compile(_QUOTED + r"[^\s,;)}\]]*|\S+")
_INSIDE = re.compile(
    _QUOTED
)  # for a name in the value before it, which may end sooner than its own
_URL_PASSWORD = re.compile(r"[^/\s@]+")


# A key cut short at the very end of a text; and a URL's password cut before its "@" (a port, up to
# five digits, is not one).
_TAIL = re.compile(key_shapes.CUT_SHORT + r"|(://[^/\s:@]+:)(?!\d{1,5}\Z)[^/\s@]*\Z")


def _cut_tail(text: str) -> str:
    return _TAIL.sub(lambda m: (m[1] or "") + "[redacted]", text, count=1)


def clean_output(text: str) -> str:
    """A command's output with no password in a URL and no token= value."""
    out, at = [], 0
    for name in _NAMED.finditer(text):
        start = name.end()
        look = _URL_PASSWORD if name["url"] else _VALUE if start >= at else _INSIDE
        value = look.match(text, start)
        if value and value.end() > at:
            if start >= at:
                out += [text[at:start], "[redacted]"]
            at = value.end()
    return crashreport.redact("".join(out) + text[at:])


# A key, or a password with the name or the address it is known by. A value ends at a quote or a
# bracket here: in a minified file `token:` is followed by thousands of characters of code.
_WHOLE = re.compile(
    rf"(?:(?:(?i:{_NAME}|Bearer\s)|{key_shapes.NAME})\s*(?:{_QUOTED}|\\*[\"'`]?[^\s\"'`,;<>(){{}}\[\]]+))"
    rf"|{key_shapes.SECRET_ID}[0-9a-fA-F-]{{36}}|://[^/\s:@]+:[^/\s@]+@|" + _CREDENTIAL.pattern
)
_LOOK = 10_000  # no key is longer

# What stands where a key was, for the model to read and to say to the person. The file tools know
# it again (`marks`): written into a file, it would take the real key's place.
_SAYS = " hidden from the model by MinniCode]"
MARK = "[{}" + _SAYS
_MARK = re.compile(r"\[[A-Za-z][A-Za-z -]{1,30}" + re.escape(_SAYS))
# Between two characters of a key: a colour, as `grep --color` gives, or the zeros of UTF-16.
_UNSEEN = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]|\x00")


def marks(text) -> Counter:
    """The marks of hidden keys in a text, each with how often it is there."""
    return Counter(_MARK.findall(str(text or "")))


def hide(text: str) -> str:
    """What a command printed, as the model gets it: a mark for each key in it and for each
    password in an address, and everything else word for word."""
    text = extensions.keys().redact(text)
    read, places, at, size = [], [], 0, 0  # the text without what is unseen, and where it was
    for unseen in [*_UNSEEN.finditer(text), None]:
        piece = text[at : unseen.start() if unseen else len(text)]
        read.append(piece)
        places.append((size, at - size))
        size += len(piece)
        at = unseen.end() if unseen else at
    out, done, n = [], 0, 0
    for *ends, name in key_shapes.found("".join(read)):
        there = []
        for spot in (ends[0], ends[1] - 1):
            while n + 1 < len(places) and places[n + 1][0] <= spot:
                n += 1
            there.append(spot + places[n][1])
        out += [text[done : there[0]], MARK.format(name)]
        done = there[1] + 1
    return "".join(out) + text[done:]


def stopped(text: str) -> str:
    """What a command had printed when it was stopped, with no half of a key at its end."""
    if any(b == len(text[-_LOOK:]) for _a, b, _name in key_shapes.found(text[-_LOOK:])):
        return text  # a whole one
    return _TAIL.sub(lambda m: (m[1] or "") + MARK.format("key"), text, count=1)


def part(text: str, start: int, end: int) -> str:
    """text[start:end], with a mark for a key that the cut would split: nothing knows half a key
    as a key, so no later cleaning would find it. A key that is whole in it stays."""
    a, b = max(0, start - _LOOK), end + _LOOK
    keys = [found.span() for found in _WHOLE.finditer(text, a, b)]
    keys += [(a + x, a + y) for x, y in key_shapes.blocks(text[a:b])]
    out, at = [], start
    for a, b in sorted(keys):
        if b > at and a < end and (a < start or b > end):
            out += [text[at : max(a, at)], MARK.format("key")]
            at = min(b, end)
    return "".join(out) + text[at:end]


def head(text: str, size: int) -> str:
    """The first `size` characters of a text, with no half of a key at the cut."""
    return part(text, 0, min(size, len(text)))


def tail(text: str, size: int) -> str:
    """The last `size` characters of a text, with no half of a key at the cut."""
    return part(text, max(0, len(text) - size), len(text))


def redact(text: str) -> str:
    """Nothing credential-shaped: setup output's redaction (clean_output), the
    room's (memory.compile._CREDENTIAL), and a key a cut left at the end (_TAIL)."""
    text = extensions.keys().redact(text)
    for a, b in reversed(list(key_shapes.blocks(text))):
        text = text[:a] + "[redacted]" + text[b:]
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
