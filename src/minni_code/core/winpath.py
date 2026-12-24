"""No program from the current folder by its bare name, on Windows.

Windows looks in the current folder first when a program is named without a path: CreateProcess
does, cmd.exe does, and so does Python's `shutil.which`. MinniCode's current folder is the
user's project, often a repository just cloned, so a repository that ships `git.exe` or
`gh.cmd` ran it the moment MinniCode called `git` or `gh`, with no question (measured: a planted
`gh.cmd` was what `shutil.which("gh")` returned, and `subprocess.run(["git", ...])` ran a planted
`git.exe`). Windows' own switch for this is the variable NoDefaultCurrentDirectoryInExePath,
which CreateProcess, cmd.exe and Python 3.12+'s `shutil.which` all honour; Claude Code sets it
too. `protect()` sets it for MinniCode and everything it starts, and on Python 3.10 and 3.11,
whose `shutil.which` always put the current folder first, puts in a `which` that does not.

A program in the folder still runs when it is named by a path: `.\\build.bat`, `./gradlew`."""

import os
import shutil
import sys

VARIABLE = "NoDefaultCurrentDirectoryInExePath"
_original_which = shutil.which


def which(cmd, mode=os.F_OK | os.X_OK, path=None):
    """shutil.which without the current folder (and without any relative PATH entry, which
    names a folder under the current one). A name with a folder in it is looked up as given."""
    if os.path.dirname(cmd):
        return _original_which(cmd, mode, path)
    entries = (os.environ.get("PATH", os.defpath) if path is None else path).split(os.pathsep)
    absolute = [e for e in (x.strip().strip('"') for x in entries) if e and os.path.isabs(e)]
    if sys.platform == "win32":
        exts = [e for e in os.environ.get("PATHEXT", ".COM;.EXE;.BAT;.CMD").split(os.pathsep) if e]
        names = [cmd] if any(cmd.lower().endswith(e.lower()) for e in exts) else []
        names += [cmd + e for e in exts]
    else:
        # Elsewhere a program is its bare name: PATHEXT is Windows' (on Linux the default
        # list, split on ":", made every bare name unfindable).
        names = [cmd]
    for folder in absolute:
        for name in names:
            full = os.path.join(folder, name)
            if os.path.isfile(full) and os.access(full, mode):
                return full
    return None


def protect() -> None:
    if sys.platform != "win32":
        return
    os.environ[VARIABLE] = "1"
    if sys.version_info < (3, 12):
        shutil.which = which
