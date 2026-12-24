"""MinniCode's icon and name on uv's launchers on Windows (winicon.py). Task Manager
showed uv's `minnicode.exe` with Python's icon and no name. Stamping must keep the bytes uv
appends after the program (its script and Python path: dropping them broke the launcher),
replace uv's own icon and version block, and never leave a launcher half changed."""

import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

from minni_code import workspace
from minni_code.install import winicon, winuv
from tests.cases import each_case

ROOT = Path(__file__).resolve().parent.parent.parent
WINDOWS = sys.platform == "win32"
TAIL = b"PK\x03\x04 uv's script and python path \x00UVSC"


def test_the_packaged_icon_is_an_icon():
    assert len(winicon.icon_entries(winicon.ICON.read_bytes())) >= 1


def test_the_version_block_names_minnicode():
    block = winicon.version_block("0.16.2")
    assert "MinniCode".encode("utf-16-le") in block
    assert "Minni AI Corp.".encode("utf-16-le") in block
    assert "0.16.2".encode("utf-16-le") in block
    assert winicon._numbers("0.16.2") == (0, 16, 2, 0)
    assert winicon._numbers("dev") == (0, 0, 0, 0)


def test_what_is_not_an_icon_or_a_program_is_refused():
    with pytest.raises(ValueError):
        winicon.icon_entries(b"not an icon")
    with pytest.raises(ValueError):
        winicon.image_end(b"MZ but nothing else")


def test_a_missing_launcher_is_left_alone(tmp_path):
    assert winicon.stamp(tmp_path / "minnicode.exe", "1.0.0") == "missing"


@pytest.fixture
def launcher(tmp_path):
    """A real Windows program with bytes appended after it, as uv's launcher has."""
    exe = tmp_path / "minnicode.exe"
    shutil.copy2(sys.executable, exe)
    with open(exe, "ab") as f:
        f.write(TAIL)
    return exe


@pytest.mark.skipif(not WINDOWS, reason="the Windows resource API")
def test_a_launcher_gets_the_icon_and_name_and_keeps_its_appended_bytes(launcher):
    assert not winicon.is_stamped(launcher)
    before = launcher.read_bytes()
    tail = before[winicon.image_end(before) :]  # what python.exe carries, then uv's bytes
    assert tail.endswith(TAIL)
    assert winicon.stamp(launcher, "0.16.2", check=lambda copy: True) == "stamped"
    assert winicon.is_stamped(launcher)
    data = launcher.read_bytes()
    assert data[winicon.image_end(data) :] == tail
    kinds = {(kind, name) for kind, name, _ in winicon.existing(launcher)}
    assert (winicon.RT_GROUP_ICON, 1) in kinds and (winicon.RT_VERSION, 1) in kinds
    groups = [k for k in kinds if k[0] == winicon.RT_GROUP_ICON]
    assert groups == [(winicon.RT_GROUP_ICON, 1)]  # the old icon group is gone, not beside it
    assert not launcher.with_name("minnicode-stamping.exe").exists()
    assert winicon.stamp(launcher, "0.16.2", check=lambda copy: True) == "already"


@pytest.mark.skipif(not WINDOWS, reason="the Windows resource API")
def test_a_copy_that_does_not_start_leaves_the_launcher_as_it_was(launcher):
    before = launcher.read_bytes()
    result = winicon.stamp(launcher, "0.16.2", check=lambda copy: False)
    assert result.startswith("failed")
    assert launcher.read_bytes() == before
    assert not launcher.with_name("minnicode-stamping.exe").exists()


@pytest.mark.skipif(not WINDOWS, reason="the Windows resource API")
def test_a_stamped_program_still_runs(tmp_path):
    exe = tmp_path / "python.exe"
    shutil.copy2(sys._base_executable, exe)  # beside its DLLs it would not run; it is a copy
    for dll in Path(sys._base_executable).parent.glob("*.dll"):
        shutil.copy2(dll, tmp_path / dll.name)
    assert winicon.stamp(exe, "0.16.2", check=lambda copy: True) == "stamped"
    # A copy finds no standard library beside it under the Python install manager's layout
    # (pythoncore-3.14, no registry entry), stamped or not: name it.
    env = {**os.environ, "PYTHONHOME": sys.base_prefix}
    done = subprocess.run([str(exe), "-c", "print('ran')"], capture_output=True, text=True, env=env)
    assert done.stdout.strip() == "ran", done.stderr


# ---- when it runs ---------------------------------------------------------------------------


@pytest.fixture
def uv_tool(tmp_path, monkeypatch):
    tool_dir, bin_dir = tmp_path / "tools", tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "minnicode.exe").write_bytes(b"launcher")
    (bin_dir / "minni.exe").write_bytes(b"launcher")
    monkeypatch.setattr(winicon.sys, "platform", "win32")
    monkeypatch.setattr(workspace, "exempt", lambda: False)
    monkeypatch.delenv("MINNICODE_NO_NOTICES", raising=False)
    monkeypatch.setattr(winicon, "_tool_layout", lambda: (tool_dir, bin_dir / "minnicode.exe"))
    monkeypatch.setattr(winicon, "is_stamped", lambda exe: False)
    calls = []
    return tmp_path / "home", bin_dir, lambda *a, **k: calls.append(a), calls


