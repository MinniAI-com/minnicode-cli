"""shell.run_powershell_line: the one PowerShell line /run starts (tests/cli/test_run_command.py).

The terminal's `!` hands its text to cmd.exe, which cannot read a PowerShell line. This starts
PowerShell itself with the line as a single argument, after the same gate every command goes
through. Windows only: off Windows /run offers no PowerShell block.
"""

import os

import pytest

from minni_code.tools import shell
from minni_code.tools.fs import ToolError
from tests.cases import each_case

WINDOWS = os.name == "nt"
windows_only = pytest.mark.skipif(not WINDOWS, reason="PowerShell lines run on Windows")


def _case_test_the_gate_reads_the_line_before_anything_starts(tmp_path, monkeypatch, line, said):
    (tmp_path / ".env").write_text("K=canary\n")
    started = []
    monkeypatch.setattr(shell, "_run_process", lambda *a: started.append(a) or (0, "", "done"))
    with pytest.raises(ToolError) as refused:
        shell.run_powershell_line(str(tmp_path), line)
    assert said in str(refused.value)
    assert started == []


def test_the_gate_reads_the_line_before_anything_starts(tmp_path, monkeypatch):
    each_case(
        _case_test_the_gate_reads_the_line_before_anything_starts,
        "line, said",
        [
            ("Get-Content .env", "secrets file"),
            ("gc .env", "secrets file"),
            ("Get-Content ~/.ssh/id_rsa", "credential"),
            ("Write-Output a\nRemove-Item b", "one line"),
        ],
        tmp_path=tmp_path,
        monkeypatch=monkeypatch,
    )


def test_the_line_is_one_argument_to_powershell_by_its_full_path(tmp_path, monkeypatch):
    """No cmd.exe between, so nothing in the line is quoted, split or expanded on the way."""
    seen = []

    def fake(command, cwd, timeout):
        seen.append((command, cwd))
        return 0, "ok", "done"

    monkeypatch.setattr(shell, "_run_process", fake)
    monkeypatch.setattr(shell, "powershell_host", lambda: r"C:\ps\pwsh.exe")
    # The gate expands $VARs from the environment, and a POSIX shell sets `_` to the program
    # that started this process (/usr/bin/timeout under `timeout 1800 pytest`): not this test's.
    monkeypatch.delenv("_", raising=False)
    line = 'Write-Output "a b" | % { $_ + " & ^ 100% done" }'
    assert shell.run_powershell_line(str(tmp_path), line) == "exit code: 0\nok"
    ((argv, cwd),) = seen
    assert argv[0] == r"C:\ps\pwsh.exe" and argv[-2:] == ["-Command", line]
    assert "-NoProfile" in argv and "-NonInteractive" in argv
    assert cwd == str(tmp_path)


def test_no_powershell_is_said_not_crashed(tmp_path, monkeypatch):
    monkeypatch.setattr(shell, "powershell_host", lambda: None)
    with pytest.raises(ToolError, match="PowerShell was not found"):
        shell.run_powershell_line(str(tmp_path), "Get-Date")


@windows_only
def test_the_host_is_a_full_path_never_a_bare_name():
    host = shell.powershell_host()
    assert host and os.path.isabs(host) and os.path.isfile(host)


@windows_only
def test_a_real_line_runs_in_powershell_in_the_project_folder(tmp_path):
    (tmp_path / "a.txt").write_text("x")
    (tmp_path / "b.txt").write_text("y")
    out = shell.run_powershell_line(
        str(tmp_path), 'Write-Output ("files " + (Get-ChildItem -File | Measure-Object).Count)'
    )
    assert out.startswith("exit code: 0") and "files 2" in out


@windows_only
def test_a_failing_line_reports_its_exit_code(tmp_path):
    assert shell.run_powershell_line(str(tmp_path), "exit 3").startswith("exit code: 3")


def test_colour_codes_in_the_output_are_dropped(tmp_path, monkeypatch):
    """PowerShell 7 colours a table's header even into a pipe; it showed as "[32;1mName"."""
    monkeypatch.setattr(shell, "powershell_host", lambda: "pwsh.exe")
    coloured = "\x1b[32;1mName   \x1b[0m\x1b[32;1m Count\x1b[0m\r\ndocs    3"
    monkeypatch.setattr(shell, "_run_process", lambda *a: (0, coloured, "done"))
    out = shell.run_powershell_line(str(tmp_path), "Get-ChildItem")
    assert "\x1b" not in out and "[32" not in out and "Name    Count" in out
