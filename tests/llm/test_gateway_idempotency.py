"""LLMService's pay-once key: a reply already paid for is replayed, not paid again, when a retry
sends the same Idempotency-Key. LLMService refuses a key sent again with another body (422), so
MinniCode sends one key per request: every retry of that request reuses it, and a new call or a
fallback model gets a new one. Only to the gateway."""

import json

import httpx

from minni_code.llm import plan as P
from minni_code.llm import providers
from minni_code.llm.direct import DirectClient
from tests import gateways

MSGS = [{"role": "user", "content": "hi"}]
HEADER = "idempotency-key"
BUSY = {"error": {"code": "upstream_overloaded", "message": "busy", "retry_after_s": 0}}
REPLY = {
    "choices": [{"message": {"role": "assistant", "content": "ok"}, "finish_reason": "stop"}],
    "usage": {"prompt_tokens": 3, "completion_tokens": 1},
}


def _sse(reply: dict) -> bytes:
    chunk = {"choices": [{"delta": {"content": "ok"}, "finish_reason": "stop"}]}
    usage = {"choices": [], "usage": reply["usage"]}
    return f"data: {json.dumps(chunk)}\n\ndata: {json.dumps(usage)}\n\ndata: [DONE]\n\n".encode()


def _client(tmp_path, answers, sent, plan):
    """A DirectClient whose plan is `plan`, at a stand-in gateway that answers `answers` in
    order (an int is that status with a busy body; "ok" a reply) and records each request."""

    def handler(request):
        body = json.loads(request.content)
        sent.append((request.headers.get(HEADER), body["model"]))
        answer = answers.pop(0) if answers else "ok"
        if answer != "ok":
            return httpx.Response(answer, json=BUSY)
        if body.get("stream"):
            return httpx.Response(
                200, content=_sse(REPLY), headers={"content-type": "text/event-stream"}
            )
        return httpx.Response(200, json=REPLY)

    c = DirectClient(
        sleep=lambda s: None,
        http=httpx.Client(transport=httpx.MockTransport(handler)),
        pace_path=tmp_path / "pace.json",
    )
    c._plan = lambda payload: plan
    return c


def _claude():
    return gateways.claude_plan("sonnet", "gateway-key")


def test_every_retry_of_a_request_sends_its_key_and_a_new_call_a_new_one(tmp_path):
    for streamed in (False, True):
        sent = []
        c = _client(tmp_path, [503, 503, 503], sent, _claude())
        if streamed:
            list(c.turn_stream(MSGS, max_tokens=100))
        else:
            c.turn(MSGS, max_tokens=100)
        assert len(sent) == 4, (streamed, sent)  # three busy answers, then the reply
        keys = {key for key, _ in sent}
        assert len(keys) == 1 and None not in keys, (streamed, sent)
        key = keys.pop()
        assert 8 <= len(key) <= 128 and all(ch.isalnum() or ch in "._:-" for ch in key)

        if streamed:
            list(c.turn_stream(MSGS, max_tokens=100))
        else:
            c.turn(MSGS, max_tokens=100)
        assert sent[-1][0] not in (None, key), streamed  # the same words again: a new turn


def test_a_fallback_model_gets_its_own_key(tmp_path):
    # LLMService refuses a key sent again with another body, and another model is another body.
    gateway = gateways.via_gateway(providers.PROVIDERS["nvidia"])
    plan = [P.Candidate(gateway, "first/model", "k"), P.Candidate(gateway, "second/model", "k")]
    sent = []
    c = _client(tmp_path, [503, 503], sent, plan)
    c.turn(MSGS, max_tokens=100)
    first = {key for key, model in sent if model.endswith("first/model")}
    second = {key for key, model in sent if model.endswith("second/model")}
    assert len(first) == 1 and len(second) == 1 and first != second, sent


def test_the_key_goes_only_to_the_gateway():
    call = {"messages": MSGS, "turn_id": "a" * 32}
    for spec in (providers.PROVIDERS["nvidia"], providers.PROVIDERS["openrouter"]):
        _, headers, _ = providers._request(spec, "k", "m", call, stream=True)
        assert providers.IDEMPOTENCY_HEADER not in headers, spec.name
    _, headers, body = providers._request(gateways.CLAUDE, "k", "m", call, stream=True)
    assert headers[providers.IDEMPOTENCY_HEADER] == providers.idempotency_key("a" * 32, body)


def test_a_changed_request_gets_a_new_key():
    body = {"model": "m", "messages": MSGS, "max_tokens": 100}
    key = providers.idempotency_key("t" * 32, body)
    assert key == providers.idempotency_key("t" * 32, dict(body))
    assert key != providers.idempotency_key("t" * 32, {**body, "max_tokens": 50})
    assert key != providers.idempotency_key("u" * 32, body)
