"""
GitHub-level operations, layered on top of local git (tools/git.py). Shells
out to the `gh` CLI rather than calling GitHub's REST API directly -- same
pattern as git_push: MinniCode never holds a credential itself, it delegates
to tooling that's already authenticated on the machine (`gh auth login`),
so its own tool surface stays a thin, parameter-limited wrapper instead of
an API client with a token to manage.
"""

import subprocess

from minni_code.core import toolresult
from minni_code.tools.fs import ToolError, assert_allowed_root
from minni_code.tools.git import (
    _PROTECTED_BRANCHES,
    HostileRepo,
    _current_branch,
    _origin_url,
    _run_git,
    below,
    env_for_gh,
)


def _run_gh(root: str, args: list[str]) -> subprocess.CompletedProcess:
    assert_allowed_root(root)
    try:
        return subprocess.run(
            ["gh", *args],
            cwd=root,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
            env=env_for_gh(),
        )
    except FileNotFoundError as e:
        raise ToolError("gh (GitHub CLI) is not installed or not on PATH") from e


def _pr_precheck(root: str) -> str | None:
    """Returns a refusal message if a PR can't be opened right now, else None.
    Shared by the preview and the executor so they never disagree."""
    try:
        _origin_url(root)
    except ToolError as e:
        return f"REFUSED: {e}"
    branch = _current_branch(root)
    if branch in _PROTECTED_BRANCHES:
        return f"REFUSED: current branch is '{branch}' -- nothing to open a PR from."

    try:
        # The preview runs this before the person answers. _run_git refuses first when the
        # repository's own config names a program, which is what `gh` would run too.
        remote_check = _run_git(root, ["ls-remote", "--heads", "origin", branch])
    except HostileRepo as e:
        return f"REFUSED: {e}"
    if remote_check.returncode != 0 or not remote_check.stdout.strip():
        return f"REFUSED: branch '{branch}' isn't pushed to origin yet -- run git_push first."
    return None


def preview_pr_create(root: str, title: str, body: str = "") -> str:
    refusal = _pr_precheck(root)
    if refusal:
        return refusal
    branch = _current_branch(root)
    return f"Open a PR: '{branch}' -> main\nTitle: {title}\n\n{body or '(no description)'}"


def pr_create(root: str, title: str, body: str = "") -> str:
    refusal = _pr_precheck(root)
    if refusal:
        raise ToolError(refusal)

    branch = _current_branch(root)
    result = _run_gh(
        root, ["pr", "create", "--title", title, "--body", body, "--head", branch, "--base", "main"]
    )
    if result.returncode != 0:
        return toolresult.Failure(
            f"gh pr create failed (exit {result.returncode}): {result.stderr.strip()}"
        )
    return result.stdout.strip() or "PR created."


# What the model's pr_create runs (core/tool_records.py names them), as tools/git.py's own do.
pr_create_below = below(pr_create)
preview_pr_create_below = below(preview_pr_create)
