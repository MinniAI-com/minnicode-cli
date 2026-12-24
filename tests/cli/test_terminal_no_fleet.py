"""The installed terminal has no fleet and no Safe Room, on Windows and macOS alike, and the test
suite never puts a desktop notice on the screen."""

import subprocess
from io import StringIO
from types import SimpleNamespace

from rich.console import Console

from minni_code.cli import commands
from minni_code.core import notices
from minni_code.engine import agent as agent_mod
from minni_code.safety import child_rules as rules
from tests.cases import each_case


def _case_test_fleet_in_any_terminal_points_at_desktop_with_every_old_switch_set(monkeypatch, kind):
    # MINNICODE_TERMINAL_FLEET used to run /fleet in a development checkout.
    for name in ("MINNICODE_TERMINAL_FLEET", "MINNICODE_DESKTOP", "MINNI_FLEET_ROOM"):
        monkeypatch.setenv(name, "1")
    monkeypatch.setattr("minni_code.install.selfmanage.install_kind", lambda *a, **k: kind)
    for line in ("/fleet", "/fleet add csv export", "/fleet go", "/fleet answer a1 y"):
        out = StringIO()
        session = SimpleNamespace(console=Console(file=out, width=100, force_terminal=False))
        assert commands.handle_command(line, session) is True
        assert out.getvalue() == rules.DESKTOP_ONLY + "\n"
        assert vars(session).keys() == {"console"}  # no fleet was made on the session


def test_fleet_in_any_terminal_points_at_desktop_with_every_old_switch_set(monkeypatch):
    each_case(
        _case_test_fleet_in_any_terminal_points_at_desktop_with_every_old_switch_set,
        "kind",
        ["exe", "uv", "source"],
        monkeypatch=monkeypatch,
    )


def test_no_code_is_left_behind_the_old_switch():
    """Not a function, a name or a string of it in the engine (the split design, 12.7)."""
    from pathlib import Path

    import minni_code

    assert not hasattr(commands, "_fleet") and not hasattr(rules, "terminal_fleet_allowed")
    for path in Path(minni_code.__file__).parent.rglob("*.py"):
        assert "TERMINAL_FLEET" not in path.read_text(encoding="utf-8"), path


def test_a_session_has_no_fleet_of_its_own():
    """A fleet's manager puts itself on the session; the terminal's session names none."""
    from dataclasses import fields

    assert "fleet" not in {f.name for f in fields(commands.SessionState)}


def test_no_notice_starts_a_process_while_the_switch_is_set(monkeypatch):
    started = []
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **k: started.append(a))
    monkeypatch.setenv(notices.NO_NOTICES_ENV, "1")
    assert notices.show_notice("MinniCode fleet", "done") is False
    assert started == []


def test_the_suite_runs_with_the_notice_switch_on():
    import os

    assert os.environ.get(notices.NO_NOTICES_ENV) == "1"  # tests/conftest.py, children inherit it


def test_room_post_stays_out_of_the_general_tool_list():
    assert "room_post" not in [t["function"]["name"] for t in agent_mod.TOOL_SCHEMAS]


def test_the_terminal_points_at_desktop():
    from io import StringIO

    from rich.console import Console

    from minni_code.cli import commands
    from minni_code.cli import input as input_mod

    out = StringIO()

    class Session:
        console = Console(file=out, width=100, force_terminal=False)

    commands.handle_command("/fleet add csv export", Session())
    assert "MinniCode Desktop" in out.getvalue()
    assert "/fleet" not in commands.HELP
    assert "/fleet" not in input_mod.SLASH_COMMANDS
