"""The repetition-collapse guard (llm/quality.py). Real collapses still trip it; normal code,
streamed as a write_file call's JSON arguments the way llm/providers.stream checks it, never
does. Indented code once tripped it, and every reply that wrote a file was thrown away
as "provider busy" and asked for again, up to 30 times."""

import json
from pathlib import Path

import httpx
import pytest

from minni_code.llm import providers
from minni_code.llm.quality import CallWatch, ContentQualityError, looks_collapsed
from tests.cases import each_case

CALCULATOR = """import tkinter as tk


class Calculator:
    def __init__(self, root):
        self.root = root
        self.expression = ""
        self.display = tk.Entry(root, font=("Arial", 24), justify="right")
        self.display.grid(row=0, column=0, columnspan=4, sticky="nsew")
        buttons = [
            ("7", 1, 0), ("8", 1, 1), ("9", 1, 2), ("/", 1, 3),
            ("4", 2, 0), ("5", 2, 1), ("6", 2, 2), ("*", 2, 3),
        ]
        for text, row, col in buttons:
            if text == "=":
                button = tk.Button(root, text=text, command=self.calculate)
            else:
                button = tk.Button(root, text=text, command=lambda t=text: self.press(t))
            button.grid(row=row, column=col, sticky="nsew")

    def calculate(self):
        try:
            result = str(eval(self.expression))
            self.display.delete(0, tk.END)
            self.display.insert(0, result)
        except Exception:
            self.display.delete(0, tk.END)
            self.display.insert(0, "Error")
"""

NESTED_JS = (
    "function a() {\n"
    + "".join(f"{'  ' * d}if (x{d}) {{\n" for d in range(1, 9))
    + "                  run();\n"
    + "".join(f"{'  ' * d}}}\n" for d in range(8, 0, -1))
    + "}\n"
)


def _flagged_while_streaming(text: str) -> list:
    """Every offset at which the streaming check (every _CHECK_EVERY chars) would fire."""
    args = json.dumps({"path": "f.py", "content": text})
    step = providers._CHECK_EVERY
    return [i for i in range(step, len(args) + step, step) if looks_collapsed(args[:i])]


# ---- real collapses still trip it -------------------------------------------------------------


def test_ngram_loop_trips():
    assert looks_collapsed("ells" * 150)


def test_repeated_phrase_lines_trip():
    assert looks_collapsed("\n".join(["10 people have 10 each"] * 30))


def _streamed(content: str, spec=providers.OPENROUTER) -> dict:
    """The reply that writes `content` to a file, read as the route reads it, in small pieces."""
    args = json.dumps({"path": "f", "content": content})
    pieces = [args[i : i + 50] for i in range(0, len(args), 50)]
    if spec.wire == "anthropic":
        block = {"type": "tool_use", "id": "c1", "name": "write_file", "input": {}}
        events = [
            {"type": "content_block_start", "index": 0, "content_block": block},
            *(
                {
                    "type": "content_block_delta",
                    "index": 0,
                    "delta": {"type": "input_json_delta", "partial_json": piece},
                }
                for piece in pieces
            ),
            {"type": "message_delta", "delta": {"stop_reason": "tool_use"}},
            {"type": "message_stop"},
        ]
    elif spec.name == "local":  # a small model writes the call as its reply
        pieces = [args[i : i + 8] for i in range(0, len(args), 8)]
        texts = ['{"name": "write_file", "arguments": ', *pieces, "}"]
        events = [{"choices": [{"delta": {"content": t}}]} for t in texts]
        events.append({"choices": [{"delta": {}, "finish_reason": "stop"}]})
    else:
        first = {"index": 0, "id": "c1", "function": {"name": "write_file", "arguments": ""}}
        calls = [first, *({"index": 0, "function": {"arguments": piece}} for piece in pieces)]
        events = [{"choices": [{"delta": {"tool_calls": [c]}}]} for c in calls]
        events.append({"choices": [{"delta": {}, "finish_reason": "tool_calls"}]})
    body = "".join(f"data: {json.dumps(e)}\n\n" for e in events) + "data: [DONE]\n\n"
    http = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200, text=body)))
    tools = [{"type": "function", "function": {"name": "write_file", "parameters": {}}}]
    messages = [{"role": "user", "content": "write it"}]
    call = {"messages": messages, "tools": tools, "max_tokens": 100}
    return list(providers.stream(http, spec, "k", "m", **call))[-1][1]


