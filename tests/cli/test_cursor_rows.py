"""cursor_rows.py: where the cursor is, for a terminal that does not answer a cursor position
request (the Claude app's Terminal panel). Without it the input sat under the last
output and the status lines, with the model, never showed."""

import io
import sys
from types import SimpleNamespace

import pytest

from minni_code.cli import cursor_rows, ui
from tests.cases import each_case


def tracker(cols=20, rows=10):
    return cursor_rows.RowTracker(size=lambda: SimpleNamespace(columns=cols, lines=rows))


def test_lines_wrapping_and_scrolling_are_counted():
    t = tracker()
    t.feed("one\ntwo\n")
    assert (t.row, t.col) == (2, 0)
    t.feed("x" * 25)  # 20 columns: wraps once
    assert (t.row, t.col) == (3, 5)
    t.feed("\n" * 50)  # past the bottom the screen scrolls
    assert t.row == 9 and t.rows_below() == 1


def test_wide_characters_take_two_columns():
    t = tracker(cols=10)
    t.feed("界" * 5)
    assert (t.row, t.col) == (0, 10)
    t.feed("界")
    assert (t.row, t.col) == (1, 2)


def test_cursor_moves_clears_and_colours():
    t = tracker()
    t.feed("\x1b[31mred\x1b[0m\n\n\n")
    assert t.row == 3
    t.feed("\x1b[2A")
    assert t.row == 1
    t.feed("\x1b[5;3H")
    assert (t.row, t.col) == (4, 2)
    t.feed("\x1b[2J\x1b[H")
    assert (t.row, t.col) == (0, 0)
    t.feed("\x1b]8;;https://x\x1b\\link\x1b]8;;\x1b\\")  # a hyperlink is no text
    assert t.col == 4


def test_the_full_screen_boxes_leave_the_cursor_where_it_was():
    t = tracker()
    t.feed("a\nb\nc\n")
    t.feed("\x1b[?1049h\x1b[H" + "box\n" * 9 + "\x1b[?1049l")
    assert t.row == 3


def test_a_sequence_cut_between_two_writes_is_read_whole():
    t = tracker()
    t.feed("\n\n\n\x1b[")
    t.feed("2A")
    assert t.row == 1


def test_no_terminal_is_left_alone(monkeypatch):
    cursor_rows.stop()
    out = io.StringIO()
    monkeypatch.setattr(sys, "stdout", out)
    monkeypatch.delenv(cursor_rows.FORCE_ENV, raising=False)
    monkeypatch.setattr(cursor_rows, "_console_cursor", lambda: (7, 0, 30))
    try:
        assert cursor_rows.start() is False
        assert cursor_rows.active() is None and not cursor_rows.answered()
        assert sys.stdout is out and out.getvalue() == ""
    finally:
        cursor_rows.stop()


@pytest.mark.skipif(sys.platform == "win32", reason="Windows answers from its console API")
def test_a_terminal_that_answers_is_counted_from_its_row_with_no_clear(monkeypatch):
    """In macOS Terminal the input and status lines floated under "Thinking..." while
    a reply came, with an empty band below them, because nothing was counted there."""
    cursor_rows.stop()
    out = io.StringIO()
    out.isatty = lambda: True
    monkeypatch.setattr(sys, "stdout", out)
    monkeypatch.delenv(cursor_rows.FORCE_ENV, raising=False)
    monkeypatch.setattr(cursor_rows, "_answers_cpr", lambda: (12, 0))
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True, raising=False)
    try:
        assert cursor_rows.start() is True and cursor_rows.answered()
        assert out.getvalue() == ""  # nothing cleared: the scrollback stays as it was
        print("a reply\nof two lines")
        assert cursor_rows.active().row == 14
        assert cursor_rows.rows_below() is not None  # the live frame pads to the bottom
    finally:
        cursor_rows.stop()


@pytest.mark.skipif(sys.platform == "win32", reason="Windows answers from its console API")
def test_a_command_s_end_counts_again_from_the_terminal_s_answer(monkeypatch):
    cursor_rows.stop()
    out = io.StringIO()
    out.isatty = lambda: True
    monkeypatch.setattr(sys, "stdout", out)
    monkeypatch.delenv(cursor_rows.FORCE_ENV, raising=False)
    answers = iter([(3, 0), (20, 4)])
    monkeypatch.setattr(cursor_rows, "_answers_cpr", lambda: next(answers))
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True, raising=False)
    try:
        cursor_rows.start()
        cursor_rows.reseed()  # a program wrote to the terminal itself: asked again
        assert (cursor_rows.active().row, cursor_rows.active().col) == (20, 4)
    finally:
        cursor_rows.stop()


