"""A local model's tool call written as text is run as the call it meant (llm/textcalls.py).
On a local model, qwen2.5-coder:7b on Ollama ended a turn with the JSON as its
answer and the file unchanged."""

import io
import json

from rich.console import Console

from minni_code.core.config import Config
from minni_code.engine.agent import run_turn
from minni_code.llm import textcalls
from minni_code.safety import AutoApprove

KNOWN = {"read_file", "edit_file"}
CALL = '{"name": "read_file", "arguments": {"path": "calc.py"}}'


def _names(calls):
    return [(c["function"]["name"], json.loads(c["function"]["arguments"])) for c in calls]


def test_a_call_that_closes_the_reply_is_lifted_and_the_words_before_it_are_kept():
    left, calls = textcalls.lift(f"Understood. I'll read the file.\n\n{CALL}", KNOWN)
    assert left == "Understood. I'll read the file."
    assert _names(calls) == [("read_file", {"path": "calc.py"})]
    assert calls[0]["id"].startswith("call_") and calls[0]["type"] == "function"


def test_a_fence_or_tags_around_the_call_are_fine():
    for wrapped in (
        f"```json\n{CALL}\n```",
        f"<tool_call>{CALL}</tool_call>",
        f"<tool_request>\n{CALL}\n</tool_request>",
        f"```\n{CALL}\n```\n",
    ):
        left, calls = textcalls.lift(wrapped, KNOWN)
        assert left == "" and _names(calls) == [("read_file", {"path": "calc.py"})], wrapped


def test_several_calls_and_the_parameters_spelling():
    second = '{"name": "edit_file", "parameters": {"path": "a", "old_text": "x", "new_text": "y"}}'
    _, calls = textcalls.lift(f"{CALL}\n{second}", KNOWN)
    assert [n for n, _ in _names(calls)] == ["read_file", "edit_file"]


def test_arguments_sent_as_a_json_string_are_read():
    text = json.dumps({"name": "read_file", "arguments": json.dumps({"path": "calc.py"})})
    _, calls = textcalls.lift(text, KNOWN)
    assert _names(calls) == [("read_file", {"path": "calc.py"})]


def test_json_shown_to_the_reader_is_left_alone():
    kept = [
        f"The call looks like this:\n{CALL}\nTell me if you want it run.",  # words after it
        '{"name": "launch_missiles", "arguments": {}}',  # not a tool MinniCode has
        '{"name": "read_file", "arguments": {"path": "a"}, "note": "x"}',  # more than a call
        '{"name": "read_file"}',  # no arguments
        '{"name": "read_file", "arguments": ["a"]}',  # arguments that are not an object
        'Your package.json should have {"name": "calc"}',
        "",
        "ok",
    ]
    for text in kept:
        assert textcalls.lift(text, KNOWN) == (text, []), text


class _WritesItsCallAsText:
    """First reply: the call as text. Second: a plain answer."""

    def __init__(self):
        self.steps = 0

    def turn_stream(self, messages, tools=None, tool_choice="auto", **kwargs):
        self.steps += 1
        content = f"I'll read it.\n\n{CALL}" if self.steps == 1 else "The function is add."
        yield (
            "done",
            {
                "message": {"role": "assistant", "content": content, "tool_calls": None},
                "finish_reason": "stop",
                "usage": {"input_tokens": 5, "output_tokens": 1},
            },
        )


def _run(tmp_path, provider):
    (tmp_path / "calc.py").write_text("def add(a, b):\n    return a + b\n")
    console = Console(file=io.StringIO(), force_terminal=False, width=200)
    messages = [{"role": "system", "content": "s"}]
    client = _WritesItsCallAsText()
    cfg = Config(provider=provider, model="m", root=str(tmp_path))
    usage = {"input_tokens": 0, "output_tokens": 0}
    run_turn(console, cfg, client, AutoApprove(), messages, usage, "what is in calc.py?")
    return client, messages


def test_a_local_models_text_call_runs_and_the_turn_goes_on(tmp_path):
    client, messages = _run(tmp_path, "local")
    assert client.steps == 2
    asked = next(m for m in messages if m.get("tool_calls"))
    assert asked["content"] == "I'll read it."
    result = next(m for m in messages if m.get("role") == "tool")
    assert "def add" in result["content"]
    assert messages[-1]["content"] == "The function is add."


