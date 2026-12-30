"""Write a file whole or not at all.

Every file MinniCode writes, in the user's project or in its own home, goes through here: a
temp file with a random name in the same folder, created exclusively (O_EXCL, so a link
planted at that name is never followed), flushed to disk, then os.replace over the target.
A crash, a power cut or a full disk mid-write leaves the old file intact and no temp behind.

Windows refuses os.replace while a virus scanner or an indexer holds the target open, so a
PermissionError is retried briefly and then the file is written in place: an approved edit is
never refused because a scanner was looking at it (the in-place write is what MinniCode did
before this module existed).

A file the person marked read-only is refused (core/read_only.py), as the system refuses
`echo x > file`. MinniCode's own files are not asked about: its home, and anything `private`."""

import os
import secrets
import stat
import time
from pathlib import Path
from typing import Callable, Optional, Union

from minni_code.core import read_only

REPLACE_ATTEMPTS = 5
REPLACE_DELAY_S = 0.1

PathLike = Union[str, Path]

# Asked before every write, with the path; what it returns is called once the file is written
# (memory/notes_trust.py records MinniCode's own changes to a project's notes).
before_write: Optional[Callable[[str], Optional[Callable]]] = None
# MinniCode's home (core/config.py sets it).
home: Optional[Callable[[], PathLike]] = None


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
    read_only.remove(tmp)


def _own(full: str) -> bool:
    folder = os.fspath(home()) if home else ""
    return bool(folder) and os.path.realpath(full).startswith(os.path.realpath(folder) + os.sep)


def write_bytes(path: PathLike, data: bytes, private: bool = False, put_back: bool = False) -> None:
    """Replace `path` with `data` atomically. An existing file keeps its permission bits; a
    new one gets the umask default, or owner-only with `private` (files holding keys). A read-only
    file raises read_only.ReadOnly, except with `put_back`: the person's own undo."""
    full = os.fspath(path)
    if not private and not put_back and read_only.marked(full) and not _own(full):
        raise read_only.ReadOnly(full)
    written = before_write(full) if before_write else None
    folder, name = os.path.split(full)
    folder = folder or "."
    try:
        existing = stat.S_IMODE(os.stat(full).st_mode)
    except OSError:
        existing = None
    fd, tmp = _open_temp(folder, name, 0o600 if private else 0o666)
    mark = None  # what the file has back at the end, written or not
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        if existing is not None and not private:
            os.chmod(tmp, existing)
        if put_back:
            mark = read_only.lift(full)
        _replace(tmp, full, data)
    except BaseException:
        if os.path.lexists(tmp):
            read_only.remove(tmp)
        raise
    finally:
        read_only.mark_again(full, mark)
    if written:
        written()


def write_text(path: PathLike, text: str, private: bool = False) -> None:
    """UTF-8, with no newline translation: the text's own line endings are what land."""
    write_bytes(path, text.encode("utf-8"), private=private)
