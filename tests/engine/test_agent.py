import io
import json

from rich.console import Console

from minni_code.core.config import Config
from minni_code.engine.agent import (
    MAX_AUTO_CONTINUES,
    MAX_TOOL_TURNS,
    TOTAL_TOOL_TURNS_CEILING,
    _run_tool_loop,
)
from minni_code.llm.client import BackendError
from minni_code.safety import AutoApprove


def _console():
    # Wide enough that rich never wraps a long error message mid-word --
    # narrower defaults made a substring assertion fail on a wrap that split
    # a word in two with no space at the join (test_session_ux.py already
    # uses this same width for the same reason).
    return Console(file=io.StringIO(), force_terminal=False, width=200)


def _cfg(root) -> Config:
    return Config(provider="fake", model=None, root=str(root))


def _usage() -> dict:
    return {"input_tokens": 0, "output_tokens": 0}


class _InfiniteToolClient:
    """A model that keeps asking for safe tool calls, forever -- a different
    path each time (real one-call-at-a-time work on a multi-file task, the
    kind of session this cap was tuned against), so this must
    never look like the oscillation-hardening's repeated-call pattern."""

    def __init__(self):
        self.call_count = 0

    def turn_stream(
        self, messages, tools=None, tool_choice="auto", provider=None, model=None, **kwargs
    ):
        self.call_count += 1
        yield (
            "done",
            {
                "message": {
                    "role": "assistant",
                    "content": None,
                    "tool_calls": [
                        {
                            "id": f"call_{self.call_count}",
                            "type": "function",
                            "function": {
                                "name": "list_dir",
                                "arguments": json.dumps({"path": f"dir_{self.call_count}"}),
                            },
                        }
                    ],
                },
                "finish_reason": "tool_calls",
                "usage": {"input_tokens": 10, "output_tokens": 2},
            },
        )


class _OneShotClient:
    """Streams its text in fragments, then finishes -- deliberately omits
    "usage" to also cover that a missing key doesn't break accumulation."""

    def turn_stream(
        self, messages, tools=None, tool_choice="auto", provider=None, model=None, **kwargs
    ):
        yield ("text", "do")
        yield ("text", "ne")
        yield (
            "done",
            {
                "message": {"role": "assistant", "content": "done", "tool_calls": None},
                "finish_reason": "stop",
            },
        )


class _AlwaysFailingToolClient:
    """A model that keeps asking for a tool that doesn't exist, forever, with
    different arguments each time so the per-call repeated-call check does
    not fire first -- this is the error-based failure MAX_TOOL_TURNS exists
    to catch. Every batch has zero successful calls, so this must stop at the
    first checkpoint, never spending the auto-continue budget on it."""

    def __init__(self, vary_args=True):
        self.call_count = 0
        self.vary_args = vary_args

    def turn_stream(
        self, messages, tools=None, tool_choice="auto", provider=None, model=None, **kwargs
    ):
        self.call_count += 1
        args = json.dumps({"n": self.call_count}) if self.vary_args else "{}"
        yield (
            "done",
            {
                "message": {
                    "role": "assistant",
                    "content": None,
                    "tool_calls": [
                        {
                            "id": f"call_{self.call_count}",
                            "type": "function",
                            "function": {"name": "not_a_real_tool", "arguments": args},
                        }
                    ],
                },
                "finish_reason": "tool_calls",
                "usage": {"input_tokens": 10, "output_tokens": 2},
            },
        )


def test_identical_failing_call_stops_after_the_nudge_not_the_checkpoint(tmp_path):
    console = _console()
    client = _AlwaysFailingToolClient(vary_args=False)
    messages = [{"role": "user", "content": "loop forever"}]

    ok = _run_tool_loop(console, _cfg(tmp_path), client, AutoApprove(), messages, _usage())

    assert ok is False
    assert client.call_count == 4
    assert "repeated again after a nudge" in console.file.getvalue()


