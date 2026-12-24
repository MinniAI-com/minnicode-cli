"""
Where the cursor is, for a terminal that will not say (the Claude app's Terminal panel:
TERM_PROGRAM=claude-desktop answers neither a cursor position request nor device attributes).

prompt_toolkit learns the row it draws from by asking the terminal (CPR). Unanswered, it never
knows the height below the cursor: it hides the bottom toolbar (MinniCode's status lines, with
the model) and draws the input right under the last output instead of at the bottom of the
window.

On Windows the count starts from the console's own cursor at launch, with no clear, and
follows from there: the console's answer did not follow Rich's redraws in a
pseudo-console, so the input could not be kept at the bottom while a turn ran.

Elsewhere, where the terminal does not answer: MinniCode clears the screen at launch (the
cursor is then on the top row), follows every row it writes through sys.stdout (text, line breaks,
wrapping at the window's width, cursor moves, clears, the alternate screen of the full-screen
boxes), and gives prompt_toolkit that row in place of the terminal's answer
(input._known_rows).

A terminal that answers (macOS Terminal, iTerm) is counted too, from the row it gave, with no
clear (without it the input and status lines floated under "Thinking..." while a reply came,
with an empty band below them). prompt_toolkit still asks it at each prompt, and `reseed` asks again
after a `!command`.

A child program writing to the terminal directly (a `!command`) is not followed; the next
clear (a resize redraws everything) puts the count right again.
"""

from __future__ import annotations

import os
import re
import sys
import time
from typing import Optional

PROBE_S = 0.3
FORCE_ENV = "MINNICODE_TRACK_ROWS"  # "1": track without asking (tests, rigs)

_CSI = re.compile(r"\x1b\[([0-9;?<=>]*)([ -/]*)([@-~])")
_OSC = re.compile(r"\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)")
_DCS = re.compile(r"\x1bP.*?\x1b\\", re.DOTALL)


