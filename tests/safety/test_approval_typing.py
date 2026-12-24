"""Typing while an approval menu opens.

A user typed "Remember for every project: I like type hints in Python." while /init's
approval was up. The "y" of "every" answered Yes, the words before it were lost, and the rest
was sent as "project: I like type hints in Python.", so the memory was saved for the project.
Now the line being typed carries on in the menu and never answers it."""

import io

import pytest
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.output import DummyOutput
from rich.console import Console

from minni_code.cli import input as input_mod
from minni_code.cli.input import InputReader, set_active_reader
from minni_code.core import interrupt
from minni_code.safety import AutoApprove, confirm_action


@pytest.fixture(autouse=True)
def _no_active_reader():
    """These readers' input pipes close with the test: one left active answers the next test's
    approval with an end of input, which stops it (SessionQuit)."""
    yield
    set_active_reader(None)


def _reader(tmp_path, pipe):
    console = Console(file=io.StringIO(), force_terminal=False, width=120)
    reader = InputReader(
        console, history_path=tmp_path / "h", io={"input": pipe, "output": DummyOutput()}
    )
    set_active_reader(reader)
    return console


def test_a_sentence_typed_into_the_menu_does_not_answer_it_and_is_sent(tmp_path):
    with create_pipe_input() as pipe:
        console = _reader(tmp_path, pipe)
        # The sentence and its Enter, then "n" once the person has read the box.
        pipe.send_text("Remember for every project: I like type hints.\rn")
        picked = confirm_action(console, "write_file", {"path": "MINNI.md"}, "diff", AutoApprove())
    assert picked is False  # the "n", not the "y" of "every"
    assert interrupt.take_steering() == ["Remember for every project: I like type hints."]


def test_a_line_left_unsent_goes_back_to_the_prompt_whole(tmp_path):
    with create_pipe_input() as pipe:
        console = _reader(tmp_path, pipe)
        pipe.send_text("say yes to 2 things")
        pipe.send_text("\x1b")  # Esc stops; the typed line must survive it
        try:
            confirm_action(console, "write_file", {"path": "x"}, "diff", AutoApprove())
        except Exception:
            pass
    assert interrupt.take_leftover() == "say yes to 2 things"


def test_a_line_typed_before_the_menu_carries_on_in_it(tmp_path):
    interrupt.put_draft("fix the ")
    with create_pipe_input() as pipe:
        console = _reader(tmp_path, pipe)
        pipe.send_text("tests\ry")
        assert confirm_action(console, "write_file", {"path": "x"}, "d", AutoApprove()) is True
    assert interrupt.take_steering() == ["fix the tests"]


def test_a_letter_within_the_guard_counts_as_typing(tmp_path, monkeypatch):
    monkeypatch.setattr(input_mod, "KEY_GUARD_S", 30.0)
    with create_pipe_input() as pipe:
        console = _reader(tmp_path, pipe)
        # "y" at once is typing; its Enter sends it as a message; Esc then stops the menu.
        pipe.send_text("y\r\x1b")
        try:
            confirm_action(console, "write_file", {"path": "x"}, "d", AutoApprove())
            answered = True
        except Exception:
            answered = False
    assert answered is False
    assert interrupt.take_steering() == ["y"]


def test_a_letter_after_the_guard_still_answers(tmp_path):
    with create_pipe_input() as pipe:
        console = _reader(tmp_path, pipe)
        pipe.send_text("y")
        assert confirm_action(console, "write_file", {"path": "x"}, "d", AutoApprove()) is True
    assert interrupt.take_steering() == []


def test_the_typed_prompt_for_a_command_says_enter_declines_and_a_does_not_run_it():
    """Under "[y/N]" the help said "Type y (or just Enter) to
    approve", and 'a', which the prompt does not offer for a command, ran it."""
    answers = iter(["?", "a", ""])
    out = io.StringIO()
    console = Console(file=out, force_terminal=False, width=120)
    console.input = lambda *a, **k: next(answers)
    set_active_reader(None)
    picked = confirm_action(console, "run_shell", {"command": "python -c 1"}, "", AutoApprove())
    assert picked is False
    text = out.getvalue()
    assert "n or Enter to decline" in text and "just Enter) to approve" not in text
