"""Bugs found driving the interactive session end to end."""

# The walk's tests are split by what each one protects; the rest:
#  tests/engine/test_e2e_fixes.py, tests/llm/test_e2e_fixes.py, tests/tools/test_e2e_fixes.py

import io

from rich.console import Console

from minni_code.cli.commands import SessionState, handle_command
from minni_code.core.config import Config
from minni_code.engine import agent as agent_mod
from minni_code.safety import AutoApprove


def _state(root, auto=None):
    buf = io.StringIO()
    console = Console(file=buf, force_terminal=False, width=200)
    state = SessionState(
        console=console,
        cfg=Config(provider="openrouter", model=None, root=str(root)),
        client=None,
        auto=auto or AutoApprove(),
        messages=[{"role": "system", "content": "s"}],
        session_usage={"input_tokens": 0, "output_tokens": 0},
        session_id="20261015-120000",
    )
    return state, buf


# 1. /status under auto_approve_all said "edits ask" while every edit ran unasked.
def test_status_names_auto_approve_all(repo):
    state, buf = _state(repo, AutoApprove(shell=True, full_auto=True))
    handle_command("/status", state)
    out = buf.getvalue()
    assert "everything auto (auto_approve_all)" in out
    assert "edits ask" not in out


# 3. /diff said "(no changes)" for files the session created (untracked).
def test_diff_shows_untracked_files_the_session_changed(repo):
    state, buf = _state(repo)
    state.history.snapshot(str(repo), "new.py")
    (repo / "new.py").write_text("print('hi')\n")
    handle_command("/diff", state)
    out = buf.getvalue()
    assert "+print('hi')" in out and "(no changes)" not in out


def test_diff_still_shows_tracked_changes_alongside(repo):
    state, buf = _state(repo)
    (repo / "hello.txt").write_text("changed\n")
    state.history.snapshot(str(repo), "new.py")
    (repo / "new.py").write_text("x = 1\n")
    handle_command("/diff", state)
    out = buf.getvalue()
    assert "+changed" in out and "+x = 1" in out


def test_diff_leaves_untouched_untracked_files_out(repo):
    state, buf = _state(repo)
    (repo / "theirs.py").write_text("secret_plan = 1\n")
    handle_command("/diff", state)
    assert "secret_plan" not in buf.getvalue()


# 7. A refused `!cmd` ended the whole session with "unexpected error".
def test_refused_bang_command_is_an_error_line_not_a_crash(tmp_path):
    (tmp_path / ".env").write_text("K=canary\n")
    state, buf = _state(tmp_path)
    before = len(state.messages)
    agent_mod._shell_escape(state, "type .env")
    out = buf.getvalue()
    assert "secrets file" in out and "canary" not in out
    assert len(state.messages) == before
