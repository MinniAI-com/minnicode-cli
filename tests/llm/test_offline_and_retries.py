"""No network, and a busy provider: MinniCode says which, and shows its retries. No network
is touched: httpx.MockTransport raises the connection errors."""

import json

import httpx
import pytest

from minni_code.llm import client as client_mod
from minni_code.llm import plan as plan_mod
from minni_code.llm.client import BackendError, MinniClient
from minni_code.llm.direct import DirectClient
from tests.cases import each_case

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
    # The model asked last was the one that could not be reached.
    assert "the connection to" in str(e.value) and "ConnectError" in str(e.value)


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


class Outage:
    """No host answers for `seconds` of the client's own waits, then every one does."""

    def __init__(self, seconds, status=None):
        self.now, self.ends, self.status, self.asked = 1000.0, 1000.0 + seconds, status, []

    def sleep(self, seconds):
        self.now += seconds

    def __call__(self, request):
        self.asked.append(json.loads(request.content)["model"])
        if self.now < self.ends:
            if self.status:
                return httpx.Response(self.status, json={"error": "no"})
            raise httpx.ReadError("connection reset", request=request)
        reply = {"choices": [{"message": {"content": "hi"}, "finish_reason": "stop"}]}
        return httpx.Response(200, json=reply)


def _after_an_outage(outage, provider, model):
    c = DirectClient(
        openrouter_api_key="sk-or-k",
        nvidia_api_key="" if provider == "openrouter" else "nvapi-k",
        sleep=outage.sleep,
        http=httpx.Client(transport=httpx.MockTransport(outage)),
        clock=lambda: outage.now,
    )
    answer = c.turn(MSGS, provider=provider, model=model)
    assert answer["message"]["content"] == "hi"
    return outage.now - outage.ends


def _is_back_soon(provider, model, status):
    waited = _after_an_outage(Outage(20.0, status), provider, model)
    assert waited <= 15, waited  # it was up to 110 s


def test_after_a_short_outage_the_work_goes_on_soon():
    paid = "anthropic/claude-sonnet-5.6"
    rows = [
        ("openrouter", paid, None),
        ("openrouter", None, None),
        ("nvidia", None, None),
        ("nvidia", None, 502),
        ("openrouter", paid, 500),
    ]
    each_case(_is_back_soon, "provider,model,status", rows)


def test_a_plans_only_model_is_never_paused():
    outage = Outage(1e9, 500)
    runner = plan_mod.Runner(httpx.Client(transport=httpx.MockTransport(outage)))
    plan = plan_mod.coding_plan("openrouter", "anthropic/claude-sonnet-5.6", "sk-or-k", "")
    for _ in range(5):
        with pytest.raises(plan_mod.Failed, match="HTTP 500"):
            runner.turn(plan, messages=MSGS)
    assert len(outage.asked) == 5


def test_a_pause_a_provider_asked_for_is_kept():
    outage = Outage(1e9)
    runner = plan_mod.Runner(httpx.Client(transport=httpx.MockTransport(outage)))
    plan = plan_mod.coding_plan("openrouter", "anthropic/claude-sonnet-5.6", "sk-or-k", "")
    runner.breaker.trip(plan[0].model, 60.0, why="it hit a rate limit")
    with pytest.raises(plan_mod.Failed, match="Nothing was sent"):
        runner.turn(plan, messages=MSGS)
    assert outage.asked == []


def test_the_wait_on_the_screen_counts_down(monkeypatch):
    from minni_code.cli import ui

    now = [100.0]
    monkeypatch.setattr(ui.time, "monotonic", lambda: now[0])
    spin = ui.SpinnerLine()
    spin.wait_to_retry({"attempt": 2, "of": 6, "delay": 10.0, "reason": "the connection failed"})
    assert "the connection failed, retrying in 10s (attempt 2 of 6)" in str(spin.head())
    now[0] = 106.0
    assert "retrying in 4s" in str(spin.head())
    now[0] = 111.0
    assert "retrying" not in str(spin.head())
