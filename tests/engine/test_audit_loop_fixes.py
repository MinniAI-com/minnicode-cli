"""Efficiency fixes: stale tool-result eviction, size-driven
compaction, capped summarizer input, one reminder pair at a time, cached-
token accounting, configurable max_tokens. Stream-retry-after-text coverage
lives in test_client_retry.py, alongside the fixtures it already had."""

import io
import json
from types import SimpleNamespace

from rich.console import Console

from minni_code.cli.commands import SessionState, handle_command
from minni_code.core import config as config_module
from minni_code.core.config import Config
from minni_code.engine import agent as agent_mod
from minni_code.engine import compaction
from minni_code.llm.client import MinniClient
from minni_code.safety import AutoApprove


def _cfg(root, **overrides) -> Config:
    return Config(
        provider="fake",
        model=None,
        root=str(root),
        **overrides,
    )


def _console():
    return Console(file=io.StringIO(), force_terminal=False)


def _tool_msg(call_id, content):
    return {"role": "tool", "tool_call_id": call_id, "content": content}


def _assistant_call(call_id, name, args):
    return {
        "role": "assistant",
        "content": None,
        "tool_calls": [
            {
                "id": call_id,
                "type": "function",
                "function": {"name": name, "arguments": json.dumps(args)},
            }
        ],
    }


# --- evict_tool_results ---


def test_evict_only_touches_tool_messages_before_index_over_min_chars():
    messages = [
        {"role": "system", "content": "s"},
        _assistant_call("c1", "read_file", {"path": "big.py"}),
        _tool_msg("c1", "X" * 100),
        _assistant_call("c2", "read_file", {"path": "small.py"}),
        _tool_msg("c2", "Y" * 100),
    ]
    evicted = compaction.evict_tool_results(messages, before_index=3, min_chars=50)

    assert evicted == 1
    assert messages[2]["content"].startswith(compaction.EVICTED_MARKER)
    assert "read_file" in messages[2]["content"] and "big.py" in messages[2]["content"]
    assert messages[4]["content"] == "Y" * 100  # after before_index: untouched, even though long


def test_evict_stub_names_tool_and_main_argument():
    messages = [
        _assistant_call("c1", "run_shell", {"command": "pytest -q"}),
        _tool_msg("c1", "Y" * 2000),
    ]

    compaction.evict_tool_results(messages, before_index=2, min_chars=100)

    stub = messages[1]["content"]
    assert stub.startswith(compaction.EVICTED_MARKER)
    assert "run_shell pytest -q" in stub
    assert "2000 chars" in stub


def test_evict_is_idempotent():
    messages = [
        _assistant_call("c1", "read_file", {"path": "a.py"}),
        _tool_msg("c1", "Z" * 100),
    ]

    first = compaction.evict_tool_results(messages, before_index=2, min_chars=10)
    stub = messages[1]["content"]
    second = compaction.evict_tool_results(messages, before_index=2, min_chars=10)

    assert first == 1
    assert second == 0
    assert messages[1]["content"] == stub


def test_evict_min_chars_zero_disables():
    messages = [
        _assistant_call("c1", "read_file", {"path": "a.py"}),
        _tool_msg("c1", "Z" * 5000),
    ]

    evicted = compaction.evict_tool_results(messages, before_index=2, min_chars=0)

    assert evicted == 0
    assert messages[1]["content"] == "Z" * 5000


# --- run_turn / run_session wiring ---


class _ToolThenDoneClient:
    """Turn 1: one tool call. Turn 2 (a second run_turn on the same
    messages): another tool call, then done."""

    def __init__(self):
        self.n = 0

    def turn_stream(
        self, messages, tools=None, tool_choice="auto", provider=None, model=None, **kwargs
    ):
        self.n += 1
        if self.n == 1:
            yield (
                "done",
                {
                    "message": {
                        "role": "assistant",
                        "content": None,
                        "tool_calls": [
                            {
                                "id": "c2",
                                "type": "function",
                                "function": {
                                    "name": "read_file",
                                    "arguments": json.dumps({"path": "current.py"}),
                                },
                            }
                        ],
                    },
                    "finish_reason": "tool_calls",
                    "usage": {"input_tokens": 5, "output_tokens": 1},
                },
            )
        else:
            yield (
                "done",
                {
                    "message": {"role": "assistant", "content": "done", "tool_calls": None},
                    "finish_reason": "stop",
                    "usage": {"input_tokens": 5, "output_tokens": 1},
                },
            )


