"""Copies of files as they were just before MinniCode put an older version back over them. In
MinniCode's home, for its owner only. Those of the person's own /undo force are never deleted by
MinniCode: each may hold lines the person has nowhere else. Those of a plain /undo of what a
command changed go after DAYS: nearly always the command's own output, and a person who misses
something in it does so soon."""

from __future__ import annotations

import re
import shutil
import time
from pathlib import Path
from typing import Optional, Union

from minni_code.core import atomic

FOLDER = "undo-copies"
DAYS = 30
FOR_A_WHILE = f"undo-copies-{DAYS}-days"
_STAMPED = re.compile(r"\d{4}-\d\d-\d\d_\d\d-\d\d-\d\d(?:-\d+)?")


def _clear_old(base: Path) -> None:
    """Remove what new_folder made here more than DAYS ago, and nothing else."""
    for folder in base.iterdir() if base.is_dir() else ():
        try:
            old = time.time() - folder.lstat().st_mtime > DAYS * 86_400
            if old and _STAMPED.fullmatch(folder.name) and not folder.is_symlink():
                shutil.rmtree(folder, ignore_errors=True)
        except OSError:
            continue


def new_folder(where: str = FOLDER) -> Path:
    """A new folder for one undo's copies."""
    from minni_code.core import config

    base = config.user_home_dir() / where
    if where == FOR_A_WHILE:
        _clear_old(base)
    stamp = time.strftime("%Y-%m-%d_%H-%M-%S")
    base.mkdir(mode=0o700, parents=True, exist_ok=True)
    for n in range(1, 1000):
        folder = base / (stamp if n == 1 else f"{stamp}-{n}")
        try:
            folder.mkdir(mode=0o700)
            return folder
        except FileExistsError:
            continue
    raise OSError(f"no free folder for a copy in {base}")


def keep(folder: Union[Path, str], path: str, data: Optional[bytes]) -> str:
    """The file `path`, as it is now, in `folder` under the same names. Returns where it is."""
    folder = Path(folder)
    names = str(path).replace("\\", "/").split("/")
    parts = [p for p in names if p not in ("", ".", "..") and ":" not in p] or ["file"]
    target = folder.joinpath(*parts)
    n = 1
    while target.exists():  # two paths that differ only in what was left out above
        n += 1
        target = target.with_name(f"{n}-{parts[-1]}")
    target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    atomic.write_bytes(target, data or b"", private=True)
    return str(target)
