"""A dead model behind a gateway: Kimi K3.1 Pro on NVIDIA sent nothing for 120 s, then 503
"nvidia provider error", on every turn. A model that fails only
after a long wait is skipped for DEAD_OPEN_S, so the next turn goes straight to the next model.
httpx.MockTransport: no network."""

import json

import httpx

from minni_code.llm import plan, providers
from tests.gateways import via_gateway

MSGS = [{"role": "user", "content": "hi"}]


GATEWAY_KEY = "gateway-key"


class Clock:
    def __init__(self):
        self.now = 1_000_000.0

    def __call__(self):
        return self.now


def _reply(text="ok"):
    return {"choices": [{"message": {"content": text}, "finish_reason": "stop"}]}


def _chain():
    gw = via_gateway(providers.NVIDIA)
    return [plan.Candidate(gw, "kimi", GATEWAY_KEY), plan.Candidate(gw, "nemotron", GATEWAY_KEY)]


def _runner(clock, seen, slow_seconds):
    def handler(request):
        model = json.loads(request.content)["model"]
        seen.append(model)
        if model == "nvidia:kimi":
            clock.now += slow_seconds  # the gateway held the call this long
            return httpx.Response(503, json={"detail": "nvidia provider error"})
        return httpx.Response(200, json=_reply())

    runner = plan.Runner(httpx.Client(transport=httpx.MockTransport(handler)), clock=clock)
    runner.sleep = lambda s: None  # a busy model's one wait (plan.BUSY_RETRY_S)
    return runner


def test_a_model_that_fails_after_a_long_wait_is_skipped_on_the_next_turn():
    clock, seen = Clock(), []
    runner = _runner(clock, seen, slow_seconds=120.0)

    first = runner.turn(_chain(), messages=MSGS)
    second = runner.turn(_chain(), messages=MSGS)

    assert first["model"] == second["model"] == "nemotron"
    assert seen == ["nvidia:kimi", "nvidia:nemotron", "nvidia:nemotron"]  # no second long wait


def test_the_dead_model_is_tried_again_after_ten_minutes():
    clock, seen = Clock(), []
    runner = _runner(clock, seen, slow_seconds=120.0)
    runner.turn(_chain(), messages=MSGS)

    clock.now += plan.DEAD_OPEN_S
    runner.turn(_chain(), messages=MSGS)

    assert seen.count("nvidia:kimi") == 2


def test_a_quick_503_does_not_skip_the_model():
    clock, seen = Clock(), []
    runner = _runner(clock, seen, slow_seconds=1.0)

    runner.turn(_chain(), messages=MSGS)
    runner.turn(_chain(), messages=MSGS)

    # One busy moment is not a dead model; each turn asks it twice (plan.BUSY_RETRY_S).
    assert seen.count("nvidia:kimi") == 4
