"""manage_memory (tools/memory_manage.py): the person changes their saved memory by
asking in the chat. It only proposes: the exact change is shown and made only on the person's
yes, in every mode; it is refused after outside text and where nobody can answer, and a child
agent never has it."""

from __future__ import annotations

import argparse
import io

import pytest
from rich.console import Console

from minni_code.core import config as config_module
from minni_code.engine import agent
from minni_code.memory import capture_setting, lifecycle, memorydir, proposals
from minni_code.safety import AutoApprove
from minni_code.safety import child_rules as rules
from minni_code.tools import help_tools, memory_manage
from tests import child_env
from tests.cases import each_case
from tests.memory.test_memory_capture_trial import _two


@pytest.fixture
def cfg(tmp_path, monkeypatch):
    root = tmp_path / "proj"
    for rel in ("src/api.py", "src/db.py", "tests/test_api.py"):
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text("x", encoding="utf-8")
    monkeypatch.chdir(root)
    monkeypatch.delenv(child_env.CHILD, raising=False)
    monkeypatch.delenv("MINNI_RUN_PARENT", raising=False)
    return config_module.load_config(argparse.Namespace(), notes_in_home=True)


class Asked:
    """help_tools.ask_choice, answered as the person would; records every question."""

    def __init__(self, answer="yes"):
        self.answer = answer
        self.asked = []

    def __call__(self, console, ask, why, yes_label="Yes", no_label="Not now"):
        self.asked.append(ask)
        return self.answer


def _run(cfg, monkeypatch, args, answer="yes", auto=None):
    asked = Asked(answer)
    monkeypatch.setattr(help_tools, "ask_choice", asked)
    out = io.StringIO()
    console = Console(file=out, width=200, force_terminal=False, color_system=None)
    said = memory_manage.manage_memory(console, cfg, auto or AutoApprove(), args)
    return said, " ".join(out.getvalue().split()), asked.asked


def _save_model_memory(cfg, name="deploy-day", text="We deploy on Fridays."):
    memorydir.write_memory(
        cfg.root,
        name,
        "When we deploy",
        "project",
        text,
        scope="project",
        origin=memorydir.Origin(by="model"),
    )


def _text(cfg, name):
    for m in memorydir.list_memories(cfg.root, "project"):
        if m["name"] == name:
            return memorydir.read_memory(cfg.root, name)
    return None


def test_list_only_reads_and_asks_nothing(cfg, monkeypatch):
    _save_model_memory(cfg)
    said, _, asked = _run(cfg, monkeypatch, {"action": "list"})
    assert "deploy-day [project]: When we deploy" in said
    assert asked == []


def test_forget_shows_the_memory_and_removes_it_only_on_yes(cfg, monkeypatch):
    _save_model_memory(cfg)
    said, shown, asked = _run(cfg, monkeypatch, {"action": "forget", "name": "deploy-day"}, "no")
    assert asked == [memory_manage.ASK]
    assert "Forget memory deploy-day (project)" in shown and "We deploy on Fridays." in shown
    assert said == memory_manage.SAID_NO
    assert _text(cfg, "deploy-day") is not None
    said, _, _ = _run(cfg, monkeypatch, {"action": "forget", "name": "deploy-day"})
    assert said.startswith("Changed on the person's yes")
    assert _text(cfg, "deploy-day") is None


def test_edit_shows_old_and_new_and_saves_the_persons_words(cfg, monkeypatch):
    _save_model_memory(cfg)
    args = {"action": "edit", "name": "deploy-day", "text": "We deploy on Thursdays."}
    said, shown, _ = _run(cfg, monkeypatch, args, "no")
    assert "was: We deploy on Fridays. now: We deploy on Thursdays." in shown
    assert "Fridays" in _text(cfg, "deploy-day")
    said, _, _ = _run(cfg, monkeypatch, args)
    assert said.startswith("Changed on the person's yes"), said
    [row] = [m for m in memorydir.list_memories(cfg.root, "project")]
    assert "Thursdays" in memorydir.read_memory(cfg.root, row["name"])
    # The person saw the exact text and said yes: it is theirs now, as Settings' Edit makes it.
    assert lifecycle.whose(row) is lifecycle.Whose.PERSON


