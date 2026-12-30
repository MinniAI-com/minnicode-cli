"""Direct mode: an installed MinniCode calls NVIDIA and OpenRouter itself, so the user's keys
go from their disk to those two hosts only, never to Minni. Every test runs on
httpx.MockTransport: no network."""

import json

import httpx
import pytest

from minni_code.llm import client as client_mod
from minni_code.llm import plan, providers
from minni_code.llm.client import BUDGET_EXHAUSTED_PREFIX, BackendError, MinniClient
from minni_code.llm.direct import DirectClient

NV, OR = plan.NVIDIA_CHAIN, plan.OPENROUTER_CHAIN
MSGS = [{"role": "user", "content": "hi"}]


def _sse(*chunks) -> bytes:
    lines = [": OPENROUTER PROCESSING", ""]
    for c in chunks:
        lines += [f"data: {json.dumps(c)}", ""]
    lines += ["data: [DONE]", ""]
    return "\n".join(lines).encode()


def _ok_stream(text="hello"):
    return _sse(
        {"choices": [{"delta": {"content": text}}]},
        {
            "choices": [
                {
                    "delta": {
                        "tool_calls": [
                            {
                                "index": 0,
                                "id": "c1",
                                "function": {"name": "read_file", "arguments": '{"pa'},
                            }
                        ]
                    }
                }
            ]
        },
        {
            "choices": [
                {"delta": {"tool_calls": [{"index": 0, "function": {"arguments": 'th": "a.py"}'}}]}}
            ]
        },
        {"choices": [{"delta": {}, "finish_reason": "tool_calls"}]},
        {
            "choices": [],
            "usage": {
                "prompt_tokens": 10,
                "completion_tokens": 3,
                "prompt_tokens_details": {"cached_tokens": 4},
            },
        },
    )


class Recorder:
    """A mock provider: answers per (host, model) from a script; records requests."""

    def __init__(self, script):
        self.script = {k: list(v) for k, v in script.items()}
        self.requests = []
        self.headers = {}  # host -> the headers of the last request to it

    def __call__(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content or b"{}")
        self.headers[request.url.host] = request.headers
        self.requests.append((request.url.host, request.headers.get("authorization"), body))
        outcome = self.script[(request.url.host, body.get("model"))].pop(0)
        if isinstance(outcome, httpx.Response):
            return outcome
        status, payload = outcome
        if isinstance(payload, bytes):
            return httpx.Response(status, content=payload)
        return httpx.Response(status, json=payload)


NV_HOST, OR_HOST = "integrate.api.nvidia.com", "openrouter.ai"


NOON_UTC = 86_400.0 * 20_000 + 43_200.0  # a fixed clock: resets are hours away


def _client(recorder, nvidia="nvapi-k", openrouter="sk-or-k", counter=None, sleeps=None):
    http = httpx.Client(transport=httpx.MockTransport(recorder))
    return DirectClient(
        openrouter_api_key=openrouter,
        nvidia_api_key=nvidia,
        http=http,
        sleep=(sleeps.append if sleeps is not None else (lambda s: None)),
        counter=counter,
        clock=lambda: NOON_UTC,
    )


def _stream(c, **kw):
    return list(c.turn_stream(MSGS, tools=[{"type": "function"}], **kw))


def test_nvidia_streams_text_and_a_whole_tool_call():
    rec = Recorder({(NV_HOST, NV[0]): [(200, _ok_stream())]})
    events = _stream(_client(rec), provider="nvidia")
    assert events[0] == ("text", "hello")
    done = events[-1][1]
    assert (done["provider"], done["model"]) == ("nvidia", "nvidia/nemotron-3.5-super-vl-120b-a12b")
    assert done["message"]["tool_calls"][0]["function"] == {
        "name": "read_file",
        "arguments": '{"path": "a.py"}',
    }
    assert done["usage"] == {"input_tokens": 10, "output_tokens": 3, "cache_read_input_tokens": 4}
    host, auth, body = rec.requests[0]
    assert (host, auth) == (NV_HOST, "Bearer nvapi-k")
    assert body["chat_template_kwargs"] == {"enable_thinking": False, "thinking": False}
    assert body["stream_options"] == {"include_usage": True}


