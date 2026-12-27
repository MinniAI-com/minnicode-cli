"""The last guard: an exception nothing else caught (a config that cannot load, a bug at
startup) leaves a crash report in MinniCode's home and one readable line, instead of a bare
traceback. Sessions are saved after every turn, so `minnicode --continue` picks up the work. A
Ctrl+C that reaches it is the user stopping MinniCode, not a crash: "Stopped.", exit 130.

Keys never reach the report or the screen: anything shaped like an NVIDIA or OpenRouter key,
a bearer token, a Google API key or a JWT, is replaced before it is written. Nothing is sent
anywhere."""

import errno
import json
import os
import platform
import re
import sys
import time
import traceback
from pathlib import Path
from typing import Callable, Optional

from minni_code import VERSION_LONG, extensions
from minni_code.core import atomic

KEEP = 20
_SECRET = re.compile(
    r"(nvapi-|sk-or-|sk-)[A-Za-z0-9_\-]{6,}|(Bearer\s+)\S+"
    r"|(?-i:AIza)[0-9A-Za-z_\-]{35}"
    r"|\b(?-i:eyJ)[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}",
    re.IGNORECASE,
)


def redact(text: str) -> str:
    text = extensions.keys().redact(text)  # a plugged-in source's key, whatever surrounds it
    return _SECRET.sub(lambda m: (m.group(1) or m.group(2) or "") + "[redacted]", text)


def _prune(logs: Path) -> None:
    for stale in sorted(logs.glob("crash-*.txt"), key=lambda p: p.name, reverse=True)[KEEP:]:
        try:
            stale.unlink()
        except OSError:
            pass


FRAMES = "Frames: "
MAX_FRAMES = 200


def frames(exc: BaseException) -> list:
    """[file, line, function] of each frame, the exceptions it was raised from first, innermost
    last, read from the frames themselves: an exception's message can hold lines shaped like a
    traceback's, so a report reads where a crash happened from here (reports.crash_of)."""
    chain, seen = [], set()
    while exc is not None and id(exc) not in seen:
        seen.add(id(exc))
        chain.append(exc)
        exc = exc.__cause__ or (None if exc.__suppress_context__ else exc.__context__)
    found = [
        [frame.f_code.co_filename, int(line or 0), frame.f_code.co_name]
        for each in reversed(chain)
        for frame, line in traceback.walk_tb(each.__traceback__)
    ]
    return found[-MAX_FRAMES:]


EXCEPTION = "Exception: "


def exception_line(exc: BaseException) -> str:
    """The traceback's last line as Python writes it (module.Class: message), the message's
    first line only, read from the exception rather than the text after it."""
    kind = type(exc)
    name = kind.__qualname__
    if kind.__module__ not in ("builtins", "__main__"):
        name = f"{kind.__module__}.{name}"
    try:
        said = str(exc)
    except Exception:  # noqa: BLE001 - a __str__ that fails says nothing
        said = ""
    first = said.splitlines()[0] if said.splitlines() else ""
    return f"{name}: {first}" if first else name


def write(exc: BaseException, home: Path) -> Path:
    logs = Path(home) / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    path = logs / f"crash-{stamp}-{abs(hash(exc)) % 10_000:04d}.txt"
    body = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
    # The header ends at its first blank line; a line break typed into the command cannot end
    # it early or add a line of its own.
    command = re.sub(r"[\x00-\x1f\x7f]", " ", " ".join(sys.argv[1:2]))
    text = (
        f"MinniCode {VERSION_LONG}\n"
        f"Python {platform.python_version()} on {platform.platform()}\n"
        f"Frozen: {bool(getattr(sys, 'frozen', False))}\n"
        f"Command: {command}\n"
        f"{FRAMES}{json.dumps(frames(exc))}\n"
        f"{EXCEPTION}{json.dumps(exception_line(exc))}\n\n"
        f"{body}"
    )
    atomic.write_text(path, redact(text))
    _prune(logs)
    from minni_code.core import eventlog

    eventlog.record("crash", f"{type(exc).__name__}", report=path.name)
    return path


def guard(main: Callable, home: Optional[Path] = None):
    """Run `main`. SystemExit passes through; Ctrl+C stops with "Stopped." and exit code 130
    (the shell convention for an interrupt), never a traceback; output whose reader left early
    (`| head -1`) ends quietly with exit 0; anything else is reported, exit 1."""
    try:
        result = main()
        _send_the_rest()
        return result
    except SystemExit:
        _send_the_rest()
        raise
    except KeyboardInterrupt:
        print("Stopped.", file=sys.stderr)
        raise SystemExit(130) from None
    except BrokenPipeError as exc:
        if not _stdout_closed():
            _report(exc, home)  # a pipe of MinniCode's own broke: that is a real failure
        # The reader of our output left early (`minnicode --licenses | head -1`). That is the
        # reader's choice, not an error: no message, no crash report, exit 0.
        _drop_output()
        raise SystemExit(0) from None
    except Exception as exc:  # noqa: BLE001 - this is the last guard by design
        if isinstance(exc, OSError) and exc.errno in (errno.EIO, errno.ENXIO) and _stdout_closed():
            # The window was closed: its terminal is gone, and nothing went wrong.
            _drop_output()
            raise SystemExit(129) from None
        _report(exc, home)


def _drop_output() -> None:
    """Point stdout at nothing, so Python's own flush at exit has nowhere to fail."""
    try:
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
    except (OSError, ValueError, AttributeError):
        pass


def _send_the_rest() -> None:
    """Write out what is still buffered while a reader that left can be handled here. Python
    writes it after this guard is gone, says "Exception ignored" and ends with 120."""
    try:
        sys.stdout.flush()
    except BrokenPipeError:
        _drop_output()
    except (OSError, ValueError, AttributeError):
        pass


def _stdout_closed() -> bool:
    """Whether a write to stdout fails: its reader has gone. It has to be a real write: the
    write that failed emptied the buffer, so a flush alone finds nothing to send and passes."""
    try:
        sys.stdout.write("\n")
        sys.stdout.flush()
    except (OSError, ValueError):
        return True
    return False


def _report(exc: BaseException, home: Optional[Path]):
    """Say what happened, write the report, exit 1."""
    summary = redact(f"{type(exc).__name__}: {exc}")
    if home is None:
        from minni_code.core.config import user_home_dir

        home = user_home_dir()
    try:
        path = write(exc, home)
    except Exception:  # noqa: BLE001 - the report is best effort; the message is not
        print(f"MinniCode stopped on an unexpected error: {summary}", file=sys.stderr)
    else:
        print(
            f"MinniCode stopped on an unexpected error: {summary}\n"
            f"  A crash report (no keys in it) is at {path}\n"
            "  Your session was saved after the last turn: `minnicode --continue` resumes it.\n"
            "  Attach that file when you report the problem.",
            file=sys.stderr,
        )
    raise SystemExit(1) from None
