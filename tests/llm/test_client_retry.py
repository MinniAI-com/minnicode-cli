"""Retry/backoff and model-retired detection in MinniClient. No network."""

import pytest

from minni_code.llm import client as client_mod
from minni_code.llm.client import (
    BackendError,
    MinniClient,
    looks_like_model_gone,
    looks_like_transient_provider_error,
)


def _client(outcomes):
    """outcomes: list of dicts (an answer) or BackendErrors, consumed one per
    attempt of the transport hook (the retry loop is the base class's)."""
    c = MinniClient(sleep=lambda s: sleeps.append(s))
    sleeps.clear()
    calls = []

    def turn_once(payload):
        calls.append(payload)
        item = outcomes.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    c._turn_once = turn_once
    return c, calls


sleeps: list[float] = []


def test_turn_retries_on_429_then_succeeds():
    c, calls = _client([BackendError("openrouter provider error (HTTP 429)"), {"ok": True}])

    out = c.turn([{"role": "user", "content": "hi"}])

    assert out == {"ok": True}
    assert len(calls) == 2
    assert sleeps == [client_mod.RETRY_DELAYS[0]]


def test_turn_gives_up_after_all_attempts():
    c, calls = _client([BackendError("nvidia provider error (HTTP 503)")] * 30)

    with pytest.raises(BackendError, match="gave up after 30 attempts"):
        c.turn([])

    assert len(calls) == 30
    assert sleeps == list(client_mod.RETRY_DELAYS)


def test_turn_does_not_retry_a_real_request_error():
    c, calls = _client([BackendError("nvidia provider error (HTTP 400)")])

    with pytest.raises(BackendError, match=r"\(HTTP 400\)"):
        c.turn([])

    assert len(calls) == 1 and sleeps == []


def test_turn_does_not_retry_a_refused_key():
    c, calls = _client([BackendError("NVIDIA rejected your key (HTTP 401). Check it.")])

    with pytest.raises(BackendError, match="rejected your key"):
        c.turn([])

    assert len(calls) == 1 and sleeps == []


def test_turn_honors_a_blocked_keys_retry_after_at_or_under_max_wait():
    c, calls = _client(
        [BackendError("rate limit reached, retrying shortly", retry_after=7.0), {"ok": True}]
    )

    out = c.turn([{"role": "user", "content": "hi"}])

    assert out == {"ok": True}
    assert len(calls) == 2
    assert sleeps == [7.0]  # the block's own value, not RETRY_DELAYS[0]


def test_turn_retry_after_over_max_wait_raises_immediately_no_more_attempts():
    c, calls = _client(
        [BackendError("daily free request limit on this OpenRouter key spent", retry_after=3600.0)]
    )

    with pytest.raises(BackendError, match="free budget exhausted"):
        c.turn([{"role": "user", "content": "hi"}])

    assert len(calls) == 1  # never consumed a scheduled retry attempt
    assert sleeps == []


def test_stream_honors_retry_after_from_error_event(monkeypatch):
    c = MinniClient(sleep=lambda s: sleeps.append(s))
    sleeps.clear()
    attempts = {"n": 0}

    def fake_stream_once(payload):
        attempts["n"] += 1
        if attempts["n"] == 1:
            raise BackendError("rate limit reached, retrying shortly", retry_after=9.0)
        yield ("text", "ok")
        yield ("done", {"message": {"content": "ok"}, "finish_reason": "stop"})

    monkeypatch.setattr(c, "_stream_once", fake_stream_once)

    events = list(c.turn_stream([]))

    assert [e[0] for e in events] == ["text", "done"]
    assert attempts["n"] == 2
    assert sleeps == [9.0]  # the event's own value, not RETRY_DELAYS[0]


def test_stream_retry_after_over_max_wait_raises_immediately(monkeypatch):
    c = MinniClient(sleep=lambda s: sleeps.append(s))
    sleeps.clear()

    def fake_stream_once(payload):
        raise BackendError("daily free budget spent", retry_after=3600.0)
        yield  # pragma: no cover -- keeps this a generator function

    monkeypatch.setattr(c, "_stream_once", fake_stream_once)

    with pytest.raises(BackendError, match="free budget exhausted"):
        list(c.turn_stream([]))

    assert sleeps == []


def test_stream_retries_before_any_event(monkeypatch):
    c = MinniClient(sleep=lambda s: sleeps.append(s))
    sleeps.clear()
    attempts = {"n": 0}

    def fake_stream_once(payload):
        attempts["n"] += 1
        if attempts["n"] == 1:
            raise BackendError("nvidia provider error (HTTP 503)")
        yield ("text", "hel")
        yield ("done", {"message": {"content": "hel"}, "finish_reason": "stop"})

    monkeypatch.setattr(c, "_stream_once", fake_stream_once)

    events = list(c.turn_stream([]))

    assert [e[0] for e in events] == ["text", "done"]
    assert attempts["n"] == 2


def test_a_drop_after_text_stops_instead_of_paying_for_the_reply_again(monkeypatch):
    # Once part of a reply arrived, asking again pays for the whole reply again, so the turn
    # stops and says so. It used to restart and ask again.
    c = MinniClient(sleep=lambda s: sleeps.append(s))
    sleeps.clear()
    attempts = {"n": 0}

    def fake_stream_mid_fail(payload):
        attempts["n"] += 1
        yield ("text", "partial")
        raise BackendError("nvidia provider error (HTTP 503)")

    monkeypatch.setattr(c, "_stream_once", fake_stream_mid_fail)
    events = []
    with pytest.raises(BackendError, match="broke off part-way"):
        for event in c.turn_stream([]):
            events.append(event)
    assert events == [("text", "partial")]
    assert attempts["n"] == 1 and sleeps == []