def test_run_turn_evicts_previous_turns_result_but_not_current(tmp_path):
    (tmp_path / "current.py").write_text("X" * 300, encoding="utf-8")
    cfg = _cfg(tmp_path, evict_tool_results_over=50)
    messages = [
        {"role": "system", "content": "s"},
        {"role": "user", "content": "turn 1"},
        _assistant_call("c1", "read_file", {"path": "old.py"}),
        _tool_msg("c1", "OLD" * 100),
        {"role": "assistant", "content": "done", "tool_calls": None},
    ]
    usage = {"input_tokens": 0, "output_tokens": 0}

    agent_mod.run_turn(
        _console(), cfg, _ToolThenDoneClient(), AutoApprove(), messages, usage, "turn 2"
    )

    old_result = messages[3]
    assert old_result["content"].startswith(compaction.EVICTED_MARKER)
    assert "read_file" in old_result["content"] and "old.py" in old_result["content"]

    new_msg = next(m for m in messages if m.get("tool_call_id") == "c2")
    assert not new_msg["content"].startswith(compaction.EVICTED_MARKER)
    assert "X" * 50 in new_msg["content"]  # this turn's own result survives intact


def test_run_session_resume_evicts_stale_tool_results_once(monkeypatch, tmp_path):
    cfg = _cfg(tmp_path, evict_tool_results_over=50)
    resume = {
        "id": "20260101-000000",
        "usage": {"input_tokens": 1, "output_tokens": 1},
        "messages": [
            {"role": "system", "content": "STALE"},
            {"role": "user", "content": "earlier"},
            _assistant_call("c1", "read_file", {"path": "a.py"}),
            _tool_msg("c1", "OLD" * 100),
            {"role": "assistant", "content": "ok", "tool_calls": None},
        ],
    }

    class _Finisher:
        def turn_stream(
            self, messages, tools=None, tool_choice="auto", provider=None, model=None, **kwargs
        ):
            yield (
                "done",
                {
                    "message": {"role": "assistant", "content": "done", "tool_calls": None},
                    "finish_reason": "stop",
                    "usage": {"input_tokens": 1, "output_tokens": 1},
                },
            )

    monkeypatch.setattr(agent_mod, "DirectClient", lambda *a, **k: _Finisher())

    code = agent_mod.run_session(cfg, one_shot="go", resume=resume, save_sessions=False)

    assert code == 0
    # resume["messages"] holds the same dict objects run_session mutated in place.
    stale_tool_msg = resume["messages"][3]
    assert stale_tool_msg["content"].startswith(compaction.EVICTED_MARKER)


# --- compaction triggers: size first, count only as a fallback ---


def _messages(n: int) -> list[dict]:
    """Exactly n messages: a system message, then alternating user/assistant
    turns -- every even index is a safe "user" cut boundary for compact()."""
    messages = [{"role": "system", "content": "sys"}]
    i = 0
    while len(messages) < n:
        messages.append({"role": "user", "content": f"q{i}"})
        if len(messages) < n:
            messages.append({"role": "assistant", "content": f"a{i}", "tool_calls": None})
        i += 1
    return messages[:n]


class _SummaryClient:
    def __init__(self):
        self.calls = 0

    def turn(self, messages, tools=None, provider=None, model=None):
        self.calls += 1
        return {
            "message": {"role": "assistant", "content": "summary", "tool_calls": None},
            "finish_reason": "stop",
            "usage": {"input_tokens": 3, "output_tokens": 1},
        }


def _compact_state(tmp_path, messages, **cfg_overrides):
    return SessionState(
        console=_console(),
        cfg=_cfg(tmp_path, **cfg_overrides),
        client=_SummaryClient(),
        auto=AutoApprove(),
        messages=messages,
        session_usage={"input_tokens": 0, "output_tokens": 0},
    )


def test_below_compact_at_tokens_with_known_context_does_not_compact(tmp_path):
    state = _compact_state(tmp_path, _messages(60), compact_at_tokens=60_000)
    state.stats["context_tokens"] = 1_000  # known, well below the threshold

    agent_mod._maybe_compact(state)

    assert state.client.calls == 0
    assert len(state.messages) == 60


def test_zero_context_uses_the_estimated_size_not_the_message_count(tmp_path):
    # 153 messages of about 30k tokens used to be compacted on their count alone. With no
    # measured size, the history's estimated size decides.
    state = _compact_state(tmp_path, _messages(121), compact_at_tokens=60_000)
    state.stats["context_tokens"] = 0  # the last call reported no usage at all
    before = len(state.messages)

    agent_mod._maybe_compact(state)

    assert state.client.calls == 0
    assert len(state.messages) == before


