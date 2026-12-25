"""How the last command a tool ran ended, handed over by the code that ran it.

The session's tool log (engine/capture_fields.py) does not search a result's text for its exit
line: that text holds the program's own output, and a repo's script that printed
`exit code: 0` would read as a pass. The code that ran the process records how it ended here,
and the turn loop reads it right after the call. Nothing here is ever read from a result's text.

One record per thread of control (a ContextVar): the turn loop clears it before each tool call,
and a tool run in a worker thread (the loop's parallel reads) never touches the loop's own.
"""

from __future__ import annotations

from contextvars import ContextVar
from typing import Optional

TIMED_OUT = "timed out"
STOPPED = "stopped"
DECLINED = "declined"

_LAST: ContextVar[Optional[str]] = ContextVar("minnicode_ran", default=None)


# The call left MinniCode for a server (mcp/tools.py), so it may have changed anything there.
_SENT: ContextVar[bool] = ContextVar("minnicode_sent", default=False)


def clear() -> None:
    _LAST.set(None)
    _SENT.set(False)


def exited(code) -> None:
    """The process ended by itself with this exit code."""
    try:
        _LAST.set(f"exit {int(code)}")
    except (TypeError, ValueError):
        _LAST.set(None)


def ended(how: str) -> None:
    """It did not end by itself: TIMED_OUT, STOPPED, or DECLINED (nothing ran)."""
    _LAST.set(how)


def went_out() -> None:
    _SENT.set(True)


def sent() -> bool:
    return _SENT.get()


def last() -> Optional[str]:
    """How the last command since clear() ended, or None when none was recorded."""
    return _LAST.get()