def test_the_keys_only_ever_go_to_nvidia_and_openrouter():
    rec = Recorder(
        {(NV_HOST, NV[0]): [(429, {"error": "busy"})], (OR_HOST, OR[0]): [(200, _ok_stream())]}
    )
    _stream(_client(rec), provider="nvidia")
    assert {h for h, _, _ in rec.requests} == {NV_HOST, OR_HOST}
    assert dict(((h, a) for h, a, _ in rec.requests)) == {
        NV_HOST: "Bearer nvapi-k",
        OR_HOST: "Bearer sk-or-k",
    }
    # What app is asking is OpenRouter's to know, and nobody else's.
    app = ("http-referer", "x-title", "x-openrouter-categories")
    assert [rec.headers[OR_HOST].get(h) for h in app] == [
        "https://minniai.com",
        "MinniCode",
        "cli-agent",
    ]
    assert [rec.headers[NV_HOST].get(h) for h in app] == [None] * 3


def test_minnicode_has_no_backend_route_at_all():
    # MinniCode runs on the user's own keys: no backend URL, no Minni host, no key header; the
    # base client has no transport.
    assert not hasattr(client_mod, "TRUSTED_BACKEND_HOSTS")
    assert not hasattr(client_mod, "is_minni_hosted")
    with pytest.raises(NotImplementedError):
        MinniClient()._turn_once({})
    # No Minni host: the two providers' own hosts are all there is.
    assert {spec.base_url for spec in providers.PROVIDERS.values()} == {
        "https://integrate.api.nvidia.com/v1",
        "https://openrouter.ai/api/v1",
    }


def test_an_nvidia_429_falls_to_openrouter_and_only_openrouter_counts(tmp_path):
    from minni_code.llm import requests_today

    counter = requests_today.RequestCounter(tmp_path, "sk-or-k", 50)
    rec = Recorder(
        {(NV_HOST, NV[0]): [(429, {"error": "x"})], (OR_HOST, OR[0]): [(200, _ok_stream())]}
    )
    events = _stream(_client(rec, counter=counter), provider="nvidia")
    assert events[-1][1]["provider"] == "openrouter"
    assert [m for _, _, m in [(h, a, b["model"]) for h, a, b in rec.requests]] == [NV[0], OR[0]]
    assert counter.used() == 1


def test_a_refused_nvidia_key_alone_is_reported_at_once():
    rec = Recorder({(NV_HOST, NV[0]): [(401, {"error": "bad key"})]})
    with pytest.raises(BackendError) as e:
        _stream(_client(rec, openrouter=""))
    assert "NVIDIA rejected your key (HTTP 401)" in str(e.value)
    assert "build.nvidia.com/settings/api-keys" in str(e.value)
    assert len(rec.requests) == 1  # no retry on a refused key


def test_a_spent_openrouter_day_without_nvidia_is_reported_with_the_reset():
    day = {"error": {"message": "Rate limit exceeded: free-models-per-day", "code": 429}}
    rec = Recorder({(OR_HOST, OR[0]): [(429, day)]})
    with pytest.raises(BackendError) as e:
        _client(rec, nvidia="").turn(MSGS)
    assert str(e.value).startswith(BUDGET_EXHAUSTED_PREFIX)
    assert "NVIDIA key" in str(e.value)


def test_busy_models_are_retried_with_backoff_then_give_up(monkeypatch):
    monkeypatch.setattr(client_mod, "RETRY_DELAYS", (1.0, 2.0))
    script = {(NV_HOST, m): [(503, {"e": 1})] * 3 for m in NV}
    script[(NV_HOST, NV[0])] *= 2  # the picked model is asked once more when busy
    rec = Recorder(script)
    sleeps = []
    with pytest.raises(BackendError) as e:
        _client(rec, openrouter="", sleeps=sleeps).turn(MSGS)
    assert "nvidia provider error (HTTP 503)" in str(e.value)
    assert "gave up after 3 attempts" in str(e.value)
    busy = plan.BUSY_RETRY_S
    assert sleeps == [busy, 1.0, busy, 2.0, busy]


