"""
Esc to interrupt a running turn, the way Claude Code does it.

While a turn runs, a background thread watches the keyboard for Esc. Pressing it
sets a flag; the turn loop, the model stream and running shell commands check that
flag and stop. Work already done is kept (edited files stay edited, finished tool
results stay in history), as Ctrl+C does.

The main thread is often blocked on a network read while the model thinks, which
no key press can interrupt, so the stream itself is consumed on a worker thread
(`iterate`) and the main thread only waits on a queue it can walk away from.

Only one turn runs at a time, so there is one module-level watcher. Prompts that
read the keyboard mid-turn (approvals) wrap themselves in `paused()` so the watcher
never swallows the answer.

The same watcher lets the user steer a running turn: other keys build a draft line
(Backspace deletes, Ctrl+U clears) and Enter queues it. The turn loop takes queued
messages at its next step boundary (`take_steering`); whatever is left when the turn
ends goes back into the next prompt (`take_leftover`).
"""

from __future__ import annotations

import codecs
import os
import queue
import sys
import threading
from contextlib import contextmanager
from typing import Callable, Iterable, Iterator, Optional

ESC = "\x1b"
POLL_S = 0.03
# A real Esc arrives alone; an arrow or function key sends Esc plus more bytes
# within a few milliseconds, which is not an interrupt.
SEQUENCE_GAP_S = 0.03
ENTER = ("\r", "\n")
BACKSPACE = ("\x08", "\x7f")
CLEAR_LINE = "\x15"  # Ctrl+U
# Alt+V (and Ctrl+V when the terminal lets it through) while a turn runs: the clipboard's
# image goes into the line being typed, as at the prompt. msvcrt drops the Alt, so without this
# Alt+V would type a "v".
PASTE = "\x16"
MAX_DRAFT_CHARS = 4000


class Interrupted(Exception):
    """The user pressed Esc. Carries nothing: the caller knows what it was doing."""


EXIT_COMMANDS = ("/exit", "/quit")
_COMMANDS: list = []


def is_command(text: str) -> bool:
    """Whether a line typed during a turn is one of MinniCode's slash commands (its first
    word, as the slash menu lists them), not a message that starts with a slash."""
    if not text.startswith("/"):
        return False
    if text.split()[0].lower() in EXIT_COMMANDS:
        return True
    if not _COMMANDS:
        from minni_code.cli.input import RUN_COMMANDS, SLASH_COMMANDS

        _COMMANDS.extend(c.lower() for c in (*SLASH_COMMANDS, *RUN_COMMANDS))
    return text.split()[0].lower() in _COMMANDS


