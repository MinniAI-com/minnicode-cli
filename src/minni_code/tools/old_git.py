"""Git before 2.38 (Ubuntu 22.04 has 2.34): what `safe.bareRepository` does for a newer git.

A plain folder of a cloned project can hold what a repository holds (HEAD, objects/, refs/, config).
Git run in it takes it for one, and its config can name programs that git then runs. A newer git is
told not to (shell._git_ignores_bare_folders), an older one ignores that. So for an older git a
command that runs git in such a folder is refused, with the folder it would be in by then."""

from __future__ import annotations

import functools
import json
import os
import re
import subprocess
from typing import Optional

SAFE_SINCE = (2, 38)
_WORD = re.compile(r"(?:\"[^\"]*\"|'[^']*'|[^\s\"'()`])+")
_GIT = re.compile(r"(?:.*[\\/])?(git|gh)(?:\.exe)?", re.IGNORECASE)
_WITH_A_VALUE = {"-c", "-C", "--config-env", "--namespace", "--work-tree"}  # before git's command

REFUSED = (
    "'{shown}' looks like a git repository, and git {version} would run programs that its settings "
    "name. If it is a bare repository of yours, name it: git --git-dir={shown} ... Otherwise run "
    "git in another folder"
)
START_LINE = (
    "Your git is {version}. A downloaded folder can look like a repository and make git start a "
    "program. MinniCode refuses the commands where it sees that. With git 2.38 or newer it can "
    "have git itself refuse the rest, so please update git."
)


@functools.lru_cache(maxsize=1)
def version() -> tuple[int, ...]:
    """This computer's git, as numbers; () when there is none or it does not say."""
    try:
        done = subprocess.run(["git", "version"], capture_output=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return ()
    said = re.search(rb"(\d+)\.(\d+)(?:\.(\d+))?", done.stdout)
    return tuple(int(n) for n in said.groups() if n) if said else ()


def shown_version() -> str:
    return ".".join(map(str, version()))


def is_old() -> bool:
    return bool(version()) and version()[:2] < SAFE_SINCE


def _is_git_folder(folder: str) -> bool:
    """What git itself asks: a HEAD, with objects/ and refs/ here or where `commondir` says."""

    def there(name: str) -> bool:
        return os.path.lexists(os.path.join(folder, name))

    return there("HEAD") and (there("commondir") or (there("objects") and there("refs")))


def taken_for_a_repository(folder: str) -> Optional[str]:
    """The folder git would take for its repository when it runs in `folder`, if that is a plain
    folder and not a `.git`. Git looks in each folder on the way up, for a `.git` first."""
    folder = os.path.realpath(folder)
    if ".git" in folder.split(os.sep):
        return None
    while True:
        own = os.path.join(folder, ".git")
        if os.path.isfile(own) or _is_git_folder(own):
            return None
        if _is_git_folder(folder):
            return folder
        above = os.path.dirname(folder)
        if above == folder:
            return None
        folder = above


def _places(cwd: str, segment: str):
    """The folder of each git in this part of a command, but of one that names its repository
    (`--git-dir` before git's command, or GIT_DIR=)."""
    words = [re.sub(r"[\"']", "", w) for w in _WORD.findall(segment)]
    for n, word in enumerate(words):
        if not _GIT.fullmatch(word) or any(w.startswith("GIT_DIR=") for w in words[:n]):
            continue
        folder, rest = cwd, iter(words[n + 1 :])
        for option in rest:
            if option.startswith("--git-dir"):
                break
            if not option.startswith("-"):
                yield folder
                break
            value = next(rest, "") if option in _WITH_A_VALUE else ""
            if option == "-C":  # each is relative to the one before it
                folder = os.path.join(folder, os.path.expanduser(value))


def reason(root: str, cwd: str, segment: str) -> Optional[str]:
    """Why this part of a command, which runs in `cwd`, must not run."""
    if "git" not in segment.lower() and "gh" not in segment.lower() or not is_old():
        return None
    for folder in _places(cwd, segment):
        found = taken_for_a_repository(folder)
        if found:
            shown = os.path.relpath(found, os.path.realpath(root))
            return REFUSED.format(shown=shown, version=shown_version())
    return None


def start_line() -> Optional[str]:
    """What to tell the person at launch about an old git: once for each version."""
    if not is_old():
        return None
    from minni_code.core import atomic
    from minni_code.core.config import user_home_dir

    kept = user_home_dir() / "git.json"
    try:
        if json.loads(kept.read_text(encoding="utf-8")).get("told") == shown_version():
            return None
    except (OSError, ValueError, AttributeError):
        pass
    try:
        atomic.write_text(kept, json.dumps({"told": shown_version()}) + "\n")
    except OSError:
        return None  # it would come back at every launch
    return START_LINE.format(version=shown_version())
