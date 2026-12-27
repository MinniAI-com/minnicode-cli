"""Anchored edits and verify-before-seeing: whitespace-tolerant edit_file fallback,
nearest-match hint, replace_lines, the edited-region echo, the syntax check, run_tests
paths, the likely-affected-tests line, and the coded test-run nudge."""

import json
import sys

import pytest
from rich.console import Console

from minni_code.core.config import Config
from minni_code.engine import agent as agent_mod
from minni_code.engine.history import FileHistory
from minni_code.safety import AutoApprove
from minni_code.tools import DANGER_CLASS, EXECUTORS, PREVIEWS, TOOL_SCHEMAS, fs, testing
from minni_code.tools.fs import ToolError


@pytest.fixture(autouse=True)
def only_the_nudge_under_test(monkeypatch):
    """These tests count model calls for the test nudge; the "not verified" question
    (tests/engine/test_kimiracers_loop.py) would add one to each."""
    monkeypatch.setattr(agent_mod, "_unverified_due", lambda stats, reply: False)


def _cfg(root, **kw) -> Config:
    base = dict(provider="nvidia", model=None, root=str(root))
    base.update(kw)
    return Config(**base)


# --- edit_file: whitespace fallback, nearest-match hint, ambiguous lines ---


def test_whitespace_fallback_replaces_and_says_so(tmp_path):
    (tmp_path / "a.py").write_text("def f():\n    return   1   +  2\n    # end\n")
    result = fs.edit_file(str(tmp_path), "a.py", "    return 1 + 2", "    return 3")
    assert "matched ignoring whitespace differences" in result
    assert (tmp_path / "a.py").read_text() == "def f():\n    return 3\n    # end\n"


def test_a_block_at_another_depth_takes_the_files_indentation(tmp_path):
    # The model quoted a method body at 4 spaces; in the file it sits at 8.
    (tmp_path / "a.py").write_text(
        "class K:\n    def f(self):\n        if x:\n            y = 1\n        return y\n"
    )
    result = fs.edit_file(
        str(tmp_path), "a.py", "if x:\n    y = 1", "if x:\n    y = 2\nelse:\n    y = 3"
    )
    assert "new_text moved to the file's indentation" in result
    assert (tmp_path / "a.py").read_text() == (
        "class K:\n    def f(self):\n        if x:\n            y = 2\n"
        "        else:\n            y = 3\n        return y\n"
    )


def test_a_block_nested_differently_is_refused_and_nothing_is_written(tmp_path):
    # old_text had both lines at one depth, the file had the second inside the if, and the
    # match used to write it one level too shallow.
    src = (
        "def find(karts):\n    for k in karts:\n        if k.z > 0:\n"
        "            dist = k.z % (200 * 200)\n        return dist\n"
    )
    (tmp_path / "a.py").write_text(src)
    with pytest.raises(ToolError) as exc:
        fs.edit_file(
            str(tmp_path),
            "a.py",
            "        if k.z > 0:\n        dist = k.z % (200 * 200)",
            "        if k.z > 0:\n        dist = k.z % LENGTH",
        )
    assert "nests those lines differently" in str(exc.value)
    assert "4|             dist = k.z % (200 * 200)" in str(exc.value)
    assert (tmp_path / "a.py").read_text() == src


def test_a_tab_indented_file_stays_tab_indented(tmp_path):
    (tmp_path / "a.go").write_text("func f() {\n\tif x {\n\t\ty()\n\t}\n}\n")
    fs.edit_file(str(tmp_path), "a.go", "if x {\n    y()\n}", "if x {\n    z()\n}")
    assert (tmp_path / "a.go").read_text() == "func f() {\n\tif x {\n\t    z()\n\t}\n}\n"


def test_not_found_error_lists_closest_lines_with_numbers(tmp_path):
    (tmp_path / "a.py").write_text("def add(a, b):\n    return a + b\n")
    with pytest.raises(ToolError) as exc:
        fs.edit_file(str(tmp_path), "a.py", "return a - b", "return a * b")
    assert "Closest lines:" in str(exc.value)
    assert "2:" in str(exc.value)


def test_not_found_error_says_no_similar_line_when_nothing_close(tmp_path):
    (tmp_path / "a.py").write_text("x = 1\n")
    with pytest.raises(ToolError, match="no similar line found"):
        fs.edit_file(str(tmp_path), "a.py", "zzzzzzzzzzzzzzzzzzzzzzzz", "y = 2")