def _make_dirs_for_infinite_client(tmp_path, count=None):
    # _InfiniteToolClient's varied list_dir paths (dir_1, dir_2, ...) must
    # genuinely exist, or every call fails and batch_made_progress never
    # goes True -- these tests are about the progress/ceiling machinery,
    # not fs.list_dir's own error path.
    for i in range(1, (count or TOTAL_TOOL_TURNS_CEILING) + 1):
        (tmp_path / f"dir_{i}").mkdir()


def test_tool_loop_keeps_going_past_max_turns_while_making_progress(tmp_path):
    # A model doing real, succeeding one-call-per-turn work no
    # longer gets stopped at the first MAX_TOOL_TURNS checkpoint -- it used
    # to, which is exactly what a real saved session on nemotron hit.
    _make_dirs_for_infinite_client(tmp_path)
    console = _console()
    client = _InfiniteToolClient()
    messages = [{"role": "user", "content": "loop forever"}]

    _run_tool_loop(console, _cfg(tmp_path), client, AutoApprove(), messages, _usage())

    assert client.call_count == TOTAL_TOOL_TURNS_CEILING
    out = console.file.getvalue()
    assert f"{TOTAL_TOOL_TURNS_CEILING}-tool-call ceiling" in out
    # one auto-continue note per batch boundary crossed
    assert out.count("Still working...") == MAX_AUTO_CONTINUES


def test_tool_loop_stops_after_the_failure_streak_when_every_call_fails(tmp_path):
    # A run of rounds that all fail is caught by the failure streak (a nudge after
    # FAILURE_NUDGE_AFTER, a stop after FAILURE_STOP_AFTER), long before the 25-call checkpoint.
    from minni_code.engine.agent import FAILURE_NUDGE_AFTER, FAILURE_STOP_AFTER

    console = _console()
    client = _AlwaysFailingToolClient()
    messages = [{"role": "user", "content": "loop forever"}]

    ok = _run_tool_loop(console, _cfg(tmp_path), client, AutoApprove(), messages, _usage())

    assert ok is False
    assert client.call_count == FAILURE_STOP_AFTER < MAX_TOOL_TURNS
    nudges = [m for m in messages if m["role"] == "user" and "all failed" in m["content"]]
    assert len(nudges) == 1 and f"last {FAILURE_NUDGE_AFTER} rounds" in nudges[0]["content"]
    out = console.file.getvalue()
    assert "rounds of tool calls all failed" in out
    assert "still working" not in out  # never printed the auto-continue note


def test_tool_loop_conversation_preserved_after_hitting_cap(tmp_path):
    messages = [{"role": "user", "content": "loop forever"}]

    _run_tool_loop(
        _console(), _cfg(tmp_path), _InfiniteToolClient(), AutoApprove(), messages, _usage()
    )

    # the cap stops the loop, it doesn't discard what happened so far
    assert len(messages) > 1
    assert messages[0] == {"role": "user", "content": "loop forever"}


def test_tool_loop_stops_normally_when_model_finishes(tmp_path):
    console = _console()
    messages = [{"role": "user", "content": "hi"}]

    _run_tool_loop(console, _cfg(tmp_path), _OneShotClient(), AutoApprove(), messages, _usage())

    assert "done" in console.file.getvalue()
    assert messages[-1] == {"role": "assistant", "content": "done", "tool_calls": None}


def test_tool_loop_accumulates_usage_across_calls(tmp_path):
    _make_dirs_for_infinite_client(tmp_path)
    session_usage = _usage()
    messages = [{"role": "user", "content": "loop forever"}]

    _run_tool_loop(
        _console(), _cfg(tmp_path), _InfiniteToolClient(), AutoApprove(), messages, session_usage
    )

    # one client.turn_stream() call per tool round trip, all the way to the
    # ceiling since every call succeeds, each contributing 10 in / 2 out
    assert session_usage["input_tokens"] == 10 * TOTAL_TOOL_TURNS_CEILING
    assert session_usage["output_tokens"] == 2 * TOTAL_TOOL_TURNS_CEILING


