"""`minnicode update` and `minnicode uninstall`.

Update asks minniai.com for the current release tag and, when it is newer, installs it. On
Windows the terminal is a uv tool (`winuv.py`): an exe install with no
MinniCode Desktop beside it moves to uv, and a uv install updates once every MinniCode window
has closed. The exe that MinniCode Desktop runs as its engine updates itself: it downloads the
exe and its published SHA-256 from the same service, checks them, swaps the exe in, runs it
once and puts the old one back on any failure. It starts no PowerShell to download anything:
Defender's machine learning blocks "powershell -Command irm ... | iex"
started by MinniCode as Trojan:Win32/Commando.A!ml, and a blocked launch can leave no
exe at all. On macOS and Linux it runs the one-line installer (`uv`). An
installed release asks for the tag at every start too (`required_update.py`). These requests
carry the installed version and no key. minniai.com records each with the IP address it came from
and the approximate location of that address. What else goes to minniai.com: the sign-in
(`account/`), MinniCode Pro's turns (`llm/pro.py`) and a report the person sends
(`support/reports.py`). Every other model call goes straight to its provider (`llm/providers.py`).

Uninstall removes what the installer put down and nothing else: on Windows the exe, its two
command shims and the PATH entry; for a uv tool install, `uv tool uninstall minnicode`. It then
asks before deleting MinniCode's home (settings, keys, sessions, memories), keeping it unless
the user says yes or passes --purge. A development checkout is left alone with the right
command printed instead.
"""

import argparse
import os
import re
import shutil
import subprocess
import sys
import time
import zipfile
from pathlib import Path
from typing import Callable, Optional

from minni_code import IS_RELEASE, __version__

UPDATE_HOST = "minniai.com"
# Every request the update and the start's check make names the installed version (no key, no
# name, no machine), so minniai.com can count which versions updates come from
# (minniai.com's downloads.client_kind reads it).
USER_AGENT = f"MinniCode/{__version__}"
_HEADERS = {"User-Agent": USER_AGENT}
VERSION_URL = f"https://{UPDATE_HOST}/install/minnicode/version"
RELEASES_URL = f"https://{UPDATE_HOST}/install/minnicode/releases"
WINDOWS_INSTALL_LINE = f"irm https://{UPDATE_HOST}/install | iex"
POSIX_INSTALL_LINE = f"curl -fsSL https://{UPDATE_HOST}/install | sh"
OLDEST_INSTALLABLE = (0, 8, 4)
# Why nothing older is offered: every release before 0.8.4 updates by starting
# `powershell ... irm | iex`, which Microsoft Defender blocks as Trojan:Win32/Commando.A!ml, and
# a blocked update could leave no MinniCode.exe. minniai.com refuses them too (410).
_TOO_OLD = (
    "MinniCode {version} is no longer offered: releases before 0.8.4 update through a PowerShell "
    "line that Microsoft Defender blocks. The oldest you can install is 0.8.4."
)
VERSION_RE = re.compile(r"\d{1,4}\.\d{1,4}\.\d{1,4}")


def pinned_version_url(version: str) -> str:
    return asset_url(version, "version")


def asset_url(version: str, name: str) -> str:
    """One file of one release, by version: the route serves every published release."""
    return f"https://{UPDATE_HOST}/install/minnicode/v/{version}/{name}"


def install_line(windows: bool, version: Optional[str] = None) -> str:
    """The one-line installer, pinned to `version` when given. `version` must already match
    VERSION_RE (digits and dots), so it is safe inside the command line."""
    if windows:
        line = WINDOWS_INSTALL_LINE
        return f"$env:MINNICODE_VERSION = '{version}'; {line}" if version else line
    if version:
        return POSIX_INSTALL_LINE.replace("| sh", f"| MINNICODE_VERSION={version} sh")
    return POSIX_INSTALL_LINE


EXE_NAME = "MinniCode.exe"
OLD_EXE_NAME = "MinniCode.exe.old"
DOWNLOAD_NAME = "MinniCode.exe.download"
# A copy of the previous exe kept until the new one passes its check: running the new exe for
# that check runs its startup cleanup, which deletes MinniCode.exe.old in every version.
ROLLBACK_NAME = "MinniCode.exe.rollback"
# The exe is about 15 MB; a response many times that is not a MinniCode release.
MAX_EXE_BYTES = 200 * 1024 * 1024
_SHA256 = re.compile(r"\b[0-9a-fA-F]{64}\b")
# Everything the Windows installer writes into its folder; uninstall deletes only these.
INSTALLED_FILES = (
    EXE_NAME,
    OLD_EXE_NAME,
    DOWNLOAD_NAME,
    ROLLBACK_NAME,
    "minnicode.cmd",
    "minni.cmd",
)
# MinniCode-Setup.exe (MinniCode.iss) installs into the same folder and adds its own
# uninstaller and an Apps & features entry, keyed by this AppId (never change it: Windows
# recognises upgrades and the uninstall by it).
SETUP_APP_ID = "{3E242AB2-2A21-4150-A35C-85A5311AC599}"
SETUP_UNINSTALL_KEY = rf"Software\Microsoft\Windows\CurrentVersion\Uninstall\{SETUP_APP_ID}_is1"
SETUP_UNINSTALLER = "unins000.exe"


