"""
A lock on a file other MinniCode processes also write (config.json, the shared request pace).

The terminal and each Desktop session are separate processes, and several can run at once. A
read-change-write of `config.json` with no lock lets the second writer drop the first one's
change. `locked(path)` holds an exclusive lock on `<path>.lock` (`msvcrt` on Windows, `fcntl`
elsewhere) and is re-entrant inside one process. A lock that cannot be taken in `timeout` seconds
is skipped, with a note on stderr: a stuck lock must never stop a setting from saving.
"""

from __future__ import annotations

import contextlib
import os
import sys
import threading
import time
from pathlib import Path
from typing import Iterator

_local = threading.local()
_thread_locks: dict = {}
_registry = threading.Lock()


def _thread_lock(key: str) -> threading.RLock:
    with _registry:
        return _thread_locks.setdefault(key, threading.RLock())


def _try_lock(handle) -> bool:
    try:
        if sys.platform == "win32":
            import msvcrt

            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except OSError:
        return False


def _unlock(handle) -> None:
    try:
        if sys.platform == "win32":
            import msvcrt

            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
    except OSError:
        pass


def locked_in_home(path, timeout: float = 10.0):
    """`locked` for a file or folder whose own folder must stay clean (a project's memory can be
    in the repository): the lock file is in MinniCode's home, named by the real path."""
    import hashlib

    from minni_code.core.config import user_home_dir

    real = os.path.normcase(os.path.realpath(str(path)))
    name = hashlib.sha256(real.encode("utf-8")).hexdigest()[:24]
    return locked(user_home_dir() / "locks" / name, timeout)


@contextlib.contextmanager
def locked(path, timeout: float = 10.0) -> Iterator[None]:
    """Hold the lock for `path` (a file next to it, `<name>.lock`) for the with block."""
    lock_path = Path(path).with_name(Path(path).name + ".lock")
    key = os.path.normcase(str(lock_path))
    with _thread_lock(key):
        # The thread lock is re-entrant, so a nested call in this thread passes straight through.
        held = getattr(_local, "held", None)
        if held is None:
            held = _local.held = set()
        if key in held:
            yield
            return
        handle = None
        got = False
        try:
            lock_path.parent.mkdir(parents=True, exist_ok=True)
            handle = open(lock_path, "a+b")
            if handle.seek(0, os.SEEK_END) == 0:
                handle.write(b"\0")
                handle.flush()
            deadline = time.monotonic() + timeout
            while True:
                got = _try_lock(handle)
                if got:
                    break
                if time.monotonic() >= deadline:
                    print(f"Warning: could not lock {lock_path}; saving anyway.", file=sys.stderr)
                    break
                time.sleep(0.02)
        except OSError:
            pass  # no lock file possible (a read-only folder): save as before
        held.add(key)
        try:
            yield
        finally:
            held.discard(key)
            if handle is not None:
                if got:
                    _unlock(handle)
                handle.close()