class RowTracker:
    """The cursor's row and column on the visible screen, from what was written."""

    def __init__(self, size=None):
        self.row = 0
        self.col = 0
        self._size = size or (lambda: os.get_terminal_size(sys.__stdout__.fileno()))
        self._saved = (0, 0)
        self._alt_saved: Optional[tuple] = None
        self._pending = ""  # an escape sequence cut between two writes

    def size(self) -> tuple:
        try:
            s = self._size()
            return max(1, s.columns), max(1, s.lines)
        except (OSError, ValueError, AttributeError):
            return 80, 24

    def rows_below(self) -> int:
        """Rows from the cursor's row to the bottom of the window, the cursor's own included."""
        _, rows = self.size()
        return max(1, rows - min(self.row, rows - 1))

    def _down(self, n: int, rows: int) -> None:
        self.row = min(self.row + n, rows - 1)  # past the bottom the screen scrolls

    def feed(self, text: str) -> None:
        text = self._pending + text
        self._pending = ""
        cols, rows = self.size()
        i, n = 0, len(text)
        while i < n:
            ch = text[i]
            if ch == "\x1b":
                if i + 1 >= n:
                    self._pending = text[i:]
                    return
                nxt = text[i + 1]
                if nxt == "[":
                    m = _CSI.match(text, i)
                    if not m:
                        if len(text) - i < 32:
                            self._pending = text[i:]
                            return
                        i += 2
                        continue
                    self._csi(m.group(1), m.group(3), cols, rows)
                    i = m.end()
                    continue
                if nxt == "]":
                    m = _OSC.match(text, i)
                    if not m:
                        self._pending = text[i:]
                        return
                    i = m.end()
                    continue
                if nxt == "P":
                    m = _DCS.match(text, i)
                    if not m:
                        self._pending = text[i:]
                        return
                    i = m.end()
                    continue
                if nxt == "7":
                    self._saved = (self.row, self.col)
                elif nxt == "8":
                    self.row, self.col = self._saved
                elif nxt == "c":
                    self.row = self.col = 0
                i += 2
                continue
            if ch == "\n":
                self._down(1, rows)
                self.col = 0  # the tty turns \n into \r\n
            elif ch == "\r":
                self.col = 0
            elif ch == "\b":
                self.col = max(0, self.col - 1)
            elif ch == "\t":
                self.col = min(cols - 1, (self.col // 8 + 1) * 8)
            elif ch >= " " and ch != "\x7f":
                from rich.cells import cell_len

                w = cell_len(ch)
                if w:
                    if self.col + w > cols:
                        self._down(1, rows)
                        self.col = 0
                    self.col += w
            i += 1

    def _csi(self, params: str, final: str, cols: int, rows: int) -> None:
        private = params.startswith("?")
        nums = [int(p) if p.isdigit() else 0 for p in params.lstrip("?").split(";")]
        first = nums[0] if nums and nums[0] else 1
        if private:
            if final in "hl" and nums and nums[0] in (1049, 47, 1047):
                if final == "h":
                    self._alt_saved = (self.row, self.col)
                    self.row = self.col = 0
                elif self._alt_saved is not None:
                    self.row, self.col = self._alt_saved
                    self._alt_saved = None
            return
        if final == "A":
            self.row = max(0, self.row - first)
        elif final in "BE":
            self._down(first, rows)
            if final == "E":
                self.col = 0
        elif final == "F":
            self.row = max(0, self.row - first)
            self.col = 0
        elif final == "C":
            self.col = min(cols - 1, self.col + first)
        elif final == "D":
            self.col = max(0, self.col - first)
        elif final == "G":
            self.col = min(cols - 1, first - 1)
        elif final in "Hf":
            r = nums[0] if nums and nums[0] else 1
            c = nums[1] if len(nums) > 1 and nums[1] else 1
            self.row, self.col = min(r, rows) - 1, min(c, cols) - 1
        elif final == "d":
            self.row = min(first, rows) - 1
        elif final == "s":
            self._saved = (self.row, self.col)
        elif final == "u":
            self.row, self.col = self._saved


class _Bytes:
    """stdout.buffer, followed."""

    def __init__(self, raw, tracker: RowTracker):
        self._raw, self._tracker = raw, tracker

    def write(self, data):
        try:
            self._tracker.feed(bytes(data).decode("utf-8", "replace"))
        except Exception:  # following must never stop a write
            pass
        return self._raw.write(data)

    def __getattr__(self, name):
        return getattr(self._raw, name)


class _Text:
    """sys.stdout, followed."""

    def __init__(self, raw, tracker: RowTracker):
        self._raw, self._tracker = raw, tracker
        self.buffer = _Bytes(raw.buffer, tracker) if hasattr(raw, "buffer") else None
        if self.buffer is None:
            del self.buffer

    def write(self, text):
        try:
            self._tracker.feed(str(text))
        except Exception:
            pass
        return self._raw.write(text)

    def writelines(self, lines):
        for line in lines:
            self.write(line)

    def __getattr__(self, name):
        return getattr(self._raw, name)


_tracker: Optional[RowTracker] = None


def active() -> Optional[RowTracker]:
    return _tracker


def _answers_cpr() -> Optional[tuple]:
    """The cursor's (row, column) from 0, as the terminal answers a cursor position request
    within PROBE_S; None when it does not answer."""
    import select
    import termios

    fd = sys.stdin.fileno()
    old = termios.tcgetattr(fd)
    quiet = termios.tcgetattr(fd)
    quiet[3] &= ~(termios.ECHO | termios.ICANON)
    try:
        termios.tcsetattr(fd, termios.TCSANOW, quiet)
        os.write(sys.stdout.fileno(), b"\x1b[6n")
        reply, end = b"", time.monotonic() + PROBE_S
        while (left := end - time.monotonic()) > 0:
            ready, _, _ = select.select([fd], [], [], left)
            if not ready:
                break
            reply += os.read(fd, 64)
            found = re.search(rb"\x1b\[(\d+);(\d+)R", reply)
            if found:
                return max(0, int(found.group(1)) - 1), max(0, int(found.group(2)) - 1)
        return None
    finally:
        termios.tcsetattr(fd, termios.TCSANOW, old)


_answered = False  # the terminal said where the cursor is: prompt_toolkit asks it as usual


def answered() -> bool:
    """Whether the count started from the terminal's own answer."""
    return _answered


def start() -> bool:
    """At an interactive launch: follow the cursor, from the row the terminal gives, or, where
    it does not answer, from the top row of a cleared screen. True when following."""
    global _tracker, _answered
    if _tracker is not None:
        return True
    forced = os.environ.get(FORCE_ENV) == "1"
    if sys.platform == "win32":
        # The console says where the cursor is now; MinniCode counts from there, with no clear.
        try:
            if not forced and not (sys.stdin.isatty() and sys.stdout.isatty()):
                return False
        except Exception:
            return False
        seed = _console_cursor()
        if seed is None:
            return False
        tracker = RowTracker()
        tracker.row, tracker.col = seed[0], seed[1]
        sys.stdout = _Text(sys.stdout, tracker)
        _tracker = tracker
        return True
    where = None
    try:
        if not forced:
            if not (sys.stdin.isatty() and sys.stdout.isatty()):
                return False
            where = _answers_cpr()
    except Exception:  # no termios, a closed stream: leave the terminal as it is
        return False
    tracker = RowTracker()
    if where is not None:
        tracker.row, tracker.col = where
        sys.stdout = _Text(sys.stdout, tracker)
        _tracker, _answered = tracker, True
        return True
    proxy = _Text(sys.stdout, tracker)
    proxy.write("\x1b[2J\x1b[H")  # a known start: the top row
    proxy.flush()
    sys.stdout = proxy
    _tracker = tracker
    return True


def _console_cursor() -> Optional[tuple]:
    """Windows: the cursor's row in the window, its column and the window's row count, from
    the console itself; None without a console. Right while output is plain lines, so it is
    read once, at launch: under a pseudo-console (Windows Terminal) it did not follow Rich's
    cursor-up redraws, so the count follows from there."""
    if sys.platform != "win32":
        return None
    try:
        import ctypes
        from ctypes import wintypes

        class _Coord(ctypes.Structure):
            _fields_ = [("X", wintypes.SHORT), ("Y", wintypes.SHORT)]

        class _Rect(ctypes.Structure):
            _fields_ = [(n, wintypes.SHORT) for n in ("Left", "Top", "Right", "Bottom")]

        class _Info(ctypes.Structure):
            _fields_ = [
                ("dwSize", _Coord),
                ("dwCursorPosition", _Coord),
                ("wAttributes", wintypes.WORD),
                ("srWindow", _Rect),
                ("dwMaximumWindowSize", _Coord),
            ]

        kernel = ctypes.windll.kernel32
        info = _Info()
        if not kernel.GetConsoleScreenBufferInfo(kernel.GetStdHandle(-11), ctypes.byref(info)):
            return None
        win = info.srWindow
        return (
            max(0, info.dwCursorPosition.Y - win.Top),
            max(0, info.dwCursorPosition.X),
            max(1, win.Bottom - win.Top + 1),
        )
    except Exception:  # no console (a pipe, a test)
        return None


def rows_below() -> Optional[int]:
    """Rows from the cursor's row to the bottom of the window, the cursor's own included, or
    None when MinniCode does not follow the cursor."""
    if _tracker is not None:
        return _tracker.rows_below()
    return None


def reseed() -> None:
    """Ask a terminal that answers where the cursor is now, and count from there: after a
    `!command`, whose program may have written to the terminal itself. Nothing elsewhere."""
    if _tracker is None or not _answered:
        return
    try:
        sys.stdout.flush()
        where = _answers_cpr()
    except Exception:  # noqa: BLE001 - the count stays as it was
        return
    if where is not None:
        _tracker.row, _tracker.col = where


def stop() -> None:
    """Back to the plain stdout (tests)."""
    global _tracker, _answered
    if isinstance(sys.stdout, _Text):
        sys.stdout = sys.stdout._raw
    _tracker, _answered = None, False