def test_a_repetition_collapse_moves_to_the_next_model():
    looping = _sse({"choices": [{"delta": {"content": "ab" * 300}}]})
    # The retry asks NV[0] again (one failure does not open its breaker); busy now, it falls
    # to NV[1]. The script ran dry there before, an IndexError the plan took for a provider's.
    rec = Recorder(
        {
            # Busy, it is asked once more (plan.BUSY_RETRY_S), then falls to NV[1].
            (NV_HOST, NV[0]): [(200, looping), (503, {"error": "busy"}), (503, {"error": "busy"})],
            (NV_HOST, NV[1]): [(200, _ok_stream("fine"))],
        }
    )
    events = _stream(_client(rec, openrouter=""))
    # The collapse is caught after its first fragment went out, so the client
    # discards that text (restart) and the retry lands on the next model.
    assert ("restart", None) in events
    assert events[-1][1]["model"] == NV[1]
    said = [e for e in events if e[0] != "progress"]  # the tool call's pieces
    assert said[-2] == ("text", "fine")


def test_an_openrouter_picked_paid_model_is_tried_alone():
    cands = plan.coding_plan("openrouter", "deepseek/deepseek-v4-flash", "sk", "nv")
    assert [c.model for c in cands][:1] == ["deepseek/deepseek-v4-flash"]
    assert cands[1].spec.name == "nvidia"


def test_catalogs_come_from_the_providers_without_a_key():
    seen = []

    def handler(request):
        seen.append((request.url.host, request.headers.get("authorization")))
        return httpx.Response(200, json={"data": [{"id": "b"}, {"id": "a"}]})

    c = DirectClient("sk", "nv", http=httpx.Client(transport=httpx.MockTransport(handler)))
    out = c.list_models("nvidia")
    assert out["providers"]["nvidia"]["models"] == ["a", "b"]
    assert seen == [(NV_HOST, None)]


def test_strip_thinking():
    assert providers.strip_thinking("<think>x</think> answer") == "answer"
    assert providers.strip_thinking("ok <think>cut off") == "ok"


def test_every_session_uses_the_direct_client(tmp_path):
    from minni_code.core.config import Config
    from minni_code.engine import session_life

    cfg = Config(provider="nvidia", model=None, root=str(tmp_path), nvidia_api_key="nv")
    assert isinstance(session_life.make_client(cfg), DirectClient)


def test_no_key_for_the_session_is_said_at_once_and_never_retried_as_busy():
    """No NVIDIA key read "provider error (HTTP 503)" and was retried 30 times as a busy
    provider."""
    client = DirectClient(sleep=lambda s: pytest.fail("retried"))
    with pytest.raises(BackendError) as e:
        client.turn([{"role": "user", "content": "hi"}], provider="nvidia", model="m")
    assert str(e.value) == "No NVIDIA key is saved, so nothing was sent. /models adds one."
    assert not MinniClient._transient(e.value)


def test_a_busy_picked_model_is_asked_once_more_before_the_plan_falls_back():
    # NVIDIA's Kimi K3.1 Pro answered 529 "overloaded" in under a second on and off, and the
    # first 529 sent the reply to Nemotron. Now it waits plan.BUSY_RETRY_S and asks once more.
    kimi = "moonshotai/kimi-k3.1-pro"
    rec = Recorder({(NV_HOST, kimi): [(529, {"error": "overloaded"}), (200, _ok_stream("hi"))]})
    sleeps = []
    events = _stream(_client(rec, sleeps=sleeps), provider="nvidia", model=kimi)
    assert events[-1][1]["model"] == kimi and "passed_over" not in events[-1][1]
    assert [b["model"] for _, _, b in rec.requests] == [kimi, kimi]
    assert plan.BUSY_RETRY_S in sleeps


def test_still_busy_falls_back_once_and_the_note_says_why():
    kimi = "moonshotai/kimi-k3.1-pro"
    gateway_529 = {"detail": "nvidia provider error (HTTP 529)"}  # LLMService's 503
    rec = Recorder(
        {
            (NV_HOST, kimi): [(503, gateway_529), (503, gateway_529)],
            (NV_HOST, NV[0]): [(200, _ok_stream())],
        }
    )
    events = _stream(_client(rec), provider="nvidia", model=kimi)
    done = events[-1][1]
    assert done["model"] == NV[0] and done["passed_over"] == "was overloaded (HTTP 529)"
    assert [b["model"] for _, _, b in rec.requests] == [kimi, kimi, NV[0]]  # one retry only
    # A model that is not busy (404) is not asked again, and a fallback model never is.
    rec = Recorder(
        {(NV_HOST, kimi): [(404, {"error": "gone"})], (NV_HOST, NV[0]): [(200, _ok_stream())]}
    )
    done = _stream(_client(rec), provider="nvidia", model=kimi)[-1][1]
    assert [b["model"] for _, _, b in rec.requests] == [kimi, NV[0]]
    assert done["passed_over"] == "is not served now (HTTP 404)"


