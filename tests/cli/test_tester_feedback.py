"""A tester's first terminal session: the folder question, smooth typing, the input
line while a tool runs, readable queued messages, and no finished task list carried on."""

import io
import os
import threading
import time
from types import SimpleNamespace

import pytest
from prompt_toolkit.application import create_app_session
from prompt_toolkit.data_structures import Size
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.output import DummyOutput
from rich.console import Console

from minni_code.cli import input as input_mod
from minni_code.cli import ui, workspace_cli
from minni_code.core import interrupt
from minni_code.engine import agent, session_life, sessions
from minni_code.tools import todo
from tests import child_env
from tests.cases import each_case
from tests.waits import DONE_S

# --- the folder question ----------------------------------------------------------------


@pytest.fixture
def at_home(tmp_path, monkeypatch):
    home = tmp_path / "home"
    project = home / "proj"
    project.mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.chdir(home)
    monkeypatch.delenv(child_env.CHILD, raising=False)
    monkeypatch.delenv("MINNI_RUN_PARENT", raising=False)
    monkeypatch.setattr(workspace_cli.workspace, "exempt", lambda: True)
    monkeypatch.setattr(sessions, "list_sessions", lambda *a, **k: [])
    tty = SimpleNamespace(isatty=lambda: True, write=lambda s: None, flush=lambda: None)
    monkeypatch.setattr(workspace_cli.sys, "stdin", tty)
    monkeypatch.setattr("sys.stdout.isatty", lambda: True, raising=False)
    return home, project


def _answers(monkeypatch, *answers):
    left = list(answers)
    monkeypatch.setattr("builtins.input", lambda prompt="": left.pop(0))


def _here():
    return os.path.realpath(os.getcwd())


def test_home_asks_and_a_typed_path_opens(at_home, monkeypatch):
    _answers(monkeypatch, "nowhere", "~", "~/proj")  # missing and refused ones ask again
    workspace_cli.leave_refused_folder(one_shot=False)
    assert _here() == os.path.realpath(at_home[1])


def test_home_offers_folders_used_before(at_home, monkeypatch):
    home, project = at_home
    entries = [{"root": str(project)}, {"root": str(project)}, {"root": str(home)}, {"root": None}]
    monkeypatch.setattr(sessions, "list_sessions", lambda *a, **k: entries)
    assert workspace_cli._known_folders() == [str(project)]
    _answers(monkeypatch, "1")
    workspace_cli.leave_refused_folder(one_shot=False)
    assert _here() == os.path.realpath(project)


def test_quitting_the_question_starts_nothing(at_home, monkeypatch):
    _answers(monkeypatch, "q")
    with pytest.raises(SystemExit) as e:
        workspace_cli.leave_refused_folder(one_shot=False)
    assert e.value.code == 0


def test_a_one_shot_or_an_allowed_folder_is_never_asked(at_home, monkeypatch):
    _answers(monkeypatch)
    workspace_cli.leave_refused_folder(one_shot=True)
    assert _here() == os.path.realpath(at_home[0])
    monkeypatch.chdir(at_home[1])
    workspace_cli.leave_refused_folder(one_shot=False)
    assert _here() == os.path.realpath(at_home[1])


# --- typing at the prompt ---------------------------------------------------------------


def test_the_prompt_layout_weight_is_the_window_height(tmp_path):
    """A large fixed weight made prompt_toolkit loop thousands of times on every key."""
    with create_pipe_input() as pipe, create_app_session(input=pipe, output=DummyOutput()):
        session = input_mod.build_session(tmp_path / "h", input=pipe, output=DummyOutput())
        root = session.layout.container
        blank = getattr(root, "content", root).children[0]
        assert blank.height().weight <= Size(40, 80).rows * 10


# --- the line typed while a turn runs ---------------------------------------------------


@pytest.fixture
def turn(monkeypatch):
    interrupt.take_leftover()
    monkeypatch.setattr(interrupt.WATCHER, "_thread", object())
    yield
    interrupt.take_leftover()


def _drawn(renderable, width=100):
    console = Console(file=io.StringIO(), force_terminal=False, width=width)
    console.print(renderable)
    return console.file.getvalue()


def test_the_input_line_is_there_while_nothing_is_typed(turn):
    assert "Enter Prompt" in _drawn(ui.SpinnerLine("Working"))


def test_a_retry_note_keeps_the_input_line(turn):
    spin = ui.SpinnerLine()
    spin.note = "retrying"
    interrupt.put_draft("half")
    assert ui.PROMPT_MARK + "half" in _drawn(spin)


