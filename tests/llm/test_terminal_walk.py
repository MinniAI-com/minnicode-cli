"""A live walk of the dev terminal: what the screen showed that it should not. Each test names
its item."""

# These tests are split by what each one protects; the rest:
#  tests/cli/test_terminal_walk.py, tests/engine/test_terminal_walk.py,
#  tests/memory/test_terminal_walk.py, tests/tools/test_terminal_walk.py

import json

# --- Kimi K3.1 Pro through LLMService: the gateway sends a reply only once it is whole -------


def test_a_reply_that_comes_after_two_minutes_of_silence_is_kept(monkeypatch):
    import httpx

    from minni_code.llm import providers
    from tests.gateways import via_gateway

    clock = [0.0]
    monkeypatch.setattr(providers, "_clock", lambda: clock[0])

    def lines():
        clock[0] = 300.0  # five minutes of nothing, then the whole reply in one chunk
        chunk = {"choices": [{"delta": {"content": "blue on white"}, "finish_reason": "stop"}]}
        yield b"data: " + json.dumps(chunk).encode() + b"\n\n"
        yield b"data: [DONE]\n\n"

    def handler(request):
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=lines())

    http = httpx.Client(transport=httpx.MockTransport(handler))
    spec = via_gateway(providers.NVIDIA)
    events = list(providers.stream(http, spec, "k", "moonshotai/kimi-k3.1-pro", messages=[]))
    assert any("blue on white" in str(e) for e in events)
