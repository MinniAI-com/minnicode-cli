"""`minnicode --version` and `--help` answer without loading the agent (the entry module used to
import the agent, rich and httpx first, so `--version` took about a second against 48 ms for bare
Python)."""

import os
import subprocess
import sys

HEAVY = ("minni_code.engine.agent", "minni_code.cli.commands", "minni_code.cli.ui", "rich", "httpx")


def _run(code: str, tmp_path) -> str:
    env = {
        **os.environ,
        "MINNI_CODE_HOME": str(tmp_path / "home"),
        "MINNI_CODE_TOKEN_STORE": "file",
    }
    out = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, env=env, timeout=60
    )
    assert out.returncode == 0, out.stderr
    return out.stdout.strip()


def test_version_prints_one_line_and_loads_nothing_heavy(tmp_path):
    out = _run(
        "import sys, contextlib, io\n"
        "sys.argv = ['minnicode', '--version']\n"
        "from minni_code import __main__ as m\n"
        "buf = io.StringIO()\n"
        "try:\n"
        "    with contextlib.redirect_stdout(buf):\n"
        "        m._main()\n"
        "except SystemExit:\n"
        "    pass\n"
        f"print(buf.getvalue().strip() + '|' + ','.join(x for x in {HEAVY!r} if x in sys.modules))",
        tmp_path,
    )
    line, heavy = out.rsplit("|", 1)
    assert line.startswith("MinniCode ") and "\n" not in line
    assert heavy == ""


def test_older_callers_still_reach_the_session_helpers_through_the_entry_module():
    from minni_code import __main__ as entry
    from minni_code.core import config
    from minni_code.engine import sessions
    from minni_code.engine.session_life import run_session

    assert entry.config_module is config and entry.sessions is sessions
    assert entry.run_session is run_session and entry.load_config is config.load_config


def test_help_names_every_command_and_fits_80_columns(monkeypatch):
    """--help used to name 6 of the 14 commands; login, account, diagnose and report were only
    in the README."""
    from minni_code import __main__ as entry
    from minni_code.cli.workspace_cli import SUBCOMMANDS

    monkeypatch.setenv("COLUMNS", "80")
    text = entry.build_parser().format_help()
    epilog = text.split("Other commands:", 1)[1]
    for command in SUBCOMMANDS:
        assert command in epilog, command
    assert max(len(line) for line in text.splitlines()) <= 80
