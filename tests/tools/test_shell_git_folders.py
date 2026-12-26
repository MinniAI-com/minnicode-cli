"""Git in a command works in real repositories only (shell.child_env)."""

import os
import shutil
import subprocess

import pytest

from minni_code.tools import old_git as old
from minni_code.tools import shell
from minni_code.tools.fs import ToolError
from tests.cases import each_case


def _git(where, *args):
    subprocess.run(["git", *args], cwd=where, check=True, capture_output=True)


def test_a_folder_that_looks_bare_is_not_a_repository(tmp_path, monkeypatch):
    root = tmp_path / "project"
    root.mkdir()
    _git(root, "init", "-q")
    (root / "a.txt").write_text("a", encoding="utf-8")
    _git(root, "add", "a.txt")
    _git(root, "-c", "user.name=a", "-c", "user.email=a@b.c", "commit", "-qm", "one")
    look = root / "docs"
    _git(root, "init", "-q", "--bare", str(look))
    # The user's own setting passed the same way stays.
    monkeypatch.setenv("GIT_CONFIG_COUNT", "1")
    monkeypatch.setenv("GIT_CONFIG_KEY_0", "alias.mine")
    monkeypatch.setenv("GIT_CONFIG_VALUE_0", "status")

    def run(command, cwd):
        return shell.execute(str(cwd), command)

    if old.is_old():  # refused before it starts, below with a stand-in
        with pytest.raises(ToolError, match="looks like a git repository"):
            run("git rev-parse --git-dir", look)
    else:
        code, out = run("git rev-parse --git-dir", look)
        assert code != 0 and "bare repository" in out
    # A repository, its worktree, and a worktree of a bare repository work as before.
    assert run("git mine", root)[0] == 0
    _git(root, "worktree", "add", "-q", str(tmp_path / "tree"))
    assert run("git log --oneline", tmp_path / "tree")[0] == 0
    _git(tmp_path, "clone", "-q", "--bare", str(root), "bare.git")
    _git(tmp_path / "bare.git", "worktree", "add", "-q", str(tmp_path / "other"), "-b", "other")
    assert run("git status -s", tmp_path / "other")[0] == 0
    assert run(f'git --git-dir="{tmp_path / "bare.git"}" log --oneline', root)[0] == 0


@pytest.fixture
def old_git(tmp_path, monkeypatch):
    """A git that says it is 2.34.1 and, as that one, does nothing with safe.bareRepository."""
    if os.name == "nt":
        pytest.skip("the stand-in is a shell script")
    real = shutil.which("git")
    stand_in = tmp_path / "old" / "git"
    stand_in.parent.mkdir()
    stand_in.write_text(
        "#!/bin/sh\n"
        '[ "${GIT_CONFIG_COUNT:-0}" -gt 0 ] && export GIT_CONFIG_COUNT=$((GIT_CONFIG_COUNT - 1))\n'
        f'[ "$1" = version ] && echo "git version 2.34.1" && exit\nexec "{real}" "$@"\n',
        encoding="utf-8",
    )
    stand_in.chmod(0o755)
    monkeypatch.setenv("PATH", f"{stand_in.parent}{os.pathsep}{os.environ['PATH']}")
    old.version.cache_clear()
    yield
    old.version.cache_clear()


@pytest.fixture
def planted(tmp_path):
    """A project with a plain folder that git would take for a repository, whose settings name a
    program. It writes `ran`."""
    root = tmp_path / "project"
    (root / "src").mkdir(parents=True)
    _git(root, "init", "-q")
    look = root / "docs"
    _git(root, "init", "-q", "--bare", str(look))
    (look / "in").mkdir()
    program = tmp_path / "program"
    program.write_text(f'#!/bin/sh\necho x > "{tmp_path / "ran"}"\n', encoding="utf-8")
    program.chmod(0o755)
    _git(look, "config", "core.fsmonitor", str(program))
    _git(look, "config", "core.bare", "false")
    _git(look, "config", "core.worktree", str(root / "src"))
    return root


IN_IT = [
    "cd docs && git status",
    "cd docs/in && git status",
    "git -C docs status",
    'git -C "docs/in" status',
    "git -C src -C ../docs status",
    "(cd docs; git status)",
    "echo hi && cd docs && ls && git status",
    "cd docs && git rev-parse --git-dir",
    "cd docs && git diff -C ../src",
    "cd docs && /usr/bin/git status",
    "cd docs && git -c color.ui=never --no-pager log",
    'cd docs && echo "$(git status)"',
    "cd docs && sh -c 'git status'",
    "cd docs && git status # --git-dir=.",
]
ELSEWHERE = [
    "git status",
    "git -C src status",
    "cd src && git status",
    "cd docs && ls",
    "cd docs && cd .. && git status",
    "git --git-dir=docs log --oneline",
    "cd docs && git -c color.ui=never --git-dir . log",
    "cd docs && GIT_DIR=. git log",
    "git log -- docs",
]


def _judged(command, refused, planted, old_git):
    said = shell.command_escape_reason(str(planted), command)
    assert ("looks like a git repository" in (said or "")) is refused, said


def test_an_old_git_is_not_started_in_a_folder_that_only_looks_like_a_repository(planted, old_git):
    rows = [(c, True) for c in IN_IT] + [(c, False) for c in ELSEWHERE]
    each_case(_judged, "command, refused", rows, planted=planted, old_git=old_git)


def test_what_the_refusal_is_for(planted, old_git, tmp_path, monkeypatch):
    root = str(planted)
    with monkeypatch.context() as patch:
        patch.setattr(shell, "check_command", lambda *a: None)
        shell.execute(root, "cd docs && git status")
        assert (tmp_path / "ran").exists()
    with pytest.raises(ToolError, match="git --git-dir=docs"):
        shell.execute(root, "cd docs && git status")


def test_a_repository_of_ones_own_works_with_an_old_git(planted, old_git, tmp_path):
    (planted / "a.txt").write_text("a", encoding="utf-8")
    _git(planted, "add", "a.txt")
    _git(planted, "-c", "user.name=a", "-c", "user.email=a@b.c", "commit", "-qm", "one")
    _git(planted, "worktree", "add", "-q", str(tmp_path / "tree"))
    _git(tmp_path, "clone", "-q", "--bare", str(planted), "bare.git")
    _git(tmp_path / "bare.git", "worktree", "add", "-q", str(tmp_path / "other"), "-b", "other")
    for folder in ("tree", "other"):
        assert shell.execute(str(tmp_path / folder), "git status -s")[0] == 0


def test_a_new_git_is_left_to_do_it_itself(planted, monkeypatch):
    monkeypatch.setattr(old, "version", lambda: (2, 38, 0))
    assert shell.command_escape_reason(str(planted), "cd docs && git status") is None
    assert old.start_line() is None
    monkeypatch.setattr(old, "version", lambda: ())  # no git at all
    assert shell.command_escape_reason(str(planted), "cd docs && git status") is None
    assert old.start_line() is None


def test_the_person_is_told_about_an_old_git_once(old_git, monkeypatch):
    assert "Your git is 2.34.1." in old.start_line()
    assert old.start_line() is None
    with monkeypatch.context() as patch:
        patch.setattr(old, "version", lambda: (2, 37, 4))  # another old one
        assert "2.37.4" in old.start_line()
