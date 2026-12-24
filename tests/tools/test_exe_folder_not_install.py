"""MinniCode.exe started from a folder of the user's (Downloads) does not make the projects in that
folder "the folder MinniCode is installed in" (in 0.16.2, %TEMP%\\mc0162walk\\projA
was refused because MinniCode.exe sat in %TEMP%\\mc0162walk). Only the exe and that folder itself
stay off limits (the exe's folder is never a working root, tests/repo/test_root_guardrails.py); a
folder of MinniCode's own (named MinniCode, or the install folder) stays refused whole."""

import sys

from minni_code.tools import fs


def _exe_in(monkeypatch, tmp_path, folder):
    folder.mkdir(parents=True, exist_ok=True)
    exe = folder / "MinniCode.exe"
    exe.write_bytes(b"MZ")
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(exe))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    return exe


def test_a_project_beside_a_downloaded_exe_is_allowed(monkeypatch, tmp_path):
    downloads = tmp_path / "Downloads"
    exe = _exe_in(monkeypatch, tmp_path, downloads)
    project = downloads / "myproj"
    project.mkdir()
    assert fs.refused_location(str(project)) is None
    assert fs.refused_location(str(downloads)) == "the folder MinniCode is installed in"
    assert fs.root_is_allowed(str(project))
    assert fs.refused_location(str(exe)) == "the folder MinniCode is installed in"


def test_minnicodes_own_folder_stays_refused(monkeypatch, tmp_path):
    own = tmp_path / "Tools" / "MinniCode"
    _exe_in(monkeypatch, tmp_path, own)
    assert fs.refused_location(str(own / "anything")) == "the folder MinniCode is installed in"


def test_the_install_folder_stays_refused(monkeypatch, tmp_path):
    _exe_in(monkeypatch, tmp_path, tmp_path / "Downloads")
    install = tmp_path / "local" / "MinniCode"
    install.mkdir(parents=True)
    assert fs.refused_location(str(install / "x")) == "the folder MinniCode is installed in"
