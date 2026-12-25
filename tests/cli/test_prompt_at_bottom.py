"""The input and status lines sit on the window's last rows while a turn runs, whatever messages
come between. The live frame draws blank rows above them while the screen has room."""

import io

import pytest
from rich.console import Console
from rich.text import Text

from minni_code.cli import cursor_rows, ui


@pytest.fixture
def turn(monkeypatch):
    from minni_code.core import interrupt

    interrupt.take_leftover()
    monkeypatch.setattr(interrupt.WATCHER, "_thread", object())
    monkeypatch.setattr(ui, "_line_width", lambda: 100)
    monkeypatch.setattr(
        ui,
        "LIVE_STATUS",
        lambda: ui.status_bar_text("nvidia", "m", "", "", "auto", "minnicode-live"),
    )
    yield
    interrupt.take_leftover()


def _live(room):
    console = Console(file=io.StringIO(), force_terminal=True, width=100, height=30)
    spin = ui.SpinnerLine()
    live = ui.busy_status(console, spin)
    live.room = room
    return console, live, spin


def _frame(console, live, spin):
    lines = console.render_lines(ui._AtBottom(ui._Busy(spin), live), console.options, pad=False)
    return ["".join(s.text for s in line).rstrip() for line in lines]


def test_the_input_and_status_lines_end_on_the_last_row(turn):
    console, live, spin = _live(20)
    rows = _frame(console, live, spin)
    assert len(rows) == 20
    # The spinner is glued above the input, the free rows above it.
    # The input's rule right under it, no blank row between.
    assert "Thinking" in rows[-5]
    assert rows[-4].startswith(ui.RULE)  # the rule above the input, as at the prompt
    assert rows[-3].startswith(ui.PROMPT_MARK)  # the input line, then the rule and the model line
    assert rows[-2].startswith(ui.RULE)
    assert "auto mode" in rows[-1] and not any("/help" in r for r in rows)
    assert all(r == "" for r in rows[:-5])  # the free rows are above the spinner


def test_a_replys_live_view_keeps_its_text_up_and_the_spinner_down(turn):
    console, live, spin = _live(20)
    view = ui._live_view("Here is the plan.", 30, spin)
    lines = console.render_lines(ui._AtBottom(view, live), console.options, pad=False)
    rows = ["".join(s.text for s in line).rstrip() for line in lines]
    assert len(rows) == 20 and any("Here is the plan." in r for r in rows[:5])
    assert "Thinking" in rows[-5] and rows[-3].startswith(ui.PROMPT_MARK)


def test_text_printed_above_takes_its_rows_from_the_gap(turn):
    console, live, spin = _live(20)
    live.process_renderables([Text("one\ntwo\nthree\nfour\nfive")])
    assert live.room == 15
    rows = _frame(console, live, spin)
    assert len(rows) == 15 and rows[-3].startswith(ui.PROMPT_MARK)


def test_a_full_screen_has_no_gap_and_ends_on_the_last_row(turn):
    console, live, spin = _live(20)
    live.process_renderables([Text("\n".join(["x"] * 40))])
    assert live.room == 0
    rows = _frame(console, live, spin)
    assert rows[0] == "" and "Thinking" in rows[1] and rows[2].startswith(ui.RULE)
    assert rows[3].startswith(ui.PROMPT_MARK)
    assert live.room == len(rows)  # the screen scrolled: the frame ends on the last row


def test_a_redraw_is_only_a_redraw(turn):
    from rich.control import Control

    console, live, spin = _live(20)
    live.process_renderables([Control()])
    assert live.room == 20


def test_unknown_room_draws_the_frame_as_before(turn):
    console, live, spin = _live(None)
    rows = _frame(console, live, spin)
    assert len(rows) < 10 and rows[2].startswith(ui.RULE) and rows[3].startswith(ui.PROMPT_MARK)


def test_no_input_line_no_gap(monkeypatch):
    from minni_code.core import interrupt

    monkeypatch.setattr(interrupt.WATCHER, "_thread", None)
    console, live, spin = _live(20)
    assert len(_frame(console, live, spin)) == 2  # a blank line and the spinner


def test_rows_below_comes_from_minnicodes_own_count(monkeypatch):
    tracker = cursor_rows.RowTracker(size=lambda: type("S", (), {"columns": 80, "lines": 24})())
    tracker.feed("a\nb\nc\n")
    monkeypatch.setattr(cursor_rows, "_tracker", tracker)
    assert cursor_rows.rows_below() == 21


def test_rows_below_never_asks_the_terminal_mid_turn(monkeypatch):
    monkeypatch.setattr(cursor_rows, "_tracker", None)
    monkeypatch.setattr(cursor_rows.sys, "platform", "linux")
    assert cursor_rows.rows_below() is None


def test_a_live_frame_reads_the_room_when_it_starts(turn, monkeypatch):
    monkeypatch.setattr(cursor_rows, "rows_below", lambda: 17)
    console, live, spin = _live(None)
    monkeypatch.setattr(console, "legacy_windows", False)
    live.start()
    try:
        assert live.room == 17
    finally:
        live.stop()


# --- a resize while a turn runs: Thinking printed many times and the right margin broken ---


