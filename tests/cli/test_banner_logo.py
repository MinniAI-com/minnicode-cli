"""The banner's logo: when the terminal draws it (it was missing in Windows Terminal when it took
over a console Windows started, which sets no WT_SESSION), and never noise elsewhere."""

import io
import os
import sys

import pytest
from rich.console import Console

from minni_code.cli import logo, ui
from tests.cases import each_case

REAL_PROBE = ui._sixel_by_probe  # conftest stands in for it in every other test
WT = (
    r"C:\Program Files\WindowsApps\Microsoft.WindowsTerminal_{}_x64__8wekyb3d8bbwe"
    r"\WindowsTerminal.exe"
)


@pytest.fixture
def no_env(monkeypatch):
    for name in ("WT_SESSION", "TERM_PROGRAM", "MINNI_NO_LOGO"):
        monkeypatch.delenv(name, raising=False)


def _console(**kw):
    kw.setdefault("color_system", "truecolor")
    return Console(file=sys.stdout, force_terminal=True, width=120, **kw)


def _probe(monkeypatch, answer):
    calls = []

    def probe():
        calls.append(1)
        return answer

    monkeypatch.setattr(ui, "_sixel_by_probe", probe)
    return calls


def test_without_the_variables_the_terminal_is_asked_and_its_yes_draws_the_logo(
    monkeypatch, no_env
):
    calls = _probe(monkeypatch, True)
    assert ui.can_draw_images(_console()) is True and calls
    _probe(monkeypatch, False)
    assert ui.can_draw_images(_console()) is False


def test_the_variables_still_answer_at_once_without_asking(monkeypatch, no_env):
    calls = _probe(monkeypatch, False)
    monkeypatch.setenv("WT_SESSION", "x")
    assert ui.can_draw_images(_console()) is True
    monkeypatch.delenv("WT_SESSION")
    monkeypatch.setenv("TERM_PROGRAM", "WezTerm")
    assert ui.can_draw_images(_console()) is True
    assert not calls


def test_no_logo_and_no_question_in_a_pipe_without_colour_or_when_turned_off(monkeypatch, no_env):
    calls = _probe(monkeypatch, True)
    pipe = Console(file=io.StringIO(), width=120)  # not a terminal: minnicode -p, a pipe
    assert ui.can_draw_images(pipe) is False
    assert ui.can_draw_images(_console(no_color=True)) is False
    other_file = Console(file=io.StringIO(), force_terminal=True, color_system="truecolor")
    assert ui.can_draw_images(other_file) is False  # only the real screen is asked
    monkeypatch.setenv("MINNI_NO_LOGO", "1")
    assert ui.can_draw_images(_console()) is False
    assert not calls


def test_a_terminal_that_says_no_gets_a_text_only_banner(monkeypatch, no_env):
    _probe(monkeypatch, False)
    buf = io.StringIO()
    monkeypatch.setattr(sys, "stdout", buf)
    console = Console(force_terminal=True, color_system="truecolor", width=120)
    ui.print_banner(console, "claude", "sonnet", r"C:\MinniCode")
    assert "\x1bP" not in buf.getvalue() and "by Minni AI" in buf.getvalue()
    _probe(monkeypatch, True)
    buf2 = io.StringIO()
    monkeypatch.setattr(sys, "stdout", buf2)
    console = Console(force_terminal=True, color_system="truecolor", width=120)
    ui.print_banner(console, "claude", "sonnet", r"C:\MinniCode")
    assert logo.SIXEL in buf2.getvalue()


def _case_test_windows_terminal_is_known_by_its_program_and_version(image, draws):
    assert ui._is_sixel_windows_terminal(image) is draws


def test_windows_terminal_is_known_by_its_program_and_version():
    each_case(
        _case_test_windows_terminal_is_known_by_its_program_and_version,
        "image, draws",
        [
            (WT.format("1.25.3131.0"), True),
            (WT.format("1.22.10352.0"), True),
            (WT.format("1.21.3231.0"), False),  # before Sixel
            (WT.replace("WindowsTerminal_", "WindowsTerminalPreview_").format("1.24.1.0"), True),
            (r"D:\portable\terminal\WindowsTerminal.exe", True),  # no version in the path
            (r"C:\Windows\System32\conhost.exe", False),
            (WT.format("1.25.3131.0").replace("WindowsTerminal.exe", "OpenConsole.exe"), False),
            (r"C:\Program Files\Microsoft VS Code\Code.exe", False),
        ],
    )


def _case_test_the_device_attributes_reply_is_read_for_4(reply, draws):
    assert ui._da1_says_sixel(reply) is draws


def test_the_device_attributes_reply_is_read_for_4():
    each_case(
        _case_test_the_device_attributes_reply_is_read_for_4,
        "reply, draws",
        [
            (b"\x1b[?62;4;9;22c", True),  # xterm -ti vt340, mlterm, foot, WezTerm
            (b"\x1b[?65;1;4;6c", True),
            (b"\x1b[?62;22c", False),
            (b"\x1b[?1;2c", False),  # a VT100 answer
            (b"\x1b[?64;14c", False),  # 14 is not 4
            (b"", False),  # no answer before the timeout
            (b"garbage", False),
        ],
    )


def test_the_probe_never_raises_and_is_asked_once(monkeypatch):
    calls = []

    def broken():
        calls.append(1)
        raise OSError("no console")

    real = REAL_PROBE.__wrapped__
    monkeypatch.setattr(ui, "_hosted_by_windows_terminal", broken)
    monkeypatch.setattr(ui, "_terminal_answers_sixel", broken)
    assert real() is False and calls
    REAL_PROBE.cache_clear()
    calls.clear()
    assert REAL_PROBE() is False and REAL_PROBE() is False
    assert len(calls) == 1
    REAL_PROBE.cache_clear()


