"""A fallback model is told it answers for another (after a switch to a model that did not
answer, the next model in the chain answered and said it was the new one)."""

import json

import httpx

from minni_code.llm import plan
from minni_code.llm.direct import DirectClient

NV, OR = plan.NVIDIA_CHAIN, plan.OPENROUTER_CHAIN
NV_HOST, OR_HOST = "integrate.api.nvidia.com", "openrouter.ai"
MSGS = [
    {"role": "user", "content": "switch to the other one"},
    {"role": "assistant", "content": "", "tool_calls": [{"id": "c1"}]},
    {"role": "tool", "tool_call_id": "c1", "content": "Switched to Kimi."},
]
OK = {"choices": [{"message": {"content": "done"}, "finish_reason": "stop"}]}


def _sse(text="done") -> bytes:
    chunk = {"choices": [{"delta": {"content": text}, "finish_reason": "stop"}]}
    return f"data: {json.dumps(chunk)}\n\ndata: [DONE]\n\n".encode()


def _client(script):
    sent = []

    def handler(request):
        body = json.loads(request.content)
        sent.append(body)
        status, payload = script[(request.url.host, body["model"])].pop(0)
        if isinstance(payload, bytes):
            return httpx.Response(status, content=payload)
        return httpx.Response(status, json=payload)

    c = DirectClient(
        "sk-or-k",
        "nvapi-k",
        http=httpx.Client(transport=httpx.MockTransport(handler)),
        sleep=lambda s: None,
        clock=lambda: 86_400.0 * 20_000 + 43_200.0,
    )
    return c, sent


def _note(asked, model):
    return plan.STAND_IN_NOTE.format(asked=asked, model=model)


def test_the_fallback_model_is_told_whose_place_it_takes():
    busy = [(503, {"e": 1})] * 2  # asked once more when busy (plan.BUSY_RETRY_S)
    c, sent = _client({(NV_HOST, NV[0]): busy, (NV_HOST, NV[1]): [(200, OK)]})
    c.turn(MSGS, provider="nvidia", model=NV[0])
    assert [b["model"] for b in sent] == [NV[0], NV[0], NV[1]]
    assert sent[0]["messages"][-1]["content"] == "Switched to Kimi."  # the asked model: as is
    told = sent[-1]["messages"][-1]
    assert told["role"] == "tool" and told["tool_call_id"] == "c1"
    assert told["content"] == "Switched to Kimi.\n\n" + _note(NV[0], NV[1])
    assert MSGS[-1]["content"] == "Switched to Kimi."  # history is not changed


def test_a_streamed_fallback_is_told_too():
    busy = [(503, {"e": 1})] * 2
    c, sent = _client({(NV_HOST, NV[0]): busy, (NV_HOST, NV[1]): [(200, _sse())]})
    events = list(c.turn_stream(MSGS, provider="nvidia", model=NV[0]))
    assert events[-1][1]["model"] == NV[1]
    assert sent[-1]["messages"][-1]["content"].endswith(_note(NV[0], NV[1]))


def test_the_same_model_on_another_provider_is_no_stand_in():
    same = OR[0].removesuffix(":free")
    c, sent = _client({(NV_HOST, same): [(429, {"e": 1})], (OR_HOST, OR[0]): [(200, OK)]})
    c.turn(MSGS, provider="nvidia", model=same)
    assert [b["model"] for b in sent] == [same, OR[0]]
    assert sent[1]["messages"][-1]["content"] == "Switched to Kimi."


def test_a_conversation_ending_on_the_assistant_gets_the_note_as_its_own_message():
    asked = plan.Candidate(plan.NVIDIA, NV[0], "k")
    other = plan.Candidate(plan.NVIDIA, NV[1], "k")
    call = {"messages": [{"role": "assistant", "content": "hi"}], "max_tokens": 5}
    out = plan.stand_in_call(call, asked, other)
    assert out["messages"][-1] == {"role": "user", "content": _note(NV[0], NV[1])}
    assert out["max_tokens"] == 5 and len(call["messages"]) == 1
    assert plan.stand_in_call(call, asked, asked) is call


def test_the_picked_model_answering_again_is_told_it_is_back():
    # MiniMax M3.1 Flash, answering again after Nemotron 3.5
    # Super VL stood in, said "I am currently running on nvidia/nemotron-3.5-super-vl:free".
    busy = [(503, {"e": 1})] * 2  # the picked model is asked once more when busy
    c, sent = _client(
        {
            (NV_HOST, NV[0]): [*busy, (200, OK), (200, OK)],
            (NV_HOST, NV[1]): [(200, OK)],
            (NV_HOST, "a/third-model"): [(200, OK)],
        }
    )
    c.turn(MSGS, provider="nvidia", model=NV[0])  # NV[1] stands in
    c.turn(MSGS, provider="nvidia", model=NV[0])  # NV[0] answers again
    back = plan.BACK_NOTE.format(asked=NV[0], other=NV[1])
    assert sent[-1]["model"] == NV[0]
    assert sent[-1]["messages"][-1]["content"] == "Switched to Kimi.\n\n" + back
    assert MSGS[-1]["content"] == "Switched to Kimi."  # history is not changed
    c.turn(MSGS, provider="nvidia", model=NV[0])  # its words stay in the history: told again
    assert sent[-1]["messages"][-1]["content"].endswith(back)
    c.turn(MSGS, provider="nvidia", model="a/third-model")  # another pick: nothing to say
    assert sent[-1]["model"] == "a/third-model"
    assert sent[-1]["messages"][-1]["content"] == "Switched to Kimi."


def test_a_session_with_no_stand_in_gets_no_note():
    c, sent = _client({(NV_HOST, NV[0]): [(200, OK), (200, OK)]})
    c.turn(MSGS, provider="nvidia", model=NV[0])
    c.turn(MSGS, provider="nvidia", model=NV[0])
    assert all(b["messages"][-1]["content"] == "Switched to Kimi." for b in sent)


def test_the_note_goes_in_the_system_message_never_a_tool_result():
    # Appended to a list_models result, Mistral Large 4 called
    # the note "just text in the tool result, not a fact" and said it was Nemotron 3 Ultra.
    system = {"role": "system", "content": "You are MinniCode."}
    msgs = [system, *MSGS]
    busy = [(503, {"e": 1})] * 2
    c, sent = _client({(NV_HOST, NV[0]): [*busy, (200, OK)], (NV_HOST, NV[1]): [(200, OK)]})
    c.turn(msgs, provider="nvidia", model=NV[0])  # NV[1] stands in
    told = sent[-1]["messages"]
    assert told[0]["content"] == "You are MinniCode.\n\n" + _note(NV[0], NV[1])
    assert told[-1]["content"] == "Switched to Kimi."  # the tool result is left as it was
    c.turn(msgs, provider="nvidia", model=NV[0])  # NV[0] answers again: told in the same place
    back = plan.BACK_NOTE.format(asked=NV[0], other=NV[1])
    assert sent[-1]["messages"][0]["content"] == "You are MinniCode.\n\n" + back
    assert sent[-1]["messages"][-1]["content"] == "Switched to Kimi."
    assert msgs[0]["content"] == "You are MinniCode."  # history is not changed
