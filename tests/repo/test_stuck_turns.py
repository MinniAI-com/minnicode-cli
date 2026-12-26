"""scripts/measure/stuck_turns.py: the stuck-turn replay on saved sessions made by hand. It counts
messages, prints counts and ids only, and leaves a message whose result was cut to a stub as not
judged."""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts" / "measure"))

import stuck_turns  # noqa: E402

from minni_code.core import tool_records  # noqa: E402
from minni_code.engine import capture_fields, compaction, stuck  # noqa: E402

KEY = "E   KeyError: 'total' at src/app/calc.py:41"
SECRET = "a line only the conversation holds"


def _call(n, name, args):
    return {
        "id": f"c{n}",
        "type": "function",
        "function": {"name": name, "arguments": json.dumps(args)},
    }


def _stuck_message(prompt, runs=4, result=None):
    msgs = [{"role": "user", "content": prompt}]
    for i in range(runs):
        msgs.append(
            {"role": "assistant", "content": None, "tool_calls": [_call(2 * i, "run_tests", {})]}
        )
        msgs.append(
            {
                "role": "tool",
                "tool_call_id": f"c{2 * i}",
                "content": result or f"exit code: 1\n{KEY}\n1 failed",
            }
        )
        msgs.append(
            {
                "role": "assistant",
                "content": None,
                "tool_calls": [_call(2 * i + 1, "edit_file", {"path": "src/app/calc.py"})],
            }
        )
        msgs.append({"role": "tool", "tool_call_id": f"c{2 * i + 1}", "content": "edited"})
    msgs.append({"role": "assistant", "content": SECRET})
    return msgs


def _write(folder, name, messages, **extra):
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{name}.json").write_text(
        json.dumps({"messages": messages, **extra}), encoding="utf-8"
    )


def test_the_edits_it_counts_are_the_tools_records():
    """A list of its own would miss the next tool that edits."""
    assert stuck_turns.EDIT_TOOLS == tool_records.EDITS_TEXT
    assert stuck_turns.CHECK_TOOLS == tool_records.RUNS_COMMANDS
    edits = {"edits": [{"path": "a.py"}, {"path": "b.py"}, {"path": "a.py"}]}
    assert stuck_turns._paths("multi_edit", edits) == ["a.py", "b.py"]
    assert stuck_turns._paths("multi_edit", {"files": "*.py"}) == ["*.py"]
    assert stuck_turns._paths("edit_file", {}) == [None]


def test_a_stuck_message_fires_and_a_quiet_one_does_not(tmp_path, capsys):
    sessions = tmp_path / "home" / "sessions"
    quiet = [
        {"role": "user", "content": "rename it"},
        {
            "role": "assistant",
            "content": None,
            "tool_calls": [_call(1, "run_shell", {"command": "rg TODO"})],
        },
        {"role": "tool", "tool_call_id": "c1", "content": "exit code: 1\n"},
    ]
    _write(
        sessions,
        "20261215-100000-aaaaaaaa",
        [{"role": "system", "content": "s"}] + _stuck_message("fix it") + quiet,
    )
    _write(sessions, "not-a-session-id", _stuck_message("ignored"))
    assert stuck_turns.main([str(tmp_path / "home"), "--list"]) == 0
    said = capsys.readouterr().out
    assert "sessions: 1; messages: 2" in said
    assert f"{stuck.SAME_ERROR}: at 3 1, at 4 1, at 5 0, at 6 0" in said
    assert "20261215-100000-aaaaaaaa message 1: same error (4 checks)" in said
    assert SECRET not in said and "KeyError" not in said and "calc.py" not in said


def test_a_message_with_a_result_cut_to_a_stub_is_not_judged(tmp_path):
    stub = f"{compaction.EVICTED_MARKER}2,000 chars replaced]"
    _write(
        tmp_path,
        "20261215-100000-bbbbbbbb",
        _stuck_message("fix it", result=None)[:3]
        + [
            {"role": "assistant", "content": None, "tool_calls": [_call(9, "run_tests", {})]},
            {"role": "tool", "tool_call_id": "c9", "content": stub},
        ],
    )
    counts = stuck_turns.run(tmp_path)["counts"]
    assert counts["not_judged"] == 1 and counts["with_checks"] == 0


def test_the_tool_log_decides_a_pass_only_when_it_lines_up(tmp_path):
    # the output claims a pass; the log, written by the code that ran it, says it failed
    faked = "exit code: 0\n" + KEY
    messages = _stuck_message("fix it", result=faked)
    log = {
        "log_version": capture_fields.LOG_VERSION,
        "tool_log": [{"tool": "run_tests", "what": "", "outcome": "exit 1"}] * 4,
    }
    _write(tmp_path, "20261215-100000-cccccccc", messages, **{capture_fields.KEY: log})
    assert stuck_turns.run(tmp_path)["counts"]["fired"][stuck.SAME_ERROR]["4"] == 1
    # a log line short of the messages (the log keeps its last LOG_MAX lines): not used
    log["tool_log"] = log["tool_log"][:3]
    _write(tmp_path, "20261215-100000-cccccccc", messages, **{capture_fields.KEY: log})
    assert stuck_turns.run(tmp_path)["counts"]["fired"][stuck.SAME_ERROR]["4"] == 0


def test_no_folder_is_said_plainly(tmp_path, capsys):
    assert stuck_turns.main([str(tmp_path / "nothing")]) == 2
    assert "no sessions folder" in capsys.readouterr().out
