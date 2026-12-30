"""The process groups MinniCode started (shell._GROUPS): a finished one is forgotten, so its number,
used again by the system, is never killed."""

import os
import signal
import subprocess
import sys
import time

import pytest

from minni_code.tools import shell
from tests.waits import DONE_S

posix = pytest.mark.skipif(sys.platform == "win32", reason="the Job Object covers Windows")


def alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def gone_soon(pids, seconds: float = 10) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if not any(alive(p) for p in pids):
            return True
        time.sleep(0.1)
    return False


def cleanup(pids) -> None:
    for pid in pids:
        try:
            os.kill(pid, signal.SIGKILL)
        except OSError:
            pass


@posix
def test_a_finished_command_is_forgotten_and_one_that_left_a_child_is_kept(tmp_path, monkeypatch):
    monkeypatch.setattr(shell, "_GROUPS", {})
    code, out, how = shell._run_process("echo hi", str(tmp_path), 30)
    assert (code, how) == (0, "done") and "hi" in out
    assert shell._GROUPS == {}
    code, out, how = shell._run_process("sleep 120 > /dev/null 2>&1 & echo $!", str(tmp_path), 30)
    left = int(out.split()[-1])
    try:
        assert (code, how) == (0, "done") and alive(left)
        assert len(shell._GROUPS) == 1, "the group with sleep still in it was forgotten"
        assert shell.kill_all_groups() == 1
        assert gone_soon([left])
    finally:
        cleanup([left])


def test_kill_all_groups_skips_a_group_found_empty(monkeypatch):
    class Proc:
        def __init__(self, pid, returncode):
            self.pid, self.returncode = pid, returncode

    sent = []
    live = {11, 13}  # 13's leader was reaped, but its group still has members

    def killpg(pid, sig):
        if sig == 0 and pid not in live:
            raise ProcessLookupError(pid)
        sent.append((pid, sig))

    monkeypatch.setattr(os, "killpg", killpg, raising=False)
    monkeypatch.setattr(signal, "SIGKILL", 9, raising=False)
    groups = {11: Proc(11, None), 12: Proc(12, 0), 13: Proc(13, 0)}
    monkeypatch.setattr(shell, "_GROUPS", groups)
    assert shell.kill_all_groups() == 2
    assert [p for p, sig in sent if sig == 9] == [11, 13]  # 12 is empty: its id may be reused
    assert shell._GROUPS == {}


def test_an_emptied_group_is_forgotten_within_seconds(monkeypatch):
    class Proc:
        pid, returncode = 21, 0  # the leader was reaped; whether the group lives is killpg's say

    live = {21}

    def killpg(pid, sig):
        if pid not in live:
            raise ProcessLookupError(pid)

    monkeypatch.setattr(os, "killpg", killpg, raising=False)
    monkeypatch.setattr(shell, "PRUNE_EVERY_S", 0.05)
    monkeypatch.setattr(shell, "_GROUPS", {21: Proc()})
    shell.start_pruning()
    time.sleep(0.2)
    assert 21 in shell._GROUPS  # still has members: kept
    live.clear()  # the last member exited
    deadline = time.monotonic() + DONE_S
    while 21 in shell._GROUPS and time.monotonic() < deadline:
        time.sleep(0.02)
    assert 21 not in shell._GROUPS


@posix
def test_exit_names_what_a_command_left_running_and_stops_nothing(monkeypatch, tmp_path, capfd):
    from minni_code.engine import session_life
    from tests.engine.test_agent_edge_cases import _cfg, _CtrlC, _Recorder

    monkeypatch.setattr(shell, "_GROUPS", {})
    monkeypatch.setattr(session_life, "DirectClient", lambda *a, **k: _Recorder())

    def session(*lines, **how):
        reader = _CtrlC([*lines, "/exit"])
        monkeypatch.setattr(session_life, "InputReader", lambda console, **kw: reader)
        assert session_life.run_session(_cfg(tmp_path), save_sessions=False, **how) == 0
        said = capfd.readouterr()
        return " ".join(said.out.split()), said.err

    assert "Still running" not in session("!echo hi")[0]
    long = "x" * 80
    screen, _ = session("!sleep 120 > /dev/null 2>&1 &", f"!sleep 121 > /dev/null 2>&1 & : {long}")
    first, second = shell.left_running()
    try:
        assert (
            f"Still running: sleep 120 > /dev/null 2>&1 & (to stop it: kill -TERM -{first['pid']})"
            in screen
        )
        assert long not in screen.split("Still running")[1]
        assert f"... (to stop it: kill -TERM -{second['pid']})" in screen
        # A -p run says it too, and beside a JSON result, never in it.
        out, err = session(one_shot="hi", json_output=True)
        assert "Still running" not in out and f"kill -TERM -{first['pid']}" in err
        # The command in the line does what it says, and what was stopped is no longer named.
        os.system(f"kill -TERM -{first['pid']}")
        deadline = time.monotonic() + 10
        while len(shell.left_running()) > 1 and time.monotonic() < deadline:
            time.sleep(0.05)
        assert [left["pid"] for left in shell.left_running()] == [second["pid"]]
    finally:
        shell.kill_all_groups()


@posix
def test_only_a_command_that_is_over_is_named(monkeypatch, tmp_path):
    """Not an MCP server, not a background program (they are stopped), not one that is gone."""
    monkeypatch.setattr(shell, "_GROUPS", {})
    server = subprocess.Popen(["sleep", "120"], start_new_session=True)
    shell.own_group(server)
    try:
        shell._launch("sleep 122", str(tmp_path))
        shell._run_process("sleep 0.1 > /dev/null 2>&1 &", str(tmp_path), 30)
        time.sleep(0.3)
        assert shell.left_running() == []
        assert shell.stop_all_background() == 1
    finally:
        shell.kill_all_groups()
        server.wait(timeout=10)
