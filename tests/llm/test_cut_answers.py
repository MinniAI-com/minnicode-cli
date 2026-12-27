"""An answer that breaks off is never shown as a whole one: it is asked for once more, then its rest
is asked for, and what stays a part is named as one."""

import json

import httpx
import pytest

from minni_code.engine import agent as agent_mod
from minni_code.engine import cut_turn, nudges
from minni_code.llm import client as client_mod
from minni_code.llm import providers
from minni_code.llm.client import BackendError
from minni_code.llm.direct import DirectClient
from minni_code.safety import AutoApprove
from tests.cases import each_case
from tests.engine.test_turn_rollback import _cfg, _console, _usage

PAID = "anthropic/claude-sonnet-5.6"
WHOLE = [{"delta": {"content": "All of it."}, "finish_reason": "stop"}]
HALF = [{"delta": {"content": "Half of"}}, {"delta": {"content": " it"}}]


def _call(arguments, last=False):
    fn = {"name": "write_file", "arguments": arguments}
    choice = {"delta": {"tool_calls": [{"index": 0, "id": "c1", "function": fn}]}}
    return [choice, {"delta": {}, "finish_reason": "tool_calls"}] if last else [choice]


def _body(choices, done=False):
    lines = [f"data: {json.dumps({'choices': [c]})}\n\n" for c in choices]
    return "".join(lines) + ("data: [DONE]\n\n" if done else "")


class Wire:
    """One body for each request, the last one again and again."""

    def __init__(self, *bodies):
        self.bodies = list(bodies)
        self.sent = []

    def __call__(self, request):
        self.sent.append(json.loads(request.content)["messages"])
        body = self.bodies.pop(0) if len(self.bodies) > 1 else self.bodies[0]
        return httpx.Response(200, text=body)


def _client(wire, **keys):
    http = httpx.Client(transport=httpx.MockTransport(wire))
    keys = keys or {"openrouter_api_key": "sk-or-k"}
    return DirectClient(sleep=lambda s: None, http=http, clock=lambda: 1000.0, **keys)


def _turn(tmp_path, wire, provider="openrouter", model=PAID, **keys):
    cfg = _cfg(tmp_path, test_command=None)
    cfg.provider, cfg.model = provider, model
    cfg.auto_approve_all = True
    messages, console = [{"role": "system", "content": "s"}], _console()
    auto = AutoApprove(files=True, full_auto=True)
    ok = agent_mod.run_turn(
        console, cfg, _client(wire, **keys), auto, messages, _usage(), "explain", None, {}
    )
    return ok, messages, console.file.getvalue()


def test_a_cut_answer_is_asked_for_again(tmp_path):
    wire = Wire(_body(HALF), _body(WHOLE, done=True))
    ok, messages, screen = _turn(tmp_path, wire)
    assert ok and messages[-1]["content"] == "All of it."
    assert "Half of" not in screen and len(wire.sent) == 2


def test_an_answer_cut_twice_is_continued_from_where_it_broke_off(tmp_path):
    wire = Wire(_body(HALF), _body(HALF), _body(WHOLE, done=True))
    ok, messages, screen = _turn(tmp_path, wire)
    assert ok
    assert [m["content"] for m in messages[-3:]] == [
        "Half of it",
        nudges.CUT_TEXT_NUDGE,
        "All of it.",
    ]
    assert "reply cut off by the connection -- asking it to continue" in screen


def test_an_answer_that_never_gets_whole_is_named_as_cut(tmp_path):
    ok, messages, screen = _turn(tmp_path, Wire(_body(HALF)))
    assert not ok
    assert agent_mod.BROKE_OFF.split(":")[0] in screen
    assert messages[-1]["content"] == f"Half of it\n{agent_mod.NOT_WHOLE_NOTE}"
    assert messages[1]["content"].startswith("explain")


NOTHING = [{"delta": {"content": ""}, "finish_reason": "stop"}]


def test_an_empty_first_answer_is_asked_for_again(tmp_path):
    empty = _body(NOTHING, done=True)
    wire = Wire(empty, empty, _body(WHOLE, done=True))
    ok, messages, screen = _turn(tmp_path, wire)
    assert ok and [m["content"] for m in messages[2:]] == ["All of it."]
    assert wire.sent[0] == wire.sent[1] == wire.sent[2]  # the same request, nothing added
    assert screen.count("empty answer -- asking again") == 2


