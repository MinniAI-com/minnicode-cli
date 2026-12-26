"""Fixes from the colour user test of the terminal UI."""

import io
import json

from rich.console import Console

from minni_code.cli import ui
from minni_code.cli.commands import SessionState, handle_command
from minni_code.cli.input import set_active_reader
from minni_code.core.config import Config
from minni_code.engine import agent as agent_mod
from minni_code.engine import session_life
from minni_code.safety import AutoApprove


def _console(answers=()):
    buf = io.StringIO()
    console = Console(file=buf, force_terminal=False, width=120)
    it = iter(answers)
    console.input = lambda *a, **k: next(it)
    return console, buf


def _state(root, provider="nvidia"):
    console, buf = _console()
    state = SessionState(
        console=console,
        cfg=Config(provider=provider, model=None, root=str(root)),
        client=None,
        auto=AutoApprove(),
        messages=[{"role": "system", "content": "s"}],
        session_usage={"input_tokens": 0, "output_tokens": 0},
    )
    return state, buf


# 1 and 2: the box goes with the menu; a declined call keeps a record line.


def test_a_declined_call_leaves_its_line_and_the_answer(tmp_path):
    set_active_reader(None)
    console, buf = _console(["n"])
    cfg = Config(provider="nvidia", model=None, root=str(tmp_path))
    out = agent_mod._execute_tool(console, cfg, AutoApprove(), "delete_file", {"path": "x.py"})
    assert "declined" in out.lower()
    text = buf.getvalue()
    assert "Delete(x.py)" in text and ui.RESULT.strip() + "  Declined" in text


# 4: GitHub output.


def test_mcp_arguments_read_as_lines_not_json():
    from minni_code.mcp.tools import argument_lines

    lines = argument_lines({"owner": "MinniAI-com", "state": "OPEN", "labels": ["bug"]})
    assert lines.splitlines()[0].startswith("owner") and "MinniAI-com" in lines
    assert '["bug"]' in lines and "{" not in lines.splitlines()[0]
    assert argument_lines({}) == "(no arguments)"
    assert argument_lines({"q": "x" * 300}) == "q  " + "x" * 300  # whole: the box folds it
    assert argument_lines({"q": "a\nlimit  1", "n": 2}).splitlines() == [
        "q  a",
        "   limit  1",  # set in: it does not read as another argument
        "n  2",
    ]


def test_json_results_are_summarised_for_the_reader():
    issues = json.dumps({"issues": [], "totalCount": 0, "pageInfo": {"hasNextPage": False}})
    assert ui.summarize_json(issues) == ["issues: 0 items · totalCount: 0"]
    assert ui.summarize_json("[1, 2, 3]") == ["3 items"]
    assert ui.summarize_json("not json") == []
    assert ui.summarize_json("{}") == ["(an empty result)"]


def test_a_long_tool_list_is_counted_in_full():
    listing = "=== MINNICODE MEMORY: mcp/github ===\n" + "\n".join(
        f"- tool_{i}(owner: string): does thing {i}" for i in range(46)
    )
    console, buf = _console()
    ui.print_tool_result(console, listing, name="mcp_tools", args={"server": "github"})
    assert "Listed 46 tools of github" in buf.getvalue()


# 5: Connect GitHub? in the arrow-key menu.


def test_connect_github_uses_the_menu_in_a_real_terminal(tmp_path):
    from prompt_toolkit.input import create_pipe_input
    from prompt_toolkit.output import DummyOutput

    from minni_code.cli import commands
    from minni_code.cli.input import InputReader

    buf = io.StringIO()
    console = Console(file=buf, force_terminal=False, width=120)
    with create_pipe_input() as pipe:
        reader = InputReader(
            console, history_path=tmp_path / "h", io={"input": pipe, "output": DummyOutput()}
        )
        set_active_reader(reader)
        try:
            pipe.send_text("3")  # Never ask again
            assert commands._github_answer(console) == "never"
            pipe.send_text("\r")  # starts on Yes
            assert commands._github_answer(console) == "y"
        finally:
            set_active_reader(None)
    assert "Connect GitHub?" not in buf.getvalue()  # drawn by the menu, then erased


# 6: no automatic highlighting of plain numbers and paths.


def test_the_session_console_replays_and_does_not_highlight(monkeypatch, tmp_path):
    given = []

    class Reader:
        mode = "plain"

        def __init__(self, console, **kwargs):
            given.append(console)

        def read(self, prompt=""):
            raise EOFError

    monkeypatch.setattr(session_life, "InputReader", Reader)
    monkeypatch.setattr(session_life, "DirectClient", lambda *a, **k: object())
    cfg = Config(provider="nvidia", model=None, root=str(tmp_path))
    assert session_life.run_session(cfg, save_sessions=False) == 0
    [console] = given
    assert isinstance(console, ui.ReplayConsole)  # a resize prints the session again
    assert console.render_str("42 files in /srv/app").spans == []  # no numbers coloured at random


