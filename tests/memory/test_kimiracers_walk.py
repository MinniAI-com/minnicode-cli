"""What a KimiRacers game session showed about the workflow: a game's track looked wrong, and the
model made ten edits to colour values and said "should now be much more visible" without one look at
the window. The cause, a rectangle drawn over the road, was plain in a picture. Also: the bare word
"issue" loaded GitHub's tool list, and each new turn stubbed the files of the turn before in a small
conversation."""

# The session's tests are split by what each one protects; the rest:
#  tests/custom/test_kimiracers_walk.py, tests/engine/test_kimiracers_walk.py,
#  tests/mcp/test_kimiracers_walk.py, tests/tools/test_kimiracers_walk.py

import pathlib

import pytest

from minni_code.engine import agent, attachments
from minni_code.memory import loader as memory_loader
from minni_code.tools import look as look_tool
from minni_code.tools import shell, todo
from tests.cases import each_case

MEMORY_DIR = pathlib.Path(memory_loader.__file__).parent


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


def test_the_rules_say_look_first_and_find_the_cause():
    running = (MEMORY_DIR / "OnDemandMemory" / "running.md").read_text("utf-8")
    assert "look with its pid sends you a picture" in running
    assert "look first" in running and "the whole project" in running
    always = (MEMORY_DIR / "AlwaysOnMemory.md").read_text("utf-8")
    assert "see it fail first" in always and "a guess is not a cause" in always
    assert "look with this pid" in open(shell.__file__, encoding="utf-8").read()


# --- small things the runs showed ------------------------------------------------------------


def test_words_about_how_it_looks_bring_the_look_first_rules():
    # Haiku dev test: a message saying the minimap is an empty black box brought no rule, and
    # the fix was checked by counting pixels, never by looking.
    def check(said, comes):
        got = memory_loader.for_message(said, set())[1]
        assert ("running.md" in got) is comes, said

    each_case(
        check,
        "said,comes",
        [
            ("The minimap in the bottom right is an empty black box with a few dots", True),
            ("the road looks blue", True),
            ("nothing is drawn on the HUD", True),
            ("the title is the wrong colour", True),
            ("rename this function and run the tests", False),
            ("look at kart.py and tell me how speed works", False),
        ],
    )


def test_the_git_rules_stop_at_the_step_that_was_asked():
    # Haiku dev test: asked to "commit it on a new branch", it also called git_push.
    rules = (MEMORY_DIR / "OnDemandMemory" / "git.md").read_text("utf-8")
    assert "asked to commit, commit and do not push" in rules


def test_the_reminder_names_run_tests_only_when_the_tool_is_offered():
    # Haiku dev test: with no test command there is no run_tests tool, the reminder
    # still said "run run_tests", and the model reported that the tool was missing.

    assert "run_tests" in memory_loader.REMINDERS
    assert "run_tests" not in memory_loader.REMINDERS_NO_TESTS
    assert "run_shell" in memory_loader.REMINDERS_NO_TESTS
    assert all(agent.is_nudge(text) for text in memory_loader.ALL_REMINDERS)
    source = open(agent.__file__, encoding="utf-8").read()
    assert 'REMINDERS if getattr(cfg, "test_command", None) else REMINDERS_NO_TESTS' in source