def test_tool_loop_missing_usage_in_response_does_not_crash(tmp_path):
    # _OneShotClient deliberately omits "usage" entirely -- older/partial
    # responses shouldn't break accumulation, just contribute nothing.
    session_usage = _usage()
    messages = [{"role": "user", "content": "hi"}]

    _run_tool_loop(
        _console(), _cfg(tmp_path), _OneShotClient(), AutoApprove(), messages, session_usage
    )

    assert session_usage == {"input_tokens": 0, "output_tokens": 0}


def _tool_call_response(call_id="call_1", name="list_dir", args='{"path": "."}', **overrides):
    message = {
        "role": "assistant",
        "content": None,
        "tool_calls": [
            {"id": call_id, "type": "function", "function": {"name": name, "arguments": args}}
        ],
    }
    if call_id is None:
        del message["tool_calls"][0]["id"]
    if name is None:
        del message["tool_calls"][0]["function"]["name"]
    payload = {
        "message": message,
        "finish_reason": "tool_calls",
        "usage": {"input_tokens": 10, "output_tokens": 2},
    }
    payload.update(overrides)
    return payload


class _FailsOnSecondCallClient:
    """First call succeeds with a real tool call; second call fails -- the
    same shape as a rate-limit/timeout hitting mid tool-loop, which is
    normal operating behavior for the free-tier providers this targets."""

    def __init__(self):
        self.call_count = 0

    def turn_stream(
        self, messages, tools=None, tool_choice="auto", provider=None, model=None, **kwargs
    ):
        self.call_count += 1
        if self.call_count == 1:
            yield ("done", _tool_call_response())
        else:
            raise BackendError("simulated rate limit")


def test_tool_loop_backend_error_on_turn_2_rolls_back_entire_failed_exchange(tmp_path):
    # Regression test for the bug where messages.pop() on a mid-loop failure
    # only removed the last message (a tool result), orphaning the
    # assistant tool_calls message before it and permanently corrupting the
    # session -- every OpenAI-compatible provider rejects an unpaired
    # tool_calls message on the next request.
    messages = [{"role": "user", "content": "do something"}]

    _run_tool_loop(
        _console(), _cfg(tmp_path), _FailsOnSecondCallClient(), AutoApprove(), messages, _usage()
    )

    assert messages == []


class _TruncatedToolCallClient:
    """finish_reason == "length" while tool_calls is non-empty -- the
    response was cut off by the token limit mid tool-call."""

    def turn_stream(
        self, messages, tools=None, tool_choice="auto", provider=None, model=None, **kwargs
    ):
        response = _tool_call_response(
            args='{"path": "x.py", "content": "incompl', finish_reason="length"
        )
        yield ("done", response)


def test_tool_loop_discards_response_truncated_mid_tool_call(tmp_path):
    console = _console()
    messages = [{"role": "user", "content": "write a big file"}]
    session_usage = _usage()

    ok = _run_tool_loop(
        console, _cfg(tmp_path), _TruncatedToolCallClient(), AutoApprove(), messages, session_usage
    )

    # first cut: one nudge to redo it smaller; second cut: discarded entirely,
    # not left as a broken assistant tool_calls message, and rolled back to
    # before the user turn like every other failure path
    assert ok is False
    assert messages == []
    out = console.file.getvalue()
    assert "asking the model to redo it as a smaller step" in out
    assert "discarding it" in out
    # tokens were genuinely spent on both attempts even though neither was usable
    assert session_usage == {"input_tokens": 20, "output_tokens": 4}


class _CutThenSmallerClient:
    """First reply cut off mid write_file; after the nudge, a small edit_file
    that completes, then a normal stop."""

    def __init__(self):
        self.call_count = 0
        self.seen_nudge = False

    def turn_stream(
        self, messages, tools=None, tool_choice="auto", provider=None, model=None, **kwargs
    ):
        self.call_count += 1
        if self.call_count == 1:
            yield (
                "done",
                _tool_call_response(
                    args='{"path": "x.py", "content": "incompl', finish_reason="length"
                ),
            )
            return
        if self.call_count == 2:
            self.seen_nudge = any(
                m["role"] == "user" and "smaller step" in (m.get("content") or "") for m in messages
            )
            yield ("done", _tool_call_response(args='{"path": "."}', name="list_dir"))
            return
        yield (
            "done",
            {
                "message": {"role": "assistant", "content": "done", "tool_calls": None},
                "finish_reason": "stop",
                "usage": {"input_tokens": 10, "output_tokens": 2},
            },
        )


