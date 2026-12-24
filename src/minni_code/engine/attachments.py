"""Files and images the user attaches to a message.

A file goes to the model as its path only, `[Attached file: <path>]`: the model reads it with
read_file when it needs it, so a big file costs nothing until then. An image is copied into
MinniCode's home (`attachments/<sha>.<ext>`) and the message carries a marker naming that copy;
the claude provider turns the marker into an image block (llm/claudecli.py), every other
provider sees the marker as text plus a line saying the model cannot see it. The copy keeps a
resumed session's images even after the original (a pasted screenshot's temp file) is gone.

Paths are judged like the file tools judge them: a refused location (fs.refused_location) or a
secret-looking name is never attached.
"""

from __future__ import annotations

import base64
import hashlib
import os
import re
import struct
import subprocess
import sys
import zlib
from typing import Optional

from minni_code.core import atomic
from minni_code.core.config import user_home_dir
from minni_code.tools import fs

IMAGE_TYPES = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".webp": "image/webp",
}
# Claude refuses an image over 5 MB (base64 grows it by a third, so the cap is on the file).
MAX_IMAGE_BYTES = 3_750_000
MAX_ATTACHMENTS = 10
PROVIDERS_WITH_IMAGES = ("claude", "anthropic")
# Images and videos as input, dragged or pasted into the terminal. A video goes as still frames
# taken with ffmpeg: few models take video, every vision model takes images.
VIDEO_TYPES = (".mp4", ".mov", ".webm", ".mkv", ".avi", ".m4v")
VIDEO_FRAMES = 6
VIDEO_FRAME_SIDE = 768
VIDEO_TIMEOUT_S = 60
# Images sent with each call to an OpenAI-style model: the newest ones, counted image by image
# (two videos in one message are 12 frames); older ones stay as their marker text, so a long
# session does not resend every screenshot. LLMService's gateway refuses more than 10 images or
# 20 MB in one request; the size cap stays under it.
MAX_IMAGES_PER_CALL = 10
MAX_IMAGE_BYTES_PER_CALL = 15_000_000
# Model ids that take images on NVIDIA, whose catalog does not say (OpenRouter's does:
# llm/providers.every_model reads its input_modalities).
VISION_WORDS = ("-vl", "_vl", "vl-", "vision", "vlm", "llava", "pixtral", "multimodal", "omni")
# NVIDIA models that take images with no such word in their id, from each model's page on
# build.nvidia.com ("Input Modalities: Text, Image").
NVIDIA_VISION_IDS = ("moonshotai/kimi-k3.1-pro",)

IMAGE_MARKER = re.compile(
    r"\[Attached image: [^\]\n]*\(minni-image:([0-9a-f]{16}\.(?:png|jpg|jpeg|gif|webp))\)\]"
)
NO_VISION = (
    "(The user attached an image, but this model cannot see images. Say so if the task needs "
    "it; a vision model or a Claude model can see them, with /model.)"
)


class AttachError(ValueError):
    """A path that cannot be attached; the text is shown to the user."""


def store_dir() -> str:
    return os.path.join(str(user_home_dir()), "attachments")


def is_image(path: str) -> bool:
    return os.path.splitext(path)[1].lower() in IMAGE_TYPES


def is_video(path: str) -> bool:
    return os.path.splitext(path)[1].lower() in VIDEO_TYPES


def model_sees_images(provider: str, model: Optional[str]) -> bool:
    """True when this provider and model take images: Claude, an OpenRouter model whose
    catalog lists image input, or a vision model on NVIDIA (by its id)."""
    if provider in PROVIDERS_WITH_IMAGES:
        return True
    if provider not in ("nvidia", "openrouter") or not model:
        return False
    from minni_code.llm import providers

    if providers.takes_images(provider, model):
        return True
    lowered = model.lower()
    return provider == "nvidia" and (
        lowered in NVIDIA_VISION_IDS or any(w in lowered for w in VISION_WORDS)
    )


def _check(path: str) -> str:
    full = os.path.realpath(os.path.abspath(os.path.expanduser(path.strip().strip('"'))))
    if not os.path.isfile(full):
        raise AttachError(f"{path} is not a file.")
    own = os.path.normcase(os.path.realpath(store_dir()))
    if os.path.normcase(os.path.dirname(full)) == own:
        return full  # MinniCode's own copy (a pasted screenshot), inside its refused home
    why = fs.refused_location(full)
    if why:
        raise AttachError(f"{path} cannot be attached: {why}.")
    if fs.is_secret_path(full):
        raise AttachError(f"{path} looks like a secrets file; it is never sent to the model.")
    return full


