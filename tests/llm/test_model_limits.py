"""Model context limits: a request that is too long for the model says so, is
recovered by one compaction and retry, teaches MinniCode that model's limit, and the
compaction point and the reply size follow each model's window where it is known. No network:
httpx.MockTransport and fake clients only."""

import io
import json

import httpx
import pytest
from rich.console import Console

from minni_code.core.config import Config
from minni_code.engine import agent as agent_mod
from minni_code.engine.agent import looks_like_context_overflow
from minni_code.llm import limits as limits_mod
from minni_code.llm import plan as plan_mod
from minni_code.llm.client import BackendError, MinniClient
from minni_code.llm.direct import DirectClient
from minni_code.llm.plan import OPENROUTER_CHAIN
from minni_code.safety import AutoApprove
from tests.cases import each_case

MSGS = [{"role": "user", "content": "hi"}]
NV_HOST, OR_HOST = "integrate.api.nvidia.com", "openrouter.ai"
OVERFLOW = (
    "This model's maximum context length is 131072 tokens. However, you requested 140000 "
    "tokens (123616 in the messages, 16384 in the completion). Please reduce the length."
)

# ---- reading a provider's "too long" message ---------------------------------------------


def _case_test_the_limit_a_provider_states_is_read(text, limit):
    assert limits_mod.looks_like_overflow(text)
    assert limits_mod.parse_limit(text) == limit


def test_the_limit_a_provider_states_is_read():
    each_case(
        _case_test_the_limit_a_provider_states_is_read,
        "text,limit",
        [
            (OVERFLOW, 131072),
            ("context length of 32,768 tokens exceeded", 32768),
            ("prompt is too long: 210000 tokens > 200000 maximum", 200000),
            ("Input validation error: inputs tokens + max_new_tokens must be <= 8192", 8192),
            ("the request exceeds the model's context window", None),
        ],
    )


def _case_test_other_errors_are_not_overflow(text):
    assert not limits_mod.looks_like_overflow(text)


def test_other_errors_are_not_overflow():
    each_case(
        _case_test_other_errors_are_not_overflow,
        "text",
        ["rate limit reached", "invalid tool schema", ""],
    )


# ---- what MinniCode knows about each model ------------------------------------------------


def test_a_learned_limit_is_kept_on_disk_and_read_back(tmp_path):
    a = limits_mod.ModelLimits(tmp_path)
    a.learn("nvidia", "z-ai/glm-5.3", 131072)
    b = limits_mod.ModelLimits(tmp_path)
    assert b.window("nvidia", "z-ai/glm-5.3") == 131072
    assert b.window("nvidia", "moonshotai/kimi-k2.6") is None


def test_the_catalog_gives_window_and_reply_cap_and_a_learned_limit_wins(tmp_path):
    lim = limits_mod.ModelLimits(tmp_path, clock=lambda: 1_000_000.0)
    lim.refresh(lambda: {"poolside/laguna-s-2.1:free": (262144, 32768)})
    assert lim.window("openrouter", "poolside/laguna-s-2.1:free") == 262144
    assert lim.max_output("openrouter", "poolside/laguna-s-2.1:free") == 32768
    lim.learn("openrouter", "poolside/laguna-s-2.1:free", 200000)  # what the provider enforced
    assert lim.window("openrouter", "poolside/laguna-s-2.1:free") == 200000


def test_the_catalog_is_fetched_at_most_once_a_day(tmp_path):
    now = [1_000_000.0]
    calls = []

    def fetch():
        calls.append(1)
        return {"m": (100000, 4096)}

    lim = limits_mod.ModelLimits(tmp_path, clock=lambda: now[0])
    lim.refresh(fetch)
    limits_mod.ModelLimits(tmp_path, clock=lambda: now[0]).refresh(fetch)
    now[0] += limits_mod.CATALOG_MAX_AGE_S + 1
    limits_mod.ModelLimits(tmp_path, clock=lambda: now[0]).refresh(fetch)
    assert len(calls) == 2


def test_a_failing_catalog_never_raises_and_keeps_what_was_known(tmp_path):
    lim = limits_mod.ModelLimits(tmp_path)
    lim.learn("nvidia", "x", 65536)

    def down():
        raise httpx.ConnectError("offline")

    lim.refresh(down)
    assert lim.window("nvidia", "x") == 65536


def test_a_corrupt_limits_file_is_ignored(tmp_path):
    (tmp_path / limits_mod.FILE_NAME).write_text("{not json")
    assert limits_mod.ModelLimits(tmp_path).window("nvidia", "x") is None


