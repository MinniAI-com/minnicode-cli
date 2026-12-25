"""A failed or cancelled turn rolls back to where the turn began, not to the newest user
message: a mid-turn summary is kept, and steering, reminders and nudges
go with the rest of the turn. Offline: scripted clients, no provider."""

import io
import json

from rich.console import Console

from minni_code.core import interrupt
from minni_code.core.config import Config
from minni_code.engine import agent as agent_mod
from minni_code.engine.agent import STOPPED_NOTE, _run_tool_loop
from minni_code.llm.client import BackendError
from minni_code.memory.loader import ALL_REMINDERS
from minni_code.safety import AutoApprove
from minni_code.tools import todo


def _console():
    return Console(file=io.StringIO(), force_terminal=False, width=200)


def _cfg(root, **kw) -> Config:
    return Config(provider="fake", model=None, root=str(root), **kw)


def _usage() -> dict:
    return {"input_tokens": 0, "output_tokens": 0}


class Scripted:
    """One script entry per call: a list of (tool, args) for a tool round, a string for a
    reply, an exception to raise. `during[n]` runs while call n streams."""

    def __init__(self, script, during=None, input_tokens=10):
        self.script = list(script)
        self.during = during or {}
        self.calls = 0
        self.input_tokens = input_tokens

    def turn_stream(self, messages, tools=None, tool_choice="auto", provider=None, **kw):
        self.calls += 1
        hook = self.during.get(self.calls)
        if hook:
            hook()
        step = self.script.pop(0) if self.script else "done"
        if isinstance(step, BaseException):
            raise step
        usage = {"input_tokens": self.input_tokens, "output_tokens": 2}
        if isinstance(step, str):
            message = {"role": "assistant", "content": step, "tool_calls": None}
            yield ("done", {"message": message, "finish_reason": "stop", "usage": usage})
            return
        calls = [
            {
                "id": f"c{self.calls}_{j}",
                "type": "function",
                "function": {"name": n, "arguments": json.dumps(a)},
            }
            for j, (n, a) in enumerate(step)
        ]
        message = {"role": "assistant", "content": None, "tool_calls": calls}
        yield ("done", {"message": message, "finish_reason": "tool_calls", "usage": usage})

    def turn(self, messages, tools=None, provider=None, model=None, **kw):
        return {
            "message": {"role": "assistant", "content": "MIDTURN"},
            "usage": {"input_tokens": 100, "output_tokens": 20},
        }


def _earlier():
    return [
        {"role": "system", "content": "s"},
        {"role": "user", "content": "an earlier request"},
        {"role": "assistant", "content": "an earlier answer", "tool_calls": None},
    ]


def _typed(text):
    for ch in text + "\r":
        interrupt.WATCHER._typed(ch)


def test_a_failure_after_a_mid_turn_summary_keeps_the_summary(tmp_path):
    todo.clear_todos()
    for i in range(1, 12):
        (tmp_path / f"d{i}").mkdir()
    rounds = [[("list_dir", {"path": f"d{i}"})] for i in range(1, 10)]
    client = Scripted([*rounds, BackendError("provider down")], input_tokens=5_000)
    messages = [*_earlier(), {"role": "user", "content": "explore"}]

    ok = _run_tool_loop(
        _console(),
        _cfg(tmp_path, compact_at_tokens=100),
        client,
        AutoApprove(),
        messages,
        _usage(),
        stats={},
    )

    assert ok is False
    # The summary holds the earlier turn too, so it stays; the ENVIRONMENT turn came back
    # in front of it.
    summary, note = messages[-2:]
    assert "summarized mid-task" in summary["content"] and "MIDTURN" in summary["content"]
    assert note == {"role": "assistant", "content": STOPPED_NOTE, "tool_calls": None}
    assert not any(m["role"] == "tool" or m.get("tool_calls") for m in messages)


def test_a_failure_after_steering_rolls_back_the_whole_turn(tmp_path):
    (tmp_path / "d1").mkdir()
    client = Scripted(
        [[("list_dir", {"path": "d1"})], BackendError("provider down")],
        during={1: lambda: _typed("use pytest")},
    )
    messages = [*_earlier(), {"role": "user", "content": "add tests"}]

    ok = _run_tool_loop(_console(), _cfg(tmp_path), client, AutoApprove(), messages, _usage())

    assert ok is False
    assert messages == _earlier()


def test_ctrl_c_after_steering_rolls_back_the_whole_turn(tmp_path):
    (tmp_path / "d1").mkdir()
    client = Scripted(
        [[("list_dir", {"path": "d1"})], KeyboardInterrupt()],
        during={1: lambda: _typed("use pytest")},
    )
    messages = _earlier()
    console = _console()

    agent_mod.run_turn(console, _cfg(tmp_path), client, AutoApprove(), messages, _usage(), "go")

    assert messages == _earlier()
    assert "(sent while working)" in console.file.getvalue()
    assert "rolled back to before it" in console.file.getvalue()


def test_a_failure_after_a_reminder_rolls_back_the_whole_turn(tmp_path, monkeypatch):
    # Only a message that changed files gets a reminder.
    monkeypatch.setattr(agent_mod, "_changed_files_this_turn", lambda stats: True)
    reminded = []
    for i in range(1, 3):
        (tmp_path / f"d{i}").mkdir()
    client = Scripted(
        [[("list_dir", {"path": "d1"})], [("list_dir", {"path": "d2"})], BackendError("down")],
        during={3: lambda: reminded.extend(m for m in messages if m["content"] in ALL_REMINDERS)},
    )
    messages = [*_earlier(), {"role": "user", "content": "look"}]

    _run_tool_loop(
        _console(),
        _cfg(tmp_path, reminder_every=1),
        client,
        AutoApprove(),
        messages,
        _usage(),
        stats={},
    )

    assert reminded  # there was one to roll back
    assert messages == _earlier()
