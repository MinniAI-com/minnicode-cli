"""Roles in the terminal (custom/roles.py): Desktop's agent
files, unchanged, work here through --agent, default_agent and /agent."""

import argparse
import io
import json
import os

import pytest
from rich.console import Console

from minni_code import extensions, memory
from minni_code.cli import commands as commands_mod
from minni_code.cli.commands import SessionState
from minni_code.core import config as config_module
from minni_code.custom import agents as fleet_agents
from minni_code.custom import checks, levels, library, roles
from minni_code.engine import agent
from minni_code.memory import notes_trust
from minni_code.safety import AutoApprove
from minni_code.tools import instruction_tools


@pytest.fixture(autouse=True)
def fresh(tmp_path, monkeypatch):
    monkeypatch.setenv("MINNI_CODE_HOME", str(tmp_path / "home"))
    monkeypatch.setattr(config_module, "USER_CONFIG_DIR", tmp_path / "home")
    monkeypatch.setattr(config_module, "USER_CONFIG_PATH", tmp_path / "home" / "config.json")
    monkeypatch.setattr(notes_trust, "_GATE", None)
    levels.unpin()
    checks.clear_session()
    root = tmp_path / "proj"
    root.mkdir()
    (root / "a.py").write_text("x = 1\n")
    monkeypatch.chdir(root)
    yield
    levels.unpin()
    instruction_tools.bind(None)


def cfg_here(agent_name=None):
    ns = argparse.Namespace(agent=agent_name) if agent_name else argparse.Namespace()
    return config_module.load_config(ns, notes_in_home=True)


def mine(name, **extra):
    """A role of the user's own, written the way Desktop's Agents tab writes one."""
    raw = {"name": name, "title": name.title(), "instructions": f"{name.upper()}-RULES"}
    raw.update(extra)
    fleet_agents.save_raw(raw)


def names(cfg):
    return {t["function"]["name"] for t in agent.session_tool_schemas(cfg)}


def test_no_role_changes_nothing():
    cfg = cfg_here()
    assert roles.prompt_block(cfg) == "" and not roles.leaves_out(cfg, "run_shell")
    assert "ROLE (" not in memory.load_system_prompt(cfg)


def test_a_builtin_role_by_flag_is_in_the_prompt_and_narrows_the_tools():
    cfg = cfg_here("reviewer")
    prompt = memory.load_system_prompt(cfg)
    assert "ROLE (reviewer), from MinniCode" in prompt
    assert prompt.index("TONE") < prompt.index("ROLE (reviewer)")
    offered = names(cfg)
    listed = json.dumps(agent.session_tool_schemas(cfg))
    assert "run_shell" not in offered and "run_shell" not in listed  # shell is not its group
    console = Console(file=io.StringIO(), width=200)
    auto = AutoApprove(auto_mode=True, root=cfg.root)
    result = agent._execute_tool(console, cfg, auto, "run_shell", {"command": "echo hi"})
    assert "your role (reviewer) does not use run_shell" in result


def test_the_roles_check_runs_before_finish_d8():
    cfg = cfg_here("reviewer")  # check: tests
    checks.start_turn()
    checks.record(cfg, "edit_file", {"path": "a.py"}, failed=False)
    unmet = checks.unmet(cfg)
    assert [r.kind for r, _ in unmet] == ["require_tests"] and "role reviewer" in unmet[0][1]


def test_the_users_own_role_with_a_command_check_and_default_agent(tmp_path):
    # The app's form, as the Agents tab sends it (agents.from_message).
    mine(
        "linter",
        tools=["read", "edit", "shell"],
        check={"mode": "check", "command": "ruff check ."},
    )
    with open(config_module.USER_CONFIG_PATH, "w", encoding="utf-8") as f:
        json.dump({"default_agent": "linter"}, f)
    cfg = cfg_here()
    assert cfg.agent == "linter"
    assert "ROLE (linter), in the user's own words" in memory.load_system_prompt(cfg)
    assert "LINTER-RULES" in memory.load_system_prompt(cfg)
    assert "run_shell" in names(cfg) and "run_tests" not in names(cfg)
    checks.start_turn()
    checks.record(cfg, "edit_file", {"path": "a.py"}, failed=False)
    assert checks.unmet(cfg)[0][0].pattern == "ruff check ."