def test_tool_loop_recovers_when_the_redo_after_a_length_cut_fits(tmp_path):
    console = _console()
    client = _CutThenSmallerClient()
    messages = [{"role": "user", "content": "write a big file"}]

    ok = _run_tool_loop(console, _cfg(tmp_path), client, AutoApprove(), messages, _usage())

    assert ok is True
    assert client.call_count == 3
    assert client.seen_nudge
    # the cut reply never entered history as a tool_calls message
    assert not any(
        m.get("tool_calls") and "incompl" in json.dumps(m["tool_calls"]) for m in messages
    )
    assert messages[-1] == {"role": "assistant", "content": "done", "tool_calls": None}


class _TextCutThenContinueClient:
    def __init__(self):
        self.call_count = 0

    def turn_stream(
        self, messages, tools=None, tool_choice="auto", provider=None, model=None, **kwargs
    ):
        self.call_count += 1
        if self.call_count == 1:
            yield (
                "done",
                {
                    "message": {"role": "assistant", "content": "part one,", "tool_calls": None},
                    "finish_reason": "length",
                    "usage": {"input_tokens": 10, "output_tokens": 2},
                },
            )
            return
        yield (
            "done",
            {
                "message": {"role": "assistant", "content": "part two.", "tool_calls": None},
                "finish_reason": "stop",
                "usage": {"input_tokens": 10, "output_tokens": 2},
            },
        )


def test_text_reply_cut_by_the_output_limit_is_continued_once(tmp_path):
    console = _console()
    client = _TextCutThenContinueClient()
    messages = [{"role": "user", "content": "explain"}]

    ok = _run_tool_loop(console, _cfg(tmp_path), client, AutoApprove(), messages, _usage())

    assert ok is True
    assert client.call_count == 2
    contents = [m.get("content") for m in messages if m["role"] == "assistant"]
    assert contents == ["part one,", "part two."]
    assert "asking it to continue" in console.file.getvalue()


def test_accumulate_usage_tracks_hidden_reasoning_tokens_only_when_reported():
    from minni_code.engine.agent import _accumulate_usage

    usage = {"input_tokens": 0, "output_tokens": 0}
    _accumulate_usage(usage, {"input_tokens": 23, "output_tokens": 24})
    assert "reasoning_tokens" not in usage
    _accumulate_usage(usage, {"input_tokens": 23, "output_tokens": 24, "reasoning_tokens": 21})
    _accumulate_usage(usage, {"input_tokens": 1, "output_tokens": 1})
    assert usage == {"input_tokens": 47, "output_tokens": 49, "reasoning_tokens": 21}


class _MissingIdToolCallClient:
    """Always malformed, no branching -- proves the retry-once behavior
    still falls through to the existing rollback when the retry doesn't
    help either."""

    def __init__(self):
        self.call_count = 0

    def turn_stream(
        self, messages, tools=None, tool_choice="auto", provider=None, model=None, **kwargs
    ):
        self.call_count += 1
        yield ("done", _tool_call_response(call_id=None))


def test_tool_loop_discards_turn_with_tool_call_missing_id(tmp_path):
    # Previously a bare KeyError on tc["id"] that crashed the whole CLI.
    # With no id there's no safe way to pair a tool result to it, so the
    # whole turn is discarded rather than guessed at.
    console = _console()
    client = _MissingIdToolCallClient()
    messages = [{"role": "user", "content": "list files"}]

    ok = _run_tool_loop(console, _cfg(tmp_path), client, AutoApprove(), messages, _usage())

    assert ok is False
    assert messages == []
    assert "malformed tool call" in console.file.getvalue().lower()
    # one retry attempt happened before falling through to the rollback
    assert client.call_count == 2


