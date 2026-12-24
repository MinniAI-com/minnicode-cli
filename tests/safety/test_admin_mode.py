"""Admin mode (src/minni_code/safety/admin.py): off by default, user-only, opens the system folders
and machine commands, keeps credential folders and MinniCode's home refused, and makes Windows' UAC
prompt the one approval for an elevated run_shell."""

import os
import subprocess
import sys

import pytest

from minni_code import safety
from minni_code.core import config as config_module
from minni_code.safety import admin
from minni_code.tools import fs, shell
from minni_code.tools.fs import ToolError

_PLATFORM = sys.platform


def _set(value):
    """Save the setting on this computer's own platform: config's file lock picks msvcrt or
    fcntl by sys.platform, which the tests below set to win32 on every OS (on Linux the save
    imported msvcrt there)."""
    faked, sys.platform = sys.platform, _PLATFORM
    try:
        admin.set_on(value)
    finally:
        sys.platform = faked


@pytest.fixture
def admin_on():
    _set(True)
    yield
    _set(False)


def test_admin_mode_is_off_by_default_and_user_only():
    assert admin.on() is False
    assert "admin_mode" in config_module.USER_ONLY_KEYS


def test_the_setting_is_read_live_from_the_users_config():
    admin.set_on(True)
    assert admin.on() is True
    admin.set_on(False)
    assert admin.on() is False


@pytest.mark.skipif(not os.environ.get("WINDIR"), reason="Windows folders")
def test_system_folders_open_only_in_admin_mode(admin_on):
    windir = os.environ["WINDIR"]
    assert fs.refused_location(os.path.join(windir, "System32", "drivers", "etc", "hosts")) is None
    admin.set_on(False)
    assert fs.refused_location(os.path.join(windir, "System32")) == fs.SYSTEM_FOLDER


def test_credential_folders_and_minnicodes_home_stay_refused_in_admin_mode(admin_on):
    home = os.path.expanduser("~")
    for name in (".ssh", ".aws", ".gnupg"):
        assert fs.refused_location(os.path.join(home, name, "x")), name
    assert fs.refused_location(str(config_module.user_home_dir() / "config.json"))


def test_machine_commands_and_the_registry_pass_the_gate_only_in_admin_mode(tmp_path, admin_on):
    for command in ("sc query", "reg query HKLM\\Software", "schtasks /query"):
        shell.check_command(str(tmp_path), command)
    admin.set_on(False)
    for command in ("sc query", "reg query HKLM\\Software"):
        with pytest.raises(ToolError):
            shell.check_command(str(tmp_path), command)


def test_admin_mode_never_opens_a_secrets_file(tmp_path, admin_on):
    (tmp_path / ".env").write_text("X=1")
    with pytest.raises(ToolError):
        shell.check_command(str(tmp_path), "type .env")


def test_an_admin_run_is_refused_while_admin_mode_is_off(tmp_path):
    with pytest.raises(ToolError) as e:
        shell.run_shell(str(tmp_path), "echo hi", admin=True)
    assert "Admin mode is off" in str(e.value)


def test_an_admin_run_cannot_go_to_the_background(tmp_path, admin_on, monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    with pytest.raises(ToolError):
        shell.run_shell(str(tmp_path), "echo hi", admin=True, background=True)


def test_windows_prompt_is_the_only_approval_for_an_admin_run(admin_on, monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    args = {"command": "sc query", "admin": True}
    assert safety.admin_run(args)
    assert not safety.admin_run({"command": "sc query"})
    assert not safety.admin_run({**args, "background": True})
    _set(False)
    assert not safety.admin_run(args)


def test_the_elevated_run_reads_back_the_output(tmp_path, admin_on, monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    seen = {}

    def fake_run(argv, **kw):
        seen["argv"] = argv
        script = argv[-1].split("'\"")[1].split("\"'")[0]
        body = open(script, encoding="utf-8").read()
        out = body.split('call :run > "')[1].split('"')[0]
        with open(out, "w", encoding="utf-8") as f:
            f.write("SERVICE_NAME: x\n")
        return subprocess.CompletedProcess(argv, 0)

    monkeypatch.setattr(shell.subprocess, "run", fake_run)
    result = shell.run_shell(str(tmp_path), "sc query", admin=True)
    assert "-Verb RunAs" in seen["argv"][-1]
    assert result.startswith("(ran as administrator)\nexit code: 0")
    assert "SERVICE_NAME" in result


def test_a_declined_uac_prompt_runs_nothing(tmp_path, admin_on, monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(
        shell.subprocess, "run", lambda argv, **kw: subprocess.CompletedProcess(argv, 1223)
    )
    assert shell.run_shell(str(tmp_path), "sc query", admin=True) == shell.ADMIN_DECLINED


def test_the_elevated_script_changes_into_the_folder_and_keeps_the_exit_code():
    text = shell.elevated_script("echo hi", r"C:\proj", r"C:\t\out.txt")
    assert 'cd /d "C:\\proj"' in text
    assert 'call :run > "C:\\t\\out.txt" 2>&1' in text
    assert text.count("exit /b %ERRORLEVEL%") == 2