# 7: /status outside a git repository, and on a Claude session.


def test_status_outside_git_is_one_short_line(tmp_path):
    state, buf = _state(tmp_path, provider="claude")
    state.client = type("C", (), {"counter": type("K", (), {"label": lambda self: "x 1/50"})()})()
    handle_command("/status", state)
    out = buf.getvalue()
    assert "git:      (not a git repository)" in out
    assert "fatal" not in out and "branch:" not in out
    assert "requests:" not in out  # the OpenRouter day means nothing on a Claude session


# 3: the model runs the project's usual test command instead of refusing.


def test_the_rules_say_to_run_the_usual_test_command():
    from pathlib import Path

    import minni_code

    memory = Path(minni_code.__file__).parent / "memory"
    rules = (memory / "OnDemandMemory" / "boundaries.md").read_text(encoding="utf-8")
    assert "run the project's usual one with run_shell" in rules
    always = (memory / "AlwaysOnMemory.md").read_text(encoding="utf-8")
    assert "such as a secret or a test command" not in always


# Claude Code's layout: the input area at the bottom
# of the window, the free rows above it, two status lines under the input.


def test_the_spare_rows_go_above_the_input(tmp_path):
    from prompt_toolkit.input import create_pipe_input
    from prompt_toolkit.layout import Window
    from prompt_toolkit.output import DummyOutput

    from minni_code.cli.input import build_session

    with create_pipe_input() as pipe:
        session = build_session(
            tmp_path / "h", bottom_toolbar="status", input=pipe, output=DummyOutput()
        )
    # The root is the window-wide float container for the slash menu.
    first = session.layout.container.content.children[0]
    # As many shares as the window has rows: all the spare ones, and no more to count through.
    assert isinstance(first, Window) and first.height().weight == 40  # DummyOutput's rows


def test_two_status_lines_model_folder_usage_then_mode(monkeypatch):
    # The mode at the right of the model line; no hints line.
    monkeypatch.setattr(ui, "_line_width", lambda: 120)
    parts = ui.status_bar_text("claude", "haiku", "", "1k in / 2 out", "auto", "MinniCode")
    lines = "".join(t for _, t in parts).split("\n")
    assert lines[1].strip().startswith("Haiku | MinniCode | 1k in / 2 out")  # title-cased
    assert lines[1].endswith("\u23f5\u23f5 auto mode on") and len(lines[1]) == 120
    assert len(lines) == 2  # no hints line
    assert ("class:model", "Haiku") in parts
    assert ("class:mode-auto", "\u23f5\u23f5 auto mode on") in parts


def test_a_narrow_status_line_puts_the_mode_on_the_second_line(monkeypatch):
    monkeypatch.setattr(ui, "_line_width", lambda: 50)
    parts = ui.status_bar_text("claude", "haiku", "", "1k in / 2 out", "edits", "MinniCode")
    lines = "".join(t for _, t in parts).split("\n")
    assert lines[1].strip() == "Haiku | MinniCode | 1k in / 2 out"
    assert lines[2].strip() == "\u23f5\u23f5 accept edits on (shift+tab to cycle)"


def test_the_plain_prompt_keeps_a_plain_arrow():
    from minni_code.cli.input import _plain_prompt

    assert _plain_prompt(ui.prompt_text()) == "> "


# Resize: the terminal re-wraps the full-width rule when the window narrows (exe test).


def _screen(rows):
    from prompt_toolkit.layout.screen import Char, Screen

    screen = Screen()
    for y, text in enumerate(rows):
        for x, ch in enumerate(text):
            screen.data_buffer[y][x] = Char(ch)
    return screen


def test_rows_added_by_reflow_counts_the_wrapped_rule():
    from minni_code.cli.input import rows_added_by_reflow

    screen = _screen(["─" * 199, "> hi"])
    assert rows_added_by_reflow(screen, 1, 200, 100) == 1  # the rule now takes two rows
    assert rows_added_by_reflow(screen, 1, 200, 60) == 3
    assert rows_added_by_reflow(screen, 1, 200, 250) == 0  # wider: nothing re-wraps
    assert rows_added_by_reflow(screen, 1, 200, 100, cursor_x=150) == 2  # long typed line