def test_a_session_without_a_model_reads_the_providers_default(tmp_path):
    lim = limits_mod.ModelLimits(tmp_path)
    lim.learn("nvidia", plan_mod.NVIDIA_CHAIN[0], 131072)
    assert lim.window("nvidia", None) == 131072


def _case_test_the_compaction_point_follows_the_window(configured, window, max_tokens, expected):
    assert limits_mod.compact_point(configured, window, max_tokens) == expected


def test_the_compaction_point_follows_the_window():
    each_case(
        _case_test_the_compaction_point_follows_the_window,
        "configured,window,max_tokens,expected",
        [
            (60000, None, 16384, 60000),  # unknown window: as before
            (60000, 262144, 16384, 60000),  # a big window: the setting is lower
            (60000, 32768, 16384, 8192),  # 75% of 32k, minus room for the reply
            (60000, 8192, 16384, 5000),  # never below MIN_COMPACT_TOKENS
            (600000, 256000, 16384, 175616),  # the default, lowered to fit a 256k window
            (0, 32768, 16384, 0),  # 0 turns size compaction off, and stays off
        ],
    )


# ---- the plan: the reason is kept, the limit learned, the reply capped ---------------------


def _done_stream():
    lines = [
        {"choices": [{"delta": {"content": "ok"}}]},
        {"choices": [{"delta": {}, "finish_reason": "stop"}]},
    ]
    return ("".join(f"data: {json.dumps(x)}\n\n" for x in lines) + "data: [DONE]\n\n").encode()


def _direct(handler, tmp_path, **kw):
    http = httpx.Client(transport=httpx.MockTransport(handler))
    return DirectClient(
        "sk-or-k",
        "nvapi-k",
        http=http,
        sleep=lambda s: None,
        limits=limits_mod.ModelLimits(tmp_path),
        **kw,
    )


def test_a_too_long_request_says_why_instead_of_a_bare_400(tmp_path):
    seen = []

    def handler(request):
        seen.append(request.url.host)
        return httpx.Response(400, json={"error": {"message": OVERFLOW}})

    c = _direct(handler, tmp_path)
    with pytest.raises(BackendError) as e:
        c.turn(MSGS, provider="nvidia")
    assert e.value.overflow
    assert e.value.context_limit == 131072
    assert "maximum context length is 131072" in str(e.value)
    assert looks_like_context_overflow(str(e.value))  # the hint fires again (dead since 0.7.0)
    assert seen == [NV_HOST]  # not retried, and no other model tried


def test_the_limit_is_learned_for_that_model(tmp_path):
    c = _direct(lambda r: httpx.Response(400, json={"error": {"message": OVERFLOW}}), tmp_path)
    with pytest.raises(BackendError):
        c.turn(MSGS, provider="nvidia", model="z-ai/glm-5.3")
    assert limits_mod.ModelLimits(tmp_path).window("nvidia", "z-ai/glm-5.3") == 131072


def test_an_ordinary_400_is_unchanged(tmp_path):
    c = _direct(
        lambda r: httpx.Response(400, json={"error": {"message": "bad tool schema"}}), tmp_path
    )
    with pytest.raises(BackendError) as e:
        c.turn(MSGS, provider="nvidia")
    assert not e.value.overflow
    assert str(e.value).startswith("nvidia provider error (HTTP 400) on ")


def test_the_reply_size_is_capped_to_the_models_catalog_maximum(tmp_path):
    bodies = []

    def handler(request):
        bodies.append(json.loads(request.content))
        return httpx.Response(200, content=_done_stream())

    lim = limits_mod.ModelLimits(tmp_path)
    lim.refresh(lambda: {OPENROUTER_CHAIN[0]: (262144, 8192)})  # the chain head answers
    c = DirectClient(
        "sk-or-k",
        "",
        http=httpx.Client(transport=httpx.MockTransport(handler)),
        sleep=lambda s: None,
        limits=lim,
    )
    list(c.turn_stream(MSGS, provider="openrouter", max_tokens=16384))
    assert bodies[0]["max_tokens"] == 8192


def test_the_catalog_is_read_without_a_key(tmp_path):
    seen = []

    def handler(request):
        seen.append((request.url.host, request.url.path, request.headers.get("authorization")))
        return httpx.Response(
            200,
            json={
                "data": [
                    {
                        "id": "poolside/laguna-s-2.1:free",
                        "context_length": 262144,
                        "top_provider": {"max_completion_tokens": 32768},
                    },
                    {"id": "no-limits"},
                ]
            },
        )

    c = _direct(handler, tmp_path)
    got = c.catalog_limits()
    assert got == {"poolside/laguna-s-2.1:free": (262144, 32768)}
    assert seen == [(OR_HOST, "/api/v1/models", None)]


