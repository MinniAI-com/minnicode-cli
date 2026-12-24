"""The loop spends the key's daily requests carefully: read-only calls in one reply
run side by side, the key's daily count is kept and shown, a spent key is reported
at once, and the todo list survives a summary."""

import io
import json
import threading

import pytest
from rich.console import Console

from minni_code.cli import ui
from minni_code.core.config import Config
from minni_code.engine import agent as agent_mod
from minni_code.engine import compaction
from minni_code.llm import client as client_mod
from minni_code.llm import requests_today
from minni_code.llm.client import BackendError, MinniClient
from minni_code.safety import AutoApprove
from minni_code.tools import todo


def _cfg(root, **overrides) -> Config:
    return Config(
        provider="fake",
        model=None,
        root=str(root),
        **overrides,
    )


def _console():
    return Console(file=io.StringIO(), force_terminal=False)


def _call(i, name, args):
    return {
        "id": f"c{i}",
        "type": "function",
        "function": {"name": name, "arguments": json.dumps(args)},
    }


# ---- parallel read-only calls


def test_several_reads_in_one_reply_run_side_by_side_and_keep_their_order(tmp_path, monkeypatch):
    for n in range(3):
        (tmp_path / f"f{n}.py").write_text(f"content {n}", encoding="utf-8")
    barrier = threading.Barrier(3, timeout=5)
    real_read = agent_mod.EXECUTORS["read_file"]

    def read_together(root, **kw):
        barrier.wait()  # only passes if all three run at the same time
        return real_read(root, **kw)

    monkeypatch.setitem(agent_mod.EXECUTORS, "read_file", read_together)
    calls = [_call(n, "read_file", {"path": f"f{n}.py"}) for n in range(3)]
    messages = []
    agent_mod._run_tool_calls(
        _console(), _cfg(tmp_path), AutoApprove(), messages, calls, None, {}, set(), []
    )
    assert [m["tool_call_id"] for m in messages] == ["c0", "c1", "c2"]
    assert all(f"content {n}" in messages[n]["content"] for n in range(3))


def test_a_risky_call_between_reads_keeps_them_in_order(tmp_path, monkeypatch):
    (tmp_path / "a.py").write_text("old", encoding="utf-8")
    order = []
    real_read = agent_mod.EXECUTORS["read_file"]
    monkeypatch.setitem(
        agent_mod.EXECUTORS,
        "read_file",
        lambda root, **kw: order.append("read") or real_read(root, **kw),
    )
    calls = [
        _call(0, "read_file", {"path": "a.py"}),
        _call(1, "write_file", {"path": "a.py", "content": "new"}),
        _call(2, "read_file", {"path": "a.py"}),
    ]
    messages = []
    agent_mod._run_tool_calls(
        _console(), _cfg(tmp_path), AutoApprove(files=True), messages, calls, None, {}, set(), []
    )
    assert "old" in messages[0]["content"]
    assert "new" in messages[2]["content"]


def test_the_git_tools_never_run_in_parallel():
    assert "git_status" not in agent_mod.PARALLEL_SAFE_TOOLS
    assert "run_tests" not in agent_mod.PARALLEL_SAFE_TOOLS
    assert "run_shell" not in agent_mod.PARALLEL_SAFE_TOOLS


# ---- the key's daily count


def test_counter_counts_per_key_and_starts_over_each_utc_day(tmp_path):
    day = ["2026-10-11"]
    a = requests_today.RequestCounter(tmp_path, "key-a", 50, today=lambda: day[0])
    b = requests_today.RequestCounter(tmp_path, "key-b", 50, today=lambda: day[0])
    a.record()
    a.record()
    b.record()
    assert (a.used(), b.used()) == (2, 1)
    assert a.label() == "OpenRouter 2/50 today"
    assert "key-a" not in (tmp_path / requests_today.FILE_NAME).read_text()
    day[0] = "2026-10-12"
    assert a.used() == 0


def test_counter_trusts_openrouter_when_it_says_the_day_is_over(tmp_path):
    c = requests_today.RequestCounter(tmp_path, "k", 50)
    c.record()
    c.mark_spent()
    assert c.snapshot() == {"day_used": 50, "day_limit": 50}


def test_counter_fails_open_on_a_bad_file(tmp_path):
    (tmp_path / requests_today.FILE_NAME).write_text("{not json", encoding="utf-8")
    c = requests_today.RequestCounter(tmp_path, "k", 50)
    assert c.used() == 0
    c.record()
    assert c.used() == 1


def test_no_key_or_no_limit_means_no_count(tmp_path):
    assert requests_today.RequestCounter(tmp_path, "", 50).snapshot() is None
    assert requests_today.RequestCounter(tmp_path, "k", 0).label() == ""


