import sys

import pytest

from minni_code.tools import shell
from minni_code.tools.fs import ToolError
from tests.cases import each_case


def test_truncation_keeps_the_head_and_the_tail():
    # Errors and test summaries are at the END of a command's output; a
    # head-only cut threw away exactly that and cost a re-run.
    head = "H" * shell.HEAD_OUTPUT_CHARS
    middle = "M" * 10_000
    tail = "T" * (shell.MAX_OUTPUT_CHARS - shell.HEAD_OUTPUT_CHARS)
    out = shell._truncate_output(head + middle + tail)

    assert out.startswith(head)
    assert out.endswith(tail)
    assert "chars omitted from the middle" in out
    assert "M" * 100 not in out


def test_truncation_leaves_short_output_alone():
    assert shell._truncate_output("short") == "short"


def test_run_shell_returns_exit_code_and_output(tmp_path):
    out = shell.run_shell(str(tmp_path), f'"{sys.executable}" -c "print(42)"')

    assert out.startswith("exit code: 0")
    assert "42" in out


def test_run_shell_timeout_is_honoured_and_clamped(tmp_path, monkeypatch):
    seen = {}

    def fake_run(command, cwd, timeout):
        seen["timeout"] = timeout
        return None, "", "timeout"

    monkeypatch.setattr(shell, "_run_process", fake_run)

    out = shell.run_shell(str(tmp_path), "sleep 999", timeout=5000)

    assert seen["timeout"] == shell.MAX_TIMEOUT
    assert f"timed out after {shell.MAX_TIMEOUT}s" in out
    assert "max 600" in out


def test_run_shell_default_timeout_when_omitted(tmp_path, monkeypatch):
    seen = {}

    def fake_run(command, cwd, timeout):
        seen["timeout"] = timeout
        return 0, "", "done"

    monkeypatch.setattr(shell, "_run_process", fake_run)
    shell.run_shell(str(tmp_path), "echo hi", timeout=None)
    assert seen["timeout"] == shell.DEFAULT_TIMEOUT


def test_run_shell_rejects_nonsense_timeout(tmp_path):
    with pytest.raises(ToolError, match="timeout"):
        shell.run_shell(str(tmp_path), "echo hi", timeout="soon")


def _case_test_run_shell_refuses_a_tool_name(tmp_path, command):
    with pytest.raises(ToolError, match="MinniCode tool, not a shell command"):
        shell.run_shell(str(tmp_path), command)


def test_run_shell_refuses_a_tool_name(tmp_path):
    each_case(
        _case_test_run_shell_refuses_a_tool_name,
        "command",
        ["stop_background 24868", "  read_file a.py"],
        tmp_path=tmp_path,
    )


def test_run_shell_still_runs_ordinary_programs(tmp_path):
    assert shell._tool_named("python -c pass") is None
    assert shell._tool_named("git status") is None