def install_kind(frozen=None, executable=None, prefix=None) -> str:
    """How this copy was installed: "exe" (the Windows one-line install), "uv" (the macOS
    and Linux one-line install, a uv tool) or "source" (a checkout, pip install -e)."""
    frozen = getattr(sys, "frozen", False) if frozen is None else frozen
    executable = Path(sys.executable if executable is None else executable)
    prefix = Path(sys.prefix if prefix is None else prefix)
    if frozen and executable.name.lower() == EXE_NAME.lower():
        return "exe"
    if prefix.name.lower() == "minnicode" and prefix.parent.name.lower() == "tools":
        return "uv"
    return "source"


def parse_tag(tag: str) -> Optional[tuple]:
    """ "minnicode-v0.7.0" or "0.7.0" -> (0, 7, 0); None when it is not a version."""
    text = (tag or "").strip().rsplit("-v", 1)[-1].lstrip("v")
    try:
        return tuple(int(part) for part in text.split("."))
    except ValueError:
        return None


def _get_json(url: str, http=None):
    """A bare GET to minniai.com's download service: no key, no header of ours."""
    import httpx

    client = http or httpx.Client(timeout=15)
    try:
        resp = client.get(url, headers=_HEADERS)
        resp.raise_for_status()
        return resp.json()
    finally:
        if http is None:
            client.close()


def latest_tag(http=None) -> str:
    """The release tag minniai.com is serving now."""
    return _tag_from(_get_json(VERSION_URL, http))


def release_tag(version: str, http=None) -> str:
    """The tag of one release by version: the download service confirms it exists."""
    return _tag_from(_get_json(pinned_version_url(version), http))


def _tag_from(data) -> str:
    tag = str((data or {}).get("tag") or "") if isinstance(data, dict) else ""
    if not parse_tag(tag):
        raise ValueError(f"the download service returned no usable release tag ({tag!r})")
    return tag


def release_tags(http=None) -> list:
    """Every release the download service can install, newest first."""
    data = _get_json(RELEASES_URL, http)
    tags = data.get("tags") if isinstance(data, dict) else None
    return [str(t) for t in tags or [] if parse_tag(str(t))]


def _shown() -> str:
    """This MinniCode as its messages name it: "0.15.3", or "dev (0.15.2)" for a build no
    release made (src/minni_code/__init__.py)."""
    return __version__ if IS_RELEASE else f"dev ({__version__})"


def _scrubbed_env() -> dict:
    """The installer's environment: no secrets, and no PSModulePath. A PowerShell 7 terminal
    passes its own module folders on, and Windows PowerShell 5.1 started with them cannot load
    Get-FileHash, so the update fails. Without it 5.1 builds its own default.

    No PyInstaller state either. The frozen exe's bootloader leaves _PYI_ARCHIVE_FILE,
    _PYI_APPLICATION_HOME_DIR and _PYI_PARENT_PROCESS_LEVEL in its environment; the new exe,
    started from the same path to prove it runs, reads them as its own and stops with
    "invalid originating onefile parent process", so the update rolls back.
    PYINSTALLER_RESET_ENVIRONMENT=1 is the bootloader's own switch
    for "this is a different program". Names are compared case-insensitively: Python
    upper-cases them on Windows."""
    from minni_code.tools.shell import child_env

    env = {
        k: v
        for k, v in child_env().items()
        if k.upper() != "PSMODULEPATH" and not k.upper().startswith("_PYI_")
    }
    env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
    return env


def _run(cmd: list) -> int:
    return subprocess.call(cmd, env=_scrubbed_env())


PROBE_TIMEOUT_S = 15
_VERSION_LINE = re.compile(r"^MinniCode (\d{1,4}\.\d{1,4}\.\d{1,4})\s*$")


