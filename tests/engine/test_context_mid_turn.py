"""Context management inside one long message: past half the summary point, old tool
results outside the newest evict_in_turn_after rounds become stubs, and once the context
still passes compact_at_tokens the older rounds are summarized at a round boundary, with
the user's request kept verbatim."""

import io
import json

from rich.console import Console

from minni_code.core.config import Config
from minni_code.engine import agent as agent_mod
from minni_code.engine import compact_timing, compaction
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


class _RoundsClient:
    """Asks for `rounds` read_file calls (big1.py, big2.py, ...), one per backend
    call, then finishes. Every call reports `input_tokens` as its context size. turn() answers the
    summarization call."""

    def __init__(self, rounds, input_tokens=100):
        self.rounds = rounds
        self.input_tokens = input_tokens
        self.calls = 0
        self.summaries = []

    def turn_stream(self, messages, tools=None, tool_choice="auto", **kwargs):
        self.calls += 1
        usage = {"input_tokens": self.input_tokens, "output_tokens": 1}
        if self.calls <= self.rounds:
            call = {
                "id": f"c{self.calls}",
                "type": "function",
                # A different file each round: the same call 3 times in a row
                # trips the loop's repeated-call stop.
                "function": {
                    "name": "read_file",
                    "arguments": json.dumps({"path": f"big{self.calls}.py"}),
                },
            }
            msg = {"role": "assistant", "content": None, "tool_calls": [call]}
            yield ("done", {"message": msg, "finish_reason": "tool_calls", "usage": usage})
        else:
            msg = {"role": "assistant", "content": "done", "tool_calls": None}
            yield ("done", {"message": msg, "finish_reason": "stop", "usage": usage})

    def turn(self, messages, tools=None, **kwargs):
        self.summaries.append(messages)
        return {
            "message": {"role": "assistant", "content": "SUMMARY", "tool_calls": None},
            "usage": {"input_tokens": 1, "output_tokens": 1},
        }


def _run(tmp_path, client, **cfg_overrides):
    for n in range(1, client.rounds + 1):
        (tmp_path / f"big{n}.py").write_text("X" * 400, encoding="utf-8")
    cfg = _cfg(tmp_path, reminder_every=0, **cfg_overrides)
    messages = [{"role": "system", "content": "s"}]
    usage = {"input_tokens": 0, "output_tokens": 0}
    stats = {}
    ok = agent_mod.run_turn(
        _console(), cfg, client, AutoApprove(), messages, usage, "fix big.py", stats=stats
    )
    return ok, messages


def _tool_results(messages):
    return [m for m in messages if m.get("role") == "tool"]


def _history_is_well_formed(messages):
    pending = set()
    for m in messages:
        if m.get("role") == "assistant" and m.get("tool_calls"):
            assert not pending, "a new round started before the last one's results"
            pending = {tc["id"] for tc in m["tool_calls"]}
        elif m.get("role") == "tool":
            pending.discard(m["tool_call_id"])
    assert not pending


def test_old_results_inside_one_message_become_stubs_past_half_the_summary_point(tmp_path):
    # 7 rounds, keep 2, context 600 of a 1,000 point: all but the newest two are stubbed.
    ok, messages = _run(
        tmp_path,
        _RoundsClient(7, input_tokens=600),
        evict_in_turn_after=2,
        evict_tool_results_over=50,
        compact_at_tokens=1_000,
    )
    assert ok
    results = _tool_results(messages)
    assert len(results) == 7
    assert compact_timing.EVICT_AT_SHARE == 0.5
    # Stubbed only when that removes EVICT_MIN_SAVING of the conversation, so the oldest
    # are stubs and the newest two rounds are always whole.
    assert results[0]["content"].startswith(compaction.EVICTED_MARKER)
    assert all("X" * 100 in r["content"] for r in results[5:])
    assert "read_file big1.py" in results[0]["content"]


def test_a_stub_that_saves_little_does_not_rewrite_history(tmp_path):
    # A rewrite that saved a 3.7k-character read cost the cached prefix of
    # everything after it. A long request makes each 400-character result a small share.
    client = _RoundsClient(7, input_tokens=600)
    for n in range(1, 8):
        (tmp_path / f"big{n}.py").write_text("X" * 400, encoding="utf-8")
    cfg = _cfg(
        tmp_path,
        reminder_every=0,
        evict_in_turn_after=2,
        evict_tool_results_over=50,
        compact_at_tokens=1_000,
    )
    messages = [{"role": "system", "content": "s" * 20_000}]
    ok = agent_mod.run_turn(
        _console(), cfg, client, AutoApprove(), messages,
        {"input_tokens": 0, "output_tokens": 0}, "fix big.py", stats={},
    )  # fmt: skip
    assert ok
    assert compact_timing.EVICT_MIN_SAVING == 0.25
    assert not any(
        r["content"].startswith(compaction.EVICTED_MARKER) for r in _tool_results(messages)
    )


def test_a_small_context_is_never_rewritten_so_the_cached_prefix_holds(tmp_path):
    # Stubbing rounds older than 12, four at a time, rewrote history every
    # four calls in a long message; each of those calls kept 50 to 65% of its prefix cached.
    # Under half the summary point nothing is rewritten, however many rounds pass.
    ok, messages = _run(
        tmp_path,
        _RoundsClient(20, input_tokens=400),
        evict_in_turn_after=2,
        evict_tool_results_over=50,
        compact_at_tokens=1_000,
    )
    assert ok
    assert not any(
        r["content"].startswith(compaction.EVICTED_MARKER) for r in _tool_results(messages)
    )