class _MissingIdThenValidClient:
    """First response has a tool call with no id (malformed, retry-eligible
    per agent.py's two named cases); the retry is well-formed."""

    def __init__(self):
        self.call_count = 0

    def turn_stream(
        self, messages, tools=None, tool_choice="auto", provider=None, model=None, **kwargs
    ):
        self.call_count += 1
        if self.call_count == 1:
            yield ("done", _tool_call_response(call_id=None))
        else:
            yield (
                "done",
                {
                    "message": {"role": "assistant", "content": "ok", "tool_calls": None},
                    "finish_reason": "stop",
                },
            )


def test_tool_loop_retries_once_on_missing_id_then_succeeds(tmp_path):
    console = _console()
    client = _MissingIdThenValidClient()
    messages = [{"role": "user", "content": "hi"}]

    ok = _run_tool_loop(console, _cfg(tmp_path), client, AutoApprove(), messages, _usage())

    assert ok is True
    assert client.call_count == 2
    assert "retrying the backend call once" in console.file.getvalue()
    assert messages[-1] == {"role": "assistant", "content": "ok", "tool_calls": None}


class _MissingNameThenDoneClient:
    """First response has a tool call with no function name; second
    response finishes normally -- proves a malformed call degrades to a
    tool-result message the model can react to, rather than crashing."""

    def __init__(self):
        self.call_count = 0

    def turn_stream(
        self, messages, tools=None, tool_choice="auto", provider=None, model=None, **kwargs
    ):
        self.call_count += 1
        if self.call_count == 1:
            yield ("done", _tool_call_response(name=None))
        else:
            yield (
                "done",
                {
                    "message": {"role": "assistant", "content": "ok", "tool_calls": None},
                    "finish_reason": "stop",
                },
            )


def test_tool_loop_handles_tool_call_missing_function_name_without_crashing(tmp_path):
    # Previously a bare KeyError on tc["function"]["name"].
    console = _console()
    messages = [{"role": "user", "content": "hi"}]

    _run_tool_loop(
        console, _cfg(tmp_path), _MissingNameThenDoneClient(), AutoApprove(), messages, _usage()
    )

    tool_msgs = [m for m in messages if m["role"] == "tool"]
    assert len(tool_msgs) == 1
    assert "missing function name" in tool_msgs[0]["content"].lower()
    assert messages[-1] == {"role": "assistant", "content": "ok", "tool_calls": None}


class _EmptyToolCallsClient:
    """finish_reason says "tool_calls" but the list itself is empty --
    seen from some OpenAI-compatible free-tier quirks. Always malformed, no
    branching -- proves the retry-once behavior still falls through to the
    existing rollback when the retry doesn't help either."""

    def __init__(self):
        self.call_count = 0

    def turn_stream(
        self, messages, tools=None, tool_choice="auto", provider=None, model=None, **kwargs
    ):
        self.call_count += 1
        yield (
            "done",
            {
                "message": {"role": "assistant", "content": None, "tool_calls": []},
                "finish_reason": "tool_calls",
                "usage": {"input_tokens": 1, "output_tokens": 1},
            },
        )


def test_tool_loop_discards_turn_when_tool_calls_signalled_but_empty(tmp_path):
    console = _console()
    client = _EmptyToolCallsClient()
    messages = [{"role": "user", "content": "hi"}]

    ok = _run_tool_loop(console, _cfg(tmp_path), client, AutoApprove(), messages, _usage())

    assert ok is False
    assert messages == []
    assert client.call_count == 2  # one retry attempt before falling through


class _NoCallsSentThenValidClient:
    """First response says finish_reason "tool_calls" but sends none
    (malformed, retry-eligible); the retry is well-formed."""

    def __init__(self):
        self.call_count = 0

    def turn_stream(
        self, messages, tools=None, tool_choice="auto", provider=None, model=None, **kwargs
    ):
        self.call_count += 1
        if self.call_count == 1:
            yield (
                "done",
                {
                    "message": {"role": "assistant", "content": None, "tool_calls": []},
                    "finish_reason": "tool_calls",
                    "usage": {"input_tokens": 1, "output_tokens": 1},
                },
            )
        else:
            yield (
                "done",
                {
                    "message": {"role": "assistant", "content": "ok", "tool_calls": None},
                    "finish_reason": "stop",
                },
            )


