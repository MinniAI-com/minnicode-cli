"""A turn that fails part way keeps the person's message and every finished step, closes the
open one and says so; "continue" then reaches a model that knows both. A turn that failed before
anything finished rolls back to where it began, not to the newest user message, and a mid-turn
summary is always kept. Offline: scripted clients, no provider."""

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
from minni_code.tools import shell, todo
from tests.cases import each_case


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
        if isinstance(step, dict):  # a reply as the provider sent it, broken or cut
            yield ("done", step)
            return
        if step is None:  # a stream that ends with nothing
            return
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
    # The summary holds the earlier turn and the request, so it stays, and so do the steps
    # that finished after it.
    at = next(i for i, m in enumerate(messages) if "summarized mid-task" in str(m["content"]))
    assert "MIDTURN" in messages[at]["content"]
    assert _every_call_has_its_result(messages)
    assert messages[-1]["content"].startswith(agent_mod.FAILED_START)


def test_a_failure_right_after_a_mid_turn_summary_says_the_request_stopped():
    request = {"role": "user", "content": "explore"}
    summary = {"role": "user", "content": "[summarized mid-task] MIDTURN"}
    messages = [{"role": "system", "content": "s"}, summary]

    assert not agent_mod._keep_finished(_console(), messages, request, "why")

    assert messages[1] is summary
    assert messages[2:] == [{"role": "assistant", "content": STOPPED_NOTE, "tool_calls": None}]


def test_a_failure_after_steering_keeps_what_was_typed(tmp_path):
    (tmp_path / "d1").mkdir()
    client = Scripted(
        [[("list_dir", {"path": "d1"})], BackendError("provider down")],
        during={1: lambda: _typed("use pytest")},
    )
    messages = [*_earlier(), {"role": "user", "content": "add tests"}]

    ok = _run_tool_loop(_console(), _cfg(tmp_path), client, AutoApprove(), messages, _usage())

    assert ok is False
    assert messages[:3] == _earlier() and messages[3]["content"] == "add tests"
    assert messages[-2]["content"].startswith(agent_mod.STEER_PREFIX)
    assert "use pytest" in messages[-2]["content"]
    assert messages[-1]["content"].startswith(agent_mod.FAILED_START)


def test_ctrl_c_keeps_what_esc_keeps(tmp_path, monkeypatch):
    """The two keys on the same turn leave the same conversation."""
    left = {}
    for key in (KeyboardInterrupt(), interrupt.Interrupted()):
        root = tmp_path / type(key).__name__
        (root / "d1").mkdir(parents=True)
        client = Scripted(
            [[("list_dir", {"path": "d1"})], key], during={1: lambda: _typed("use pytest")}
        )
        messages, stats = _earlier(), {}
        agent_mod.run_turn(
            _console(), _cfg(root), client, AutoApprove(), messages, _usage(), "go", stats=stats
        )
        assert messages[:3] == _earlier() and messages[3]["content"] == "go"
        assert _every_call_has_its_result(messages)
        left[type(key).__name__] = [(m["role"], m["content"]) for m in messages]
    assert left["KeyboardInterrupt"] == left["Interrupted"]


def test_ctrl_c_part_way_through_a_round_closes_the_open_call(tmp_path, monkeypatch):
    def pressed(root, path):
        raise KeyboardInterrupt()

    monkeypatch.setitem(agent_mod.EXECUTORS, "file_outline", pressed)
    messages = _earlier()
    client = Scripted([[("list_dir", {"path": "."})], [("file_outline", {"path": "a.py"})]])
    agent_mod.run_turn(
        _console(), _cfg(tmp_path), client, AutoApprove(), messages, _usage(), "look"
    )
    assert _every_call_has_its_result(messages)
    assert messages[-2]["content"] == "Interrupted by the user before this finished."

    sent = []
    client.during = {client.calls + 1: lambda: sent.extend(messages)}
    client.script = ["carrying on"]
    agent_mod.run_turn(
        _console(), _cfg(tmp_path), client, AutoApprove(), messages, _usage(), "continue"
    )
    assert [m["content"] for m in sent if m["role"] == "user"][1:] == ["look", "continue"]