def probe_version(exe: Path) -> Optional[str]:
    """The version a freshly installed exe reports, or None when it cannot start: a new
    release that does not run is rolled back instead of left in place."""
    try:
        done = subprocess.run(
            [str(exe), "--version"],
            capture_output=True,
            text=True,
            timeout=PROBE_TIMEOUT_S,
            env=_scrubbed_env(),
            stdin=subprocess.DEVNULL,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    match = _VERSION_LINE.match((done.stdout or "").strip())
    return match.group(1) if done.returncode == 0 and match else None


def _confirm(question: str, ask: Optional[Callable[[str], str]]) -> bool:
    answer = (ask or input)(f"{question} [y/N] ")
    return answer.strip().lower() in ("y", "yes")


def cleanup_old_exe(executable=None) -> None:
    """Delete the exe an update set aside, once it is no longer running. Best effort."""
    exe_dir = Path(sys.executable if executable is None else executable).parent
    try:
        (exe_dir / OLD_EXE_NAME).unlink()
    except OSError:
        pass


# ---- update ------------------------------------------------------------------------------


def list_releases(http=None, out=print) -> int:
    """`minnicode update --list`: what `minnicode update --version` can install."""
    try:
        tags = release_tags(http)
    except Exception as e:
        out(f"Could not list the releases: {e}")
        return 1
    current = parse_tag(__version__)
    out("MinniCode releases, newest first:")
    for tag in tags:
        version = parse_tag(tag)
        note = ""
        if version == current:
            note = "  (installed)"
        elif version < OLDEST_INSTALLABLE:
            note = "  (no longer offered: its update is blocked by Microsoft Defender)"
        out(f"  {'.'.join(map(str, version))}{note}")
    out("Install one with: minnicode update --version <version>")
    return 0


def update(
    check_only: bool = False,
    force: bool = False,
    kind: Optional[str] = None,
    http=None,
    run: Callable[[list], int] = _run,
    executable=None,
    out=print,
    version: Optional[str] = None,
    probe: Callable[[Path], Optional[str]] = probe_version,
    desktop: str = "swap",
    to_uv: Optional[bool] = None,
) -> int:
    """Install the latest release, or with `version` exactly that one (forward or back).
    `desktop` is what to do with an installed MinniCode Desktop: "swap" it in now, "stage" it
    for the app to restart into, or "skip" it. `to_uv` moves an exe install to uv (None: when
    `winuv.exe_install_moves` says so); a move happens even when the exe is up to date."""
    from minni_code.install import winuv

    kind = kind or install_kind()
    exe_path = Path(sys.executable if executable is None else executable)
    if to_uv is None:
        to_uv = kind == "exe" and winuv.exe_install_moves(exe_path)
    # A development version ("0.15.0.dev1") parses to None; () sorts below every release.
    current = parse_tag(__version__) or ()
    if version is not None:
        version = version.strip().lstrip("v")
        if not VERSION_RE.fullmatch(version):
            out(f"'{version}' is not a version; use one like 0.8.4 (minnicode update --list).")
            return 1
        target = parse_tag(version)
        if target < OLDEST_INSTALLABLE:
            out(_TOO_OLD.format(version=version))
            return 1
        try:
            tag = release_tag(version, http)
        except Exception as e:
            out(f"Could not find MinniCode {version} on the download service ({e}).")
            out("See what can be installed: minnicode update --list")
            return 1
        if target == current and not force and not to_uv:
            out(f"MinniCode {_shown()} is already installed.")
            return 0
        if check_only:
            out(f"MinniCode {_shown()} is installed; {tag} can be installed.")
            return 0
    else:
        try:
            tag = latest_tag(http)
        except Exception as e:
            out(f"Could not check for updates: {e}")
            out(f"To update by hand, run the install line again: {_install_line(kind)}")
            return 1
        target = parse_tag(tag)
        if not target > current and not force and not to_uv:
            out(f"MinniCode {_shown()} is up to date (latest release: {tag}).")
            return 0
        if check_only:
            if not target > current:
                out(f"MinniCode {_shown()} is up to date; minnicode update moves it to uv.")
            else:
                out(f"MinniCode {_shown()} is installed; {tag} is available. Run: minnicode update")
            return 0

    if kind == "source":
        out("This MinniCode runs from a development checkout; update it with git pull.")
        return 1
    number = tag.rsplit("-v", 1)[-1].lstrip("v")
    if to_uv:
        import tempfile

        with tempfile.TemporaryDirectory(prefix="minnicode-move-") as work:
            return winuv.move_exe_install(http, exe_path, number, out, run, probe, Path(work))

    if target < current:
        out(f"Rolling MinniCode back from {_shown()} to {tag} ...")
        out("  To return to the latest later: minnicode update")
    else:
        out(f"Updating MinniCode {_shown()} to {tag} ...")
    if kind == "uv" and sys.platform == "win32":
        return winuv.update_when_closed(http, number, out)
    if kind == "uv":
        return run(["sh", "-c", install_line(False, version)])
    code = _update_exe(http, executable, out, number, probe)
    if code == 0:
        exe = Path(sys.executable if executable is None else executable)
        _update_desktop(http, exe, out, number, desktop)
    return code


def _download_exe(http, version: str, dest: Path) -> str:
    """Stream the release's exe to `dest` and return its SHA-256. Raises on any failure."""
    import hashlib

    import httpx

    client = http or httpx.Client(timeout=httpx.Timeout(60, connect=15), follow_redirects=True)
    digest, size = hashlib.sha256(), 0
    try:
        with client.stream("GET", asset_url(version, EXE_NAME), headers=_HEADERS) as resp:
            resp.raise_for_status()
            with open(dest, "wb") as f:
                for chunk in resp.iter_bytes():
                    size += len(chunk)
                    if size > MAX_EXE_BYTES:
                        raise ValueError(f"the download is over {MAX_EXE_BYTES // 2**20} MB")
                    digest.update(chunk)
                    f.write(chunk)
    finally:
        if http is None:
            client.close()
    return digest.hexdigest()


def _published_sha256(http, version: str) -> str:
    import httpx

    client = http or httpx.Client(timeout=15, follow_redirects=True)
    try:
        resp = client.get(asset_url(version, EXE_NAME + ".sha256"), headers=_HEADERS)
        resp.raise_for_status()
        found = _SHA256.search(resp.text)
    finally:
        if http is None:
            client.close()
    if not found:
        raise ValueError("the published checksum file holds no SHA-256")
    return found.group(0).lower()


def _remove(path: Path) -> None:
    try:
        path.unlink()
    except OSError:
        pass


def _put_back(exe: Path, old: Path, rollback: Path) -> bool:
    """The previous exe back in its place, from the set-aside file or, when the new exe's
    startup cleanup already deleted that, from the rollback copy. The new exe is removed only
    while a previous one is there to replace it, so the folder is never left without an exe."""
    try:
        for source in (old, rollback):
            if source.exists():
                if exe.exists():
                    exe.unlink()
                source.rename(exe)
                break
        _remove(rollback)
        return exe.exists()
    except OSError:
        return False


def _put_back_or_say_how(exe: Path, old: Path, rollback: Path, out) -> None:
    if not _put_back(exe, old, rollback):
        source = old if old.exists() else rollback
        out("Putting the previous MinniCode back failed. Run this, then start MinniCode again:")
        out(f'  Rename-Item "{source}" {EXE_NAME}')


def _event(outcome: str, version: str, detail: str = "") -> None:
    """One update outcome in the local event log (eventlog.py)."""
    from minni_code.core import eventlog

    eventlog.record("update", detail, outcome=outcome, to=version, previous=__version__)


def _load_before_swap() -> None:
    """Import now everything the code after the swap uses for the first time.

    PyInstaller reads a frozen program's modules from its own exe, by path, and after the
    swap that path holds the new release: a module first imported then is read at the old
    archive's offsets from the new file ("Error -3 while decompressing data: incorrect header
    check") and the update rolls back. For example, child_env imports safety.child_rules
    lazily, first called by probe_version.
    tests/install/test_update_no_import_after_swap.py fails on any module loaded after the swap."""
    import codecs

    from minni_code.core import eventlog  # noqa: F401 - _event
    from minni_code.safety import child_rules as rules  # noqa: F401 - tools.shell.child_env

    _scrubbed_env()  # whatever else child_env and the probe's environment pull in
    codecs.lookup("cp437")  # zipfile decodes member names with it (stage_desktop)


def _update_exe(http, executable, out, version: str, probe=probe_version) -> int:
    """Download, check, swap, prove it starts; on any failure put the previous exe back.

    Windows keeps a running exe locked against delete but not against rename, so the running
    one is moved aside to MinniCode.exe.old and the next launch deletes it. No PowerShell is
    started (module docstring). Every failure path ends with an exe in place and says what
    happened; only a failure before the swap says nothing changed."""
    exe = Path(sys.executable if executable is None else executable)
    old = exe.with_name(OLD_EXE_NAME)
    part = exe.with_name(DOWNLOAD_NAME)
    rollback = exe.with_name(ROLLBACK_NAME)
    line = install_line(True, version)

    out(f"Downloading MinniCode {version} ...")
    try:
        expected = _published_sha256(http, version)
        actual = _download_exe(http, version, part)
    except Exception as e:  # noqa: BLE001 - any download failure leaves the install alone
        _remove(part)
        out(f"The download failed ({e}).")
        out(f"Try again later, or run the install line yourself: {line}")
        out("The update did not finish; nothing changed.")
        _event("download_failed", version, str(e))
        return 1
    except BaseException:
        _remove(part)
        raise
    if actual != expected:
        _remove(part)
        out(f"The download does not match the published checksum ({actual} != {expected}).")
        out("The update did not finish; nothing changed.")
        _event("checksum_mismatch", version)
        return 1
    out(f"Checksum OK ({expected})")

    _load_before_swap()
    try:
        shutil.copy2(exe, rollback)  # a running exe can be read; see ROLLBACK_NAME
        if old.exists():
            old.unlink()
        exe.rename(old)
    except OSError as e:
        _remove(part)
        _remove(rollback)
        out(f"Could not move the running MinniCode aside ({e}).")
        out(f"Close every MinniCode window and try again, or run: {line}")
        out("The update did not finish; nothing changed.")
        _event("locked", version, str(e))
        return 1

    try:
        part.rename(exe)
        installed = probe(exe)
    except BaseException as e:
        _put_back_or_say_how(exe, old, rollback, out)
        _remove(part)
        if not isinstance(e, Exception):
            raise
        out(f"The new version could not be put in place or started ({e}).")
        out("The update was rolled back.")
        _event("rolled_back", version, str(e))
        return 1

    if installed != version:
        _put_back_or_say_how(exe, old, rollback, out)
        seen = f"it reported {installed}" if installed else "it did not start"
        out(f"The new version failed its check ({seen}), so the update was rolled back.")
        _event("rolled_back", version, seen)
        return 1
    _remove(rollback)
    set_setup_version(installed)
    out(f"Updated to {installed}. Start MinniCode again to use the new version.")
    _event("updated", version)
    return 0


# ---- MinniCode Desktop --------------------------------------------------------------------

DESKTOP_DIR = "Desktop"
DESKTOP_NEW = "Desktop.new"
DESKTOP_OLD = "Desktop.old"
DESKTOP_EXE = "MinniCode Desktop.exe"
DESKTOP_ZIP = "MinniCode-Desktop.zip"
# Written last into Desktop.new: a folder without it is a half-finished download.
DESKTOP_MARKER = ".complete"
MAX_DESKTOP_ZIP_BYTES = 600 * 1024 * 1024
MAX_DESKTOP_UNPACKED_BYTES = 1500 * 1024 * 1024
MAX_DESKTOP_ENTRIES = 50_000


def _desktop_paths(exe_dir: Path) -> tuple:
    return exe_dir / DESKTOP_DIR, exe_dir / DESKTOP_NEW, exe_dir / DESKTOP_OLD


def desktop_installed(exe_dir: Path) -> bool:
    return (Path(exe_dir) / DESKTOP_DIR).is_dir()


def staged_desktop(exe_dir: Path) -> Optional[str]:
    """The version waiting in Desktop.new (complete, marker written), or None."""
    marker = Path(exe_dir) / DESKTOP_NEW / DESKTOP_MARKER
    try:
        text = marker.read_text(encoding="utf-8").strip()
    except OSError:
        return None
    return text if VERSION_RE.fullmatch(text) else None


def _rmtree_quiet(path: Path) -> None:
    shutil.rmtree(path, ignore_errors=True)


def _safe_unzip(archive: Path, dest: Path) -> None:
    """Unpack into `dest`, refusing any entry that would land outside it (zip-slip), a link, or
    an archive larger than a MinniCode Desktop release can be."""
    dest.mkdir(parents=True)
    root = os.path.realpath(dest)
    with zipfile.ZipFile(archive) as z:
        infos = z.infolist()
        if len(infos) > MAX_DESKTOP_ENTRIES:
            raise ValueError("the archive has too many files")
        if sum(i.file_size for i in infos) > MAX_DESKTOP_UNPACKED_BYTES:
            raise ValueError("the archive unpacks to more than a release can be")
        for info in infos:
            name = info.filename.replace("\\", "/")
            if not name or name.startswith("/") or re.match(r"^[A-Za-z]:", name):
                raise ValueError(f"the archive has an absolute path ({info.filename!r})")
            target = os.path.realpath(os.path.join(root, name))
            if os.path.commonpath([root, target]) != root:
                raise ValueError(f"the archive tries to write outside its folder ({name!r})")
            if (info.external_attr >> 16) & 0o170000 == 0o120000:
                raise ValueError(f"the archive holds a link ({name!r})")
            if name.endswith("/"):
                os.makedirs(target, exist_ok=True)
                continue
            os.makedirs(os.path.dirname(target), exist_ok=True)
            with z.open(info) as src, open(target, "wb") as out_file:
                shutil.copyfileobj(src, out_file)


def stage_desktop(http, exe_dir: Path, version: str, out) -> Optional[bool]:
    """Download MinniCode-Desktop.zip for `version`, check its published SHA-256 and unpack it
    into Desktop.new (marker last). True when staged; False after a failure (said in `out`,
    nothing changed); None when this release has no desktop build (an older release)."""
    import hashlib

    import httpx

    exe_dir = Path(exe_dir)
    _, new, _ = _desktop_paths(exe_dir)
    part = exe_dir / (DESKTOP_ZIP + ".download")
    client = http or httpx.Client(timeout=httpx.Timeout(60, connect=15), follow_redirects=True)
    try:
        sha = client.get(asset_url(version, DESKTOP_ZIP + ".sha256"), headers=_HEADERS)
        if sha.status_code == 404:
            return None
        sha.raise_for_status()
        found = _SHA256.search(sha.text)
        if not found:
            raise ValueError("the published checksum file holds no SHA-256")
        expected = found.group(0).lower()
        out(f"Downloading MinniCode Desktop {version} ...")
        digest, size = hashlib.sha256(), 0
        with client.stream("GET", asset_url(version, DESKTOP_ZIP), headers=_HEADERS) as resp:
            if resp.status_code == 404:
                return None
            resp.raise_for_status()
            with open(part, "wb") as f:
                for chunk in resp.iter_bytes():
                    size += len(chunk)
                    if size > MAX_DESKTOP_ZIP_BYTES:
                        raise ValueError(
                            f"the download is over {MAX_DESKTOP_ZIP_BYTES // 2**20} MB"
                        )
                    digest.update(chunk)
                    f.write(chunk)
        if digest.hexdigest() != expected:
            raise ValueError(f"the download does not match the published checksum ({expected})")
        _rmtree_quiet(new)
        _safe_unzip(part, new)
        (new / DESKTOP_MARKER).write_text(version, encoding="utf-8")
        return True
    except Exception as e:  # noqa: BLE001 - any failure leaves the installed app alone
        _rmtree_quiet(new)
        out(f"MinniCode Desktop was not updated ({e}). The installed app is unchanged.")
        _event("desktop_stage_failed", version, str(e))
        return False
    finally:
        _remove(part)
        if http is None:
            client.close()


def swap_desktop(exe_dir: Path, out) -> str:
    """Desktop to Desktop.old, Desktop.new to Desktop; on any failure Desktop.old goes back.
    Returns "done", "locked" (the app is running and holds its folder), "failed" or "nothing"
    (no complete Desktop.new)."""
    exe_dir = Path(exe_dir)
    current, new, old = _desktop_paths(exe_dir)
    version = staged_desktop(exe_dir)
    if version is None:
        return "nothing"
    try:
        _rmtree_quiet(old)
        if current.exists():
            current.rename(old)
    except OSError:
        # Windows refuses to rename a folder with a running program in it.
        return "locked"
    try:
        (new / DESKTOP_MARKER).unlink()
        new.rename(current)
    except OSError as e:
        out(f"Could not put MinniCode Desktop {version} in place ({e}).")
        try:
            if current.exists() and old.exists():
                _rmtree_quiet(current)
            if old.exists() and not current.exists():
                old.rename(current)
            (new / DESKTOP_MARKER).write_text(version, encoding="utf-8")
        except OSError:
            out(f'Rename "{old}" to "{current}" to get the previous app back.')
        _event("desktop_rolled_back", version, str(e))
        return "failed"
    _rmtree_quiet(old)
    _event("desktop_updated", version)
    return "done"


def _update_desktop(http, exe: Path, out, version: str, mode: str) -> None:
    """After the exe is updated: bring the Desktop folder to the same version, when one exists.
    mode "swap" (the terminal) swaps at once; "stage" (the app) only downloads, and the app
    asks the user to restart; "skip" does nothing."""
    exe_dir = exe.parent
    if mode == "skip" or not desktop_installed(exe_dir):
        return
    staged = stage_desktop(http, exe_dir, version, out)
    if staged is None:
        out("This release has no MinniCode Desktop build; the app was left as it is.")
        return
    if not staged or mode == "stage":
        if staged:
            out(f"MinniCode Desktop {version} is ready. Restart the app to finish.")
        return
    result = swap_desktop(exe_dir, out)
    if result == "done":
        out(f"MinniCode Desktop updated to {version}.")
    elif result == "locked":
        out(
            "Close MinniCode Desktop to finish the update; it finishes the next time you run "
            "`minnicode update` or open the app."
        )


def _pid_running(pid: int) -> bool:
    if sys.platform == "win32":
        import ctypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        handle = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return False
        try:
            code = ctypes.c_ulong()
            if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
                return False
            return code.value == 259  # STILL_ACTIVE
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


def finish_desktop(
    executable=None,
    wait_pid: Optional[int] = None,
    relaunch: bool = False,
    out=print,
    alive: Callable[[int], bool] = _pid_running,
    sleep: Callable[[float], None] = time.sleep,
    launch: Optional[Callable[[list], None]] = None,
    timeout: float = 60.0,
) -> int:
    """`minnicode update --finish-desktop`: wait for the app to exit, swap in the staged
    Desktop.new, and with `relaunch` start the new app. The app starts this and quits."""
    exe_dir = Path(sys.executable if executable is None else executable).parent
    if wait_pid is not None:
        waited = 0.0
        while alive(wait_pid):
            if waited >= timeout:
                out("MinniCode Desktop is still running; the update will finish next time.")
                return 1
            sleep(0.2)
            waited += 0.2
    result = swap_desktop(exe_dir, out)
    if result == "nothing":
        out("There is no MinniCode Desktop update waiting.")
    elif result == "locked":
        out("MinniCode Desktop is still running; the update will finish next time.")
        return 1
    elif result == "failed":
        return 1
    else:
        out("MinniCode Desktop is updated.")
    if relaunch:
        app = exe_dir / DESKTOP_DIR / DESKTOP_EXE
        if app.is_file():
            (launch or _spawn_hidden)([str(app)])
    return 0


def _install_line(kind: str) -> str:
    return WINDOWS_INSTALL_LINE if kind == "exe" or sys.platform == "win32" else POSIX_INSTALL_LINE


# ---- uninstall ---------------------------------------------------------------------------


def uninstall(
    yes: bool = False,
    purge: Optional[bool] = None,
    kind: Optional[str] = None,
    ask: Optional[Callable[[str], str]] = None,
    run: Callable[[list], int] = _run,
    executable=None,
    home=None,
    interactive: Optional[bool] = None,
    out=print,
) -> int:
    """purge: True deletes MinniCode's home without asking, False keeps it, None asks
    (and keeps it when --yes answers for the user)."""
    from minni_code.core import config as config_module

    kind = kind or install_kind()
    home = Path(home) if home is not None else config_module.user_home_dir()
    interactive = sys.stdin.isatty() if interactive is None else interactive

    if kind == "source":
        out("This MinniCode runs from a development checkout; remove it with:")
        out("  pip uninstall minnicode")
        return 1
    if not yes and not interactive:
        out("Uninstall needs a yes: run it in a terminal, or pass --yes.")
        return 2

    if kind == "exe":
        where = Path(sys.executable if executable is None else executable).parent
        what = f"MinniCode from {where}"
    else:
        what = "MinniCode (uv tool uninstall minnicode)"
    if not yes and not _confirm(f"Remove {what}?", ask):
        out("Nothing was removed.")
        return 0

    delete_home = purge
    if delete_home is None:
        delete_home = (
            False
            if yes or not home.exists()
            else _confirm(f"Also delete your settings, keys, sessions and memories in {home}?", ask)
        )
    if delete_home and home.exists():
        refused = _home_refusal(home)
        if refused:
            out(f"Kept {home}: {refused}")
        else:
            _forget_mcp_sign_ins(home, out)
            _rmtree(home)
            if home.exists():
                out(f"Some of {home} is in use and was kept; close MinniCode and delete it.")
            else:
                out(f"Deleted {home}.")
    elif home.exists():
        out(f"Kept your settings, keys, sessions and memories in {home}.")

    exe = Path(sys.executable if executable is None else executable)
    if kind == "uv" and sys.platform == "win32":
        from minni_code.install import winuv

        code = winuv.uninstall_when_closed(out, home_kept=home.exists())
    elif kind == "uv":
        code = _uninstall_uv(run, out)
    elif (exe.parent / SETUP_UNINSTALLER).is_file():
        code = _uninstall_setup(exe, out)
    else:
        code = _uninstall_exe(exe, out)
    if code == 0:
        out("MinniCode is uninstalled. Thanks for trying it.")
    return code


def _forget_mcp_sign_ins(home: Path, out) -> None:
    """MCP sign-in tokens and the model keys live in the system credential store, outside the
    home folder: a purge deletes the keys and every server's tokens first."""
    from minni_code.core import config as config_module
    from minni_code.core import keys

    try:
        keys.forget_all()
    except Exception as e:  # the purge goes on; say what was left
        out(f"Could not delete your model keys from the credential store: {e}")
    servers = config_module._read_json(home / "config.json").get("mcp_servers")
    names = [n for n in servers if isinstance(n, str)] if isinstance(servers, dict) else []
    if not names:
        return
    try:
        from minni_code.mcp import tokens

        store = tokens.store()
        for name in names:
            store.delete(f"mcp/{name}")
    except Exception as e:  # the purge goes on; say what was left
        out(f"Could not delete MCP sign-ins from the credential store: {e}")


def _home_refusal(home: Path) -> Optional[str]:
    """A reason not to rmtree this folder, or None. MINNI_CODE_HOME can point anywhere."""
    from minni_code.core.config import is_reparse_point

    resolved = home.resolve()
    if is_reparse_point(home):
        return "it is a link, so it was left as it is."
    if resolved == Path.home().resolve() or len(resolved.parts) <= 2:
        return "that is not a folder MinniCode owns."
    return None


def _rmtree(path: Path) -> None:
    """rmtree that clears the read-only bit and retries (the owner-only .env on Windows),
    and leaves whatever is still in use."""
    import stat

    def retry(func, target, *_):
        try:
            os.chmod(target, stat.S_IWRITE)
            func(target)
        except OSError:
            pass

    if sys.version_info >= (3, 12):
        shutil.rmtree(path, onexc=retry)
    else:
        shutil.rmtree(path, onerror=retry)


def _uninstall_uv(run, out) -> int:
    uv = shutil.which("uv") or next(
        (
            str(p)
            for p in (Path.home() / ".local" / "bin" / "uv", Path.home() / ".cargo" / "bin" / "uv")
            if p.exists()
        ),
        None,
    )
    if not uv:
        out("uv was not found. Remove MinniCode with: uv tool uninstall minnicode")
        return 1
    code = run([uv, "tool", "uninstall", "minnicode"])
    if code != 0:
        out("uv could not remove it. Close MinniCode, then run: uv tool uninstall minnicode")
    return code


def set_setup_version(version: str) -> bool:
    """After an update, the Apps & features entry of a MinniCode-Setup install shows the new
    version (Setup wrote the one it installed). Nothing to do for a one-line install."""
    if sys.platform != "win32" or not version:
        return False
    try:
        import winreg

        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER, SETUP_UNINSTALL_KEY, 0, winreg.KEY_SET_VALUE
        ) as key:
            winreg.SetValueEx(key, "DisplayVersion", 0, winreg.REG_SZ, version)
        return True
    except OSError:
        return False


