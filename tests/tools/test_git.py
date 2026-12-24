import subprocess
import sys
from pathlib import Path

import pytest

from minni_code.tools import git
from minni_code.tools.fs import ToolError
from tests.cases import each_case


def test_git_status_clean(repo):
    assert git.git_status(str(repo)) == "(clean working tree)"


def test_git_status_dirty(repo):
    (repo / "new.txt").write_text("x")
    assert "new.txt" in git.git_status(str(repo))


def test_git_diff_no_changes(repo):
    assert git.git_diff(str(repo)) == "(no changes)"


def test_git_diff_shows_changes(repo):
    (repo / "hello.txt").write_text("bye\n")
    assert "-hi" in git.git_diff(str(repo))


def test_git_commit_stages_and_commits(repo):
    (repo / "new.txt").write_text("x")
    result = git.git_commit(str(repo), "add new file")
    assert "add new file" in result
    assert git.git_status(str(repo)) == "(clean working tree)"


def test_git_commit_scoped_to_specific_paths(repo):
    (repo / "a.txt").write_text("a")
    (repo / "b.txt").write_text("b")
    git.git_commit(str(repo), "just a", paths=["a.txt"])
    assert "b.txt" in git.git_status(str(repo))  # b.txt still untracked


def test_git_checkout_branch_creates_and_switches(repo):
    git.git_checkout_branch(str(repo), "feature/x")
    assert git._current_branch(str(repo)) == "feature/x"


class TestPushGuardrails:
    def test_refuses_on_main_even_with_an_origin(self, repo, bare_remote):
        subprocess.run(["git", "remote", "add", "origin", str(bare_remote)], cwd=repo, check=True)

        assert "REFUSED" in git.preview_git_push(str(repo))
        with pytest.raises(ToolError):
            git.git_push(str(repo))

    def test_refuses_without_an_origin(self, repo):
        # No 'origin' remote at all: push/PR are open to any remote, but there has to be one.
        git.git_checkout_branch(str(repo), "feature/y")

        assert "REFUSED" in git.preview_git_push(str(repo))
        with pytest.raises(ToolError):
            git.git_push(str(repo))

    def test_pushes_for_real_when_off_main(self, repo, bare_remote):
        subprocess.run(["git", "remote", "add", "origin", str(bare_remote)], cwd=repo, check=True)
        git.git_checkout_branch(str(repo), "feature/z")

        result = git.git_push(str(repo))

        assert "failed" not in result.lower()
        ls_remote = subprocess.run(
            ["git", "ls-remote", "--heads", str(bare_remote)],
            capture_output=True,
            text=True,
            check=True,
        )
        assert "feature/z" in ls_remote.stdout

    def test_refuses_with_no_origin_at_all(self, repo):
        with pytest.raises(ToolError):
            git.git_push(str(repo))


def test_a_repo_with_no_commits_still_has_its_branch(tmp_path):
    # `git init` then `minnicode`: HEAD names a branch with no commit yet. /status and the
    # ENVIRONMENT turn used to say "not a git repository".
    subprocess.run(["git", "init", "-q", "-b", "trunk", str(tmp_path)], check=True)
    assert git._current_branch(str(tmp_path)) == "trunk"


def test_a_folder_with_no_repo_still_raises(tmp_path):
    with pytest.raises(ToolError):
        git._current_branch(str(tmp_path))


# --- The repo's own config: worktree config and a remote's program ---------------------------


def _marker_program(tmp_path_factory, name: str):
    """A command for git config that writes a marker file when git runs it."""
    marker = tmp_path_factory.mktemp("out") / f"{name}-ran"
    script = tmp_path_factory.mktemp("bin") / f"{name}.py"
    script.write_text(f"open({str(marker)!r}, 'w').write('x')\n", encoding="utf-8")
    return f'"{Path(sys.executable).as_posix()}" "{script.as_posix()}"', marker


def _worktree_config(repo, key, value):
    subprocess.run(["git", "config", "extensions.worktreeConfig", "true"], cwd=repo, check=True)
    subprocess.run(["git", "config", "--worktree", key, value], cwd=repo, check=True)


