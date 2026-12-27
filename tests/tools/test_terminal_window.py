"""run_shell's window: the program runs in a terminal window the person watches, and read_output
reads the same output. Tests never open a window (MINNICODE_NO_NOTICES, set by conftest): the
same helper runs hidden."""

import os
import re
import subprocess
import sys

import pytest

from minni_code.tools import shell, tee_window


@pytest.fixture(autouse=True)
def _stop_everything():
    yield
    shell.stop_all_background()


def _start(tmp_path, body: str) -> tuple:
    (tmp_path / "game.py").write_text(body, encoding="utf-8")
    out = shell.run_shell(str(tmp_path), f'"{sys.executable}" game.py', window=True)
    return out, int(re.search(r"pid (\d+)", out).group(1))


@pytest.mark.skipif(sys.platform != "win32", reason="the window is Windows only for now")
def test_a_window_run_is_read_like_a_background_run(tmp_path):
    out, pid = _start(
        tmp_path, "import time\nprint('Lap 1')\ntime.sleep(3)\nprint('Lap 2')\ntime.sleep(60)\n"
    )
    assert out.startswith("started in a terminal window the person can watch")
    first = shell.read_output(str(tmp_path), pid, wait_for="Lap 2", seconds=30)
    assert "still running" in first and "Lap 1" in first and "Lap 2" in first
    assert shell.stop_background(str(tmp_path), pid).endswith("and closed its terminal window")


@pytest.mark.skipif(sys.platform != "win32", reason="the window is Windows only for now")
def test_a_crash_in_a_window_is_read_with_its_exit_code(tmp_path):
    out, pid = _start(tmp_path, "import time\ntime.sleep(3)\nraise SystemExit('kart crashed')\n")
    got = shell.read_output(str(tmp_path), pid, wait_for="never", seconds=30)
    assert "ended, exit code 1" in got and "kart crashed" in got


@pytest.mark.skipif(sys.platform != "win32", reason="the window is Windows only for now")
def test_a_window_opens_only_outside_tests(tmp_path, monkeypatch):
    seen = []

    class _Fake:
        pid = 4242

        def __init__(self, *args, **kwargs):
            seen.append(kwargs)

        def wait(self, timeout=None):
            raise subprocess.TimeoutExpired("x", timeout)

        def poll(self):
            return None

    monkeypatch.setattr(shell.subprocess, "Popen", _Fake)
    monkeypatch.setattr(shell, "own_group", lambda proc: None)
    monkeypatch.setattr(shell, "_kill_tree", lambda proc: None)
    shell.run_shell(str(tmp_path), "python game.py", window=True)
    assert seen[-1]["creationflags"] & subprocess.CREATE_NO_WINDOW  # conftest: no pop-ups
    monkeypatch.delenv("MINNICODE_NO_NOTICES", raising=False)
    shell.run_shell(str(tmp_path), "python game.py", window=True)
    flags = seen[-1]["creationflags"]
    assert flags & subprocess.CREATE_NEW_CONSOLE and not flags & subprocess.CREATE_NO_WINDOW
    assert seen[-1]["args"][1:3] == ["-m", "minni_code.tools.tee_window"]
    assert seen[-1]["args"][-1] == "python game.py"


def test_where_no_window_can_open_it_says_so_and_runs_in_the_background(tmp_path, monkeypatch):
    monkeypatch.setattr(shell, "window_note", lambda window: "(no window here) ")
    (tmp_path / "game.py").write_text("import time\ntime.sleep(60)\n", encoding="utf-8")
    out = shell.run_shell(str(tmp_path), f'"{sys.executable}" game.py', window=True)
    assert out.startswith("(no window here) started in the background")


def test_the_helper_copies_the_output_and_writes_the_exit_code(tmp_path, capfdbinary):
    log = str(tmp_path / "run.log")
    code = tee_window.main([log, f'"{sys.executable}" -c "print(\'Lap 1\'); raise SystemExit(3)"'])
    assert code == 3
    with open(log, "rb") as f:
        assert b"Lap 1" in f.read()
    with open(tee_window.exit_path(log), encoding="utf-8") as f:
        assert f.read() == "3"
    assert b"Lap 1" in capfdbinary.readouterr().out
    assert os.environ.get("MINNICODE_NO_NOTICES")  # so the helper did not linger 60 s


def test_an_exit_code_not_written_yet_is_no_pass(tmp_path):
    """The helper makes the file, then writes the code. Read in between, a crash was a 0."""
    log = str(tmp_path / "run.log")
    for written, read in (("", None), ("1", 1), ("0", 0)):
        with open(tee_window.exit_path(log), "w", encoding="utf-8") as f:
            f.write(written)
        assert shell._window_exit(log) == read


def test_the_reader_sees_where_it_runs_not_the_models_instructions():
    import io

    from rich.console import Console

    from minni_code.cli import ui

    buf = io.StringIO()
    console = Console(file=buf, width=120, force_terminal=False)
    result = (
        "started in a terminal window the person can watch (pid 5800, the shell that runs it; "
        "it ends when the program ends); it keeps running after this turn. read_output with "
        "this pid reads what it prints."
    )
    ui.print_tool_result(console, result, name="run_shell", args={})
    out = buf.getvalue()
    assert "In a terminal window (pid 5800). It stops when MinniCode exits." in out
    assert "read_output" not in out
