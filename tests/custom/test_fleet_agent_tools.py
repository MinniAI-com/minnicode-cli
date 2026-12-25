"""An agent only narrows a fleet child's tools: the child gets what every fleet child has today,
minus the groups its agent leaves out, never more. The orchestrator sets the groups in the child's
environment."""

import itertools

from minni_code.custom import agents
from minni_code.engine import agent as agent_mod
from minni_code.safety import child_rules as rules
from tests.cases import each_case


class FakeCfg:
    test_command = "pytest"
    provider = "nvidia"
    root = "."


def offered(monkeypatch, groups):
    """Every tool name a child sees, full schema or one line in load_tools."""
    monkeypatch.setenv(rules.ENV, "f1")
    monkeypatch.delenv("MINNI_FLEET_ROOM", raising=False)
    if groups is None:
        monkeypatch.delenv(agents.TOOLS_ENV, raising=False)
    else:
        monkeypatch.setenv(agents.TOOLS_ENV, groups)
    text = str(agent_mod.session_tool_schemas(FakeCfg()))
    every = {t["function"]["name"] for t in agent_mod.TOOL_SCHEMAS}
    return {name for name in every if f"'{name}'" in text or f"{name}(" in text}


def test_every_tool_is_in_a_group_refused_to_children_or_always_on():
    """A new tool must be placed: in a group, or refused to every child, or ALWAYS."""
    grouped = set().union(*agents.TOOL_GROUPS.values())
    for tool in agent_mod.TOOL_SCHEMAS:
        name = tool["function"]["name"]
        assert (
            name in grouped or name in rules.REFUSED_TOOLS or name in agents.ALWAYS
        ), f"{name} is in no tool group (custom/agents.py TOOL_GROUPS)"


def test_no_tool_is_in_two_groups():
    seen = {}
    for group, names in agents.TOOL_GROUPS.items():
        for name in names:
            assert name not in seen, f"{name} is in {seen.get(name)} and {group}"
            seen[name] = group


def test_without_an_agent_a_child_has_what_it_has_today(monkeypatch):
    today = offered(monkeypatch, None)
    assert {"write_file", "run_shell", "run_tests", "fetch_url"} <= today


def _case_test_an_agent_never_gives_more_tools_than_today(monkeypatch, groups):
    today = offered(monkeypatch, None)
    narrowed = offered(monkeypatch, groups)
    assert narrowed <= today
    wanted = {"read"} | set(filter(None, groups.split(",")))
    for group, names in agents.TOOL_GROUPS.items():
        if group not in wanted:
            assert not (names & narrowed), f"{group} leaked with {groups!r}"


def test_an_agent_never_gives_more_tools_than_today(monkeypatch):
    each_case(
        _case_test_an_agent_never_gives_more_tools_than_today,
        "groups",
        [
            ",".join(c)
            for n in range(len(agents.GROUP_ORDER) + 1)
            for c in itertools.combinations(agents.GROUP_ORDER, n)
        ],
        monkeypatch=monkeypatch,
    )


def test_a_reviewer_reads_edits_and_tests_but_runs_no_command(monkeypatch):
    names = offered(monkeypatch, "read,edit,tests")
    assert {"read_file", "edit_file", "run_tests"} <= names
    assert not {"run_shell", "fetch_url", "web_search"} & names


def test_a_tool_the_role_lacks_is_refused_even_when_called_by_name(monkeypatch):
    monkeypatch.setenv(rules.ENV, "f1")
    monkeypatch.setenv(agents.TOOLS_ENV, "read")
    why = rules.refused("write_file", {"path": "x", "content": "y"})
    assert why and "your role" in why
    assert rules.refused("run_shell", {"command": "echo hi"})
    assert rules.refused("read_file", {"path": "x"}) is None
    assert rules.refused("update_todos", {}) is None


def test_a_tester_calling_run_shell_is_pointed_at_run_tests(monkeypatch):
    # A tester that called run_shell for the tests three times was stopped.
    monkeypatch.setenv(rules.ENV, "f1")
    monkeypatch.setenv(agents.TOOLS_ENV, "read,edit,tests")
    why = rules.refused("run_shell", {"command": "python -m unittest"})
    assert why and rules.USE_RUN_TESTS in why
    monkeypatch.setenv(agents.TOOLS_ENV, "read")  # no tests group: no pointer to a tool it lacks
    assert rules.USE_RUN_TESTS not in rules.refused("run_shell", {"command": "x"})


def test_a_garbled_value_leaves_only_reading(monkeypatch):
    names = offered(monkeypatch, "everything,root")
    assert names & agents.TOOL_GROUPS["read"]
    assert not names & (agents.TOOL_GROUPS["edit"] | agents.TOOL_GROUPS["shell"])


def test_refused_tools_stay_refused_whatever_the_agent_says(monkeypatch):
    names = offered(monkeypatch, ",".join(agents.GROUP_ORDER))
    assert not names & rules.REFUSED_TOOLS


def test_a_session_outside_a_fleet_is_not_narrowed_by_the_variable(monkeypatch):
    monkeypatch.delenv(rules.ENV, raising=False)
    monkeypatch.setenv(agents.TOOLS_ENV, "read")
    full = str(agent_mod.session_tool_schemas(FakeCfg()))
    assert "write_file" in full and "run_shell" in full


# -- single tools: an agent may select specific tools ----------------


def test_every_grouped_tool_has_words_for_the_agents_tab():
    grouped = set().union(*agents.TOOL_GROUPS.values())
    assert set(agents.TOOL_WORDS) == grouped


def test_a_single_tool_gives_that_tool_and_nothing_else_of_its_group(monkeypatch):
    names = offered(monkeypatch, "read,edit_file,run_tests")
    assert {"read_file", "edit_file", "run_tests"} <= names
    assert not {"write_file", "delete_file", "run_shell", "fetch_url"} & names
    monkeypatch.setenv(rules.ENV, "f1")
    monkeypatch.setenv(agents.TOOLS_ENV, "read,edit_file")
    why = rules.refused("delete_file", {"path": "x"})
    assert why and "your role" in why


def test_single_tools_never_give_more_than_today(monkeypatch):
    today = offered(monkeypatch, None)
    narrowed = offered(monkeypatch, ",".join(agents.TOOL_WORDS))
    assert narrowed <= today and not narrowed & rules.REFUSED_TOOLS


def test_tools_are_kept_in_one_form():
    every_edit = list(agents.group_tools("edit"))
    assert agents.normal_tools(every_edit) == ("read", "edit")
    assert agents.normal_tools(["run_shell", "edit_file", "write_file"]) == (
        "read",
        "write_file",
        "edit_file",
        "run_shell",
    )
    assert agents.normal_tools(["web", "nope"]) == ("read", "web")


def test_an_agent_file_may_name_single_tools_and_refuses_unknown_ones():
    base = {"name": "fixer", "instructions": "Fix it."}
    assert agents.problems({**base, "tools": ["read", "edit_file", "run_tests"]}) == []
    found = agents.problems({**base, "tools": ["rm_rf"]})
    assert found and "no tool or tool group 'rm_rf'" in found[0]
    agent = agents.parse({**base, "tools": ["edit_file", "edit"]})
    assert agent.tools == ("read", "edit")
