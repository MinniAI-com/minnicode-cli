"""A local model that writes its tool call as the reply's text (qwen2.5-coder on Ollama) still
gets the tool run, through the approval; a cloud model's text never turns into a call, and
nothing but a whole-reply call to an offered tool ever does."""

import json

import httpx

from minni_code.llm import providers
from tests.cases import each_case

TOOLS = [
    {"type": "function", "function": {"name": "write_file", "parameters": {}}},
    {"type": "function", "function": {"name": "read_file", "parameters": {}}},
]
CALL = '{"name": "write_file", "arguments": {"path": "hello.py", "content": "print(1)"}}'


def _args(calls, n=0):
    return json.loads(calls[n]["function"]["arguments"])


def _case_test_a_whole_reply_call_becomes_a_tool_call(text):
    content, calls = providers.text_tool_calls(text, TOOLS)
    assert content is None
    assert calls[0]["function"]["name"] == "write_file"
    assert _args(calls) == {"path": "hello.py", "content": "print(1)"}


def test_a_whole_reply_call_becomes_a_tool_call():
    each_case(
        _case_test_a_whole_reply_call_becomes_a_tool_call,
        "text",
        [CALL, f"```json\n{CALL}\n```", f"<tool_call>\n{CALL}\n</tool_call>", f"  {CALL}\n"],
    )


def test_a_list_of_calls_and_the_parameters_spelling():
    text = json.dumps(
        [
            {"name": "read_file", "parameters": {"path": "a.py"}},
            {"name": "read_file", "arguments": {"path": "b.py"}},
        ]
    )
    _, calls = providers.text_tool_calls(text, TOOLS)
    assert [_args(calls, n)["path"] for n in (0, 1)] == ["a.py", "b.py"]
    assert calls[0]["id"] != calls[1]["id"]


def _case_test_anything_else_stays_text(text):
    assert providers.text_tool_calls(text, TOOLS) == (text, None)


def test_anything_else_stays_text():
    each_case(
        _case_test_anything_else_stays_text,
        "text",
        [
            "Here is the call: " + CALL,  # prose around it: the model is talking about a call
            '{"name": "run_shell", "arguments": {"command": "del *"}}',  # not offered
            '{"name": "write_file", "arguments": "path=x"}',  # arguments not an object
            '{"path": "hello.py"}',  # no name
            "[]",
            "just text",
            "",
        ],
    )


def test_no_tools_offered_means_no_calls():
    assert providers.text_tool_calls(CALL, None) == (CALL, None)


def _sse_body(text: str) -> bytes:
    chunk = {"choices": [{"delta": {"content": text}, "finish_reason": "stop"}]}
    return f"data: {json.dumps(chunk)}\n\ndata: [DONE]\n\n".encode()


def _stream(spec):
    http = httpx.Client(
        transport=httpx.MockTransport(lambda req: httpx.Response(200, content=_sse_body(CALL)))
    )
    events = list(providers.stream(http, spec, "", "m", messages=[], tools=TOOLS))
    return events[-1][1]["message"]


def test_a_local_stream_turns_the_text_into_a_call():
    msg = _stream(providers.local_spec(11434))
    assert msg["content"] is None
    assert msg["tool_calls"][0]["function"]["name"] == "write_file"


def test_a_cloud_stream_leaves_the_text_alone():
    msg = _stream(providers.OPENROUTER)
    assert msg["content"] == CALL
    assert msg["tool_calls"] is None
