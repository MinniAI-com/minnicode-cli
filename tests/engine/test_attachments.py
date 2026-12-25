"""Files and images attached to a message (attachments.py)."""

import base64
import os
import struct
from types import SimpleNamespace

import pytest

from minni_code.cli import commands
from minni_code.core import interrupt
from minni_code.core.config import Config, user_home_dir
from minni_code.engine import agent, attachments, session_life
from tests.cases import each_case


def _png(tmp_path, name="shot.png"):
    path = tmp_path / name
    path.write_bytes(attachments._png(2, 1, [b"\xff\x00\x00\x00\xff\x00"]))
    return path


def test_a_file_goes_as_its_path_only(tmp_path):
    notes = tmp_path / "notes.txt"
    notes.write_text("big file", encoding="utf-8")
    text, problems = attachments.with_attachments("read this", [str(notes)])
    assert problems == []
    assert text == f"read this\n\n[Attached file: {os.path.realpath(notes)}]"
    assert "big file" not in text


def test_an_image_is_copied_into_minnicodes_home_and_named_by_its_content(tmp_path):
    marker = attachments.marker(str(_png(tmp_path)))
    assert marker.startswith("[Attached image: shot.png (minni-image:")
    stored = attachments.IMAGE_MARKER.search(marker).group(1)
    copy = os.path.join(str(user_home_dir()), "attachments", stored)
    assert os.path.isfile(copy)
    assert attachments.has_images(marker)


def test_refused_paths_are_never_attached(tmp_path):
    secret = tmp_path / ".env"
    secret.write_text("KEY=1", encoding="utf-8")
    text, problems = attachments.with_attachments("hi", [str(secret), str(tmp_path / "gone.txt")])
    assert text == "hi"
    assert "secrets file" in problems[0] and "is not a file" in problems[1]


def test_an_image_over_the_cap_is_refused(tmp_path, monkeypatch):
    monkeypatch.setattr(attachments, "MAX_IMAGE_BYTES", 10)
    with pytest.raises(attachments.AttachError, match="images up to"):
        attachments.marker(str(_png(tmp_path)))


def test_too_many_attachments_are_cut_with_a_message(tmp_path, monkeypatch):
    monkeypatch.setattr(attachments, "MAX_ATTACHMENTS", 1)
    a, b = tmp_path / "a.txt", tmp_path / "b.txt"
    a.write_text("a", encoding="utf-8")
    b.write_text("b", encoding="utf-8")
    text, problems = attachments.with_attachments("x", [str(a), str(b)])
    assert "a.txt" in text and "b.txt" not in text
    assert problems == ["Only 1 attachments go with one message."]


def test_content_blocks_put_each_image_after_its_marker(tmp_path):
    text, _ = attachments.with_attachments("look", [str(_png(tmp_path))])
    blocks = attachments.content_blocks(text + "\nthanks")
    assert [b["type"] for b in blocks] == ["text", "image", "text"]
    assert "".join(b.get("text", "") for b in blocks) == text + "\nthanks"
    data = base64.b64decode(blocks[1]["source"]["data"])
    assert data.startswith(b"\x89PNG")


def test_a_missing_stored_copy_leaves_the_text_alone():
    text = "[Attached image: x.png (minni-image:0123456789abcdef.png)]"
    assert [b["type"] for b in attachments.content_blocks(text)] == ["text"]


def test_for_display_turns_markers_into_one_line(tmp_path):
    notes = tmp_path / "notes.txt"
    notes.write_text("n", encoding="utf-8")
    text, _ = attachments.with_attachments("fix it", [str(notes), str(_png(tmp_path))])
    shown = attachments.for_display(f"{text}\n{attachments.NO_VISION}")
    assert shown == "fix it\n\nAttached: notes.txt, shot.png"


def _dib(width, height, rows_bottom_up, bits=32):
    step = bits // 8
    stride = (width * step + 3) & ~3
    pixels = b""
    for row in rows_bottom_up:
        line = b"".join(bytes([b, g, r] + ([255] if bits == 32 else [])) for r, g, b in row)
        pixels += line + b"\x00" * (stride - len(line))
    header = struct.pack("<IiiHHIIiiII", 40, width, height, 1, bits, 0, len(pixels), 0, 0, 0, 0)
    return header + pixels


