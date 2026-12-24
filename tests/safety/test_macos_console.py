"""macOS and Linux branches of the approval prompt's typeahead drain and the owner-only folder.
Driven with a fake platform and a fake termios so they run on Windows too; a real Mac run is
separate."""

import subprocess
import sys
import types

import pytest

from minni_code import safety
from minni_code.core import config
from minni_code.engine import attachments
from tests.cases import each_case


class _Tty:
    def isatty(self):
        return True

    def fileno(self):
        return 7


def _fake_termios(calls):
    mod = types.ModuleType("termios")
    mod.TCIFLUSH = 0
    mod.error = type("error", (Exception,), {})
    mod.tcflush = lambda fd, which: calls.append((fd, which))
    return mod


def test_posix_typeahead_is_flushed_before_an_approval(monkeypatch):
    calls = []
    monkeypatch.setitem(sys.modules, "termios", _fake_termios(calls))
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(sys, "stdin", _Tty())
    safety._drain_typeahead()
    assert calls == [(7, 0)]


def test_posix_typeahead_is_left_alone_when_stdin_is_not_a_terminal(monkeypatch):
    calls = []
    monkeypatch.setitem(sys.modules, "termios", _fake_termios(calls))
    monkeypatch.setattr(sys, "platform", "linux")
    pipe = _Tty()
    pipe.isatty = lambda: False
    monkeypatch.setattr(sys, "stdin", pipe)
    safety._drain_typeahead()
    assert calls == []


def test_a_termios_error_never_reaches_the_prompt(monkeypatch):
    mod = _fake_termios([])

    def broken(fd, which):
        raise mod.error("not a tty")

    mod.tcflush = broken
    monkeypatch.setitem(sys.modules, "termios", mod)
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(sys, "stdin", _Tty())
    safety._drain_typeahead()  # no exception


def test_posix_folders_are_made_owner_only(tmp_path, monkeypatch):
    modes = []
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(config.os, "chmod", lambda path, mode: modes.append((str(path), mode)))
    assert config.harden_acl(tmp_path) is True
    assert modes == [(str(tmp_path), 0o700)]


def test_a_failed_chmod_is_reported_not_raised(tmp_path, monkeypatch):
    def refuse(path, mode):
        raise PermissionError("not yours")

    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(config.os, "chmod", refuse)
    assert config.harden_acl(tmp_path) is False


# ---------------------------------------------------------------- /paste on macOS


def _done(stdout="", code=0):
    return subprocess.CompletedProcess(["osascript"], code, stdout=stdout, stderr="")


def test_mac_paste_reads_the_png_osascript_prints():
    png = bytes.fromhex("89504e470d0a1a0a") + b"rest"
    data = attachments._mac_clipboard_png(
        lambda *a, **k: _done(f"«data PNGf{png.hex().upper()}»\n")
    )
    assert data == png


def _case_test_mac_paste_without_an_image_says_so(result):
    with pytest.raises(attachments.AttachError, match="no image"):
        attachments._mac_clipboard_png(lambda *a, **k: result)


def test_mac_paste_without_an_image_says_so():
    each_case(
        _case_test_mac_paste_without_an_image_says_so,
        "result",
        [_done("", 1), _done("some text\n"), _done("«data TIFF4D4D»\n")],
    )


def test_mac_paste_refuses_an_image_over_the_cap(monkeypatch):
    monkeypatch.setattr(attachments, "MAX_IMAGE_BYTES", 4)
    with pytest.raises(attachments.AttachError, match="over"):
        attachments._mac_clipboard_png(lambda *a, **k: _done("«data PNGf0011223344»"))


def test_mac_paste_saves_into_the_attachments_folder(monkeypatch, isolated_home):
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(attachments, "_mac_clipboard_png", lambda: b"\x89PNGfake")
    path = attachments.clipboard_image()
    assert path.startswith(attachments.store_dir())
    with open(path, "rb") as f:
        assert f.read() == b"\x89PNGfake"


def test_mac_paste_shrinks_a_big_screenshot_with_sips(monkeypatch):
    monkeypatch.setattr(attachments, "MAX_IMAGE_BYTES", 6)
    calls = []

    def run(argv, **kwargs):
        calls.append(argv[0])
        if argv[0] == "osascript":
            return _done("«data PNGf" + "AB" * 20 + "»")
        side = int(argv[2])
        with open(argv[-1], "wb") as f:  # --out <path>
            f.write(b"x" * (10 if side > 1600 else 5))
        return subprocess.CompletedProcess(argv, 0)

    assert attachments._mac_clipboard_png(run) == b"x" * 5
    assert calls == ["osascript", "sips", "sips"]


def test_mac_paste_keeps_the_refusal_when_sips_fails(monkeypatch):
    monkeypatch.setattr(attachments, "MAX_IMAGE_BYTES", 6)

    def run(argv, **kwargs):
        if argv[0] == "osascript":
            return _done("«data PNGf" + "AB" * 20 + "»")
        return subprocess.CompletedProcess(argv, 1)

    with pytest.raises(attachments.AttachError, match="over"):
        attachments._mac_clipboard_png(run)
