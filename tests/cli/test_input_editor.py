"""The prompt_toolkit editor path: slash completion, Alt+Enter newline, history file.
Driven through a pipe with a dummy output, no terminal needed."""

from pathlib import Path

from prompt_toolkit.completion import CompleteEvent
from prompt_toolkit.document import Document
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.output import DummyOutput

from minni_code.cli.input import HISTORY_PATH, build_session


def _session(tmp_path, pipe):
    return build_session(tmp_path / "history", input=pipe, output=DummyOutput())


def _prompt(tmp_path, keys: str) -> str:
    with create_pipe_input() as pipe:
        session = _session(tmp_path, pipe)
        pipe.send_text(keys)
        return session.prompt("you> ")


def _completions(tmp_path, text: str) -> list[str]:
    with create_pipe_input() as pipe:
        session = _session(tmp_path, pipe)
        return [c.text for c in session.completer.get_completions(Document(text), CompleteEvent())]


def test_slash_completion_offers_matching_commands(tmp_path):
    assert _completions(tmp_path, "/mode") == ["/models", "/model"] or _completions(
        tmp_path, "/mode"
    ) == ["/model", "/models"]
    assert _completions(tmp_path, "/und") == ["/undo"]
    assert _completions(tmp_path, "/") and all(
        c.startswith("/") for c in _completions(tmp_path, "/")
    )


def test_no_completion_after_a_space_or_for_plain_text(tmp_path):
    assert _completions(tmp_path, "/model nvi") == []
    assert _completions(tmp_path, "fix the bug") == []


def test_plain_enter_submits(tmp_path):
    assert _prompt(tmp_path, "fix the bug\r") == "fix the bug"


def test_alt_enter_inserts_newline(tmp_path):
    # ESC then Enter is what terminals send for Alt+Enter.
    assert _prompt(tmp_path, "line one\x1b\rline two\r") == "line one\nline two"


def test_history_is_written_to_the_given_file(tmp_path):
    _prompt(tmp_path, "remember me\r")
    assert "remember me" in (tmp_path / "history").read_text(encoding="utf-8")


def test_default_history_lives_under_the_user_dir():
    # Not per-project: a fixed file under MinniCode's own home, wherever that
    # resolves to (the real %USERPROFILE%\.minni_code, or MINNI_CODE_HOME in
    # this test run).
    assert HISTORY_PATH.name == "history"
    assert HISTORY_PATH.is_absolute()
    assert HISTORY_PATH.parent != Path.cwd()


def test_bottom_toolbar_shows_live_status(tmp_path):
    with create_pipe_input() as pipe:
        session = build_session(
            tmp_path / "history",
            input=pipe,
            output=DummyOutput(),
            bottom_toolbar=lambda: "nvidia/nemotron-3-super-120b-a12b",
        )
        assert session.bottom_toolbar() == "nvidia/nemotron-3-super-120b-a12b"