def test_a_resize_during_a_turn_prints_the_session_again_and_leaves_no_frame(turn, monkeypatch):
    buf = io.StringIO()
    console = ui.ReplayConsole(file=buf, force_terminal=True, width=100, height=30)
    monkeypatch.setattr(console, "legacy_windows", False)
    monkeypatch.setattr(cursor_rows, "rows_below", lambda: None)
    console.print("the message before the turn")
    live = ui.busy_status(console, ui.SpinnerLine())
    live.start()
    try:
        live.refresh()
        console.size = (60, 30)
        live.refresh()  # the size moved: wait for it to settle
        assert "[3J" not in buf.getvalue()
        monkeypatch.setattr(ui, "RESIZE_SETTLE_S", 0)
        live.refresh()
        out = buf.getvalue()
        after = out[out.rindex("[2J[3J[H") :]
        assert "the message before the turn" in after  # printed again at the new width
        assert after.count("Thinking") == 1  # one frame, nothing left from before
        assert "[1A" not in after.split("the message before the turn")[1].split("Thinking")[0]
    finally:
        live.stop()


def test_no_replay_without_a_resize(turn, monkeypatch):
    buf = io.StringIO()
    console = ui.ReplayConsole(file=buf, force_terminal=True, width=100, height=30)
    monkeypatch.setattr(console, "legacy_windows", False)
    monkeypatch.setattr(ui, "RESIZE_SETTLE_S", 0)
    live = ui.busy_status(console, ui.SpinnerLine())
    live.start()
    try:
        for _ in range(3):
            live.refresh()
        assert "[3J" not in buf.getvalue()
    finally:
        live.stop()


def test_a_stop_draws_the_last_frame_at_its_own_height(turn):
    # Rich ends a stop with a new line under the frame: on the last row it scrolled the window
    # one row a step (seen in a pseudo-console).
    console, live, spin = _live(None)
    live.start()
    live.room = 20
    live.stop()
    assert live.room is None
    assert not isinstance(live.get_renderable(), ui._AtBottom)


def test_a_stops_new_line_is_not_printed_again_after_a_resize(turn, monkeypatch):
    buf = io.StringIO()
    console = ui.ReplayConsole(file=buf, force_terminal=True, width=100, height=30)
    monkeypatch.setattr(console, "legacy_windows", False)
    console.print("one")
    live = ui.busy_status(console, ui.SpinnerLine())
    live.start()
    live.stop()
    console.print("two")
    assert len(console._drawn) == 2  # a blank row a step when it was kept


def test_a_resize_the_turn_ended_before_is_printed_at_the_prompt(monkeypatch):
    buf = io.StringIO()
    console = ui.ReplayConsole(file=buf, force_terminal=True, width=100, height=30)
    console.print("kept")
    monkeypatch.setattr(ui, "_RESIZE_PENDING", True)
    ui.replay_if_resized(console)
    assert buf.getvalue().count("kept") == 2 and not ui._RESIZE_PENDING
    ui.replay_if_resized(console)
    assert buf.getvalue().count("kept") == 2  # once


def test_windows_counts_rows_from_the_consoles_own_cursor(monkeypatch):
    out = io.StringIO()
    monkeypatch.setattr(cursor_rows, "_tracker", None)
    monkeypatch.setattr(cursor_rows.sys, "platform", "win32")
    monkeypatch.setattr(cursor_rows.sys, "stdout", out)
    monkeypatch.setenv(cursor_rows.FORCE_ENV, "1")
    monkeypatch.setattr(cursor_rows, "_console_cursor", lambda: (7, 0, 30))
    try:
        assert cursor_rows.start() is True
        assert cursor_rows.active().row == 7
        assert out.getvalue() == ""  # no clear
    finally:
        cursor_rows.stop()


def test_windows_without_a_console_is_left_alone(monkeypatch):
    monkeypatch.setattr(cursor_rows, "_tracker", None)
    monkeypatch.setattr(cursor_rows.sys, "platform", "win32")
    monkeypatch.setenv(cursor_rows.FORCE_ENV, "1")
    monkeypatch.setattr(cursor_rows, "_console_cursor", lambda: None)
    assert cursor_rows.start() is False and cursor_rows.active() is None


def test_a_long_task_is_one_row_and_the_input_stays_at_the_bottom(turn):
    # A long task wrapped to the left edge, under the elbow, and the rows counted for the input
    # were short.
    from minni_code.tools import todo

    long = "Crash fixes: SCENERY_COLORS, generate_stars, track_list init, import pygame, " * 3
    todo.update_todos(".", [{"text": long, "status": "in_progress"}, {"text": "Second track"}])
    todo.mark_message_start(None)
    try:
        console, live, spin = _live(20)
        rows = _frame(console, live, spin)
    finally:
        todo.clear_todos()
    assert len(rows) == 20
    tasks = [r for r in rows if "Crash fixes" in r or "Second track" in r]
    assert len(tasks) == 2  # one row each
    assert tasks[0].startswith(ui.RESULT.rstrip()) and tasks[0].endswith("\u2026")
    assert tasks[1].startswith(ui.RESULT_MORE) and len(tasks[0]) <= 100
    assert not any(r.startswith("pygame") or r.startswith("py1") for r in rows)
    assert rows[-3].startswith(ui.PROMPT_MARK) and "auto mode" in rows[-1]


def test_a_resize_keeps_the_blank_lines_between_a_reply_and_the_next_prompt():
    # After a resize the reply sat right above the next prompt: the record dropped every blank line.
    buf = io.StringIO()
    console = ui.ReplayConsole(file=buf, force_terminal=False, width=60, height=30)
    console.print()
    console.print(ui.sent_prompt("hello", 60))
    console.print()
    console.print("\u25cf Hello.")
    console.print()
    console.print(ui.sent_prompt("hello", 60))
    before = buf.getvalue()
    buf.seek(0)
    buf.truncate()
    console.replay()
    after = buf.getvalue().replace("\x1b[2J\x1b[3J\x1b[H", "")
    assert after == before
    assert "Hello.\n\n" in after
