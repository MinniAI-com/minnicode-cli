"""Thirteen read calls filled the screen at three lines each. In the terminal a call that only
reads is one line with its result, and a run of them has no blank lines between."""

import io

import pytest
from rich.console import Console

from minni_code.cli import ui
from minni_code.core import eventlog

pytestmark = pytest.mark.ui


@pytest.fixture(autouse=True)
def _fresh(monkeypatch):
    monkeypatch.setattr(eventlog, "record", lambda *a, **k: None)
    ui._FOLD.update(pending=None, run=False)
    ui._LAST_FAILURE.update(key=None, count=0)
    yield
    ui._FOLD.update(pending=None, run=False)


def _console():
    return Console(file=io.StringIO(), force_terminal=False, width=100)


def _all(console) -> list[str]:
    return console.file.getvalue().splitlines()


def _read(console, name, args, result):
    ui.print_tool_call(console, name, args, fold=True)
    ui.print_tool_result(console, result, name=name, args=args)


def test_a_run_of_read_calls_is_one_line_each_with_no_blank_lines_between():
    console = _console()
    _read(console, "list_dir", {"path": "game"}, "a\nb\nc")
    _read(console, "glob", {"pattern": "**/*.md"}, "x.md\ny.md")
    _read(console, "read_file", {"path": "README.md"}, "one\ntwo\nthree\nfour")
    _read(console, "search_files", {"pattern": "Kart"}, "(no matches)")
    assert _all(console) == [
        "",
        f"{ui.BULLET} List(game) · 3 paths",
        f"{ui.BULLET} Glob(**/*.md) · 2 lines",
        f"{ui.BULLET} Read(README.md) · 4 lines",
        f"{ui.BULLET} Search(Kart) · No matches",
    ]


def test_nothing_is_printed_for_a_read_call_until_its_result():
    console = _console()
    ui.print_tool_call(console, "read_file", {"path": "a.py"}, fold=True)
    assert _all(console) == []


def test_a_failed_read_is_shown_the_long_way():
    console = _console()
    _read(console, "read_file", {"path": "gone.py"}, "Error: No such file: gone.py")
    lines = _all(console)
    assert lines[:2] == ["", f"{ui.BULLET} Read(gone.py)"]
    assert lines[2].startswith(ui.RESULT)
    assert "No such file" in lines[2]


def test_another_call_ends_the_run_and_the_next_run_starts_after_a_blank_line():
    console = _console()
    _read(console, "read_file", {"path": "a.py"}, "one")
    ui.print_tool_call(console, "run_shell", {"command": "pytest -q"})
    ui.print_tool_result(console, "exit code: 0\n3 passed", name="run_shell", args={})
    _read(console, "read_file", {"path": "b.py"}, "one\ntwo")
    assert _all(console) == [
        "",
        f"{ui.BULLET} Read(a.py) · 1 line",
        "",
        f"{ui.BULLET} Bash(pytest -q)",
        f"{ui.RESULT}3 passed",
        "",
        f"{ui.BULLET} Read(b.py) · 2 lines",
    ]


def test_something_printed_before_the_result_shows_the_waiting_call_first():
    console = _console()
    ui.print_tool_call(console, "read_file", {"path": "a.py"}, fold=True)
    ui.print_outcome(console, "Stopped")
    assert _all(console) == ["", f"{ui.BULLET} Read(a.py)", f"{ui.RESULT}Stopped"]
    assert ui._FOLD["pending"] is None


def test_a_reply_ends_the_run():
    console = _console()
    _read(console, "read_file", {"path": "a.py"}, "one")
    console.print(ui._response_panel("Done."))
    _read(console, "read_file", {"path": "b.py"}, "one")
    lines = _all(console)
    assert lines[-2:] == ["", f"{ui.BULLET} Read(b.py) · 1 line"]


def test_a_call_that_is_not_asked_to_fold_keeps_its_two_lines():
    console = _console()
    ui.print_tool_call(console, "read_file", {"path": "a.py"})
    ui.print_tool_result(console, "one\ntwo", name="read_file", args={"path": "a.py"})
    assert _all(console) == ["", f"{ui.BULLET} Read(a.py)", f"{ui.RESULT}Read 2 lines"]


def test_the_agent_asks_for_the_fold_where_it_runs_a_tool():
    import inspect

    from minni_code.engine import agent

    assert "ui.print_tool_call(console, name, args, fold=True)" in inspect.getsource(agent)