def test_ctrl_c_after_the_reply_adds_no_second_reply(tmp_path, monkeypatch):
    def pressed(*a, **k):
        raise KeyboardInterrupt()

    monkeypatch.setattr(agent_mod, "_say_not_saved", pressed)
    messages = _earlier()
    client = Scripted(["Here it is."])
    agent_mod.run_turn(_console(), _cfg(tmp_path), client, AutoApprove(), messages, _usage(), "go")
    assert messages[-1]["content"] == f"Here it is.\n{agent_mod.INTERRUPTED_NOTE}"
    assert [m["role"] for m in messages[-2:]] == ["user", "assistant"]


def test_ctrl_c_after_steering_keeps_both_messages(tmp_path):
    (tmp_path / "d1").mkdir()
    client = Scripted(
        [[("list_dir", {"path": "d1"})], KeyboardInterrupt()],
        during={1: lambda: _typed("use pytest")},
    )
    messages = _earlier()
    console = _console()

    agent_mod.run_turn(console, _cfg(tmp_path), client, AutoApprove(), messages, _usage(), "go")

    said = [m["content"] for m in messages if m["role"] == "user"]
    assert said[1] == "go" and "use pytest" in said[2]
    assert "(sent while working)" in console.file.getvalue()
    assert agent_mod.STOPPED_BY_CTRL_C in console.file.getvalue()
    assert "rolled back" not in console.file.getvalue()


def _every_call_has_its_result(messages) -> bool:
    for i, m in enumerate(messages):
        wanted = [tc["id"] for tc in m.get("tool_calls") or []]
        got = [r.get("tool_call_id") for r in messages[i + 1 : i + 1 + len(wanted)]]
        if wanted != got:
            return False
    return True


def _cut() -> dict:
    call = {"id": "x", "type": "function", "function": {"name": "write_file", "arguments": '{"p'}}
    message = {"role": "assistant", "content": None, "tool_calls": [call]}
    return {"message": message, "finish_reason": "length", "usage": {}}


def _no_calls() -> dict:
    message = {"role": "assistant", "content": None, "tool_calls": None}
    return {"message": message, "finish_reason": "tool_calls", "usage": {}}


def _no_id() -> dict:
    call = {"type": "function", "function": {"name": "list_dir", "arguments": "{}"}}
    message = {"role": "assistant", "content": None, "tool_calls": [call]}
    return {"message": message, "finish_reason": "tool_calls", "usage": {}}


def test_every_failure_part_way_keeps_the_message_and_the_finished_steps(tmp_path, monkeypatch):
    monkeypatch.setattr(shell, "ONE_SHOT", False)

    def check(what, ending):
        todo.clear_todos()
        root = tmp_path / what.replace(" ", "_")
        root.mkdir()
        auto = AutoApprove()
        auto.files = True
        done = [[("write_file", {"path": f"f{i}.py", "content": f"X = {i}\n"})] for i in range(5)]
        client = Scripted([*done, *ending, "carrying on"])
        messages, console = _earlier(), _console()

        agent_mod.run_turn(console, _cfg(root), client, auto, messages, _usage(), "write them")

        assert messages[:3] == _earlier(), what
        assert messages[3]["content"].startswith("write them"), what
        assert sum(m["role"] == "tool" for m in messages) == 5, what
        assert _every_call_has_its_result(messages), what
        note = messages[-1]
        assert note["role"] == "assistant" and not note["tool_calls"], what
        assert note["content"].startswith(agent_mod.FAILED_START), what
        assert agent_mod.KEPT_TURN in console.file.getvalue(), what

        sent = []
        client.during = {client.calls + 1: lambda: sent.extend(messages)}
        client.script = ["carrying on"]
        agent_mod.run_turn(console, _cfg(root), client, auto, messages, _usage(), "continue")
        assert any(str(m["content"]).startswith("write them") for m in sent), what
        assert sum(m["role"] == "tool" for m in sent) == 5, what

    each_case(
        check,
        "what, ending",
        [
            ("provider down", [BackendError("provider down")]),
            ("no answer", [None]),
            ("cut twice", [_cut(), _cut()]),
            ("no calls", [_no_calls(), _no_calls()]),
            ("no id", [_no_id(), _no_id()]),
            ("a bug", [RuntimeError("boom")]),
        ],
    )


