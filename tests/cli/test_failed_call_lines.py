"""Failed calls filled the screen with red text. A failed call is one short dim line; the same
failure again counts up on it."""

import io

from rich.console import Console

from minni_code.cli import ui
from minni_code.core import eventlog, toolresult
from minni_code.mcp import tools as mcp_tools


def _console():
    return Console(file=io.StringIO(), force_terminal=False, width=100)


def _lines(console) -> list[str]:
    return [ln for ln in console.file.getvalue().splitlines() if ln.strip()]


BROKEN = toolresult.Failure(
    "Invalid arguments for search_files: an argument's name and value came joined into one key, "
    "e.g. 'patternC:\\Work\\demo\\src\\engine\\agent.py'. Nothing ran. "
    'Send each argument as its own key: {"glob": "...", "pattern": "...", "path": "..."}.'
)


def test_a_failed_call_is_one_short_line(monkeypatch):
    monkeypatch.setattr(eventlog, "record", lambda *a, **k: None)
    ui._LAST_FAILURE.update(key=None, count=0)
    console = _console()
    ui.print_tool_result(console, BROKEN, name="search_files", args={})
    lines = _lines(console)
    assert len(lines) == 1
    assert "search_files: bad arguments" in lines[0]
    assert "demo" not in lines[0] and "Nothing ran" not in lines[0]


def test_the_same_failure_again_counts_up(monkeypatch):
    monkeypatch.setattr(eventlog, "record", lambda *a, **k: None)
    ui._LAST_FAILURE.update(key=None, count=0)
    console = _console()
    for _ in range(3):
        ui.print_tool_result(console, BROKEN, name="search_files", args={})
    lines = _lines(console)
    assert len(lines) == 3
    assert lines[1].endswith("(failed 2x)") and lines[2].endswith("(failed 3x)")
    # A success in between starts the count again.
    ui.print_tool_result(console, "a.py\nb.py", name="list_dir", args={"path": "."})
    ui.print_tool_result(console, BROKEN, name="search_files", args={})
    assert "failed" not in _lines(console)[-1]


def test_another_failure_keeps_its_first_line_cut_short(monkeypatch):
    monkeypatch.setattr(eventlog, "record", lambda *a, **k: None)
    ui._LAST_FAILURE.update(key=None, count=0)
    long_path = "C:\\" + "\\".join(["folder"] * 30) + "\\x.py"
    line = ui.failure_line("read_file", f"Tool error: No such file: {long_path}\nmore")
    assert line.startswith("read_file: Tool error: No such file:")
    assert len(line) <= ui.FAILURE_LINE_CHARS


def test_a_servers_error_shows_the_servers_words():
    """Not the fence around them, which is for the model."""
    result = mcp_tools.fence_result("db.query", "no such table: orders", True)
    assert ui.failure_line("mcp_call", result) == (
        "mcp_call: MCP tool error from db.query: no such table: orders"
    )


def test_the_full_text_goes_to_the_event_log(monkeypatch):
    seen = []
    monkeypatch.setattr(eventlog, "record", lambda kind, msg="", **f: seen.append((kind, msg, f)))
    ui._LAST_FAILURE.update(key=None, count=0)
    ui.print_tool_result(_console(), BROKEN, name="search_files", args={})
    assert seen == [("tool_failed", BROKEN[:300], {"tool": "search_files"})]
