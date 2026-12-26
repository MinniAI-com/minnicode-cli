"""Whether this process is a child agent (core/child_agent.py) is read from what the program that
started it put in the environment, under any name: the children of an older or a newer program
are held to the same rules (safety/child_rules.py)."""

import pytest

from minni_code.core import child_agent
from minni_code.custom import agents, plugins
from minni_code.memory import notes_trust
from minni_code.safety import child_rules as rules
from tests.cases import each_case


@pytest.fixture(autouse=True)
def no_child(monkeypatch):
    assert child_agent.run_id() == "" and not child_agent.is_child()


def _under_a_name(monkeypatch, name):
    monkeypatch.setenv(f"MINNI_{name}_CHILD", "run-1")
    monkeypatch.setenv(f"MINNI_{name}_OUTSIDE", "1")
    monkeypatch.setenv("MINNI_OTHER_TOOLS", "all")  # another name's part is not this child's
    assert child_agent.is_child() and rules.is_child() and child_agent.run_id() == "run-1"
    assert rules.received_data() and child_agent.told("OUTSIDE") == "1"
    assert child_agent.told("TOOLS") is None
    # The rules hold: no push, no commit tool, no MCP server started by the model.
    assert rules.refused("run_shell", {"command": "git push"})
    assert rules.refused("git_commit", {"message": "x"})
    assert rules.refused("mcp_start", {"name": "x"})


def test_a_child_is_held_to_the_rules_under_any_name(monkeypatch):
    each_case(
        _under_a_name,
        "name",
        ["AGENT", "PLAN", "ANYNAME"],
        monkeypatch=monkeypatch,
    )


MCP = '{"task": "t", "servers": []}'


def _second_name(monkeypatch, name, says, tools, outside, granted):
    """Set for every program on the computer, a variable of another name came first in the alphabet
    and took the place of the one the child was started with: its limits were gone."""
    first = {"CHILD": "run-1", "TOOLS": "read,edit", "MCP": MCP, "NOTES": '{"MINNI.md": "a"}'}
    for part, said in first.items():
        monkeypatch.setenv(f"MINNI_MMM_{part}", said)
    monkeypatch.setenv(f"MINNI_{name}_CHILD", "x")
    for part, said in says.items():
        monkeypatch.setenv(f"MINNI_{name}_{part}", said)
    assert rules.is_child() and agents.allowed_tools() == agents.expand(tools)
    assert agents.leaves_out("run_shell") and rules.received_data() == outside
    assert (child_agent.told("MCP") == MCP) == granted
    assert (notes_trust._from_session()["yes"] != {}) == granted
    assert plugins.grant_here().pinned == ()


def test_the_strictest_of_two_names_counts(monkeypatch):
    says = [
        ({}, ["read", "edit"], False, False),  # says nothing: opens nothing
        ({"OUTSIDE": "1"}, ["read", "edit"], True, False),
        ({"TOOLS": "read,edit,shell"}, ["read", "edit"], False, False),
        ({"TOOLS": "edit"}, ["edit"], False, False),
        ({"TOOLS": "shell"}, [], False, False),
        ({"MCP": MCP, "NOTES": '{"MINNI.md": "a"}'}, ["read", "edit"], False, True),
        ({"MCP": "{}", "NOTES": '{"MINNI.md": "b"}'}, ["read", "edit"], False, False),
    ]
    each_case(
        _second_name,
        "name, says, tools, outside, granted",
        [(name, *row) for name in ("AAA", "ZZZ") for row in says],
        monkeypatch=monkeypatch,
    )


def _no_child(monkeypatch, name, value):
    monkeypatch.setenv(name, value)
    assert not child_agent.is_child()
    assert not rules.received_data() and child_agent.told("OUTSIDE") is None


def test_only_a_run_id_in_that_variable_makes_a_child(monkeypatch):
    each_case(
        _no_child,
        "name, value",
        [
            ("MINNI_AGENT_CHILD", ""),
            ("MINNI_AGENT_OUTSIDE", "1"),  # a part alone
            ("MINNI_RUN_PARENT", "p1"),  # a /spawn run has rules of its own
            ("MINNICODE_CHILD", "1"),
        ],
        monkeypatch=monkeypatch,
    )
