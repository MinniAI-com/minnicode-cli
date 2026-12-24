"""Harness audit fixes: run_tests offered only with a test command, pytest
through run_shell condensed, /review sees new files, /remember kind with a colon, the cost
script's call count, removed provider keys dropped from the user config."""

# The harness audit's tests are split by what each one protects; the rest:
#  tests/cli/test_harness_audit.py, tests/core/test_harness_audit.py,
#  tests/memory/test_harness_audit.py, tests/repo/test_harness_audit.py,
#  tests/support/test_harness_audit.py, tests/tools/test_harness_audit.py

from minni_code.core.config import Config
from minni_code.engine import agent


def _cfg(root, **kw) -> Config:
    base = dict(
        provider="nvidia",
        model=None,
        root=str(root),
        user_memory_path=str(root / "no-user-memory.md"),
    )
    base.update(kw)
    return Config(**base)


# --- run_tests only with a test command -------------------------------------------------


def test_run_tests_is_not_offered_without_a_test_command(tmp_path):
    names = {t["function"]["name"] for t in agent.session_tool_schemas(_cfg(tmp_path))}
    assert "run_tests" not in names
    assert "run_shell" in names


def test_run_tests_is_offered_with_a_test_command(tmp_path):
    cfg = _cfg(tmp_path, test_command="python -m pytest -q")
    names = {t["function"]["name"] for t in agent.session_tool_schemas(cfg)}
    assert "run_tests" in names


# --- /review sees the files this session created -------------------------------------------


def test_review_prompt_without_a_diff_falls_back_to_git_diff(tmp_path, monkeypatch):
    from minni_code.tools import git

    monkeypatch.setattr(git, "git_diff", lambda root, path=None: "(no changes)")
    monkeypatch.setattr(git, "git_status", lambda root: "(clean working tree)")
    assert agent.review_prompt(_cfg(tmp_path)) is None
    monkeypatch.setattr(git, "git_diff", lambda root, path=None: "-old\n+new")
    assert "+new" in agent.review_prompt(_cfg(tmp_path))
