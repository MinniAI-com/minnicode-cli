"""The Claude Code style terminal UI: tool labels, result summaries,
numbered diffs, the live spinner line and the task list."""

import io

import pytest
from rich.console import Console

from minni_code.cli import ui
from minni_code.tools import todo


def _console(width=100):
    return Console(file=io.StringIO(), force_terminal=False, width=width, record=True)


def test_tool_labels_read_like_claude_code():
    assert ui.tool_label("read_file", {"path": "a.py"}) == "Read(a.py)"
    assert ui.tool_label("run_shell", {"command": "pytest  -q\n"}) == "Bash(pytest -q)"
    assert ui.tool_label("move_file", {"path": "a", "new_path": "b"}) == "Move(a -> b)"
    assert ui.tool_label("multi_edit", {"edits": [{"path": "b"}, {"path": "a"}]}) == "Update(a, b)"
    assert ui.tool_label("git_status", {}) == "Git status"
    assert ui.tool_label("some_new_tool", {}) == "some_new_tool"
    long = ui.tool_label("run_shell", {"command": "x" * 200})
    assert long.endswith("...)") and len(long) < 100


def test_diff_rows_number_and_count_the_change():
    preview = (
        "--- a/c.py\n+++ b/c.py\n@@ -3,3 +3,4 @@\n"
        " def add(a, b):\n-    return a - b\n+    return a + b\n+    # fixed\n"
    )
    added, removed, rows = ui.diff_rows(preview)
    assert (added, removed) == (2, 1)
    text = [r.plain for r in rows]
    assert text[0] == "    3   def add(a, b):"
    assert text[1] == "    4 -     return a - b"
    assert text[2] == "    4 +     return a + b"
    assert text[3] == "    5 +     # fixed"


def test_an_edit_result_shows_the_summary_and_the_diff():
    console = _console()
    preview = "--- a/c.py\n+++ b/c.py\n@@ -1 +1 @@\n-x = 1\n+x = 2\n"
    ui.print_tool_result(
        console, "Edited c.py", name="edit_file", args={"path": "c.py"}, preview=preview
    )
    out = console.export_text()
    assert ui.RESULT.strip() + "  Updated c.py with 1 addition and 1 removal" in out
    assert "1 - x = 1" in out and "1 + x = 2" in out


def test_results_are_summarised_not_dumped():
    console = _console()
    ui.print_tool_result(console, "a\nb\nc\nd", name="read_file", args={"path": "x"})
    ui.print_tool_result(console, "(no matches)", name="search_files", args={})
    ui.print_tool_result(
        console,
        "exit code: 0\n" + "\n".join(f"line {i}" for i in range(9)),
        name="run_shell",
        args={},
    )
    ui.print_tool_result(console, "exit code: 2\nboom", name="run_shell", args={})
    out = console.export_text()
    assert "Read 4 lines" in out and "No matches" in out
    assert "line 2" in out and "line 3" not in out and "+6 lines" in out  # three lines
    assert "exit code: 0" not in out and "exit code 2" in out


def test_markup_in_results_and_labels_is_shown_literally():
    console = _console()
    ui.print_tool_call(console, "read_file", {"path": "[b]x.py"})
    ui.print_tool_result(console, "a [red]b[/red]", name="fetch_url", args={})
    out = console.export_text()
    assert "Read([b]x.py)" in out and "a [red]b[/red]" in out and "\\[" not in out


def test_spinner_line_shows_verb_seconds_and_tokens():
    spin = ui.SpinnerLine("Pondering")
    todo.clear_todos()
    # Always "Thinking", whatever a caller asks.
    assert spin.__rich__().plain.startswith("Thinking… (0s")
    spin.chars = 4800
    assert "↓ 1.2k tokens" in spin.__rich__().plain
    spin.thinking = True
    assert spin.__rich__().plain.startswith("Thinking…")
    spin.note = "[dim]busy, retrying in 3s[/dim]"
    assert spin.__rich__().plain == "busy, retrying in 3s"


def test_spinner_and_transcript_show_the_task_list(tmp_path):
    todo.clear_todos()
    todo.update_todos(
        str(tmp_path),
        [
            {"text": "read", "status": "done"},
            {"text": "fix", "status": "in_progress"},
            {"text": "test", "status": "pending"},
        ],
    )
    console = _console()
    console.print(ui.SpinnerLine("Working"))
    ui.print_tool_result(console, "ignored", name="update_todos", args={})
    out = console.export_text()
    assert out.count("☒ read") == 2 and out.count("◐ fix") == 2
    assert out.count("☐ test") == 2
    todo.clear_todos()