def test_where_the_terminal_does_not_answer_there_is_nothing_to_ask_again(monkeypatch):
    cursor_rows.stop()
    t = tracker()
    t.row = 5
    monkeypatch.setattr(cursor_rows, "_tracker", t)

    def never():
        raise AssertionError("asked")

    monkeypatch.setattr(cursor_rows, "_answers_cpr", never)
    cursor_rows.reseed()
    assert t.row == 5


@pytest.mark.skipif(sys.platform == "win32", reason="Windows answers from its console API")
def test_one_that_does_not_is_cleared_and_followed(monkeypatch):
    cursor_rows.stop()
    out = io.StringIO()
    monkeypatch.setattr(sys, "stdout", out)
    monkeypatch.setenv(cursor_rows.FORCE_ENV, "1")
    try:
        assert cursor_rows.start() is True
        assert out.getvalue().startswith("\x1b[2J\x1b[H")
        print("line one\nline two")
        assert cursor_rows.active().row == 2
    finally:
        cursor_rows.stop()
    assert sys.stdout is out


def test_the_prompt_takes_the_count_in_place_of_the_terminals_answer(monkeypatch):
    from prompt_toolkit.renderer import Renderer

    import minni_code.cli.input  # noqa: F401 (installs the hook)

    t = tracker(rows=40)
    t.feed("\n" * 10)
    monkeypatch.setattr(cursor_rows, "_tracker", t)
    renderer = SimpleNamespace(full_screen=False, _min_available_height=0)
    Renderer.request_absolute_cursor_position(renderer)
    assert renderer._min_available_height == 30  # rows 10 to 39: the input goes to the bottom


def test_a_terminal_that_answers_is_asked_at_the_prompt_though_counted(monkeypatch):
    from prompt_toolkit.renderer import Renderer

    import minni_code.cli.input  # noqa: F401

    t = tracker(rows=40)
    monkeypatch.setattr(cursor_rows, "_tracker", t)
    monkeypatch.setattr(cursor_rows, "_answered", True)
    renderer = SimpleNamespace(full_screen=False, _min_available_height=0)
    with pytest.raises(AttributeError):  # prompt_toolkit's own request: it needs a real output
        Renderer.request_absolute_cursor_position(renderer)
    assert renderer._min_available_height == 0  # not the count


def test_without_a_count_the_terminal_is_asked_as_before(monkeypatch):
    from prompt_toolkit.renderer import Renderer

    import minni_code.cli.input  # noqa: F401

    monkeypatch.setattr(cursor_rows, "_tracker", None)
    renderer = SimpleNamespace(
        full_screen=True, _min_available_height=0, output=None, _cursor_pos=SimpleNamespace(y=0)
    )
    renderer.output = SimpleNamespace(get_size=lambda: SimpleNamespace(rows=24))
    Renderer.request_absolute_cursor_position(renderer)
    assert renderer._min_available_height == 24  # prompt_toolkit's own full-screen branch


def _case_test_a_model_without_a_name_reads_from_its_id(model, name):
    """The status line said "moonshotai/kimi-k3.1-pro"."""
    assert ui.readable_model(model) == name
    shown = ui.MODEL_NAMES.get(model.removesuffix(":free")) or name  # a named model keeps it
    assert ui.model_status("nvidia", model) == f"{shown} · NVIDIA"


def test_a_model_without_a_name_reads_from_its_id():
    each_case(
        _case_test_a_model_without_a_name_reads_from_its_id,
        "model, name",
        [
            ("moonshotai/kimi-k3.1-pro", "Kimi K3.1 Pro"),
            ("google/gemma-3-12b-it", "Gemma 3 12B IT"),
            ("mistralai/mistral-large-4-1t-a52b", "Mistral Large 4 1T"),
            ("z-ai/glm-5.3-flash", "GLM 5.3 Flash"),
            ("baidu/ernie-5.5-flash-preview:free", "Ernie 5.5 Flash Preview"),
        ],
    )