def test_queued_messages_show_their_text_above_the_line(turn):
    for n in range(5):
        interrupt.queue_message(f"message {n}")
    out = _drawn(ui.SpinnerLine("Working"))
    assert "5 messages queued" in out and "message 4" in out and "message 0" not in out
    assert out.index("message 4") < out.index("Enter Prompt")


def test_typed_and_queued_text_has_the_terminals_own_colour(turn):
    interrupt.queue_message("queued text")
    interrupt.put_draft("typed text")
    for row in ui.steering_rows():
        assert ui.accent() not in str(row.style)  # its own style is under all of it
        for span in row.spans:
            assert "text" not in row.plain[span.start : span.end] or ui.accent() not in str(
                span.style
            )


def test_a_long_draft_stays_on_one_row(turn):
    interrupt.put_draft("x" * 900 + "END")
    assert "END" in ui.steering_rows()[-1].plain
    assert len(ui.steering_rows()[-1].plain) < ui._line_width()


def test_a_key_typed_redraws_once_the_keys_stop():
    watcher = interrupt._Watcher()
    keys = list("paste")
    drawn = []
    watcher.on_typed = lambda: drawn.append(watcher.draft())
    watcher.start(read_key=lambda: keys.pop(0) if keys else None)
    end = time.monotonic() + DONE_S
    while not drawn and time.monotonic() < end:
        time.sleep(0.01)
    watcher.stop()
    assert drawn == ["paste"]


def test_a_running_tool_draws_the_spinner_and_the_line(turn, monkeypatch):
    monkeypatch.setattr(ui, "_can_animate", lambda c: True)
    console = Console(file=io.StringIO(), force_terminal=True, width=100)
    interrupt.put_draft("still here")
    with ui.working(console):
        assert interrupt.WATCHER.on_typed is not None
        threading.Event().wait(0.2)
    assert interrupt.WATCHER.on_typed is None
    # Always "Thinking", a running tool too.
    assert "Thinking" in console.file.getvalue() and "still here" in console.file.getvalue()


# --- the task list ----------------------------------------------------------------------


def _case_test_a_finished_list_ends_with_its_message(monkeypatch, tmp_path, last, kept):
    todo.update_todos(
        str(tmp_path), [{"text": "a", "status": "done"}, {"text": "b", "status": last}]
    )
    monkeypatch.setattr(agent, "_drive_tool_loop", lambda *a, **k: True)
    try:
        agent._run_tool_loop(None, None, None, None, [], {})
        assert bool(todo.current_todos()) is kept
    finally:
        todo.clear_todos()


def test_a_finished_list_ends_with_its_message(monkeypatch, tmp_path):
    each_case(
        _case_test_a_finished_list_ends_with_its_message,
        "last,kept",
        [("done", False), ("pending", True)],
        monkeypatch=monkeypatch,
        tmp_path=tmp_path,
    )


# --- one look for the input area, at the prompt and while a turn runs ---------------------


def test_the_input_hint_is_always_enter_prompt():
    offer = [
        {"role": "user", "content": "read it"},
        {"role": "assistant", "content": "Done. Want me to run the tests?"},
    ]
    state = SimpleNamespace(messages=offer)
    cfg = SimpleNamespace(root=".", test_command="pytest")
    assert session_life._input_hint(cfg, state) == "Enter Prompt"  # was Try "yes, run the tests"


def test_the_turns_input_rows_use_the_prompts_colours(turn):
    rule, line = ui.steering_rows()[-2:]
    assert str(rule.style) == ui.INPUT_COLOURS["rule"]  # was "dim": blank rows on his screen
    assert line.plain == ui.PROMPT_MARK + "Enter Prompt"  # no drawn cursor, no extra space
    styles = input_mod.prompt_style().style_rules
    assert ("rule", f"fg:{ui.INPUT_COLOURS['rule']}") in styles
    assert ui._status_style("class:mode-auto") == "bold #e5c07b"


def test_a_sent_prompt_is_a_shaded_band_apart_from_replies():
    band = ui.sent_prompt("read both files\nthen summarise", 40)
    rows = band.plain.split("\n")
    assert rows[0].startswith(ui.PROMPT_MARK + "read both files")
    assert all(len(r) == 40 for r in rows)  # padded to the window: a band, not ragged text
    assert all(ui.sent_band_bg() in str(span.style) for span in band.spans)
    wrapped = ui.sent_prompt("word " * 20, 30).plain.split("\n")
    assert len(wrapped) > 1 and all(len(r) == 30 for r in wrapped)
    assert wrapped[1].startswith("  ")  # a wrapped line keeps the indent under the mark
