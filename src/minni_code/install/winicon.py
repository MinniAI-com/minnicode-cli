"""MinniCode's name and icon on uv's launchers, on Windows.

The terminal on Windows is a uv tool: `minnicode.exe` is uv's own small launcher, which starts
the tool's Python. Task Manager shows it with no icon and no name. This
writes MinniCode's icon and a version block ("MinniCode", "MinniAI", the version) into each
launcher through the Windows resource API. It works on a copy beside the launcher, checks that
the copy still starts MinniCode, and only then puts it in place, so a failure leaves the
launcher as uv made it. A launcher is never changed while a MinniCode from it runs: this runs
right after uv installs (the move from the exe) or in winuv's after-close helper.

`python -m minni_code.install.winicon <launcher.exe>...` is what the helper runs.
"""

from __future__ import annotations

import os
import shutil
import struct
import subprocess
import sys
from pathlib import Path
from typing import Callable, Optional

ICON = Path(__file__).parent.parent / "assets" / "MinniCode.ico"
NAME = "MinniCode"
COMPANY = "Minni AI Corp."  # the legal name, like the installer's AppPublisher (CompanyName)
RT_ICON, RT_GROUP_ICON, RT_VERSION = 3, 14, 16
LANG_EN_US = 0x0409
CODEPAGE_UNICODE = 0x04B0
STRING_TABLE = f"{LANG_EN_US:04X}{CODEPAGE_UNICODE:04X}"
# How a launch remembers it already asked the helper to stamp (offer_at_launch).
TRIED_NAME = "icon-tried"
RESULT_NAME = "icon.txt"
RETRY_DAYS = 7


def _numbers(version: str) -> tuple:
    parts = []
    for piece in (version or "").split(".")[:4]:
        digits = "".join(ch for ch in piece if ch.isdigit())
        parts.append(min(int(digits or 0), 0xFFFF))
    return tuple(parts + [0] * (4 - len(parts)))


def _block(key: str, value=b"", children: bytes = b"", text: bool = True) -> bytes:
    """One VS_VERSION_INFO node: length, value length, type, key, padding, value, children."""
    key_bytes = (key + "\0").encode("utf-16-le")
    pad = (4 - (6 + len(key_bytes)) % 4) % 4
    if text and isinstance(value, str):
        value_bytes = (value + "\0").encode("utf-16-le")
        value_len, kind = len(value_bytes) // 2, 1
    else:
        value_bytes, value_len, kind = value, len(value), 0
    body = key_bytes + b"\0" * pad + value_bytes
    body += b"\0" * ((4 - (6 + len(body)) % 4) % 4)
    return struct.pack("<HHH", 6 + len(body) + len(children), value_len, kind) + body + children


def version_block(version: str, filename: str = "minnicode.exe") -> bytes:
    """The RT_VERSION resource: Task Manager's name for the process is its FileDescription."""
    a, b, c, d = _numbers(version)
    fixed = struct.pack(
        "<13I",
        0xFEEF04BD,  # signature
        0x00010000,  # structure version
        (a << 16) | b,
        (c << 16) | d,
        (a << 16) | b,
        (c << 16) | d,
        0x3F,  # flags mask
        0,  # flags
        0x40004,  # VOS_NT_WINDOWS32
        1,  # VFT_APP
        0,
        0,
        0,
    )
    strings = b"".join(
        _block(k, v)
        for k, v in (
            ("CompanyName", COMPANY),
            ("FileDescription", NAME),
            ("FileVersion", version),
            ("ProductName", NAME),
            ("ProductVersion", version),
            ("OriginalFilename", filename),
        )
    )
    table = _block("StringFileInfo", children=_block(STRING_TABLE, children=strings))
    var = _block(
        "VarFileInfo",
        children=_block(
            "Translation", struct.pack("<HH", LANG_EN_US, CODEPAGE_UNICODE), text=False
        ),
    )
    return _block("VS_VERSION_INFO", fixed, children=table + var, text=False)