def _uninstall_setup(exe: Path, out) -> int:
    """A MinniCode-Setup install: its own uninstaller removes the program, the shortcuts, the
    PATH entry and the Apps & features entry. It cannot delete the exe while this MinniCode
    runs, so a hidden helper starts it, silently, once this process has exited. The home was
    already kept or deleted above; the silent uninstaller never asks about it."""
    _spawn_setup_uninstall(exe.parent / SETUP_UNINSTALLER)
    out(
        "MinniCode-Setup's uninstaller removes the program, its shortcuts, the PATH entry and "
        "the Apps & features entry as soon as this MinniCode exits. Your projects folder is kept."
    )
    return 0


def _spawn_setup_uninstall(uninstaller: Path) -> None:
    """Run MinniCode-Setup's uninstaller, silently, once this process has exited."""
    script = (
        f"$p = {os.getpid()}; try {{ Wait-Process -Id $p -Timeout 300 -ErrorAction Stop }} "
        "catch {}; "
        f"Start-Process -FilePath '{_ps_quote(uninstaller)}' "
        "-ArgumentList '/VERYSILENT','/SUPPRESSMSGBOXES','/NORESTART'"
    )
    _spawn_hidden(["powershell", "-NoProfile", "-Command", script])


def _uninstall_exe(exe: Path, out) -> int:
    """Delete the installer's files now where Windows allows it, take the folder off the user
    PATH, and leave a hidden helper to delete the running exe (and the folder, if it is then
    empty) once this process exits."""
    folder = exe.parent
    for name in INSTALLED_FILES:
        if name == exe.name:
            continue
        try:
            (folder / name).unlink()
        except FileNotFoundError:
            pass
        except OSError as e:
            out(f"Could not delete {folder / name}: {e}")
    for name in (DESKTOP_DIR, DESKTOP_NEW, DESKTOP_OLD):
        if (folder / name).exists():
            shutil.rmtree(folder / name, ignore_errors=True)
            if (folder / name).exists():
                out(f"Could not delete all of {folder / name}: close MinniCode Desktop first.")
    removed = _remove_from_user_path(folder)
    if removed:
        out(f"Removed {folder} from your user PATH.")
    _spawn_exe_cleanup(exe)
    out(f"{exe.name} is deleted as soon as this window's MinniCode exits.")
    return 0


