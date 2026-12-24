"""Git in a command works in real repositories only (shell.child_env)."""

import subprocess

from minni_code.tools import shell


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
