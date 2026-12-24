"""A call waited 80 s with no reply and nothing was logged. A hosted stream with no data for
providers.FIRST_DATA_S now ends as a transient failure (the coding plan takes the next model)
with one event-log line; the gateway, which sends the whole reply in one chunk, is logged when
slow and never cut."""

import dataclasses
import json
import threading
import time

import httpx
import pytest

from minni_code.core import eventlog
from minni_code.llm import providers
from tests.gateways import via_gateway


class FakeClock:
    def __init__(self, step: float):
        self.now = 0.0
        self.step = step

    def __call__(self) -> float:
        self.now += self.step
        return self.now


def _data(text: str) -> str:
    return "data: " + json.dumps({"choices": [{"delta": {"content": text}}]})


def _http(lines: list[str]) -> httpx.Client:
    body = "".join(line + "\n" for line in lines).encode()
    return httpx.Client(
        transport=httpx.MockTransport(lambda req: httpx.Response(200, content=body))
    )


@pytest.fixture
def logged(monkeypatch):
    seen = []
    monkeypatch.setattr(eventlog, "record", lambda kind, message="", **f: seen.append((kind, f)))
    return seen


def test_keep_alives_and_no_data_end_at_the_first_data_deadline(monkeypatch, logged):
    monkeypatch.setattr(providers, "_clock", FakeClock(step=10))
    lines = [": OPENROUTER PROCESSING"] * 10 + [_data("late")]
    with pytest.raises(providers.ProviderHTTPError) as err:
        list(providers.stream(_http(lines), providers.OPENROUTER, "k", "m", messages=[]))
    assert err.value.status_code is None  # transient: the plan takes the next model
    assert "no reply in 45 seconds" in str(err.value)
    assert [k for k, _ in logged] == ["slow_model"]
    assert logged[0][1]["model"] == "m" and logged[0][1]["provider"] == "openrouter"


class _Silent(httpx.SyncByteStream):
    """A socket that sends nothing until it is closed."""

    def __init__(self):
        self.closed = threading.Event()

    def __iter__(self):
        self.closed.wait(10)
        raise httpx.ReadError("closed")

    def close(self):
        self.closed.set()


def test_a_silent_socket_is_closed_at_the_deadline(logged):
    spec = dataclasses.replace(providers.NVIDIA, first_data=0.3)
    http = httpx.Client(
        transport=httpx.MockTransport(lambda r: httpx.Response(200, stream=_Silent()))
    )
    started = time.monotonic()
    with pytest.raises(providers.ProviderHTTPError) as err:
        list(providers.stream(http, spec, "k", "m", messages=[]))
    assert time.monotonic() - started < 3
    assert err.value.status_code is None
    assert "no reply in" in str(err.value)
    assert [k for k, _ in logged] == ["slow_model"]


def test_a_stream_that_starts_in_time_is_not_cut(monkeypatch, logged):
    spec = dataclasses.replace(providers.NVIDIA, first_data=0.3)
    lines = [_data("hello"), "data: [DONE]"]
    events = list(providers.stream(_http(lines), spec, "k", "m", messages=[]))
    time.sleep(0.5)  # past the deadline: the watch was cancelled at the first data
    assert events[-1][1]["message"]["content"] == "hello"
    assert logged == []


def test_the_gateway_waits_for_its_one_chunk_and_logs_a_slow_one(monkeypatch, logged):
    gateway = via_gateway(providers.NVIDIA)
    assert gateway.first_data is None
    monkeypatch.setattr(providers, "_clock", FakeClock(step=50))
    lines = [_data("whole reply"), "data: [DONE]"]
    events = list(providers.stream(_http(lines), gateway, "k", "m", messages=[]))
    assert events[-1][1]["message"]["content"] == "whole reply"
    assert [k for k, _ in logged] == ["slow_model"]


def test_a_local_model_has_no_first_data_deadline():
    assert providers.local_spec(11434).first_data is None
