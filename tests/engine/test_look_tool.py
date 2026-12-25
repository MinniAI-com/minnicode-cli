"""look: a picture of the window of a program this session started, sent to a model that sees
images at the next step. Tests never open a window: the capture is faked, and the real process
and window walk runs on a hidden program, which has no window to find."""

import io
import re
import sys
import zlib

import pytest
from rich.console import Console

from minni_code.core.config import Config
from minni_code.engine import agent, attachments, nudges
from minni_code.tools import look, shell
from minni_code.tools.schemas import DANGER_CLASS
from tests.cases import each_case


@pytest.fixture(autouse=True)
def _clean():
    look.take_pending()
    yield
    look.take_pending()
    shell.stop_all_background()


def _console() -> Console:
    return Console(file=io.StringIO(), width=120)


def _start(tmp_path) -> int:
    (tmp_path / "game.py").write_text("import time\ntime.sleep(60)\n", encoding="utf-8")
    out = shell.run_shell(str(tmp_path), f'"{sys.executable}" game.py', background=True)
    return int(re.search(r"pid (\d+)", out).group(1))


def test_look_sees_only_a_program_this_session_started(tmp_path):
    with pytest.raises(look.ToolError, match="not a running background process"):
        look.look(str(tmp_path), 4)  # the System process: never this session's
    with pytest.raises(look.ToolError, match="pid must be a number"):
        look.look(str(tmp_path), "the game")


def test_a_model_that_cannot_see_images_is_refused_before_any_capture(tmp_path, monkeypatch):
    monkeypatch.setitem(agent.EXECUTORS, "look", lambda *a, **k: pytest.fail("captured"))
    cfg = Config(provider="nvidia", model="nvidia/nemotron-3-ultra", root=str(tmp_path))
    out, failed = agent._invoke_tool(cfg, "look", {"pid": 1})
    assert failed and out == agent.LOOK_BLIND and "/model" in out


@pytest.mark.skipif(sys.platform != "win32", reason="look is Windows only for now")
def test_a_program_with_no_window_says_so(tmp_path):
    # Real snapshot and window walk; the hidden program (conftest's MINNICODE_NO_NOTICES) has none.
    pid = _start(tmp_path)
    tree = look.process_tree(pid)
    assert pid in tree and len(tree) >= 2  # the shell and the python it started
    out = look.look(str(tmp_path), pid)
    assert "has no window open yet" in out and "read_output" in out
    assert look.take_pending() == []


def test_a_captured_window_reaches_the_model_as_an_image(tmp_path, monkeypatch):
    pid = _start(tmp_path)
    monkeypatch.setattr(look.sys, "platform", "win32")
    monkeypatch.setattr(look, "process_tree", lambda p: {p, p + 1})
    monkeypatch.setattr(look, "largest_window", lambda pids: (77, "KimiRacers"))
    pixels = bytes([10, 20, 30, 0]) * 7 + bytes([200, 100, 50, 0])  # BGRX, two colours
    monkeypatch.setattr(look, "capture", lambda hwnd: (4, 2, look.bgrx_rows(pixels, 4, 2)))
    out = look.look(str(tmp_path), pid)
    assert out.startswith("Captured the window 'KimiRacers'") and "4x2" in out
    messages = [{"role": "user", "content": "drive"}, {"role": "tool", "content": out}]
    assert agent._deliver_looks(_console(), messages, since=1) == 1
    sent = messages[-1]
    assert sent["role"] == "user" and sent["content"].startswith(look.LOOK_PREFIX)
    found = attachments.IMAGE_MARKER.search(sent["content"])
    assert found and "KimiRacers.png" in sent["content"]
    assert nudges.is_nudge(sent["content"])  # MinniCode's words, not the person's
    parts = attachments.openai_messages(messages)[-1]["content"]
    assert any(p.get("type") == "image_url" for p in parts if isinstance(p, dict))
    assert agent._deliver_looks(_console(), messages, since=1) == 0  # sent once


