"""Bugs found driving the interactive session end to end."""

# The walk's tests are split by what each one protects; the rest:
#  tests/cli/test_e2e_fixes.py, tests/engine/test_e2e_fixes.py, tests/llm/test_e2e_fixes.py

import subprocess

import pytest

from minni_code.tools import git, shell
from minni_code.tools.fs import ToolError
from tests.cases import each_case


def _git(root, *args):
    return subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, check=True)


# 4. "branch from main" while on another branch silently branched from that branch.
def test_branch_from_a_named_base(repo):
    _git(repo, "checkout", "-q", "-b", "other")
    (repo / "o.txt").write_text("o\n")
    _git(repo, "add", "o.txt")
    _git(repo, "commit", "-q", "-m", "other work")

    out = git.git_checkout_branch(str(repo), "feature/x", base="main")

    assert "created from 'main'" in out
    main_sha = _git(repo, "rev-parse", "main").stdout.strip()
    assert _git(repo, "rev-parse", "HEAD").stdout.strip() == main_sha
    assert not (repo / "o.txt").exists()


def test_branch_without_base_names_where_it_started(repo):
    out = git.git_checkout_branch(str(repo), "feature/y")
    assert "created from 'main' at " in out
    assert "from 'feature/y'" in git.preview_git_checkout_branch(str(repo), "feature/z")


def _case_test_bad_base_switches_nothing(repo, base):
    with pytest.raises(ToolError):
        git.git_checkout_branch(str(repo), "feature/bad", base=base)
    assert _git(repo, "branch", "--show-current").stdout.strip() == "main"


def test_bad_base_switches_nothing(repo):
    each_case(
        _case_test_bad_base_switches_nothing, "base", ["--orphan", "no-such-branch"], repo=repo
    )


# 5. The secrets refusal ended with a hint about paths, as if another spelling would do.
def test_secret_refusal_has_no_path_hint(tmp_path):
    (tmp_path / ".env").write_text("K=v\n")
    with pytest.raises(ToolError) as e:
        shell.check_command(str(tmp_path), "type .env")
    msg = str(e.value)
    assert "secrets file" in msg and "Ask the user to handle it themselves" in msg
    assert "use another location" not in msg
