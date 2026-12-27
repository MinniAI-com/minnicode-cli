"""The false "provider busy": one reply a gateway held for 141 s was cut at 90 s, the
timeout opened the model's breaker for 600 s, and retries 2 to 5 never left the computer while the
screen said "provider busy", over an HTTP 503 no server sent."""

import dataclasses
import json

import httpx
import pytest

from minni_code.core import eventlog
from minni_code.llm import plan as P
from minni_code.llm import providers
from minni_code.llm.client import BackendError, MinniClient, retry_reason
from minni_code.llm.direct import _error
from tests import gateways
from tests.cases import each_case

MSGS = [{"role": "user", "content": "hi"}]


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def _timeout_runner(tmp_path, clock, sent):
    """A gateway that answers nothing for 90 s, then a read timeout, on every request."""

    def handler(request):
        sent.append(request.headers.get("x-request-id"))
        clock.now += 90.0
        raise httpx.ReadTimeout("no bytes", request=request)

    http = httpx.Client(transport=httpx.MockTransport(handler))
    runner = P.Runner(http, clock=clock, pace_path=tmp_path / "pace.json")
    runner.sleep = lambda s: setattr(clock, "now", clock.now + s)
    return runner


@pytest.fixture
def logged(monkeypatch):
    seen = []
    monkeypatch.setattr(eventlog, "record", lambda kind, message="", **f: seen.append((kind, f)))
    return seen


def test_every_retry_of_the_only_model_really_sends_after_a_timeout(tmp_path, logged):
    # The tab's case, offline: before the fix attempts 2 to 5 sent nothing and said HTTP 503.
    clock, sent = Clock(), []
    runner = _timeout_runner(tmp_path, clock, sent)
    plan = gateways.claude_plan("sonnet", "gateway-key")
    for attempt in range(1, 6):
        with pytest.raises(P.Failed) as err:
            list(runner.stream(plan, messages=MSGS, max_tokens=100))
        assert len(sent) == attempt  # a real request every time
        assert "503" not in err.value.detail and "timed out" in err.value.detail
        assert err.value.cause == "timeout"
        clock.now += 5
    assert not runner.breaker.is_open(plan[0].model)
    assert all(sent) and len(set(sent)) == 5  # a fresh X-Request-Id per request
    attempts = [f for kind, f in logged if kind == "call_attempt"]
    assert [a["sent"] for a in attempts] == [True] * 5
    assert {a["cause"] for a in attempts} == {"timeout"}
    assert attempts[0]["route"] == "gateway" and attempts[0]["asked"] == "claude-sonnet-5-5"


def test_a_slow_timeout_pauses_a_fallback_model_but_never_the_one_asked_for(tmp_path):
    clock, sent = Clock(), []
    runner = _timeout_runner(tmp_path, clock, sent)
    plan = P.coding_plan("nvidia", None, "", "nvapi-k")[:2]
    with pytest.raises(P.Failed):
        runner.turn(plan, messages=MSGS)
    assert len(sent) == 2
    assert not runner.breaker.is_open(plan[0].model)  # the asked model stays askable
    assert runner.breaker.is_open(plan[1].model)  # a stand-in that timed out is skipped a while
    assert runner.breaker.why(plan[1].model) == "a timeout"


def test_when_every_model_is_paused_it_says_nothing_was_sent_and_waits_it_out(tmp_path, logged):
    clock = Clock()
    http = httpx.Client(transport=httpx.MockTransport(lambda r: pytest.fail("sent")))
    runner = P.Runner(http, clock=clock, pace_path=tmp_path / "pace.json")
    plan = P.coding_plan("nvidia", None, "", "nvapi-k")[:2]
    for cand in plan:
        runner.breaker.trip(cand.model, 300.0, why="a timeout")
    clock.now += 60
    with pytest.raises(P.Failed) as err:
        runner.turn(plan, messages=MSGS)
    text = err.value.detail
    assert text.startswith("Nothing was sent: ") and "after a timeout" in text
    assert "4 min more" in text and "(HTTP" not in text
    assert err.value.cause == "paused" and err.value.retry_after_s == pytest.approx(240.0)
    skips = [f for kind, f in logged if kind == "call_attempt"]
    assert [(s["sent"], s["skip_reason"]) for s in skips] == [(False, "breaker_open")] * 2


def _client_with(errors: list, attempts: dict) -> MinniClient:
    c = MinniClient(sleep=lambda s: None)
    c.report_retries = True

    def stream_once(payload):
        attempts["n"] += 1
        raise errors[min(attempts["n"], len(errors)) - 1]
        yield  # pragma: no cover

    c._stream_once = stream_once
    return c