def test_ambiguous_error_lists_occurrence_lines(tmp_path):
    (tmp_path / "a.py").write_text("x = 1\nx = 1\nx = 1\n")
    with pytest.raises(ToolError) as exc:
        fs.edit_file(str(tmp_path), "a.py", "x = 1", "x = 2")
    msg = str(exc.value)
    assert "appears 3 times" in msg
    assert "First occurrences at line(s): 1, 2, 3." in msg


# --- replace_lines ---


def test_replace_lines_happy_path(tmp_path):
    (tmp_path / "a.py").write_text("one\ntwo\nthree\nfour\n")
    result = fs.replace_lines(str(tmp_path), "a.py", 2, 3, "TWO\nTHREE\n")
    assert "Replaced lines 2-3" in result
    assert (tmp_path / "a.py").read_text() == "one\nTWO\nTHREE\nfour\n"


def test_replace_lines_refuses_bad_range(tmp_path):
    (tmp_path / "a.py").write_text("one\ntwo\n")
    with pytest.raises(ToolError, match="2 line"):
        fs.replace_lines(str(tmp_path), "a.py", 5, 6, "x\n")
    with pytest.raises(ToolError):
        fs.replace_lines(str(tmp_path), "a.py", 2, 1, "x\n")


def test_replace_lines_keeps_newline_style(tmp_path):
    (tmp_path / "a.py").write_bytes(b"one\r\ntwo\r\nthree\r\n")
    fs.replace_lines(str(tmp_path), "a.py", 2, 2, "TWO")
    assert (tmp_path / "a.py").read_bytes() == b"one\r\nTWO\r\nthree\r\n"


def test_replace_lines_no_extra_newline_when_range_ends_without_one(tmp_path):
    (tmp_path / "a.py").write_text("one\ntwo")  # no trailing newline
    fs.replace_lines(str(tmp_path), "a.py", 2, 2, "TWO")
    assert (tmp_path / "a.py").read_text() == "one\nTWO"


def test_replace_lines_undo_restores(tmp_path):
    (tmp_path / "a.py").write_text("one\ntwo\nthree\n")
    console = Console(force_terminal=False, width=200)
    history = FileHistory()
    agent_mod._execute_tool(
        console,
        _cfg(tmp_path),
        AutoApprove(files=True),
        "replace_lines",
        {"path": "a.py", "start_line": 2, "end_line": 2, "new_text": "TWO"},
        history,
    )
    assert (tmp_path / "a.py").read_text() == "one\nTWO\nthree\n"
    history.undo()
    assert (tmp_path / "a.py").read_text() == "one\ntwo\nthree\n"


# --- syntax check ---


def test_a_toml_file_is_checked_only_where_python_can_read_one(monkeypatch):
    """tomllib came with Python 3.11: on 3.10 every correct .toml file was called broken."""
    if sys.version_info >= (3, 11):
        assert fs.syntax_problem("a.toml", "x = 1") is None
        assert fs.syntax_problem("a.toml", "x = ") is not None
    monkeypatch.setitem(sys.modules, "tomllib", None)  # as if it was not there
    assert fs.syntax_problem("a.toml", "x = 1") is None
    assert fs.syntax_problem("a.toml", "x = ") is None


def test_syntax_problem_flags_bad_json():
    assert fs.syntax_problem("a.json", "{not valid}") is not None


def test_syntax_error_line_appended_for_bad_write(tmp_path):
    result = fs.write_file(str(tmp_path), "a.py", "def f(:\n    pass\n")
    assert "SYNTAX ERROR in a.py" in result


def test_no_syntax_error_line_for_good_write(tmp_path):
    result = fs.write_file(str(tmp_path), "a.py", "def f():\n    return 1\n")
    assert "SYNTAX ERROR" not in result


# --- edited-region echo ---


def test_edit_file_echo_has_numbered_lines(tmp_path):
    (tmp_path / "a.py").write_text("a = 1\nb = 2\nc = 3\n")
    result = fs.edit_file(str(tmp_path), "a.py", "b = 2", "b = 20")
    assert "   2| b = 20" in result


def test_a_long_change_echoes_its_seams_not_the_text_just_written():
    # The middle of a long change is the model's own call text, already in the conversation;
    # echoing it wrote it into the context (and the provider's cache) twice.
    content = "\n".join(f"line{i}" for i in range(1, 101)) + "\n"
    block = fs._echo_region(content, 10, 60)
    assert block.splitlines() == [
        "   8| line8",
        "   9| line9",
        "  10| line10",
        "    | (lines 11-59 as you wrote them)",
        "  60| line60",
        "  61| line61",
        "  62| line62",
    ]