REPEATING_FILES = {
    "tile map": "MAP = [\n" + ("    [" + ", ".join("0" * 20) + "],\n") * 20 + "]\n",
    "map drawn with dots": ("." * 40 + "\n") * 12,
    "level with walls": ("#" + " " * 38 + "#\n") * 12,
    "60 equal rows of a csv": "id,amount\n" + "0,0.00\n" * 60,
    "sql seed": "INSERT INTO t VALUES\n" + "  (NULL, 'draft', 0),\n" * 40,
    "40 equal lines": "text of part 1\n" * 40,
    "a rule of 500 signs": "Title\n" + "=" * 500 + "\ntext\n",
    "svg grid": '<rect width="10" height="10" fill="#fff"/>\n' * 30,
    "empty table cells": "<tr>" + "<td></td>" * 60 + "</tr>",
    "rows of None": "x = [\n" + "    None,\n" * 60 + "]\n",
    "zero bytes": "b'" + "\\x00" * 128 + "'",
    "lorem ipsum": "Lorem ipsum dolor sit amet, consectetur adipiscing elit, sed do eiusmod. " * 6,
    "json of zeros": json.dumps({"grid": [[0] * 16 for _ in range(16)]}),
    "a game map of 100 by 60": ("0" * 100 + "\n") * 60,
}


def _written_whole(what, spec):
    content = REPEATING_FILES[what]
    [call] = _streamed(content, spec)["message"]["tool_calls"]
    assert json.loads(call["function"]["arguments"])["content"] == content


def test_a_file_that_repeats_itself_is_written():
    """Four good answers in a row were thrown away as a looping model, and the file was never
    written."""
    local = providers.local_spec(1234)
    routes = [providers.OPENROUTER, providers.NVIDIA, providers.ANTHROPIC, local]
    rows = [(what, spec) for spec in routes for what in REPEATING_FILES]
    each_case(_written_whole, "what,spec", rows)


def _ends(spec):
    with pytest.raises(ContentQualityError, match="repeated the same text over and over"):
        _streamed("x = compute(1)\n" * 3000, spec)


def test_a_model_that_really_loops_inside_a_file_still_ends():
    local = providers.local_spec(1234)
    routes = [providers.OPENROUTER, providers.NVIDIA, providers.ANTHROPIC, local]
    each_case(_ends, "spec", routes)


def test_a_loop_in_what_the_model_says_ends_at_once():
    text = "10 people have 10 each\n" * 30
    body = "".join(
        f"data: {json.dumps({'choices': [{'delta': {'content': text[i : i + 20]}}]})}\n\n"
        for i in range(0, len(text), 20)
    )
    http = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200, text=body)))
    shown = []
    with pytest.raises(ContentQualityError):
        for _kind, piece in providers.stream(http, providers.OPENROUTER, "k", "m", messages=[]):
            shown.append(piece)
    assert len("".join(shown)) < 400


def test_a_file_that_comes_in_one_piece_is_not_judged_by_its_end():
    watch = CallWatch(64)
    assert not watch.loops("x = 1\n" * 10_000, 60_000)


def test_the_repeating_text_of_a_loop_is_seen():
    assert looks_collapsed('"loop",' * 60)


def test_a_loop_of_indented_lines_still_trips():
    assert looks_collapsed("        self.items.append(item)\n" * 30)


# ---- normal output never trips it ---------------------------------------------------------------


def test_short_text_never_trips():
    assert not looks_collapsed("Sure, here is the answer: 42.")
    assert not looks_collapsed("")


def test_a_long_list_literal_does_not_trip():
    assert not looks_collapsed(", ".join(str(i) for i in range(1, 150)))


def _case_test_indented_code_never_trips_raw_or_streamed(code):
    assert not looks_collapsed(code)
    assert _flagged_while_streaming(code) == []


def test_indented_code_never_trips_raw_or_streamed():
    each_case(_case_test_indented_code_never_trips_raw_or_streamed, "code", [CALCULATOR, NESTED_JS])


def test_minnicodes_own_source_never_trips_when_written_by_a_tool():
    # 16k+ lines of real, deeply indented Python, each file streamed as write_file arguments.
    root = Path(__file__).resolve().parents[2] / "src"
    flagged = {}
    for path in sorted(root.rglob("*.py")):
        hits = _flagged_while_streaming(path.read_text(encoding="utf-8"))
        if hits:
            flagged[str(path.relative_to(root))] = hits[:3]
    assert flagged == {}


def _case_test_common_code_shapes_never_trip(text):
    assert _flagged_while_streaming(text) == []


def test_common_code_shapes_never_trip():
    each_case(
        _case_test_common_code_shapes_never_trip,
        "text",
        [
            "x = 1\n\n\n# --- section " + "-" * 70 + "\n\ndef f():\n    pass\n",
            "COMMANDS = [\n" + "".join(f'    "/cmd{i}",\n' for i in range(40)) + "]\n",
            'BANNER = "'
            + " ".join(
                "\u2588\u2580\u2584"[i % 3] * (1 + i % 4) + "\u2588 \u2580"[(i * 7) % 3]
                for i in range(60)
            )
            + '"\n',
            "rows = [\n" + "    [0, 0, 0, 0, 0, 0, 0, 0],\n" * 3 + "]\n",
        ],
    )


def test_one_character_filling_the_whole_window_is_a_collapse():
    assert looks_collapsed("a" * 500)
    assert not looks_collapsed("-" * 120)  # a divider is not
