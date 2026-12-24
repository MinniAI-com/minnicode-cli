"""In one session, 15 of 59 calls repeated, word for word, a call that had
already failed in the same message. A repeat is answered from the first failure with no tool
run; after a tool fails twice in a message its result names other tools; a read-only message
gets no standing-rules reminder."""

import io

import pytest
from rich.console import Console

from minni_code.core.config import Config
from minni_code.engine import agent as agent_mod
from minni_code.memory import REMINDERS
from minni_code.safety import AutoApprove


@pytest.fixture(autouse=True)
def _no_not_verified_question(monkeypatch):
    """These tests script every model reply of a turn; the "not verified" question
    (tests/engine/test_kimiracers_loop.py) would take one more."""
    from minni_code.engine import agent as _agent

    monkeypatch.setattr(_agent, "_unverified_due", lambda stats, reply: False)


def _cfg(root, **overrides) -> Config:
    return Config(provider="fake", model=None, root=str(root), **overrides)


class _Script:
    """Sends the scripted rounds of tool calls, then a plain answer."""

    def __init__(self, rounds):
        self.rounds = rounds
        self.n = 0

    def turn_stream(self, messages, tools=None, tool_choice="auto", **kwargs):
        self.n += 1
        if self.n <= len(self.rounds):
            calls = [
                {
                    "id": f"c{self.n}_{i}",
                    "type": "function",
                    "function": {"name": n, "arguments": a},
                }
                for i, (n, a) in enumerate(self.rounds[self.n - 1])
            ]
            message = {"role": "assistant", "content": None, "tool_calls": calls}
            finish = "tool_calls"
        else:
            message = {"role": "assistant", "content": "done", "tool_calls": None}
            finish = "stop"
        usage = {"input_tokens": 1, "output_tokens": 1}
        yield ("done", {"message": message, "finish_reason": finish, "usage": usage})


def _run(tmp_path, client, monkeypatch, **cfg):
    ran = []
    real = agent_mod._invoke_tool

    def counting(c, name, args, origin=None, **more):
        ran.append(name)
        return real(c, name, args, origin, **more)

    monkeypatch.setattr(agent_mod, "_invoke_tool", counting)
    messages = [{"role": "system", "content": "s"}]
    stats: dict = {}
    agent_mod.run_turn(
        Console(file=io.StringIO(), force_terminal=False),
        _cfg(tmp_path, **cfg),
        client,
        AutoApprove(),
        messages,
        {"input_tokens": 0, "output_tokens": 0},
        "go",
        None,
        stats,
    )
    return messages, stats, ran


# The real value was lost (the pattern's name took the path's value), so no repair is made.
BROKEN = '{"path": "C:\\\\a.py", "patternC:\\\\a.py": ""}'


def test_a_repeat_of_a_failed_call_is_refused_without_running(tmp_path, monkeypatch):
    (tmp_path / "a.py").write_text("x = 1\n", encoding="utf-8")
    client = _Script([[("search_files", BROKEN)], [("search_files", BROKEN)]])
    messages, stats, ran = _run(tmp_path, client, monkeypatch)

    results = [m["content"] for m in messages if m["role"] == "tool"]
    assert len(results) == 2
    assert results[0].startswith("Invalid arguments for search_files")
    assert results[1].startswith("Refused: not run. This exact call already failed")
    assert "Invalid arguments for search_files" in results[1]
    assert stats["repeats_refused"] == 1
    # Each call reached the tool step at most once; the repeat never did.
    assert ran.count("search_files") <= 1


def test_a_second_failure_names_other_tools(tmp_path, monkeypatch):
    client = _Script(
        [
            [("read_file", '{"path": "missing1.py"}')],
            [("read_file", '{"path": "missing2.py"}')],
        ]
    )
    messages, _, _ = _run(tmp_path, client, monkeypatch)
    results = [m["content"] for m in messages if m["role"] == "tool"]
    assert "Instead:" not in results[0]
    assert "read_file has failed 2 times in this message. Instead: list_dir" in results[1]


def test_a_new_message_may_try_the_call_again(tmp_path, monkeypatch):
    client = _Script([[("read_file", '{"path": "late.py"}')]])
    messages, stats, _ = _run(tmp_path, client, monkeypatch)
    assert stats["failed_calls_this_turn"]
    (tmp_path / "late.py").write_text("y = 2\n", encoding="utf-8")
    client2 = _Script([[("read_file", '{"path": "late.py"}')]])
    agent_mod.run_turn(
        Console(file=io.StringIO(), force_terminal=False),
        _cfg(tmp_path),
        client2,
        AutoApprove(),
        messages,
        {"input_tokens": 0, "output_tokens": 0},
        "again",
        None,
        stats,
    )
    last = [m["content"] for m in messages if m["role"] == "tool"][-1]
    assert "y = 2" in last


def test_a_read_only_message_gets_no_reminder(tmp_path, monkeypatch):
    for i in range(1, 5):
        (tmp_path / f"d{i}").mkdir()
    client = _Script([[("list_dir", f'{{"path": "d{i}"}}')] for i in range(1, 5)])
    messages, _, _ = _run(tmp_path, client, monkeypatch, reminder_every=2)
    assert not any(m["role"] == "user" and m["content"] == REMINDERS for m in messages)


def test_a_write_says_no_read_back_is_needed(tmp_path):
    from minni_code.tools import fs

    out = fs.write_file(str(tmp_path), "report.md", "a\nb\n")
    assert out.startswith("Wrote 4 bytes to report.md (2 lines), exactly as sent;")
    assert "no need to read it back" in out
