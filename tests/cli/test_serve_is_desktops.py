"""`minnicode serve` is MinniCode Desktop's start command, and no program but Desktop's own runs
it: the terminal says so in one line and stops (the split design, section 12.7)."""

import os
import subprocess
import sys

import pytest

from minni_code import __main__ as entry
from tests.cases import each_case

# What an older Desktop, a child agent or a development checkout set: none of them starts it.
SWITCHES = {
    "MINNICODE_DESKTOP": "1",
    "MINNICODE_TERMINAL_FLEET": "1",
    "MINNI_FLEET_CHILD": "f1",
    "MINNI_FLEET_ROOM": "1",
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
    assert done.stderr.strip() == entry.SERVE_IS_DESKTOPS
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
    """The order _main had before prepare() was cut out of it for Desktop's entry point to share:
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
    assert stopped.value.code == 2 and capsys.readouterr().err.strip() == entry.SERVE_IS_DESKTOPS
    assert done[:4] == ["ctrl_c", "path", "files", "argument"]
