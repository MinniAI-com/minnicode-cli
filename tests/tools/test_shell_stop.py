"""What MinniCode started stops when MinniCode is stopped (found in a macOS end-to-end test).
Each command runs in its own session, so the terminal's Ctrl+C never reached it: Ctrl+C rolled
the turn back and left `sleep 60` running, even after MinniCode exited. Esc killed it."""

import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

from minni_code.tools import shell
from tests.cases import each_case
from tests.waits import DONE_S

ROOT = Path(__file__).resolve().parent.parent.parent
posix = pytest.mark.skipif(sys.platform == "win32", reason="POSIX signals and process groups")


def alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def wait_for(check, seconds=DONE_S):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        value = check()
        if value:
            return value
        time.sleep(0.05)
    return check()


def pid_in(path: Path):
    try:
        return int(path.read_text().strip() or 0)
    except (OSError, ValueError):
        return 0


def test_any_error_while_waiting_kills_the_command(tmp_path, monkeypatch):
    killed = []
    real = shell._kill_tree
    monkeypatch.setattr(shell, "_kill_tree", lambda p: (killed.append(p.pid), real(p)))
    looks = iter([False])  # before it starts; then, while it runs, the error
    monkeypatch.setattr(shell.interrupt, "interrupted", lambda: next(looks, None) is None and 1 / 0)
    with pytest.raises(ZeroDivisionError):
        shell._run_process(
            f'"{sys.executable}" -c "import time; time.sleep(30)"', str(tmp_path), 20
        )
    assert killed


SCRIPT = """
import sys
from minni_code.cli import stop_signals
from minni_code.tools import shell
stop_signals.install()
root, mode = sys.argv[1], sys.argv[2]
if mode == "background":
    shell.run_shell(root, "sleep 63 & echo $! > pid; wait", background=True)
    import time
    time.sleep(60)
elif mode == "stuck":
    while True:
        try:
            shell.run_shell(root, "sleep 63 & echo $! > pid; wait", timeout=60)
        except BaseException:
            open(root + "/swallowed", "w").close()
else:
    try:
        shell.run_shell(root, "sleep 63 & echo $! > pid; wait", timeout=60)
    finally:
        open(root + "/unwound", "w").close()
"""


def _case_test_a_stopped_minnicode_takes_its_commands_with_it(tmp_path, mode, signum):
    script = tmp_path / "engine.py"
    script.write_text(SCRIPT)
    root = tmp_path / "project"
    root.mkdir()
    env = {**os.environ, "PYTHONPATH": str(ROOT)}
    proc = subprocess.Popen([sys.executable, str(script), str(root), mode], env=env)
    child = 0
    try:
        child = wait_for(lambda: pid_in(root / "pid"), 20)
        assert child
        proc.send_signal(signum)
        assert proc.wait(15) == 128 + signum
        if mode == "stuck":  # something swallowed the stop: the deadline ended it anyway
            assert (root / "swallowed").exists()
            child = pid_in(root / "pid") or child
        if mode == "foreground":
            assert (root / "unwound").exists()  # finally blocks ran: the session is tidied up
        assert wait_for(lambda: not alive(child)), "a command outlived MinniCode"
    finally:
        proc.kill()
        if child and alive(child):
            os.kill(child, signal.SIGKILL)


@posix
def test_a_stopped_minnicode_takes_its_commands_with_it(tmp_path):
    each_case(
        _case_test_a_stopped_minnicode_takes_its_commands_with_it,
        "mode",
        ["foreground", "background", "stuck"],
        "signum",
        [signal.SIGTERM, getattr(signal, "SIGHUP", signal.SIGTERM)],
        tmp_path=tmp_path,
    )


@posix
def test_an_ignored_hangup_stays_ignored(tmp_path):
    # `nohup minnicode -p ...` starts with SIGHUP ignored, and asked for exactly that.
    code = (
        "import signal; from minni_code.cli import stop_signals;"
        "signal.signal(signal.SIGHUP, signal.SIG_IGN); stop_signals.install();"
        "print(signal.getsignal(signal.SIGHUP) == signal.SIG_IGN)"
    )
    env = {**os.environ, "PYTHONPATH": str(ROOT)}
    out = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True)
    assert out.stdout.strip() == "True", out.stderr


CTRL_C = """
import signal, sys
from minni_code.tools import shell
signal.signal(signal.SIGINT, signal.default_int_handler)
root, background = sys.argv[1], sys.argv[2] == "background"
try:
    shell.run_shell(root, "sleep 61 & echo $! > pid; wait", timeout=60, background=background)
except KeyboardInterrupt:
    # MinniCode goes on after a Ctrl+C: the command must be gone while it still runs.
    print("cancelled", len(shell.background_processes()), flush=True)
    sys.stdin.read()
"""


def _case_test_ctrl_c_kills_the_command_and_its_children(tmp_path, mode):
    """In a child process: a Ctrl+C sent inside a test worker can land in another test."""
    script = tmp_path / "engine.py"
    script.write_text(CTRL_C)
    root = tmp_path / "project"
    root.mkdir()
    env = {**os.environ, "PYTHONPATH": str(ROOT)}
    argv = [sys.executable, str(script), str(root), mode]
    pipes = {"stdin": subprocess.PIPE, "stdout": subprocess.PIPE, "text": True}
    proc = subprocess.Popen(argv, env=env, **pipes)
    child = 0
    try:
        child = wait_for(lambda: pid_in(root / "pid"), 20)
        assert child
        proc.send_signal(signal.SIGINT)
        assert proc.stdout.readline().split() == ["cancelled", "0"]
        assert wait_for(lambda: not alive(child)), "the command outlived Ctrl+C"
    finally:
        proc.kill()
        proc.communicate()
        if child and alive(child):
            os.kill(child, signal.SIGKILL)


@posix
def test_ctrl_c_kills_the_command_and_its_children(tmp_path):
    each_case(
        _case_test_ctrl_c_kills_the_command_and_its_children,
        "mode",
        ["foreground", "background"],
        tmp_path=tmp_path,
    )