class _Resp:
    def __init__(self, status, body=None, headers=None):
        self.status_code = status
        self._body = body if body is not None else {"message": {}, "finish_reason": "stop"}
        self.headers = headers or {}
        self.text = json.dumps(self._body)

    def json(self):
        return self._body


def _hooked(counter, outcomes):
    c = MinniClient(counter=counter, sleep=lambda s: None)

    def turn_once(payload):
        item = outcomes.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    c._turn_once = turn_once
    return c


def test_client_counts_answered_calls_only(tmp_path):
    counter = requests_today.RequestCounter(tmp_path, "k", 50)
    c = _hooked(
        counter,
        [BackendError("openrouter provider error (HTTP 503)"), {"provider": "openrouter"}],
    )
    c.turn([{"role": "user", "content": "hi"}])
    assert counter.used() == 1


def test_a_spent_key_is_reported_at_once_with_its_reset_and_the_top_up(tmp_path):
    counter = requests_today.RequestCounter(tmp_path, "k", 50)
    c = _hooked(
        counter,
        [BackendError("daily free request limit on this OpenRouter key spent", retry_after=7200.0)],
    )
    with pytest.raises(BackendError) as exc_info:
        c.turn([{"role": "user", "content": "hi"}])
    text = str(exc_info.value)
    assert text.startswith(client_mod.BUDGET_EXHAUSTED_PREFIX)
    assert "~2 hours" in text and "$10" in text
    assert counter.used() == 50


class _CountingClient:
    """Reads a different file each call, forever; carries a request counter."""

    def __init__(self, counter):
        self.counter = counter
        self.calls = 0

    def turn_stream(self, messages, tools=None, tool_choice="auto", **kwargs):
        self.calls += 1
        self.counter.record()
        msg = {
            "role": "assistant",
            "content": None,
            "tool_calls": [_call(self.calls, "list_dir", {"path": f"d{self.calls}"})],
        }
        yield ("done", {"message": msg, "finish_reason": "tool_calls", "usage": None})


def test_the_loop_warns_once_and_stops_at_the_checkpoint_near_the_daily_limit(tmp_path):
    for n in range(1, 40):
        (tmp_path / f"d{n}").mkdir()
    counter = requests_today.RequestCounter(tmp_path / "home", "k", 27)
    client = _CountingClient(counter)
    console = _console()
    ok = agent_mod.run_turn(
        console,
        _cfg(tmp_path, reminder_every=0),
        client,
        AutoApprove(),
        [{"role": "system", "content": "s"}],
        {"input_tokens": 0, "output_tokens": 0},
        "explore",
        stats={},
    )
    out = console.file.getvalue()
    assert not ok
    # One warning: here the first check already finds 2 left, so it is the last one.
    warnings = out.count("model requests on this key are used") + out.count(
        "model requests are left today"
    )
    assert warnings == 1
    assert "close to today's free-tier limit (25/27" in out
    assert client.calls == agent_mod.MAX_TOOL_TURNS


# ---- todos survive a summary


class _Summarizer:
    def turn(self, messages, tools=None, **kwargs):
        return {
            "message": {"role": "assistant", "content": "SUMMARY", "tool_calls": None},
            "usage": None,
        }


def test_compaction_keeps_the_todo_list_in_the_summary(tmp_path):
    todo.update_todos(str(tmp_path), [{"text": "fix parser", "status": "in_progress"}])
    try:
        messages = [{"role": "system", "content": "s"}]
        for n in range(compaction.COMPACT_AFTER_MESSAGES + 2):
            role = "user" if n % 2 == 0 else "assistant"
            messages.append({"role": role, "content": f"m{n}", "tool_calls": None})
        agent_mod._compact_in_place(
            _console(),
            _cfg(tmp_path),
            _Summarizer(),
            messages,
            {"input_tokens": 0, "output_tokens": 0},
            {},
        )
        summary = messages[compaction.head_length(messages)]["content"]
        assert "SUMMARY" in summary
        assert "[>] fix parser" in summary
    finally:
        todo.clear_todos()


def test_several_writes_in_one_reply_all_run_in_that_round(tmp_path):
    # The rules ask the model to write the
    # independent files of a package in one reply; the loop runs every call in the reply,
    # in order, with nothing serialized across model requests.
    calls = [
        _call(n, "write_file", {"path": f"pkg/f{n}.py", "content": f"x = {n}\n"}) for n in range(3)
    ]
    messages = []
    agent_mod._run_tool_calls(
        _console(), _cfg(tmp_path), AutoApprove(files=True), messages, calls, None, {}, set(), []
    )
    assert [m["tool_call_id"] for m in messages] == ["c0", "c1", "c2"]
    assert all(
        (tmp_path / "pkg" / f"f{n}.py").read_text(encoding="utf-8") == f"x = {n}\n"
        for n in range(3)
    )
    assert not any(ui.looks_like_tool_failure(m["content"]) for m in messages)