def test_claude_gets_it_too(tmp_path):
    """On Haiku, two save_memory calls as JSON were its whole reply; nothing ran."""
    client, messages = _run(tmp_path, "claude")
    assert client.steps == 2 and any(m.get("role") == "tool" for m in messages)
    two = (
        '{"name": "save_memory", "arguments": {"name": "a", "description": "d", "type": '
        '"project", "content": "c", "scope": "project"}} {"name": "save_memory", "arguments": '
        '{"name": "b", "description": "d", "type": "project", "content": "c"}}'
    )
    left, calls = textcalls.lift(two, {"save_memory"})
    assert left == "" and [c["function"]["name"] for c in calls] == ["save_memory"] * 2


def test_a_hosted_open_model_does_not_get_this(tmp_path):
    client, messages = _run(tmp_path, "nvidia")
    assert client.steps == 1 and not any(m.get("role") == "tool" for m in messages)


def test_what_is_shown_never_holds_the_call():
    # On a local model in Desktop, the JSON sat in the chat above its tool card.
    assert textcalls.shown(f"I'll read it.\n\n{CALL}", KNOWN) == "I'll read it."
    assert textcalls.shown(CALL, KNOWN) == ""


def test_a_call_still_arriving_is_hidden_from_where_it_starts():
    half = 'I\'ll read it.\n\n{"name": "read_file", "argum'
    assert textcalls.shown(half, KNOWN) == "I'll read it."
    assert textcalls.shown('```json\n{"name": "edit_file", "arguments": {"pa', KNOWN) == ""


def test_text_meant_for_the_reader_is_shown_whole():
    for text in (
        f"The call looks like this:\n{CALL}\nTell me if you want it run.",
        'Your package.json should have\n{"name": "calc", "version": "1.0"',
        "plain words",
        "",
    ):
        assert textcalls.shown(text, KNOWN) == text, text


def test_the_app_and_the_terminal_draw_the_words_only():
    from minni_code.cli import ui

    reply = f"I'll read it.\n\n{CALL}"
    assert ui._spoken(reply, "local") == "I'll read it."
    assert ui._spoken(reply, "claude") == "I'll read it."
    assert ui._spoken(reply, "nvidia") == reply


def test_one_call_on_its_own_line_then_a_sentence_about_it_is_lifted():
    # On qwen2.5-coder 7b, a right call followed by a sentence was shown as
    # text, and the turn ended with nothing done.
    text = (
        "Let's find the add function.\n"
        f"{CALL}\n"
        "This will help us locate the function and its context."
    )
    left, calls = textcalls.lift(text, KNOWN)
    assert _names(calls) == [("read_file", {"path": "calc.py"})]
    assert left.startswith("Let's find") and left.endswith("its context.")
    assert textcalls.shown(text, KNOWN) == left  # the call is not drawn as words


def test_a_call_followed_by_a_question_or_a_second_call_is_not_lifted_this_way():
    for text in (
        f"{CALL}\nShall I run it?",
        f"{CALL}\nRun it if you like.",
        f"{CALL}\nThen {CALL} and a few more words.",
        f"{CALL}\n" + "word " * 80,
    ):
        assert textcalls.lift(text, KNOWN) == (text, []), text


def test_calls_written_flat_and_closed_once_too_often_are_lifted():
    """Haiku on a scratch KimiRacers said "I'll write the test file now and take the
    grid frame in the same reply." then two calls with the arguments beside the name and a
    brace too many after each. Nothing ran and the turn ended."""
    from minni_code.engine.agent import EXECUTORS

    first = json.dumps({"name": "write_file", "path": "t.py", "content": "x = 1"})
    second = json.dumps({"name": "run_shell", "command": "python t.py", "cwd": "K", "timeout": 9})
    reply = "I'll write the test file now.\n\n" + first + "}\n" + second + "}"
    left, calls = textcalls.lift(reply, EXECUTORS)
    assert left == "I'll write the test file now."
    assert [c["function"]["name"] for c in calls] == ["write_file", "run_shell"]
    assert json.loads(calls[0]["function"]["arguments"]) == {"path": "t.py", "content": "x = 1"}
    assert textcalls.shown(reply, EXECUTORS) == "I'll write the test file now."
    # Still strict: a key that is not a parameter of the tool, no argument at all, or a
    # set of names with no tools behind it (their parameters cannot be read) is left alone.
    for text in (
        json.dumps({"name": "write_file", "path": "t.py", "colour": "red"}),
        json.dumps({"name": "read_file"}),
    ):
        assert textcalls.lift(text, EXECUTORS) == (text, []), text
    assert textcalls.lift(first, {"write_file"}) == (first, [])
