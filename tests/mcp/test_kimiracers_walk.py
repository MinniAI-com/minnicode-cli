"""What a live session building a racing game showed about the workflow: a game's track
looked wrong, and the model made ten edits to colour values and said "should now be much more
visible" without one look at the window. The cause, a rectangle drawn over the road, was plain
in a picture. Also: the bare word "issue" loaded GitHub's tool list, and each new turn stubbed
the files of the turn before in a small conversation."""

# The session's tests are split by what each one protects; the rest:
#  tests/custom/test_kimiracers_walk.py, tests/engine/test_kimiracers_walk.py,
#  tests/memory/test_kimiracers_walk.py, tests/tools/test_kimiracers_walk.py

import pytest

from minni_code.engine import agent, attachments
from minni_code.mcp import github
from minni_code.memory import loader as memory_loader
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


def test_the_bare_word_issue_does_not_load_githubs_tools():
    def check(said, loads):
        hit = memory_loader._word_hit(tuple(github.ENTRY["triggers"]), said)
        assert hit is loads, said

    each_case(
        check,
        "said, loads",
        [
            ("Theres a big issue, the track is blue and not coloured", False),
            ("the actions a player can take", False),
            ("open an issue for this bug", True),
            ("look at the github issues", True),
            ("make a pull request", True),
            ("check the GitHub Actions run", True),
        ],
    )