def test_how_often_each_cause_is_asked_again():
    each_case(
        _case_how_often_each_cause_is_asked_again,
        "error, tries",
        [
            (BackendError("claude: no reply (timed out)", retryable=True, cause="timeout"), 2),
            (BackendError("x: the connection failed", retryable=True, cause="connection"), 6),
            (BackendError("x provider error (HTTP 502) on m", retryable=True), 4),
            (BackendError("Nothing was sent: m is paused", cause="skipped"), 1),
            (BackendError("daily Claude cap reached", retryable=True, cause="cap_reached"), 1),
            (BackendError("x provider error (HTTP 529) on m", retryable=True), 30),
            (BackendError("busy", retryable=True, cause="upstream_overloaded"), 30),
        ],
    )


def _case_how_often_each_cause_is_asked_again(error, tries):
    attempts = {"n": 0}
    events = []
    with pytest.raises(BackendError):
        for event in _client_with([error], attempts).turn_stream([]):
            events.append(event)
    assert attempts["n"] == tries
    for kind, info in events:
        assert kind == "retry" and "provider busy" not in info["reason"]


def test_retry_lines_name_the_real_cause():
    assert retry_reason(BackendError("x", cause="timeout")) == "no reply in time"
    assert retry_reason(BackendError("x", cause="connection")) == "the connection failed"
    overloaded = BackendError("nvidia provider error (HTTP 529) on m")
    assert retry_reason(overloaded) == "the model's provider is overloaded (HTTP 529)"
    assert retry_reason(BackendError("odd failure text")) == "odd failure text"


def test_a_paused_plan_is_waited_out_then_really_asked(tmp_path):
    attempts = {"n": 0}
    paused = BackendError(
        "Nothing was sent: m is paused for 30 s more after a timeout. Wait and send again.",
        retry_after=30.0,
        retryable=True,
        cause="paused",
    )
    c = MinniClient(sleep=lambda s: waits.append(s))
    c.report_retries = True
    waits: list = []

    def stream_once(payload):
        attempts["n"] += 1
        if attempts["n"] == 1:
            raise paused
        yield ("done", {"message": {"content": "ok"}})

    c._stream_once = stream_once
    events = list(c.turn_stream([]))
    assert waits == [30.0] and attempts["n"] == 2
    assert events[0][1]["reason"] == "m is paused for 30 s more after a timeout"


def test_a_pause_too_long_to_wait_says_its_own_words_not_a_spent_day():
    c = MinniClient(sleep=lambda s: None)
    paused = BackendError(
        "Nothing was sent: m is paused for 10 min more after a timeout.",
        retry_after=600.0,
        retryable=True,
        cause="paused",
    )

    def stream_once(payload):
        raise paused
        yield  # pragma: no cover

    c._stream_once = stream_once
    with pytest.raises(BackendError, match="Nothing was sent"):
        list(c.turn_stream([]))


def test_the_gateways_typed_error_is_read_from_the_body_and_the_stream():
    body = {
        "error": {
            "code": "upstream_overloaded",
            "message": "Anthropic is overloaded",
            "cause": "anthropic 529",
            "retry_after_s": 7,
            "request_id": "r-1",
        }
    }
    err = providers.ProviderHTTPError(503, json.dumps(body), {"x-request-id": "hdr"})
    assert (err.code, err.retry_after_s, err.request_id) == ("upstream_overloaded", 7.0, "r-1")
    assert P.cause_of(503, err) == "upstream_overloaded"
    plain = providers.ProviderHTTPError(503, '{"error": {"code": 503}}', {"x-request-id": "hdr"})
    assert plain.code is None and plain.request_id == "hdr"
    assert P.cause_of(503, plain) == "upstream_overloaded"
    assert P.cause_of(500, plain) == "upstream_error" and P.cause_of(429, plain) == "rate_limited"

    lines = ['data: {"error": {"code": "cap_reached", "message": "daily cap"}}']
    http = httpx.Client(
        transport=httpx.MockTransport(
            lambda r: httpx.Response(200, content=("\n".join(lines) + "\n").encode())
        )
    )
    with pytest.raises(providers.ProviderHTTPError) as caught:
        list(providers.stream(http, gateways.CLAUDE, "k", "m", messages=MSGS))
    assert caught.value.code == "cap_reached"


def test_the_typed_cause_and_wait_reach_the_client():
    failed = P.Failed("x", retryable=True, cause="rate_limited", retry_after=12.0)
    e = _error(failed)
    assert e.cause == "rate_limited" and e.retry_after == 12.0


def test_gateway_keep_alives_keep_the_call_alive_and_others_do_not(monkeypatch):
    ticks = iter(range(0, 10_000, 70))
    monkeypatch.setattr(providers, "_clock", lambda: float(next(ticks)))
    data = 'data: {"choices": [{"delta": {"content": "done"}}]}'
    lines = [": keep-alive"] * 9 + ["event: minni.status", data]
    body = ("\n".join([*lines, "data: [DONE]"]) + "\n").encode()
    http = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200, content=body)))
    gateway = gateways.via_gateway(providers.NVIDIA)
    events = list(providers.stream(http, gateway, "k", "m", messages=MSGS))
    assert ("text", "done") in events  # 840 s of keep-alives, every gap under 90 s
    ticks = iter(range(0, 10_000, 70))
    direct = dataclasses.replace(providers.NVIDIA, first_data=None)
    with pytest.raises(providers.ProviderHTTPError, match="only keep-alives"):
        list(providers.stream(http, direct, "k", "m", messages=MSGS))