def icon_entries(ico: bytes) -> list:
    """(width, height, colours, reserved, planes, bits, size, image) for each image in a .ico."""
    _, kind, count = struct.unpack_from("<HHH", ico, 0)
    if kind != 1 or not 0 < count < 64:
        raise ValueError("not an icon file")
    entries = []
    for i in range(count):
        w, h, colours, reserved, planes, bits, size, offset = struct.unpack_from(
            "<BBBBHHII", ico, 6 + 16 * i
        )
        image = ico[offset : offset + size]
        if len(image) != size:
            raise ValueError("a truncated icon file")
        entries.append((w, h, colours, reserved, planes, bits, size, image))
    return entries


def _kernel32():
    import ctypes
    from ctypes import wintypes

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.BeginUpdateResourceW.restype = wintypes.HANDLE
    k32.BeginUpdateResourceW.argtypes = [wintypes.LPCWSTR, wintypes.BOOL]
    k32.UpdateResourceW.restype = wintypes.BOOL
    k32.UpdateResourceW.argtypes = [
        wintypes.HANDLE,
        wintypes.LPVOID,
        wintypes.LPVOID,
        wintypes.WORD,
        wintypes.LPVOID,
        wintypes.DWORD,
    ]
    k32.EndUpdateResourceW.restype = wintypes.BOOL
    k32.EndUpdateResourceW.argtypes = [wintypes.HANDLE, wintypes.BOOL]
    return ctypes, k32


def image_end(data: bytes) -> int:
    """Where the program image ends: the end of its last section. uv's launcher keeps its
    script and the tool's Python path in bytes appended after it, which UpdateResource drops
    (a stamped launcher without them does not start)."""
    try:
        if data[:2] != b"MZ":
            raise ValueError
        pe = struct.unpack_from("<I", data, 0x3C)[0]
        if data[pe : pe + 4] != b"PE\0\0":
            raise ValueError
        sections = struct.unpack_from("<H", data, pe + 6)[0]
        optional = struct.unpack_from("<H", data, pe + 20)[0]
        table = pe + 24 + optional
        end = 0
        for i in range(sections):
            size, pointer = struct.unpack_from("<II", data, table + 40 * i + 16)
            end = max(end, pointer + size)
    except (struct.error, ValueError):
        raise ValueError("not a Windows program") from None
    if not 0 < end <= len(data):
        raise ValueError("not a Windows program")
    return end


def write_resources(exe: Path, version: str, ico: Path = ICON) -> None:
    """Icon and version block into `exe` itself, its appended data kept. Raises OSError when
    Windows refuses, ValueError when `exe` is not a program."""
    original = Path(exe).read_bytes()
    tail = original[image_end(original) :]
    _update_resources(exe, version, ico)
    if tail:
        stamped = Path(exe).read_bytes()
        stamped = stamped[: image_end(stamped)]
        Path(exe).write_bytes(stamped + tail)


def existing(exe: Path, kinds=(RT_ICON, RT_GROUP_ICON, RT_VERSION)) -> list:
    """(type, id, language) of each icon, icon group and version block already in `exe`. uv's
    launcher has its own (Python's icon, group 101, version 102): left in, Windows shows
    them instead of MinniCode's. Named resources are listed by name."""
    import ctypes
    from ctypes import wintypes

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.LoadLibraryExW.restype = wintypes.HMODULE
    k32.LoadLibraryExW.argtypes = [wintypes.LPCWSTR, wintypes.HANDLE, wintypes.DWORD]
    k32.FreeLibrary.argtypes = [wintypes.HMODULE]
    names_proc = ctypes.WINFUNCTYPE(
        wintypes.BOOL, wintypes.HMODULE, wintypes.LPVOID, wintypes.LPVOID, wintypes.LPARAM
    )
    langs_proc = ctypes.WINFUNCTYPE(
        wintypes.BOOL,
        wintypes.HMODULE,
        wintypes.LPVOID,
        wintypes.LPVOID,
        wintypes.WORD,
        wintypes.LPARAM,
    )
    k32.EnumResourceNamesW.argtypes = [
        wintypes.HMODULE,
        wintypes.LPVOID,
        names_proc,
        wintypes.LPARAM,
    ]
    k32.EnumResourceLanguagesW.argtypes = [
        wintypes.HMODULE,
        wintypes.LPVOID,
        wintypes.LPVOID,
        langs_proc,
        wintypes.LPARAM,
    ]
    module = k32.LoadLibraryExW(str(exe), None, 0x2 | 0x20)  # as a data file, as an image
    if not module:
        raise OSError(ctypes.get_last_error(), f"cannot read {exe}'s resources")
    found = []
    try:
        for kind in kinds:
            names = []

            def on_name(_m, _t, name, _p, names=names):
                names.append(name if name < 0x10000 else ctypes.wstring_at(name))
                return True

            k32.EnumResourceNamesW(module, kind, names_proc(on_name), 0)
            for name in names:
                langs = []

                def on_lang(_m, _t, _n, lang, _p, langs=langs):
                    langs.append(lang)
                    return True

                key = name if isinstance(name, int) else ctypes.c_wchar_p(name)
                k32.EnumResourceLanguagesW(module, kind, key, langs_proc(on_lang), 0)
                found.extend((kind, name, lang) for lang in langs)
    finally:
        k32.FreeLibrary(module)
    return found


