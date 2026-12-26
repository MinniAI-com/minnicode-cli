"""Token saving in tool calling that holds for any model. Measured on Claude Haiku: the tool
lines of every call went from 2,908 to 2,368 tokens (Claude's own count)."""

import argparse
import io
import json

from rich.console import Console

from minni_code.core import config as config_module
from minni_code.engine import agent
from minni_code.llm import claudecli
from minni_code.safety import AutoApprove
from minni_code.tools.schemas import CORE_TOOLS, TOOL_SCHEMAS, load_tools_schema


def _core():
    return [t for t in TOOL_SCHEMAS if t["function"]["name"] in CORE_TOOLS] + [
        load_tools_schema(TOOL_SCHEMAS)
    ]


def test_tool_lines_are_smaller_than_the_json_schema_they_replace():
    tools = _core()
    old = "\n".join(
        f"- {t['function']['name']}: {t['function']['description']}\n  "
        + json.dumps(t["function"]["parameters"], separators=(",", ":"))
        for t in tools
    )
    assert len(claudecli._tool_lines(tools)) < 0.85 * len(old)


def _session(tmp_path, monkeypatch):
    (tmp_path / "proj").mkdir()
    (tmp_path / "proj" / "a.txt").write_text("alpha\n")
    monkeypatch.chdir(tmp_path / "proj")
    return config_module.load_config(argparse.Namespace(), notes_in_home=True)


def _round(cfg, messages, stats, *calls, auto=None):
    tool_calls = [
        {"id": f"c{len(messages)}-{i}", "function": {"name": n, "arguments": json.dumps(a)}}
        for i, (n, a) in enumerate(calls)
    ]
    messages.append({"role": "assistant", "content": "", "tool_calls": tool_calls})
    agent._run_tool_calls(
        Console(file=io.StringIO()),
        cfg,
        auto or AutoApprove(root=cfg.root),
        messages,
        tool_calls,
        None,
        stats,
        None,
        [],
    )
    return [m["content"] for m in messages[-len(calls) :]]


def test_the_same_read_twice_in_a_message_is_not_sent_again(tmp_path, monkeypatch):
    cfg = _session(tmp_path, monkeypatch)
    messages, stats = [], {}
    first, second = _round(
        cfg, messages, stats, ("list_dir", {"path": "."}), ("list_dir", {"path": "."})
    )
    assert "a.txt" in first and second == agent.SAME_READ
    (third,) = _round(cfg, messages, stats, ("list_dir", {"path": "."}))
    assert third == agent.SAME_READ and stats["reads_reused"] == 2
    (other,) = _round(cfg, messages, stats, ("read_file", {"path": "a.txt"}))
    assert "alpha" in other  # another read runs as ever


def test_a_change_in_between_runs_the_read_again(tmp_path, monkeypatch):
    cfg = _session(tmp_path, monkeypatch)
    messages, stats, auto = [], {}, AutoApprove(root=cfg.root)
    _round(cfg, messages, stats, ("read_file", {"path": "a.txt"}), auto=auto)
    monkeypatch.setattr(agent, "confirm_action", lambda *a, **k: True)
    _round(cfg, messages, stats, ("write_file", {"path": "a.txt", "content": "beta\n"}), auto=auto)
    (again,) = _round(cfg, messages, stats, ("read_file", {"path": "a.txt"}))
    assert "beta" in again


def test_a_result_no_longer_in_the_conversation_runs_the_read_again(tmp_path, monkeypatch):
    cfg = _session(tmp_path, monkeypatch)
    messages, stats = [], {}
    _round(cfg, messages, stats, ("read_file", {"path": "a.txt"}))
    messages[-1]["content"] = "[evicted]"  # compaction or eviction rewrote it
    (again,) = _round(cfg, messages, stats, ("read_file", {"path": "a.txt"}))
    assert "alpha" in again


class _ListsOnce:
    """Every message: list the folder, then reply."""

    def __init__(self):
        self.calls = 0

    def turn_stream(self, messages, tools=None, **kw):
        self.calls += 1
        call = {"id": f"c{self.calls}", "type": "function"}
        call["function"] = {"name": "list_dir", "arguments": '{"path": "."}'}
        calls = [call] if self.calls % 2 else None
        message = {"role": "assistant", "content": None if calls else "ok", "tool_calls": calls}
        finish = "tool_calls" if calls else "stop"
        yield ("done", {"message": message, "finish_reason": finish, "usage": None})


def test_a_new_message_starts_with_no_reads_kept(tmp_path, monkeypatch):
    cfg = _session(tmp_path, monkeypatch)
    client, messages, stats = _ListsOnce(), [{"role": "system", "content": "s"}], {}
    for text in ("what is here?", "and now?"):
        console = Console(file=io.StringIO())
        agent.run_turn(console, cfg, client, AutoApprove(), messages, {}, text, stats=stats)
    first, second = [m["content"] for m in messages if m["role"] == "tool"]
    assert "a.txt" in first and second == first
