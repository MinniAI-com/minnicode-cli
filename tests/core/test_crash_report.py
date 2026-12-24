"""An unexpected exception outside the turn loop's guards leaves a redacted crash report in
MinniCode's home and one readable line, never a bare traceback."""

import subprocess
import sys

import pytest

from minni_code.core import crashreport


def _boom():
    raise RuntimeError("config broke near nvapi-SECRETsecret123 and sk-or-v1-abcDEF987")


def test_a_crash_writes_a_report_and_exits_1(tmp_path, capsys):
    with pytest.raises(SystemExit) as e:
        crashreport.guard(_boom, home=tmp_path)
    assert e.value.code == 1
    reports = list((tmp_path / "logs").glob("crash-*.txt"))
    assert len(reports) == 1
    text = reports[0].read_text(encoding="utf-8")
    assert "RuntimeError" in text and "MinniCode" in text and "Python" in text
    err = capsys.readouterr().err
    assert str(reports[0]) in err
    assert "minnicode --continue" in err
    assert "Traceback" not in err


def test_keys_never_reach_the_report_or_the_screen(tmp_path, capsys):
    with pytest.raises(SystemExit):
        crashreport.guard(_boom, home=tmp_path)
    (report,) = (tmp_path / "logs").glob("crash-*.txt")
    text = report.read_text(encoding="utf-8") + capsys.readouterr().err
    assert "SECRETsecret123" not in text
    assert "abcDEF987" not in text
    assert "[redacted]" in text


def test_an_exit_passes_straight_through(tmp_path):
    def raise_it():
        raise SystemExit(3)

    with pytest.raises(SystemExit) as e:
        crashreport.guard(raise_it, home=tmp_path)
    assert e.value.code == 3
    assert not (tmp_path / "logs").exists()


def test_ctrl_c_anywhere_stops_cleanly_with_130_and_no_traceback(tmp_path, capsys):
    def raise_it():
        raise KeyboardInterrupt

    with pytest.raises(SystemExit) as e:
        crashreport.guard(raise_it, home=tmp_path)
    assert e.value.code == 130
    err = capsys.readouterr().err
    assert err.strip() == "Stopped."
    assert not (tmp_path / "logs").exists()  # a Ctrl+C is not a crash


def test_the_return_value_passes_through(tmp_path):
    assert crashreport.guard(lambda: 7, home=tmp_path) == 7


def test_only_the_newest_reports_are_kept(tmp_path):
    logs = tmp_path / "logs"
    logs.mkdir()
    for i in range(crashreport.KEEP + 5):
        (logs / f"crash-20260101-0000{i:02d}-x.txt").write_text("old")
    with pytest.raises(SystemExit):
        crashreport.guard(_boom, home=tmp_path)
    assert len(list(logs.glob("crash-*.txt"))) == crashreport.KEEP


def test_a_report_that_cannot_be_written_still_shows_the_error(tmp_path, capsys, monkeypatch):
    def refuse(*a, **kw):
        raise OSError("read-only")

    monkeypatch.setattr(crashreport.atomic, "write_text", refuse)
    with pytest.raises(SystemExit):
        crashreport.guard(_boom, home=tmp_path)
    err = capsys.readouterr().err
    assert "RuntimeError" in err
    assert "SECRETsecret123" not in err


def test_the_cli_entry_point_runs_inside_the_guard(tmp_path, monkeypatch, capsys):
    import minni_code.__main__ as main_mod
    from minni_code.core import config

    monkeypatch.setattr(config, "user_home_dir", lambda: tmp_path)
    monkeypatch.setattr(main_mod, "_main", _boom)
    with pytest.raises(SystemExit) as e:
        main_mod.main()
    assert e.value.code == 1
    assert list((tmp_path / "logs").glob("crash-*.txt"))


def test_a_reader_that_left_early_is_not_a_crash(tmp_path, capsys, monkeypatch):
    """`minnicode --licenses | head -1`: the reader closed the pipe. No message, no report."""

    def raise_it():
        raise BrokenPipeError(32, "Broken pipe")

    monkeypatch.setattr(crashreport, "_stdout_closed", lambda: True)
    monkeypatch.setattr(crashreport.os, "dup2", lambda *a: None)
    with pytest.raises(SystemExit) as e:
        crashreport.guard(raise_it, home=tmp_path)
    assert e.value.code == 0
    assert capsys.readouterr().err == ""
    assert not (tmp_path / "logs").exists()


def test_a_broken_pipe_of_minnicodes_own_is_still_reported(tmp_path, capsys):
    """Stdout still takes a write, so the pipe that broke was one MinniCode opened."""

    def raise_it():
        raise BrokenPipeError(32, "Broken pipe")

    with pytest.raises(SystemExit) as e:
        crashreport.guard(raise_it, home=tmp_path)
    assert e.value.code == 1
    assert "BrokenPipeError" in capsys.readouterr().err
    assert list((tmp_path / "logs").glob("crash-*.txt"))


def test_the_real_command_ends_quietly_when_its_reader_leaves(tmp_path):
    """The whole path in a real process: read one line of `--licenses`, close the pipe."""
    import os
    import subprocess
    import sys

    env = {**os.environ, "MINNI_CODE_HOME": str(tmp_path), "PYTHONIOENCODING": "utf-8"}
    proc = subprocess.Popen(
        [sys.executable, "-m", "minni_code", "--licenses"],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=env,
    )
    assert proc.stdout.readline().strip()
    proc.stdout.close()
    err = proc.stderr.read().decode("utf-8", "replace")
    proc.stderr.close()
    assert proc.wait(timeout=60) == 0
    assert err == ""
    assert not list(tmp_path.rglob("crash-*.txt"))


@pytest.mark.skipif(sys.platform == "win32", reason="a pipe with no reader fails differently")
def test_output_still_buffered_at_the_end_is_not_an_error_when_the_reader_left():
    """Short output never reaches the pipe before `main` returns: Python wrote it at exit, after
    the guard, and ended with 120. Every way out of `main` is covered."""
    start = (
        "import os, sys\n"
        "from minni_code.core.crashreport import guard\n"
        "r, w = os.pipe(); os.dup2(w, 1); os.close(w); os.close(r)\n"
    )
    for main, code in (
        ("print('x')", 0),
        ("(print('x'), sys.exit(0))", 0),
        ("(print('x'), sys.exit(3))", 3),
    ):
        done = subprocess.run(
            [sys.executable, "-c", f"{start}guard(lambda: {main})"], capture_output=True, text=True
        )
        assert (done.returncode, done.stderr) == (code, ""), main