def _store_image(full: str) -> str:
    size = os.path.getsize(full)
    if size > MAX_IMAGE_BYTES:
        raise AttachError(
            f"{os.path.basename(full)} is {size // 1_000_000} MB; images up to 3.7 MB can be sent."
        )
    with open(full, "rb") as f:
        data = f.read()
    ext = os.path.splitext(full)[1].lower()
    name = hashlib.sha256(data).hexdigest()[:16] + (".jpg" if ext == ".jpeg" else ext)
    target = os.path.join(store_dir(), name)
    if not os.path.isfile(target):
        os.makedirs(store_dir(), exist_ok=True)
        atomic.write_bytes(target, data)
    return name


def marker(path: str) -> str:
    """The text one attachment adds to the message. Raises AttachError."""
    full = _check(path)
    if is_video(full):
        return "\n".join(video_markers(full))
    if is_image(full):
        stored = _store_image(full)
        label = os.path.basename(full).replace("]", "").replace("(", "").replace(")", "")
        return f"[Attached image: {label} (minni-image:{stored})]"
    return f"[Attached file: {full}]"


def with_attachments(text: str, paths: list[str]) -> tuple[str, list[str]]:
    """The message with a line per attachment after it, and the problems (one per refused
    path). Paths past MAX_ATTACHMENTS are dropped with a problem line."""
    lines, problems = [], []
    for i, path in enumerate(paths):
        if i >= MAX_ATTACHMENTS:
            problems.append(f"Only {MAX_ATTACHMENTS} attachments go with one message.")
            break
        try:
            lines.append(marker(path))
        except (AttachError, OSError) as e:
            problems.append(str(e))
    if not lines:
        return text, problems
    return (f"{text}\n\n" if text.strip() else "") + "\n".join(lines), problems


def _ffmpeg(name: str = "ffmpeg") -> str:
    import shutil

    return shutil.which(name) or ""


NO_FFMPEG = (
    "{name} is a video; MinniCode sends a video as still frames, which needs ffmpeg. Ask "
    "MinniCode to install it, or install it yourself (Windows: winget install Gyan.FFmpeg; "
    "macOS: brew install ffmpeg), then attach it again."
)


def _duration(full: str, run) -> Optional[float]:
    probe = _ffmpeg("ffprobe")
    if not probe:
        return None
    argv = [probe, "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", full]
    try:
        done = run(argv)
        return float(done.stdout.strip().splitlines()[0])
    except (OSError, ValueError, IndexError, subprocess.SubprocessError):
        return None


def _clock(seconds: float) -> str:
    seconds = int(seconds)
    return f"{seconds // 60}:{seconds % 60:02d}"


def video_markers(full: str, run=None) -> list[str]:
    """Up to VIDEO_FRAMES still frames of a video, spread over it, each stored as an image
    and named with its time. Raises AttachError without ffmpeg or when no frame comes out.
    ffmpeg runs with an argument list, no shell, a scrubbed environment and a time limit."""
    import tempfile

    from minni_code.tools.shell import child_env

    name = os.path.basename(full)
    program = _ffmpeg()
    if not program:
        raise AttachError(NO_FFMPEG.format(name=name))
    if run is None:

        def run(argv):
            return subprocess.run(
                argv,
                capture_output=True,
                text=True,
                timeout=VIDEO_TIMEOUT_S,
                env=child_env(),
                stdin=subprocess.DEVNULL,
            )

    length = _duration(full, run)
    times = (
        [length * (i + 0.5) / VIDEO_FRAMES for i in range(VIDEO_FRAMES)]
        if length and length > 0
        else [0.0]
    )
    label = name.replace("]", "").replace("(", "").replace(")", "")
    out = []
    with tempfile.TemporaryDirectory() as tmp:
        for n, at in enumerate(times, 1):
            frame = os.path.join(tmp, f"frame{n}.jpg")
            argv = [program, "-v", "error", "-y", "-ss", f"{at:.2f}", "-i", full]
            argv += ["-frames:v", "1", "-vf", f"scale='min({VIDEO_FRAME_SIDE},iw)':-2", frame]
            try:
                run(argv)
            except (OSError, subprocess.SubprocessError):
                continue
            if not os.path.isfile(frame):
                continue
            stored = _store_image(frame)
            where = f"frame {n} of {len(times)} at {_clock(at)}" if length else "first frame"
            out.append(f"[Attached image: {label} {where} (minni-image:{stored})]")
    if not out:
        raise AttachError(f"No frame could be read from {name}; is it a video ffmpeg can open?")
    return out


