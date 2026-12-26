"""Haiku on scratch copies of KimiRacers, a small game project. A refactor was done, tested,
committed and reported; then the request asking the model to save what it learned failed
("Claude's reply started repeating itself"), and the whole turn was dropped from the
conversation: the saved session held three messages. In the same session read_file failed three
times on a line number sent as text."""

import io
import json

from rich.console import Console

from minni_code.core.config import Config
from minni_code.engine import agent, attachments, nudges
from minni_code.engine.agent import _parse_call, _run_tool_loop
from minni_code.llm.client import BackendError
from minni_code.safety import AutoApprove
from minni_code.tools import shell, todo
from tests import child_env
from tests.cases import each_case

REPLY = "Moved the HUD into hud.py. I did not look at it."


EDIT = [("write_file", {"path": "hud.py", "content": "X = 1\n"})]


class Scripted:
    """One entry per model call: a list of (tool, args), a string to end, or an error."""

    def __init__(self, script):
        self.script = list(script)
        self.calls = 0

    def turn_stream(self, messages, tools=None, tool_choice="auto", provider=None, **kw):
        self.calls += 1
        step = self.script.pop(0)
        if isinstance(step, Exception):
            raise step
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


def _run(tmp_path, monkeypatch, script):
    todo.clear_todos()
    monkeypatch.setattr(shell, "ONE_SHOT", False)
    monkeypatch.setattr(shell, "background_processes", lambda: [])
    monkeypatch.setattr(attachments, "model_sees_images", lambda provider, model: True)
    out = io.StringIO()
    console = Console(file=out, force_terminal=False, width=200)
    messages = [{"role": "user", "content": "move the HUD into its own file"}]
    auto = AutoApprove()
    auto.files = True
    cfg = Config(provider="fake", model=None, root=str(tmp_path))
    usage = {"input_tokens": 0, "output_tokens": 0}
    ok = _run_tool_loop(console, cfg, Scripted(script), auto, messages, usage, stats={})
    return ok, messages, out.getvalue()


def test_a_failure_of_a_step_after_the_reply_keeps_the_turn(tmp_path, monkeypatch):
    broke = BackendError("Claude's reply started repeating itself")

    ok, messages, shown = _run(tmp_path, monkeypatch, [EDIT, REPLY, broke])

    assert ok is False
    assert messages[0]["content"] == "move the HUD into its own file"
    assert messages[-1] == {"role": "assistant", "content": REPLY, "tool_calls": None}
    assert [m["role"] for m in messages] == ["user", "assistant", "tool", "assistant"]
    assert agent.KEPT_REPLY in shown


def test_work_done_after_the_reply_stays_with_it(tmp_path, monkeypatch):
    monkeypatch.setitem(agent.EXECUTORS, "look", lambda root, path: "picture of the file sent")
    script = [EDIT, REPLY, [("look", {"path": "frame.png"})], BackendError("HTTP 503")]

    ok, messages, _ = _run(tmp_path, monkeypatch, script)

    assert ok is False
    assert [m["role"] for m in messages[:4]] == ["user", "assistant", "tool", "assistant"]
    assert messages[3]["content"] == REPLY
    assert messages[-2]["content"].startswith("picture of the file sent")
    assert messages[-1]["content"].startswith(agent.FAILED_START)


def test_a_failure_before_any_reply_keeps_the_finished_step(tmp_path, monkeypatch):
    ok, messages, shown = _run(tmp_path, monkeypatch, [EDIT, BackendError("HTTP 503")])

    assert ok is False and [m["role"] for m in messages] == ["user", "assistant", "tool"] + [
        "assistant"
    ]
    assert agent.KEPT_REPLY not in shown and agent.KEPT_TURN in shown


