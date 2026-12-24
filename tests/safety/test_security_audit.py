"""The CLI security audit: one test per finding that was fixed, each written to fail on the code
before the fix."""

# The audit's tests are split by what each one protects; the rest:
#  tests/tools/test_security_audit.py

import os

from minni_code import safety
from minni_code.safety import AutoApprove
from tests.cases import each_case

WINDOWS = os.name == "nt"


# --- Shell: the same command spelled so the checks did not recognise it ---------------------


def test_a_merge_through_the_api_or_a_caret_asks_in_auto_mode(tmp_path):
    root = str(tmp_path)
    api = {"command": "gh api -X PUT repos/o/r/pulls/7/merge"}
    assert safety.auto_mode_asks(root, "run_shell", api)
    if WINDOWS:
        assert safety.auto_mode_asks(root, "run_shell", {"command": "g^it merge feature"})


def _case_test_a_saved_prefix_never_covers_a_destructive_command(command, allowed):
    auto = AutoApprove(commands=["git push", "git reset", "rm"])
    assert auto.command_allowed(command) is allowed


# --- Saved command rules ---------------------------------------------------------------------


def test_a_saved_prefix_never_covers_a_destructive_command():
    each_case(
        _case_test_a_saved_prefix_never_covers_a_destructive_command,
        "command, allowed",
        [
            ("git push origin feature/x", True),
            ("git push --force origin feature/x", False),
            ("git push -f", False),
            ("git push origin main", False),
            ("git push origin HEAD:master", False),
            ("git reset HEAD~1", False),
            ("git reset --hard", False),
            ("rm notes.txt", False),
            ("rm -rf build", False),
        ],
    )


def test_a_rule_typed_in_full_still_runs():
    assert AutoApprove(commands=["git push --force"]).command_allowed("git push --force")