class _Watcher:
    def __init__(self) -> None:
        self.fired = threading.Event()
        # /exit or /quit typed during a turn: the turn stops and the session ends after it.
        self.exit_asked = threading.Event()
        self._stop = threading.Event()
        self._pause = threading.Event()
        self._idle = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._read_key: Optional[Callable[[], Optional[str]]] = None
        self._restore: Optional[Callable[[], None]] = None
        self._raw: Optional[Callable[[], None]] = None
        # Steering: the line being typed and the lines sent with Enter, shared with the turn
        # loop's thread, so every read and write holds the lock.
        self._lock = threading.Lock()
        self._draft = ""
        self._queued: list[str] = []
        # Called when the line or the queue changed and no more keys wait: the live display
        # draws it at once instead of at its next frame (ui.live_redraw).
        self.on_typed: Optional[Callable[[], None]] = None
        # Called on the turn's own thread soon after a message was queued: the session is saved
        # with it, since the command that runs may take minutes (session_life._step_saver).
        self.on_queued: Optional[Callable[[], None]] = None
        self._queued_new = threading.Event()
        # Attaches the clipboard's image and returns its "[Image #n]" ("" when none was
        # attached); set by the terminal session, so a paste mid-turn works as at the prompt.
        self.on_paste: Optional[Callable[[], str]] = None

    @property
    def running(self) -> bool:
        return self._thread is not None or _REMOTE

    def start(self, read_key=None, raw=None, restore=None) -> None:
        """read_key() returns one pressed key or None if none is waiting; raw()
        and restore() switch the terminal into and out of key-at-a-time mode.
        Tests pass their own; a real terminal gets the platform's."""
        if self._thread is not None:
            return
        if read_key is None:
            read_key, raw, restore = _platform_reader()
            if read_key is None:
                return
        self._read_key, self._raw, self._restore = read_key, raw, restore
        self.fired.clear()
        self._stop.clear()
        self._pause.clear()
        if self._raw:
            self._raw()
        self._thread = threading.Thread(target=self._loop, name="esc-watcher", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        if self._thread is None:
            return
        self._stop.set()
        self._thread.join(timeout=1.0)
        self._thread = None
        if self._restore:
            self._restore()

    def _notify_typed(self) -> None:
        call = self.on_typed
        if call is not None:
            try:
                call()
            except Exception:  # noqa: BLE001 - a drawing error never ends the key watcher
                pass

    def _loop(self) -> None:
        typed = False
        while not self._stop.is_set():
            if self._pause.is_set():
                self._idle.set()
                self._stop.wait(POLL_S)
                continue
            self._idle.clear()
            try:
                key = self._read_key()
            except Exception:
                return  # a broken console must never take the turn down with it
            if key == ESC:
                self.fired.set()
            elif key == PASTE:
                self._pasted()
                typed = True
            elif key is None:
                if typed:  # no more keys wait: a paste draws once, at its end
                    typed = False
                    self._notify_typed()
                self._stop.wait(POLL_S)
            elif key:
                self._typed(key)
                typed = True

    def _pasted(self) -> None:
        """Alt+V or Ctrl+V while the turn runs: the clipboard's image is attached and its
        "[Image #n]" goes into the line, which Enter queues or the next prompt keeps."""
        paste = self.on_paste
        if paste is None:
            return
        try:
            label = paste()
        except Exception:  # noqa: BLE001 - a failed paste never ends the key watcher
            return
        if not label:
            return
        with self._lock:
            gap = " " if self._draft and not self._draft.endswith(" ") else ""
            if len(self._draft) + len(label) < MAX_DRAFT_CHARS:
                self._draft += f"{gap}{label} "

    def _typed(self, key: str) -> None:
        with self._lock:
            if key in ENTER:
                text = self._draft.strip()
                if is_command(text):
                    # A slash command is never a message to the model ("/exit" sent as a
                    # message made the model say "Session ended" and nothing ended).
                    # /exit and /quit stop the turn as Esc does and end the session; any
                    # other stays on the line and runs at the prompt after the turn.
                    if text.lower() in EXIT_COMMANDS:
                        self._draft = ""
                        self.exit_asked.set()
                        self.fired.set()
                    return
                if text:
                    self._queued.append(text)
                    self._queued_new.set()
                self._draft = ""
            elif key in BACKSPACE:
                self._draft = self._draft[:-1]
            elif key == CLEAR_LINE:
                self._draft = ""
            elif key == "\t":
                self._draft += " "
            elif key.isprintable() and len(self._draft) < MAX_DRAFT_CHARS:
                self._draft += key

    def draft(self) -> str:
        with self._lock:
            return self._draft

    def queued_count(self) -> int:
        with self._lock:
            return len(self._queued)

    def queued(self) -> list[str]:
        with self._lock:
            return list(self._queued)

    def tell_queued(self) -> None:
        if not self._queued_new.is_set() or threading.current_thread() is self._thread:
            return
        self._queued_new.clear()
        call = self.on_queued
        if call is not None and threading.current_thread() is threading.main_thread():
            try:
                call()
            except Exception:  # noqa: BLE001 - a save that fails never ends the turn
                pass

    def unqueue(self, index: int) -> Optional[str]:
        """Take back one queued message (0-based) the turn has not taken yet; None when it
        is gone (delivered at a step boundary, or no such place)."""
        with self._lock:
            if 0 <= index < len(self._queued):
                return self._queued.pop(index)
            return None

    def take_steering(self) -> list[str]:
        """The messages sent with Enter since the last call, oldest first."""
        with self._lock:
            taken, self._queued = self._queued, []
            return taken

    def take_leftover(self) -> str:
        """Queued messages and the unsent draft as one text, and both cleared: what the user
        typed while a turn ran that the turn never took, for the next prompt."""
        with self._lock:
            parts = [*self._queued, self._draft.strip()]
            self._queued, self._draft = [], ""
        return "\n".join(p for p in parts if p)

    @contextmanager
    def paused(self):
        if self._thread is None:
            yield
            return
        self._pause.set()
        self._idle.wait(timeout=0.5)  # let the thread finish any read in flight
        if self._restore:
            self._restore()
        try:
            yield
        finally:
            if self._raw:
                self._raw()
            self._pause.clear()


WATCHER = _Watcher()

# Remote mode (`minnicode serve`): no keyboard. The app's messages stand in for the keys: `fire`
# is Esc, `request_cancel` is its Cancel, `queue_message` is a line typed and sent with Enter. The
# stream still runs on a worker thread, so a `fire` from the reader thread ends a wait on the
# network.
_REMOTE = False
_CANCEL = threading.Event()


def use_remote(on: bool) -> None:
    global _REMOTE
    _REMOTE = bool(on)
    if not on:
        _CANCEL.clear()


def remote() -> bool:
    return _REMOTE


def fire() -> None:
    """Interrupt the running turn, as Esc does."""
    WATCHER.fired.set()


def request_cancel() -> None:
    """Cancel the running turn: an interrupt plus a flag run_turn reads, so the app is told it was
    cancelled. The message and the finished steps stay, as with Ctrl+C."""
    _CANCEL.set()
    WATCHER.fired.set()


def reset() -> None:
    """Clear a stop left from before: a remote front end calls it when it takes a new message."""
    _CANCEL.clear()
    WATCHER.fired.clear()


def cancel_requested() -> bool:
    return _CANCEL.is_set()


def queue_message(text: str) -> int:
    """A message sent during a turn, for the next step boundary (take_steering). Returns its
    1-based place in the queue."""
    with WATCHER._lock:
        WATCHER._queued.append(text.strip())
        WATCHER._queued_new.set()
        return len(WATCHER._queued)


def take_draft() -> str:
    """The line being typed, cleared: an approval menu carries it on (input.choose)."""
    with WATCHER._lock:
        draft, WATCHER._draft = WATCHER._draft, ""
        return draft


def put_draft(text: str) -> None:
    """Give the line being typed back when the approval menu closes."""
    with WATCHER._lock:
        WATCHER._draft = text[-MAX_DRAFT_CHARS:]


def queued() -> list[str]:
    return WATCHER.queued()


def interrupted() -> bool:
    WATCHER.tell_queued()
    return WATCHER.fired.is_set()


def check() -> None:
    """Raise Interrupted if Esc was pressed since the turn started."""
    if interrupted():
        raise Interrupted()


@contextmanager
def watching(enabled: bool = True):
    """Watch for Esc for the duration of one turn. A no-op when not enabled
    (pipes, one-shot runs) or when the platform has no usable console."""
    if not enabled:
        yield
        return
    if _REMOTE:
        # Not cleared here: a remote front end's stop can come the moment a message is sent,
        # before the turn reaches this block, and clearing it here lost it. serve clears both flags
        # when it takes the message (reset), and this block clears `fired` when it ends.
        try:
            yield
        finally:
            WATCHER.fired.clear()
        return
    _CANCEL.clear()  # it outlives this block so run_turn can read it; the next turn clears it
    WATCHER.start()
    try:
        yield
    finally:
        WATCHER.stop()
        WATCHER.fired.clear()


def paused():
    return WATCHER.paused()


def unqueue(index: int) -> Optional[str]:
    return WATCHER.unqueue(index)


def take_steering() -> list[str]:
    return WATCHER.take_steering()


def exit_pending() -> bool:
    """/exit or /quit was typed during the turn (cleared by take_exit)."""
    return WATCHER.exit_asked.is_set()


def take_exit() -> bool:
    """Whether /exit or /quit was typed during the turn; clears it."""
    asked = WATCHER.exit_asked.is_set()
    WATCHER.exit_asked.clear()
    return asked


def take_leftover() -> str:
    return WATCHER.take_leftover()


def iterate(make_iter: Callable[[], Iterable], on_abandon: Callable[[], None] = None) -> Iterator:
    """Yield what make_iter() yields, produced on a worker thread, and raise
    Interrupted as soon as Esc is pressed, even while the producer is blocked on
    the network. The abandoned producer stops at its next item. When nothing is
    watching the keyboard this is plain iteration on the calling thread."""
    if not WATCHER.running:
        yield from make_iter()
        return
    items: queue.Queue = queue.Queue()
    abandoned = threading.Event()

    def produce() -> None:
        try:
            for item in make_iter():
                if abandoned.is_set():
                    return
                items.put(("item", item))
            items.put(("end", None))
        except BaseException as e:  # handed to the consumer, re-raised there
            items.put(("error", e))

    threading.Thread(target=produce, name="stream", daemon=True).start()
    while True:
        try:
            kind, value = items.get(timeout=POLL_S)
        except queue.Empty:
            if interrupted():
                abandoned.set()
                if on_abandon:
                    on_abandon()
                raise Interrupted() from None
            continue
        if kind == "item":
            yield value
        elif kind == "end":
            return
        else:
            raise value


# Virtual keys msvcrt passes over without a character: Shift, Ctrl, Alt (and their left and
# right forms), Caps Lock. Alt+V arrives as Alt's key-down, then V's.
_MODIFIER_KEYS = frozenset({0x10, 0x11, 0x12, 0x14, 0xA0, 0xA1, 0xA2, 0xA3, 0xA4, 0xA5})
_ALT = 0x0001 | 0x0002  # RIGHT_ALT_PRESSED | LEFT_ALT_PRESSED
_CTRL = 0x0004 | 0x0008  # with Alt it is AltGr, which types a character


def _alt_v_waiting() -> bool:
    """Windows: the next key pressed is Alt+V, which msvcrt.getwch reads as a plain "v"
    (the Alt is dropped). Reads the console's input records without taking them, and takes
    them up to that key only when it is Alt+V. Never raises: False on any failure."""
    try:
        import ctypes
        from ctypes import wintypes

        class _Key(ctypes.Structure):
            _fields_ = [
                ("down", wintypes.BOOL),
                ("repeat", wintypes.WORD),
                ("vk", wintypes.WORD),
                ("scan", wintypes.WORD),
                ("char", wintypes.WCHAR),
                ("state", wintypes.DWORD),
            ]

        class _Event(ctypes.Union):
            _fields_ = [("key", _Key), ("raw", ctypes.c_byte * 16)]

        class _Record(ctypes.Structure):
            _fields_ = [("kind", wintypes.WORD), ("event", _Event)]

        kernel32 = ctypes.windll.kernel32
        handle = kernel32.GetStdHandle(-10)  # STD_INPUT_HANDLE
        count = wintypes.DWORD(0)
        if not kernel32.GetNumberOfConsoleInputEvents(handle, ctypes.byref(count)):
            return False
        if not count.value:
            return False
        records = (_Record * count.value)()
        got = wintypes.DWORD(0)
        if not kernel32.PeekConsoleInputW(handle, records, count.value, ctypes.byref(got)):
            return False
        for i in range(got.value):
            record = records[i]
            if record.kind != 1 or not record.event.key.down:  # KEY_EVENT, pressed
                continue
            key = record.event.key
            if key.vk in _MODIFIER_KEYS:
                continue
            if key.vk != 0x56 or not key.state & _ALT or key.state & _CTRL:  # 0x56: V
                return False
            taken = wintypes.DWORD(0)
            kernel32.ReadConsoleInputW(handle, records, i + 1, ctypes.byref(taken))
            return True
        return False
    except Exception:  # noqa: BLE001 - the plain key reader carries on
        return False


def _platform_reader():
    """(read_key, raw, restore) for this console, or (None, None, None)."""
    try:
        if not sys.stdin.isatty():
            return None, None, None
    except (AttributeError, ValueError):
        return None, None, None
    if sys.platform == "win32":
        import msvcrt

        def read_key() -> Optional[str]:
            if _alt_v_waiting():
                return PASTE
            if not msvcrt.kbhit():
                return None
            key = msvcrt.getwch()
            if key in ("\x00", "\xe0"):  # arrow / function key: a second code follows
                msvcrt.getwch()
                return None
            return key

        return read_key, None, None

    import select
    import termios
    import tty

    fd = sys.stdin.fileno()
    # One byte at a time: a typed letter outside ASCII arrives in pieces, and the decoder
    # holds them until the character is whole ("" until then).
    decoder = codecs.getincrementaldecoder("utf-8")(errors="ignore")
    try:
        original = termios.tcgetattr(fd)
    except termios.error:
        return None, None, None

    def raw() -> None:
        tty.setcbreak(fd)

    def restore() -> None:
        termios.tcsetattr(fd, termios.TCSADRAIN, original)

    def read_key() -> Optional[str]:
        ready, _, _ = select.select([fd], [], [], POLL_S)
        if not ready:
            return None
        data = os.read(fd, 1)
        if data == ESC.encode():
            more, _, _ = select.select([fd], [], [], SEQUENCE_GAP_S)
            if more:
                second = os.read(fd, 1)
                if second in (b"v", b"V"):
                    return PASTE  # Alt+V: Esc then v at once
                os.read(fd, 16)  # the rest of an arrow/function key sequence
                return None
            return ESC
        return decoder.decode(data)

    return read_key, raw, restore
