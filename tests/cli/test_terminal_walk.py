"""A live walk of the dev terminal: what the screen showed that it should not. Each test names
its item."""

# The walk's tests are split by what each one protects; the rest:
#  tests/engine/test_terminal_walk.py, tests/llm/test_terminal_walk.py,
#  tests/memory/test_terminal_walk.py, tests/tools/test_terminal_walk.py

import contextlib
import io
import re

import pytest
from rich.console import Console
from rich.text import Text

from minni_code.cli import ui


def _console(width=100):
    return Console(file=io.StringIO(), force_terminal=False, width=width, record=True)


# --- 16: a new file is one line, not its text ----------------------------------------------


def test_a_new_file_is_one_line_not_its_text():
    console = _console()
    body = "".join(f"+line {n}\n" for n in range(30))
    preview = f"--- a/g.py\n+++ b/g.py\n@@ -0,0 +1,30 @@\n{body}"
    ui.print_tool_result(
        console, "Wrote", name="write_file", args={"path": "g.py"}, preview=preview
    )
    out = console.export_text()
    assert "Created g.py with 30 lines" in out
    assert "line 0" not in out and not re.search(r"\+\d+ (more )?lines", out)


# --- 19: a rewrite says how long the new file is, not "1 addition and 524 removals" --------


def test_a_rewrite_counts_the_new_text_and_shows_no_diff():
    console = _console()
    removed = "".join(f"-old {n}\n" for n in range(524))
    preview = f"--- a/g.py\n+++ b/g.py\n@@ -1,524 +1 @@\n{removed}+new\n"
    content = "".join(f"new {n}\n" for n in range(300))
    ui.print_tool_result(
        console,
        "Wrote",
        name="write_file",
        args={"path": "g.py", "content": content},
        preview=preview,
    )
    out = console.export_text()
    assert "Rewrote g.py with 300 lines" in out
    assert "removal" not in out and "old 0" not in out


# --- 21: an edit keeps a short diff ----------------------------------------------------------


def test_an_edit_shows_a_short_diff():
    console = _console()
    minus = "".join(f"-a{n}\n" for n in range(20))
    plus = "".join(f"+b{n}\n" for n in range(20))
    preview = f"--- a/c.py\n+++ b/c.py\n@@ -1,20 +1,20 @@\n{minus}{plus}"
    ui.print_tool_result(
        console, "Edited", name="edit_file", args={"path": "c.py"}, preview=preview
    )
    out = console.export_text()
    assert "Updated c.py with 20 additions and 20 removals" in out
    assert "a5" in out and "a6" not in out and "b0" not in out


@pytest.fixture
def turn(monkeypatch):
    from minni_code.core import interrupt

    interrupt.take_leftover()
    monkeypatch.setattr(interrupt.WATCHER, "_thread", object())
    yield
    interrupt.take_leftover()


# --- 13: the status lines stay under the input while a turn runs --------------------------


def test_the_status_lines_show_under_the_spinner(turn, monkeypatch):
    monkeypatch.setattr(
        ui, "LIVE_STATUS", lambda: ui.status_bar_text("nvidia", "some-model", "", "", "auto", "g")
    )
    out = _drawn(ui.SpinnerLine())
    assert "auto mode on" in out and "/help for commands" not in out
    assert out.index("Enter Prompt") < out.index("auto mode on")


def test_no_status_lines_without_a_session(turn, monkeypatch):
    monkeypatch.setattr(ui, "LIVE_STATUS", None)
    assert ui.status_rows() == []


def test_a_broken_status_line_never_breaks_the_turn(turn, monkeypatch):
    monkeypatch.setattr(ui, "LIVE_STATUS", lambda: 1 / 0)
    assert ui.status_rows() == []


# --- 14: the task list shows once while a turn runs ----------------------------------------


def test_the_task_list_is_one_line_while_the_live_panel_shows_it(turn, monkeypatch):
    from minni_code.tools import todo

    monkeypatch.setattr(
        todo,
        "current_todos",
        lambda: [{"text": "one", "status": "done"}, {"text": "two", "status": "pending"}],
    )
    monkeypatch.setattr(ui, "_can_animate", lambda console: True)
    console = _console()
    ui.print_tool_result(console, "ok", name="update_todos", args={})
    out = console.export_text()
    assert "Tasks: 1 of 2 done" in out and "two" not in out


# --- 22: every live frame is one synchronized update, at a lower rate ----------------------


def test_live_frames_are_synchronized():
    buf = io.StringIO()
    console = Console(file=buf, force_terminal=True, force_interactive=True, width=60)
    with ui._live_panel(console) as live:
        live.update(Text("hello"))
        live.refresh()
    out = buf.getvalue()
    assert ui._FRAME_START in out and ui._FRAME_END in out
    assert out.index(ui._FRAME_START) < out.index("hello") < out.rindex(ui._FRAME_END)
    assert ui.LIVE_FPS <= 8


def test_a_status_spinner_is_synchronized_too():
    console = Console(file=io.StringIO(), force_terminal=True, width=60)
    status = ui.note_status(console, "x")
    assert isinstance(status, ui._SyncLive)


