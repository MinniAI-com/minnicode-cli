"""Learning from corrections and /instructions check (custom/learning.py): the same correction twice
offers once, nothing is kept without a yes."""

import argparse
import io

import pytest
from rich.console import Console

from minni_code.cli import commands as commands_mod
from minni_code.cli.commands import SessionState
from minni_code.core import config as config_module
from minni_code.custom import checks, instructions, learning, levels
from minni_code.memory import notes_trust
from minni_code.safety import AutoApprove
from tests.cases import each_case


@pytest.fixture(autouse=True)
def fresh(tmp_path, monkeypatch):
    monkeypatch.setenv("MINNI_CODE_HOME", str(tmp_path / "home"))
    monkeypatch.setattr(config_module, "USER_CONFIG_DIR", tmp_path / "home")
    monkeypatch.setattr(config_module, "USER_CONFIG_PATH", tmp_path / "home" / "config.json")
    monkeypatch.setattr(notes_trust, "_GATE", None)
    levels.unpin()
    learning.reset()
    checks.clear_session()
    root = tmp_path / "proj"
    root.mkdir()
    monkeypatch.chdir(root)
    yield
    levels.unpin()


class Reader:
    def __init__(self, *answers):
        self.answers, self.asked = list(answers), []

    def choose(self, options, default=None, header="", **k):
        assert default is None  # a bare Enter keeps nothing
        self.asked.append(header)
        return self.answers.pop(0)


def state_of():
    cfg = config_module.load_config(argparse.Namespace(), notes_in_home=True)
    console = Console(file=io.StringIO(), width=200)
    return SessionState(console, cfg, None, AutoApprove(root=cfg.root), [{"role": "system"}], {})


def test_only_a_repeated_correction_is_offered_and_only_once():
    assert learning.repeated("add a login page") is None  # not a correction
    assert learning.repeated("no, use uv instead of pip for installs") is None  # the first
    again = learning.repeated("I told you, use uv instead of pip")
    assert again == "I told you, use uv instead of pip"
    assert learning.repeated("no, use uv not pip!") is None  # offered already


def _case_said_before(said, offered):
    learning.reset()
    assert (learning.repeated(said) is not None) is offered, said


def test_asking_to_do_something_again_is_not_a_repeated_correction():
    each_case(
        _case_said_before,
        "said, offered",
        [
            ("no, dont change main.py. try your check of the mountain track again", False),
            ("no, open it again", False),
            # Saying it was said before counts on its own.
            ("again, always write a test first", True),
            ("again: keep functions under 40 lines", True),
            ("I told you, use uv instead of pip", True),
        ],
    )


def test_a_yes_keeps_it_where_chosen_and_esc_keeps_nothing():
    state = state_of()
    commands_mod.offer_instruction(state, "no, run the linter before committing", Reader())
    reader = Reader(None)
    commands_mod.offer_instruction(state, "I said run the linter before committing", reader)
    assert reader.asked and "said this before" in reader.asked[0]
    assert instructions.active(state.cfg) == []
    learning.reset()
    commands_mod.offer_instruction(state, "no, always write a test first", Reader())
    commands_mod.offer_instruction(state, "again, always write a test first", Reader("project"))
    kept = instructions.active(state.cfg)
    assert [k.level for k in kept] == ["project"]
    assert "write a test first" in state.messages[0]["content"]


def test_nobody_to_ask_means_nothing_kept():
    state = state_of()
    commands_mod.offer_instruction(state, "no, use tabs", None)
    commands_mod.offer_instruction(state, "I told you, use tabs", None)
    assert instructions.active(state.cfg) == []


def test_instructions_check_counts_what_was_enforced():
    state = state_of()
    cfg = state.cfg
    instructions.save(cfg, "Never force.", "user", checks=(("forbid_command", "--force"),))
    instructions.save(cfg, "Lint.", "user", checks=(("require_command", "ruff"),))
    checks.before_tool(cfg, "run_shell", {"command": "git push --force"})
    checks.REMINDED.append("lint")
    commands_mod.handle_command("/instructions check", state)
    shown = state.console.file.getvalue()
    assert "never-force: forbid command '--force', stopped 1" in shown
    assert "git push --force" in shown
    assert "lint: require command 'ruff', reminded 1" in shown
    assert "cannot tell" in shown
