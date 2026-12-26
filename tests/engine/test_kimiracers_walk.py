"""What a KimiRacers session showed about the workflow: a game's track
looked wrong, and the model made ten edits to colour values and said "should now be much more
visible" without one look at the window. The cause, a rectangle drawn over the road, was plain
in a picture. Also: the bare word "issue" loaded GitHub's tool list, and each new turn stubbed
the files of the turn before in a small conversation."""

# The KimiRacers walk's tests are split by what each one protects; the rest:
#  tests/mcp/test_kimiracers_walk.py, tests/memory/test_kimiracers_walk.py,
#  tests/tools/test_kimiracers_walk.py

import io
import json
import pathlib

import pytest
from rich.console import Console

from minni_code.core import events
from minni_code.core.config import Config
from minni_code.engine import agent, attachments, session_life
from minni_code.engine.agent import _run_tool_loop
from minni_code.memory import loader as memory_loader
from minni_code.safety import AutoApprove
from minni_code.tools import look as look_tool
from minni_code.tools import shell, todo
from tests import child_env
from tests.cases import each_case

MEMORY_DIR = pathlib.Path(memory_loader.__file__).parent


class Scripted:
    """One entry per model call: a list of (tool, args) for a tool round, a string to end."""

    def __init__(self, script):
        self.script = list(script)
        self.calls = 0

    def turn_stream(self, messages, tools=None, tool_choice="auto", provider=None, **kw):
        self.calls += 1
        step = self.script.pop(0) if self.script else "done"
        usage = {"input_tokens": 10, "output_tokens": 2}
        if isinstance(step, str):
            message = {"role": "assistant", "content": step, "tool_calls": None}
            yield ("done", {"message": message, "finish_reason": "stop", "usage": usage})
            return
        calls = [
            {
                "id": f"c{self.calls}_{j}",
                "type": "function",
                "function": {"name": name, "arguments": json.dumps(args)},
            }
            for j, (name, args) in enumerate(step)
        ]
        message = {"role": "assistant", "content": None, "tool_calls": calls}
        yield ("done", {"message": message, "finish_reason": "tool_calls", "usage": usage})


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


EDIT = [("write_file", {"path": "track.py", "content": "ROAD = (90, 90, 90)\n"})]


LOOK = [("look", {"pid": 4242})]


def _run(tmp_path, script):
    console = Console(file=io.StringIO(), force_terminal=False, width=200)
    client = Scripted(script)
    messages = [{"role": "user", "content": "the track looks blue"}]
    auto = AutoApprove()
    auto.files = True
    seen = []
    unsubscribe = events.subscribe(seen.append)
    try:
        cfg = Config(provider="fake", model=None, root=str(tmp_path))
        usage = {"input_tokens": 0, "output_tokens": 0}
        assert _run_tool_loop(console, cfg, client, auto, messages, usage, stats={}) is True
    finally:
        unsubscribe()
    nudges = [m for m in messages if m["role"] == "user" and "did not look at it" in m["content"]]
    return client, nudges, seen


def test_an_edit_to_an_open_program_with_no_look_is_asked_once_to_look(tmp_path):
    script = [EDIT, "The road should now be visible.", LOOK, "Looked: the road is grey."]

    client, nudges, seen = _run(tmp_path, script)

    assert len(nudges) == 1 and "pid 4242" in nudges[0]["content"]
    assert events.Nudged("look") in seen and client.calls == 4


def test_a_look_after_the_last_edit_needs_no_nudge(tmp_path):
    client, nudges, _ = _run(tmp_path, [EDIT, LOOK, "Looked: the road is grey."])
    assert nudges == [] and client.calls == 3


def test_a_look_before_the_last_edit_does_not_count(tmp_path):
    _, nudges, _ = _run(tmp_path, [LOOK, EDIT, "Done.", "I did not check how it looks."])
    assert len(nudges) == 1


def test_no_look_nudge_when_it_cannot_help(tmp_path, monkeypatch):
    def check(why, change):
        change(monkeypatch)
        client, nudges, _ = _run(tmp_path, [EDIT, "Done."])
        assert nudges == [] and client.calls == 2, why

    each_case(
        check,
        "why, change",
        [
            ("nothing runs", lambda mp: mp.setattr(shell, "background_processes", lambda: [])),
            ("no window", lambda mp: mp.setattr(look_tool, "has_window", lambda pid: False)),
            (
                "a model that sees no pictures",
                lambda mp: mp.setattr(attachments, "model_sees_images", lambda p, m: False),
            ),
            ("a one-shot run", lambda mp: mp.setattr(shell, "ONE_SHOT", True)),
            ("a child agent", lambda mp: mp.setenv(child_env.CHILD, "1")),
        ],
    )


def _frame_nudges(messages):
    return [m for m in messages if m["role"] == "user" and "draw one frame" in m["content"]]


def _run_no_window(tmp_path, monkeypatch, script):
    monkeypatch.setattr(shell, "background_processes", lambda: [])
    console = Console(file=io.StringIO(), force_terminal=False, width=200)
    client = Scripted(script)
    messages = [{"role": "user", "content": "add a ghost kart"}]
    auto = AutoApprove()
    auto.files = True
    cfg = Config(provider="fake", model=None, root=str(tmp_path))
    usage = {"input_tokens": 0, "output_tokens": 0}
    assert _run_tool_loop(console, cfg, client, auto, messages, usage, stats={}) is True
    return client, _frame_nudges(messages)