KIMI = "moonshotai/kimi-k3.1-pro"


def test_one_nvidia_key_reaches_a_model_that_answers():
    """NVIDIA's first model down (404), or a saved choice NVIDIA has shut down (410)."""
    gone = "mistralai/mistral-large-4-1t-a52b"
    down = (404, {"error": "not found"})
    rec = Recorder(
        {
            (NV_HOST, NV[0]): [down],
            (NV_HOST, NV[1]): [(200, _ok_stream())],
        }
    )
    done = _stream(_client(rec, openrouter=""), provider="nvidia")[-1][1]
    assert done["model"] == NV[1]
    rec = Recorder(
        {(NV_HOST, gone): [(410, {"error": "gone"})], (NV_HOST, NV[0]): [(200, _ok_stream())]}
    )
    done = _stream(_client(rec, openrouter=""), provider="nvidia", model=gone)[-1][1]
    assert done["model"] == NV[0] and done["passed_over"] == "is not served now (HTTP 410)"


def _held(status, detail, wait):
    return httpx.Response(status, json={"detail": detail}, headers={"Retry-After": str(wait)})


def test_nvidia_limiting_one_model_skips_only_that_model():
    # A 429 on Kimi skipped every NVIDIA model for 60 s and the reply went to OpenRouter.
    limited = _held(429, f"nvidia rate-limited {KIMI}; retry after 20s", 20)
    rec = Recorder(
        {(NV_HOST, KIMI): [limited], (NV_HOST, NV[0]): [(200, _ok_stream()), (200, _ok_stream())]}
    )
    c = _client(rec)
    done = _stream(c, provider="nvidia", model=KIMI)[-1][1]
    assert (done["provider"], done["model"]) == ("nvidia", NV[0])  # NVIDIA's next model
    assert done["passed_over"] == "was rate-limited by NVIDIA (HTTP 429)"
    assert c._runner.breaker.seconds_left(KIMI) == 20.0  # held for its Retry-After
    _stream(c, provider="nvidia", model=KIMI)  # held: not asked again yet
    assert [b["model"] for _, _, b in rec.requests] == [KIMI, NV[0], NV[0]]


def test_minnis_own_limit_skips_the_whole_key():
    minni = _held(429, "the free models' per-minute limit is reached; retry after 30s", 30)
    rec = Recorder({(NV_HOST, KIMI): [minni], (OR_HOST, OR[0]): [(200, _ok_stream())]})
    done = _stream(_client(rec), provider="nvidia", model=KIMI)[-1][1]
    assert done["provider"] == "openrouter"  # no other NVIDIA model on the same key
    assert done["passed_over"] == "hit Minni's per-minute free-model limit (HTTP 429)"
    assert {h for h, _, _ in rec.requests} == {NV_HOST, OR_HOST}
    assert sum(1 for h, _, _ in rec.requests if h == NV_HOST) == 1


def test_a_paused_model_is_skipped_for_its_retry_after_and_not_asked_again_in_4_s():
    pause = _held(503, f"{KIMI} paused for 90s after repeated provider errors", 90)
    sleeps = []
    rec = Recorder({(NV_HOST, KIMI): [pause], (NV_HOST, NV[0]): [(200, _ok_stream())]})
    c = _client(rec, sleeps=sleeps)
    done = _stream(c, provider="nvidia", model=KIMI)[-1][1]
    assert done["model"] == NV[0]
    assert done["passed_over"] == (
        "was paused for 90s by Minni's LLMService after the provider's repeated errors (HTTP 503)"
    )
    assert [b["model"] for _, _, b in rec.requests] == [KIMI, NV[0]]  # no busy retry
    assert plan.BUSY_RETRY_S not in sleeps and c._runner.breaker.seconds_left(KIMI) == 90.0


def test_a_streamed_tool_call_says_its_arguments_as_they_arrive():
    # A 64 s write_file through LLMService showed no tokens and "still waiting for the model"
    # while the gateway streamed 400 pieces of its arguments.
    rec = Recorder({(NV_HOST, NV[0]): [(200, _ok_stream())]})
    events = _stream(_client(rec), provider="nvidia")
    assert [p for kind, p in events if kind == "progress"] == [len('{"pa'), len('th": "a.py"}')]
    assert events[-1][0] == "done"
