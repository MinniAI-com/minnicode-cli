"""`minnicode serve` is an app's start command, never the terminal's: it says so in one line and
stops."""

import os
import subprocess
import sys

import pytest

from minni_code import __main__ as entry
from tests import child_env
from tests.cases import each_case

# What a child agent or an app sets does not start it either.
SWITCHES = {
    child_env.CHILD: "f1",
}


def _case_serve_says_whose_it_is(tmp_path, args, env):
    home = tmp_path / "home"
    done = subprocess.run(
        [sys.executable, "-m", "minni_code", *args],
        input='{"type":"hello","protocol":1}\n',
        capture_output=True,
        text=True,
        encoding="utf-8",
        env={**os.environ, "MINNI_CODE_HOME": str(home), **env},
        timeout=60,
    )
    assert done.returncode == 2
    assert done.stderr.strip() == entry.SERVE_REFUSED
    assert done.stdout == "" and not home.exists()  # no protocol, no session, no home made


def test_serve_says_whose_it_is_whatever_is_set(tmp_path):
    each_case(
        _case_serve_says_whose_it_is,
        "args, env",
        [
            (["serve"], {}),
            (["serve", "--control"], SWITCHES),
            (["serve", "--session", "--root", "."], SWITCHES),
        ],
        tmp_path=tmp_path,
    )


def test_every_start_prepares_the_process_before_reading_an_argument(monkeypatch, capsys):
    """The order _main had before prepare() was cut out of it for another entry point to share:
    Ctrl+C, the Mac's PATH, the open files, then the command."""
    done = []
    monkeypatch.setattr(entry, "ctrl_c_on", lambda: done.append("ctrl_c"))
    monkeypatch.setattr(entry, "complete_mac_path", lambda: done.append("path"))
    monkeypatch.setattr(entry, "raise_open_file_limit", lambda: done.append("files"))

    class Args(list):
        def __getitem__(self, at):
            if at == 1:
                done.append("argument")
            return super().__getitem__(at)

    monkeypatch.setattr(sys, "argv", Args(["minnicode", "serve"]))
    with pytest.raises(SystemExit) as stopped:
        entry._main()
    assert stopped.value.code == 2 and capsys.readouterr().err.strip() == entry.SERVE_REFUSED
    assert done[:4] == ["ctrl_c", "path", "files", "argument"]