def _case_test_a_real_terminal_is_asked_and_its_answer_read(monkeypatch, answer, draws):
    import pty
    import threading

    leader, follower = pty.openpty()
    stdin = os.fdopen(os.dup(follower), "r")
    stdout = os.fdopen(os.dup(follower), "w")
    monkeypatch.setattr(sys, "stdin", stdin)
    monkeypatch.setattr(sys, "stdout", stdout)

    def terminal():
        if os.read(leader, 16) == b"\x1b[c":
            os.write(leader, answer)

    t = threading.Thread(target=terminal, daemon=True)
    t.start()
    try:
        assert ui._terminal_answers_sixel() is draws
    finally:
        t.join(1)
        for f in (stdin, stdout):
            f.close()
        os.close(leader)
        os.close(follower)


@pytest.mark.skipif(sys.platform == "win32", reason="a POSIX pseudo-terminal")
def test_a_real_terminal_is_asked_and_its_answer_read(monkeypatch):
    each_case(
        _case_test_a_real_terminal_is_asked_and_its_answer_read,
        "answer, draws",
        [(b"\x1b[?62;4;22c", True), (b"\x1b[?62;22c", False)],
        monkeypatch=monkeypatch,
    )


@pytest.mark.skipif(sys.platform == "win32", reason="a POSIX pseudo-terminal")
def test_a_terminal_that_never_answers_costs_the_timeout_only(monkeypatch):
    import pty
    import time

    leader, follower = pty.openpty()
    stdin = os.fdopen(os.dup(follower), "r")
    stdout = os.fdopen(os.dup(follower), "w")
    monkeypatch.setattr(sys, "stdin", stdin)
    monkeypatch.setattr(sys, "stdout", stdout)
    started = time.monotonic()
    try:
        assert ui._terminal_answers_sixel() is False
        assert time.monotonic() - started < ui._DA1_TIMEOUT_S + 0.5
    finally:
        for f in (stdin, stdout):
            f.close()
        os.close(leader)
        os.close(follower)


def test_no_question_without_a_terminal_at_both_ends(monkeypatch):
    if sys.platform == "win32":
        pytest.skip("POSIX only; Windows asks who owns the console window")
    monkeypatch.setattr(sys, "stdin", io.StringIO())
    assert ui._terminal_answers_sixel() is False


@pytest.mark.skipif(sys.platform != "win32", reason="Windows console")
def test_on_windows_a_console_with_no_window_is_not_windows_terminal(monkeypatch):
    import ctypes

    class NoWindow:
        def __init__(self):
            self.GetConsoleWindow = lambda: None

    real = ctypes.WinDLL
    monkeypatch.setattr(
        ctypes, "WinDLL", lambda name, **kw: NoWindow() if name == "kernel32" else real(name, **kw)
    )
    assert ui._hosted_by_windows_terminal() is False


def test_the_logo_is_the_minni_labs_mark():
    # The company logo, not the MinniCode desktop icon.
    assert "Minni AI" in logo.__doc__


# --- without the image --------------------------------------------------------------------


def test_without_the_image_the_text_starts_at_the_card_edge(monkeypatch):
    # Card B has no wordmark: with no image the rows start 2 columns in.
    monkeypatch.setattr(ui, "can_draw_images", lambda console: False)
    console = Console(file=io.StringIO(), force_terminal=True, width=100, record=True)
    ui._print_banner_box(console, "/Users/me/project", "Model name")
    out = console.export_text()
    assert "\u2502  Low-cost, open-model coding agent by Minni AI" in out and "Corp" not in out


def test_the_cursor_position_warning_is_never_printed():
    from prompt_toolkit.application import Application

    import minni_code.cli.input  # noqa: F401 (quiets it on import)

    assert Application.cpr_not_supported_callback(object()) is None


def test_inline_code_in_a_reply_is_in_the_theme_not_teal():
    from rich.markdown import Markdown

    console = Console(file=io.StringIO(), force_terminal=True, color_system="truecolor")
    with console.capture() as cap:
        console.print(Markdown("run `ls` now"))
    out = cap.get()
    assert "196;184;255" in out  # #c4b8ff
    assert "48;5;0" not in out and "40m" not in out  # no black block behind it


def test_a_long_folder_keeps_its_end_in_the_banner(monkeypatch):
    # The Folder row cut the end off, so after /cd the folder was not shown.
    monkeypatch.setenv("MINNI_NO_LOGO", "1")
    root = "C:/Users/someone/AppData/Local/Temp/" + "deep/" * 12 + "walk/p2"
    console = Console(file=io.StringIO(), force_terminal=False, width=100)
    ui.print_banner(console, "claude", "haiku", root)
    shown = console.file.getvalue()
    assert "/walk/p2" in shown and "…/" in shown
    assert ui.path_tail("C:/a/b", 40) == "C:/a/b"
    assert ui.path_tail("C:/aaaa/bbbb/cccc", 12) == "…/bbbb/cccc"
    assert ui.path_tail("C:/aaaa/bbbb/cccc", 8) == "…/cccc"
    back = chr(92)
    assert (
        ui.path_tail(back.join(["C:", "aaaa", "bbbb", "cccc"]), 12)
        == "…" + back + "bbbb" + back + "cccc"
    )
