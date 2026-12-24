"""Claude on the person's own Anthropic API key (llm/anthropic_api.py): what is sent, what comes
back, what a failure says, and that nothing else ever stands in for it. No call leaves the
computer: every test drives httpx.MockTransport."""

import json

import httpx
import pytest

from minni_code.core import config
from minni_code.llm import anthropic_api, claudecli, plan, providers
from minni_code.llm.client import BackendError
from minni_code.llm.direct import DirectClient
from tests.cases import each_case

KEY = "sk-ant-api03-" + "k" * 80
TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "read_file",
            "description": "Read",
            "parameters": {"type": "object", "properties": {"path": {"type": "string"}}},
        },
    }
]


@pytest.fixture(autouse=True)
def no_kept_replies():
    anthropic_api._KEPT.clear()


def _reply(*content, stop="end_turn", usage=None, **more):
    usage = usage or {"input_tokens": 10, "output_tokens": 5}
    return {"content": list(content), "stop_reason": stop, "usage": usage, **more}


def _text(words):
    return {"type": "text", "text": words}


def _use(call_id, name="read_file", **args):
    return {"type": "tool_use", "id": call_id, "name": name, "input": args}


def _client(answer, **keys):
    """A DirectClient whose every request is kept in `sent` and answered by `answer`."""
    sent = []

    def handler(request):
        sent.append(request)
        got = answer(request) if callable(answer) else answer
        return got if isinstance(got, httpx.Response) else httpx.Response(200, json=got)

    http = httpx.Client(transport=httpx.MockTransport(handler))
    key = keys.pop("anthropic_api_key", KEY)
    client = DirectClient(anthropic_api_key=key, http=http, sleep=lambda s: None, **keys)
    return client, sent


def _ask(client, messages=None, model="claude-sonnet-5-6", **more):
    messages = messages or [{"role": "user", "content": "hi"}]
    return client.turn(messages, provider="anthropic", model=model, **more)


def _body(request):
    return json.loads(request.content)


def _sse(*events):
    return "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events)


def test_the_key_goes_only_to_anthropic_and_the_request_is_in_its_shape():
    client, sent = _client(_reply(_text("hello")), nvidia_api_key="nvapi-x")
    messages = [{"role": "system", "content": "Rules."}, {"role": "user", "content": "hi"}]
    out = _ask(client, messages, tools=TOOLS, max_tokens=1000)
    assert out["message"]["content"] == "hello"
    assert out["provider"] == "anthropic"
    (request,) = sent
    assert str(request.url) == "https://api.anthropic.com/v1/messages"
    assert request.headers["x-api-key"] == KEY
    assert request.headers["anthropic-version"] == anthropic_api.API_VERSION
    assert "authorization" not in request.headers
    body = _body(request)
    assert body["system"] == "Rules."
    assert body["messages"] == [{"role": "user", "content": [_text("hi")]}]
    assert body["tools"][0]["name"] == "read_file"
    assert body["tools"][0]["input_schema"]["type"] == "object"
    assert body["tool_choice"] == {"type": "auto"}
    assert body["max_tokens"] == 1000 + anthropic_api.THINKING_ROOM
    assert body["thinking"]["type"] == "adaptive"
    assert not {"temperature", "top_p", "top_k"} & set(body)


def test_an_address_in_the_environment_never_moves_the_key(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "https://example.test")
    client, sent = _client(_reply(_text("ok")))
    _ask(client)
    assert sent[0].url.host == "api.anthropic.com"


def test_effort_and_thinking_go_only_to_models_that_take_them():
    def check(model, effort, sent):
        call = {"max_tokens": 100, "effort": effort}
        _, headers, body = anthropic_api.request(providers.ANTHROPIC, KEY, model, [], call, False)
        assert (body.get("output_config") or {}).get("effort") == sent
        assert ("thinking" in body) == (sent is not None)
        assert ("anthropic-beta" in headers) == (sent is not None)

    each_case(
        check,
        *(
            (
                "model, effort, sent",
                [
                    ("claude-opus-5-6", "xhigh", "xhigh"),
                    ("claude-opus-4-6", "xhigh", "high"),  # xhigh came with 4.7
                    ("claude-haiku-4-5", "high", None),  # takes neither thinking nor effort
                    ("claude-something-new", "high", None),
                ],
            )
        ),
    )


def test_the_effort_is_the_persons_setting():
    client, sent = _client(_reply(_text("ok")))
    client.set_claude_effort("low")
    _ask(client)
    assert _body(sent[0])["output_config"] == {"effort": "low"}


def _call(call_id, args="{}", name="read_file"):
    return {"id": call_id, "type": "function", "function": {"name": name, "arguments": args}}


