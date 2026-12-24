"""No program from the current folder by its bare name on Windows (winpath.py): a cloned
repository that shipped git.exe or gh.cmd ran it when MinniCode called git or gh."""

import os
import shutil
import subprocess
import sys

import pytest

import minni_code  # noqa: F401 - importing the package is what protects the process
from minni_code.core import winpath

windows = pytest.mark.skipif(sys.platform != "win32", reason="Windows searches the current folder")


@windows
def test_the_package_sets_windows_own_switch():
    assert os.environ.get(winpath.VARIABLE) == "1"


@windows
def test_which_does_not_find_a_planted_program_in_the_current_folder(tmp_path, monkeypatch):
    (tmp_path / "minni-planted.cmd").write_text("@echo planted\r\n")
    monkeypatch.chdir(tmp_path)
    assert shutil.which("minni-planted") is None
    assert winpath.which("minni-planted") is None


@windows
def test_a_bare_name_does_not_run_a_planted_exe(tmp_path, monkeypatch):
    shutil.copy(
        os.path.join(os.environ["SystemRoot"], "System32", "whoami.exe"),
        tmp_path / "minni-planted.exe",
    )
    monkeypatch.chdir(tmp_path)
    with pytest.raises(FileNotFoundError):
        subprocess.run(["minni-planted"], capture_output=True, timeout=30)
    # Named by its path it still runs: the user's own `.\build.bat` keeps working.
    done = subprocess.run([str(tmp_path / "minni-planted.exe")], capture_output=True, timeout=30)
    assert done.returncode == 0


@windows
def test_a_shell_command_does_not_run_a_planted_program(tmp_path, monkeypatch):
    (tmp_path / "minni-planted.cmd").write_text("@echo planted\r\n")
    monkeypatch.chdir(tmp_path)
    done = subprocess.run("minni-planted", shell=True, capture_output=True, text=True, timeout=30)
    assert "planted" not in done.stdout


def test_which_finds_a_program_on_path_and_skips_relative_entries(tmp_path, monkeypatch):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    here = tmp_path / "here"
    here.mkdir()
    name = "minni-tool.cmd" if sys.platform == "win32" else "minni-tool"
    for folder in (bin_dir, here):
        target = folder / name
        target.write_text("@echo hi\r\n")
        target.chmod(0o755)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("PATH", os.pathsep.join(["here", ".", "", str(bin_dir)]))
    found = winpath.which("minni-tool")
    assert found is not None and os.path.dirname(found) == str(bin_dir)


def test_a_name_with_a_folder_is_looked_up_as_given(tmp_path):
    name = "minni-tool.cmd" if sys.platform == "win32" else "minni-tool"
    target = tmp_path / name
    target.write_text("@echo hi\r\n")
    target.chmod(0o755)
    assert winpath.which(str(target)) == str(target)
