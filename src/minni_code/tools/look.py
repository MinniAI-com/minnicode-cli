"""look: a picture of the window of a program MinniCode started, such as a game it opened.
Only a window owned by a process this session started
with run_shell background or window (shell._BACKGROUND), or by one of its children (the game is
the shell's child): never another program's window, never the screen. Windows only for now.

The picture is saved in MinniCode's attachment store and goes to the model at the next step as
a short message of MinniCode's own (agent._deliver_looks), the same way a pasted image does. A
model that cannot see images gets a vision model's description of the picture as the tool's
result (look_handoff.py), or, with no such model, is refused before anything is captured
(agent._invoke_tool)."""

import ctypes
import hashlib
import os
import sys
from ctypes import wintypes
from typing import Optional

from minni_code.core import atomic
from minni_code.tools.fs import ToolError

# Pictures waiting for the next step, as attachment markers (agent._deliver_looks takes them).
_PENDING: list = []
_FROM_FILES: set = set()  # the markers that are picture files, for the line the person sees
# Halved until the picture fits what one image may weigh (attachments.MAX_IMAGE_BYTES).
MAX_SIDE = 1600
LOOK_PREFIX = "(MinniCode: the picture look took, for you to examine; not the person's words.)"


def sent_note(marker: str) -> str:
    """The line the person sees each time a picture goes to the model (Rich markup escaped)."""
    from rich.markup import escape

    label = marker.split("Attached image: ", 1)[-1].split(" (minni-image:", 1)[0]
    if marker in _FROM_FILES:
        return escape(f"Sent the picture {label} to the model.")
    return escape(f"Sent a picture of the window '{label.removesuffix('.png')}' to the model.")


def take_pending() -> list:
    out = list(_PENDING)
    _PENDING.clear()
    return out


def look_at_file(root: str, path: str) -> str:
    """Queue a picture file for the model: a frame the program drew to a file, a screenshot, an
    asset: a model that cannot reach a screen by clicking still sees a picture it drew itself.
    The same places read_file may read; never a secrets file."""
    from minni_code.engine import attachments
    from minni_code.tools import fs

    full = fs._resolve(root, path)
    if not os.path.isfile(full):
        raise ToolError(f"{path} is not a file. Draw or save the picture first, then look.")
    if not attachments.is_image(full):
        raise ToolError(f"{path} is not a picture look can send (PNG, JPEG, GIF or WebP).")
    try:
        marker = attachments.marker(full)
    except attachments.AttachError as e:
        raise ToolError(str(e)) from e
    _FROM_FILES.add(marker)
    _PENDING.append(marker)
    return f"Sent the picture {path}; it comes in the next message."


def look(root: str, pid: int = None, path: str = None, question: str = None) -> str:
    """Capture the largest visible window of the background process `pid` started this
    session (or of its children), or take the picture file `path`, and queue it for the
    model. `question` is for a model that cannot see: the vision model that describes the
    picture answers it (look_handoff.py); a model that sees the picture needs none."""
    from minni_code.tools import shell

    if path:
        return look_at_file(root, str(path))
    if pid is None:
        raise ToolError("look needs a pid (a window this session opened) or a path (a picture).")
    try:
        pid = int(pid)
    except (TypeError, ValueError) as e:
        raise ToolError(f"pid must be a number, got {pid!r}") from e
    entry = shell._BACKGROUND.get(pid)
    if entry is None:
        raise ToolError(
            f"pid {pid} is not a running background process this session started; look only "
            "sees those. Start the program with run_shell background true first."
        )
    if sys.platform != "win32":
        raise ToolError("look works on Windows only for now; read_output reads what it prints.")
    found = largest_window(process_tree(pid))
    if found is None:
        return (
            f"pid {pid} ({entry['command']}) has no window open yet (a console program's output "
            "is read with read_output). Wait a moment and look again."
        )
    hwnd, title = found
    width, height, rgb = capture(hwnd)
    if len(set(rgb)) == 1 and rgb[0] == rgb[0][:3] * width:
        # One colour everywhere: a window off the screen comes back all black, and reported as
        # "Captured" the model spends looks and relaunches on a game that draws fine.
        r, g, b = rgb[0][0], rgb[0][1], rgb[0][2]
        return (
            f"The window '{title}' of pid {pid} ({width}x{height}) gave one flat colour, "
            f"RGB({r}, {g}, {b}), so no picture was sent. Either that is all it shows, or "
            "Windows did not draw it: it is minimized, off the screen, or has not painted yet. "
            "This says nothing about what the program draws: draw one frame to a picture file "
            "with its own code and look at that file (look with path), or ask the person what "
            "they see."
        )
    png = _fit(width, height, rgb)
    _PENDING.append(store(png, title))
    return (
        f"Captured the window '{title}' of pid {pid} ({width}x{height}); the picture comes in "
        "the next message."
    )