def test_every_tool_call_is_answered_right_after_it():
    history = [
        {"role": "user", "content": "go"},
        {
            "role": "assistant",
            "content": None,
            "tool_calls": [_call("functions.read:0", '{"path": "a"}'), _call("b", "not json")],
        },
        {"role": "tool", "tool_call_id": "b", "content": "B"},
        {"role": "user", "content": "(a note)"},
        {"role": "assistant", "content": "", "tool_calls": [_call("functions.read:0")]},
        {"role": "tool", "tool_call_id": "functions.read:0", "content": ""},
        {"role": "tool", "tool_call_id": "gone", "content": "an old result"},
    ]
    _, out = anthropic_api.translate(history)
    assert [m["role"] for m in out] == ["user", "assistant", "user", "assistant", "user"]
    first, second = out[1]["content"]
    assert first["id"] == "functions_read_0" and first["input"] == {"path": "a"}
    assert second["input"] == {"INVALID_JSON": "not json"}
    answers = out[2]["content"]
    assert [b["type"] for b in answers] == ["tool_result", "tool_result", "text"]
    assert {b["tool_use_id"] for b in answers[:2]} == {"functions_read_0", "b"}
    assert out[3]["content"][0]["id"] == "functions_read_0_2"  # an id is used once
    assert out[4]["content"][0]["tool_use_id"] == "functions_read_0_2"
    assert out[4]["content"][1] == _text("an old result")


def test_a_conversation_starts_and_ends_with_the_person():
    for history in ([], [{"role": "assistant", "content": "hello"}]):
        _, out = anthropic_api.translate(history)
        assert out[0]["role"] == out[-1]["role"] == "user"


def test_a_picture_is_sent_as_a_picture():
    url = "data:image/png;base64,AAAA"
    content = [{"type": "text", "text": "see"}, {"type": "image_url", "image_url": {"url": url}}]
    _, out = anthropic_api.translate([{"role": "user", "content": content}])
    source = {"type": "base64", "media_type": "image/png", "data": "AAAA"}
    assert out[0]["content"][1] == {"type": "image", "source": source}


def test_thinking_goes_back_only_while_the_reply_is_unchanged():
    thought = {"type": "thinking", "thinking": "", "signature": "sig"}
    client, sent = _client(
        _reply(thought, _text("Reading."), _use("t1", path="a"), stop="tool_use")
    )
    said = _ask(client, tools=TOOLS)["message"]
    assert "sig" not in json.dumps(said)  # never in the saved conversation
    history = [{"role": "user", "content": "hi"}, said]
    history.append({"role": "tool", "tool_call_id": "t1", "content": "A"})
    _ask(client, history, tools=TOOLS)
    assert _body(sent[1])["messages"][1]["content"][0] == thought
    changed = [history[0], {**said, "content": "Other words."}, history[2]]
    _ask(client, changed, tools=TOOLS)
    assert "sig" not in sent[2].content.decode()


def _stream_events(**end):
    return [
        {
            "type": "message_start",
            "message": {"usage": {"input_tokens": 3, "cache_read_input_tokens": 7}},
        },
        {"type": "ping"},
        {"type": "content_block_start", "index": 0, "content_block": _text("")},
        {
            "type": "content_block_delta",
            "index": 0,
            "delta": {"type": "text_delta", "text": "Read"},
        },
        {
            "type": "content_block_delta",
            "index": 0,
            "delta": {"type": "text_delta", "text": "ing."},
        },
        {"type": "content_block_start", "index": 1, "content_block": _use("t1")},
        {
            "type": "content_block_delta",
            "index": 1,
            "delta": {"type": "input_json_delta", "partial_json": '{"path": '},
        },
        {
            "type": "content_block_delta",
            "index": 1,
            "delta": {"type": "input_json_delta", "partial_json": '"a"}'},
        },
        {
            "type": "message_delta",
            "delta": {"stop_reason": "tool_use"},
            "usage": {"output_tokens": 9},
        },
        {"type": "message_stop"},
    ]


def _streamed(client):
    messages = [{"role": "user", "content": "hi"}]
    model = "claude-sonnet-5-6"
    return list(client.turn_stream(messages, tools=TOOLS, provider="anthropic", model=model))


def test_a_streamed_reply():
    client, sent = _client(lambda r: httpx.Response(200, text=_sse(*_stream_events())))
    events = _streamed(client)
    assert "".join(e[1] for e in events if e[0] == "text") == "Reading."
    done = events[-1][1]
    assert done["finish_reason"] == "tool_calls"
    assert json.loads(done["message"]["tool_calls"][0]["function"]["arguments"]) == {"path": "a"}
    assert done["usage"]["input_tokens"] == 10  # the cached ones counted, and listed apart
    assert done["usage"]["cache_read_input_tokens"] == 7
    assert done["usage"]["output_tokens"] == 9
    body = _body(sent[0])
    assert body["stream"] is True and body["tools"][0]["eager_input_streaming"] is True


def test_a_stream_cut_short_is_never_a_reply():
    for events in (
        _stream_events()[:-1],
        [{"type": "error", "error": {"type": "invalid_request_error", "message": "no"}}],
    ):
        client, _ = _client(lambda r, e=events: httpx.Response(200, text=_sse(*e)))
        with pytest.raises(BackendError):
            _streamed(client)