def test_an_unstamped_launcher_is_stamped_once_every_window_has_closed(uv_tool):
    home, bin_dir, spawn, calls = uv_tool
    now = time.time()
    assert winicon.offer_at_launch(home, spawn=spawn, today=now) is True
    [(files, command, result, label)] = calls
    assert command[:3] == [sys.executable, "-m", "minni_code.install.winicon"]
    assert str(bin_dir / "minnicode.exe") in command and str(bin_dir / "minni.exe") in command
    assert str(bin_dir / "minni-code.exe") not in command  # not installed, not named
    assert bin_dir / "minnicode.exe" in files and label == "icon"
    assert result.name == winicon.RESULT_NAME  # never the update's result file
    # Asked once: the next launches leave it, until RETRY_DAYS have passed.
    assert winicon.offer_at_launch(home, spawn=spawn, today=now + 3600) is False
    assert winicon.offer_at_launch(home, spawn=spawn, today=now + 8 * 86400) is True


def test_nothing_is_left_behind_for_a_rig_a_test_or_another_install(uv_tool, monkeypatch):
    home, _, spawn, calls = uv_tool
    monkeypatch.setattr(workspace, "exempt", lambda: True)
    assert winicon.offer_at_launch(home, spawn=spawn) is False
    monkeypatch.setattr(workspace, "exempt", lambda: False)
    monkeypatch.setenv("MINNICODE_NO_NOTICES", "1")
    assert winicon.offer_at_launch(home, spawn=spawn) is False
    monkeypatch.delenv("MINNICODE_NO_NOTICES")
    monkeypatch.setattr(winicon, "_tool_layout", lambda: None)  # an exe or a source run
    assert winicon.offer_at_launch(home, spawn=spawn) is False
    assert calls == []


def test_a_stamped_launcher_is_left_alone(uv_tool, monkeypatch):
    home, _, spawn, calls = uv_tool
    monkeypatch.setattr(winicon, "is_stamped", lambda exe: True)
    assert winicon.offer_at_launch(home, spawn=spawn) is False and calls == []


def test_the_tool_layout_is_only_minnicodes_uv_tool(tmp_path, monkeypatch):
    python = tmp_path / "uv" / "tools" / "minnicode" / "Scripts" / "python.exe"
    monkeypatch.setattr(winicon.sys, "executable", str(python))
    monkeypatch.setattr(winicon.shutil, "which", lambda name: str(tmp_path / "bin" / name))
    tool_dir, launcher = winicon._tool_layout()
    assert tool_dir == tmp_path / "uv" / "tools" and launcher.name == "minnicode"
    monkeypatch.setattr(
        winicon.sys, "executable", str(tmp_path / ".venv" / "Scripts" / "python.exe")
    )
    assert winicon._tool_layout() is None


def _case_test_the_helper_runs_the_icon_step_only_after_the_install_worked(
    tmp_path, code, then_runs
):
    marker, result = tmp_path / "then.txt", tmp_path / "result.txt"
    command = [sys.executable, "-c", f"raise SystemExit({code})"]
    then = [sys.executable, "-c", f"open(r'{marker}', 'w').write('x')"]
    script = winuv.after_exit_script(
        os.getpid() + 999_999, [tmp_path / "absent.exe"], command, result, "update 9.9.9", then
    )
    subprocess.run(["powershell", "-NoProfile", "-Command", script], timeout=120, check=True)
    assert marker.exists() is then_runs
    assert result.read_text(encoding="utf-8-sig").strip() == f"done update 9.9.9 {code}"


@pytest.mark.skipif(not WINDOWS, reason="the helper is Windows PowerShell")
def test_the_helper_runs_the_icon_step_only_after_the_install_worked(tmp_path):
    each_case(
        _case_test_the_helper_runs_the_icon_step_only_after_the_install_worked,
        "code, then_runs",
        [(0, True), (3, False)],
        tmp_path=tmp_path,
    )


def test_the_move_from_the_exe_stamps_the_new_launchers(monkeypatch):
    seen = []
    monkeypatch.setattr(winicon, "stamp_all", lambda bin_dir, version: seen.append(version))
    source = (ROOT / "src" / "minni_code" / "install" / "winuv.py").read_text(encoding="utf-8")
    assert "winicon.stamp_all(bin_dir, version)" in source


def test_the_old_path_still_stamps_the_launchers():
    """0.21.0 and older end an update with `python -m minni_code.winicon <launchers>` on the
    NEW install, whatever version that is: an old install may skip versions. So the old name
    stays for good and runs the same code as the new one."""
    import minni_code.winicon as old_path

    assert old_path.main is winicon.main
    assert winuv.icon_command(Path("t"), Path("b"))[2] == "minni_code.install.winicon"
    ran = subprocess.run(
        [sys.executable, "-m", "minni_code.winicon"], capture_output=True, text=True, timeout=60
    )
    new = subprocess.run(
        [sys.executable, "-m", "minni_code.install.winicon"],
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert (ran.returncode, ran.stdout, ran.stderr) == (new.returncode, new.stdout, new.stderr)
    assert "No module named" not in ran.stderr