def _menu_reader(tmp_path, pipe, buf):
    from prompt_toolkit.output import DummyOutput

    from minni_code.cli.input import InputReader

    console = Console(file=buf, force_terminal=False, width=120)
    return console, InputReader(
        console, history_path=tmp_path / "h", io={"input": pipe, "output": DummyOutput()}
    )


def test_approval_menu_arrows_numbers_letters_and_esc(tmp_path):
    from prompt_toolkit.input import create_pipe_input

    from minni_code.cli.input import set_active_reader
    from minni_code.safety import AutoApprove, SessionQuit, confirm_action

    buf = io.StringIO()
    with create_pipe_input() as pipe:
        console, reader = _menu_reader(tmp_path, pipe, buf)
        set_active_reader(reader)
        try:
            auto = AutoApprove()
            pipe.send_text("\r")  # an edit starts on Yes
            assert confirm_action(console, "edit_file", {"path": "a.py"}, "", auto) is True
            pipe.send_text("\r")  # a command starts on No: a stray Enter declines it
            assert confirm_action(console, "run_shell", {"command": "rm x"}, "", auto) is False
            pipe.send_text("2")  # Yes, allow all edits this session
            assert confirm_action(console, "write_file", {"path": "b.py"}, "", auto) is True
            assert auto.files is True
            pipe.send_text("\x1b")  # Esc stops the turn
            with pytest.raises(SessionQuit):
                confirm_action(console, "delete_file", {"path": "c.py"}, "", AutoApprove())
            pipe.send_text("\x1b[A\r")  # Up from No lands on Yes
            assert confirm_action(console, "fetch_url", {"url": "https://x"}, "", AutoApprove())
        finally:
            set_active_reader(None)
    out = buf.getvalue()
    # The box is drawn inside the menu and goes with it: nothing of
    # it stays in the transcript; a stop leaves the call and the answer.
    assert "Do you want to" not in out
    assert "Delete(c.py)" in out and "Stopped. Tell MinniCode what to do instead." in out


def test_shift_tab_cycles_the_mode_and_the_message_is_echoed(tmp_path):
    from prompt_toolkit.input import create_pipe_input
    from prompt_toolkit.output import DummyOutput

    from minni_code.cli.input import InputReader

    calls = []
    buf = io.StringIO()
    console = Console(file=buf, force_terminal=False, width=80)
    with create_pipe_input() as pipe:
        reader = InputReader(
            console,
            history_path=tmp_path / "h",
            io={"input": pipe, "output": DummyOutput()},
            on_mode=lambda: calls.append(1),
        )
        pipe.send_text("\x1b[Z\x1b[Zfix it\r")
        assert reader.read(ui.prompt_text()) == "fix it"
    assert len(calls) == 2
    assert ui.PROMPT_MARK + "fix it" in buf.getvalue()  # on its band


def test_approval_mode_names_what_runs_unasked():
    from types import SimpleNamespace

    from minni_code.engine.session_life import _approval_mode

    assert _approval_mode(SimpleNamespace(full_auto=True, auto_mode=False, files=False)) == "all"
    assert _approval_mode(SimpleNamespace(full_auto=False, auto_mode=True, files=True)) == "auto"
    assert _approval_mode(SimpleNamespace(full_auto=False, auto_mode=False, files=True)) == "edits"
    assert _approval_mode(SimpleNamespace(full_auto=False, auto_mode=False, files=False)) == ""


def test_escape_codes_in_a_path_never_reach_the_approval_box_or_a_tool_line():
    """The question line and the title used the raw path."""
    from minni_code.safety import print_approval_box

    evil = "a.py\x1b]52;c;cHduZWQ=\x07\x1b[2J\x1b[1A"
    buf = io.StringIO()
    console = Console(file=buf, force_terminal=True, width=100)
    print_approval_box(console, "edit_file", {"path": evil}, "")
    print_approval_box(console, "mystery_tool", {"x": 1}, "")
    ui.print_tool_call(console, "read_file", {"path": evil})
    out = buf.getvalue()
    assert "\x1b]52" not in out and "\x1b[2J" not in out and "\x07" not in out
    assert "a.py" in out
    assert "\x1b" not in ui.tool_label("read_file", {"path": evil})
    assert "\x1b" not in ui.tool_label("x\x1b[2Jy", {})


