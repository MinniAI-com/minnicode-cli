"""Switching branches from the app is MinniCode Desktop's only: the terminal has git itself at hand,
and VS Code has its own source control view. The terminal gets no command for it, and an engine
Desktop did not start (VS Code's) refuses both messages; VS Code's bridge drops them too."""

from minni_code.cli import input as input_module
from minni_code.tools import EXECUTORS, TOOL_SCHEMAS


def test_the_terminal_has_no_command_that_switches_branches():
    for command in input_module.SLASH_COMMANDS:
        assert not any(word in command for word in ("branch", "switch", "checkout")), command


def test_these_are_not_model_tools():
    names = {t["function"]["name"] for t in TOOL_SCHEMAS}
    for name in ("list_branches", "switch_branch", "branch_list", "branch_switch"):
        assert name not in names and name not in EXECUTORS