def _drawn(renderable, width=100):
    console = Console(file=io.StringIO(), force_terminal=False, width=width)
    console.print(renderable)
    return console.file.getvalue()


# --- 10: the no-match text reads right on screen --------------------------------------------


def test_the_no_match_text_has_no_note_for_the_model():
    from minni_code.cli import model_search

    text = model_search.list_result("zzz-no-such", [])
    assert "Say so" not in text and "guess" not in text and "Try fewer" in text


# --- 1: a bare /auto never turns an "on" off -----------------------------------------------


def test_a_bare_auto_keeps_it_on(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from minni_code.cli import commands
    from minni_code.core import config as config_module

    saved = []
    monkeypatch.setattr(config_module, "save_auto_mode", lambda root, v: saved.append(v))
    console = _console()
    state = SimpleNamespace(
        console=console,
        auto=SimpleNamespace(auto_mode=True),
        cfg=SimpleNamespace(auto_mode=True, root=str(tmp_path)),
    )
    commands._auto_mode(state, "")
    assert state.auto.auto_mode is True and saved == []
    assert "already on" in console.export_text()
    state.auto.auto_mode = state.cfg.auto_mode = False
    commands._auto_mode(state, "")
    assert state.auto.auto_mode is True and saved == [True]


class _Stream:
    def __init__(self, text, calls):
        self.text, self.calls = text, calls

    def turn_stream(self, messages, tools=None, provider=None, model=None, **kw):
        yield ("text", self.text)
        yield (
            "done",
            {
                "message": {"content": self.text, "tool_calls": self.calls},
                "finish_reason": "tool_calls" if self.calls else "stop",
                "usage": {"input_tokens": 1, "output_tokens": 1},
            },
        )


WORKING = "\n".join(f"Hmm, actually wait {n}" for n in range(40))


# --- 18: long working text before a tool call folds ------------------------------------------


def test_long_working_text_before_a_tool_call_folds():
    console = _console()
    ui.stream_assistant(console, _Stream(WORKING, [{"id": "1"}]), [], None, None, None)
    out = console.export_text()
    assert "wait 2" in out and "wait 3" not in out and "37 more lines of working" in out


def test_a_long_answer_is_shown_whole():
    console = _console()
    ui.stream_assistant(console, _Stream(WORKING, None), [], None, None, None)
    out = console.export_text()
    assert "wait 39" in out and "more lines of working" not in out


# --- rows under the spinner at the left edge ---------------------------------------------


def test_rows_under_the_spinner_start_at_the_left_edge(turn, monkeypatch):
    monkeypatch.setattr(ui, "_line_width", lambda: 100)
    monkeypatch.setattr(
        ui,
        "LIVE_STATUS",
        lambda: ui.status_bar_text("nvidia", "m", "", "8.8k context", "auto", "minnicode-live"),
    )
    out = _drawn(ui._Busy(ui.SpinnerLine()), width=100).splitlines()
    assert out[0] == ""  # a blank line after the message sent
    assert "Thinking" in out[1]
    # The rule above the input right under the spinner, with no blank row between.
    assert out[2].startswith(ui.RULE)
    assert out[3].startswith(ui.PROMPT_MARK)  # not pushed right by the star
    assert out[4].startswith(ui.RULE) and len(out[4].rstrip()) == 100
    assert "auto mode on" in "\n".join(out)  # not cut short


def test_a_long_silence_says_it_is_still_waiting(turn, monkeypatch):
    spin = ui.SpinnerLine()
    assert "still waiting" not in spin.head().plain
    spin.started -= ui.WAITING_NOTE_S + 1
    assert "still waiting for the model" in spin.head().plain
    spin.chars = 400
    assert "still waiting" not in spin.head().plain


def test_a_long_command_is_not_called_a_wait_for_the_model(tmp_path, monkeypatch):
    """It said "still waiting for the model" through a five minute test run."""
    from minni_code.core import interrupt
    from minni_code.core.config import Config
    from minni_code.engine import agent
    from minni_code.safety import AutoApprove

    said = []
    monkeypatch.setattr(ui, "_can_animate", lambda c: True)
    monkeypatch.setattr(ui, "WAITING_NOTE_S", 0)
    monkeypatch.setattr(interrupt.WATCHER, "_thread", object())

    @contextlib.contextmanager
    def shown(console, spin):
        said.append(spin.head().plain)
        yield

    monkeypatch.setattr(ui, "_spinning", shown)
    cfg = Config(provider="nvidia", model=None, root=str(tmp_path), auto_approve_all=True)
    auto = AutoApprove()
    auto.full_auto = True
    console = Console(file=io.StringIO(), width=100)
    agent._execute_tool(console, cfg, auto, "run_shell", {"command": "echo hi"})
    agent._execute_tool(console, cfg, auto, "search_files", {"pattern": "x"})
    assert "the command is still running" in said[0] and "the tool is still running" in said[1]
    assert not any("the model" in line for line in said)