def test_resize_moves_up_past_the_added_rows_before_the_redraw():
    from types import SimpleNamespace

    from prompt_toolkit.data_structures import Point, Size

    from minni_code.cli.input import reflow_safe_resize

    calls = []
    output = SimpleNamespace(
        get_size=lambda: Size(rows=30, columns=100), cursor_up=lambda n: calls.append(("up", n))
    )
    renderer = SimpleNamespace(
        _last_size=Size(rows=30, columns=200),
        _last_screen=_screen(["─" * 199, "> "]),
        _cursor_pos=Point(x=2, y=1),
    )
    app = SimpleNamespace(renderer=renderer, output=output)
    app._on_resize = lambda: calls.append(("redraw",))
    reflow_safe_resize(app)
    app._on_resize()
    assert calls == [("up", 1), ("redraw",)]


def test_both_the_input_and_the_menu_use_it(monkeypatch, tmp_path):
    from prompt_toolkit.input import create_pipe_input
    from prompt_toolkit.output import DummyOutput

    from minni_code.cli import input as input_mod

    calls = []
    monkeypatch.setattr(
        input_mod, "reflow_safe_resize", lambda app, replay=None: calls.append((app, replay))
    )
    console = ui.ReplayConsole(file=io.StringIO(), force_terminal=False, width=80)
    with create_pipe_input() as pipe:
        io_args = {"input": pipe, "output": DummyOutput()}
        session = input_mod.build_session(tmp_path / "h", replay=console.replay, **io_args)
        assert calls == [(session.app, console.replay)]
        reader = input_mod.InputReader(console, history_path=tmp_path / "h2", io=io_args)
        calls.clear()  # its own input's
        pipe.send_text("\r")
        assert reader.choose([("y", "Yes"), ("n", "No")]) == "y"
    assert [replay for _, replay in calls] == [console.replay]


# Resize again and again: Windows Terminal pushed the blank rows that hold the
# input at the bottom into its scrollback; a resize now clears the screen and the scrollback
# and prints the session again at the new width, as Claude Code does.


def test_replay_console_prints_the_session_again_at_the_new_width():
    import io

    from rich.control import Control

    from minni_code.cli.ui import ReplayConsole

    buf = io.StringIO()
    console = ReplayConsole(file=buf, width=40, force_terminal=False, highlight=False)
    console.print("x" * 30)
    console.print(Control())  # Live's redraw request: not kept
    console.draw(lambda: console.file.write("image\n"))
    assert len(console._drawn) == 2

    console.width = 20
    buf.truncate(0)
    buf.seek(0)
    console.replay()
    clear = "\x1b[2J\x1b[3J\x1b[H"
    out = buf.getvalue()
    assert out.startswith(clear)
    assert out[len(clear) :] == "x" * 20 + "\n" + "x" * 10 + "\nimage\n"
    assert len(console._drawn) == 2  # a replay keeps nothing new


def test_resize_with_replay_clears_reprints_and_redraws_from_there():
    from types import SimpleNamespace

    from minni_code.cli.input import reflow_safe_resize

    calls = []
    renderer = SimpleNamespace(reset=lambda **kw: calls.append(("reset", kw)))
    app = SimpleNamespace(
        renderer=renderer,
        _request_absolute_cursor_position=lambda: calls.append(("cpr",)),
        _redraw=lambda: calls.append(("draw",)),
    )
    app._on_resize = lambda: calls.append(("old erase",))
    reflow_safe_resize(app, lambda: calls.append(("replay",)))
    app._on_resize()
    assert calls == [
        ("reset", {"leave_alternate_screen": False}),
        ("replay",),
        ("cpr",),
        ("draw",),
    ]


# UX pass: a stop at an approval leaves one record, typed or from the menu.


def test_a_typed_q_leaves_one_stopped_line(tmp_path):
    import pytest

    from minni_code.safety import SessionQuit, confirm_action

    set_active_reader(None)
    console, buf = _console(["q"])
    with pytest.raises(SessionQuit):
        confirm_action(console, "delete_file", {"path": "x.py"}, "", AutoApprove())
    out = buf.getvalue()
    assert out.count("Stopped. Tell MinniCode what to do instead.") == 1


def test_a_burst_of_resizes_prints_the_session_once_it_settles():
    """In the Claude app's panel, dragging the pane's edge sent ~50 sizes in two
    seconds, and each one cleared the screen and printed the whole session again."""
    import asyncio
    from types import SimpleNamespace

    from minni_code.cli import input as input_mod

    replays = []
    renderer = SimpleNamespace(reset=lambda **kw: None)
    app = SimpleNamespace(
        renderer=renderer, _request_absolute_cursor_position=lambda: None, _redraw=lambda: None
    )
    app._on_resize = lambda: None
    input_mod.reflow_safe_resize(app, lambda: replays.append(1))

    async def drag():
        for _ in range(20):
            app._on_resize()
            await asyncio.sleep(0.01)
        assert replays == []  # still moving
        await asyncio.sleep(input_mod.RESIZE_SETTLE_S + 0.1)

    asyncio.run(drag())
    assert replays == [1]
