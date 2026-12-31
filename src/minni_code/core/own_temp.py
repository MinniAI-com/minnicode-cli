"""MinniCode's own folders in the system's temp folder, named by the process that made them: each
goes away with it, and what a process that was killed left behind goes with the next one."""

import atexit
import os
import re
import shutil
import tempfile
from pathlib import Path

from minni_code.core import pids


def make(prefix: str) -> str:
    """A fresh folder only this user may open, removed when this process ends."""
    remove_left_behind(prefix)
    made = tempfile.mkdtemp(prefix=f"{prefix}{os.getpid()}-")
    atexit.register(shutil.rmtree, made, ignore_errors=True)  # a link in it goes, not its target
    return made


def remove_left_behind(prefix: str) -> None:
    """The folders of this user's MinniCodes that ended without a word (killed, or a window
    closed on Windows)."""
    try:
        found = list(Path(tempfile.gettempdir()).glob(prefix + "*"))
    except OSError:
        return
    for folder in found:
        pid = re.fullmatch(re.escape(prefix) + r"(\d+)-\w+", folder.name)
        try:
            mine = not hasattr(os, "getuid") or folder.lstat().st_uid == os.getuid()
        except OSError:
            continue
        if pid and mine and not folder.is_symlink() and not pids.running(int(pid.group(1))):
            shutil.rmtree(folder, ignore_errors=True)
