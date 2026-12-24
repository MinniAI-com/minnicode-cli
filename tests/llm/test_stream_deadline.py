"""A hosted stream that trickles or sends only keep-alives ends instead of holding the turn
open: the per-byte read timeout never fires on either. Every test runs on
httpx.MockTransport with a fake clock: no network, no waiting."""

import json

import httpx
import pytest

from minni_code.llm import providers


class FakeClock:
    """Advances `step` seconds every time the stream reads the time."""

    def __init__(self, step: float):
        self.now = 0.0
        self.step = step

    def __call__(self) -> float:
        self.now += self.step
        return self.now


def _http(lines: list[str]) -> httpx.Client:
    body = "".join(line + "\n" for line in lines).encode()
    return httpx.Client(
        transport=httpx.MockTransport(lambda req: httpx.Response(200, content=body))
    )


def _data(text: str) -> str:
    return "data: " + json.dumps({"choices": [{"delta": {"content": text}}]})


def _run(spec, lines):
    return list(providers.stream(_http(lines), spec, "k", "m", messages=[]))


def test_keep_alives_alone_end_the_stream(monkeypatch):
    monkeypatch.setattr(providers, "_clock", FakeClock(step=30))
    lines = [_data("hi")] + [": OPENROUTER PROCESSING"] * 10
    with pytest.raises(providers.ProviderHTTPError) as err:
        _run(providers.OPENROUTER, lines)
    assert err.value.status_code is None  # transient: the plan moves on or the turn retries
    assert "only keep-alives" in str(err.value)


def test_a_trickling_stream_ends_at_the_deadline(monkeypatch):
    # Real data every 60 s never trips the stall check; the total deadline catches it.
    monkeypatch.setattr(providers, "_clock", FakeClock(step=60))
    lines = [_data("x")] * 30
    with pytest.raises(providers.ProviderHTTPError) as err:
        _run(providers.NVIDIA, lines)
    assert err.value.status_code is None
    assert "900 seconds" in str(err.value)


def test_a_normal_stream_with_keep_alives_finishes(monkeypatch):
    monkeypatch.setattr(providers, "_clock", FakeClock(step=5))
    lines = [": OPENROUTER PROCESSING", _data("hello"), "", _data(" world"), "data: [DONE]"]
    events = _run(providers.OPENROUTER, lines)
    assert events[-1][0] == "done"
    assert events[-1][1]["message"]["content"] == "hello world"


def test_a_local_stream_has_no_deadline(monkeypatch):
    # A slow GPU streaming one token a minute for an hour is not a fault.
    monkeypatch.setattr(providers, "_clock", FakeClock(step=60))
    lines = [_data("x")] * 60 + ["data: [DONE]"]
    events = _run(providers.local_spec(11434), lines)
    assert events[-1][1]["message"]["content"] == "x" * 60


def test_a_local_stream_still_stalls_on_keep_alives_past_its_read_timeout(monkeypatch):
    monkeypatch.setattr(providers, "_clock", FakeClock(step=200))
    lines = [_data("x")] + [":"] * 5
    with pytest.raises(providers.ProviderHTTPError, match="600 seconds"):
        _run(providers.local_spec(11434), lines)
