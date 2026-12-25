"""read_output: MinniCode runs a program and watches its output. Before, a run_shell background
launch's output was thrown away ("its output is not captured"), so MinniCode could start a game
but never see what it printed or why it crashed."""

import os
import re
import sys

import pytest

from minni_code.tools import shell
from minni_code.tools.fs import ToolError


@pytest.fixture(autouse=True)
def _stop_everything():
    yield
    shell.stop_all_background()


def _launch(tmp_path, body: str) -> int:
    (tmp_path / "game.py").write_text(body, encoding="utf-8")
    out = shell.run_shell(str(tmp_path), f'"{sys.executable}" game.py', background=True)
    assert out.startswith("started in the background") and "read_output" in out, out
    return int(re.search(r"pid (\d+)", out).group(1))


def test_a_game_that_prints_as_it_runs_is_read_while_it_runs(tmp_path):
    # print() with no flush: to a file Python holds it in a buffer unless told not to.
    pid = _launch(
        tmp_path,
        "import time\nprint('Lap 1')\ntime.sleep(3)\nprint('Lap 2')\ntime.sleep(60)\n",
    )
    first = shell.read_output(str(tmp_path), pid, wait_for="Lap 1", seconds=20)
    assert "still running" in first and "'Lap 1' appeared" in first and "Lap 1" in first
    second = shell.read_output(str(tmp_path), pid, wait_for="lap 2", seconds=20)
    assert "Lap 2" in second and "Lap 1" not in second  # only what is new
    third = shell.read_output(str(tmp_path), pid)
    assert third.endswith("(no new output)")


def test_a_crash_after_the_start_shows_its_traceback(tmp_path):
    pid = _launch(
        tmp_path, "import time\ntime.sleep(3)\nraise RuntimeError('kart fell off the track')\n"
    )
    out = shell.read_output(str(tmp_path), pid, wait_for="never printed", seconds=30)
    assert "ended, exit code 1" in out
    assert "RuntimeError: kart fell off the track" in out
    assert "'never printed' did not appear" in out


def test_words_that_never_come_give_up_after_the_seconds_asked(tmp_path):
    pid = _launch(tmp_path, "import time\ntime.sleep(60)\n")
    out = shell.read_output(str(tmp_path), pid, wait_for="Lap 9", seconds=1)
    assert "still running" in out and "'Lap 9' did not appear within 1s" in out


def test_only_this_sessions_own_launches_are_readable(tmp_path):
    with pytest.raises(ToolError, match="not a background process this session started"):
        shell.read_output(str(tmp_path), os.getpid())


def test_the_output_files_are_gone_when_the_session_ends(tmp_path):
    pid = _launch(tmp_path, "import time\nprint('hi')\ntime.sleep(60)\n")
    path = shell._LOGS[pid]["path"]
    assert os.path.isfile(path)
    shell.stop_all_background()
    assert not os.path.exists(path) and pid not in shell._LOGS


def test_a_crash_on_start_leaves_no_output_file(tmp_path):
    (tmp_path / "game.py").write_text("raise SystemExit('no display')\n", encoding="utf-8")
    before = set(os.listdir(shell._log_dir()))
    out = shell.run_shell(str(tmp_path), f'"{sys.executable}" game.py', background=True)
    assert "exited within" in out and "no display" in out
    assert set(os.listdir(shell._log_dir())) == before


def _refuse_deletes(monkeypatch, times: int) -> list:
    """Windows refuses to delete a file another process has open: the first `times` deletes of
    a background output file are refused, as they are while a stopped program is still ending."""
    real, refused = os.remove, []

    def remove(path, *args, **kwargs):
        if str(path).endswith(".log") and len(refused) < times:
            refused.append(path)
            raise PermissionError(13, "The process cannot access the file", path)
        return real(path, *args, **kwargs)

    monkeypatch.setattr(shell.os, "remove", remove)
    return refused


def test_an_output_file_still_held_when_the_session_ends_is_deleted_once_it_is_free(
    tmp_path, monkeypatch
):
    pid = _launch(tmp_path, "import time\ntime.sleep(60)\n")
    path = shell._LOGS[pid]["path"]
    refused = _refuse_deletes(monkeypatch, 3)
    shell.stop_all_background()
    assert len(refused) == 3 and not os.path.exists(path)


def test_an_output_file_that_stays_held_does_not_keep_the_session_from_ending(
    tmp_path, monkeypatch
):
    _launch(tmp_path, "import time\ntime.sleep(60)\n")
    monkeypatch.setattr(shell, "REMOVE_WAIT_S", 0.2)
    refused = _refuse_deletes(monkeypatch, 10**9)
    shell.stop_all_background()
    tried = len(refused)
    shell.stop_all_background()  # the exit handler's second call has nothing left to wait for
    assert tried > 1 and len(refused) == tried


def test_a_stopped_process_is_waited_for_until_it_has_ended(monkeypatch):
    """On Windows a kill() of a process that is still ending marks it ended, and a wait() after
    that returns at once: its files were still open when they were deleted."""

    class Ending:
        pid, returncode, ended = 4242, None, False

        def kill(self):
            self.returncode = 1

        def wait(self, timeout=None):
            if self.returncode is None:
                self.returncode, self.ended = 1, True
            return self.returncode

    monkeypatch.setattr(shell.subprocess, "run", lambda *a, **k: None)
    monkeypatch.setattr(shell.os, "killpg", lambda *a: None, raising=False)
    proc = Ending()
    shell._kill_tree(proc)
    assert proc.ended