def _update_resources(exe: Path, version: str, ico: Path) -> None:
    import ctypes as _ctypes

    entries = icon_entries(Path(ico).read_bytes())
    old = existing(exe)
    ctypes, k32 = _kernel32()
    handle = k32.BeginUpdateResourceW(str(exe), False)
    if not handle:
        raise OSError(_ctypes.get_last_error(), f"cannot open {exe} for its resources")
    keep = []  # the buffers must outlive EndUpdateResourceW

    def put(kind: int, number: int, data: bytes) -> None:
        buffer = ctypes.create_string_buffer(data, len(data))
        keep.append(buffer)
        if not k32.UpdateResourceW(handle, kind, number, LANG_EN_US, buffer, len(data)):
            raise OSError(_ctypes.get_last_error(), "a resource was refused")

    try:
        for kind, name, lang in old:  # uv's icon and version go first (no data = delete)
            key = name if isinstance(name, int) else ctypes.c_wchar_p(name)
            keep.append(key)
            if not k32.UpdateResourceW(handle, kind, key, lang, None, 0):
                raise OSError(_ctypes.get_last_error(), "an old resource could not be removed")
        group = struct.pack("<HHH", 0, 1, len(entries))
        for number, (w, h, colours, reserved, planes, bits, size, image) in enumerate(entries, 1):
            put(RT_ICON, number, image)
            group += struct.pack("<BBBBHHIH", w, h, colours, reserved, planes, bits, size, number)
        put(RT_GROUP_ICON, 1, group)
        put(RT_VERSION, 1, version_block(version, Path(exe).name.lower()))
    except OSError:
        k32.EndUpdateResourceW(handle, True)  # discard
        raise
    if not k32.EndUpdateResourceW(handle, False):
        raise OSError(_ctypes.get_last_error(), f"{exe} could not be written")


def description(exe: Path) -> str:
    """The FileDescription in `exe`'s version block, or "" when it has none."""
    if sys.platform != "win32":
        return ""
    import ctypes
    from ctypes import wintypes

    version = ctypes.WinDLL("version", use_last_error=True)
    version.GetFileVersionInfoSizeW.restype = wintypes.DWORD
    version.GetFileVersionInfoSizeW.argtypes = [wintypes.LPCWSTR, wintypes.LPVOID]
    version.GetFileVersionInfoW.restype = wintypes.BOOL
    version.GetFileVersionInfoW.argtypes = [
        wintypes.LPCWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.LPVOID,
    ]
    version.VerQueryValueW.restype = wintypes.BOOL
    version.VerQueryValueW.argtypes = [
        wintypes.LPCVOID,
        wintypes.LPCWSTR,
        ctypes.POINTER(wintypes.LPVOID),
        ctypes.POINTER(wintypes.UINT),
    ]
    size = version.GetFileVersionInfoSizeW(str(exe), None)
    if not size:
        return ""
    data = ctypes.create_string_buffer(size)
    if not version.GetFileVersionInfoW(str(exe), 0, size, data):
        return ""
    pointer, length = wintypes.LPVOID(), wintypes.UINT()
    query = f"\\StringFileInfo\\{STRING_TABLE}\\FileDescription"
    if not version.VerQueryValueW(data, query, ctypes.byref(pointer), ctypes.byref(length)):
        return ""
    return ctypes.wstring_at(pointer.value, max(0, length.value - 1)) if length.value else ""