def _remove_from_user_path(folder: Path) -> bool:
    if sys.platform != "win32":
        return False
    import winreg

    target = str(folder).rstrip("\\").lower()
    with winreg.OpenKey(
        winreg.HKEY_CURRENT_USER, "Environment", 0, winreg.KEY_READ | winreg.KEY_WRITE
    ) as key:
        try:
            value, kind = winreg.QueryValueEx(key, "Path")
        except FileNotFoundError:
            return False
        parts = [p for p in str(value).split(";") if p]
        kept = [p for p in parts if os.path.expandvars(p).rstrip("\\").lower() != target]
        if len(kept) == len(parts):
            return False
        winreg.SetValueEx(key, "Path", 0, kind, ";".join(kept))
    _broadcast_environment_change()
    return True


def _broadcast_environment_change() -> None:
    """Tell Explorer the user environment changed, so new terminals see the PATH without a
    sign-out. Best effort."""
    try:
        import ctypes

        ctypes.windll.user32.SendMessageTimeoutW(
            0xFFFF, 0x001A, 0, "Environment", 0x0002, 2000, None
        )
    except Exception:
        pass


def _spawn_exe_cleanup(exe: Path, also=()) -> None:
    """Delete the running exe once it exits, then (after a pause, so a command shim that ran
    it has finished reading itself) the files named in `also` beside it, then the folder when
    it is empty."""
    later = ",".join(f"'{_ps_quote(exe.parent / name)}'" for name in also)
    rest = (
        f"Start-Sleep -Seconds 2; foreach ($f in @({later})) {{ "
        "Remove-Item -LiteralPath $f -Force -ErrorAction SilentlyContinue }; "
        if also
        else ""
    )
    script = (
        f"$exe = '{_ps_quote(exe)}'; $dir = Split-Path -Parent $exe; "
        "for ($i = 0; $i -lt 240; $i++) { "
        "try { if (Test-Path -LiteralPath $exe) { Remove-Item -LiteralPath $exe -Force "
        "-ErrorAction Stop }; break } catch { Start-Sleep -Milliseconds 500 } }; "
        f"{rest}"
        "if ((Test-Path -LiteralPath $dir) -and -not (Get-ChildItem -LiteralPath $dir -Force)) "
        "{ Remove-Item -LiteralPath $dir -Force }"
    )
    _spawn_hidden(["powershell", "-NoProfile", "-Command", script])


