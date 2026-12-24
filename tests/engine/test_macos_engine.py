"""The engine on macOS: PATH for an app started from the Dock, the Keychain's
command line, notices and the ENVIRONMENT turn's OS line. Driven with a fake platform so they run
on Windows too; a real Mac run is separate."""

import os
import platform as platform_mod
import sys

import pytest

from minni_code import __main__ as main_mod
from minni_code.core import notices
from minni_code.mcp import tokens
from minni_code.memory import loader
from minni_code.tools import fs, shell
from tests.cases import each_case

# ---------------------------------------------------------------- PATH


def test_a_dock_app_path_gets_the_mac_program_folders():
    env = {"PATH": os.pathsep.join(["/usr/bin", "/bin"])}
    added = main_mod.complete_mac_path(env, "darwin", isdir=lambda p: True)
    home_bin = os.path.expanduser("~/.local/bin")
    assert added == [home_bin, "/opt/homebrew/bin", "/usr/local/bin"]
    assert env["PATH"].split(os.pathsep) == ["/usr/bin", "/bin", *added]


def test_a_terminal_path_keeps_its_order_and_gains_nothing_twice():
    order = ["/opt/homebrew/bin", "/usr/bin", "/usr/local/bin", os.path.expanduser("~/.local/bin")]
    env = {"PATH": os.pathsep.join(order)}
    assert main_mod.complete_mac_path(env, "darwin", isdir=lambda p: True) == []
    assert env["PATH"] == os.pathsep.join(order)


def test_only_folders_that_exist_are_added_and_only_on_macos():
    env = {"PATH": "/usr/bin"}
    added = main_mod.complete_mac_path(env, "darwin", isdir=lambda p: p == "/opt/homebrew/bin")
    assert added == ["/opt/homebrew/bin"]
    other = {"PATH": "/usr/bin"}
    assert main_mod.complete_mac_path(other, "linux", isdir=lambda p: True) == []
    assert other == {"PATH": "/usr/bin"}


# ---------------------------------------------------------------- the Keychain


def _case_test_a_key_that_could_break_the_security_command_never_reaches_it(monkeypatch, key):
    calls = []
    monkeypatch.setattr(tokens, "_run", lambda *a: calls.append(a) or (0, ""))
    with pytest.raises(tokens.StoreError):
        tokens._Keychain().put(key, "value")
    assert calls == []


def test_a_key_that_could_break_the_security_command_never_reaches_it(monkeypatch):
    each_case(
        _case_test_a_key_that_could_break_the_security_command_never_reaches_it,
        "key",
        ['mcp/a"b', "mcp/a\nb", "mcp/a\\b", "mcp/a\rb"],
        monkeypatch=monkeypatch,
    )


class FakeSecurity:
    """`security` as MinniCode drives it: `-i` reads one line of at most 4096 bytes, items are
    kept by account, find exits 44 for a missing one. `truncate` cuts what -i stores, as the
    real tool was reported to do past its buffer."""

    def __init__(self, truncate=False):
        self.items, self.calls, self.truncate = {}, [], truncate

    def __call__(self, argv, stdin=""):
        self.calls.append((argv, stdin))
        if argv == ["security", "-i"]:
            line = stdin.rstrip("\n")
            if len(stdin.encode()) > 4096:
                return 1, ""
            account = line.split('-a "', 1)[1].split('"', 1)[0]
            value = bytes.fromhex(line.rsplit("-X ", 1)[1]).decode()
            self.items[account] = value[:-1] if self.truncate else value
            return 0, ""
        account = argv[argv.index("-a") + 1]
        if argv[1] == "find-generic-password":
            return (0, self.items[account] + "\n") if account in self.items else (44, "")
        if argv[1] == "delete-generic-password":
            return (0, "") if self.items.pop(account, None) is not None else (44, "")
        raise AssertionError(argv)


