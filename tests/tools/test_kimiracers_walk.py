"""What a session building a racing game showed about the workflow: a game's track
looked wrong, and the model made ten edits to colour values and said "should now be much more
visible" without one look at the window. The cause, a rectangle drawn over the road, was plain
in a picture. Also: the bare word "issue" loaded GitHub's tool list, and each new turn stubbed
the files of the turn before in a small conversation."""

# The session's tests are split by what each one protects; the rest:
#  tests/custom/test_kimiracers_walk.py, tests/engine/test_kimiracers_walk.py,
#  tests/mcp/test_kimiracers_walk.py, tests/memory/test_kimiracers_walk.py

import os

import pytest

from minni_code.engine import agent, attachments
from minni_code.tools import look as look_tool
from minni_code.tools import shell, todo
from tests.cases import each_case


@pytest.fixture(autouse=True)
def a_game_is_open(monkeypatch):
    """A background program of this session with a window, on a model that sees pictures."""
    todo.clear_todos()
    monkeypatch.setattr(shell, "ONE_SHOT", False)
    monkeypatch.setattr(shell, "background_processes", lambda: [{"pid": 4242, "command": "g"}])
    monkeypatch.setattr(look_tool, "has_window", lambda pid: True)
    monkeypatch.setattr(attachments, "model_sees_images", lambda provider, model: True)
    monkeypatch.setitem(agent.EXECUTORS, "look", lambda root, pid: "picture of the window sent")
    # These tests count model calls for the look nudges; the "not verified" question
    # (tests/engine/test_kimiracers_loop.py) would add one to each.
    monkeypatch.setattr(agent, "_unverified_due", lambda stats, reply: False)
    yield
    todo.clear_todos()


# --- the first development test on Haiku -----------------------------------------------------


def test_glob_reads_braces_as_a_shell_does(tmp_path):
    from minni_code.tools import search

    game = tmp_path / "Game"
    (game / "sub").mkdir(parents=True)
    for name in ("main.py", "game.js", "index.html", "notes.txt", "sub/deep.py"):
        (game / name).write_text("x", encoding="utf-8")

    found = search.glob(str(tmp_path), "Game/**/*.{py,js,html,ts}").splitlines()

    assert sorted(found) == ["Game/game.js", "Game/index.html", "Game/main.py", "Game/sub/deep.py"]
    assert search.glob(str(tmp_path), "*.{txt}") == "(no matches)"  # no comma: a literal brace
    assert search.glob(str(tmp_path), "{main,game}.*").count("\n") == 1


def test_the_outline_shows_which_parameters_have_defaults(tmp_path):
    from minni_code.tools import fs

    (tmp_path / "game.py").write_text(
        'class Game:\n    def __init__(self, track_id="sauga_city"):\n        pass\n'
        "    def go(self, a, b=1, *rest, key, flag=False, **more):\n        pass\n",
        encoding="utf-8",
    )
    out = fs.file_outline(str(tmp_path), "game.py")
    assert "def __init__(self, track_id=...)" in out
    assert "def go(self, a, b=..., *rest, key, flag=..., **more)" in out


def test_a_flat_picture_is_said_and_not_sent(tmp_path, monkeypatch):
    monkeypatch.setattr(look_tool.sys, "platform", "win32")
    monkeypatch.setitem(shell._BACKGROUND, 777, {"proc": None, "command": "python main.py"})
    monkeypatch.setattr(look_tool, "process_tree", lambda pid: {pid})
    monkeypatch.setattr(look_tool, "largest_window", lambda pids: (1, "KimiRacers"))
    black = [bytes(3 * 8)] * 6
    monkeypatch.setattr(look_tool, "capture", lambda hwnd: (8, 6, black))
    look_tool.take_pending()

    out = look_tool.look(str(tmp_path), 777)

    assert "one flat colour, RGB(0, 0, 0)" in out and "no picture was sent" in out
    assert "off the screen" in out and look_tool.take_pending() == []


B = chr(92)  # one backslash, as a model writes "\n" inside python -c


# --- the shell gate refused ordinary code ----------------------------------------------------


def test_code_and_switches_with_a_colon_are_not_data_streams(tmp_path):
    def check(command):
        assert shell.command_escape_reason(str(tmp_path), command) is None, command

    each_case(
        check,
        "command",
        [
            # round 2 of the development test: the model stopped the task on this refusal
            f"python -c \"import time; exec('while True:{B}n    time.sleep(1)')\"",
            f"python -c \"exec('try:{B}n    x = 1{B}nexcept ValueError:{B}n    pass')\"",
            # the racing game session: refused
            'curl -s "http://localhost:8000/game.js" | findstr /C:"__kimiGame" /C:"drawClouds"',
        ],
    )


def test_a_real_stream_or_network_path_is_still_refused(tmp_path):
    def check(command):
        (tmp_path / "sub").mkdir(exist_ok=True)
        (tmp_path / "sub" / "notes.txt").write_text("x", encoding="utf-8")
        (tmp_path / "sub" / "True").write_text("x", encoding="utf-8")
        assert shell.command_escape_reason(str(tmp_path), command), command

    each_case(
        check,
        "command",
        # Streams are Windows only: elsewhere a colon is an ordinary character in a name, and
        # the gate lets it through on purpose (shell._alias_or_resolved_reason).
        (
            [
                f"type sub{B}notes.txt:hidden",
                f"type sub{B}True:{B}n",  # a name that exists keeps its refusal
                f"type sub{B}notes.txt:hidden:$DATA",
            ]
            if os.name == "nt"
            else []
        )
        + [
            f'type sub{B}notes.txt:":$DATA"',  # quotes join a lone colon to a stream type
            f"dir {B}{B}server{B}share",
            f"type {B}{B}s{B}share{B}x.txt",  # a host named s is still a host
            f"type {B}{B}?{B}C:{B}Windows{B}win.ini",
        ],
    )
