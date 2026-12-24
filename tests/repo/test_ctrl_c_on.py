"""Ctrl+C mid-reply stops the turn under uv's launcher too. The launcher starts Python with Ctrl+C
ignored, so the README's "Ctrl+C mid-turn cancels the turn" did nothing there (3 of 3) while a
direct run stopped. MinniCode turns it back on first thing (__main__.ctrl_c_on). Tests never touch
the real console."""

import pytest

from minni_code import __main__ as entry


class _Kernel32:
    def __init__(self, fail=False):
        self.calls, self.fail = [], fail

    def SetConsoleCtrlHandler(self, routine, add):
        if self.fail:
            raise OSError("no console")
        self.calls.append((routine, add))
        return 1


def test_windows_takes_ctrl_c_again_with_the_default_handler():
    k32 = _Kernel32()
    assert entry.ctrl_c_on(platform="win32", kernel32=k32) is True
    assert k32.calls == [(None, False)]  # NULL, FALSE: stop ignoring Ctrl+C


def test_other_systems_and_a_missing_console_change_nothing():
    k32 = _Kernel32()
    assert entry.ctrl_c_on(platform="darwin", kernel32=k32) is False and k32.calls == []
    assert entry.ctrl_c_on(platform="win32", kernel32=_Kernel32(fail=True)) is False


def test_it_runs_before_anything_else_at_launch(monkeypatch):
    class First(Exception):
        pass

    def first():
        raise First

    monkeypatch.setattr(entry, "ctrl_c_on", first)
    monkeypatch.setattr(entry, "complete_mac_path", lambda: pytest.fail("ran before ctrl_c_on"))
    with pytest.raises(First):
        entry._main()
