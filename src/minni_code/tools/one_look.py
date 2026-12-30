"""One end for every look the command guard takes through folders: about four seconds for one
question, whatever the command names. The first wildcard has two of them, a walk three.

A wildcard that starts at the top of the disk (`/**/x`) gives nothing for minutes, so a limit that
is checked on what it gives is never reached. Here the time is checked on every folder. A look gets
a part of the time that is left, a wildcard less than a walk through a project.

What was not looked at is never "nothing found": TooMany goes up, and the command is refused, asks,
or is judged by its names. Only a walk below a folder that is named without a wildcard ends quietly,
and says why there: handed_on._below, and wildcards._secrets on Windows.
"""

from __future__ import annotations

import contextlib
import glob
import os
import threading
import time
from typing import Callable, Iterator

SECONDS = 4.0
_LEAST = 0.2  # for a look when the time is over: enough for an ordinary folder
_asked = threading.local()


class TooMany(Exception):
    """A limit was reached, a look failed or a link is among the files, so what a wildcard fits is
    not known: then its name decides, and when the look for that ends here too, the command is
    refused (shell.command_escape_reason). It never counts as "no secrets file"."""


@contextlib.contextmanager
def one_question():
    """All looks in here share the time, and what is `kept`. One in another has none of its own."""
    outer, known = getattr(_asked, "end", None), getattr(_asked, "known", None)
    _asked.end = outer or time.monotonic() + SECONDS
    _asked.known = {} if known is None else known
    try:
        yield
    finally:
        _asked.end, _asked.known = outer, known


def kept(name: str, make: Callable):
    """What `make` gives, worked out once in one question and never kept after it."""
    known = getattr(_asked, "known", None)
    if known is None:
        return make()
    if name not in known:
        known[name] = make()
    return known[name]


def until(part: float) -> float:
    """When a look that starts now has to end."""
    now = time.monotonic()
    end = getattr(_asked, "end", None) or now + SECONDS
    return now + max(_LEAST, (end - now) * part)


def over(end: float) -> bool:
    return time.monotonic() > end


def _stop(end: float) -> None:
    if over(end):
        raise TooMany


def walk(folder: str) -> Iterator[tuple]:
    """os.walk, until the time is over: then TooMany."""
    end = until(0.8)
    for found in os.walk(folder):
        _stop(end)
        yield found


def fits(pattern: str, recursive: bool = False) -> Iterator[str]:
    """glob.iglob, until the time is over: then TooMany."""
    return _fits(pattern, recursive, False, until(0.5))


def _fits(pattern: str, recursive: bool, folders: bool, end: float) -> Iterator[str]:
    folder, name = os.path.split(pattern)
    above = [folder]
    if folder != pattern and glob.has_magic(folder):
        above = _fits(folder, recursive, True, end)
    for base in above:
        one = os.path.join(glob.escape(base), name, *[""] * folders)
        for found in glob.iglob(one, recursive=recursive):
            _stop(end)
            yield found
        _stop(end)
