"""A file the person's system keeps from being written.

A file is replaced by a new one of the same name (core/atomic.py), which the system lets anybody do
who may write in the folder. So the mark that says "do not change this" (chmod a-w, the lock in
Finder's Get Info, the read-only box in Windows' Properties) was passed over without a word. The
question asked here is the system's own: could a program open this file to write in it?
"""

from __future__ import annotations

import errno
import os
import shlex
import stat
import sys


def marked(full: str) -> bool:
    """The file is there and the system lets nobody of this account write in it."""
    if not os.path.isfile(full) or os.access(full, os.W_OK):
        return False
    if os.name == "nt":  # the mark itself, never another program that holds the file open
        return True
    try:  # some network and container folders answer access() from the mode alone
        os.close(os.open(full, os.O_WRONLY | getattr(os, "O_NONBLOCK", 0)))
    except OSError:
        return True
    return False


def allow(full: str, shown: str) -> str:
    """The command that takes the mark off, for the person to run, or "" when it is not theirs."""
    if sys.platform == "win32":
        return f'attrib -R "{shown}"'
    try:
        found = os.stat(full)
    except OSError:
        return ""
    if found.st_uid != os.geteuid():
        return ""
    name = shlex.quote(shown if not shown.startswith("-") else f"./{shown}")
    if getattr(found, "st_flags", 0) & stat.UF_IMMUTABLE:
        return f"chflags nouchg {name}"
    return "" if found.st_mode & stat.S_IWUSR else f"chmod u+w {name}"


def why(full: str, shown: str = "", done: str = "changed") -> str:
    """What a person reads when the change is refused."""
    shown = shown or full
    command = allow(full, shown)
    how = f"To allow it, run: {command}" if command else "Its permissions keep this account out."
    return f"{shown} is read-only, so it was not {done}. {how}"


class ReadOnly(PermissionError):
    def __init__(self, full: str):
        super().__init__(errno.EACCES, why(full), full)

    def __str__(self) -> str:
        return str(self.strerror)
