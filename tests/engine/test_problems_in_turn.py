# ruff: noqa: F811
"""Before a turn that changed files ends, the editor's errors in them get one fix-up round."""

import pytest

from minni_code.engine import agent

ERROR = {"path": "a.txt", "line": 2, "severity": "error", "message": "bad value"}
WARNING = {"path": "a.txt", "line": 3, "severity": "warning", "message": "unused"}


@pytest.fixture(autouse=True)
def _no_not_verified_question(monkeypatch):
    """These tests script every model reply of a turn; the "not verified" question
    (tests/engine/test_kimiracers_loop.py) would take one more."""
    from minni_code.engine import agent as _agent

    monkeypatch.setattr(_agent, "_unverified_due", lambda stats, reply: False)


@pytest.fixture(autouse=True)
def _no_check_left_over():
    agent.PROBLEMS_CHECK = None
    yield
    agent.PROBLEMS_CHECK = None


def test_errors_make_one_message_and_warnings_alone_none():
    agent.PROBLEMS_CHECK = lambda paths: [ERROR, WARNING]
    text = agent._editor_errors(["a.txt"])
    assert text.startswith("[" + agent.PROBLEMS_NUDGE)
    assert "a.txt:2 error: bad value" in text and "unused" not in text
    agent.PROBLEMS_CHECK = lambda paths: [WARNING]
    assert agent._editor_errors(["a.txt"]) == ""


def test_an_editor_that_fails_or_does_not_answer_changes_nothing():
    def broken(paths):
        raise RuntimeError("gone")

    agent.PROBLEMS_CHECK = broken
    assert agent._editor_errors(["a.txt"]) == ""
    agent.PROBLEMS_CHECK = lambda paths: None
    assert agent._editor_errors(["a.txt"]) == ""
