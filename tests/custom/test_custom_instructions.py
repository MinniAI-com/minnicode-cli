"""Standing instructions (custom/instructions.py): kept in the
interface's feedback shape, followed every turn or delivered by their words, saved by the model
through save_instruction, which follows customize's rule (tests/custom/test_custom_agentic.py)."""

import argparse
import io
import os

import pytest
from rich.console import Console

from minni_code import memory, safety
from minni_code.cli import commands as commands_mod
from minni_code.cli.commands import SessionState
from minni_code.core import config as config_module
from minni_code.custom import instructions, levels
from minni_code.engine import agent
from minni_code.memory import notes_trust
from minni_code.safety import AutoApprove
from minni_code.safety import child_rules as fleet_rules
from minni_code.tools import instruction_tools
from minni_code.tools.schemas import TOOL_SCHEMAS


@pytest.fixture(autouse=True)
def fresh(tmp_path, monkeypatch):
    monkeypatch.setenv("MINNI_CODE_HOME", str(tmp_path / "home"))
    monkeypatch.setattr(config_module, "USER_CONFIG_DIR", tmp_path / "home")
    monkeypatch.setattr(config_module, "USER_CONFIG_PATH", tmp_path / "home" / "config.json")
    monkeypatch.setattr(notes_trust, "_GATE", None)
    levels.unpin()
    root = tmp_path / "proj"
    root.mkdir()
    monkeypatch.chdir(root)
    yield
    levels.unpin()
    instruction_tools.bind(None)


def cfg_here():
    cfg = config_module.load_config(argparse.Namespace(), notes_in_home=True)
    instruction_tools.bind(cfg)
    return cfg


def state_of(cfg):
    system = {"role": "system", "content": memory.load_system_prompt(cfg)}
    console = Console(file=io.StringIO(), width=200)
    return SessionState(console, cfg, None, AutoApprove(root=cfg.root), [system], {})


def out(state):
    return state.console.file.getvalue()


def test_an_always_instruction_is_in_the_prompt_and_follows_the_shape():
    cfg = cfg_here()
    saved = instructions.save(cfg, "Use tabs, never spaces.", "user", why="house style")
    with open(saved.path, encoding="utf-8") as f:
        text = f.read()
    assert "type: feedback" in text and "**Why:** house style" in text
    prompt = memory.load_system_prompt(cfg)
    assert instructions.HEADER in prompt and "- [everywhere] Use tabs, never spaces." in prompt
    assert prompt.index("TONE") < prompt.index(instructions.HEADER)


def test_project_level_is_this_projects_notes_folder_and_comes_after_yours():
    cfg = cfg_here()
    instructions.save(cfg, "Answer in English.", "user")
    saved = instructions.save(cfg, "Answer in French here.", "project")
    assert saved.path.startswith(cfg.memory_root)
    prompt = memory.load_system_prompt(cfg)
    assert prompt.index("[everywhere]") < prompt.index("[this project] Answer in French")
    serve = config_module.load_config(argparse.Namespace())
    with pytest.raises(ValueError, match="no project notes folder"):
        instructions.save(serve, "Something else.", "project")


def test_on_demand_rides_on_a_message_with_its_words_once():
    cfg = cfg_here()
    instructions.save(cfg, "Run the migrations first.", "user", "on-demand", ("database",))
    assert "migrations" not in memory.load_system_prompt(cfg)
    loaded = set()
    text, labels = instructions.for_message(cfg, "fix the database schema", loaded)
    assert "Run the migrations first." in text and labels
    assert instructions.for_message(cfg, "database again", loaded) == ("", [])
    assert instructions.for_message(cfg, "fix the button", set()) == ("", [])


def test_refusals_duplicate_credential_too_long_and_on_demand_without_words():
    cfg = cfg_here()
    instructions.save(cfg, "Keep commits small.", "user")
    for text, kind, words, why in (
        ("keep   commits SMALL.", "always", (), "already saved"),
        ("Use key sk-or-v1-" + "a" * 64, "always", (), "credential"),
        ("x" * (instructions.MAX_CHARS + 1), "always", (), "at most"),
        ("Do the thing.", "on-demand", (), "needs words"),
    ):
        with pytest.raises(ValueError, match=why):
            instructions.save(cfg, text, "user", kind, words)


def test_a_contradiction_is_shown_never_refused():
    cfg = cfg_here()
    instructions.save(cfg, "Always run the full test suite before a commit.", "user")
    clash = instructions.conflicts(cfg, "Never run the full test suite before a commit.")
    assert [c.name for c in clash]
    assert not instructions.conflicts(cfg, "Write docstrings for public functions.")
    preview = instruction_tools.preview_save_instruction(
        cfg.root, "Never run the full test suite before a commit."
    )
    assert "may contradict" in preview


def test_save_instruction_asks_for_the_project_never_auto_and_never_in_a_child():
    auto = AutoApprove(root="/x")
    auto.change_asked = True  # the user's own message asked for it
    assert safety.customize_asks("save_instruction", {"text": "t", "scope": "project"}, auto)
    assert safety.customize_asks("save_instruction", {"text": "t", "scope": "user"}, auto) is None
    assert "save_instruction" in safety.NEVER_AUTO_TOOLS
    assert "save_instruction" in safety.EXPLICIT_YES_TOOLS
    assert "save_instruction" in fleet_rules.REFUSED_TOOLS
    assert "save_instruction" in {t["function"]["name"] for t in TOOL_SCHEMAS}


def test_the_tool_saves_and_the_prompt_is_reloaded(monkeypatch):
    cfg = cfg_here()
    result, failed = agent._invoke_tool(
        cfg, "save_instruction", {"text": "Prefer pathlib over os.path.", "scope": "project"}
    )
    assert not failed and "Saved standing instruction" in result
    assert "Prefer pathlib" in memory.load_system_prompt(cfg)
    again, failed = agent._invoke_tool(
        cfg, "save_instruction", {"text": "Prefer pathlib over os.path.", "scope": "user"}
    )
    assert failed and "already saved" in again


def test_slash_add_lists_and_removes():
    cfg = cfg_here()
    state = state_of(cfg)
    commands_mod.handle_command("/instructions add --here Use uv, not pip.", state)
    commands_mod.handle_command("/instructions add --when docker,compose Pin images.", state)
    assert "Use uv, not pip." in state.messages[0]["content"]
    assert "Pin images" not in state.messages[0]["content"]  # on-demand
    commands_mod.handle_command("/instructions", state)
    view = out(state)
    assert "use-uv-not-pip (this project's, always)" in view
    assert "pin-images (yours, when: docker, compose)" in view
    commands_mod.handle_command("/instructions remove use-uv-not-pip", state)
    assert "Use uv, not pip." not in state.messages[0]["content"]
    assert not os.path.exists(os.path.join(cfg.memory_root, "instructions", "use-uv-not-pip.md"))


def test_always_loaded_instructions_have_a_cap():
    cfg = cfg_here()
    for n in range(5):
        instructions.save(cfg, f"Rule {n}: " + "word " * 180, "user")
    skipped = [i for i in instructions.find(cfg) if i.problem]
    assert skipped and "make some on-demand" in skipped[0].problem
