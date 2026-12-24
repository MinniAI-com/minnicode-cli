"""The plan and the providers' failure handling: limits per provider on a gateway's one shared
key, tool calls streamed without an index, MinniCode's own errors never retried as a
provider's, and a local server that is down never hiding the cloud's own failure. Every test
runs on httpx.MockTransport: no network."""

import json

import httpx
import pytest

from minni_code.llm import plan, providers
from tests.gateways import via_gateway

MSGS = [{"role": "user", "content": "hi"}]


NOON_UTC = 86_400.0 * 20_000 + 43_200.0


GATEWAY_KEY = "gateway-key"


def _reply(text="ok"):
    return {"choices": [{"message": {"content": text}, "finish_reason": "stop"}]}


def _runner(handler):
    return plan.Runner(httpx.Client(transport=httpx.MockTransport(handler)), clock=lambda: NOON_UTC)


def _gateway(spec, model):
    return plan.Candidate(via_gateway(spec), model, GATEWAY_KEY)


def test_an_nvidia_limit_on_the_gateway_key_leaves_openrouter_to_answer():
    seen = []

    def handler(request):
        model = json.loads(request.content)["model"]
        seen.append(model)
        if model.startswith("nvidia:"):
            return httpx.Response(429, json={"error": "busy"})
        return httpx.Response(200, json=_reply())

    nv, orr = providers.NVIDIA, providers.OPENROUTER
    chain = [_gateway(nv, "a"), _gateway(nv, "b"), _gateway(orr, "c:free")]

    result = _runner(handler).turn(chain, messages=MSGS)

    assert result["provider"] == "openrouter"
    assert seen == ["nvidia:a", "openrouter:c:free"]  # one NVIDIA 429 blocks NVIDIA only


def test_each_provider_is_paced_on_its_own_with_one_shared_key():
    pace = plan.Pace(clock=lambda: NOON_UTC)
    nvidia = _gateway(providers.NVIDIA, "a")
    openrouter = _gateway(providers.OPENROUTER, "c:free")
    for _ in range(providers.OPENROUTER.rpm):
        pace.record(nvidia)

    assert pace.wait_needed(openrouter) == 0.0  # NVIDIA's requests are not OpenRouter's 20
    assert pace.wait_needed(nvidia) == 0.0
    for _ in range(providers.OPENROUTER.rpm):
        pace.record(openrouter)
    assert pace.wait_needed(openrouter) > 0.0
    assert pace.wait_needed(nvidia) == 0.0  # 20 of NVIDIA's 40


def _sse(*chunks) -> bytes:
    lines = []
    for c in chunks:
        lines += [f"data: {json.dumps(c)}", ""]
    return "\n".join([*lines, "data: [DONE]", ""]).encode()


def _call_delta(**fields):
    return {"choices": [{"delta": {"tool_calls": [fields]}}]}


def test_streamed_tool_calls_without_an_index_stay_apart():
    body = _sse(
        _call_delta(id="a", function={"name": "list_dir", "arguments": '{"path"'}),
        _call_delta(function={"arguments": ': "x"}'}),
        _call_delta(id="b", function={"name": "read_file", "arguments": '{"path": "."}'}),
        {"choices": [{"delta": {}, "finish_reason": "tool_calls"}]},
    )
    http = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200, content=body)))

    events = list(providers.stream(http, providers.OPENROUTER, "k", "m", messages=MSGS))

    calls = events[-1][1]["message"]["tool_calls"]
    assert [(c["id"], c["function"]["name"], c["function"]["arguments"]) for c in calls] == [
        ("a", "list_dir", '{"path": "x"}'),
        ("b", "read_file", '{"path": "."}'),
    ]


def test_a_lone_surrogate_in_the_history_is_sent_as_a_replacement_character():
    sent = []

    def handler(request):
        sent.append(json.loads(request.content)["messages"])
        return httpx.Response(200, json=_reply())

    chain = [plan.Candidate(providers.NVIDIA, "a", "nvapi-k")]
    history = [{"role": "user", "content": "smile 😀 and \ud800 alone"}]

    _runner(handler).turn(chain, messages=history)

    assert sent[0][0]["content"] == "smile \U0001f600 and � alone"


def test_minnicodes_own_error_is_permanent_and_charges_no_breaker(monkeypatch):
    calls = []

    def broken(*a, **kw):
        calls.append(a[2])
        raise RuntimeError("a bug in MinniCode")

    monkeypatch.setattr(providers, "complete", broken)
    monkeypatch.setattr(providers, "stream", broken)
    runner = _runner(lambda r: httpx.Response(200, json=_reply()))
    chain = [plan.Candidate(providers.NVIDIA, m, "nvapi-k") for m in plan.NVIDIA_CHAIN]

    with pytest.raises(plan.Failed) as turn_error:
        runner.turn(chain, messages=MSGS)
    with pytest.raises(plan.Failed) as stream_error:
        list(runner.stream(chain, messages=MSGS))

    for error in (turn_error.value, stream_error.value):
        assert error.retryable is False
        assert "RuntimeError: a bug in MinniCode" in error.detail
    assert len(calls) == 2  # one candidate each time, the rest of the chain not walked
    assert not any(runner.breaker.is_open(m) for m in plan.NVIDIA_CHAIN)
    assert runner.breaker._state == {}


def test_a_down_local_tail_never_hides_a_spent_openrouter_day():
    day = {"error": {"message": "Rate limit exceeded: free-models-per-day", "code": 429}}

    def handler(request):
        if request.url.host == providers.LOCAL_HOST:
            raise httpx.ConnectError("refused", request=request)
        return httpx.Response(429, json=day)

    local = plan.Local(port=11434, model="qwen")
    chain = plan.coding_plan("openrouter", None, "sk-or-k", "", local)
    assert chain[-1].spec.name == "local"

    with pytest.raises(plan.Blocked) as e:
        _runner(handler).turn(chain, messages=MSGS)
    assert e.value.reason == "day"
