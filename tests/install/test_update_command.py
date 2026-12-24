"""/update: `minnicode update` from inside a session, only when typed."""

import io
from types import SimpleNamespace

from rich.console import Console

from minni_code.cli import commands
from minni_code.cli.commands import HELP, handle_command
from minni_code.cli.input import COMMAND_HINTS, SLASH_COMMANDS
from minni_code.install import selfmanage


def _state():
    console = Console(file=io.StringIO(), force_terminal=False, width=120)
    return SimpleNamespace(console=console)


def _printed(state) -> str:
    return state.console.file.getvalue()


def test_update_runs_the_same_update_as_the_command(monkeypatch):
    calls = []

    def fake_update(**kw):
        calls.append(kw)
        kw["out"]("Updated to 0.10.4. Start MinniCode again to use the new version.")
        return 0

    monkeypatch.setattr(selfmanage, "update", fake_update)
    state = _state()
    assert handle_command("/update", state) is True
    assert len(calls) == 1 and set(calls[0]) == {"out"}  # the latest release, no pinned version
    assert "Updated to 0.10.4" in _printed(state)


def test_update_output_is_printed_as_text_not_markup(monkeypatch):
    monkeypatch.setattr(selfmanage, "update", lambda **kw: kw["out"]("[bold]x[/bold] [Y/n]") or 0)
    state = _state()
    handle_command("/update", state)
    assert "[bold]x[/bold] [Y/n]" in _printed(state)


def test_update_takes_no_arguments_and_then_never_calls_the_service(monkeypatch):
    monkeypatch.setattr(selfmanage, "update", lambda **kw: (_ for _ in ()).throw(AssertionError))
    state = _state()
    handle_command("/update 0.9.0", state)
    assert "usage: /update" in _printed(state)


def test_a_failed_update_does_not_end_the_session(monkeypatch):
    def boom(**kw):
        raise OSError("disk full")

    monkeypatch.setattr(selfmanage, "update", boom)
    state = _state()
    assert handle_command("/update", state) is True
    assert "did not finish" in _printed(state) and "disk full" in _printed(state)


def test_update_is_listed_everywhere_a_command_is():
    assert "/update" in SLASH_COMMANDS and "/update" in COMMAND_HINTS
    assert "\n  /update" in HELP
    assert hasattr(commands, "_update")