def test_a_new_file_is_created_not_edited():
    """A new file's preview is a diff from nothing, and the box said
    'Edit file / make this edit' and the transcript 'Updated ... 0 removals'."""
    from minni_code.safety import print_approval_box

    preview = "--- a/hello.py\n+++ b/hello.py\n@@ -0,0 +1,2 @@\n+print(1)\n+print(2)\n"
    assert ui.creates_file("write_file", preview) and ui.creates_file("write_file", "")
    assert not ui.creates_file("edit_file", preview)
    console = _console()
    print_approval_box(console, "write_file", {"path": "hello.py"}, preview)
    ui.print_tool_result(
        console, "Wrote", name="write_file", args={"path": "hello.py"}, preview=preview
    )
    out = console.export_text()
    assert "Create file" in out and "Do you want to create hello.py?" in out
    assert "Created hello.py with 2 lines" in out and "removal" not in out


def test_mcp_results_hide_the_fences():
    console = _console()
    listing = (
        "=== MINNICODE MEMORY: mcp/github ===\n(the tools of MCP server github)\n"
        "- a(x): one\n- b(y): two\n=== END MINNICODE MEMORY ==="
    )
    ui.print_tool_result(console, listing, name="mcp_tools", args={"server": "github"})
    ui.print_tool_result(
        console,
        '=== MCP RESULT github.x (data) ===\n{"total_count": 1}\n=== END MCP RESULT ===',
        name="mcp_call",
        args={},
    )
    out = console.export_text()
    assert "Listed 2 tools of github" in out and "total_count: 1" in out
    assert "===" not in out


def test_the_status_line_never_runs_past_the_window(monkeypatch):
    """On a Claude plan the line was cut off mid-number."""
    long_limit = "Claude seven day: 82% used, resets in 1d 16h"
    for width in (60, 90, 119):
        monkeypatch.setattr(ui, "_line_width", lambda w=width: w)
        for mode in ("", "auto"):
            parts = ui.status_bar_text("claude", "haiku", long_limit, "25.9k in / 1.2k out", mode)
            for line in "".join(t for _, t in parts).split("\n")[1:]:
                assert len(line) <= width, (width, mode, line)
    monkeypatch.setattr(ui, "_line_width", lambda: 200)
    parts = ui.status_bar_text("claude", "haiku", long_limit, "25.9k in / 1.2k out")
    joined = "".join(t for _, t in parts)
    assert "Claude seven day: 82% used" in joined and "1.2k out" in joined  # room: nothing cut


def test_a_file_name_hint_is_not_shown_as_found_lines():
    hint = (
        "(no matches in file contents)\n"
        "The pattern is a file's name, not its contents: calc.py. Read it with read_file."
    )
    assert ui._result_summary("search_files", {}, hint) == "No matches; the name is a file"


def test_a_narrow_status_bar_drops_detail_before_cutting(monkeypatch):
    # At 80 columns the context size was cut to "8.9k conte…".
    requests = "Claude seven day: 54% used, resets in 5d 2h"
    usage = "Tokens Used: 28.6k in / 750 out"
    monkeypatch.setattr(ui, "model_status", lambda p, m: "Sonnet 5.5")
    for cols in (120, 80, 60):
        monkeypatch.setattr(ui, "_line_width", lambda c=cols: c)
        parts = ui.status_bar_text("claude", "sonnet", requests, usage, "", "proj")
        line = "".join(t for _, t in parts).splitlines()[1]
        assert "…" not in line and len(line) <= cols, (cols, line)
        assert line.startswith("Sonnet 5.5 | proj | Claude seven day: 54%"), (cols, line)
        end = {120: "750 out", 80: "Tokens Used: 28.6k in", 60: "Claude seven day: 54%"}[cols]
        assert line.endswith(end), (cols, line)


def test_the_status_lines_start_at_the_left_edge(monkeypatch):
    # The bottom two lines sat two columns in, under the rule.
    monkeypatch.setattr(ui, "_line_width", lambda: 100)
    monkeypatch.setattr(ui, "model_status", lambda p, m: "Kimi K3.1 Pro · NVIDIA")
    parts = ui.status_bar_text("nvidia", "kimi", "", "Tokens Used: 4.4k in / 32 out", "auto", "p")
    rows = "".join(t for _, t in parts).splitlines()
    assert rows[1].startswith("Kimi K3.1 Pro") and len(rows) == 2  # no hints line under it
    assert len(rows[1]) == 100 and rows[1].endswith("auto mode on")  # the mode at the right edge
    assert "context" not in rows[1] and "Tokens Used: 4.4k in / 32 out" in rows[1]
