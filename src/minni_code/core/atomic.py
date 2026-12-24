"""Write a file whole or not at all.

Every file MinniCode writes, in the user's project or in its own home, goes through here: a
temp file with a random name in the same folder, created exclusively (O_EXCL, so a link
planted at that name is never followed), flushed to disk, then os.replace over the target.
A crash, a power cut or a full disk mid-write leaves the old file intact and no temp behind.

Windows refuses os.replace while a virus scanner or an indexer holds the target open, so a
PermissionError is retried briefly and then the file is written in place: an approved edit is
never refused because a scanner was looking at it (the in-place write is what MinniCode did
before this module existed)."""

import os
import secrets
import stat
import time
from pathlib import Path
from typing import Callable, Optional, Union

REPLACE_ATTEMPTS = 5
REPLACE_DELAY_S = 0.1

PathLike = Union[str, Path]

# Asked before every write, with the path; what it returns is called once the file is written
# (memory/notes_trust.py records MinniCode's own changes to a project's notes).
before_write: Optional[Callable[[str], Optional[Callable]]] = None


def _open_temp(folder: str, name: str, mode: int) -> tuple[int, str]:
    flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_BINARY", 0)
    while True:
        tmp = os.path.join(folder, f".{name}.{secrets.token_hex(6)}.tmp")
        try:
            return os.open(tmp, flags, mode), tmp
        except FileExistsError:
            continue


def _replace(tmp: str, full: str, data: bytes) -> None:
    for attempt in range(REPLACE_ATTEMPTS):
        try:
            os.replace(tmp, full)
            return
        except PermissionError:
            if attempt + 1 < REPLACE_ATTEMPTS:
                time.sleep(REPLACE_DELAY_S)
    # Still locked: write in place, then drop the temp.
    with open(full, "wb") as f:
        f.write(data)
    os.remove(tmp)


def write_bytes(path: PathLike, data: bytes, private: bool = False) -> None:
    """Replace `path` with `data` atomically. An existing file keeps its permission bits; a
    new one gets the umask default, or owner-only with `private` (files holding keys)."""
    full = os.fspath(path)
    written = before_write(full) if before_write else None
    folder, name = os.path.split(full)
    folder = folder or "."
    try:
        existing = stat.S_IMODE(os.stat(full).st_mode)
    except OSError:
        existing = None
    fd, tmp = _open_temp(folder, name, 0o600 if private else 0o666)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        if existing is not None and not private:
            os.chmod(tmp, existing)
        _replace(tmp, full, data)
    except BaseException:
        if os.path.lexists(tmp):
            os.remove(tmp)
        raise
    if written:
        written()


def write_text(path: PathLike, text: str, private: bool = False) -> None:
    """UTF-8, with no newline translation: the text's own line endings are what land."""
    write_bytes(path, text.encode("utf-8"), private=private)