def test_a_number_or_a_yes_or_no_sent_as_text_is_made_one():
    def check(name, args, expected):
        got = _parse_call({"function": {"name": name, "arguments": json.dumps(args)}})[2]
        assert got == expected, (name, args)

    each_case(
        check,
        "name, args, expected",
        [
            (
                "read_file",
                {"path": "game.py", "start_line": "634", "end_line": " 672 ", "numbered": "true"},
                {"path": "game.py", "start_line": 634, "end_line": 672, "numbered": True},
            ),
            ("read_file", {"path": "12"}, {"path": "12"}),
            (
                "read_file",
                {"path": "a.py", "start_line": "ten"},
                {"path": "a.py", "start_line": "ten"},
            ),
            (
                "run_shell",
                {"command": "true", "background": "False"},
                {"command": "true", "background": False},
            ),
        ],
    )


def test_the_ways_a_reply_says_it_did_not_look():
    """The refactor's report: "I checked the HUD with one call on a fresh race, not by looking
    at the screen." The frame nudge did not fire on it."""

    def check(text, expected):
        assert bool(nudges._NOT_LOOKED.search(text)) is expected, text

    each_case(
        check,
        "text, expected",
        [
            ("I checked the HUD with one call, not by looking at the screen.", True),
            ("It compiles; I changed it without looking at a frame.", True),
            ("How the ghost looks on screen. I did not open a window.", True),
            ("I did not render or look at the results screen after this change.", True),
            ("I did not push.", False),
            ("I did not commit or push.", False),
            ("Nothing else was changed.", False),
        ],
    )


def test_a_call_closed_once_too_often_runs_and_its_own_name_is_dropped():
    """Three calls of one session ended "}}" or "}]" after a whole object, each with the
    tool's own name among its arguments. All three were refused as invalid JSON."""

    def check(name, raw, expected):
        got = _parse_call({"function": {"name": name, "arguments": raw}})
        assert (got[2], got[3] is None) == (expected, expected is not None), raw

    edit = {"path": "t.py", "old_text": "a", "new_text": "b"}
    each_case(
        check,
        "name, raw, expected",
        [
            ("edit_file", json.dumps({"name": "edit_file", **edit}) + "}", edit),
            ("edit_file", json.dumps(edit) + " } ] ", edit),
            (
                "update_todos",
                json.dumps({"name": "update_todos", "items": []}) + "]",
                {"items": []},
            ),
            # A memory's name is the tool's own argument: kept.
            (
                "save_memory",
                json.dumps({"name": "save_memory", "description": "d", "content": "c"}),
                {"name": "save_memory", "description": "d", "content": "c"},
            ),
            # Anything else after the object, or a broken object, is still refused.
            ("edit_file", json.dumps(edit) + ' {"path": "u.py"}', None),
            ("edit_file", json.dumps(edit) + "} and more", None),
            ("edit_file", '{"path": "t.py", "old_text": "a', None),
        ],
    )


def _unverified(messages):
    return [m for m in messages if m["role"] == "user" and "headed Not verified" in m["content"]]


# ---- round 5, Nemotron 3 Ultra: whole files, no "not verified" list, tests file by file ----


def test_a_report_that_names_nothing_unverified_is_asked_once(tmp_path, monkeypatch):
    """Nemotron's reports said what it did and "All 24 tests pass", never what it had not
    checked; it had drawn a warning on the screen and never run the drawing code."""
    script = [EDIT, "Done. All 24 tests pass.", "Not verified: how the warning draws."]

    ok, messages, shown = _run(tmp_path, monkeypatch, script)

    assert ok is True and len(_unverified(messages)) == 1
    # The question names what MinniCode saw, so "nothing" has to be said against it.
    assert "you changed hud.py. Since your last change you ran: nothing." in (
        _unverified(messages)[0]["content"]
    )
    assert messages[-1]["content"] == "Not verified: how the warning draws."
    assert "asking the model what it did not verify" in shown


def test_no_such_question_when_the_report_says_it_or_nothing_changed(tmp_path, monkeypatch):
    def check(why, script, change):
        change(monkeypatch)
        ok, messages, _ = _run(tmp_path, monkeypatch, script)
        assert ok is True and _unverified(messages) == [], why

    read = [[("list_dir", {"path": "."})], "Here it is."]
    each_case(
        check,
        "why, script, change",
        [
            ("it says so", [EDIT, "Done. I did not run the game itself."], lambda mp: None),
            ("it says so in other words", [EDIT, "Done. The HUD is untested."], lambda mp: None),
            ("nothing changed", read, lambda mp: None),
            ("a child agent", [EDIT, "Done."], lambda mp: mp.setenv(child_env.CHILD, "1")),
        ],
    )


