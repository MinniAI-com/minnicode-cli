"""Typing while a question of the session's start is on the screen.

A person who started MinniCode and typed "fix the failing test please" at once answered the
questions with it: the letters and the Enter said yes to auto mode, and the request was lost.
Every menu now keeps what is typed for the prompt, and an Enter after typing answers nothing."""

import io

import pytest
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.output import DummyOutput
from rich.console import Console

from minni_code.cli import commands
from minni_code.cli import input as input_mod
from minni_code.cli.commands import SessionState
from minni_code.cli.input import InputReader, set_active_reader
from minni_code.core import config as config_module
from minni_code.core import interrupt
from minni_code.core.config import Config
from minni_code.safety import AutoApprove
from tests.cases import each_case

TOO_EARLY = "now say yes to nothing and fix the test"


@pytest.fixture(autouse=True)
def _no_active_reader():
    yield
    set_active_reader(None)


def _reader(tmp_path, pipe):
    console = Console(file=io.StringIO(), force_terminal=False, width=120)
    reader = InputReader(
        console, history_path=tmp_path / "h", io={"input": pipe, "output": DummyOutput()}
    )
    set_active_reader(reader)
    return reader, console


def _state(tmp_path, monkeypatch, console):
    monkeypatch.setattr(config_module, "USER_CONFIG_PATH", tmp_path / "home" / "config.json")
    root = tmp_path / "project"
    root.mkdir(exist_ok=True)
    (tmp_path / "notes").mkdir(exist_ok=True)
    cfg = Config(provider="nvidia", model=None, root=str(root))
    cfg.memory_root = str(tmp_path / "notes")
    return SessionState(
        console=console,
        cfg=cfg,
        client=None,
        auto=AutoApprove(),
        messages=[{"role": "system", "content": "s"}],
        session_usage={"input_tokens": 0, "output_tokens": 0},
    )


def _github(state, reader, monkeypatch):
    added = []
    monkeypatch.setattr(commands, "add_github", added.append)
    commands.offer_github(state, "start")
    return added


def _auto(state, reader, monkeypatch):
    commands.offer_auto_mode(state, reader)
    return state.auto.auto_mode


def _copy_home(state, reader, monkeypatch):
    from minni_code.memory import project

    copied = []
    monkeypatch.setattr(project, "copy_due", lambda *a: "MINNI.md")
    monkeypatch.setattr(project, "copy_home", lambda *a: copied.append(a) or "")
    monkeypatch.setattr(project, "decline_copy", lambda *a: copied.append("no"))
    commands.offer_copy_home(state, reader)
    return copied


def _notes(state, reader, monkeypatch):
    from minni_code.memory import notes_trust

    answers = []
    monkeypatch.setattr(notes_trust, "sync", lambda cfg: False)
    monkeypatch.setattr(notes_trust, "unanswered", lambda cfg: {"MINNI.md": "x"})
    monkeypatch.setattr(notes_trust, "answer", lambda cfg, due, yes: answers.append(yes))
    commands.settle_notes(state, reader)
    return answers


def _instruction(state, reader, monkeypatch):
    from minni_code.custom import instructions, learning

    saved = []
    monkeypatch.setattr(learning, "repeated", lambda text: "Use tabs.")
    monkeypatch.setattr(instructions, "save", lambda *a: saved.append(a))
    commands.offer_instruction(state, "use tabs", reader)
    return saved


def _plugin(state, reader, monkeypatch):
    return commands._plugin_yes(state, "deploy")


def test_a_request_typed_at_a_start_question_answers_nothing_and_is_kept(tmp_path, monkeypatch):
    def case(question, tmp_path, monkeypatch):
        with create_pipe_input() as pipe:
            reader, console = _reader(tmp_path, pipe)
            state = _state(tmp_path, monkeypatch, console)
            # The request and its Enter, then Esc: the question is still there to be left.
            pipe.send_text(f"{TOO_EARLY}\r\x1b")
            assert not question(state, reader, monkeypatch)
        assert interrupt.take_leftover() == TOO_EARLY

    each_case(
        case,
        "question",
        [_github, _auto, _copy_home, _notes, _instruction, _plugin],
        tmp_path=tmp_path,
        monkeypatch=monkeypatch,
    )


