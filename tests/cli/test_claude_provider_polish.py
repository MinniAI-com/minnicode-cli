"""Claude-provider polish: unpaired tool_call tags dropped, no panel for an
invisible reply, pytest -q summary lines recognised."""

import io

from rich.console import Console

from minni_code.cli import ui
from minni_code.tools.testing import summarize_output

# --- no panel for an invisible reply ----------------------------------------------------------


class _Client:
    def __init__(self, pieces):
        self.pieces = pieces

    def turn_stream(self, messages, tools=None, provider=None, model=None, **kw):
        for p in self.pieces:
            yield ("text", p)
        yield (
            "done",
            {
                "message": {"content": "".join(self.pieces), "tool_calls": None},
                "finish_reason": "stop",
                "usage": {"input_tokens": 1, "output_tokens": 1},
            },
        )


def _console():
    return Console(file=io.StringIO(), force_terminal=False, width=80)


def test_no_panel_for_a_reply_of_control_characters_only():
    console = _console()
    ui.stream_assistant(console, _Client(["​\n", "\x00\n﻿"]), [], None, None, None)
    assert console.file.getvalue().strip() == ""


def test_panel_still_shown_for_real_text():
    console = _console()
    ui.stream_assistant(console, _Client(["Hello", " there"]), [], None, None, None)
    assert "Hello there" in console.file.getvalue()


# --- pytest -q summary ------------------------------------------------------------------------


def test_summarize_output_recognises_the_quiet_summary_line():
    out = summarize_output("....                                   [100%]\n4 passed in 0.02s\n", 0)
    assert out == "exit code: 0\n4 passed in 0.02s"


def test_summarize_output_quiet_failure_keeps_failure_lines_only():
    raw = (
        "..F.                                   [100%]\n"
        "=================================== FAILURES ===================================\n"
        "_______________________________ test_c _________________________________________\n"
        "    def test_c():\n"
        ">       assert 1 == 2\n"
        "E       assert 1 == 2\n"
        "test_x.py:9: AssertionError\n"
        "FAILED test_x.py::test_c - assert 1 == 2\n"
        "1 failed, 3 passed in 0.03s\n"
    )
    out = summarize_output(raw, 1)
    lines = out.splitlines()
    assert lines[0] == "exit code: 1"
    assert lines[1] == "1 failed, 3 passed in 0.03s"
    assert "FAILED test_x.py::test_c - assert 1 == 2" in lines
    assert "E       assert 1 == 2" in lines
    assert not any(ln.startswith("..F.") for ln in lines)


def test_summarize_output_still_recognises_the_decorated_summary_line():
    out = summarize_output(
        "....\n===================== 4 passed in 0.02s =====================\n", 0
    )
    assert out.splitlines()[1].strip("= ") == "4 passed in 0.02s"


def test_summarize_output_no_tests_ran():
    out = summarize_output("no tests ran in 0.01s\n", 5)
    assert out == "exit code: 5\nno tests ran in 0.01s"
