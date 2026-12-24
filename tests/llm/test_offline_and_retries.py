"""No network, and a busy provider: MinniCode says which, and shows its retries. No network
is touched: httpx.MockTransport raises the connection errors."""

import httpx
import pytest

from minni_code.llm import client as client_mod
from minni_code.llm import plan as plan_mod
from minni_code.llm.client import BackendError, MinniClient
from minni_code.llm.direct import DirectClient

MSGS = [{"role": "user", "content": "hi"}]
NV_HOST = "integrate.api.nvidia.com"


def _direct(handler, sleeps):
    http = httpx.Client(transport=httpx.MockTransport(handler))
    return DirectClient("sk-or-k", "nvapi-k", http=http, sleep=sleeps.append, clock=lambda: 1e9)


def _unreachable(request):
    raise httpx.ConnectError("[Errno 11001] getaddrinfo failed", request=request)


def test_no_network_says_so_instead_of_a_provider_503():
    sleeps = []
    c = _direct(_unreachable, sleeps)
    with pytest.raises(BackendError) as e:
        list(c.turn_stream(MSGS))
    assert "Cannot reach NVIDIA or OpenRouter" in str(e.value)
    assert "HTTP 503" not in str(e.value)
    assert e.value.offline


def test_no_network_retries_for_about_a_minute_not_thirteen():
    sleeps = []
    c = _direct(_unreachable, sleeps)
    with pytest.raises(BackendError):
        c.turn(MSGS)
    assert sleeps == list(client_mod.OFFLINE_RETRY_DELAYS)
    assert sum(sleeps) <= 90


def test_a_connect_timeout_counts_as_offline_too():
    def handler(request):
        raise httpx.ConnectTimeout("timed out", request=request)

    c = _direct(handler, [])
    with pytest.raises(BackendError) as e:
        c.turn(MSGS)
    assert e.value.offline


def test_one_host_down_and_the_other_busy_is_a_provider_error_not_offline():
    def handler(request):
        if request.url.host == NV_HOST:
            raise httpx.ConnectError("refused", request=request)
        return httpx.Response(503, json={"error": "busy"})

    c = _direct(handler, [])
    with pytest.raises(BackendError) as e:
        c.turn(MSGS)
    assert not e.value.offline
    # Every model ended paused after real 503s: nothing more was sent, and the text says so
    # with the real status, never an invented one.
    assert "Nothing was sent" in str(e.value)
    assert "3 failures in a minute, the last a failed connection" in str(e.value)


def test_being_offline_does_not_open_every_models_breaker():
    # Back online, the first model is tried at once instead of being skipped for 120 s.
    runner = plan_mod.Runner(httpx.Client(transport=httpx.MockTransport(_unreachable)))
    plan = plan_mod.coding_plan("nvidia", None, "sk-or-k", "nvapi-k")
    for _ in range(4):
        with pytest.raises(plan_mod.Failed):
            runner.turn(plan, messages=MSGS)
    assert not any(runner.breaker.is_open(c.model) for c in plan)


def test_retries_are_reported_as_events_when_asked():
    c = MinniClient(sleep=lambda s: None)
    c.report_retries = True
    attempts = {"n": 0}

    def stream_once(payload):
        attempts["n"] += 1
        if attempts["n"] < 3:
            raise BackendError("nvidia provider error (HTTP 503)")
        yield ("done", {"message": {"content": "ok"}})

    c._stream_once = stream_once
    events = list(c.turn_stream([]))
    retries = [p for t, p in events if t == "retry"]
    assert [r["attempt"] for r in retries] == [1, 2]
    assert retries[0]["of"] == len(client_mod.RETRY_DELAYS) + 1
    assert retries[0]["delay"] == client_mod.RETRY_DELAYS[0]
    assert retries[0]["reason"] == "the model's provider is overloaded (HTTP 503)"
    assert events[-1][0] == "done"


def test_retries_are_silent_by_default():
    c = MinniClient(sleep=lambda s: None)

    n = {"n": 0}

    def stream_once(payload):
        n["n"] += 1
        if n["n"] == 1:
            raise BackendError("nvidia provider error (HTTP 503)")
        yield ("done", {})

    c._stream_once = stream_once
    assert [t for t, _ in c.turn_stream([])] == ["done"]


def test_an_offline_retry_event_says_offline():
    c = MinniClient(sleep=lambda s: None)
    c.report_retries = True

    n = {"n": 0}

    def stream_once(payload):
        n["n"] += 1
        if n["n"] == 1:
            raise BackendError("Cannot reach NVIDIA or OpenRouter.", offline=True)
        yield ("done", {})

    c._stream_once = stream_once
    retry = next(p for t, p in c.turn_stream([]) if t == "retry")
    assert retry["of"] == len(client_mod.OFFLINE_RETRY_DELAYS) + 1
    assert "no connection" in retry["reason"]


def test_the_spinner_line_names_the_wait_and_the_attempt():
    from minni_code.cli import ui

    text = ui.retry_text({"attempt": 4, "of": 30, "delay": 30.0, "reason": "provider busy"})
    assert "provider busy, retrying in 30s (attempt 4 of 30)" in text


def test_a_retry_event_never_reaches_the_reply_panel():
    import io

    from rich.console import Console

    from minni_code.cli import ui

    class Client:
        def turn_stream(self, *a, **kw):
            yield ("retry", {"attempt": 1, "of": 30, "delay": 2.0, "reason": "provider busy"})
            yield ("text", "Hello")
            yield ("done", {"message": {"content": "Hello"}})

    console = Console(file=io.StringIO(), force_terminal=False)
    final = ui.stream_assistant(console, Client(), MSGS, None, None, None)
    assert final["message"]["content"] == "Hello"
    assert "retrying" not in console.file.getvalue()
