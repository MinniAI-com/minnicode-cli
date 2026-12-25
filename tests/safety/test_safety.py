import io

from rich.console import Console

from minni_code.safety import AutoApprove, confirm_action
from tests.cases import each_case


def _console():
    return Console(file=io.StringIO(), force_terminal=False)


def test_confirm_action_run_shell_always_prompts_even_under_auto_approve(monkeypatch):
    console = _console()
    monkeypatch.setattr(console, "input", lambda prompt="": "n")  # only a real prompt declines
    auto = AutoApprove()
    auto.files = True
    assert confirm_action(console, "run_shell", {"command": "echo hi"}, "", auto) is False


def _case_test_confirm_action_git_and_github_tools_always_prompt_even_under_auto_approve(
    monkeypatch, tool_name
):
    # 'a' is only supposed to auto-approve file writes/edits (per the prompt
    # text and README) -- confirms it doesn't silently also cover tools that
    # change git/GitHub state.
    console = _console()
    monkeypatch.setattr(console, "input", lambda prompt="": "y")
    auto = AutoApprove()
    auto.files = True
    assert confirm_action(console, tool_name, {}, "preview", auto) is True
    assert "auto-approved" not in console.file.getvalue()


def test_confirm_action_git_and_github_tools_always_prompt_even_under_auto_approve(monkeypatch):
    each_case(
        _case_test_confirm_action_git_and_github_tools_always_prompt_even_under_auto_approve,
        "tool_name",
        ["git_commit", "git_checkout_branch", "git_push", "pr_create"],
        monkeypatch=monkeypatch,
    )


def test_confirm_action_write_and_edit_file_do_honor_auto_approve(monkeypatch):
    console = _console()
    # input() should never be called -- auto-approve should short-circuit
    # before any prompt is shown.
    monkeypatch.setattr(
        console, "input", lambda prompt="": (_ for _ in ()).throw(AssertionError("prompted"))
    )
    auto = AutoApprove()
    auto.files = True
    assert confirm_action(console, "write_file", {}, "diff", auto) is True
    assert confirm_action(console, "edit_file", {}, "diff", auto) is True
