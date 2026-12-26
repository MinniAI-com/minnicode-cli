"""What a child agent may do unasked, enforced in the child, not the prompt."""

import io
import json
from types import SimpleNamespace

import pytest
from rich.console import Console

from minni_code import safety
from minni_code.cli.commands import SessionState, handle_command
from minni_code.engine import agent
from minni_code.mcp import session as mcp_session
from minni_code.safety import child_rules as rules
from tests import child_env
from tests.cases import each_case


@pytest.fixture
def child(monkeypatch):
    monkeypatch.setenv(child_env.CHILD, "f1")


def console():
    return Console(file=io.StringIO(), width=120)


def test_outside_a_plan_nothing_changes():
    assert not rules.is_child()


def _case_test_a_child_never_gets_publishing_or_nesting_tools(child, tool):
    assert rules.refused(tool, {})


def test_a_child_never_gets_publishing_or_nesting_tools(child):
    each_case(
        _case_test_a_child_never_gets_publishing_or_nesting_tools,
        "tool",
        ["git_push", "pr_create", "git_commit", "git_checkout_branch", "delegate_task", "mcp_call"],
        child=child,
    )


def _case_test_a_child_does_not_run_git_history_or_publishing_commands(child, command):
    assert rules.refused("run_shell", {"command": command})


def test_a_child_does_not_run_git_history_or_publishing_commands(child):
    each_case(
        _case_test_a_child_does_not_run_git_history_or_publishing_commands,
        "command",
        ["git push origin x", "gh pr create", "git merge main", "git commit -m x", "npm publish"],
        child=child,
    )


def test_plain_shell_commands_are_not_refused(child):
    assert rules.refused("run_shell", {"command": "pytest -q"}) is None
    assert rules.refused("run_shell", {"command": "git status"}) is None


def test_confirm_action_runs_what_the_rules_allow_and_declines_with_nobody_to_ask(child, tmp_path):
    """With no plan plugged in nothing is allowed unasked, and nobody is there to ask."""
    auto = safety.AutoApprove(root=str(tmp_path))
    for tool, args in (
        ("write_file", {"path": "a.py"}),
        ("run_shell", {"command": "git status"}),
        ("run_shell", {"command": 'python -c "1"'}),
    ):
        assert safety.confirm_action(console(), tool, args, "", auto) is False, tool


def test_the_schemas_leave_the_refused_tools_out(child, tmp_path):
    cfg = SimpleNamespace(root=str(tmp_path), provider="claude", test_command=None)
    names = {t["function"]["name"] for t in agent.session_tool_schemas(cfg)}
    assert not names & rules.REFUSED_TOOLS


def test_a_child_agent_counts_as_a_spawn_child(child):
    assert mcp_session.is_spawn_child()


# MCP in a child agent: refused without a grant, not always.
def _granted(monkeypatch, tmp_path, key=None, name="fake"):
    import sys

    from minni_code.core import config as config_module
    from minni_code.mcp import servers

    entry = {"command": sys.executable, "args": ["server.py"]}
    config_module.USER_CONFIG_PATH.write_text(
        json.dumps({"mcp_servers": {"fake": entry}}), encoding="utf-8"
    )
    key = key or servers.spec_key(servers.parse_spec("fake", entry, "user"))
    grant = {"task": "a", "servers": [{"server": name, "tools": None, "key": key}]}
    monkeypatch.setenv(child_env.MCP, json.dumps(grant))
    mcp_session.reset()


def test_mcp_tools_are_refused_without_a_grant_and_offered_with_one(child, tmp_path, monkeypatch):
    cfg = SimpleNamespace(root=str(tmp_path), provider="claude", test_command=None)
    for tool in rules.MCP_TOOLS:
        assert rules.NO_MCP_NOTE in rules.refused(tool, {})
    assert not rules.MCP_TOOLS & {t["function"]["name"] for t in agent.session_tool_schemas(cfg)}
    _granted(monkeypatch, tmp_path)
    assert all(rules.refused(tool, {}) is None for tool in rules.MCP_TOOLS)
    assert rules.MCP_TOOLS <= {t["function"]["name"] for t in agent.session_tool_schemas(cfg)}
    assert not rules.MCP_TOOLS & rules.REFUSED_TOOLS
    assert {"mcp_add", "mcp_start", "github_token"} <= rules.REFUSED_TOOLS
    mcp_session.reset()


def test_a_granted_server_whose_settings_changed_is_not_offered(child, tmp_path, monkeypatch):
    _granted(monkeypatch, tmp_path, key="0" * 64)
    assert mcp_session.available(str(tmp_path)) == []
    spec = mcp_session.registry(str(tmp_path)).server("fake").spec
    assert mcp_session.refusal(spec) == mcp_session.CHANGED.format(name="fake")
    mcp_session.reset()