def test_a_normal_key_goes_in_on_stdin_hex_encoded(monkeypatch):
    fake = FakeSecurity()
    monkeypatch.setattr(tokens, "_run", fake)
    tokens._Keychain().put("provider-key/nvidia_api_key", "nvapi-secret")
    writes = [stdin for argv, stdin in fake.calls if argv == ["security", "-i"]]
    assert len(writes) == 1
    assert "nvapi-secret" not in writes[0] and b"nvapi-secret".hex() in writes[0]
    assert tokens._Keychain().get("provider-key/nvidia_api_key") == "nvapi-secret"


def _case_test_a_long_value_is_split_under_the_4096_byte_line(monkeypatch, size):
    fake = FakeSecurity()
    monkeypatch.setattr(tokens, "_run", fake)
    value = ('{"access_token": "' + "a" * size + '", "note": "é"}')[: size + 20]
    keychain = tokens._Keychain()
    keychain.put("mcp/linear", value)
    assert all(len(s.encode()) < 4096 for argv, s in fake.calls if argv == ["security", "-i"])
    assert keychain.get("mcp/linear") == value
    keychain.delete("mcp/linear")
    assert fake.items == {}


def test_a_long_value_is_split_under_the_4096_byte_line(monkeypatch):
    each_case(
        _case_test_a_long_value_is_split_under_the_4096_byte_line,
        "size",
        [1800, 1801, 5000, 20000],
        monkeypatch=monkeypatch,
    )


def test_a_shorter_value_replaces_a_split_one_with_no_parts_left(monkeypatch):
    fake = FakeSecurity()
    monkeypatch.setattr(tokens, "_run", fake)
    keychain = tokens._Keychain()
    keychain.put("mcp/x", "b" * 6000)
    keychain.put("mcp/x", "short")
    assert fake.items == {"mcp/x": "short"}


def test_a_value_the_keychain_cut_short_is_an_error_so_the_file_takes_it(monkeypatch):
    monkeypatch.setattr(tokens, "_run", FakeSecurity(truncate=True))
    with pytest.raises(tokens.StoreError, match="different value"):
        tokens._Keychain().put("mcp/x", "token-value")


def test_the_split_never_cuts_a_character():
    parts = tokens._split("é" * 1000, 1801)
    assert "".join(parts) == "é" * 1000
    assert all(len(p.encode()) <= 1801 for p in parts)


# ---------------------------------------------------------------- the open-file limit


class FakeResource:
    RLIMIT_NOFILE, RLIM_INFINITY = 8, -1

    def __init__(self, soft, hard):
        self.limits, self.set_to = (soft, hard), None

    def getrlimit(self, which):
        return self.limits

    def setrlimit(self, which, limits):
        self.set_to = limits


def test_the_mac_open_file_limit_is_raised_from_256():
    fake = FakeResource(256, FakeResource.RLIM_INFINITY)
    assert main_mod.raise_open_file_limit("darwin", fake) == 10240
    assert fake.set_to == (10240, FakeResource.RLIM_INFINITY)


def test_the_open_file_limit_never_passes_the_hard_limit_or_lowers_a_high_one():
    low_hard = FakeResource(256, 4096)
    assert main_mod.raise_open_file_limit("darwin", low_hard) == 4096
    high = FakeResource(65536, FakeResource.RLIM_INFINITY)
    assert main_mod.raise_open_file_limit("darwin", high) is None and high.set_to is None
    assert main_mod.raise_open_file_limit("linux", FakeResource(256, 4096)) is None


# ---------------------------------------------------------------- notices


def test_a_mac_notice_keeps_accents_and_escapes_quotes():
    argv, env, stdin = notices.notice_command('Run "café" done', "line1\nline2\x01", "darwin")
    script = argv[2]
    assert argv[:2] == ["osascript", "-e"] and env is None and stdin is None
    assert "café" in script and "\\u00e9" not in script
    assert '\\"café\\"' in script
    assert "\\n" not in script and "\\u0001" not in script


