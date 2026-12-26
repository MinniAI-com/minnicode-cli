"""What counts as a failed step: what the tool said, never the first word of its text. Offline:
a scripted model and a real MCP server process."""

import io
import json
import sys
from pathlib import Path

import pytest
from rich.console import Console

from minni_code.core import config as config_module
from minni_code.core import toolresult
from minni_code.core.config import Config
from minni_code.engine import agent, compaction, nudges
from minni_code.mcp import session as mcp_session
from minni_code.safety import AutoApprove
from minni_code.tools import git, github, shell, todo
from tests.cases import each_case
from tests.engine.test_turn_rollback import Scripted

FAKE = str(Path(__file__).parent.parent / "fixtures" / "mcp_fake_server.py")


@pytest.fixture(autouse=True)
def _own_state(monkeypatch):
    monkeypatch.setattr(shell, "ONE_SHOT", False)
    todo.clear_todos()
    mcp_session.reset()
    yield
    mcp_session.reset()


def _turn(root, rounds, said="look around"):
    """One message. Returns whether it ran to its end, its tool messages, the stats, the screen."""
    console = Console(file=io.StringIO(), force_terminal=False, width=200)
    cfg = Config(provider="fake", model=None, root=str(root))
    auto = AutoApprove(root=str(root), auto_mode=True)
    messages, stats = [{"role": "system", "content": "s"}], {}
    usage = {"input_tokens": 0, "output_tokens": 0}
    client = Scripted([*rounds, "Done."])
    ok = agent.run_turn(console, cfg, client, auto, messages, usage, said, stats=stats)
    results = [m for m in messages if m["role"] == "tool"]
    return ok, results, stats, console.file.getvalue()


def test_a_project_with_an_errors_folder_runs_to_the_end(tmp_path):
    for i in range(8):
        path = tmp_path / "errors" / f"e{i}.py"
        path.parent.mkdir(exist_ok=True)
        path.write_text(f"class E{i}:\n    pass\n", encoding="utf-8")
    (tmp_path / "failed.log").write_text("invalid\n", encoding="utf-8")
    rounds = [[("file_outline", {"path": f"errors/e{i}.py"})] for i in range(8)]
    rounds += [
        [("glob", {"pattern": "errors/*.py"})],
        [("list_dir", {"path": "errors"})],
        [("read_file", {"path": "failed.log"})],
    ]

    ok, results, stats, shown = _turn(tmp_path, rounds)

    assert results[0]["content"].startswith("errors/e0.py")  # what the guess was made from
    assert ok and not stats["stopped"], shown
    assert not any(toolresult.message_failed(m) for m in results)
    assert not stats.get("failed_tool_calls")


def test_every_way_a_call_can_fail_is_marked(tmp_path, monkeypatch):
    monkeypatch.setattr(shell, "DEFAULT_TIMEOUT", 1)
    sleep = f'"{sys.executable}" -c "import time; time.sleep(30)"'

    def check(call, failed):
        _ok, results, _stats, _shown = _turn(tmp_path, [[call]])
        assert toolresult.message_failed(results[0]) is failed, results[0]["content"]

    each_case(
        check,
        "call, failed",
        [
            (("read_file", {"path": "gone.py"}), True),
            (("read_file", {"nope": 1}), True),
            (("write_file", {"path": ".env", "content": "x"}), True),
            (("no_such_tool", {}), True),
            (("run_shell", {"command": sleep, "timeout": 1}), True),
            (("mcp_call", {"server": "nobody", "tool": "x"}), True),
            (("ask_user", {"question": ""}), True),
            (("manage_memory", {"action": "nonsense"}), True),
            (("switch_model", {}), True),
            (("delegate_task", {"task": ""}), True),
            # A command that ran and ended with an error did run: the model reads its output.
            (("run_shell", {"command": "exit 3"}), False),
            (("list_dir", {"path": "."}), False),
            (("minnicode_state", {"what": "setup"}), False),
        ],
    )


def test_a_failing_server_ends_the_turn_like_any_other_tool(tmp_path):
    """Six calls that all fail, by the server's own word or for want of the tool."""
    spec = {"command": sys.executable, "args": [FAKE], "description": "a fake server"}
    config_module.USER_CONFIG_PATH.write_text(
        json.dumps({"mcp_servers": {"fake": spec}}), encoding="utf-8"
    )
    for tool in ("fail", "no_such_tool"):
        calls = [
            [("mcp_call", {"server": "fake", "tool": tool, "arguments": {"n": i}})]
            for i in range(9)
        ]
        ok, results, stats, shown = _turn(tmp_path, calls)
        assert not ok and len(results) == nudges.FAILURE_STOP_AFTER, (tool, shown)
        assert all(toolresult.message_failed(m) for m in results), tool
        assert stats["stopped"].startswith("Stopped: the last"), tool


def test_a_push_that_failed_may_be_sent_again_after_other_work(tmp_path, monkeypatch):
    """git's own "failed" is a failure now, and the same call is right after a pull."""
    pushes = []

    def push(root):
        pushes.append(root)
        failed = len(pushes) == 1
        return toolresult.ended("git push failed (exit 1): behind" if failed else "ok", failed)

    monkeypatch.setitem(agent.EXECUTORS, "git_push", push)
    again, pull = [("git_push", {})], [("run_shell", {"command": "echo pulled"})]
    _ok, results, _stats, _shown = _turn(tmp_path, [again, again, pull, again])

    said = [m["content"] for m in results]
    assert said[0].startswith("git push failed") and toolresult.message_failed(results[0])
    assert said[1].startswith("Refused: not run")  # nothing has changed: not sent again
    assert said[3].startswith("ok") and len(pushes) == 2


def test_git_and_github_say_that_they_failed(tmp_path, monkeypatch):
    class Bad:
        returncode, stdout, stderr = 1, "", "no"

    monkeypatch.setattr(github, "_pr_precheck", lambda root: None)
    monkeypatch.setattr(github, "_current_branch", lambda root: "b")
    monkeypatch.setattr(github, "_run_gh", lambda *a, **k: Bad())
    assert toolresult.failed(github.pr_create(str(tmp_path), "t"))
    monkeypatch.setattr(git, "_refuse_hostile_config", lambda root: None)
    monkeypatch.setattr(git, "_current_branch", lambda root: "b")
    monkeypatch.setattr(git, "_run_git", lambda *a, **k: Bad())
    assert toolresult.failed(git.git_checkout_branch(str(tmp_path), "b"))


def test_compaction_drops_only_the_rounds_that_failed():
    def round_(call_id, result):
        call = {"id": call_id, "type": "function"}
        call["function"] = {"name": "glob", "arguments": "{}"}
        return [
            {"role": "assistant", "content": None, "tool_calls": [call]},
            toolresult.message(call_id, result),
        ]

    messages = [
        {"role": "system", "content": "s"},
        {"role": "user", "content": "go"},
        *round_("a", "errors/a.py"),
        *round_("b", toolresult.Failure("no such folder")),
        {"role": "assistant", "content": "done"},
        {"role": "user", "content": "next"},
    ]
    kept = compaction.trim(messages, len(messages) - 1)
    assert [m["content"] for m in kept if m["role"] == "tool"] == ["errors/a.py"]