def test_a_short_change_is_echoed_whole():
    content = "\n".join(f"line{i}" for i in range(1, 21)) + "\n"
    block = fs._echo_region(content, 5, 8)
    assert [ln.split("|")[0].strip() for ln in block.splitlines()] == [str(n) for n in range(3, 11)]


def test_an_echo_of_very_long_lines_is_cut_at_2_000_characters():
    content = "\n".join("x" * 900 for _ in range(20)) + "\n"
    block = fs._echo_region(content, 5, 8)
    shown, _, left_out = block.rpartition("\n")
    assert len(shown) <= 2_000 and shown.startswith("   3| x")
    assert left_out == "... (6 more lines)"


# --- run_tests paths ---


def test_run_tests_paths_appended_for_pytest_command(tmp_path):
    (tmp_path / "test_a.py").write_text("def test_a():\n    assert True\n")
    (tmp_path / "test_b.py").write_text("def test_b():\n    assert False\n")
    testing.configure(f'"{sys.executable}" -m pytest -q -p no:cacheprovider')

    out = testing.run_tests(str(tmp_path), paths=["test_a.py"])

    assert out.startswith("exit code: 0")
    assert "1 passed" in out


def test_run_tests_paths_refused_for_non_pytest_command(tmp_path):
    testing.configure("make test")
    with pytest.raises(ToolError, match="does not take paths"):
        testing.run_tests(str(tmp_path), paths=["test_a.py"])


def test_run_tests_paths_refuses_shell_operator(tmp_path):
    testing.configure(f'"{sys.executable}" -m pytest -q')
    with pytest.raises(ToolError, match="shell operator"):
        testing.run_tests(str(tmp_path), paths=["test_a.py; rm -rf /"])


# --- tests likely affected ---


def test_tests_likely_affected_line_appears_when_test_file_exists(tmp_path):
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_mod.py").write_text("def test_x():\n    assert True\n")
    result = fs.write_file(str(tmp_path), "mod.py", "def f():\n    return 1\n")
    assert "tests likely affected: tests/test_mod.py" in result


def test_no_tests_likely_affected_line_when_none_exist(tmp_path):
    result = fs.write_file(str(tmp_path), "mod.py", "def f():\n    return 1\n")
    assert "tests likely affected" not in result


# --- coded test nudge ---


class _ScriptedTurnsClient:
    def __init__(self, turns):
        self.turns = list(turns)
        self.n = 0

    def turn_stream(
        self, messages, tools=None, tool_choice="auto", provider=None, model=None, **kwargs
    ):
        turn = self.turns[self.n]
        self.n += 1
        yield ("done", turn)


def _edit_call_turn(tc_id="c1"):
    return {
        "message": {
            "role": "assistant",
            "content": None,
            "tool_calls": [
                {
                    "id": tc_id,
                    "type": "function",
                    "function": {
                        "name": "edit_file",
                        "arguments": json.dumps(
                            {"path": "f.py", "old_text": "x = 1", "new_text": "x = 2"}
                        ),
                    },
                }
            ],
        },
        "finish_reason": "tool_calls",
        "usage": {"input_tokens": 5, "output_tokens": 5},
    }


def _run_tests_call_turn(tc_id="c2"):
    return {
        "message": {
            "role": "assistant",
            "content": None,
            "tool_calls": [
                {
                    "id": tc_id,
                    "type": "function",
                    "function": {"name": "run_tests", "arguments": "{}"},
                }
            ],
        },
        "finish_reason": "tool_calls",
        "usage": {"input_tokens": 5, "output_tokens": 5},
    }


def _stop_turn(text="done"):
    return {
        "message": {"role": "assistant", "content": text, "tool_calls": None},
        "finish_reason": "stop",
        "usage": {"input_tokens": 5, "output_tokens": 1},
    }


def test_nudge_fires_once_when_files_changed_without_run_tests(tmp_path, monkeypatch):
    (tmp_path / "f.py").write_text("x = 1\n")
    client = _ScriptedTurnsClient(
        [_edit_call_turn(), _stop_turn("no tests run"), _stop_turn("final")]
    )
    console = Console(force_terminal=False, width=200)
    history = FileHistory()
    messages = [{"role": "system", "content": "s"}]

    ok = agent_mod.run_turn(
        console,
        _cfg(tmp_path, test_command="python -m pytest -q"),
        client,
        AutoApprove(files=True),
        messages,
        {"input_tokens": 0, "output_tokens": 0},
        "edit it",
        history,
        {},
    )

    assert ok
    assert client.n == 3
    assert any(m.get("content") == agent_mod.TEST_NUDGE for m in messages)


