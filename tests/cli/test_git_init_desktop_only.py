"""Make it a git repo is MinniCode Desktop's only: its line names
branches, fleets and pipelines, which are Desktop's. The terminal has no command for it (a
terminal user runs git init themselves), an engine Desktop did not start (VS Code's) refuses
git_init, and VS Code's bridge drops it; VS Code's own Source
Control view offers Initialize Repository."""

from minni_code.cli import input as input_module


def test_the_terminal_has_no_command_that_makes_a_repo():
    for command in input_module.SLASH_COMMANDS:
        assert "init" not in command or command == "/init", command  # /init writes memory