# A path typed or dropped into the prompt: quoted, or a run of non-space characters ending in
# an image or video extension. Dragging a file into a terminal types its path.
_EXTS = "|".join(e.lstrip(".") for e in (*IMAGE_TYPES, *VIDEO_TYPES))
_DROPPED = re.compile(
    r"(?P<q>[\"'])(?P<quoted>[^\"'\n]+\.(?:" + _EXTS + r"))(?P=q)"
    r"|(?<![\w/\\.~-])(?P<bare>(?:[A-Za-z]:[\\/]|[\\/]|~[\\/]|\.{1,2}[\\/])[^\s\"']+\.(?:"
    + _EXTS
    + r"))(?![\w.])",
    re.IGNORECASE,
)


def dropped_paths(text: str) -> tuple[str, list[str]]:
    """(the text, unchanged; the image and video paths in it that exist): a file dragged into
    the terminal is attached as if /attach had named it. The path stays in the message, so an
    instruction that names an image ("replace assets/logo.png with a 64px version") still tells
    the model which file to open or edit. Only whole paths to a file
    that is there; anything else is only text."""
    found = []
    for m in _DROPPED.finditer(text or ""):
        full = os.path.expanduser(m.group("quoted") or m.group("bare"))
        if os.path.isfile(full) and full not in found:
            found.append(full)
    return text, found


def openai_parts(text: str, sent: Optional[set] = None) -> list[dict]:
    """Text with image markers as OpenAI content parts: the text kept whole, each image as an
    image_url data URL right after its marker. With `sent`, only the markers whose place in the
    text (0, 1, ...) is in it get their image; the others stay text."""
    parts: list[dict] = []
    at = 0
    for n, m in enumerate(IMAGE_MARKER.finditer(text)):
        parts.append({"type": "text", "text": text[at : m.end()]})
        block = image_block(m.group(1)) if sent is None or n in sent else None
        if block is not None:
            src = block["source"]
            url = f"data:{src['media_type']};base64,{src['data']}"
            parts.append({"type": "image_url", "image_url": {"url": url}})
        at = m.end()
    if at < len(text) or not parts:
        parts.append({"type": "text", "text": text[at:]})
    return parts


def _stored_size(stored: str) -> int:
    try:
        return os.path.getsize(os.path.join(store_dir(), stored))
    except OSError:
        return 0


def openai_messages(
    messages: list[dict],
    keep: int = MAX_IMAGES_PER_CALL,
    max_bytes: int = MAX_IMAGE_BYTES_PER_CALL,
) -> list[dict]:
    """The conversation for an OpenAI-style model that sees images: at most `keep` image parts
    and `max_bytes` of images in all, the newest first, image by image (a message's last frame
    before its first); every other image stays its marker text and every other message is
    unchanged (the stored conversation is never changed)."""
    chosen: dict[int, set] = {}
    count = size = 0
    for i in range(len(messages) - 1, -1, -1):
        m = messages[i]
        if m.get("role") != "user" or not isinstance(m.get("content"), str):
            continue
        found = list(IMAGE_MARKER.finditer(m["content"].replace(NO_VISION, "").rstrip()))
        for n in range(len(found) - 1, -1, -1):
            weight = _stored_size(found[n].group(1))
            if count >= keep or size + weight > max_bytes:
                break
            chosen.setdefault(i, set()).add(n)
            count += 1
            size += weight
        if count >= keep:
            break
    if not chosen:
        return messages
    out = list(messages)
    for i, sent in chosen.items():
        text = out[i]["content"].replace(NO_VISION, "").rstrip()
        out[i] = {**out[i], "content": openai_parts(text, sent)}
    return out