def has_window(pid: int) -> bool:
    """Whether the background process `pid` shows a window look could capture. False off
    Windows and on any error: it only decides whether to ask for a look."""
    if sys.platform != "win32":
        return False
    try:
        return largest_window(process_tree(pid)) is not None
    except Exception:  # noqa: BLE001 - a question about the screen never breaks a turn
        return False


def store(png: bytes, title: str) -> str:
    """Save the picture in MinniCode's attachment store; the marker that sends it."""
    from minni_code.engine import attachments

    name = hashlib.sha256(png).hexdigest()[:16] + ".png"
    target = os.path.join(attachments.store_dir(), name)
    if not os.path.isfile(target):
        os.makedirs(attachments.store_dir(), exist_ok=True)
        atomic.write_bytes(target, png)
    label = (title or "window").replace("]", "").replace("(", "").replace(")", "")
    return f"[Attached image: {label}.png (minni-image:{name})]"


def _fit(width: int, height: int, rgb: list) -> bytes:
    from minni_code.engine import attachments

    while True:
        png = attachments._png(width, height, rgb)
        if len(png) <= attachments.MAX_IMAGE_BYTES and max(width, height) <= MAX_SIDE:
            return png
        rgb = [halve_row(row) for row in rgb[::2]]
        width, height = (width + 1) // 2, len(rgb)


def halve_row(row: bytes) -> bytes:
    """Every other RGB pixel of a row."""
    out = bytearray()
    for i in range(0, len(row), 6):
        out += row[i : i + 3]
    return bytes(out)


# --- Windows -------------------------------------------------------------------------------

_DLLS: dict = {}


def _dlls() -> tuple:
    """kernel32, user32 and gdi32 of look's own, with every handle typed: an untyped 64-bit
    handle overflows a C int, and typing the shared ctypes.windll would
    change it for every other module."""
    if not _DLLS:
        k32, user32, gdi32 = (ctypes.WinDLL(n) for n in ("kernel32", "user32", "gdi32"))
        h, i, u = wintypes.HANDLE, ctypes.c_int, wintypes.UINT
        k32.CreateToolhelp32Snapshot.argtypes, k32.CreateToolhelp32Snapshot.restype = (
            [wintypes.DWORD, wintypes.DWORD],
            h,
        )
        k32.Process32FirstW.argtypes = k32.Process32NextW.argtypes = [h, ctypes.c_void_p]
        k32.CloseHandle.argtypes = [h]
        user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.c_void_p]
        user32.IsWindowVisible.argtypes = user32.IsIconic.argtypes = [wintypes.HWND]
        user32.GetClientRect.argtypes = [wintypes.HWND, ctypes.c_void_p]
        user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, i]
        user32.GetDC.argtypes, user32.GetDC.restype = [wintypes.HWND], h
        user32.ReleaseDC.argtypes = [wintypes.HWND, h]
        user32.PrintWindow.argtypes = [wintypes.HWND, h, u]
        gdi32.CreateCompatibleDC.argtypes, gdi32.CreateCompatibleDC.restype = [h], h
        gdi32.CreateCompatibleBitmap.argtypes = [h, i, i]
        gdi32.CreateCompatibleBitmap.restype = h
        gdi32.SelectObject.argtypes, gdi32.SelectObject.restype = [h, h], h
        gdi32.DeleteObject.argtypes = gdi32.DeleteDC.argtypes = [h]
        gdi32.GetDIBits.argtypes = [h, h, u, u, ctypes.c_void_p, ctypes.c_void_p, u]
        _DLLS["all"] = (k32, user32, gdi32)
    return _DLLS["all"]


class _Entry(ctypes.Structure):
    _fields_ = [
        ("dwSize", wintypes.DWORD),
        ("cntUsage", wintypes.DWORD),
        ("th32ProcessID", wintypes.DWORD),
        ("th32DefaultHeapID", ctypes.c_size_t),
        ("th32ModuleID", wintypes.DWORD),
        ("cntThreads", wintypes.DWORD),
        ("th32ParentProcessID", wintypes.DWORD),
        ("pcPriClassBase", ctypes.c_long),
        ("dwFlags", wintypes.DWORD),
        ("szExeFile", ctypes.c_wchar * 260),
    ]


def process_tree(pid: int) -> set:
    """`pid` and every process below it, from a Toolhelp snapshot."""
    k32 = _dlls()[0]
    snap = k32.CreateToolhelp32Snapshot(0x2, 0)  # TH32CS_SNAPPROCESS
    parents: dict = {}
    try:
        entry = _Entry()
        entry.dwSize = ctypes.sizeof(_Entry)
        ok = k32.Process32FirstW(snap, ctypes.byref(entry))
        while ok:
            parents.setdefault(entry.th32ParentProcessID, set()).add(entry.th32ProcessID)
            ok = k32.Process32NextW(snap, ctypes.byref(entry))
    finally:
        k32.CloseHandle(snap)
    tree, todo = {pid}, [pid]
    while todo:
        for child in parents.get(todo.pop(), ()):
            if child not in tree:
                tree.add(child)
                todo.append(child)
    return tree