def test_size_trigger_forces_compaction_below_message_count_threshold(tmp_path):
    # Only 10 messages -- nowhere near should_compact's threshold -- but the
    # measured context is over compact_at_tokens, so the size trigger must
    # still fire and pass force=True through to compact().
    state = _compact_state(tmp_path, _messages(10), compact_at_tokens=500)
    state.stats["context_tokens"] = 1_000

    agent_mod._maybe_compact(state)

    assert state.client.calls == 1
    # The ENVIRONMENT turn compaction puts back is not history; count the rest.
    head = compaction.head_length(state.messages)
    assert head == 3 and len(state.messages) - head < 10 - 1


# --- summarizer input cap ---


def test_summarizer_caps_a_long_tool_result():
    to_summarize = [_tool_msg("c1", "z" * 5000)]

    text = compaction._flatten_for_summary(to_summarize)

    assert text == f"tool result: {'z' * 800} [...]"


# --- one reminder pair at a time ---


class _ToolLoopThenStop:
    """Keeps calling the same tool for `turns` rounds, then stops."""

    def __init__(self, turns: int):
        self.turns = turns
        self.n = 0

    def turn_stream(
        self, messages, tools=None, tool_choice="auto", provider=None, model=None, **kwargs
    ):
        self.n += 1
        if self.n <= self.turns:
            yield (
                "done",
                {
                    "message": {
                        "role": "assistant",
                        "content": None,
                        "tool_calls": [
                            {
                                "id": f"c{self.n}",
                                "type": "function",
                                # a different path each round: identical
                                # calls 3 in a row are now caught as a stuck
                                # model, which is not what this test is about
                                "function": {
                                    "name": "list_dir",
                                    "arguments": f'{{"path": "d{self.n}"}}',
                                },
                            }
                        ],
                    },
                    "finish_reason": "tool_calls",
                    "usage": {"input_tokens": 1, "output_tokens": 1},
                },
            )
        else:
            yield (
                "done",
                {
                    "message": {"role": "assistant", "content": "done", "tool_calls": None},
                    "finish_reason": "stop",
                    "usage": {"input_tokens": 1, "output_tokens": 1},
                },
            )


def test_every_reminder_pair_stays_where_it_was(tmp_path, monkeypatch):
    # Deleting an earlier pair from the middle ended the provider's cached prefix there (seen
    # on a free Nemotron run), so history only grows; a pair is a few hundred characters.
    from minni_code.memory.loader import ALL_REMINDERS

    # A message that changed files: a read-only one gets no reminder.
    monkeypatch.setattr(agent_mod, "_changed_files_this_turn", lambda stats: True)
    cfg = _cfg(tmp_path, reminder_every=12)
    messages = [{"role": "system", "content": "s"}]
    stats = {}
    # The listed folders exist: a round where every call fails now counts toward the
    # failure streak (agent.FAILURE_STOP_AFTER), which is not what this test is about.
    for i in range(1, 30):
        (tmp_path / f"d{i}").mkdir()

    agent_mod.run_turn(
        _console(),
        cfg,
        _ToolLoopThenStop(24),
        AutoApprove(),
        messages,
        {"input_tokens": 0, "output_tokens": 0},
        "go",
        None,
        stats,
    )

    reminders = [m for m in messages if m["role"] == "user" and m["content"] in ALL_REMINDERS]
    noted = [m for m in messages if m["role"] == "assistant" and m["content"] == "Noted."]
    assert len(reminders) == 2  # after tool turns 12 and 24
    assert len(noted) == 2


# --- cached-token accounting ---


def test_accumulate_usage_sums_cached_tokens_across_calls():
    usage = {"input_tokens": 0, "output_tokens": 0}

    agent_mod._accumulate_usage(
        usage, {"input_tokens": 10, "output_tokens": 2, "cache_read_input_tokens": 300}
    )
    agent_mod._accumulate_usage(
        usage, {"input_tokens": 10, "output_tokens": 2, "cache_read_input_tokens": 300}
    )

    assert usage["cached_input_tokens"] == 600


def test_accumulate_usage_tolerates_a_dict_without_the_cache_field():
    usage = {"input_tokens": 0, "output_tokens": 0}

    agent_mod._accumulate_usage(usage, {"input_tokens": 5, "output_tokens": 1})

    assert usage == {"input_tokens": 5, "output_tokens": 1}