def _png(width: int, height: int, rows: list[bytes]) -> bytes:
    """A truecolour PNG from top-down rows of RGB bytes (no imaging library needed)."""

    def chunk(kind: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(kind + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", crc)

    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    raw = b"".join(b"\x00" + row for row in rows)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress(raw, 6))
        + chunk(b"IEND", b"")
    )


def dib_to_png(dib: bytes) -> bytes:
    """A clipboard CF_DIB (BITMAPINFOHEADER + pixels, 24 or 32 bits, uncompressed or
    BI_BITFIELDS) as PNG bytes. Raises AttachError on any other layout."""
    if len(dib) < 40:
        raise AttachError("The clipboard image is empty.")
    size, width, height, _planes, bits, compression = struct.unpack_from("<IiiHHI", dib, 0)
    if bits not in (24, 32) or compression not in (0, 3) or width <= 0 or height == 0:
        raise AttachError("The clipboard holds an image MinniCode cannot read; save it as a file.")
    offset = size + (12 if compression == 3 and size == 40 else 0)
    step = bits // 8
    stride = (width * step + 3) & ~3
    rows = []
    for y in range(abs(height)):
        start = offset + y * stride
        line = dib[start : start + width * step]
        if len(line) < width * step:
            raise AttachError("The clipboard image is cut short.")
        rgb = bytearray(width * 3)
        rgb[0::3] = line[2::step]
        rgb[1::3] = line[1::step]
        rgb[2::3] = line[0::step]
        rows.append(bytes(rgb))
    if height > 0:
        rows.reverse()  # a positive height is stored bottom row first
    return _png(width, abs(height), rows)


def _win_clipboard_has(fmt: int) -> bool:
    if sys.platform != "win32":
        return False
    import ctypes

    return bool(ctypes.windll.user32.IsClipboardFormatAvailable(fmt))


def clipboard_has_image() -> bool:
    """Windows only: an image (CF_DIB) is on the clipboard. Opens nothing."""
    return _win_clipboard_has(8)


def clipboard_has_text() -> bool:
    return _win_clipboard_has(13)  # CF_UNICODETEXT


def clipboard_image() -> str:
    """The image on the clipboard saved as a PNG in the attachments folder; its path.
    Windows and macOS. Raises AttachError when there is no image."""
    if sys.platform == "darwin":
        return _save_pasted(_mac_clipboard_png())
    if sys.platform != "win32":
        raise AttachError("/paste reads the Windows or macOS clipboard; use /attach <path> here.")
    import ctypes
    from ctypes import wintypes

    user32, kernel32 = ctypes.windll.user32, ctypes.windll.kernel32
    user32.GetClipboardData.restype = wintypes.HANDLE
    kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalLock.restype = ctypes.c_void_p
    kernel32.GlobalSize.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalSize.restype = ctypes.c_size_t
    kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
    cf_dib = 8
    if not user32.IsClipboardFormatAvailable(cf_dib):
        raise AttachError("There is no image on the clipboard.")
    if not user32.OpenClipboard(None):
        raise AttachError("The clipboard is busy; try again.")
    try:
        handle = user32.GetClipboardData(cf_dib)
        pointer = kernel32.GlobalLock(handle) if handle else None
        if not pointer:
            raise AttachError("There is no image on the clipboard.")
        try:
            dib = ctypes.string_at(pointer, kernel32.GlobalSize(handle))
        finally:
            kernel32.GlobalUnlock(handle)
    finally:
        user32.CloseClipboard()
    return _save_pasted(dib_to_png(dib))


# macOS: AppleScript prints the clipboard's PNG as «data PNGf<hex>». osascript
# ships with every Mac, so /paste needs nothing installed. A screenshot copied with
# Cmd+Ctrl+Shift+4 is on the clipboard as PNG.
_MAC_PNG_SCRIPT = "the clipboard as «class PNGf»"
_MAC_PNG_OUTPUT = re.compile(r"«data PNGf([0-9A-Fa-f]+)»")


