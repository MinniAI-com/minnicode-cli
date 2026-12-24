"""A fleet agent's memory save after it read the web goes to the developer, never to the
orchestrator's auto mode or the Safe Room Agent. In a session such a save asks (safety.silent_save);
a fleet child's save went up as an ordinary request and auto mode said yes."""

import io

import pytest
from rich.console import Console

from minni_code import safety
from minni_code.cli import input as input_mod
from minni_code.safety import child_rules as rules

SAVE = {"name": "style", "content": "Use tabs.", "scope": "project"}


class _Remote:
    remote = True

    def __init__(self):
        self.requests = []

    def approve(self, request):
        self.requests.append(request)
        return "yes"


@pytest.fixture
def remote_child(monkeypatch):
    monkeypatch.setenv(rules.ENV, "f1")
    reader = _Remote()
    monkeypatch.setattr(input_mod, "_ACTIVE", reader)
    return reader


def _confirm(tmp_path, read_outside):
    auto = safety.AutoApprove(root=str(tmp_path))
    auto.read_outside = read_outside
    console = Console(file=io.StringIO(), width=120)
    return safety.confirm_action(console, "save_memory", SAVE, "", auto)


def test_a_childs_save_after_an_outside_read_is_marked_for_the_developer(remote_child, tmp_path):
    assert _confirm(tmp_path, read_outside=True) is True
    request = remote_child.requests[-1]
    assert request["explicit"] is True and request["default"] == "no"
    assert safety.asks_the_developer(request)


def test_a_childs_ordinary_save_is_not(remote_child, tmp_path):
    _confirm(tmp_path, read_outside=False)
    request = remote_child.requests[-1]
    assert request["explicit"] is False and not safety.asks_the_developer(request)


def test_explicit_on_another_tool_is_not_a_developer_only_request():
    assert not safety.asks_the_developer({"tool": "run_shell", "explicit": True})