def test_eviction_inside_a_message_can_be_switched_off(tmp_path):
    # The run of the first test above, which stubs its oldest results, with the switch off.
    ok, messages = _run(
        tmp_path,
        _RoundsClient(7, input_tokens=600),
        evict_in_turn_after=0,
        evict_tool_results_over=50,
        compact_at_tokens=1_000,
    )
    assert ok
    assert not any(
        r["content"].startswith(compaction.EVICTED_MARKER) for r in _tool_results(messages)
    )


class _WatchedClient(_RoundsClient):
    """Keeps whether the last call was sent a stub: the end of a turn stubs results too."""

    def turn_stream(self, messages, tools=None, tool_choice="auto", **kwargs):
        self.sent_a_stub = any(
            r["content"].startswith(compaction.EVICTED_MARKER) for r in _tool_results(messages)
        )
        yield from super().turn_stream(messages, tools, tool_choice, **kwargs)


def test_with_a_far_summary_point_old_results_are_stubbed_from_80_000_tokens(tmp_path):
    # Half of the default point is 300,000 tokens, too late to start clearing.
    assert Config.compact_at_tokens == 600_000
    for size, stubbed in ((79_000, False), (81_000, True)):
        client = _WatchedClient(7, input_tokens=size)
        ok, _ = _run(tmp_path, client, evict_tool_results_over=50)
        assert ok and client.sent_a_stub is stubbed, size


def test_a_long_message_over_the_limit_is_summarized_at_a_round_boundary(tmp_path):
    client = _RoundsClient(8, input_tokens=50_000)
    ok, messages = _run(tmp_path, client, compact_at_tokens=10_000)
    assert ok
    assert len(client.summaries) == 1  # the gap stops a summary on every round
    summary = messages[compaction.head_length(messages)]  # after the ENVIRONMENT turn
    assert summary["role"] == "user"
    assert "SUMMARY" in summary["content"]
    assert "The user's current request, verbatim" in summary["content"]
    assert summary["content"].rstrip().endswith("fix big.py")
    nxt = messages[compaction.head_length(messages) + 1]
    assert nxt["role"] == "assistant" and nxt["tool_calls"]
    _history_is_well_formed(messages)
    assert messages[-1]["content"] == "done"


def test_below_the_limit_nothing_is_summarized(tmp_path):
    client = _RoundsClient(8, input_tokens=500)
    ok, messages = _run(tmp_path, client, compact_at_tokens=10_000)
    assert ok
    assert client.summaries == []
    assert messages[1] == {"role": "user", "content": "fix big.py"}


def test_compact_mid_turn_refuses_a_cut_that_is_not_a_round_start():
    messages = [
        {"role": "system", "content": "s"},
        {"role": "user", "content": "task"},
        {"role": "tool", "tool_call_id": "c1", "content": "x"},
    ]
    new, usage = compaction.compact_mid_turn(None, messages, 2, "task")
    assert new is messages and usage is None


class _SizedClient(_RoundsClient):
    """Reports each call's context as the conversation's size (4 characters a token)."""

    def turn_stream(self, messages, tools=None, tool_choice="auto", **kwargs):
        self.input_tokens = len(json.dumps(messages)) // 4
        yield from super().turn_stream(messages, tools, tool_choice, **kwargs)


def test_past_the_summary_point_old_big_reads_are_stubbed_before_any_summary(tmp_path):
    # Whole-file reads pushed a long message past the summary point every
    # few rounds, and each summary kept its last rounds' reads, so it fired again. Stubbing
    # the reads the model already acted on costs no model call and is enough here.
    client = _SizedClient(8)
    for n in range(1, 9):
        (tmp_path / f"big{n}.py").write_text("Y" * 6000, encoding="utf-8")
    cfg = _cfg(tmp_path, reminder_every=0, compact_at_tokens=4_000)
    messages = [{"role": "system", "content": "s"}]
    ok = agent_mod.run_turn(
        _console(), cfg, client, AutoApprove(), messages,
        {"input_tokens": 0, "output_tokens": 0}, "fix big.py", stats={},
    )  # fmt: skip
    assert ok
    assert client.summaries == []
    results = _tool_results(messages)
    assert len(results) == 8
    assert results[0]["content"].startswith(compaction.EVICTED_MARKER)
    assert "Y" * 100 in results[-1]["content"]  # the newest rounds stay whole
    assert Config.evict_in_turn_after == 2
    _history_is_well_formed(messages)
    assert messages[-1]["content"] == "done"


def test_stubbing_old_reads_is_off_on_claude(tmp_path):
    client = _SizedClient(8)
    for n in range(1, 9):
        (tmp_path / f"big{n}.py").write_text("Y" * 6000, encoding="utf-8")
    cfg = _cfg(tmp_path, reminder_every=0, compact_at_tokens=4_000)
    cfg.provider = "claude"
    messages = [{"role": "system", "content": "s"}]
    agent_mod.run_turn(
        _console(), cfg, client, AutoApprove(), messages,
        {"input_tokens": 0, "output_tokens": 0}, "fix big.py", stats={},
    )  # fmt: skip
    assert not any(
        r["content"].startswith(compaction.EVICTED_MARKER) for r in _tool_results(messages)
    )