def test_the_browser_is_never_granted(child, tmp_path, monkeypatch):
    from minni_code.custom import agent_servers

    assert agent_servers.problems([{"server": "browser"}]) == [agent_servers.BROWSER]
    _granted(monkeypatch, tmp_path, name="browser")
    assert mcp_session.available(str(tmp_path)) == []
    mcp_session.reset()


def test_a_spawn_child_keeps_no_mcp(tmp_path, monkeypatch):
    monkeypatch.setenv("MINNI_RUN_PARENT", "run-1")
    monkeypatch.setenv(child_env.CHILD, "f1")
    _granted(monkeypatch, tmp_path)
    assert mcp_session.grant() is None and mcp_session.available(str(tmp_path)) == []
    mcp_session.reset()


def _case_a_child_refuses_the_command(command, child, tmp_path):
    out = console()
    state = SessionState(
        console=out,
        cfg=SimpleNamespace(root=str(tmp_path)),
        client=None,
        auto=None,
        messages=[],
        session_usage={},
    )
    assert handle_command(f"{command} x", state) is True
    assert f"{command} is not available to a child agent" in out.file.getvalue()


def test_a_child_refuses_spawn_commands(child, tmp_path):
    each_case(
        _case_a_child_refuses_the_command,
        "command",
        ["/spawn", "/approve", "/worktree", "/mcp", "/cd"],
        child=child,
        tmp_path=tmp_path,
    )


# Git through run_shell is a read-only allowlist, not a regex of bad words.
def _case_test_a_child_runs_only_read_only_git(child, command):
    assert rules.refused("run_shell", {"command": command})


def test_a_child_runs_only_read_only_git(child):
    each_case(
        _case_test_a_child_runs_only_read_only_git,
        "command",
        [
            "git update-ref refs/heads/main HEAD",
            "git pull",
            "git fetch origin",
            "git stash",
            "git cherry-pick abc",
            "git revert HEAD",
            "git am x.patch",
            "git worktree add ../w",
            "git -C sub commit -m x",
            "git --no-pager -C . push",
            "git -c user.name=x commit -m y",
            "git -c alias.st=push st",
            "git.exe merge main",
            "pytest -q && git commit -am x",
            "ls; git switch main",
            "echo hi | git apply",
            "echo $(git push)",
            "env FOO=1 git push",
            "git grep -Ocat x",
            "git grep --open-files-in-pager=cat x",
        ],
        child=child,
    )


def _case_test_read_only_git_still_runs_in_a_child(child, command):
    assert rules.refused("run_shell", {"command": command}) is None


def test_read_only_git_still_runs_in_a_child(child):
    each_case(
        _case_test_read_only_git_still_runs_in_a_child,
        "command",
        [
            "git status",
            "git diff --stat",
            "git log --oneline -5",
            "git show HEAD",
            "git grep foo",
            "git blame a.py",
            "git add a.py",
            "git ls-files",
            "git rev-parse HEAD",
            "git -C . status",
            "git --no-pager diff",
            "git --version",
            "pytest -q && git status",
            'grep -r "git" docs',
        ],
        child=child,
    )


def test_shell_dash_c_outside_a_plan_is_unchanged(tmp_path):
    assert safety.careful_mode_asks(str(tmp_path), "run_shell", {"command": "bash -c x"}) is None


def test_run_tests_command_is_checked_like_a_shell_command_in_a_child(child):
    assert rules.refused("run_tests", {"command": "git commit -am x"})
    assert rules.refused("run_tests", {"command": "gh pr merge 1"})
    assert rules.refused("run_tests", {"command": "bash -c 'x'"})
    assert rules.refused("run_tests", {"command": "python -m pytest -q"}) is None


def test_run_tests_checks_the_configured_command_in_a_child(child, monkeypatch):
    from minni_code.tools import testing

    monkeypatch.setattr(testing, "_TEST_COMMAND", "git push")
    assert rules.refused("run_tests", {})
    monkeypatch.setattr(testing, "_TEST_COMMAND", "python -m pytest -q")
    assert rules.refused("run_tests", {}) is None


def test_a_child_agent_refuses_a_command_with_a_hidden_character(monkeypatch):
    for command in ("npm install\r", "npm​ install", "npm install\x1b[2K"):
        assert rules.refused("run_shell", {"command": command}) == rules.HIDDEN_IN_COMMAND
    assert rules.refused("run_shell", {"command": "npm install\tx"}) is None
