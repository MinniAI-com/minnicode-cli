"""run_shell(background=true): "make an app and open it" had no way through.
`start` is refused by the gate and `python app.py` blocked the session until the window was
closed. A background launch returns at once, keeps running, and reports a crash on start."""

import os
import re
import subprocess
import sys
import time

import pytest

from minni_code.tools import shell
from minni_code.tools.fs import ToolError
from tests.cases import each_case
from tests.waits import DONE_S


def _kill(pid: int) -> None:
    if sys.platform == "win32":
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(pid)], capture_output=True)
    else:
        try:
            os.killpg(pid, 9)
        except OSError:
            pass


def _alive(pid: int) -> bool:
    if sys.platform == "win32":
        out = subprocess.run(
            ["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"],
            capture_output=True,
            text=True,
        ).stdout
        return f'"{pid}"' in out
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def test_a_long_running_app_starts_and_the_call_returns_at_once(tmp_path):
    (tmp_path / "app.py").write_text("import time\ntime.sleep(30)\n", encoding="utf-8")
    started = time.monotonic()
    out = shell.run_shell(str(tmp_path), f'"{sys.executable}" app.py', background=True)
    took = time.monotonic() - started
    pid = int(re.search(r"pid (\d+)", out).group(1))
    try:
        assert out.startswith("started in the background")
        assert "look with this pid" in out  # the model is told it can see the window
        assert took < shell.LAUNCH_GRACE_S + 3  # not the 30 s the app runs for
        assert _alive(pid)
    finally:
        _kill(pid)


def test_a_crash_on_start_is_reported_with_its_output(tmp_path):
    (tmp_path / "app.py").write_text("raise SystemExit('no display here')\n", encoding="utf-8")
    out = shell.run_shell(str(tmp_path), f'"{sys.executable}" app.py', background=True)
    assert out.startswith("exited within")
    assert "exit code: 1" in out
    assert "no display here" in out


def test_the_flag_also_arrives_as_text_from_a_model(tmp_path):
    (tmp_path / "app.py").write_text("print('hi')\n", encoding="utf-8")
    out = shell.run_shell(str(tmp_path), f'"{sys.executable}" app.py', background="true")
    assert out.startswith("exited within") and "hi" in out


def test_a_background_launch_passes_the_same_gate(tmp_path):
    with pytest.raises(ToolError):
        shell.run_shell(str(tmp_path), "start notepad.exe", background=True)
    system_file = "%WINDIR%\\x.py" if os.name == "nt" else "/etc/x.py"
    with pytest.raises(ToolError):
        shell.run_shell(str(tmp_path), f"python {system_file}", background=True)


# ---- a lone file path opens it with its default app (an HTML calculator, an image) -----------


@pytest.fixture
def opened(monkeypatch):
    seen = []
    if sys.platform == "win32":
        monkeypatch.setattr(shell.os, "startfile", lambda p: seen.append(p), raising=False)
    else:
        monkeypatch.setattr(shell.subprocess, "Popen", lambda cmd, **kw: seen.append(cmd[1]))
    return seen


def test_a_project_file_opens_with_its_default_app(tmp_path, opened):
    (tmp_path / "calculator.html").write_text("<html></html>", encoding="utf-8")
    assert shell.run_shell(str(tmp_path), "calculator.html", background=True) == (
        "opened calculator.html with its default app"
    )
    assert opened == [os.path.realpath(tmp_path / "calculator.html")]


def test_a_quoted_path_in_a_subfolder_opens_too(tmp_path, opened):
    (tmp_path / "web").mkdir()
    (tmp_path / "web" / "my page.html").write_text("x", encoding="utf-8")
    shell.run_shell(str(tmp_path), '"web/my page.html"', background=True)
    assert len(opened) == 1


def _case_test_anything_but_a_passive_file_is_refused(tmp_path, opened, name):
    # An allowlist: a .py opens in the Python launcher, so a list of what runs is never
    # complete.
    (tmp_path / name).write_text("x", encoding="utf-8")
    with pytest.raises(ToolError, match="could run it"):
        shell.run_shell(str(tmp_path), name, background=True)
    assert opened == []


def test_anything_but_a_passive_file_is_refused(tmp_path, opened):
    each_case(
        _case_test_anything_but_a_passive_file_is_refused,
        "name",
        ["run.bat", "tool.exe", "x.ps1", "go.lnk", "a.js", "app.py", "app.pyw", "x.wsc", "noext"],
        tmp_path=tmp_path,
        opened=opened,
    )


def test_a_background_script_is_never_rewritten_into_a_run(tmp_path, opened, monkeypatch):
    # script_command is for a run the model waits on; a lone path in the
    # background stays the passive-file opener above.
    monkeypatch.setattr(shell, "script_command", lambda *a, **k: pytest.fail("rewritten"))
    (tmp_path / "x.ps1").write_text("x", encoding="utf-8")
    with pytest.raises(ToolError, match="could run it"):
        shell.run_shell(str(tmp_path), "x.ps1", background=True)


