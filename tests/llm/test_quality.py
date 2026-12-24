"""The repetition-collapse guard (llm/quality.py). Real collapses still trip it; normal code,
streamed as a write_file call's JSON arguments the way llm/providers.stream checks it, never
does. Indented code once tripped it, and every reply that wrote a file was thrown away
as "provider busy" and asked for again, up to 30 times."""

import json
from pathlib import Path

from minni_code.llm import providers
from minni_code.llm.quality import looks_collapsed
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


def test_a_loop_inside_tool_call_arguments_trips():
    assert looks_collapsed('"loop",' * 60)
    assert _flagged_while_streaming("x = compute(1)\n" * 80)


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