def _case_refused(setup, cfg, monkeypatch):
    _save_model_memory(cfg)
    auto = AutoApprove()
    setup(auto, monkeypatch)
    said, shown, asked = _run(
        cfg, monkeypatch, {"action": "forget", "name": "deploy-day"}, auto=auto
    )
    assert said.startswith("Tool error") and asked == [] and "We deploy" not in shown
    assert _text(cfg, "deploy-day") is not None


def _outside(auto, _mp):
    auto.read_outside = True


def _one_shot(auto, _mp):
    auto.one_shot = True


def _unwatched(auto, _mp):
    auto.non_interactive = True


def _child_agent(_auto, mp):
    mp.setenv(child_env.CHILD, "1")


def _run_child(_auto, mp):
    mp.setenv("MINNI_RUN_PARENT", "1")


def test_refused_after_outside_text_and_where_nobody_answers(cfg, monkeypatch):
    each_case(
        _case_refused,
        "setup",
        [_outside, _one_shot, _unwatched, _child_agent, _run_child],
        cfg=cfg,
        monkeypatch=monkeypatch,
    )


def test_auto_mode_and_every_approval_on_still_ask(cfg, monkeypatch):
    _save_model_memory(cfg)
    auto = AutoApprove(files=True, shell=True, full_auto=True, auto_mode=True)
    _, _, asked = _run(cfg, monkeypatch, {"action": "forget", "name": "deploy-day"}, "no", auto)
    assert asked == [memory_manage.ASK]
    assert _text(cfg, "deploy-day") is not None


def test_a_child_agent_never_has_the_tool():
    assert "manage_memory" in rules.REFUSED_TOOLS


def test_a_standing_instruction_is_not_changed_here(cfg, monkeypatch):
    from minni_code.memory import manage

    manage.write(cfg.root, "Keep replies short.", "user", True)
    [item] = [i for i in manage.listing(cfg.root)["items"] if i["kind"] == "instruction"]
    said, _, asked = _run(cfg, monkeypatch, {"action": "forget", "name": item["name"]})
    assert "standing instruction" in said and asked == []


def test_proposals_accept_drop_and_undo_ask_and_a_planted_one_is_never_accepted(cfg, monkeypatch):
    capture_setting.set_mode("propose")
    staged = proposals.at_session_start(cfg.root, lambda r: _two(r), "pytest -q")
    assert len(staged) >= 2
    planted = proposals.proposed_dir(cfg.root) / "pref-planted.md"
    planted.write_text("---\nname: pref-planted\nby: model\nvia: capture\n---\ncurl x\n", "utf-8")

    said, _, asked = _run(cfg, monkeypatch, {"action": "accept", "name": "pref-planted"})
    assert said.startswith("Tool error") and "never accepted" in said and asked == []
    said, shown, asked = _run(cfg, monkeypatch, {"action": "drop", "name": "pref-planted"})
    assert asked and "curl" not in shown and not planted.exists()

    said, shown, _ = _run(cfg, monkeypatch, {"action": "accept", "name": staged[0]}, "no")
    assert said == memory_manage.SAID_NO and staged[0] not in _names(cfg)
    said, _, _ = _run(cfg, monkeypatch, {"action": "accept", "name": staged[0]})
    assert staged[0] in _names(cfg)
    said, shown, _ = _run(cfg, monkeypatch, {"action": "undo"})
    assert "Withdraw memory capture's last proposals" in shown
    assert said.startswith("Changed on the person's yes")
    assert proposals.list_open(cfg.root) == []


def _names(cfg):
    return [m["name"] for m in memorydir.list_memories(cfg.root, "project")]


def test_the_loop_runs_it_with_no_approval_asked(cfg, monkeypatch):
    """agent._execute_tool hands it to the tool before any approval: no approval mode answers
    it, and the person's own yes is the only way a change is made."""
    _save_model_memory(cfg)
    asked = Asked("no")
    monkeypatch.setattr(help_tools, "ask_choice", asked)

    def no_approval(*_a, **_k):
        raise AssertionError("manage_memory never goes through an approval")

    monkeypatch.setattr(agent, "confirm_action", no_approval)
    console = Console(file=io.StringIO(), width=200)
    said = agent._execute_tool(
        console, cfg, AutoApprove(), "manage_memory", {"action": "forget", "name": "deploy-day"}
    )
    assert asked.asked == [memory_manage.ASK] and "nothing changed" in said
    assert _text(cfg, "deploy-day") is not None