def test_cost_command_shows_cached_tokens(tmp_path):
    state = SessionState(
        console=_console(),
        cfg=_cfg(tmp_path),
        client=None,
        auto=AutoApprove(),
        messages=[{"role": "system", "content": "s"}],
        session_usage={"input_tokens": 100, "output_tokens": 20, "cached_input_tokens": 600},
    )

    handle_command("/cost", state)

    assert "600 cached" in state.console.file.getvalue()


# --- max_tokens: 16384 default, configurable, clamped ---


def test_turn_stream_payload_defaults_to_16384(monkeypatch):
    c = MinniClient()
    seen = {}

    def fake_stream_once(payload):
        seen["payload"] = payload
        yield ("done", {"message": {"content": "x"}, "finish_reason": "stop"})

    monkeypatch.setattr(c, "_stream_once", fake_stream_once)

    list(c.turn_stream([{"role": "user", "content": "hi"}]))

    assert seen["payload"]["max_tokens"] == 16_384


def test_turn_stream_payload_honors_configured_max_tokens(monkeypatch):
    c = MinniClient()
    seen = {}

    def fake_stream_once(payload):
        seen["payload"] = payload
        yield ("done", {"message": {"content": "x"}, "finish_reason": "stop"})

    monkeypatch.setattr(c, "_stream_once", fake_stream_once)

    list(c.turn_stream([{"role": "user", "content": "hi"}], max_tokens=8_000))

    assert seen["payload"]["max_tokens"] == 8_000


def _config_args(**overrides):
    base = dict(backend_url=None, api_key=None, provider=None, model=None)
    base.update(overrides)
    return SimpleNamespace(**base)


def test_config_clamps_max_tokens_to_the_16384_ceiling(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".minnicode.json").write_text(json.dumps({"max_tokens": 100_000}), encoding="utf-8")

    cfg = config_module.load_config(_config_args())

    assert cfg.max_tokens == 16_384


def test_config_clamps_max_tokens_to_the_256_floor(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".minnicode.json").write_text(json.dumps({"max_tokens": 10}), encoding="utf-8")

    cfg = config_module.load_config(_config_args())

    assert cfg.max_tokens == 256


def test_on_claude_a_finished_turn_is_never_rewritten(tmp_path):
    # The claude provider resumes one Claude conversation: rewriting an earlier result would
    # make the next step start a new conversation and write it all again.
    (tmp_path / "current.py").write_text("X" * 300, encoding="utf-8")
    cfg = _cfg(tmp_path, evict_tool_results_over=50)
    cfg.provider = "claude"
    messages = [
        {"role": "system", "content": "s"},
        {"role": "user", "content": "turn 1"},
        _assistant_call("c1", "read_file", {"path": "old.py"}),
        _tool_msg("c1", "OLD" * 100),
        {"role": "assistant", "content": "done", "tool_calls": None},
    ]
    before = [dict(m) for m in messages]

    agent_mod.run_turn(
        _console(),
        cfg,
        _ToolThenDoneClient(),
        AutoApprove(),
        messages,
        {"input_tokens": 0, "output_tokens": 0},
        "turn 2",
    )

    assert messages[: len(before)] == before  # history only grew


def test_on_claude_reminders_are_appended_and_none_is_dropped(tmp_path, monkeypatch):
    from minni_code.memory.loader import ALL_REMINDERS

    # A message that changed files: a read-only one gets no reminder.
    monkeypatch.setattr(agent_mod, "_changed_files_this_turn", lambda stats: True)
    cfg = _cfg(tmp_path, reminder_every=12)
    cfg.provider = "claude"
    # The listed folders exist: a round where every call fails now counts toward the
    # failure streak (agent.FAILURE_STOP_AFTER), which is not what this test is about.
    for i in range(1, 30):
        (tmp_path / f"d{i}").mkdir()
    messages = [{"role": "system", "content": "s"}]
    seen = []

    class _Watch(_ToolLoopThenStop):
        def turn_stream(self, msgs, *a, **kw):
            seen.append([dict(m) for m in msgs])
            yield from super().turn_stream(msgs, *a, **kw)

    agent_mod.run_turn(
        _console(),
        cfg,
        _Watch(24),
        AutoApprove(),
        messages,
        {"input_tokens": 0, "output_tokens": 0},
        "go",
        None,
        {},
    )

    assert sum(1 for m in messages if m["role"] == "user" and m["content"] in ALL_REMINDERS) == 2
    for prev, nxt in zip(seen, seen[1:], strict=False):
        assert nxt[: len(prev)] == prev  # every request extends the one before