def test_a_change_it_says_it_did_not_look_at_is_asked_once_to_look_at_a_frame(
    tmp_path, monkeypatch
):
    """On Haiku: a ghost kart added, a frame drawn off screen and never saved, and
    "How the ghost looks on screen. I did not open a window." No window was open."""
    monkeypatch.setitem(agent.EXECUTORS, "look", lambda root, path: "picture of the file sent")
    script = [
        EDIT,
        "Not verified: how the ghost looks on screen. I did not open a window.",
        [("look", {"path": "frame.png"})],
        "Looked at frame.png: the ghost is a pale red kart.",
    ]

    client, nudges = _run_no_window(tmp_path, monkeypatch, script)

    assert len(nudges) == 1 and "look with path" in nudges[0]["content"]
    assert client.calls == 4


def test_no_frame_nudge_when_the_reply_does_not_say_so_or_it_cannot_help(tmp_path, monkeypatch):
    def check(why, reply, change):
        change(monkeypatch)
        client, nudges = _run_no_window(tmp_path, monkeypatch, [EDIT, reply])
        assert nudges == [] and client.calls == 2, why

    said = "I did not look at it."
    each_case(
        check,
        "why, reply, change",
        [
            ("the reply does not say it", "Done: the road colour is grey.", lambda mp: None),
            ("it could not find a thing", "I did not find the file.", lambda mp: None),
            (
                "a model that sees no pictures",
                said,
                lambda mp: mp.setattr(attachments, "model_sees_images", lambda p, m: False),
            ),
            ("a one-shot run", said, lambda mp: mp.setattr(shell, "ONE_SHOT", True)),
            ("a child agent", said, lambda mp: mp.setenv(child_env.CHILD, "1")),
        ],
    )


def test_a_look_at_a_frame_after_the_edit_needs_no_nudge(tmp_path, monkeypatch):
    monkeypatch.setitem(agent.EXECUTORS, "look", lambda root, path: "picture of the file sent")
    script = [
        EDIT,
        [("look", {"path": "frame.png"})],
        "I did not open a window; the frame is right.",
    ]
    client, nudges = _run_no_window(tmp_path, monkeypatch, script)
    assert nudges == [] and client.calls == 3


def test_a_turn_with_no_edit_is_not_asked_to_look(tmp_path):
    _, nudges, _ = _run(tmp_path, [[("list_dir", {"path": "."})], "Here it is."])
    assert nudges == []


def test_a_small_conversation_keeps_its_files_between_turns():
    assert agent._turn_end_evicts({"context_tokens": 35_000}) is False
    assert agent._turn_end_evicts({"context_tokens": 40_000}) is True
    assert agent._turn_end_evicts({"context_tokens": 0}) is True  # unknown size: as before
    assert agent._turn_end_evicts(None) is True


def _png(path):
    from minni_code.engine import attachments

    rows = [bytes([200, 30, 30] * 4), bytes([30, 30, 200] * 4)]
    path.write_bytes(attachments._png(4, 2, rows))


# --- look at a picture file (round 2 of the development test) --------------------------------


def test_look_takes_a_picture_file_the_program_drew(tmp_path):
    _png(tmp_path / "frame.png")
    look_tool.take_pending()

    out = look_tool.look(str(tmp_path), path="frame.png")

    assert out == "Sent the picture frame.png; it comes in the next message."
    (marker,) = look_tool.take_pending()
    assert marker.startswith("[Attached image: frame.png (minni-image:")
    assert look_tool.sent_note(marker) == "Sent the picture frame.png to the model."


def test_look_refuses_what_is_not_a_picture_or_not_allowed(tmp_path):
    (tmp_path / "notes.txt").write_text("x", encoding="utf-8")
    _png(tmp_path / ".env.png")

    def check(args, why):
        with pytest.raises(look_tool.ToolError) as e:
            look_tool.look(str(tmp_path), **args)
        assert why in str(e.value), args
        assert look_tool.take_pending() == []

    each_case(
        check,
        "args, why",
        [
            ({"path": "notes.txt"}, "not a picture"),
            ({"path": "missing.png"}, "is not a file"),
            ({"path": ".env.png"}, "secrets file"),
            ({}, "needs a pid"),
        ],
    )


def test_the_rules_and_refusals_point_at_look_with_path(tmp_path):
    from minni_code.tools import chrome, fs

    running = (MEMORY_DIR / "OnDemandMemory" / "running.md").read_text("utf-8")
    assert "look with path" in running and "cannot reach from here" in running
    assert "look with this path" in chrome.SCREENSHOT_NOTE
    _png(tmp_path / "shot.png")
    with pytest.raises(fs.ToolError) as e:
        fs.read_file(str(tmp_path), "shot.png")
    assert "look with path shows you a picture" in str(e.value)


# --- small things the runs showed ------------------------------------------------------------


def test_the_status_line_says_how_much_of_the_input_was_cached():
    assert (
        session_life._usage_label(
            {"input_tokens": 19_556_726, "cached_input_tokens": 18_474_208, "output_tokens": 39_200}
        )
        == "Tokens Used: 19.6M in (94% cached) / 39.2k out"
    )
    assert session_life._usage_label({"input_tokens": 12_300, "output_tokens": 800}) == (
        "Tokens Used: 12.3k in / 800 out"
    )
    assert session_life._usage_label({}) == ""