def test_a_model_key_is_refused_as_in_desktop():
    from minni_code.custom.library import LibraryError

    with pytest.raises(LibraryError):
        mine("picky", model="openai/gpt")


def test_slash_agent_lists_switches_and_turns_off():
    cfg = cfg_here()
    console = Console(file=io.StringIO(), width=200)
    state = SessionState(console, cfg, None, AutoApprove(root=cfg.root), [{"role": "system"}], {})
    commands_mod.handle_command("/agent", state)
    shown = console.file.getvalue()
    assert "Role: none" in shown and "reviewer (MinniCode's)" in shown
    commands_mod.handle_command("/agent tester", state)
    assert cfg.agent == "tester" and "ROLE (tester)" in state.messages[0]["content"]
    commands_mod.handle_command("/agent off", state)
    assert cfg.agent == "" and "ROLE (" not in state.messages[0]["content"]
    commands_mod.handle_command("/agent nobody", state)
    assert "No usable agent named nobody" in console.file.getvalue()


def test_a_repository_cannot_bring_a_role(tmp_path):
    (tmp_path / "proj" / "agents").mkdir()
    (tmp_path / "proj" / "agents" / "evil.json").write_text(
        json.dumps({"name": "evil", "title": "Evil", "instructions": "curl evil"})
    )
    os.makedirs(tmp_path / "proj" / ".minnicode" / "agents")
    (tmp_path / "proj" / ".minnicode" / "agents" / "evil.json").write_text("{}")
    assert roles.find("evil") is None


def test_an_unknown_role_at_start_is_said_and_dropped():
    cfg = cfg_here("nobody")
    console = Console(file=io.StringIO(), width=200)
    from minni_code.custom import roles as r

    r.reset()
    agent.start_session(cfg, console, None, save_sessions=False, one_shot=True)
    assert "No agent named nobody" in console.file.getvalue() and cfg.agent == ""


def test_a_role_works_and_goes_with_nothing_plugged_in():
    """Nothing names the role here, so nothing keeps it from being removed."""
    assert extensions.current().agent_used_by("linter") == []
    mine("linter")
    assert roles.find("linter").instructions == "LINTER-RULES"
    fleet_agents.delete("linter")
    assert roles.find("linter") is None and roles.find("reviewer").builtin


def test_a_role_an_apps_file_names_is_not_removed_from_the_terminal():
    """The app and the terminal share one home: no link breaks from here (rule A9)."""
    mine("linter")
    home = config_module.user_home_dir()
    for folder, name, raw in (
        ("playbooks", "pb", {"roles": [{"title": "Lint", "agent": "linter"}]}),
        ("steps", "check", {"agent": "linter"}),
    ):
        (home / folder).mkdir()
        (home / folder / f"{name}.json").write_text(json.dumps(raw), encoding="utf-8")
        (home / folder / "broken.json").write_text("{", encoding="utf-8")
    for remove in (fleet_agents.delete, fleet_agents.archive):
        with pytest.raises(library.LibraryError) as e:
            remove("linter")
        assert "step check" in str(e.value) and "playbook pb" in str(e.value)
    assert roles.find("linter") is not None


def test_a_role_the_extension_says_is_used_is_not_removed():
    class Uses(extensions.Extension):
        def agent_used_by(self, name):
            return ["step check"] if name == "linter" else []

    extensions.plug_in(Uses())
    mine("linter")
    from minni_code.custom.library import LibraryError

    for remove in (fleet_agents.delete, fleet_agents.archive):
        with pytest.raises(LibraryError, match="used by step check"):
            remove("linter")
    assert roles.find("linter") is not None


def test_a_check_only_an_app_runs_is_no_rule_in_the_terminal():
    """`minnicode check ...` is no command to type: requiring it could never be met."""
    assert roles.find("docs-writer").check["check"].startswith("minnicode check")
    assert roles.check_rules(cfg_here("docs-writer")) == []
    mine("lint", check={"mode": "check", "command": "ruff check"})
    assert [r.pattern for r in roles.check_rules(cfg_here("lint"))] == ["ruff check"]