def test_a_model_that_only_sends_nothing_keeps_the_request(tmp_path):
    ok, messages, screen = _turn(tmp_path, wire := Wire(_body(NOTHING, done=True)))
    assert not ok and len(wire.sent) == agent_mod.EMPTY_RETRIES + 1
    assert "sent an empty answer, 3 times in a row. Your request is kept" in " ".join(
        screen.split()
    )
    assert messages[1]["content"].startswith("explain")
    assert messages[-1]["content"].startswith(agent_mod.FAILED_START)


def test_a_reply_at_the_limit_twice_is_named_as_cut(tmp_path):
    long = [{"delta": {"content": "Half of it"}, "finish_reason": "length"}]
    ok, messages, screen = _turn(tmp_path, Wire(_body(long, done=True)))
    assert not ok and "it reached the reply limit" in screen
    assert messages[-1]["content"].endswith(agent_mod.NOT_WHOLE_NOTE)


def test_a_call_cut_in_its_arguments_never_runs(tmp_path):
    half = _body(_call('{"path": "a.txt", "content": "one'))
    whole = _body(_call('{"path": "a.txt", "content": "one"}', last=True), done=True)
    ok, messages, _ = _turn(tmp_path, Wire(half, half, whole, _body(WHOLE, done=True)))
    assert (tmp_path / "a.txt").read_text() == "one"
    asked = [m["content"] for m in messages if m["role"] == "user"]
    assert asked[1].startswith("Your last reply broke off while requesting write_file")


def test_a_whole_call_of_a_cut_answer_runs(tmp_path):
    whole = _body(_call('{"path": "a.txt", "content": "one"}'))
    ok, _, _ = _turn(tmp_path, Wire(whole, whole, _body(WHOLE, done=True)))
    assert (tmp_path / "a.txt").read_text() == "one"


def _still_whole(name, choices, done):
    wire = Wire(_body(choices, done=done))
    [*_, (kind, reply)] = _client(wire).turn_stream([], provider="openrouter", model=PAID)
    assert kind == "done" and reply["finish_reason"] != client_mod.CUT and len(wire.sent) == 1


def test_a_provider_that_leaves_one_sign_of_the_end_out_keeps_working():
    rows = [
        ("no reason, but [DONE]", HALF, True),
        ("a reason, no [DONE]", WHOLE, False),
        ("both", WHOLE, True),
    ]
    each_case(_still_whole, "name,choices,done", rows)


def test_nothing_at_all_is_an_error_not_an_answer():
    wire = Wire("<html><body>502 Bad Gateway</body></html>\n\n")
    with pytest.raises(BackendError, match="broke off before its end"):
        list(_client(wire).turn_stream([], provider="openrouter", model=PAID))


def test_claude_on_the_persons_key_asks_again_too():
    start = {"type": "content_block_start", "index": 0, "content_block": {"type": "text"}}
    piece = {"type": "content_block_delta", "index": 0}
    piece["delta"] = {"type": "text_delta", "text": "Half of it"}
    end = [
        {"type": "message_delta", "delta": {"stop_reason": "end_turn"}},
        {"type": "message_stop"},
    ]
    half = "".join(f"data: {json.dumps(e)}\n\n" for e in (start, piece))
    whole = half + "".join(f"data: {json.dumps(e)}\n\n" for e in end)
    wire = Wire(half, whole)
    client = _client(wire, anthropic_api_key="sk-ant-k")
    seen = list(client.turn_stream([], provider="anthropic", model="claude-haiku-5-5"))
    assert ("restart", None) in seen and seen[-1][1]["finish_reason"] == "stop"
    assert len(wire.sent) == 2


def test_the_words_are_minnicodes_own():
    for text in (nudges.CUT_TEXT_NUDGE, nudges.CUT_CALL_NUDGE.format(tool="x")):
        assert nudges.is_nudge(text)
    assert cut_turn.mend([{"role": "user", "content": nudges.CUT_TEXT_NUDGE}], {}, ".") is None
    assert issubclass(providers.CutOff, providers.ProviderHTTPError)