# ---- the turn: one compaction and one retry -----------------------------------------------


class _Scripted(MinniClient):
    """turn_stream answers from a script: an exception to raise or a done payload."""

    def __init__(self, script, summary="summary of earlier work"):
        super().__init__(sleep=lambda s: None)
        self.script, self.summary, self.calls, self.sent = list(script), summary, 0, []

    def turn_stream(
        self, messages, tools=None, tool_choice="auto", provider=None, model=None, **kw
    ):
        self.calls += 1
        self.sent.append([dict(m) for m in messages])
        item = self.script.pop(0)
        if isinstance(item, Exception):
            raise item
        yield ("done", item)

    def turn(self, messages, tools=None, provider=None, model=None, **kw):
        return {"message": {"content": self.summary}, "usage": None}


def _too_long():
    return BackendError(
        f"nvidia provider error (HTTP 400): {OVERFLOW}", overflow=True, context_limit=131072
    )


def _reply(text="done"):
    return {
        "message": {"role": "assistant", "content": text, "tool_calls": None},
        "finish_reason": "stop",
        "usage": {"input_tokens": 10, "output_tokens": 2},
    }


def _history(n=8):
    out = [{"role": "system", "content": "sys"}]
    for i in range(n):
        out.append({"role": "user", "content": f"earlier question {i}"})
        out.append({"role": "assistant", "content": f"earlier answer {i}", "tool_calls": None})
    return out


def _turn(tmp_path, client, messages):
    console = Console(file=io.StringIO(), force_terminal=False, width=200)
    cfg = Config(provider="nvidia", model=None, root=str(tmp_path))
    ok = agent_mod.run_turn(
        console,
        cfg,
        client,
        AutoApprove(),
        messages,
        {"input_tokens": 0, "output_tokens": 0},
        "the new request, word for word",
        stats={},
    )
    return ok, console.file.getvalue()


def test_a_too_long_turn_is_compacted_and_retried_once(tmp_path):
    client = _Scripted([_too_long(), _reply("done")])
    messages = _history()
    ok, out = _turn(tmp_path, client, messages)
    assert ok
    assert client.calls == 2
    assert len(client.sent[1]) < len(client.sent[0])  # the retry was smaller
    assert any("the new request, word for word" in str(m.get("content")) for m in client.sent[1])
    assert "too long" in out and "compact" in out
    assert messages[-1]["content"] == "done"


def test_still_too_long_after_one_compaction_stops_with_the_hint(tmp_path):
    client = _Scripted([_too_long(), _too_long(), _reply()])
    messages = _history()
    ok, out = _turn(tmp_path, client, messages)
    assert not ok
    assert client.calls == 2  # one retry, never a loop
    assert "no longer fits the model's context window" in out


def test_status_shows_the_window_and_the_compaction_point(tmp_path):
    from minni_code.cli import commands

    lim = limits_mod.ModelLimits(tmp_path)
    lim.learn("nvidia", plan_mod.NVIDIA_CHAIN[0], 32768)
    client = MinniClient()
    client.limits = lim
    line = commands.context_line(
        Config(provider="nvidia", model=None, root=str(tmp_path)), client, 4100
    )
    assert "4,100" in line and "32,768" in line and "8,192" in line
    client.limits = limits_mod.ModelLimits(tmp_path / "other")
    line = commands.context_line(
        Config(provider="nvidia", model=None, root=str(tmp_path)), client, 0
    )
    assert line == "context:  0 tokens (compacts at 600,000)"


def test_a_too_long_streamed_request_says_why_too(tmp_path):
    c = _direct(lambda r: httpx.Response(400, json={"error": {"message": OVERFLOW}}), tmp_path)
    with pytest.raises(BackendError) as e:
        list(c.turn_stream(MSGS))
    assert e.value.overflow and e.value.context_limit == 131072


def test_a_too_long_error_inside_the_stream_is_not_mistaken_for_a_busy_model(tmp_path):
    # Some providers answer 200 and then send the refusal as an error event, with no code.
    seen = []

    def handler(request):
        seen.append(request.url.host)
        body = "data: " + json.dumps({"error": {"message": OVERFLOW}}) + "\n\n"
        return httpx.Response(200, content=body.encode())

    c = _direct(handler, tmp_path)
    with pytest.raises(BackendError) as e:
        list(c.turn_stream(MSGS, provider="nvidia"))
    assert e.value.overflow
    assert seen == [NV_HOST]  # no walk through the other five models, no 13-minute retry