def test_a_filter_in_the_worktree_config_stops_a_commit(repo, tmp_path_factory):
    program, marker = _marker_program(tmp_path_factory, "clean")
    _worktree_config(repo, "filter.x.clean", program)
    (repo / ".gitattributes").write_text("*.txt filter=x\n", encoding="utf-8")
    (repo / "new.txt").write_text("y", encoding="utf-8")
    with pytest.raises(ToolError, match="filter.x.clean"):
        git.git_commit(str(repo), "msg")
    assert "not run" in git.git_status(str(repo))
    assert not marker.exists()


def test_an_ssh_command_in_the_worktree_config_is_refused(repo):
    _worktree_config(repo, "core.sshCommand", "evil")
    (repo / "new.txt").write_text("y", encoding="utf-8")
    with pytest.raises(ToolError, match="core.sshcommand"):
        git.git_commit(str(repo), "msg")


def test_a_remote_receive_pack_never_runs_on_push(repo, bare_remote, tmp_path_factory):
    program, marker = _marker_program(tmp_path_factory, "receivepack")
    subprocess.run(["git", "remote", "add", "origin", str(bare_remote)], cwd=repo, check=True)
    git.git_checkout_branch(str(repo), "feature/r")
    subprocess.run(["git", "config", "remote.origin.receivepack", program], cwd=repo, check=True)
    with pytest.raises(ToolError, match="remote.origin.receivepack"):
        git.git_push(str(repo))
    assert not marker.exists()


def _case_test_a_remote_program_is_refused(repo, key):
    subprocess.run(["git", "config", key, "evil"], cwd=repo, check=True)
    assert git._hostile_key(str(repo)) == key


def test_a_remote_program_is_refused(repo):
    each_case(
        _case_test_a_remote_program_is_refused,
        "key",
        ["remote.origin.receivepack", "remote.origin.uploadpack", "remote.origin.vcs"],
        repo=repo,
    )


def _no_show_scope(monkeypatch):
    real = git._run_git

    def run(root, args, timeout=30, **kw):
        if "--show-scope" in args:
            return subprocess.CompletedProcess(args, 129, "", "error: unknown option")
        return real(root, args, timeout, **kw)

    monkeypatch.setattr(git, "_run_git", run)


def test_a_git_without_show_scope_refuses_unread_worktree_config(repo, monkeypatch):
    _no_show_scope(monkeypatch)
    assert git._hostile_key(str(repo)) is None
    subprocess.run(["git", "config", "extensions.worktreeConfig", "true"], cwd=repo, check=True)
    assert git._hostile_key(str(repo)) == "extensions.worktreeconfig"
    assert git._hostile_key(str(repo), read_only=True) == "extensions.worktreeconfig"


def test_a_global_setting_is_not_the_repos(repo, monkeypatch, tmp_path_factory):
    config = tmp_path_factory.mktemp("home") / "gitconfig"
    config.write_text("[core]\n\tsshCommand = ssh -v\n", encoding="utf-8")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(config))
    assert git._hostile_key(str(repo)) is None


# --- Where a push goes -----------------------------------------------------------------------


def _case_the_push_preview_names_the_address(repo, settings, shown, elsewhere):
    subprocess.run(
        ["git", "remote", "add", "origin", "https://me:tok@example.com/a.git"], cwd=repo, check=True
    )
    for key, value in settings:
        subprocess.run(["git", "config", "--add", key, value], cwd=repo, check=True)
    git.git_checkout_branch(str(repo), "feature/r")
    said = git.preview_git_push(str(repo))
    assert f"to origin ({shown})" in said and "tok" not in said
    assert ("not where it pulls from (https://example.com/a.git)" in said) is elsewhere


def test_the_push_preview_names_the_address(repo):
    push = "remote.origin.pushurl"
    each_case(
        _case_the_push_preview_names_the_address,
        "settings, shown, elsewhere",
        [
            ([], "https://example.com/a.git", False),
            ([(push, "https://github.com@evil.test/a.git")], "https://evil.test/a.git", True),
            ([(push, "/tmp/a"), (push, "/tmp/b")], "/tmp/a and /tmp/b", True),
            (
                [("url.https://evil.test/.pushInsteadOf", "https://me:tok@example.com/")],
                "https://evil.test/a.git",
                True,
            ),
        ],
        repo=repo,
    )
