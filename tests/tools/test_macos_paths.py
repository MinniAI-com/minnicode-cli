"""macOS paths in the refused-folder rules.

The rules run on every OS, so these tests drive the macOS branches through their pure helpers
and monkeypatched inputs; a real Mac run is separate."""

import os
import sys

from minni_code.tools import fs


def _real(path) -> str:
    return os.path.normcase(os.path.realpath(str(path)))


def test_macos_system_folders_are_listed_only_on_macos():
    assert fs._darwin_system_dirs("darwin") == ("/System", "/Library", "/Applications")
    assert fs._darwin_system_dirs("linux") == ()
    assert fs._darwin_system_dirs("win32") == ()


def test_only_the_macos_temp_shape_is_carved_out():
    assert fs._darwin_temp("/private/var/folders/x1/abc123/T") is not None
    assert fs._darwin_temp("/private/var/folders/x1/abc123/T/") is not None
    for other in ("/private/var/folders/", "/private/var/db", "/etc", "/tmp", "/private/etc"):
        assert fs._darwin_temp(other) is None, other


def test_a_file_in_the_user_temp_is_allowed_inside_a_refused_folder(tmp_path, monkeypatch):
    system = tmp_path / "var"
    temp = system / "folders" / "x1" / "T"
    temp.mkdir(parents=True)
    monkeypatch.setattr(fs, "_refused_roots", lambda: (_real(system),))
    monkeypatch.setattr(fs, "_user_temp", lambda: _real(temp))
    assert fs.refused_location(str(temp / "pytest-1" / "a.txt")) is None
    assert fs.refused_location(str(system / "db" / "dslocal")) == fs.SYSTEM_FOLDER


def test_no_temp_carve_out_means_the_system_folder_stays_refused(tmp_path, monkeypatch):
    system = tmp_path / "var"
    (system / "folders").mkdir(parents=True)
    monkeypatch.setattr(fs, "_refused_roots", lambda: (_real(system),))
    monkeypatch.setattr(fs, "_user_temp", lambda: None)
    assert fs.refused_location(str(system / "folders" / "x1" / "T")) == fs.SYSTEM_FOLDER


def test_the_temp_carve_out_never_opens_minnicode_home(tmp_path, monkeypatch, isolated_home):
    monkeypatch.setattr(fs, "_user_temp", lambda: _real(isolated_home.parent))
    assert fs.refused_location(str(isolated_home / "config.json")) is not None


def test_the_uv_tool_install_is_minnicode_s_install_folder(tmp_path, monkeypatch):
    tool = tmp_path / ".local" / "share" / "uv" / "tools" / "minnicode"
    tool.mkdir(parents=True)
    assert fs._uv_tool_dir(str(tool)) == os.path.normpath(str(tool))
    assert fs._uv_tool_dir(str(tmp_path / "project" / ".venv")) is None
    monkeypatch.setattr(sys, "prefix", str(tool))
    assert _real(tool) in fs._install_dirs()
    assert fs.refused_location(str(tool / "lib" / "site.py")) == (
        "the folder MinniCode is installed in"
    )
    assert not fs.root_is_allowed(str(tool))


def test_the_macos_keychains_folder_is_a_credential_folder(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    keychain = tmp_path / "Library" / "Keychains" / "login.keychain-db"
    reason = fs.refused_location(str(keychain))
    assert reason is not None and "Keychains" in reason
    assert fs.refused_location(str(tmp_path / "Library" / "Caches" / "x")) is None


def test_macos_paths_compare_without_case(monkeypatch):
    monkeypatch.setattr(sys, "platform", "darwin")
    system = os.path.join(os.sep, "System")
    assert fs._inside(os.path.join(os.sep, "system", "library"), system)
    assert fs._inside(os.path.join(os.sep, "SYSTEM"), system)
    assert not fs._inside(os.path.join(os.sep, "systemd"), system)
    assert fs._fold("/Users/A/.SSH") == "/users/a/.ssh"
    assert fs._fold("/Users/A/.SSH", "linux") == "/Users/A/.SSH"
    monkeypatch.setattr(sys, "platform", "linux")
    assert not fs._inside(os.path.join(os.sep, "system", "library"), system)


def test_a_secret_name_in_another_case_is_still_secret_on_every_system(monkeypatch):
    # On Linux `.ENV` is another file than `.env`, and may hold keys all the same.
    for platform in ("darwin", "linux", "win32"):
        monkeypatch.setattr(sys, "platform", platform)
        for name in (".ENV", ".Env", "ID_RSA", "Credentials.JSON"):
            assert fs.is_secret_path(name) == fs.is_secret_path(name.lower()), name
        assert fs.is_secret_path(".ENV")
        assert not fs.is_secret_path("README.MD")


def test_the_keychains_rule_holds_in_any_case_on_macos(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    assert fs.refused_location(str(tmp_path / "library" / "KEYCHAINS" / "x")) is not None
