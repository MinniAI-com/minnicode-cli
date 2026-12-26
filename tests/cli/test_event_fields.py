"""What ui.py gives a console that takes events instead of drawn text (cli/event_fields.py): every
drawing function has an event branch, and the fields of a tool's result, a diff and an error."""

import inspect

from minni_code.cli import event_fields, ui
from minni_code.core import toolresult

EXEMPT = {"print_models", "print_usage"}  # they fall back to notes through EventConsole.print


def test_every_drawing_function_has_an_event_branch():
    missing = []
    for name, fn in inspect.getmembers(ui, inspect.isfunction):
        if fn.__module__ != ui.__name__ or name in EXEMPT:
            continue
        if not (name.startswith("print_") or name == "stream_assistant"):
            continue
        if "_events(console)" not in inspect.getsource(fn):
            missing.append(name)
    assert not missing, f"no event branch in ui.py for: {missing}"


EDIT_PREVIEW = "--- a/m.py\n+++ b/m.py\n@@ -10,2 +10,4 @@\n ctx\n-old\n+new\n+newer\n tail\n"


def test_diff_data_gaps_and_cap():
    two_hunks = "@@ -1,1 +1,1 @@\n-a\n+b\n@@ -50,1 +50,1 @@\n-c\n+d\n"
    kinds = [r["kind"] for r in ui.diff_data(two_hunks)["rows"]]
    assert kinds == ["del", "add", "gap", "del", "add"]
    big = "@@ -1,1 +1,3000 @@\n" + "".join(f"+l{i}\n" for i in range(3000))
    data = ui.diff_data(big)
    assert data["added"] == 3000 and len(data["rows"]) == ui.MAX_DIFF_ROWS + 1
    assert data["rows"][-1]["kind"] == "gap"


def test_tool_result_fields_cases():
    edit = event_fields.tool_result_fields("edit_file", {"path": "m.py"}, "ok", EDIT_PREVIEW)
    assert edit["summary"] == "+2 -1" and edit["diff"]["added"] == 2
    gone = toolresult.Failure("Tool error: No such file: x")
    failed = event_fields.tool_result_fields("read_file", {}, gone, "")
    assert failed["summary"] == "Tool error: No such file: x"
    shell = event_fields.tool_result_fields("run_shell", {}, "exit code: 1\nline\nFAILED x", "")
    assert shell["summary"] == "exit code 1: FAILED x" and shell["body"] == "line\nFAILED x"
    quiet = event_fields.tool_result_fields("run_shell", {}, "exit code: 0\n", "")
    assert quiet["summary"] == "(no output)"
    # One line of output is the summary: not shown again as the body.
    one = event_fields.tool_result_fields("run_shell", {}, "exit code: 0\n6 passed in 0.07s\n", "")
    assert one["summary"] == "6 passed in 0.07s" and one["body"] == ""
    # pytest frames its last line in rules; the summary keeps the words (the row of "="
    # pushed the command's own name out of the card's head).
    ruled = "exit code: 0\ncollected 1 item\n" + "=" * 30 + " 1 passed in 0.03s " + "=" * 30
    assert (
        event_fields.tool_result_fields("run_shell", {}, ruled, "")["summary"]
        == "1 passed in 0.03s"
    )
    only_rule = event_fields.tool_result_fields("run_shell", {}, "exit code: 0\nx\n" + "=" * 20, "")
    assert only_rule["summary"] == "=" * 20  # nothing but a rule: left as it is


def test_a_spent_key_is_its_own_error_code():
    # The app offers the fixes (an NVIDIA key, the user's Claude plan) on this code.
    from minni_code.llm.client import _budget_exhausted_message

    fields = event_fields.error_fields(_budget_exhausted_message(3600))
    assert fields["code"] == "key_spent"
    assert event_fields.error_fields("something else broke")["code"] == "internal"
