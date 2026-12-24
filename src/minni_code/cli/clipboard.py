"""The system clipboard, so a link MinniCode shows can be pasted straight into a browser.
A terminal does not tell the program a link was clicked, so each sign-in or key link is copied
when it is shown. Best effort: no clipboard tool, no copy."""

import shutil
import subprocess
import sys

TIMEOUT_S = 5


def _command() -> list:
    if sys.platform == "win32":
        return ["clip"] if shutil.which("clip") else []
    if sys.platform == "darwin":
        return ["pbcopy"] if shutil.which("pbcopy") else []
    if shutil.which("wl-copy"):
        return ["wl-copy"]
    if shutil.which("xclip"):
        return ["xclip", "-selection", "clipboard"]
    if shutil.which("xsel"):
        return ["xsel", "--clipboard", "--input"]
    return []


def copy(text: str) -> bool:
    """Put `text` on the clipboard; True when it worked. Never raises."""
    argv = _command()
    if not argv or not text:
        return False
    # clip.exe reads the console code page; UTF-16 with a BOM is read as Unicode.
    data = ("﻿" + text).encode("utf-16-le") if argv[0] == "clip" else text.encode("utf-8")
    try:
        done = subprocess.run(
            [shutil.which(argv[0]) or argv[0], *argv[1:]],
            input=data,
            capture_output=True,
            timeout=TIMEOUT_S,
            check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return done.returncode == 0


def note(text: str) -> str:
    """' (copied)' after a link that is now on the clipboard, '' otherwise."""
    return " (copied to your clipboard)" if copy(text) else ""
