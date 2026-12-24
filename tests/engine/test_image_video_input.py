"""Images and videos as input: dragging or pasting a photo into the terminal, and video as
ffmpeg frames. An image reaches an NVIDIA or OpenRouter model that sees images as an image_url
part; a dragged path is attached; Alt+V pastes the clipboard's image; a video goes as still
frames."""

import json
import os
import subprocess

import httpx
import pytest

from minni_code.engine import attachments
from minni_code.llm import providers


@pytest.fixture(autouse=True)
def _home(tmp_path, monkeypatch):
    monkeypatch.setattr(attachments, "store_dir", lambda: str(tmp_path / "store"))
    providers._IMAGE_MODELS.clear()
    yield
    providers._IMAGE_MODELS.clear()


def _png_file(path):
    rows = [b"\xff\x00\x00" * 4 for _ in range(4)]
    path.write_bytes(attachments._png(4, 4, rows))
    return str(path)


def test_which_models_see_images():
    assert attachments.model_sees_images("claude", None)
    assert attachments.model_sees_images("nvidia", "nvidia/nemotron-3.5-super-vl-120b-a12b")
    assert not attachments.model_sees_images("nvidia", "nvidia/nemotron-3-ultra")
    # Kimi K3.1 Pro takes images though its id has no vision word (build.nvidia.com)
    assert attachments.model_sees_images("nvidia", "moonshotai/kimi-k3.1-pro")
    assert not attachments.model_sees_images("nvidia", "moonshotai/kimi-k2.6")
    assert not attachments.model_sees_images("openrouter", "some/model")
    providers._IMAGE_MODELS.add(("openrouter", "some/model"))
    assert attachments.model_sees_images("openrouter", "some/model")
    assert not attachments.model_sees_images("local", "llava")


def test_the_catalog_says_which_openrouter_models_take_images():
    data = {
        "data": [
            {"id": "a/sees", "architecture": {"input_modalities": ["text", "image"]}},
            {"id": "a/text", "architecture": {"input_modalities": ["text"]}},
            {"id": "a/cheap:batch"},
        ]
    }
    http = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200, json=data)))
    ids = [row[0] for row in providers.every_model(http, providers.OPENROUTER)]
    assert ids == ["a/sees", "a/text"]  # ':batch' ids are hidden
    assert providers.takes_images("openrouter", "a/sees")
    assert not providers.takes_images("openrouter", "a/text")


def _sent(model, messages):
    seen = {}

    def handler(request):
        seen["body"] = json.loads(request.content)
        reply = {"choices": [{"message": {"content": "red"}, "finish_reason": "stop"}]}
        return httpx.Response(200, json=reply)

    http = httpx.Client(transport=httpx.MockTransport(handler))
    providers.complete(http, providers.NVIDIA, "nvapi-x", model, messages=messages)
    return seen["body"]["messages"]


def test_an_image_goes_as_an_image_part_to_a_vision_model(tmp_path):
    text, problems = attachments.with_attachments("what colour?", [_png_file(tmp_path / "a.png")])
    assert not problems
    messages = [{"role": "user", "content": text}]
    sent = _sent("nvidia/nemotron-3.5-super-vl-120b-a12b", messages)
    parts = sent[0]["content"]
    assert parts[0]["type"] == "text" and "what colour?" in parts[0]["text"]
    assert parts[1]["image_url"]["url"].startswith("data:image/png;base64,")
    assert messages[0]["content"] == text  # the stored conversation is unchanged


def test_a_model_that_cannot_see_gets_the_marker_text(tmp_path):
    text, _ = attachments.with_attachments("hi", [_png_file(tmp_path / "a.png")])
    sent = _sent("nvidia/nemotron-3-ultra", [{"role": "user", "content": text}])
    assert sent[0]["content"] == text


def test_only_the_newest_images_are_sent_each_call(tmp_path):
    messages = []
    for n in range(6):
        path = tmp_path / f"i{n}.png"
        rows = [bytes([n, 0, 0]) * 2 for _ in range(2)]
        path.write_bytes(attachments._png(2, 2, rows))
        text, _ = attachments.with_attachments(f"m{n}", [str(path)])
        messages.append({"role": "user", "content": text})
    out = attachments.openai_messages(messages, keep=4)
    as_parts = [i for i, m in enumerate(out) if isinstance(m["content"], list)]
    assert as_parts == [2, 3, 4, 5]


