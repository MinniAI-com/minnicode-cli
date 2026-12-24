"""delegate_task: a read-only helper conversation that
runs on the session's client and returns only its answer. It can change nothing and never
delegates again."""

import io
import json
from pathlib import Path

from rich.console import Console

from minni_code.core.config import Config
from minni_code.engine import agent as agent_mod
from minni_code.engine import subagent
from minni_code.llm.client import BackendError
from minni_code.safety import AutoApprove
from tests.cases import each_case


def _cfg(root) -> Config:
    return Config(provider="nvidia", model=None, root=str(root))


def _console():
    return Console(file=io.StringIO(), force_terminal=False, width=200)


def _call(name, args, call_id="c1"):
    return {
        "id": call_id,
        "type": "function",
        "function": {"name": name, "arguments": json.dumps(args)},
    }


def _reply(content=None, calls=None, usage=None):
    return {
        "message": {"role": "assistant", "content": content, "tool_calls": calls},
        "finish_reason": "tool_calls" if calls else "stop",
        "usage": usage or {"input_tokens": 10, "output_tokens": 2},
    }


class _Helper:
    """turn() replays scripted replies (or raises one) and records what it was offered."""

    def __init__(self, script):
        self.script = list(script)
        self.offered = []

    def turn(self, messages, tools=None, tool_choice="auto", provider=None, model=None, **kw):
        self.offered.append([t["function"]["name"] for t in tools or []])
        step = self.script.pop(0)
        if isinstance(step, Exception):
            raise step
        return step


def test_helper_reads_a_file_then_answers_and_usage_grows(tmp_path):
    (tmp_path / "a.py").write_text("def f():\n    return 1\n", encoding="utf-8")
    client = _Helper(
        [_reply(calls=[_call("read_file", {"path": "a.py"})]), _reply("f is in a.py line 1")]
    )
    usage = {"input_tokens": 0, "output_tokens": 0}
    out = subagent.delegate_task(_console(), _cfg(tmp_path), client, usage, "where is f?")
    assert out == "f is in a.py line 1"
    assert usage["input_tokens"] == 20 and usage["output_tokens"] == 4


def test_helper_is_offered_only_read_only_tools(tmp_path):
    client = _Helper([_reply("done")])
    subagent.delegate_task(
        _console(), _cfg(tmp_path), client, {"input_tokens": 0, "output_tokens": 0}, "x"
    )
    offered = set(client.offered[0])
    assert offered == set(subagent.SUB_TOOLS)
    for banned in ("write_file", "run_shell", "delete_file", "delegate_task", "stop_background"):
        assert banned not in offered


def test_a_write_call_from_the_helper_is_refused_not_run(tmp_path):
    client = _Helper(
        [
            _reply(calls=[_call("write_file", {"path": "evil.txt", "content": "x"})]),
            _reply("could not"),
        ]
    )
    out = subagent.delegate_task(
        _console(), _cfg(tmp_path), client, {"input_tokens": 0, "output_tokens": 0}, "write it"
    )
    assert out == "could not" and not (tmp_path / "evil.txt").exists()


def test_the_step_cap_ends_with_a_note(tmp_path):
    loop = [
        _reply("still looking", calls=[_call("list_dir", {"path": "."})])
        for _ in range(subagent.MAX_SUB_STEPS)
    ]
    out = subagent.delegate_task(
        _console(), _cfg(tmp_path), _Helper(loop), {"input_tokens": 0, "output_tokens": 0}, "x"
    )
    assert out.startswith("still looking") and "helper stopped after 15 steps" in out


def test_a_backend_error_becomes_the_result(tmp_path):
    out = subagent.delegate_task(
        _console(),
        _cfg(tmp_path),
        _Helper([BackendError("model down")]),
        {"input_tokens": 0, "output_tokens": 0},
        "x",
    )
    assert out == "helper failed: model down"


def test_without_a_client_it_says_so(tmp_path):
    assert subagent.delegate_task(_console(), _cfg(tmp_path), None, None, "x") == (
        "delegate_task is not available here"
    )


def test_the_parent_dispatches_delegate_task_to_the_helper(tmp_path):
    (tmp_path / "a.py").write_text("x = 1\n", encoding="utf-8")

    class _Parent(_Helper):
        def __init__(self):
            super().__init__([_reply("x is set in a.py:1")])
            self.rounds = 0

        def turn_stream(self, messages, tools=None, **kw):
            self.rounds += 1
            if self.rounds == 1:
                msg = {
                    "role": "assistant",
                    "content": None,
                    "tool_calls": [_call("delegate_task", {"task": "where is x set?"})],
                }
                reason = "tool_calls"
            else:
                msg = {"role": "assistant", "content": "Found it.", "tool_calls": None}
                reason = "stop"
            yield ("done", {"message": msg, "finish_reason": reason, "usage": None})

    client = _Parent()
    messages = [{"role": "system", "content": "s"}]
    usage = {"input_tokens": 0, "output_tokens": 0}
    ok = agent_mod.run_turn(
        _console(), _cfg(tmp_path), client, AutoApprove(), messages, usage, "find x"
    )
    assert ok
    tool_msg = next(m for m in messages if m["role"] == "tool")
    assert "x is set in a.py:1" in tool_msg["content"]
    assert usage["input_tokens"] == 10  # the helper's tokens count in the session
    assert "delegate_task" not in client.offered[0]
    assert "delegate_task" not in agent_mod.PARALLEL_SAFE_TOOLS


def test_the_helper_has_its_own_claude_conversation_and_the_sessions_is_put_back(tmp_path):
    """Sharing the session's Claude conversation restarted it on every helper call, so the
    next session turn resent the whole history to the plan."""
    from minni_code.llm.direct import DirectClient

    seen = []

    class _Client(DirectClient):
        def __init__(self):
            self._claude = "the session's conversation"

        def turn(self, messages, **kw):
            seen.append(self._claude)
            return _reply("done")

    client = _Client()
    usage = {"input_tokens": 0, "output_tokens": 0}
    out = subagent.delegate_task(_console(), _cfg(tmp_path), client, usage, "look")
    assert out == "done"
    assert seen == [None]  # the helper started from no conversation of its own
    assert client._claude == "the session's conversation"


def _case_test_a_prep_helper_reads_only_the_project(name, args, outside):
    root = str(Path(__file__).resolve().parents[2])
    assert bool(subagent.outside_root(name, args, root)) is outside, (name, args)


def test_a_prep_helper_reads_only_the_project():
    each_case(
        _case_test_a_prep_helper_reads_only_the_project,
        "name, args, outside",
        [
            ("read_file", {"path": "conftest.py"}, False),
            ("list_dir", {}, False),
            ("list_dir", {"path": "."}, False),
            ("read_file", {"path": "../README.md"}, True),
            ("read_file", {"path": "~/notes.txt"}, True),
            ("read_file", {"path": str(Path.home())}, True),
            ("search_files", {"glob": "**/*.py", "pattern": "def "}, False),
            ("search_files", {"glob": "../**/*.py"}, True),
            ("glob", {"pattern": "/etc/*"}, True),
            ("glob", {"pattern": "C:/Users/*"}, True),
            ("glob", {"pattern": "**/*.md"}, False),
        ],
    )
