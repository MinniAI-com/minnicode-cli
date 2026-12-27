"""What a running program prints: its first and its last part, read as it comes.

A loop that prints without end gives a gigabyte in ten seconds. Kept whole it filled the memory, and
after Esc the screen stood still for 20 seconds while it was joined and decoded. The middle is only
counted here: no more than the start and the end was ever shown."""

from __future__ import annotations

import re
import threading
import time
from collections import deque

KEEP_START = 1_000_000  # bytes
KEEP_END = 4_000_000
_CHUNK = 65_536
# A program that has printed this much past what is kept is read slower: it waits on the pipe
# instead of keeping two processors busy until its time is over.
_SLOW_AFTER = 50_000_000
_SLOW_S = 0.001

# Where a kept part starts or ends inside a line, the line's rest goes too: half a key is not
# known as a key any more when a text is cleaned (safety/redact.py). In a line longer than this it
# goes up to a comma or a semicolon, or two words go, and more after `token:` or `Bearer`: what
# follows one of those needs its name.
_LOOK = 65_536
_TWO_WORDS = re.compile(r"""\s*\S+\s+(?:\S+\s+)*?(?!["']?bearer\s)\S*[^\s:=]\s+""", re.IGNORECASE)

LEFT_OUT = re.compile(r"\n\[\.\.\.([\d,]+) bytes left out\.\.\.\]\n")


def left_out(count: int) -> bytes:
    return f"\n[...{count:,} bytes left out...]\n".encode()


def whole_from(text: str) -> int:
    """Where a text cut at its start is whole again: its first whole line, or part of a long one;
    0 for one long run of characters."""
    text = text[:_LOOK]
    line = text.find("\n")
    if line < 0:
        line = min((at for at in map(text.find, ",;") if at >= 0), default=-1)
    if line >= 0:
        return line + 1
    words = _TWO_WORDS.match(text)
    return words.end() if words else 0


def _whole_until(text: str) -> int:
    """The same for a text cut at its end."""
    line = text.rfind("\n")
    if line < 0:
        line = max(map(text.rfind, " \t,;"))
    return line if line >= 0 else len(text)


def _joined(start: bytes, dropped: int, end: bytes) -> bytes:
    """The two kept parts, each from edge to edge, and how much is left out between them."""
    look = start[-_LOOK:].decode("latin-1")  # one character a byte
    until = len(start) - len(look) + _whole_until(look)
    begin = whole_from(end[:_LOOK].decode("latin-1"))
    dropped += len(start) - until + begin
    return start[:until] + left_out(dropped) + end[begin:]


class KeptOutput:
    """Reads `stream` to its end on a thread of its own."""

    def __init__(self, stream):
        self._stream = stream
        self._lock = threading.Lock()
        self._start = bytearray()
        self._end: deque = deque()
        self._end_size = 0
        self._dropped = 0
        self._thread = threading.Thread(target=self._read, name="output", daemon=True)
        self._thread.start()

    def _read(self) -> None:
        while True:
            try:
                chunk = self._stream.read1(_CHUNK)
            except (OSError, ValueError):  # closed under it
                return
            if not chunk:
                return
            self._keep(chunk)
            if self._dropped > _SLOW_AFTER:
                time.sleep(_SLOW_S)

    def _keep(self, chunk: bytes) -> None:
        with self._lock:
            room = KEEP_START - len(self._start)
            if room > 0:
                self._start += chunk[:room]
                chunk = chunk[room:]
            if chunk:
                self._end.append(chunk)
                self._end_size += len(chunk)
            while self._end and self._end_size - len(self._end[0]) >= KEEP_END:
                gone = len(self._end.popleft())
                self._end_size -= gone
                self._dropped += gone

    def ended(self, timeout: float) -> bool:
        """Wait for the program (and whatever it started that prints here) to stop printing."""
        self._thread.join(timeout)
        return not self._thread.is_alive()

    def data(self) -> bytes:
        with self._lock:
            start, end = bytes(self._start), b"".join(self._end)
            return _joined(start, self._dropped, end) if self._dropped else start + end

    def close(self) -> None:
        """Only once `ended`: closing under a read that waits would wait with it."""
        if not self._thread.is_alive():
            try:
                self._stream.close()
            except OSError:
                pass


def read_file_part(path: str, start: int) -> tuple[bytes, int]:
    """(what the file holds from `start` on, its middle left out when it is long, its end)."""
    with open(path, "rb") as f:
        end = f.seek(0, 2)
        f.seek(start)
        if end - start <= KEEP_START + KEEP_END:
            return f.read(end - start), end
        first = f.read(KEEP_START)
        f.seek(end - KEEP_END)
        dropped = end - start - KEEP_START - KEEP_END
        return _joined(first, dropped, f.read(KEEP_END)), end