def test_a_dragged_path_is_attached_and_kept_in_the_text(tmp_path):
    image = _png_file(tmp_path / "shot one.png")
    words = f'what is wrong here "{image}" please'
    assert attachments.dropped_paths(words) == (words, [image])
    bare = _png_file(tmp_path / "b.png")
    assert attachments.dropped_paths(f"{bare}") == (f"{bare}", [bare])


def test_a_coding_instruction_keeps_the_image_path_and_attaches_it(tmp_path, monkeypatch):
    # The model must still see which file to open or edit.
    from types import SimpleNamespace

    from minni_code.engine import agent

    logo = _png_file(tmp_path / "logo.png")
    words = f"replace {logo} with a 64px version"
    state = SimpleNamespace(
        pending_attachments=[],
        console=None,
        cfg=SimpleNamespace(provider="nvidia", model="nvidia/nemotron-3.5-super-vl-120b-a12b"),
    )
    sent = agent.take_attachments(state, words)
    assert sent.startswith(words)
    assert attachments.IMAGE_MARKER.search(sent) and "logo.png" in sent
    assert state.pending_attachments == []


def test_a_path_to_nothing_or_not_an_image_stays_text(tmp_path):
    for words in (
        f"see {tmp_path / 'gone.png'}",
        "the logo.png file",
        f"read {tmp_path / 'a.txt'}",
    ):
        assert attachments.dropped_paths(words) == (words, [])