def windows_of(pids: set) -> list:
    """(hwnd, title, width, height) of each visible, unminimized top-level window those
    processes own."""
    user32 = _dlls()[1]
    found = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def each(hwnd, _):
        owner = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        if owner.value in pids and user32.IsWindowVisible(hwnd) and not user32.IsIconic(hwnd):
            rect = wintypes.RECT()
            user32.GetClientRect(hwnd, ctypes.byref(rect))
            title = ctypes.create_unicode_buffer(256)
            user32.GetWindowTextW(hwnd, title, 256)
            found.append((hwnd, title.value, rect.right - rect.left, rect.bottom - rect.top))
        return True

    user32.EnumWindows(each, 0)
    return found


def largest_window(pids: set) -> Optional[tuple]:
    """(hwnd, title) of the biggest window those processes show, or None."""
    shown = [w for w in windows_of(pids) if w[2] > 0 and w[3] > 0]
    if not shown:
        return None
    hwnd, title, _w, _h = max(shown, key=lambda w: w[2] * w[3])
    return hwnd, title


class _Header(ctypes.Structure):
    _fields_ = [
        ("biSize", wintypes.DWORD),
        ("biWidth", ctypes.c_long),
        ("biHeight", ctypes.c_long),
        ("biPlanes", wintypes.WORD),
        ("biBitCount", wintypes.WORD),
        ("biCompression", wintypes.DWORD),
        ("biSizeImage", wintypes.DWORD),
        ("biXPelsPerMeter", ctypes.c_long),
        ("biYPelsPerMeter", ctypes.c_long),
        ("biClrUsed", wintypes.DWORD),
        ("biClrImportant", wintypes.DWORD),
    ]


def drawn(raw: bytes) -> bool:
    """Whether a BGRX picture holds more than one colour (the fourth byte ignored). A window
    not composed comes back one colour, which is a failed capture, not a picture."""
    pixels = len(raw) // 4
    if not pixels:
        return False
    return any(raw[i::4].count(raw[i]) != pixels for i in range(3))


def capture(hwnd) -> tuple:
    """(width, height, top-down RGB rows) of the window's client area, drawn by the window
    itself (PrintWindow), so another window over it does not end up in the picture."""
    _k32, user32, gdi32 = _dlls()
    rect = wintypes.RECT()
    user32.GetClientRect(hwnd, ctypes.byref(rect))
    width, height = rect.right - rect.left, rect.bottom - rect.top
    if width <= 0 or height <= 0:
        raise ToolError("The window has no size to capture.")
    screen = user32.GetDC(None)
    dc = gdi32.CreateCompatibleDC(screen)
    bitmap = gdi32.CreateCompatibleBitmap(screen, width, height)
    old = gdi32.SelectObject(dc, bitmap)
    try:
        # PW_CLIENTONLY | PW_RENDERFULLCONTENT: the client area as composed (a game's GPU
        # surface). A window not composed (hidden, minimized, just opened) comes back as one
        # colour with success: all black, or all white or black with the fourth byte set.
        # That is drawn again with
        # PW_CLIENTONLY alone (the window paints it).
        buf = None
        for flags in (0x1 | 0x2, 0x1):
            if not user32.PrintWindow(hwnd, dc, flags):
                continue
            header = _Header()
            header.biSize = ctypes.sizeof(_Header)
            header.biWidth, header.biHeight = width, -height  # negative: top row first
            header.biPlanes, header.biBitCount = 1, 32
            buf = ctypes.create_string_buffer(width * height * 4)
            if not gdi32.GetDIBits(dc, bitmap, 0, height, buf, ctypes.byref(header), 0):
                raise ToolError("Windows could not read the window's picture.")
            if drawn(buf.raw):
                break
        if buf is None:
            raise ToolError("Windows could not draw that window into a picture.")
    finally:
        gdi32.SelectObject(dc, old)
        gdi32.DeleteObject(bitmap)
        gdi32.DeleteDC(dc)
        user32.ReleaseDC(None, screen)
    return width, height, bgrx_rows(buf.raw, width, height)


def bgrx_rows(data: bytes, width: int, height: int) -> list:
    """32-bit BGRX pixels, top row first, as RGB rows for attachments._png."""
    rows = []
    stride = width * 4
    for y in range(height):
        line = data[y * stride : (y + 1) * stride]
        rgb = bytearray(width * 3)
        rgb[0::3] = line[2::4]
        rgb[1::3] = line[1::4]
        rgb[2::3] = line[0::4]
        rows.append(bytes(rgb))
    return rows
