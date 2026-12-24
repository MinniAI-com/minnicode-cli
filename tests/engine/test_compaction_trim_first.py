"""A compaction used to take 71 s, waiting on the chat model for a 400-token summary of a
~30k-token conversation full of failed calls and file reads. The trim now comes first with no
model call; a slow summary falls back to it; the line counts seconds."""

import copy
import io
import json
import threading
import time

from rich.console import Console

from minni_code.cli import ui
from minni_code.cli.commands import SessionState
from minni_code.core.config import Config
from minni_code.engine import agent as agent_mod
from minni_code.engine import compaction


def _walk_history(rounds: int = 35) -> list[dict]:
    """Like a real long session: a few requests, each with many tool rounds, a
    third of them failed calls, the rest large file reads."""
    msgs = [{"role": "system", "content": "sys"}]
    n = 0
    for request in range(4):
        msgs.append({"role": "user", "content": f"request {request}"})
        for _ in range(rounds):
            n += 1
            failed = n % 3 == 0
            name = "search_files" if failed else "read_file"
            msgs.append(
                {
                    "role": "assistant",
                    "content": None,
                    "tool_calls": [
                        {
                            "id": f"c{n}",
                            "type": "function",
                            "function": {"name": name, "arguments": json.dumps({"path": f"f{n}"})},
                        }
                    ],
                }
            )
            content = (
                "Invalid arguments for search_files: an argument's name and value came joined"
                if failed
                else ("line of code\n" * 400)
            )
            msgs.append({"role": "tool", "tool_call_id": f"c{n}", "content": content})
        msgs.append({"role": "assistant", "content": f"answer {request}", "tool_calls": None})
    return msgs


class _Never:
    """A summary model that must not be called."""

    calls = 0

    def turn(self, *a, **kw):
        type(self).calls += 1
        raise AssertionError("the trim alone was enough; no model call expected")


def test_the_trim_alone_gets_such_a_history_under_the_limit_with_no_model_call():
    messages = _walk_history()
    size = compaction.estimated_tokens(messages)
    target = size // 5
    snapshot = copy.deepcopy(messages)

    new, usage = compaction.compact(_Never(), messages, force=True, target_tokens=target)

    assert usage is None and _Never.calls == 0
    assert compaction.estimated_tokens(new) <= target
    assert messages == snapshot  # the history passed in is never changed
    # Failed rounds are gone, and nothing left is a dangling tool result.
    recent = compaction.KEEP_RECENT_MESSAGES
    assert not any("came joined" in str(m.get("content")) for m in new[:-recent])
    ids = {tc["id"] for m in new if m.get("tool_calls") for tc in m["tool_calls"]}
    assert all(m["tool_call_id"] in ids for m in new if m["role"] == "tool")


def test_two_user_messages_never_meet_after_the_trim():
    msgs = [
        {"role": "system", "content": "sys"},
        {"role": "user", "content": "q"},
        {
            "role": "assistant",
            "content": None,
            "tool_calls": [{"id": "x", "function": {"name": "read_file", "arguments": "{}"}}],
        },
        {"role": "tool", "tool_call_id": "x", "content": "Invalid arguments for read_file"},
        {"role": "user", "content": "next"},
        {"role": "assistant", "content": "ok", "tool_calls": None},
    ]
    out = compaction.trim(msgs, len(msgs))
    roles = [m["role"] for m in out]
    assert all(not (a == b == "user") for a, b in zip(roles, roles[1:], strict=False))


class _Slow:
    def __init__(self, seconds):
        self.seconds = seconds

    def turn(self, *a, **kw):
        time.sleep(self.seconds)
        return {"message": {"content": "late summary"}, "usage": None}


def test_a_slow_summary_falls_back_to_the_trim_within_the_time_out():
    messages = _walk_history()
    started = time.monotonic()
    new, usage = compaction.compact(_Slow(5), messages, force=True, target_tokens=1, timeout=0.3)
    assert time.monotonic() - started < 2
    assert usage is None
    assert len(new) < len(messages)
    assert not any("late summary" in str(m.get("content")) for m in new)


def _state(tmp_path, client, messages) -> SessionState:
    cfg = Config(provider="fake", model=None, root=str(tmp_path), compact_at_tokens=2_000)
    state = SessionState(
        console=Console(file=io.StringIO(), force_terminal=False),
        cfg=cfg,
        client=client,
        auto=None,
        messages=messages,
        session_usage={"input_tokens": 0, "output_tokens": 0},
    )
    state.stats["context_tokens"] = 0
    return state


def test_a_background_summary_that_hangs_is_replaced_by_the_trim(tmp_path, monkeypatch):
    monkeypatch.setattr(compaction, "SUMMARY_TIMEOUT_S", 0.5)
    release = threading.Event()

    class _Hang:
        def turn(self, *a, **kw):
            release.wait(10)
            return {"message": {"content": "late"}, "usage": None}

    messages = _walk_history()
    # A target the trim cannot meet: the summary is asked for, and hangs.
    monkeypatch.setattr(agent_mod, "_trim_target", lambda state: 1)
    state = _state(tmp_path, _Hang(), messages)
    before = len(state.messages)
    agent_mod._start_background_compact(state)
    assert state.pending_summary is not None
    started = time.monotonic()
    try:
        assert agent_mod._finish_background_compact(state) is True
    finally:
        release.set()
    assert time.monotonic() - started < 3
    assert len(state.messages) < before
    assert "compacted conversation" in state.console.file.getvalue()


def test_no_measured_size_and_a_small_history_does_not_compact(tmp_path):
    msgs = [{"role": "system", "content": "sys"}]
    for i in range(80):  # 161 messages, a few thousand characters
        msgs += [
            {"role": "user", "content": f"q{i}"},
            {"role": "assistant", "content": f"a{i}", "tool_calls": None},
        ]
    state = _state(tmp_path, _Never(), msgs)
    state.cfg.compact_at_tokens = 60_000
    assert agent_mod._compaction_due(state) is None


def test_the_compacting_line_counts_seconds():
    assert "compacting the conversation... 12s" in ui.compaction_status_text(True, 12.4)
    assert "esc to skip" in ui.compaction_status_text(True, 3)