# ---------------------------------------------------------------- the OS line


def test_the_model_is_told_macos_and_its_bsd_tools(monkeypatch):
    monkeypatch.setattr(platform_mod, "system", lambda: "Darwin")
    monkeypatch.setattr(platform_mod, "release", lambda: "25.1.0")
    monkeypatch.setattr(platform_mod, "mac_ver", lambda: ("26.1", ("", "", ""), "arm64"))
    system, shell = loader.os_and_shell()
    assert system.startswith("macOS 26.1") and "sed -i ''" in system and "Darwin" not in system
    assert shell == "/bin/sh"


# ---------------------------------------------------------------- the shell gate (round 3)


def _case_test_macos_machine_commands_are_refused(tmp_path, command):
    why = shell.command_escape_reason(str(tmp_path), command)
    assert why and "changes the machine" in why, (command, why)


def test_macos_machine_commands_are_refused(tmp_path):
    each_case(
        _case_test_macos_machine_commands_are_refused,
        "command",
        [
            "osascript -e 'tell application \"Finder\" to quit'",
            "security find-generic-password -s MinniCode -w",
            "defaults write com.apple.finder AppleShowAllFiles YES",
            "xattr -d com.apple.quarantine ./tool",
            "spctl --master-disable",
            "csrutil disable",
            "/usr/bin/osascript -e beep",
            "echo hi && security dump-keychain",
        ],
        tmp_path=tmp_path,
    )


def _case_test_open_is_a_launcher_like_start(tmp_path, command):
    why = shell.command_escape_reason(str(tmp_path), command)
    assert why and "launches another program" in why and "background true" in why


def test_open_is_a_launcher_like_start(tmp_path):
    each_case(
        _case_test_open_is_a_launcher_like_start,
        "command",
        ["open index.html", "open -a Terminal x.command", "xdg-open x"],
        tmp_path=tmp_path,
    )


def _case_test_ordinary_mac_commands_still_pass_the_gate(tmp_path, command):
    assert shell.command_escape_reason(str(tmp_path), command) is None


def test_ordinary_mac_commands_still_pass_the_gate(tmp_path):
    each_case(
        _case_test_ordinary_mac_commands_still_pass_the_gate,
        "command",
        ["python -m pytest -q", "git status", "ls -la", "sed -i '' s/a/b/ f"],
        tmp_path=tmp_path,
    )


def test_protected_paths_match_in_any_case_on_macos(monkeypatch):
    monkeypatch.setattr(sys, "platform", "darwin")
    fs.configure_protected(["secrets/**", "config/prod.yml"])
    try:
        assert fs.is_protected_path("Secrets/keys.txt")
        assert fs.is_protected_path("CONFIG/Prod.yml")
        assert not fs.is_protected_path("src/app.py")
        monkeypatch.setattr(sys, "platform", "linux")
        assert not fs.is_protected_path("Secrets/keys.txt")
        assert fs.is_protected_path("secrets/keys.txt")
    finally:
        fs.configure_protected([])


def test_unsaved_files_match_in_any_case_on_macos(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "platform", "darwin")
    fs.set_unsaved(str(tmp_path), ["src/App.py"])
    try:
        with pytest.raises(fs.ToolError, match="unsaved"):
            fs._refuse_unsaved("src/app.py", str(tmp_path / "src" / "app.py"))
    finally:
        fs.set_unsaved(str(tmp_path), [])


def test_an_empty_mac_version_still_names_macos(monkeypatch):
    monkeypatch.setattr(platform_mod, "system", lambda: "Darwin")
    monkeypatch.setattr(platform_mod, "release", lambda: "25.1.0")
    monkeypatch.setattr(platform_mod, "mac_ver", lambda: ("", ("", "", ""), ""))
    system, _ = loader.os_and_shell()
    assert system.startswith("macOS (Darwin 25.1.0)")
