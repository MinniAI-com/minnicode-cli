"""A task on its own branch (worktrees.py): the folder, the branch, what git says
no to, the control message the Desktop app sends, and /worktree in the terminal."""

import io
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest
from rich.console import Console

from minni_code.cli.commands import SessionState, handle_command
from minni_code.core.config import Config
from minni_code.workspace import worktrees


def _git(root, *args):
    return subprocess.run(["git", *args], cwd=root, capture_output=True, text=True).stdout


def test_slug_keeps_letters_digits_and_dashes():
    assert worktrees.slug("Fix the login page!") == "fix-the-login-page"
    assert worktrees.slug("  ") == ""
    assert len(worktrees.slug("x" * 99)) == 40


def test_create_makes_a_branch_in_its_own_folder_kept_out_of_status(repo):
    path, branch = worktrees.create(str(repo), "Add a README")
    assert branch == "task/add-a-readme"
    assert Path(path) == repo / worktrees.WORKTREES / "add-a-readme"
    assert (Path(path) / "hello.txt").read_text() == "hi\n"  # the current commit's files
    assert "task/add-a-readme" in _git(repo, "branch", "--list", "task/*")
    assert _git(repo, "status", "--porcelain") == ""  # the worktrees folder is excluded


def test_create_refuses_a_second_task_with_the_same_name(repo):
    worktrees.create(str(repo), "same")
    with pytest.raises(worktrees.WorktreeError, match="already has a folder"):
        worktrees.create(str(repo), "same")


def test_create_says_why_when_it_cannot(tmp_path_factory, repo):
    with pytest.raises(worktrees.WorktreeError, match="letters or digits"):
        worktrees.create(str(repo), "!!!")
    plain = tmp_path_factory.mktemp("plain")  # outside the test repo
    with pytest.raises(worktrees.WorktreeError, match="not a git repository"):
        worktrees.create(str(plain), "x")


def test_slash_worktree_says_where_to_start_the_second_agent(repo):
    buf = io.StringIO()
    state = SessionState(
        Console(file=buf, width=200),
        Config(provider="nvidia", model=None, root=str(repo)),
        SimpleNamespace(),
        SimpleNamespace(files=False, shell=False),
        [{"role": "system", "content": "s"}],
        {"input_tokens": 0, "output_tokens": 0},
    )
    assert handle_command("/worktree docs pass", state)
    out = buf.getvalue()
    assert "Made task/docs-pass in" in out and "minnicode" in out
