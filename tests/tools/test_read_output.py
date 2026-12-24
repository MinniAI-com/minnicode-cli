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
