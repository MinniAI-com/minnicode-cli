"""Saved agents: built-ins never written or deleted, the user's own in MinniCode's home, and a bad
file never stops the others."""

import json

import pytest

from minni_code.core import config
from minni_code.custom import agents, library
from tests.cases import each_case

BUILTINS = {
    "builder",
    "reviewer",
    "tester",
    "security-reviewer",
    "docs-writer",
    "code-reader",
    "researcher",
    "architect",
    "debugger",
    "refactorer",
    "challenger",
}


def mine(**extra):
    raw = {
        "name": "data-checker",
        "title": "Data checker",
        "about": "Checks the numbers.",
        "instructions": "Check every number twice.",
        "tools": ["read", "tests"],
    }
    raw.update(extra)
    return raw


def test_every_built_in_agent_loads():
    listed = agents.KIND.load_all()
    assert {x.name for x in listed if x.builtin} == BUILTINS
    assert all(x.item is not None and not x.problems for x in listed if x.builtin)
    assert agents.find("builder").tools is None  # the general agent's tools, as today
    assert agents.find("reviewer").tools == ("read", "edit", "tests")
    assert agents.find("code-reader").tools == ("read",)  # changes nothing
    assert agents.find("researcher").tools == ("read", "web")
    assert agents.find("debugger").tools == ("read", "edit", "tests", "shell")


def test_the_users_agent_saves_in_minnicodes_home_and_reads_back():
    saved = agents.save_raw(mine())
    assert (config.user_home_dir() / "agents" / "data-checker.json").is_file()
    assert agents.find("data-checker") == saved
    assert saved.tools == ("read", "tests") and not saved.builtin


def _case_test_a_bad_agent_is_refused_with_its_reason(change, said):
    with pytest.raises(library.LibraryError) as refused:
        agents.save_raw(mine(**change))
    assert said in str(refused.value)
    assert not (config.user_home_dir() / "agents" / "data-checker.json").exists()


def test_a_bad_agent_is_refused_with_its_reason():
    each_case(
        _case_test_a_bad_agent_is_refused_with_its_reason,
        "change, said",
        [
            ({"tools": ["read", "root"]}, "no tool or tool group 'root'"),
            ({"tools": ["edit", "edit"]}, "names a tool or group twice"),
            ({"mcp": ["crm"]}, "each MCP server is"),
            ({"mcp": [{"server": "crm"}]}, "you have no MCP server named crm"),
            ({"model": "x"}, "no model of its own yet"),
            ({"instructions": "x" * 2001}, "2000"),
            ({"instructions": ""}, "instructions"),
            ({"name": "Bad Name"}, "lowercase letters"),
            ({"name": "con"}, "Windows keeps"),
            ({"skills": ["nope"]}, "no skill named nope"),
            ({"skills": ["a", "b", "c", "d"]}, "at most 3 skills"),
            ({"colour": "red"}, "has no 'colour'"),
        ],
    )


def test_a_built_in_is_never_written_or_deleted():
    with pytest.raises(library.LibraryError, match="built-in agent"):
        agents.save_raw(mine(name="reviewer"), overwrite=True)
    with pytest.raises(library.LibraryError, match="built-in agent"):
        agents.delete("reviewer")
    assert agents.find("reviewer").builtin


def test_a_save_never_writes_over_another_by_accident():
    agents.save_raw(mine())
    with pytest.raises(library.LibraryError, match="already have an agent"):
        agents.save_raw(mine(about="Other"))
    agents.save_raw(mine(about="Other"), overwrite=True)
    assert agents.find("data-checker").about == "Other"


def test_restore_never_writes_over_an_agent_of_that_name():
    agents.save_raw(mine())
    agents.archive("data-checker")
    folder = config.user_home_dir() / "agents"
    (folder / "data-checker.json").write_text(json.dumps(mine(about="New")), encoding="utf-8")
    with pytest.raises(library.LibraryError, match="already have an agent"):
        agents.restore("data-checker")
    assert agents.find("data-checker").about == "New"


def test_a_user_file_named_like_a_built_in_is_refused():
    folder = config.user_home_dir() / "agents"
    folder.mkdir(parents=True)
    (folder / "reviewer.json").write_text(json.dumps(mine(name="reviewer")), encoding="utf-8")
    listed = [x for x in agents.KIND.load_all() if x.name == "reviewer"]
    assert listed[0].builtin and "built-in" in listed[1].problems[0]
    assert agents.find("reviewer").builtin


def test_a_broken_file_is_listed_with_its_reason_and_never_stops_the_others():
    folder = config.user_home_dir() / "agents"
    folder.mkdir(parents=True)
    (folder / "broken.json").write_text("{", encoding="utf-8")
    listed = {x.name: x for x in agents.KIND.load_all()}
    assert "not valid JSON" in listed["broken"].problems[0]
    assert BUILTINS <= {n for n, x in listed.items() if x.item is not None}
    with pytest.raises(library.LibraryError):
        agents.find("broken")


def test_an_agents_check_is_judged_like_a_steps():
    raw = {"name": "mine", "title": "Mine", "instructions": "Do it.", "check": "sometimes"}
    assert any(p.startswith("check: verify must be") for p in agents.problems(raw))
    raw["check"] = {"check": "minnicode check colours"}
    assert any("no check named colours" in p for p in agents.problems(raw))
    raw["check"] = "review"
    assert agents.problems(raw) == []
    assert agents.to_dict(agents.parse(raw))["check"] == "review"