def test_nudge_does_not_fire_when_run_tests_ran(tmp_path):
    (tmp_path / "f.py").write_text("x = 1\n")
    testing.configure(f'"{sys.executable}" -c "pass"')
    client = _ScriptedTurnsClient([_edit_call_turn(), _run_tests_call_turn(), _stop_turn("final")])
    console = Console(force_terminal=False, width=200)
    history = FileHistory()
    messages = [{"role": "system", "content": "s"}]

    ok = agent_mod.run_turn(
        console,
        _cfg(tmp_path, test_command="python -m pytest -q"),
        client,
        AutoApprove(files=True),
        messages,
        {"input_tokens": 0, "output_tokens": 0},
        "edit it",
        history,
        {},
    )

    assert ok
    assert client.n == 3
    assert not any(m.get("content") == agent_mod.TEST_NUDGE for m in messages)


def _run_shell_call_turn(command, tc_id="c2"):
    return {
        "message": {
            "role": "assistant",
            "content": None,
            "tool_calls": [
                {
                    "id": tc_id,
                    "type": "function",
                    "function": {
                        "name": "run_shell",
                        "arguments": json.dumps({"command": command}),
                    },
                }
            ],
        },
        "finish_reason": "tool_calls",
        "usage": {"input_tokens": 5, "output_tokens": 5},
    }


def test_nudge_does_not_fire_when_run_shell_ran_pytest(tmp_path):
    # A model that runs the tests through run_shell instead of run_tests has
    # still run them; nudging it again just costs a round trip and a rerun.
    (tmp_path / "f.py").write_text("x = 1\n")
    command = f'"{sys.executable}" -m pytest --version'
    client = _ScriptedTurnsClient(
        [_edit_call_turn(), _run_shell_call_turn(command), _stop_turn("final")]
    )
    console = Console(force_terminal=False, width=200)
    history = FileHistory()
    messages = [{"role": "system", "content": "s"}]

    ok = agent_mod.run_turn(
        console,
        _cfg(tmp_path, test_command="python -m pytest -q"),
        client,
        AutoApprove(files=True, shell=True),
        messages,
        {"input_tokens": 0, "output_tokens": 0},
        "edit it",
        history,
        {},
    )

    assert ok
    assert client.n == 3
    assert not any(m.get("content") == agent_mod.TEST_NUDGE for m in messages)


def test_nudge_still_fires_when_the_pytest_run_shell_was_declined(tmp_path):
    (tmp_path / "f.py").write_text("x = 1\n")
    client = _ScriptedTurnsClient(
        [
            _edit_call_turn(),
            _run_shell_call_turn("python -m pytest -q"),
            _stop_turn("no tests"),
            _stop_turn("final"),
        ]
    )
    console = Console(force_terminal=False, width=200)
    history = FileHistory()
    messages = [{"role": "system", "content": "s"}]

    ok = agent_mod.run_turn(
        console,
        _cfg(tmp_path, test_command="python -m pytest -q"),
        client,
        AutoApprove(files=True, non_interactive=True),  # shell prompt declines
        messages,
        {"input_tokens": 0, "output_tokens": 0},
        "edit it",
        history,
        {},
    )

    assert ok
    assert client.n == 4
    assert any(m.get("content") == agent_mod.TEST_NUDGE for m in messages)


def test_nudge_disabled_for_a_turn_with_nudge_tests_false(tmp_path):
    (tmp_path / "f.py").write_text("x = 1\n")
    client = _ScriptedTurnsClient([_edit_call_turn(), _stop_turn("done")])
    console = Console(force_terminal=False, width=200)
    history = FileHistory()
    messages = [{"role": "system", "content": "s"}]

    ok = agent_mod.run_turn(
        console,
        _cfg(tmp_path, test_command="python -m pytest -q"),
        client,
        AutoApprove(files=True),
        messages,
        {"input_tokens": 0, "output_tokens": 0},
        "review it",
        history,
        {},
        nudge_tests=False,
    )

    assert ok
    assert client.n == 2
    assert not any(m.get("content") == agent_mod.TEST_NUDGE for m in messages)


# --- registration ---


def test_replace_lines_registered_everywhere():
    names = {t["function"]["name"] for t in TOOL_SCHEMAS}
    assert "replace_lines" in names
    assert DANGER_CLASS["replace_lines"] == "risky"
    assert "replace_lines" in EXECUTORS and "replace_lines" in PREVIEWS
    from minni_code.safety import _AUTO_APPROVABLE

    assert "replace_lines" in _AUTO_APPROVABLE
    assert "replace_lines" in agent_mod._SNAPSHOT_TOOLS
