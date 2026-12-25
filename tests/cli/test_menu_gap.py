"""After an approval box, a block of empty rows stayed between the last line and Thinking. A box
taller than the room under the last line scrolls the window; once erased, its rows stayed
empty. The session is printed again after such a menu, as after a resize."""

import io

import pytest
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.output import DummyOutput

from minni_code.cli import cursor_rows, ui
from minni_code.cli import input as input_mod

pytestmark = pytest.mark.ui

MENU = [("", "Run this command?\n"), ("", "  pytest -q\n"), ("bold", " 1. Yes\n"), ("", " 2. No")]


def test_menu_rows_counts_wrapped_lines():
    assert input_mod.menu_rows(MENU, 80) == 4
    assert input_mod.menu_rows([("", "x" * 170 + "\n"), ("", "end")], 80) == 4
    assert input_mod.menu_rows([("", "one\n\nthree")], 80) == 3


def test_a_menu_taller_than_the_room_scrolls(monkeypatch):
    monkeypatch.setattr(cursor_rows, "rows_below", lambda: 3)
    assert input_mod.menu_scrolls(MENU, 80)
    monkeypatch.setattr(cursor_rows, "rows_below", lambda: 4)
    assert not input_mod.menu_scrolls(MENU, 80)


def test_no_cursor_to_follow_means_no_print_again(monkeypatch):
    monkeypatch.setattr(cursor_rows, "rows_below", lambda: None)
    assert not input_mod.menu_scrolls(MENU, 80)


def test_replay_soon_prints_the_session_again_at_the_prompt(monkeypatch):
    console = ui.ReplayConsole(file=io.StringIO(), force_terminal=False, width=80)
    console.print("first line")
    monkeypatch.setattr(ui, "_RESIZE_PENDING", False)
    ui.replay_soon()
    assert ui._RESIZE_PENDING
    ui.replay_if_resized(console)
    assert not ui._RESIZE_PENDING
    assert console.file.getvalue().count("first line") == 2


def test_the_menu_asks_for_it_when_it_scrolled(monkeypatch, tmp_path):
    console = ui.ReplayConsole(file=io.StringIO(), force_terminal=False, width=80)
    with create_pipe_input() as pipe:
        reader = input_mod.InputReader(
            console, history_path=tmp_path / "h", io={"input": pipe, "output": DummyOutput()}
        )
        for scrolled in (True, False):
            monkeypatch.setattr(ui, "_RESIZE_PENDING", False)
            monkeypatch.setattr(input_mod, "menu_scrolls", lambda *a, s=scrolled: s)
            pipe.send_text("\r")
            assert reader.choose([("y", "Yes"), ("n", "No")]) == "y"
            assert ui._RESIZE_PENDING is scrolled