def test_alt_v_attaches_the_clipboard_image(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from minni_code.engine import agent

    image = _png_file(tmp_path / "clip.png")
    monkeypatch.setattr(attachments, "clipboard_image", lambda: image)
    state = SimpleNamespace(pending_attachments=[])
    assert agent.paste_image_for_prompt(state) == "[Image #1]"
    assert state.pending_attachments == [image]


def test_no_ffmpeg_says_how_to_get_it(tmp_path, monkeypatch):
    video = tmp_path / "clip.mp4"
    video.write_bytes(b"not really a video")
    monkeypatch.setattr(attachments, "_ffmpeg", lambda name="ffmpeg": "")
    with pytest.raises(attachments.AttachError, match="needs ffmpeg"):
        attachments.marker(str(video))


def test_a_video_goes_as_frames_spread_over_it(tmp_path, monkeypatch):
    video = tmp_path / "clip.mp4"
    video.write_bytes(b"x")
    monkeypatch.setattr(attachments, "_ffmpeg", lambda name="ffmpeg": name)
    calls = []

    def run(argv):
        calls.append(argv)
        if argv[0] == "ffprobe":
            return subprocess.CompletedProcess(argv, 0, "12.0\n", "")
        assert "-i" in argv and str(video) in argv and "shell" not in argv
        rows = [bytes([len(calls), 0, 0]) * 2 for _ in range(2)]
        with open(argv[-1], "wb") as f:
            f.write(attachments._png(2, 2, rows))
        return subprocess.CompletedProcess(argv, 0, "", "")

    markers = attachments.video_markers(str(video), run=run)
    assert len(markers) == attachments.VIDEO_FRAMES
    assert "clip.mp4 frame 1 of 6 at 0:01" in markers[0] and "at 0:11" in markers[-1]
    assert all(attachments.IMAGE_MARKER.search(m) for m in markers)
    seeks = [float(a[a.index("-ss") + 1]) for a in calls if a[0] == "ffmpeg"]
    assert seeks == [1.0, 3.0, 5.0, 7.0, 9.0, 11.0]


def test_a_video_no_frame_came_from_is_refused(tmp_path, monkeypatch):
    video = tmp_path / "clip.mov"
    video.write_bytes(b"x")
    monkeypatch.setattr(attachments, "_ffmpeg", lambda name="ffmpeg": name)

    def run(argv):
        return subprocess.CompletedProcess(argv, 1, "", "bad")

    with pytest.raises(attachments.AttachError, match="No frame"):
        attachments.video_markers(str(video), run=run)


def test_a_secret_or_refused_video_is_never_read(tmp_path, monkeypatch):
    video = tmp_path / ".env.mp4"
    video.write_bytes(b"x")
    monkeypatch.setattr(attachments.fs, "is_secret_path", lambda p: True)
    monkeypatch.setattr(attachments, "video_markers", lambda *a, **k: pytest.fail("read"))
    with pytest.raises(attachments.AttachError, match="secrets"):
        attachments.marker(str(video))
    assert os.path.exists(video)


def _reader(tmp_path, pipe, **kw):
    import io

    from prompt_toolkit.output import DummyOutput
    from rich.console import Console

    from minni_code.cli.input import InputReader

    console = Console(file=io.StringIO(), force_terminal=False, width=120)
    return InputReader(
        console, history_path=tmp_path / "h", io={"input": pipe, "output": DummyOutput()}, **kw
    )


def test_alt_v_at_the_prompt_types_the_image_label(tmp_path):
    from prompt_toolkit.input import create_pipe_input

    with create_pipe_input() as pipe:
        reader = _reader(tmp_path, pipe, paste_image=lambda: "[Image #1]")
        pipe.send_text("look at \x1bvplease\r")
        assert reader._read_line("> ") == "look at [Image #1] please"


def test_alt_v_with_no_image_keeps_the_line_and_says_why(tmp_path):
    from prompt_toolkit.input import create_pipe_input

    from minni_code.cli import input as input_mod

    def none():
        raise attachments.AttachError("There is no image on the clipboard.")

    with create_pipe_input() as pipe:
        reader = _reader(tmp_path, pipe, paste_image=none)
        pipe.send_text("hi\x1bv\r")
        assert reader._read_line("> ") == "hi"
    assert input_mod.take_notice() == "There is no image on the clipboard."
    assert input_mod.take_notice() == ""


def _video_message(tmp_path, monkeypatch, names):
    """One message with a video attached per name, 6 frames each, through video_markers."""
    monkeypatch.setattr(attachments, "_ffmpeg", lambda name="ffmpeg": name)
    made = []

    def run(argv):
        if argv[0] == "ffprobe":
            return subprocess.CompletedProcess(argv, 0, "12.0\n", "")
        made.append(argv[-1])
        rows = [bytes([len(made), len(made) // 256, 7]) * 2 for _ in range(2)]
        with open(argv[-1], "wb") as f:
            f.write(attachments._png(2, 2, rows))
        return subprocess.CompletedProcess(argv, 0, "", "")

    lines = []
    for name in names:
        video = tmp_path / name
        video.write_bytes(b"x")
        lines += attachments.video_markers(str(video), run=run)
    return {"role": "user", "content": "compare these\n\n" + "\n".join(lines)}


def _image_parts(messages):
    return [
        p
        for m in messages
        if isinstance(m["content"], list)
        for p in m["content"]
        if p["type"] == "image_url"
    ]


def test_two_videos_in_one_message_send_at_most_ten_images(tmp_path, monkeypatch):
    # LLMService refuses more than 10 images a request.
    message = _video_message(tmp_path, monkeypatch, ["a.mp4", "b.mp4"])
    assert len(attachments.IMAGE_MARKER.findall(message["content"])) == 12
    out = attachments.openai_messages([message])
    parts = out[0]["content"]
    assert len(_image_parts(out)) == attachments.MAX_IMAGES_PER_CALL == 10
    # the newest go: a.mp4's first two frames stay text, b.mp4's last frame is an image
    texts = "".join(p.get("text", "") for p in parts)
    assert texts == message["content"]
    assert parts[-1]["type"] == "image_url"
    assert parts[1]["type"] == "text" and parts[2]["type"] == "text"


def test_images_across_messages_are_capped_newest_first(tmp_path, monkeypatch):
    old = _video_message(tmp_path, monkeypatch, ["a.mp4"])
    new = _video_message(tmp_path, monkeypatch, ["b.mp4"])
    out = attachments.openai_messages([old, {"role": "assistant", "content": "ok"}, new])
    assert len(_image_parts([out[2]])) == 6 and len(_image_parts([out[0]])) == 4


def test_the_images_in_a_call_stay_under_the_size_cap(tmp_path, monkeypatch):
    message = _video_message(tmp_path, monkeypatch, ["a.mp4"])
    one = os.path.getsize(
        os.path.join(
            attachments.store_dir(), attachments.IMAGE_MARKER.findall(message["content"])[0]
        )
    )
    out = attachments.openai_messages([message], max_bytes=one * 3)
    assert len(_image_parts(out)) == 3