def _error(status, kind, message, **headers):
    body = {"type": "error", "error": {"type": kind, "message": message}}
    return httpx.Response(status, json=body, headers=headers)


def test_a_final_failure_is_said_once_in_plain_words():
    def check(answer, words):
        client, sent = _client(answer, nvidia_api_key="nvapi-x", openrouter_api_key="sk-or-x")
        with pytest.raises(BackendError) as e:
            _ask(client)
        assert words in str(e.value)
        assert KEY not in str(e.value)
        assert len(sent) == 1  # not asked again, and no other provider asked

    each_case(
        check,
        *(
            (
                "answer, words",
                [
                    (
                        _error(401, "authentication_error", "invalid x-api-key"),
                        "Anthropic rejected your key",
                    ),
                    (
                        _error(
                            400, "invalid_request_error", "Your credit balance is too low to access"
                        ),
                        "Your Anthropic account has no credit",
                    ),
                    (
                        _reply(stop="refusal", stop_details={"category": "cyber"}),
                        "declined to answer",
                    ),
                ],
            )
        ),
    )


def test_a_busy_model_is_asked_again_and_nobody_else():
    answers = [
        _error(529, "overloaded_error", "Overloaded"),
        _error(429, "rate_limit_error", "slow down", **{"retry-after": "2"}),
        httpx.Response(200, json=_reply(_text("ok"))),
    ]
    client, sent = _client(lambda r: answers.pop(0), nvidia_api_key="nvapi-x")
    waits = []
    client._sleep = waits.append
    assert _ask(client)["message"]["content"] == "ok"
    assert {r.url.host for r in sent} == {"api.anthropic.com"}
    assert max(waits) >= 2  # Anthropic's own Retry-After


def test_no_connection_names_anthropic():
    def gone(request):
        raise httpx.ConnectError("no route")

    client, _ = _client(gone)
    with pytest.raises(BackendError) as e:
        _ask(client)
    assert "Cannot reach Anthropic" in str(e.value)


def test_no_key_sends_nothing():
    client, sent = _client(_reply(_text("ok")), anthropic_api_key="", nvidia_api_key="nvapi-x")
    with pytest.raises(BackendError) as e:
        _ask(client)
    assert "Anthropic" in str(e.value) and not sent


def test_it_is_never_behind_another_provider():
    found = plan.coding_plan("nvidia", None, "sk-or-x", "nvapi-x")
    assert found and "anthropic" not in {c.spec.name for c in found}
    assert "anthropic" not in providers.PROVIDERS
    assert len(plan.anthropic_plan("sonnet", KEY)) == 1


def test_it_is_the_last_start_and_only_a_saved_choice_puts_it_first():
    assert config.default_route("nv", "", anthropic_api_key=KEY)[0] == "nvidia"
    assert config.default_route("", "", anthropic_api_key=KEY) == ("anthropic", "claude-sonnet-5-6")
    picked = config.default_route("nv", "", start_provider="anthropic", anthropic_api_key=KEY)
    assert picked[0] == "anthropic"


def test_what_a_call_cost():
    def check(call, micro_usd):
        got = anthropic_api.cost(call)
        assert got == micro_usd if micro_usd is None else got == pytest.approx(micro_usd)

    each_case(
        check,
        *(
            (
                "call, micro_usd",
                [
                    (
                        {"model": "claude-sonnet-5-6", "input_tokens": 1000, "output_tokens": 100},
                        3000,
                    ),
                    (
                        {
                            "model": "claude-sonnet-5-6",
                            "input_tokens": 1000,
                            "cache_read_input_tokens": 500,
                            "cache_write_input_tokens": 400,
                        },
                        2 * (100 + 50 + 500),
                    ),
                    (
                        {"model": "claude-haiku-5-5", "input_tokens": 200_000, "output_tokens": 0},
                        100_000,
                    ),
                    ({"model": "claude-something-new", "input_tokens": 1}, None),
                ],
            )
        ),
    )


def test_another_programs_key_is_never_used(monkeypatch, tmp_path):
    import argparse

    monkeypatch.setenv("ANTHROPIC_API_KEY", KEY)
    monkeypatch.setattr(config, "USER_CONFIG_PATH", tmp_path / "config.json")
    monkeypatch.chdir(tmp_path)
    cfg = config.load_config(argparse.Namespace())
    assert not cfg.anthropic_api_key and "anthropic" not in config.available_of(cfg)


def test_a_claude_plan_is_never_run_while_it_is_switched_off(monkeypatch):
    monkeypatch.setattr(config, "CLAUDE_PLAN", False)
    ran = []
    monkeypatch.setattr(claudecli, "find_claude", lambda: ran.append(1) or "claude")
    with pytest.raises(BackendError) as e:
        claudecli.turn({"messages": [{"role": "user", "content": "hi"}], "model": "sonnet"})
    assert str(e.value) == config.CLAUDE_PLAN_OFF and not ran
    assert "claude" not in config.offered_providers()
