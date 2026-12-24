"""Approval prompt: every yes variant and Enter approve, through both input paths."""

import io

import pytest
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.output import DummyOutput
from rich.console import Console

from minni_code.cli.input import InputReader, set_active_reader
from minni_code.safety import PROMPT, AutoApprove, SessionQuit, confirm_action
from tests.cases import each_case


def _console(answers):
    buf = io.StringIO()
    console = Console(file=buf, force_terminal=False, width=120)
    it = iter(answers)
    console.input = lambda *a, **k: next(it)
    return console, buf


@pytest.fixture(autouse=True)
def _no_active_reader():
    set_active_reader(None)
    yield
    set_active_reader(None)


def _case_test_yes_variants_and_enter_approve_plain_path(reply):
    console, _ = _console([reply])
    assert confirm_action(console, "write_file", {"path": "x"}, "diff", AutoApprove()) is True


def test_yes_variants_and_enter_approve_plain_path():
    each_case(
        _case_test_yes_variants_and_enter_approve_plain_path,
        "reply",
        ["", "y", "Y", "yes", "Yes", "YES", " yes ", "yes\r", "ok", "\r\n"],
        autouse=("_no_active_reader",),
    )


def _case_test_no_variants_decline(reply):
    console, _ = _console([reply])
    assert confirm_action(console, "write_file", {"path": "x"}, "diff", AutoApprove()) is False


def test_no_variants_decline():
    each_case(
        _case_test_no_variants_decline,
        "reply",
        ["n", "N", "no", "No", " no "],
        autouse=("_no_active_reader",),
    )


def test_unknown_answers_reprompt_then_decline():
    console, buf = _console(["maybe", "x", "?"])
    assert confirm_action(console, "write_file", {"path": "x"}, "diff", AutoApprove()) is False
    out = buf.getvalue()
    assert out.count("Type y (or just Enter)") == 3 and "treating as declined" in out


def test_unknown_then_yes_approves():
    console, _ = _console(["what", "y"])
    assert confirm_action(console, "write_file", {"path": "x"}, "diff", AutoApprove()) is True


def test_a_and_q_still_work():
    auto = AutoApprove()
    console, _ = _console(["A"])
    assert confirm_action(console, "edit_file", {}, "d", auto) is True and auto.files is True
    console, _ = _console(["Q"])
    with pytest.raises(SessionQuit):
        confirm_action(console, "edit_file", {}, "d", AutoApprove())


def test_eof_at_prompt_quits():
    console, _ = _console([])

    def eof(*a, **k):
        raise EOFError

    console.input = eof
    with pytest.raises(SessionQuit):
        confirm_action(console, "run_shell", {"command": "x"}, "", AutoApprove())


def _case_test_yes_variants_through_the_line_editor(tmp_path, keys):
    """The real interactive path: prompt_toolkit session registered as the
    active reader, approval typed into it, Enter submits."""
    buf = io.StringIO()
    console = Console(file=buf, force_terminal=False, width=120)
    with create_pipe_input() as pipe:
        reader = InputReader(
            console, history_path=tmp_path / "h", io={"input": pipe, "output": DummyOutput()}
        )
        assert reader.mode == "editor"
        set_active_reader(reader)
        pipe.send_text(keys)
        assert confirm_action(console, "write_file", {"path": "x"}, "diff", AutoApprove()) is True
    assert "Approve?" in PROMPT


def test_yes_variants_through_the_line_editor(tmp_path):
    each_case(
        _case_test_yes_variants_through_the_line_editor,
        "keys",
        ["\r", "y\r", "Y\r", "yes\r", "Yes\r", "YES\r"],
        tmp_path=tmp_path,
        autouse=("_no_active_reader",),
    )


def test_no_and_unknown_through_the_line_editor(tmp_path):
    buf = io.StringIO()
    console = Console(file=buf, force_terminal=False, width=120)
    with create_pipe_input() as pipe:
        reader = InputReader(
            console, history_path=tmp_path / "h", io={"input": pipe, "output": DummyOutput()}
        )
        set_active_reader(reader)
        pipe.send_text("n\r")
        assert confirm_action(console, "write_file", {"path": "x"}, "diff", AutoApprove()) is False
        pipe.send_text("huh\ry\r")
        assert confirm_action(console, "write_file", {"path": "x"}, "diff", AutoApprove()) is True
    # Approval answers must not pollute the command history file.
    assert not (tmp_path / "h").exists() or "huh" not in (tmp_path / "h").read_text()


def test_auto_approve_commands_prefix_match():
    auto = AutoApprove(commands=["python -m pytest", "ruff check"])
    console, buf = _console([])
    assert confirm_action(console, "run_shell", {"command": "python -m pytest -q tests"}, "", auto)
    assert confirm_action(console, "run_shell", {"command": "ruff check ."}, "", auto)
    assert "auto_approve_commands" in buf.getvalue()
    # A different command, or a prefix that is only a substring, still asks.
    console, _ = _console(["n"])
    assert confirm_action(console, "run_shell", {"command": "python -m pytestx"}, "", auto) is False
    console, _ = _console(["n"])
    assert confirm_action(console, "run_shell", {"command": "rm -rf ."}, "", auto) is False


def _case_test_full_auto_bypasses_every_tool_including_explicit_yes(tool_name):
    # No answer queued: a real prompt here would raise StopIteration.
    console, buf = _console([])
    auto = AutoApprove(full_auto=True)
    assert confirm_action(console, tool_name, {"path": "x"}, "diff", auto) is True
    assert "auto_approve_all" in buf.getvalue()


def test_full_auto_bypasses_every_tool_including_explicit_yes():
    each_case(
        _case_test_full_auto_bypasses_every_tool_including_explicit_yes,
        "tool_name",
        ["write_file", "run_shell", "delete_file", "git_push", "pr_create", "fetch_url"],
        autouse=("_no_active_reader",),
    )