def test_a_look_joins_a_message_already_added_at_the_step():
    look._PENDING.append("[Attached image: x.png (minni-image:0123456789abcdef.png)]")
    messages = [{"role": "tool", "content": "r"}, {"role": "user", "content": "steer"}]
    agent._deliver_looks(_console(), messages, since=1)
    assert len(messages) == 2 and messages[1]["content"].startswith("steer\n\n")


def test_the_person_is_told_each_time_a_picture_goes_to_the_model():
    look._PENDING.append("[Attached image: KimiRacers.png (minni-image:0123456789abcdef.png)]")
    console = _console()
    agent._deliver_looks(console, [{"role": "tool", "content": "r"}], since=1)
    assert "Sent a picture of the window 'KimiRacers' to the model." in console.file.getvalue()


def test_pixels_are_turned_from_bgrx_into_rgb():
    rows = look.bgrx_rows(bytes([1, 2, 3, 0, 4, 5, 6, 0]), 2, 1)
    assert rows == [bytes([3, 2, 1, 6, 5, 4])]


def test_a_big_window_is_halved_until_it_fits(monkeypatch):
    monkeypatch.setattr(look, "MAX_SIDE", 8)
    rgb = [bytes(range(30)) * 2 for _ in range(20)]  # 20 x 20
    png = look._fit(20, 20, rgb)
    width, height = int.from_bytes(png[16:20], "big"), int.from_bytes(png[20:24], "big")
    assert (width, height) == (5, 5)
    zlib.decompress(png[png.index(b"IDAT") + 4 : png.index(b"IEND") - 8])  # a whole image


def test_look_is_offered_as_a_safe_tool():
    names = {t["function"]["name"] for t in agent.TOOL_SCHEMAS}
    assert "look" in names and agent.EXECUTORS["look"] is look.look
    assert DANGER_CLASS["look"] == "safe"


class _FakeCapture:
    """user32 and gdi32 as capture() calls them: PrintWindow's flags pick what GetDIBits
    copies out, so each pass of the fallback can be given its own picture."""

    def __init__(self, pictures: dict, width=4, height=2):
        self.pictures, self.width, self.height, self.flags = pictures, width, height, []

    def GetClientRect(self, hwnd, rect):
        rect._obj.right, rect._obj.bottom = self.width, self.height
        return 1

    def PrintWindow(self, hwnd, dc, flags):
        self.flags.append(flags)
        return 1

    def GetDIBits(self, dc, bitmap, start, lines, buf, header, usage):
        import ctypes

        data = self.pictures[self.flags[-1]]
        ctypes.memmove(buf, data, len(data))
        return lines

    def __getattr__(self, name):  # GetDC, ReleaseDC, CreateCompatibleDC and the rest
        return lambda *a: 1


def test_a_one_colour_capture_is_drawn_again_by_the_window():
    # In 0.21.0, a window not composed came back all white or all black
    # with the fourth byte set, so the old all-zero check passed it and the model got a blank.
    text = b"\xff\xff\xff\x00" * 7 + b"\x00\x00\x00\xff"  # white with one black pixel

    def case(first):
        fake = _FakeCapture({0x3: first, 0x1: text})
        look._DLLS["all"] = (None, fake, fake)
        try:
            width, height, rows = look.capture(1)
        finally:
            look._DLLS.clear()
        assert fake.flags == [0x3, 0x1]
        assert rows[1][-3:] == b"\x00\x00\x00"  # the plain pass's picture, text and all

    each_case(
        case,
        "first",
        [b"\xff\xff\xff\xff" * 8, b"\x00\x00\x00\xff" * 8, b"\x00" * 32],
    )


def test_a_picture_of_more_than_one_colour_is_kept():
    assert look.drawn(b"\xff\xff\xff\x00" * 3 + b"\x00\x00\x00\x00")
    assert not look.drawn(b"\x10\x20\x30\x00" + b"\x10\x20\x30\xff")
    assert not look.drawn(b"")