def _spawn_hidden(cmd: list) -> None:
    """Start a helper that outlives this process, with no window."""
    # New group, no window. Not DETACHED_PROCESS: PowerShell started without a console
    # exits at once without running the script.
    flags = 0x00000200 | 0x08000000
    # A terminal that runs its children in a kill-on-close job would end the helper with
    # this process; leave the job when it allows that.
    breakaway = 0x01000000
    try:
        subprocess.Popen(cmd, creationflags=flags | breakaway, close_fds=True, env=_scrubbed_env())
    except OSError:
        subprocess.Popen(cmd, creationflags=flags, close_fds=True, env=_scrubbed_env())


def _ps_quote(path: Path) -> str:
    return str(path).replace("'", "''")


# ---- command line ------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="minnicode")
    sub = parser.add_subparsers(dest="command", required=True)
    up = sub.add_parser("update", help="Install the latest MinniCode release, or a chosen one")
    up.add_argument("--check", action="store_true", help="Only say whether an update exists")
    up.add_argument("--force", action="store_true", help="Reinstall even when up to date")
    pick = up.add_mutually_exclusive_group()
    pick.add_argument(
        "--version",
        metavar="X.Y.Z",
        help="Install exactly this release, newer or older (a rollback); 0.8.4 is the oldest",
    )
    pick.add_argument("--list", action="store_true", help="List the releases that can be installed")
    up.add_argument(
        "--finish-desktop",
        action="store_true",
        help="Swap in a downloaded MinniCode Desktop update (the app starts this when it quits)",
    )
    up.add_argument("--wait-pid", type=int, help="With --finish-desktop: wait for this process")
    up.add_argument("--relaunch", action="store_true", help="With --finish-desktop: start the app")
    un = sub.add_parser("uninstall", help="Remove MinniCode from this computer")
    un.add_argument("--yes", action="store_true", help="Do not ask to confirm the removal")
    data = un.add_mutually_exclusive_group()
    data.add_argument(
        "--purge",
        action="store_true",
        help="Also delete MinniCode's home: settings, keys, sessions and memories",
    )
    data.add_argument("--keep-data", action="store_true", help="Keep MinniCode's home")
    return parser


def main(argv: list) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "update":
        if args.list:
            return list_releases()
        if args.finish_desktop:
            return finish_desktop(wait_pid=args.wait_pid, relaunch=args.relaunch)
        return update(check_only=args.check, force=args.force, version=args.version)
    purge = True if args.purge else False if args.keep_data else None
    return uninstall(yes=args.yes, purge=purge)
