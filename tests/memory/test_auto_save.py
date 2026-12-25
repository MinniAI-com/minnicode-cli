"""Memories save without a question, except once the session has read the web or an MCP server: then
every save asks, until /clear (safety.silent_save). Driven through run_turn with a scripted
model."""

import io
import json

from rich.console import Console

from minni_code import safety
from minni_code.core.config import Config
from minni_code.engine import agent as agent_mod
from minni_code.engine import session_life
from minni_code.memory import memorydir
from minni_code.safety import AutoApprove


def _call(i, name, args):
    return {
        "id": f"c{i}",
        "type": "function",
        "function": {"name": name, "arguments": json.dumps(args)},
    }


class _Script:
    """Each turn_stream call answers with the next reply: tool calls, then a final word."""

    def __init__(self, replies):
        self.replies = list(replies)

    def turn_stream(self, messages, tools=None, tool_choice="auto", **kwargs):
        calls = self.replies.pop(0) if self.replies else None
        yield (
            "done",
            {
                "message": {
                    "role": "assistant",
                    "content": "" if calls else "done",
                    "tool_calls": calls,
                },
                "finish_reason": "tool_calls" if calls else "stop",
                "usage": {"input_tokens": 1, "output_tokens": 1},
            },
        )


def _save(i, scope, name):
    return _call(
        i,
        "save_memory",
        {
            "name": name,
            "description": f"{name} desc",
            "type": "note",
            "content": "x",
            "scope": scope,
        },
    )


def _turn(tmp_path, auto, replies, asked):
    console = Console(file=io.StringIO(), force_terminal=False, width=200)

    def answer(*a, **k):
        asked.append(a)
        return "n"

    console.input = answer
    cfg = Config(provider="nvidia", model=None, root=str(tmp_path))
    ok = agent_mod.run_turn(
        console,
        cfg,
        _Script(replies),
        auto,
        [{"role": "system", "content": "s"}],
        {"input_tokens": 0, "output_tokens": 0},
        "go",
    )
    assert ok
    return console.file.getvalue()


def test_after_an_mcp_read_every_save_asks_until_clear(tmp_path):
    """The page stays in the conversation after its message, and a project memory loads into every
    later session, so after a web or MCP read every save asks, for the rest of the session, until
    /clear."""
    auto, asked = AutoApprove(), []
    out = _turn(
        tmp_path,
        auto,
        [
            [_call(1, "mcp_call", {"server": "nothing", "tool": "x", "arguments": {}})],
            [_save(2, "user", "from-page"), _save(3, "project", "a-fact")],
        ],
        asked,
    )
    assert len(asked) == 2  # both asked; both answered "n"
    assert not memorydir.on_demand_dir(str(tmp_path), "user").exists()
    assert "Remembered" not in out

    # The next message read nothing new, but the page is still in the conversation.
    asked.clear()
    _turn(tmp_path, auto, [[_save(4, "project", "later")]], asked)
    assert len(asked) == 1

    # With the guard off (/clear turns it off: tests/engine/test_session_ux.py) saves are silent.
    asked.clear()
    auto.read_outside = False
    out = _turn(tmp_path, auto, [[_save(5, "user", "a_pref")]], asked)
    assert asked == []
    assert "MinniCode's own note for you: a_pref desc" in out
    assert "/forget a-pref removes it" in out  # the saved slug, as /memory lists it


def test_a_resumed_session_that_read_the_web_still_asks():
    messages = [
        {"role": "system", "content": "s"},
        {"role": "assistant", "content": "", "tool_calls": [_call(1, "fetch_url", {"url": "x"})]},
    ]
    assert session_life.read_outside(messages) is True
    assert session_life.read_outside(messages[:1]) is False


def test_every_outside_tool_is_named():
    for name in ("fetch_url", "web_search", "mcp_call", "mcp_tools", "delegate_task"):
        assert safety.reads_outside(name)
    for name in ("read_file", "run_tests", "save_memory", "search_files"):
        assert not safety.reads_outside(name)
