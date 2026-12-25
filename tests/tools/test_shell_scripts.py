"""A script the model wrote runs by its path (shell.script_command): MinniCode creates
and runs shell scripts."""

import os
import sys

import pytest

from minni_code.tools import shell
from tests.cases import each_case


def test_a_ps1_runs_through_powershell_with_this_process_policy(tmp_path):
    (tmp_path / "build.ps1").write_text("Write-Output hi")
    command, note = shell.script_command(str(tmp_path), "build.ps1 -Fast", platform="win32")
    assert command.startswith('powershell -NoProfile -ExecutionPolicy Bypass -File "')
    assert command.endswith('build.ps1" -Fast')
    assert "Notepad" in note


def test_powershell_file_gets_the_policy_flag_once(tmp_path):
    (tmp_path / "x.ps1").write_text("")
    command, _ = shell.script_command(str(tmp_path), "powershell -File x.ps1", platform="win32")
    assert command == "powershell -ExecutionPolicy Bypass -File x.ps1"
    kept = "pwsh -ExecutionPolicy RemoteSigned -File x.ps1"
    assert shell.script_command(str(tmp_path), kept, platform="win32") == (kept, "")


def test_a_sh_runs_in_gits_bash_never_wsl(tmp_path, monkeypatch):
    (tmp_path / "run.sh").write_text("echo hi")
    monkeypatch.setattr(shell, "_git_bash", lambda: r"C:\Program Files\Git\bin\bash.exe")
    command, note = shell.script_command(str(tmp_path), "./run.sh a", platform="win32")
    assert command.startswith('"C:\\Program Files\\Git\\bin\\bash.exe" "')
    assert command.endswith('run.sh" a')
    monkeypatch.setattr(shell, "_git_bash", lambda: None)
    assert shell.script_command(str(tmp_path), "./run.sh", platform="win32") == ("./run.sh", "")


def test_wsl_bash_is_never_the_git_bash(tmp_path, monkeypatch):
    git, bash = tmp_path / "Git" / "cmd" / "git.exe", tmp_path / "Git" / "bin" / "bash.exe"
    for program in (git, bash):
        program.parent.mkdir(parents=True)
        program.write_text("")
    monkeypatch.setattr(shell.shutil, "which", lambda name: str(git))
    assert os.path.realpath(shell._git_bash()) == os.path.realpath(bash)
    monkeypatch.setattr(shell, "wsl_launcher", lambda path: True)
    assert shell._git_bash() is None


def _case_test_anything_else_is_left_as_written(tmp_path, command):
    (tmp_path / "build.ps1").write_text("")
    assert shell.script_command(str(tmp_path), command, platform="win32") == (command, "")


def test_anything_else_is_left_as_written(tmp_path):
    each_case(
        _case_test_anything_else_is_left_as_written,
        "command",
        ["missing.ps1", "build.ps1 && echo x", "python build.py", "echo build.ps1"],
        tmp_path=tmp_path,
    )


def test_other_systems_run_scripts_as_written(tmp_path):
    (tmp_path / "build.ps1").write_text("")
    assert shell.script_command(str(tmp_path), "build.ps1", platform="linux") == ("build.ps1", "")


@pytest.mark.skipif(sys.platform != "win32", reason="Windows PowerShell")
def test_run_shell_runs_a_ps1_the_model_wrote(tmp_path):
    (tmp_path / "hi.ps1").write_text('Write-Output "ran $args"')
    result = shell.run_shell(str(tmp_path), "hi.ps1 ok")
    assert "exit code: 0" in result
    assert "ran ok" in result


def test_a_command_with_a_line_break_is_not_run_on_windows(tmp_path, monkeypatch):
    """Nemotron 3 Ultra sent four checks as python -c with the code on several
    lines. cmd.exe ran only `python -c "`, each came back "exit code: 0" with no output, and
    the model reported a fix as checked that nothing had run."""
    from minni_code.tools.fs import ToolError

    code = 'python -c "' + chr(10) + "import sys" + chr(10) + "sys.exit(3)" + chr(10) + '"'
    monkeypatch.setattr(os, "name", "nt")
    with pytest.raises(ToolError) as e:
        shell.run_shell(str(tmp_path), command=code)
    assert "line break" in str(e.value) and "write_file" in str(e.value)
    with pytest.raises(ToolError):
        shell.run_shell(str(tmp_path), command="echo a" + chr(13) + chr(10) + "echo b")
    assert shell._has_line_break("echo a" + chr(10)) is False
    assert shell._has_line_break("echo a && echo b") is False