def _case_test_a_clipboard_dib_becomes_a_png_the_right_way_up(bits):
    import zlib

    dib = _dib(2, 2, [[(0, 0, 255), (0, 0, 255)], [(255, 0, 0), (0, 255, 0)]], bits)
    png = attachments.dib_to_png(dib)
    assert png.startswith(b"\x89PNG")
    assert struct.unpack(">II", png[16:24]) == (2, 2)
    at = png.index(b"IDAT")
    length = struct.unpack(">I", png[at - 4 : at])[0]
    raw = zlib.decompress(png[at + 4 : at + 4 + length])
    assert raw[1:7] == b"\xff\x00\x00\x00\xff\x00"  # the top row is red, green


def test_a_clipboard_dib_becomes_a_png_the_right_way_up():
    each_case(_case_test_a_clipboard_dib_becomes_a_png_the_right_way_up, "bits", [24, 32])


def test_a_dib_minnicode_cannot_read_says_so():
    dib = bytearray(_dib(1, 1, [[(1, 2, 3)]], bits=32))
    dib[14:16] = struct.pack("<H", 16)  # a 16-bit image
    with pytest.raises(attachments.AttachError, match="cannot read"):
        attachments.dib_to_png(bytes(dib))


def _state(provider, tmp_path):
    printed = []
    console = SimpleNamespace(print=lambda *a, **k: printed.append(str(a[0]) if a else ""))
    cfg = SimpleNamespace(provider=provider, root=str(tmp_path))
    state = SimpleNamespace(console=console, cfg=cfg, pending_attachments=[])
    return state, printed


def test_an_image_on_a_model_that_cannot_see_says_so(tmp_path):
    state, printed = _state("nvidia", tmp_path)
    state.pending_attachments.append(str(_png(tmp_path)))
    text = session_life.take_attachments(state, "what is it")
    assert text.endswith(attachments.NO_VISION)
    assert any("cannot see images" in p for p in printed)
    assert state.pending_attachments == []


def test_an_image_on_claude_has_no_warning(tmp_path):
    state, printed = _state("claude", tmp_path)
    state.pending_attachments.append(str(_png(tmp_path)))
    text = session_life.take_attachments(state, "what is it")
    assert attachments.NO_VISION not in text and not printed


def test_slash_attach_checks_the_path_now_and_keeps_it_for_the_next_message(tmp_path):
    state, printed = _state("claude", tmp_path)
    notes = tmp_path / "notes.txt"
    notes.write_text("n", encoding="utf-8")
    commands._attach(state, f'"{notes}"')
    assert state.pending_attachments == [os.path.abspath(str(notes))]
    assert "attached notes.txt" in printed[-1]
    errors = []
    state.console.print = lambda *a, **k: errors.append(str(a[0]) if a else "")
    commands._attach(state, str(tmp_path / "missing.txt"))
    assert len(state.pending_attachments) == 1 and errors


def test_a_picture_pasted_while_a_turn_runs_reaches_the_turn_loop(tmp_path, monkeypatch):
    """run_session gives the turn loop the way to add a picture to a message typed while it runs
    (agent.STEER_ATTACH). Set anywhere else, the loop would send "[Image #1]" and no picture."""
    sent = []

    class Client:
        def turn_stream(self, messages, **kwargs):
            label = interrupt.WATCHER.on_paste()
            sent.append(agent.STEER_ATTACH(f"{label} what is this?"))
            sent.append(agent.STEER_ATTACH("and nothing pasted"))
            message = {"role": "assistant", "content": "done", "tool_calls": None}
            usage = {"input_tokens": 1, "output_tokens": 1}
            yield "done", {"message": message, "finish_reason": "stop", "usage": usage}

    class Reader:
        mode = "plain"
        lines = ["hi"]

        def __init__(self, console, **kwargs):
            pass

        def read(self, prompt=""):
            if not self.lines:
                raise EOFError
            return self.lines.pop()

    monkeypatch.setattr(agent, "STEER_ATTACH", None)
    monkeypatch.setattr(interrupt.WATCHER, "on_paste", None)
    monkeypatch.setattr(attachments, "clipboard_image", lambda: str(_png(tmp_path)))
    monkeypatch.setattr(session_life, "DirectClient", lambda *a, **k: Client())
    monkeypatch.setattr(session_life, "InputReader", Reader)
    cfg = Config(provider="nvidia", model=None, root=str(tmp_path))
    assert session_life.run_session(cfg, save_sessions=False) == 0
    assert attachments.IMAGE_MARKER.search(sent[0]) and "what is this?" in sent[0]
    assert sent[1] == "and nothing pasted"