def test_a_first_letter_that_is_an_answer_key_elsewhere_is_typing_here(tmp_path, monkeypatch):
    """ "now ..." answered GitHub's question with its n, and "yes, but first ..." with its y."""

    def case(first, tmp_path, monkeypatch):
        with create_pipe_input() as pipe:
            _reader(tmp_path, pipe)
            console = Console(file=io.StringIO(), width=120)
            state = _state(tmp_path, monkeypatch, console)
            pipe.send_text(first + "\x1b")
            _github(state, None, monkeypatch)
        assert interrupt.take_leftover() == first

    each_case(case, "first", ["n", "y", "Y"], tmp_path=tmp_path, monkeypatch=monkeypatch)


def test_a_second_enter_right_after_the_request_is_no_answer(tmp_path, monkeypatch):
    monkeypatch.setattr(input_mod, "KEY_GUARD_S", 30.0)
    with create_pipe_input() as pipe:
        reader, console = _reader(tmp_path, pipe)
        state = _state(tmp_path, monkeypatch, console)
        pipe.send_text("fix it\r\r\r\x1b")
        commands.offer_auto_mode(state, reader)
    assert state.auto.auto_mode is False
    assert commands.auto_mode_unasked(state)
    assert interrupt.take_leftover() == "fix it"


def test_the_question_is_still_answered_after_the_request(tmp_path, monkeypatch):
    with create_pipe_input() as pipe:
        reader, console = _reader(tmp_path, pipe)
        state = _state(tmp_path, monkeypatch, console)
        pipe.send_text("fix it\r2")  # the request, then a number once it was read
        commands.offer_auto_mode(state, reader)
    assert state.auto.auto_mode is False
    assert not commands.auto_mode_unasked(state)  # No was saved
    assert interrupt.take_leftover() == "fix it"


def test_the_session_starts_with_the_request_in_the_prompt(tmp_path, monkeypatch):
    """The real loop, at a start and after /cd (a moved session asks the new folder's)."""
    from minni_code.engine import session_life

    def case(resume, tmp_path, monkeypatch):
        sent, turned_on = [], []
        with create_pipe_input() as pipe:
            reader, console = _reader(tmp_path, pipe)
            state = _state(tmp_path, monkeypatch, console)
            monkeypatch.setattr(session_life, "InputReader", lambda c, **kw: reader)
            monkeypatch.setattr(session_life, "_can_ask_here", lambda r: True)
            monkeypatch.setattr(commands, "add_github", turned_on.append)
            monkeypatch.setattr(commands, "start_github", lambda s: None)

            def handle(state, text):
                sent.append(text)
                turned_on.extend([1] if state.auto.auto_mode else [])
                return "exit"

            monkeypatch.setattr(session_life, "handle_input", handle)
            # The request and its Enter, Esc at GitHub's and at auto mode's question, and the
            # Enter that sends what the prompt then holds. Ctrl+D ends a session that lost it.
            pipe.send_text(f"{TOO_EARLY}\r\x1b\x1b\r\x04")
            session_life.run_session(state.cfg, resume=resume, save_sessions=False)
        assert sent == [TOO_EARLY] and turned_on == []

    each_case(
        case,
        "resume",
        [None, {"moved": True, "messages": [{"role": "system", "content": "s"}]}],
        tmp_path=tmp_path,
        monkeypatch=monkeypatch,
    )


def test_a_number_pressed_too_early_answers_when_it_is_pressed_again(tmp_path, monkeypatch):
    """The first press is too early to be an answer. Before this it stayed as typed text, and
    every later number was added to it: the question could not be answered with a number."""
    monkeypatch.setattr(input_mod, "KEY_GUARD_S", 0.3)
    rows = [
        (["1", "1"], True, ""),
        (["2", "2"], False, ""),
        (["1", "\r", "1"], True, ""),  # Enter after it is no answer and sends no "1"
        (["1", "2"], False, ""),
        (["11", "1", "\x1b"], False, "111"),  # typing that starts with a number stays typing
        (["1. fix it", "1", "\x1b"], False, "1. fix it1"),
    ]

    def case(keys, on, left, tmp_path, monkeypatch):
        import threading

        with create_pipe_input() as pipe:
            reader, console = _reader(tmp_path, pipe)
            state = _state(tmp_path, monkeypatch, console)
            pipe.send_text(keys[0])
            for n, key in enumerate(keys[1:], 1):
                threading.Timer(0.5 * n, pipe.send_text, [key]).start()
            assert bool(_auto(state, reader, monkeypatch)) is on
        assert interrupt.take_leftover() == left

    each_case(case, "keys, on, left", rows, tmp_path=tmp_path, monkeypatch=monkeypatch)