def is_stamped(exe: Path) -> bool:
    return description(exe) == NAME


def starts(exe: Path) -> bool:
    """The launcher still starts MinniCode: `<exe> --version` prints its name."""
    try:
        done = subprocess.run(
            [str(exe), "--version"],
            capture_output=True,
            text=True,
            timeout=60,
            stdin=subprocess.DEVNULL,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return done.returncode == 0 and done.stdout.strip().startswith(NAME)


def stamp(
    exe: Path,
    version: str,
    check: Callable[[Path], bool] = starts,
    ico: Path = ICON,
) -> str:
    """Stamp one launcher: "stamped", "already", "missing", or "failed: <why>". The launcher
    itself changes only by a rename of a checked copy onto it."""
    exe = Path(exe)
    if not exe.is_file():
        return "missing"
    if is_stamped(exe):
        return "already"
    copy = exe.with_name(exe.stem + "-stamping" + exe.suffix)
    try:
        shutil.copy2(exe, copy)
        write_resources(copy, version, ico)
        if not check(copy):
            return "failed: the stamped copy did not start MinniCode"
        os.replace(copy, exe)
        return "stamped"
    except (OSError, ValueError) as e:
        return f"failed: {e}"
    finally:
        try:
            copy.unlink()
        except OSError:
            pass


def stamp_all(bin_dir: Path, version: str, names=None, check=starts) -> dict:
    """Every MinniCode launcher uv put in `bin_dir`; nothing raises (the icon is cosmetic)."""
    from minni_code.install import winuv

    return {
        name: stamp(Path(bin_dir) / name, version, check) for name in (names or winuv.BIN_PROGRAMS)
    }


def _tool_layout() -> Optional[tuple]:
    """(uv's tool folder, the launcher on PATH) when this process is MinniCode's uv tool."""
    from minni_code.install import winuv

    python = Path(sys.executable)
    scripts = python.parent
    tool = scripts.parent
    if scripts.name.lower() != "scripts" or tool.name.lower() != winuv.TOOL_NAME:
        return None
    found = shutil.which("minnicode")
    if not found:
        return None
    return tool.parent, Path(found)


def offer_at_launch(home: Path, spawn=None, today: Optional[float] = None) -> bool:
    """A launcher installed before this release (or by the install line) has no icon yet, and
    cannot be changed while it runs: leave winuv's after-close helper to stamp it once every
    MinniCode window has closed. At most once every RETRY_DAYS. True when a helper was left."""
    import time

    if sys.platform != "win32":
        return False
    from minni_code import workspace

    if workspace.exempt() or os.environ.get("MINNICODE_NO_NOTICES"):
        return False
    layout = _tool_layout()
    if layout is None:
        return False
    tool_dir, launcher = layout
    if is_stamped(launcher):
        return False
    from minni_code.install import winuv

    folder = Path(home) / winuv.UPDATES_DIR
    tried = folder / TRIED_NAME
    now = time.time() if today is None else today
    try:
        if now - tried.stat().st_mtime < RETRY_DAYS * 86400:
            return False
    except OSError:
        pass
    try:
        folder.mkdir(parents=True, exist_ok=True)
        tried.write_text("", encoding="utf-8")
        os.utime(tried, (now, now))
    except OSError:
        return False
    names = [n for n in winuv.BIN_PROGRAMS if (launcher.parent / n).is_file()]
    (spawn or winuv._spawn_after_exit)(
        winuv.watched_files(tool_dir, launcher.parent),
        [
            sys.executable,
            "-m",
            "minni_code.install.winicon",
            *(str(launcher.parent / n) for n in names),
        ],
        folder / RESULT_NAME,
        "icon",
    )
    return True


def main(argv: list) -> int:
    from minni_code import __version__

    results = [stamp(Path(path), __version__) for path in argv]
    return 0 if all(r in ("stamped", "already", "missing") for r in results) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
