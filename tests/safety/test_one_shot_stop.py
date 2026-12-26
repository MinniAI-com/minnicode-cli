"""A one-shot run (`minnicode -p`) that stops at an approval says which flag allows the step,
not "Tell MinniCode what to do instead": the run has already ended."""

import io

import pytest
from rich.console import Console

from minni_code import safety
from minni_code.safety import AutoApprove, SessionQuit, confirm_action


def _stop(tmp_path, tool, args, one_shot=True):
    console = Console(file=io.StringIO(), force_terminal=False, width=200)

    def eof(*a, **k):
        raise EOFError

    console.input = eof
    auto = AutoApprove(root=str(tmp_path))
    auto.one_shot = one_shot
    with pytest.raises(SessionQuit):
        confirm_action(console, tool, args, "", auto)
    return " ".join(console.file.getvalue().split())


def test_a_shell_command_names_allow_shell(tmp_path):
    out = _stop(tmp_path, "run_shell", {"command": "python -m pytest"})
    assert "a one-shot run cannot ask. Add --allow-shell to allow it" in out
    assert "Tell MinniCode what to do instead" not in out


def test_an_interactive_stop_keeps_its_words(tmp_path):
    out = _stop(tmp_path, "run_shell", {"command": "python -m pytest"}, one_shot=False)
    assert "Stopped. Tell MinniCode what to do instead." in out


def test_each_step_gets_the_flag_that_covers_it(tmp_path):
    root = str(tmp_path)
    assert safety.one_shot_flag("edit_file", {}, root) == "--yes"
    assert safety.one_shot_flag("run_shell", {"command": "ls"}, root) == "--allow-shell"
    assert safety.one_shot_flag("run_shell", {"command": "winget install x"}, root) == "--auto"
    assert safety.one_shot_flag("delete_file", {"path": "a"}, root) == "--auto"
    assert (
        safety.one_shot_flag("save_memory", {"scope": "user"}, root) == ""
    )  # it asks only after an outside read, then in every mode
    assert safety.one_shot_flag("pr_create", {}, root) == ""


def test_a_pull_request_names_no_flag(tmp_path):
    out = _stop(tmp_path, "pr_create", {"title": "t", "body": "b"})
    assert "a one-shot run cannot ask. Run minnicode and ask there." in out