def _mac_clipboard_png(run=None) -> bytes:
    import subprocess

    run = run or subprocess.run
    try:
        done = run(
            ["osascript", "-e", _MAC_PNG_SCRIPT],
            capture_output=True,
            timeout=15,
            encoding="utf-8",
            errors="replace",
        )
    except (OSError, subprocess.SubprocessError):
        raise AttachError("The clipboard could not be read (osascript); try again.") from None
    found = _MAC_PNG_OUTPUT.search(done.stdout or "") if done.returncode == 0 else None
    if not found:
        raise AttachError("There is no image on the clipboard.")
    data = bytes.fromhex(found.group(1))
    if len(data) > MAX_IMAGE_BYTES:
        data = _mac_shrink(data, run)
    if len(data) > MAX_IMAGE_BYTES:
        raise AttachError(
            "The image on the clipboard is over 3.75 MB; save it smaller and /attach it."
        )
    return data


# A full-screen Retina screenshot is often over the cap; sips (on every Mac) scales it down,
# longest side first to 2048, then smaller, keeping PNG. The original data is kept on failure.
_SHRINK_SIDES = (2048, 1600, 1200)


def _mac_shrink(data: bytes, run) -> bytes:
    import subprocess
    import tempfile

    with tempfile.TemporaryDirectory(prefix="minni-paste-") as folder:
        src = os.path.join(folder, "in.png")
        out = os.path.join(folder, "out.png")
        with open(src, "wb") as f:
            f.write(data)
        for side in _SHRINK_SIDES:
            try:
                done = run(
                    ["sips", "-Z", str(side), "-s", "format", "png", src, "--out", out],
                    capture_output=True,
                    timeout=30,
                )
            except (OSError, subprocess.SubprocessError):
                return data
            if done.returncode != 0 or not os.path.isfile(out):
                return data
            with open(out, "rb") as f:
                smaller = f.read()
            if len(smaller) <= MAX_IMAGE_BYTES:
                return smaller
    return data


def _save_pasted(data: bytes) -> str:
    os.makedirs(store_dir(), exist_ok=True)
    path = os.path.join(store_dir(), f"pasted-{hashlib.sha256(data).hexdigest()[:12]}.png")
    atomic.write_bytes(path, data)
    return path


_ANY_MARKER = re.compile(
    r"^\[Attached (?:file: (?P<file>[^\]\n]+)"
    r"|image: (?P<image>[^\]\n]*?) \(minni-image:[^)\n]*\))\]$",
    re.MULTILINE,
)


def display_line(names: list[str]) -> str:
    return "Attached: " + ", ".join(names) if names else ""


def for_display(text: str) -> str:
    """A stored user message as the app shows it: the marker lines become one
    "Attached: a.png, notes.txt" line, and the no-vision note is dropped."""
    names = [
        os.path.basename(m.group("file")) if m.group("file") else m.group("image")
        for m in _ANY_MARKER.finditer(text)
    ]
    if not names:
        return text
    body = _ANY_MARKER.sub("", text.replace(NO_VISION, "")).strip()
    return (f"{body}\n\n" if body else "") + display_line(names)


# The line the next model message carries after the user put files back or edited them in
# MinniCode Desktop (its review pane writes it).
NOTE_PREFIX = "[MinniCode Desktop: "


def strip_note(text: str) -> str:
    """A saved user message without the put-back note (for the transcript)."""
    marker = "\n\n" + NOTE_PREFIX
    cut = text.find(marker)
    return text[:cut] if cut >= 0 else text


def has_images(text: str) -> bool:
    return bool(IMAGE_MARKER.search(text or ""))


def image_block(stored: str) -> Optional[dict]:
    """An Anthropic image block for a stored copy, or None when it is gone."""
    path = os.path.join(store_dir(), stored)
    try:
        with open(path, "rb") as f:
            data = base64.b64encode(f.read()).decode("ascii")
    except OSError:
        return None
    media = IMAGE_TYPES.get(os.path.splitext(stored)[1].lower(), "image/png")
    return {"type": "image", "source": {"type": "base64", "media_type": media, "data": data}}


def content_blocks(text: str) -> list[dict]:
    """Text with image markers as Anthropic content blocks: the text kept whole (markers and
    all, so the transcript reads the same), each image right after its marker."""
    blocks: list[dict] = []
    at = 0
    for m in IMAGE_MARKER.finditer(text):
        blocks.append({"type": "text", "text": text[at : m.end()]})
        block = image_block(m.group(1))
        if block is not None:
            blocks.append(block)
        at = m.end()
    if at < len(text) or not blocks:
        blocks.append({"type": "text", "text": text[at:]})
    return blocks