def test_the_request_id_goes_only_to_the_gateway():
    call = {"messages": MSGS, "request_id": "abc"}
    _, gateway_headers, body = providers._request(gateways.CLAUDE, "k", "m", call, True)
    _, direct_headers, _ = providers._request(providers.NVIDIA, "k", "m", call, True)
    assert gateway_headers["X-Request-Id"] == "abc" and "request_id" not in body
    assert "X-Request-Id" not in direct_headers


def test_an_answer_is_logged_with_the_model_that_really_answered(tmp_path, logged):
    def handler(request):
        if json.loads(request.content)["model"] == P.NVIDIA_CHAIN[0]:
            return httpx.Response(503, json={"error": "busy"})
        reply = {"choices": [{"message": {"content": "hi"}, "finish_reason": "stop"}]}
        return httpx.Response(200, json={**reply, "usage": {"prompt_tokens": 9}})

    runner = P.Runner(
        httpx.Client(transport=httpx.MockTransport(handler)), pace_path=tmp_path / "p.json"
    )
    runner.sleep = lambda s: None
    plan = P.coding_plan("nvidia", None, "", "nvapi-k")[:2]
    runner.turn(plan, messages=MSGS)
    attempts = [f for kind, f in logged if kind == "call_attempt"]
    answered = attempts[-1]
    assert answered["asked"] == plan[0].model and answered["model"] == plan[1].model
    assert answered["finish_reason"] == "stop" and answered["input_tokens"] == 9
    assert attempts[0]["status"] == 503 and attempts[0]["cause"] == "upstream_overloaded"


def test_the_gateways_upstream_error_is_not_called_busy():
    # A model id NVIDIA does not serve came back from LLMService as 503 with
    # code upstream_error, and the note under the reply said the model "was busy".
    body = {"error": {"code": "upstream_error", "message": "upstream failed"}}
    failed = providers.ProviderHTTPError(503, json.dumps(body), {})
    assert P.passed_over_text(503, failed) == "failed at its provider (HTTP 503)"
    busy = providers.ProviderHTTPError(
        503, json.dumps({"error": {"code": "upstream_overloaded"}}), {}
    )
    assert P.passed_over_text(503, busy) == "was busy (HTTP 503)"
    assert (
        P.passed_over_text(503, providers.ProviderHTTPError(503, "{}", {})) == "was busy (HTTP 503)"
    )


_DEGRADED = (
    "Function id '948fe171-ce7a-4332-8bc0-5e14e90259f9': DEGRADED function cannot be invoked"
)


def test_a_model_its_provider_took_down_is_skipped_and_the_next_model_answers(tmp_path):
    # NVIDIA once answered every call to a model with this 400, and MinniCode
    # stopped on the first model instead of trying the next.
    asked = []

    def handler(request):
        model = json.loads(request.content)["model"]
        asked.append(model)
        if model == P.NVIDIA_CHAIN[0]:
            return httpx.Response(400, json={"status": 400, "detail": _DEGRADED})
        reply = {"choices": [{"message": {"content": "hi"}, "finish_reason": "stop"}]}
        return httpx.Response(200, json=reply)

    runner = P.Runner(
        httpx.Client(transport=httpx.MockTransport(handler)), pace_path=tmp_path / "p.json"
    )
    runner.sleep = lambda s: None
    plan = P.coding_plan("nvidia", None, "", "nvapi-k")[:2]
    first = runner.turn(plan, messages=MSGS)
    assert first["model"] == plan[1].model
    assert first["passed_over"] == "was taken down by its provider (HTTP 400)"
    assert runner.breaker.is_open(plan[0].model)
    asked.clear()
    runner.turn(plan, messages=MSGS)
    assert asked == [plan[1].model]  # not asked again while it is down


def test_model_down_reads_nvidia_openrouter_and_the_gateway_but_no_other_400():
    nvidia = providers.ProviderHTTPError(400, json.dumps({"detail": _DEGRADED}), {})
    raw = json.dumps({"status": 400, "detail": _DEGRADED})
    openrouter = providers.ProviderHTTPError(
        400, json.dumps({"error": {"code": 400, "metadata": {"raw": raw}}}), {}
    )
    gateway = providers.ProviderHTTPError(
        503, json.dumps({"error": {"code": "model_down", "message": "m is down"}}), {}
    )
    other = providers.ProviderHTTPError(400, json.dumps({"detail": "messages: required"}), {})
    assert P.model_down(nvidia) and P.model_down(openrouter) and P.model_down(gateway)
    assert not P.model_down(other) and not P.model_down(None)
    assert P.passed_over_text(503, gateway) == "was taken down by its provider (HTTP 503)"