def test_tool_loop_retries_once_on_no_calls_sent_then_succeeds(tmp_path):
    console = _console()
    client = _NoCallsSentThenValidClient()
    messages = [{"role": "user", "content": "hi"}]

    ok = _run_tool_loop(console, _cfg(tmp_path), client, AutoApprove(), messages, _usage())

    assert ok is True
    assert client.call_count == 2
    assert "retrying the backend call once" in console.file.getvalue()


class _RouterFallbackClient:
    """Two backend calls, both answered by LLMService's own router fallback
    (a different model than cfg.model, not a session-level switch) -- the
    one-line hint should print exactly once, not again on the second call."""

    def __init__(self):
        self.call_count = 0

    def turn_stream(
        self, messages, tools=None, tool_choice="auto", provider=None, model=None, **kwargs
    ):
        self.call_count += 1
        if self.call_count == 1:
            yield ("done", _tool_call_response(model="recursive/flint-v1.0:free"))
        else:
            yield (
                "done",
                {
                    "message": {"role": "assistant", "content": "done", "tool_calls": None},
                    "finish_reason": "stop",
                    "model": "recursive/flint-v1.0:free",
                },
            )


def test_router_fallback_hint_prints_once_per_session(tmp_path):
    console = _console()
    messages = [{"role": "user", "content": "hi"}]

    _run_tool_loop(
        console, _cfg(tmp_path), _RouterFallbackClient(), AutoApprove(), messages, _usage()
    )

    out = console.file.getvalue()
    assert out.count("was unavailable, answered by recursive/flint-v1.0:free") == 1


# --- auto-continuation hardening: oscillation, budget --------------------


def _tool_call_done(call_count, path, budget=None):
    payload = {
        "message": {
            "role": "assistant",
            "content": None,
            "tool_calls": [
                {
                    "id": f"call_{call_count}",
                    "type": "function",
                    "function": {"name": "list_dir", "arguments": json.dumps({"path": path})},
                }
            ],
        },
        "finish_reason": "tool_calls",
        "usage": {"input_tokens": 10, "output_tokens": 2},
    }
    if budget is not None:
        payload["budget"] = budget
    return payload


class _OscillatingToolClient:
    """The same successful call, every time -- exactly the new failure mode
    oscillation-hardening exists to catch. The old error-based progress
    check alone would have let this run forever, since nothing ever errors."""

    def __init__(self):
        self.call_count = 0

    def turn_stream(
        self, messages, tools=None, tool_choice="auto", provider=None, model=None, **kwargs
    ):
        self.call_count += 1
        yield ("done", _tool_call_done(self.call_count, "."))


def test_identical_tool_call_oscillation_nudges_once_then_stops(tmp_path):
    console = _console()
    client = _OscillatingToolClient()
    messages = [{"role": "user", "content": "loop forever"}]

    ok = _run_tool_loop(console, _cfg(tmp_path), client, AutoApprove(), messages, _usage())

    assert ok is False
    out = console.file.getvalue()
    assert out.count("repeated tool call detected") == 1
    assert "repeated again after a nudge" in out
    # Caught per round trip, not at the batch boundary: the third identical
    # call nudges, the fourth stops. Waiting for the 25-call checkpoint spent
    # half the free tier's daily requests on a visibly stuck model.
    assert client.call_count == 4
    assert client.call_count < MAX_TOOL_TURNS