def test_stream_non_transient_failure_after_text_still_raises_immediately(monkeypatch):
    c = MinniClient(sleep=lambda s: sleeps.append(s))
    sleeps.clear()

    def fake_stream_mid_fail(payload):
        yield ("text", "partial")
        raise BackendError("nvidia provider error (HTTP 422)")

    monkeypatch.setattr(c, "_stream_once", fake_stream_mid_fail)
    with pytest.raises(BackendError, match="422"):
        list(c.turn_stream([]))
    assert sleeps == []


def test_stream_drop_after_done_is_not_retried(monkeypatch):
    # _stream_once can, in principle, still fail after already yielding
    # "done" (a connection error while draining the rest of the SSE body);
    # that must never be retried, since a retry would replay a turn the
    # caller already has a complete reply for.
    c = MinniClient(sleep=lambda s: sleeps.append(s))
    sleeps.clear()

    def fake_stream_fails_after_done(payload):
        yield ("done", {"message": {"content": "whole"}, "finish_reason": "stop"})
        raise BackendError("nvidia provider error (HTTP 503)")

    monkeypatch.setattr(c, "_stream_once", fake_stream_fails_after_done)
    with pytest.raises(BackendError, match=r"\(HTTP 503\)$"):
        list(c.turn_stream([]))
    assert sleeps == []


def test_stream_non_retryable_error_is_immediate(monkeypatch):
    c = MinniClient(sleep=lambda s: sleeps.append(s))
    sleeps.clear()

    def fake(payload):
        raise BackendError("nvidia provider error (HTTP 422)")
        yield  # pragma: no cover

    monkeypatch.setattr(c, "_stream_once", fake)
    with pytest.raises(BackendError, match="422"):
        list(c.turn_stream([]))
    assert sleeps == []


def test_model_gone_detection():
    assert looks_like_model_gone("nvidia provider error: Error code: 404 - model not found")
    assert looks_like_model_gone("Unknown model 'x'")
    assert not looks_like_model_gone("Backend error 503: rate limited")
    assert looks_like_model_gone("Backend error 503: nvidia provider error: 404 page not found")
    assert not looks_like_model_gone("Backend error 404: Not Found")  # a backend route, not a model


def test_transient_provider_error_detection():
    assert looks_like_transient_provider_error("nvidia provider error: 529 overloaded")
    assert looks_like_transient_provider_error("Rate limit exceeded")
    assert not looks_like_transient_provider_error("invalid tool schema")


def test_status_is_retryable_parses_client_safe_detail_shape():
    # This is the exact string the backend forwards for a mid-stream provider
    # failure (registry.client_safe_detail()) -- no "overloaded"/"temporarily"
    # word ever reaches the client, only "(HTTP <status>)".
    assert client_mod._status_is_retryable("nvidia provider error (HTTP 503)")
    assert client_mod._status_is_retryable("nvidia provider error (HTTP 429)")
    assert not client_mod._status_is_retryable("nvidia provider error (HTTP 400)")
    assert not client_mod._status_is_retryable("nvidia provider error")


def test_stream_retries_a_mid_stream_503_from_client_safe_detail(monkeypatch):
    c = MinniClient(sleep=lambda s: sleeps.append(s))
    sleeps.clear()
    attempts = {"n": 0}

    def fake_stream_once(payload):
        attempts["n"] += 1
        if attempts["n"] == 1:
            raise BackendError("nvidia provider error (HTTP 503)")
        yield ("text", "ok")
        yield ("done", {"message": {"content": "ok"}, "finish_reason": "stop"})

    monkeypatch.setattr(c, "_stream_once", fake_stream_once)

    events = list(c.turn_stream([]))

    assert [e[0] for e in events] == ["text", "done"]
    assert attempts["n"] == 2


def test_an_error_with_one_retry_is_asked_again_once_then_raised():
    # A reply that was only a tool call written as text is asked again once; the same reply
    # twice ends the step with a clear message instead of 30 attempts.
    err = BackendError("Claude is busy (HTTP 503): tool call as text", retries=1)
    c, calls = _client([err, err])

    with pytest.raises(BackendError, match="gave up after 2 attempts"):
        c.turn([])

    assert len(calls) == 2
    assert sleeps == [client_mod.RETRY_DELAYS[0]]


def test_a_block_whose_reset_has_passed_waits_the_schedule_not_zero():
    # A reset already past gave retry_after 0, and ~29 retries ran back to back.
    blocked = BackendError("rate limit reached, retrying shortly", retry_after=0.0)
    c, calls = _client([blocked, blocked, {"ok": True}])

    assert c.turn([]) == {"ok": True}
    assert sleeps == list(client_mod.RETRY_DELAYS[:2])


def test_waits_on_a_blocked_key_stop_at_max_wait_in_all(monkeypatch):
    # NVIDIA's fixed 60 s on every step of the schedule was about 29 minutes behind the spinner.
    blocked = BackendError("rate limit reached, retrying shortly", retry_after=60.0)
    c, calls = _client([blocked] * 30)

    with pytest.raises(BackendError, match="gave up after 6 attempts"):
        c.turn([])
    assert sleeps == [60.0] * 5 and sum(sleeps) <= client_mod.MAX_WAIT_S

    c = MinniClient(sleep=lambda s: sleeps.append(s))
    sleeps.clear()

    def stream_once(payload):
        raise blocked
        yield  # pragma: no cover

    monkeypatch.setattr(c, "_stream_once", stream_once)
    with pytest.raises(BackendError, match="gave up after 6 attempts"):
        list(c.turn_stream([]))
    assert sleeps == [60.0] * 5