def test_a_second_test_file_run_alone_is_told_to_run_the_suite_once():
    """Nemotron ran pytest four times in one turn, one test file each, each with -v. Running
    the one file being worked on again and again is not that, and gets no hint."""

    def run(stats, command):
        return agent._one_file_test_run(stats, "run_shell", {"command": command})

    lap = "cd KimiRacers && python -m pytest test_lap.py -v"
    results = "cd KimiRacers && python -m pytest test_results.py -v"
    stats = {}
    assert run(stats, lap) is False
    assert run(stats, lap) is False  # the same file again: working on it
    assert run(stats, results) is True  # a second file on its own: a sweep
    assert run(stats, "cd KimiRacers && python -m pytest test_split_screen.py") is False  # once
    for other in ("python -m pytest -q", "cd KimiRacers && python -m pytest -v", "python c.py"):
        assert run({"one_test_files": ["test_lap.py"]}, other) is False, other
    assert agent._one_file_test_run({}, "run_tests", {"command": lap}) is False


def test_the_question_names_the_files_changed_and_the_runs_since_the_last_change():
    """Asked in general words, Nemotron wrote "Not verified: nothing" after changing the colour
    of drawn text that no test and no run touched."""
    stats = {}
    agent._note_work(stats, "run_shell", {"command": "python   -m pytest -q"})
    agent._note_work(stats, "edit_file", {"path": "hud.py"})
    agent._note_work(stats, "multi_edit", {"edits": [{"path": "kart.py"}, {"path": "hud.py"}]})
    agent._note_work(stats, "run_shell", {"command": "cd KimiRacers && python -m pytest -v"})
    agent._note_work(stats, "run_tests", {})
    agent._note_work(stats, "read_file", {"path": "game.py"})

    asked = agent._unverified_question(stats)

    assert "you changed hud.py, kart.py." in asked
    assert "you ran: cd KimiRacers && python -m pytest -v; the tests (run_tests)." in asked
    assert "pytest -q" not in asked  # before the last change: it proves nothing about it
    # A look is a check as well (the hand-off's live run: two looks, then all "not verified").
    agent._note_work(stats, "look", {"path": "frame.png"})
    agent._note_work(stats, "look", {"pid": 4242})
    assert "look at frame.png; look at the window of pid 4242." in agent._unverified_question(stats)


def test_a_reply_that_lists_work_still_open_is_told_to_carry_on():
    """Haiku said "Still open: the grid frame, the new tests, the suite run, and the
    commit", then the turn ended."""
    lines = ["The title frame looks right, and I deleted the picture."]
    still = {
        "content": chr(10).join(lines + ["Still open: the grid frame, the tests, the commit."])
    }
    assert agent._open_work_due(still)
    listed = {"content": chr(10).join(["Done", "- the bot tests", "Not done", "- lap length"])}
    assert not agent._open_work_due(listed)  # a heading with no colon: a report's own section
    assert agent._open_work_due({"content": "**Not done yet:** the AI and the commit."})
    asks = {"content": "Not done: the pause key." + chr(10) + "Which do you want, A or B?"}
    assert not agent._open_work_due(asks)
    assert not agent._open_work_due({"content": "All five are done and committed as abc1234."})
    assert not agent._open_work_due({"content": None})


def test_open_work_is_sent_back_twice_and_then_the_turn_ends(tmp_path, monkeypatch):
    still_open = "The title frame looks right.\nStill open: the grid frame, the tests."
    ok, messages, _ = _run(tmp_path, monkeypatch, [still_open] * 3)
    assert ok is True
    asked = [m for m in messages if m["role"] == "user" and m["content"] == agent.OPEN_WORK_NUDGE]
    assert len(asked) == 2 and messages[-1]["content"] == still_open
