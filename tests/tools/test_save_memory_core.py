"""save_memory is always declared: as a one-line entry in load_tools a -p run on Nemotron saved
in only 3 of 12 session-1 runs of the memory bench. Its
description asks for what the next session needs. Who may save is unchanged: a fleet child's
agent without the edit group, a role, tools_off and delegate_task's helper still go without it."""

from types import SimpleNamespace

from minni_code.custom import agents, roles
from minni_code.custom import changes as custom_changes
from minni_code.engine import agent, subagent
from minni_code.safety import child_rules as rules
from minni_code.tools import shell
from minni_code.tools.schemas import CORE_TOOLS, TOOL_SCHEMAS, catalogue
from tests.cases import each_case


def _cfg(tmp_path, provider="nvidia"):
    return SimpleNamespace(provider=provider, test_command="python -m pytest", root=str(tmp_path))


def _declared(cfg):
    return {t["function"]["name"] for t in agent.session_tool_schemas(cfg)}


def _schema():
    return next(t for t in TOOL_SCHEMAS if t["function"]["name"] == "save_memory")


def _case_declared_on(provider, tmp_path):
    assert "save_memory" in _declared(_cfg(tmp_path, provider))


def test_a_normal_session_declares_it_on_every_provider(tmp_path):
    assert "save_memory" in CORE_TOOLS
    assert "save_memory(" not in catalogue(TOOL_SCHEMAS)  # a full schema, not a line
    each_case(
        _case_declared_on,
        "provider",
        ["nvidia", "openrouter", "claude", "local"],
        tmp_path=tmp_path,
    )


def test_a_one_shot_run_declares_it(tmp_path, monkeypatch):
    monkeypatch.setattr(shell, "ONE_SHOT", True)
    assert "save_memory" in _declared(_cfg(tmp_path))


def test_the_declared_list_is_the_same_on_every_call(tmp_path):
    cfg = _cfg(tmp_path, "claude")
    assert agent.session_tool_schemas(cfg) == agent.session_tool_schemas(cfg)


def test_the_description_asks_for_what_the_next_session_needs():
    text = _schema()["function"]["description"]
    assert "where things live that the code does not make obvious" in text
    assert "how to run or test" in text
    assert "gotcha" in text and "preference" in text
    assert "never task progress or secrets" in text
    assert "A used name is updated" in text
    assert "not readable from the code" not in text


def test_delegate_tasks_helper_still_has_no_save_memory():
    assert "save_memory" not in {t["function"]["name"] for t in subagent._schemas()}


def _case_child(groups, expected, tmp_path, monkeypatch):
    monkeypatch.setenv(rules.ENV, "f1")
    monkeypatch.delenv("MINNI_FLEET_ROOM", raising=False)
    monkeypatch.setenv(agents.TOOLS_ENV, groups)
    listed = str(agent.session_tool_schemas(_cfg(tmp_path)))
    assert ("save_memory" in listed) is expected, groups


def test_a_fleet_child_gets_it_only_with_the_edit_group(tmp_path, monkeypatch):
    # A child could call it by name before (it is in the edit group, not refused); now it is
    # declared to the same children, and still to none whose agent leaves edit out.
    assert "save_memory" not in rules.REFUSED_TOOLS
    assert "save_memory" in agents.TOOL_GROUPS["edit"]
    each_case(
        _case_child,
        "groups, expected",
        [("read,edit", True), ("read", False), ("read,tests,shell", False)],
        tmp_path=tmp_path,
        monkeypatch=monkeypatch,
    )


def test_a_role_or_tools_off_still_takes_it_away(tmp_path, monkeypatch):
    monkeypatch.setattr(roles, "leaves_out", lambda cfg, name: name == "save_memory")
    assert "save_memory" not in str(agent.session_tool_schemas(_cfg(tmp_path)))
    monkeypatch.setattr(roles, "leaves_out", lambda cfg, name: False)
    monkeypatch.setattr(custom_changes, "tools_off", lambda cfg: {"save_memory"})
    assert "save_memory" not in str(agent.session_tool_schemas(_cfg(tmp_path)))