def test_secrets_and_memory_are_never_opened(tmp_path, opened):
    (tmp_path / ".env").write_text("KEY=1", encoding="utf-8")
    (tmp_path / ".minni_code").mkdir()
    (tmp_path / ".minni_code" / "notes.txt").write_text("x", encoding="utf-8")
    for target in (".env", ".minni_code/notes.txt"):
        with pytest.raises(ToolError):
            shell.run_shell(str(tmp_path), target, background=True)
    assert opened == []


@pytest.mark.skipif(os.name != "nt", reason="WINDIR is a Windows folder")
def test_a_path_in_a_system_folder_is_refused_by_the_gate(tmp_path, opened):
    with pytest.raises(ToolError):
        shell.run_shell(str(tmp_path), "%WINDIR%\\win.ini", background=True)
    assert opened == []


def test_start_stays_refused(tmp_path, opened):
    (tmp_path / "calculator.html").write_text("x", encoding="utf-8")
    with pytest.raises(ToolError, match="launches another program"):
        shell.run_shell(str(tmp_path), 'start "" calculator.html', background=True)


# --- stop_background -------------------------------------------------------------------------

_SLEEPER = f'"{sys.executable}" -c "import time; time.sleep(30)"'


def _wait_gone(proc, seconds=DONE_S) -> bool:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if proc.poll() is not None:
            return True
        time.sleep(0.1)
    return False


def test_stop_background_lists_and_stops_only_its_own_launch(tmp_path):
    out = shell.run_shell(str(tmp_path), _SLEEPER, background=True)
    pid = int(re.search(r"pid (\d+)", out).group(1))
    proc = shell._BACKGROUND[pid]["proc"]
    try:
        assert f"pid {pid}, the shell that runs it" in out
        assert "stop_background with no pid lists" in out
        assert "stop_background with this pid stops it" in out
        assert f"pid {pid}:" in shell.stop_background(str(tmp_path))
        assert shell.stop_background(str(tmp_path), pid).startswith(f"stopped pid {pid}")
        assert _wait_gone(proc)
        assert pid not in [p["pid"] for p in shell.background_processes()]
        assert "no background processes" in shell.stop_background(str(tmp_path))
    finally:
        _kill(pid)
        shell._BACKGROUND.pop(pid, None)


def test_stop_background_refuses_a_pid_it_did_not_start(tmp_path):
    with pytest.raises(ToolError, match="not a background process this session started"):
        shell.stop_background(str(tmp_path), os.getpid())
    with pytest.raises(ToolError, match="pid must be a number"):
        shell.stop_background(str(tmp_path), "abc")


def test_stop_all_background_stops_every_launch_and_counts_them(tmp_path):
    pids = []
    try:
        for name in ("a", "b"):  # two folders: the same command in one folder restarts it
            (tmp_path / name).mkdir()
            out = shell.run_shell(str(tmp_path), _SLEEPER, cwd=name, background=True)
            pids.append(int(re.search(r"pid (\d+)", out).group(1)))
        procs = [shell._BACKGROUND[p]["proc"] for p in pids]
        assert shell.stop_all_background() == 2
        assert all(_wait_gone(p) for p in procs)
        assert shell.background_processes() == []
    finally:
        for pid in pids:
            _kill(pid)
            shell._BACKGROUND.pop(pid, None)


def test_the_same_command_again_restarts_it_and_never_runs_two(tmp_path):
    # "open it again" started the game a second time while the
    # one from two minutes before still ran.
    (tmp_path / "app.py").write_text("import time\ntime.sleep(60)\n", encoding="utf-8")
    (tmp_path / "other.py").write_text("import time\ntime.sleep(60)\n", encoding="utf-8")
    command = f'"{sys.executable}" app.py'
    first = shell.run_shell(str(tmp_path), command, background=True)
    one = int(re.search(r"pid (\d+)", first).group(1))
    other = shell.run_shell(str(tmp_path), f'"{sys.executable}" other.py', background=True)
    kept = int(re.search(r"pid (\d+)", other).group(1))
    two = None
    try:
        assert "still running from before" not in first + other  # a different command stays
        again = shell.run_shell(str(tmp_path), command + " ", background=True)
        two = int(re.search(r"started in the background \(pid (\d+)", again).group(1))
        assert again.startswith(f"The same command was still running from before (pid {one})")
        deadline = time.monotonic() + DONE_S
        while _alive(one) and time.monotonic() < deadline:
            time.sleep(0.1)
        assert not _alive(one) and _alive(two) and _alive(kept)
        running = {p["pid"] for p in shell.background_processes()}
        assert one not in running and {two, kept} <= running
    finally:
        for pid in (one, kept, two):
            if pid:
                _kill(pid)
                shell._BACKGROUND.pop(pid, None)