def test_repeated_call_that_self_corrects_after_the_nudge_continues(tmp_path):
    (tmp_path / "sub").mkdir()
    console = _console()

    class _Client:
        def __init__(self):
            self.call_count = 0

        def turn_stream(self, messages, tools=None, tool_choice="auto", **kwargs):
            self.call_count += 1
            if self.call_count <= 3:
                yield ("done", _tool_call_done(self.call_count, "."))
            elif self.call_count == 4:
                yield ("done", _tool_call_done(self.call_count, "sub"))
            else:
                yield (
                    "done",
                    {
                        "message": {"role": "assistant", "content": "done", "tool_calls": None},
                        "finish_reason": "stop",
                        "usage": {"input_tokens": 1, "output_tokens": 1},
                    },
                )

    client = _Client()
    messages = [{"role": "user", "content": "go"}]

    ok = _run_tool_loop(console, _cfg(tmp_path), client, AutoApprove(), messages, _usage())

    assert ok is True
    assert client.call_count == 5
    assert console.file.getvalue().count("repeated tool call detected") == 1


class _TwoDistinctCallsClient:
    """Alternates between exactly 2 distinct successful calls forever -- the
    other oscillation trigger (>=3 identical in a row is one path; at most
    2 distinct pairs across the whole window is the other)."""

    def __init__(self):
        self.call_count = 0

    def turn_stream(
        self, messages, tools=None, tool_choice="auto", provider=None, model=None, **kwargs
    ):
        self.call_count += 1
        path = "." if self.call_count % 2 else "sub"
        yield ("done", _tool_call_done(self.call_count, path))


def test_two_distinct_calls_across_the_window_counts_as_oscillating(tmp_path):
    (tmp_path / "sub").mkdir()
    console = _console()
    client = _TwoDistinctCallsClient()
    messages = [{"role": "user", "content": "loop forever"}]

    ok = _run_tool_loop(console, _cfg(tmp_path), client, AutoApprove(), messages, _usage())

    assert ok is False
    out = console.file.getvalue()
    assert out.count("repeated tool call detected") == 1
    assert client.call_count == MAX_TOOL_TURNS * 2


def test_genuinely_varied_batch_is_never_treated_as_oscillating(tmp_path):
    # test_tool_loop_keeps_going_past_max_turns_while_making_progress above
    # already proves a fully varied _InfiniteToolClient run reaches the real
    # ceiling; this asserts the oscillation path specifically never fires.
    _make_dirs_for_infinite_client(tmp_path)
    console = _console()
    client = _InfiniteToolClient()
    messages = [{"role": "user", "content": "loop forever"}]

    _run_tool_loop(console, _cfg(tmp_path), client, AutoApprove(), messages, _usage())

    assert client.call_count == TOTAL_TOOL_TURNS_CEILING
    assert "repeated tool call detected" not in console.file.getvalue()


def test_near_daily_budget_stops_auto_continuation_with_the_last_response(tmp_path):
    _make_dirs_for_infinite_client(tmp_path, count=MAX_TOOL_TURNS)
    console = _console()
    budget = {"minute_used": 5, "minute_limit": 20, "day_used": 46, "day_limit": 50}

    class _Client:
        def __init__(self):
            self.call_count = 0

        def turn_stream(
            self, messages, tools=None, tool_choice="auto", provider=None, model=None, **kwargs
        ):
            self.call_count += 1
            yield ("done", _tool_call_done(self.call_count, f"dir_{self.call_count}", budget))

    client = _Client()
    messages = [{"role": "user", "content": "loop forever"}]
    stats = {}

    ok = _run_tool_loop(
        console, _cfg(tmp_path), client, AutoApprove(), messages, _usage(), stats=stats
    )

    assert ok is False
    assert "close to today's free-tier limit" in console.file.getvalue()
    # stopped at the very first checkpoint -- never fired a second batch
    assert client.call_count == MAX_TOOL_TURNS


def test_missing_budget_field_does_not_block_auto_continuation(tmp_path):
    _make_dirs_for_infinite_client(tmp_path)
    console = _console()
    client = _InfiniteToolClient()  # never sets "budget" on any response
    messages = [{"role": "user", "content": "loop forever"}]
    stats = {}

    _run_tool_loop(console, _cfg(tmp_path), client, AutoApprove(), messages, _usage(), stats=stats)

    assert client.call_count == TOTAL_TOOL_TURNS_CEILING
    assert "close to today's free-tier limit" not in console.file.getvalue()