def test_a_bug_in_the_middle_of_a_round_closes_the_open_call(tmp_path, monkeypatch):
    monkeypatch.setattr(shell, "ONE_SHOT", False)
    real = agent_mod._execute_tool

    def breaks_on_the_second(console, cfg, auto, name, args, *a, **k):
        if args.get("path") == "d2":
            raise RuntimeError("boom")
        return real(console, cfg, auto, name, args, *a, **k)

    monkeypatch.setattr(agent_mod, "_execute_tool", breaks_on_the_second)
    (tmp_path / "d1").mkdir()
    client = Scripted([[("list_dir", {"path": "d1"}), ("list_dir", {"path": "d2"})]])
    messages, console = _earlier(), _console()

    agent_mod.run_turn(console, _cfg(tmp_path), client, AutoApprove(), messages, _usage(), "look")

    assert _every_call_has_its_result(messages)
    assert messages[-2]["content"] == agent_mod.FAILED_STEP
    assert "this turn stopped: boom" in console.file.getvalue()


def test_a_refused_request_loses_its_last_step_and_nothing_else(tmp_path):
    def check(what, error):
        root = tmp_path / what
        root.mkdir()
        (root / "d1").mkdir()
        client = Scripted(
            [[("list_dir", {"path": "."})], [("list_dir", {"path": "d1"})], error],
            during={2: lambda: _typed("use pytest")},
        )
        messages, console = [*_earlier(), {"role": "user", "content": "add tests"}], _console()

        _run_tool_loop(console, _cfg(root), client, AutoApprove(), messages, _usage())

        assert messages[3]["content"] == "add tests", what
        assert sum(m["role"] == "tool" for m in messages) == 1, what
        assert _every_call_has_its_result(messages), what
        assert "use pytest" in messages[-2]["content"], what
        assert "The last step ran too (list_dir)" in messages[-1]["content"], what
        assert agent_mod.KEPT_BUT_LAST in console.file.getvalue(), what

    each_case(
        check,
        "what, error",
        [
            ("invalid", BackendError("openrouter provider error (HTTP 400) on m: bad content")),
            ("too_large", BackendError("nvidia provider error (HTTP 413) on m")),
            ("declined", BackendError("m declined to answer this request. Nothing was changed.")),
            ("claude", BackendError('Claude error: API Error: 400 {"type":"error"}')),
        ],
    )


def test_a_kept_step_that_breaks_every_later_request_is_taken_out(tmp_path):
    """A bug that comes back with every request: each try takes one step more out, until one
    goes through, instead of a chat that can never be used again."""
    messages, console = _earlier(), _console()
    client = Scripted([[("list_dir", {"path": "."})], RuntimeError("bad step")])
    agent_mod.run_turn(console, _cfg(tmp_path), client, AutoApprove(), messages, _usage(), "look")
    assert sum(m["role"] == "tool" for m in messages) == 1

    down = Scripted([BackendError("provider down")])
    agent_mod.run_turn(console, _cfg(tmp_path), down, AutoApprove(), messages, _usage(), "go on")
    assert sum(m["role"] == "tool" for m in messages) == 1  # not the conversation's fault

    again = Scripted([RuntimeError("bad step")])
    agent_mod.run_turn(console, _cfg(tmp_path), again, AutoApprove(), messages, _usage(), "go on")
    assert not any(m["role"] == "tool" for m in messages)
    assert messages[3]["content"].startswith("look")
    assert messages[-1]["content"].startswith(agent_mod.FAILED_START)


def test_a_failure_before_anything_finished_leaves_the_conversation_as_it_was(tmp_path):
    messages, console = _earlier(), _console()
    client = Scripted([BackendError("provider down")])
    agent_mod.run_turn(console, _cfg(tmp_path), client, AutoApprove(), messages, _usage(), "look")
    assert messages == _earlier() and agent_mod.KEPT_TURN not in console.file.getvalue()


def test_a_failure_after_a_reminder_keeps_the_finished_steps(tmp_path, monkeypatch):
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

    assert reminded  # there was one, and it is not taken for the turn's beginning
    assert messages[:3] == _earlier() and messages[3]["content"] == "look"
    assert sum(m["role"] == "tool" for m in messages) == 2
