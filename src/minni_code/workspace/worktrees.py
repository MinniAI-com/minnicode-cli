"""A task on its own branch: a git worktree beside the main checkout, so a second
agent can work at the same time without touching the first one's files.

The worktree goes in WORKTREES, where every worktree MinniCode makes is (kept out of `git status`
by the repo's local exclude file), on a new branch `task/<name>` from the current commit. The same
git rules apply as for the agent's own git tools: hooks off, a hostile config refused.
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Optional

from minni_code import extensions
from minni_code.core import child_agent
from minni_code.memory.project import WORKTREES_EXCLUDE, update_exclude
from minni_code.tools.git import _refuse_hostile_config, _run_git

WORKTREES = ".minnicode/worktrees"
BRANCH_PREFIX = "task/"
_NAME = re.compile(r"[^a-z0-9]+")
# A /spawn run's folder (r_<id>) under WORKTREES.
AGENT_FOLDER = re.compile(r"r_[a-z0-9]{8}$")


class WorktreeError(Exception):
    pass


def exclude(root: str) -> None:
    """Worktrees live inside the repo; this keeps them out of `git status`, in the repo's
    own local exclude file, never in a tracked .gitignore."""
    where = _run_git(root, ["rev-parse", "--git-path", "info/exclude"])
    if where.returncode != 0:
        return
    update_exclude(Path(root) / where.stdout.strip(), [WORKTREES_EXCLUDE])


def slug(name: str) -> str:
    """'Fix the login page!' -> 'fix-the-login-page' (letters, digits and dashes, 40 at most)."""
    text = _NAME.sub("-", str(name or "").lower()).strip("-")
    return text[:40].rstrip("-")


def create(root: str, name: str) -> tuple[str, str]:
    """Make the worktree and its branch; returns (path, branch). Raises WorktreeError with a
    sentence for the user when git says no."""
    short = slug(name)
    if not short:
        raise WorktreeError("Give the task a name with letters or digits.")
    top = _run_git(root, ["rev-parse", "--show-toplevel"])
    if top.returncode != 0:
        raise WorktreeError("This folder is not a git repository, so it cannot have branches.")
    repo = top.stdout.strip()
    if _run_git(repo, ["rev-parse", "--verify", "-q", "HEAD"]).returncode != 0:
        raise WorktreeError("The repository has no commit yet; commit once, then try again.")
    _refuse_hostile_config(repo)
    exclude(repo)
    branch = BRANCH_PREFIX + short
    path = Path(repo) / WORKTREES / short
    if path.exists():
        raise WorktreeError(f"A task named {short} already has a folder: {path}")
    if _run_git(repo, ["rev-parse", "--verify", "-q", f"refs/heads/{branch}"]).returncode == 0:
        raise WorktreeError(f"The branch {branch} already exists; pick another name.")
    path.parent.mkdir(parents=True, exist_ok=True)
    made = _run_git(repo, ["worktree", "add", "-q", "-b", branch, str(path)])
    if made.returncode != 0:
        raise WorktreeError(f"git could not make the worktree: {made.stderr.strip()[:200]}")
    return str(path), branch


def main_checkout(root) -> Optional[str]:
    """The main checkout when `root` is a "New task on a branch" worktree MinniCode made
    (<top>/.minnicode/worktrees/<name>), else None. A child agent's folder or a /spawn
    run's (AGENT_FOLDER) is not a branch task. Judged on the real path's shape only,
    with no git run: safety asks it on every tool call."""
    if not root or child_agent.is_child():
        return None
    try:
        real = os.path.realpath(str(root))
    except (OSError, ValueError):
        return None
    parent = os.path.dirname(real)
    dot = os.path.dirname(parent)
    top = os.path.dirname(dot)
    name = os.path.basename(real)
    if (
        not name
        or top == dot
        or os.path.normcase(os.path.basename(parent)) != "worktrees"
        or os.path.normcase(os.path.basename(dot)) != ".minnicode"
        or AGENT_FOLDER.match(name.lower())
        or extensions.current().agent_folder(name.lower())
    ):
        return None
    return top


def _under(base: str, path: str) -> bool:
    base = os.path.normcase(base).rstrip(os.sep)
    path = os.path.normcase(path)
    return path == base or path.startswith(base + os.sep)


def in_main_checkout(root, path) -> Optional[str]:
    """The main checkout when `path` (relative to `root`) lands in it and not in the task's own
    worktree `root`, else None; None too when `root` is not a branch task's worktree."""
    top = main_checkout(root)
    if not top or not path:
        return None
    try:
        real = os.path.realpath(os.path.join(str(root), os.path.expanduser(str(path))))
        own = os.path.realpath(str(root))
    except (OSError, ValueError):
        return None
    if _under(top, real) and not _under(own, real):
        return top
    return None
