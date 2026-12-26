"""MinniCode on Windows as a uv tool.

The terminal is a one-line install, and the exe is for an app that needs it only. On Windows the
one-line install (minniai.com's minnicode.ps1) installs uv and MinniCode's wheel, as it does
on macOS and Linux. `minnicode update`:

- moves an exe install that has no app beside it to uv (`move_exe_install`), and
  retires the exe install only once the uv one has started and reported the right version;
- updates a uv install once every MinniCode window has closed (`update_when_closed`).

uv cannot replace a tool that is running on Windows, and a try that fails deletes the tool's
packages, so the running MinniCode and every later launch break. Nothing
here runs uv on MinniCode's own install while any MinniCode from it runs: `in_use` tells by
the files Windows keeps locked while a program runs from them.

uv comes from the user's PATH or, when there is none, from uv's own GitHub release, pinned by
version and SHA-256 below. The wheel comes from minniai.com by version and is checked against
its published SHA-256, as the exe always was. No PowerShell downloads anything here; the one
helper left running after MinniCode exits (`_spawn_after_exit`) only waits and runs the local
uv on the local, checked wheel.
"""

import hashlib
import os
import platform
import re
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path
from typing import Callable, Optional

UV_VERSION = "0.13.4"
# platform.machine() on Windows -> uv's release asset and its SHA-256 (read from the release's
# .sha256 files and the downloaded zip).
UV_ZIPS = {
    "AMD64": (
        "uv-x86_64-pc-windows-msvc.zip",
        "ccec7508a07d9933d7cb1261880633efcf1f30d6e6eddab21823f1dae6f23225",
    ),
    "ARM64": (
        "uv-aarch64-pc-windows-msvc.zip",
        "c4bc5a9534b2bb6a12fe29ea748445e1a6f9cb7bb275211c4fb74c52ecf317a5",
    ),
}
UV_URL = "https://github.com/astral-sh/uv/releases/download/{version}/{name}"
UV_PROGRAMS = ("uv.exe", "uvx.exe", "uvw.exe")
MAX_UV_ZIP_BYTES = 100 * 1024 * 1024
WHEEL_ASSET = "MinniCode.whl"
MAX_WHEEL_BYTES = 50 * 1024 * 1024
TOOL_NAME = "minnicode"
# The programs uv puts on PATH for MinniCode, and the tool's own interpreters: while any of
# them runs, Windows refuses to open it for writing.
BIN_PROGRAMS = ("minnicode.exe", "minni.exe", "minni-code.exe")
TOOL_PROGRAMS = ("python.exe", "pythonw.exe")
UPDATES_DIR = "updates"
RESULT_NAME = "result.txt"
# How long the helper waits for every MinniCode window to close before it gives up.
WAIT_MINUTES = 30
_SHA256 = re.compile(r"\b[0-9a-fA-F]{64}\b")


def _http(http):
    import httpx

    if http is not None:
        return http, False
    return httpx.Client(timeout=httpx.Timeout(60, connect=15), follow_redirects=True), True


def fetch(http, url: str, dest: Path, cap: int, headers=None) -> str:
    """Stream `url` to `dest` and return its SHA-256. Raises on any failure, and on a body over
    `cap` bytes."""
    client, own = _http(http)
    digest, size = hashlib.sha256(), 0
    try:
        with client.stream("GET", url, headers=headers or {}) as resp:
            resp.raise_for_status()
            with open(dest, "wb") as f:
                for chunk in resp.iter_bytes():
                    size += len(chunk)
                    if size > cap:
                        raise ValueError(f"the download is over {cap // 2**20} MB")
                    digest.update(chunk)
                    f.write(chunk)
    finally:
        if own:
            client.close()
    return digest.hexdigest()


def _published_sha256(http, url: str, headers) -> str:
    client, own = _http(http)
    try:
        resp = client.get(url, headers=headers)
        resp.raise_for_status()
        found = _SHA256.search(resp.text)
    finally:
        if own:
            client.close()
    if not found:
        raise ValueError("the published checksum file holds no SHA-256")
    return found.group(0).lower()


# ---- uv ----------------------------------------------------------------------------------


def uv_bin_dir() -> Path:
    """Where uv's own Windows installer puts uv, and where uv puts tools' commands."""
    return Path.home() / ".local" / "bin"


def find_uv() -> Optional[Path]:
    found = shutil.which("uv")
    if found:
        return Path(found)
    mine = uv_bin_dir() / "uv.exe"
    return mine if mine.is_file() else None


def get_uv(http, out, machine: Optional[str] = None) -> Path:
    """uv from PATH, or the pinned release unpacked into ~/.local/bin. Raises on any failure,
    with nothing left behind but what was there before."""
    found = find_uv()
    if found:
        return found
    machine = machine or platform.machine()
    if machine not in UV_ZIPS:
        raise ValueError(f"uv has no Windows build for this processor ({machine})")
    name, expected = UV_ZIPS[machine]
    folder = uv_bin_dir()
    folder.mkdir(parents=True, exist_ok=True)
    part = folder / f"{name}.download"
    out(f"Downloading uv {UV_VERSION} (the installer MinniCode uses) ...")
    try:
        actual = fetch(http, UV_URL.format(version=UV_VERSION, name=name), part, MAX_UV_ZIP_BYTES)
        if actual != expected:
            raise ValueError(f"uv's download does not match its checksum ({actual})")
        with zipfile.ZipFile(part) as archive:
            names = set(archive.namelist())
            if "uv.exe" not in names:
                raise ValueError("uv's download holds no uv.exe")
            for program in UV_PROGRAMS:
                if program in names:
                    (folder / program).write_bytes(archive.read(program))
    finally:
        try:
            part.unlink()
        except OSError:
            pass
    return folder / "uv.exe"


def _env() -> dict:
    from minni_code.install import selfmanage

    return selfmanage._scrubbed_env()


def tool_dirs(uv: Path) -> tuple:
    """(uv's tool folder, the folder of the tools' commands), as uv itself reports them."""

    def ask(*extra) -> Path:
        done = subprocess.run(
            [str(uv), "tool", "dir", *extra],
            capture_output=True,
            text=True,
            timeout=60,
            env=_env(),
            stdin=subprocess.DEVNULL,
        )
        text = (done.stdout or "").strip().splitlines()
        if done.returncode != 0 or not text:
            raise ValueError(f"uv could not say where its tools live ({done.stderr.strip()})")
        return Path(text[-1].strip())

    return ask(), ask("--bin")


def _locked(paths) -> list:
    busy = []
    for path in paths:
        try:
            with open(path, "r+b"):
                pass
        except FileNotFoundError:
            pass
        except PermissionError:
            busy.append(path)
        except OSError:
            pass
    return busy


def watched_files(tool_dir: Path, bin_dir: Path) -> list:
    scripts = tool_dir / TOOL_NAME / "Scripts"
    return [scripts / p for p in TOOL_PROGRAMS] + [bin_dir / p for p in BIN_PROGRAMS]


def in_use(tool_dir: Path, bin_dir: Path) -> bool:
    """True while any MinniCode from this uv install runs."""
    return bool(_locked(watched_files(tool_dir, bin_dir)))


def wheel_name(version: str) -> str:
    """uv needs a wheel's own file name to install it."""
    return f"minnicode-{version}-py3-none-any.whl"


def fetch_wheel(http, version: str, folder: Path, out) -> Path:
    """MinniCode's wheel for `version` from minniai.com, checked against its published SHA-256.
    Raises on any failure, leaving no partial file."""
    from minni_code.install import selfmanage

    folder.mkdir(parents=True, exist_ok=True)
    dest = folder / wheel_name(version)
    part = folder / (dest.name + ".download")
    out(f"Downloading MinniCode {version} ...")
    try:
        expected = _published_sha256(
            http, selfmanage.asset_url(version, WHEEL_ASSET + ".sha256"), selfmanage._HEADERS
        )
        actual = fetch(
            http,
            selfmanage.asset_url(version, WHEEL_ASSET),
            part,
            MAX_WHEEL_BYTES,
            selfmanage._HEADERS,
        )
        if actual != expected:
            raise ValueError(f"the download does not match the published checksum ({actual})")
        os.replace(part, dest)
    finally:
        try:
            part.unlink()
        except OSError:
            pass
    out(f"Checksum OK ({expected})")
    return dest


def install(uv: Path, wheel: Path, run: Callable[[list], int]) -> int:
    code = run([str(uv), "tool", "install", "--force", str(wheel)])
    if code == 0:
        run([str(uv), "tool", "update-shell"])  # puts the commands' folder on the user PATH
    return code


# ---- moving an exe install ---------------------------------------------------------------


def move_exe_install(
    http,
    exe: Path,
    version: str,
    out,
    run: Callable[[list], int],
    probe: Callable[[Path], Optional[str]],
    workdir: Path,
) -> int:
    """Install `version` through uv, prove it starts, then retire the exe install. Every
    failure before the last step leaves the exe install exactly as it was."""
    from minni_code.install import selfmanage

    out("MinniCode on Windows now installs through uv, as on macOS and Linux.")
    out(f"Moving this install from {exe.parent} ...")

    def stop(reason: str, outcome: str) -> int:
        out(reason)
        out("Nothing changed: this MinniCode still works. Try minnicode update again later.")
        selfmanage._event(outcome, version, reason)
        return 1

    try:
        uv = get_uv(http, out)
        tool_dir, bin_dir = tool_dirs(uv)
    except Exception as e:  # noqa: BLE001 - every failure here leaves the install alone
        return stop(f"Could not get uv ({e}).", "uv_failed")
    if in_use(tool_dir, bin_dir):
        return stop(
            "A MinniCode installed through uv is open. Close it, then run minnicode update.",
            "locked",
        )
    try:
        wheel = fetch_wheel(http, version, workdir, out)
    except Exception as e:  # noqa: BLE001
        return stop(f"The download failed ({e}).", "download_failed")
    if install(uv, wheel, run) != 0:
        _remove_quiet(wheel)
        return stop("uv could not install MinniCode.", "install_failed")
    _remove_quiet(wheel)
    from minni_code.install import winicon

    # MinniCode's icon and name in Task Manager (winicon.py): cosmetic, never fails the move.
    winicon.stamp_all(bin_dir, version)
    new = bin_dir / "minnicode.exe"
    installed = probe(new)
    if installed != version:
        seen = f"it reported {installed}" if installed else "it did not start"
        run([str(uv), "tool", "uninstall", TOOL_NAME])
        return stop(f"The uv install failed its check ({seen}), so it was removed.", "rolled_back")

    folder = exe.parent
    if (folder / selfmanage.SETUP_UNINSTALLER).is_file():
        selfmanage._spawn_setup_uninstall(folder / selfmanage.SETUP_UNINSTALLER)
        out("MinniCode-Setup's copy is uninstalled as soon as this MinniCode exits.")
    else:
        selfmanage._remove_from_user_path(folder)
        selfmanage._spawn_exe_cleanup(
            exe, also=[n for n in selfmanage.INSTALLED_FILES if n != exe.name]
        )
        out(f"The old copy in {folder} is deleted as soon as this MinniCode exits.")
    selfmanage._event("moved_to_uv", version)
    out(f"Moved. MinniCode {version} now runs from {bin_dir}.")
    out("Open a new terminal and type minnicode. Your settings, memory and sign-in stay.")
    return 0


def _remove_quiet(path: Path) -> None:
    try:
        path.unlink()
    except OSError:
        pass


# ---- updating a uv install on Windows ----------------------------------------------------


# PowerShell ends a single-quoted string at any of these, not only at the ASCII quote (its
# parser takes the curly ones too), and each is escaped by doubling it. Without that, a
# profile folder named O’Brien would break the helper's script and the update would never run.
_PS_QUOTES = ("'", "‘", "’", "‚", "‛")


def _ps(text) -> str:
    text = str(text)
    for quote in _PS_QUOTES:
        text = text.replace(quote, quote * 2)
    return text


def after_exit_script(
    pid: int,
    files: list,
    command: list,
    result: Path,
    label: str,
    then: list = None,
    minutes: int = WAIT_MINUTES,
) -> str:
    """PowerShell for the helper: wait for this process, then for every watched file to be
    free (no MinniCode from the install running), then run `command` once and write how it
    went to `result`. `then` runs after it only when it succeeded (the launcher's icon,
    winicon.py); its own result is not reported. It gives up after WAIT_MINUTES and says so in
    the same file."""
    watched = ",".join(f"'{_ps(f)}'" for f in files)
    program = _ps(command[0])
    args = " ".join(f"'{_ps(a)}'" for a in command[1:])
    after = ""
    if then:
        then_args = " ".join(f"'{_ps(a)}'" for a in then[1:])
        after = f"if ($rc -eq 0) {{ & '{_ps(then[0])}' {then_args} *> $null }}; "
    return (
        f"$p = {pid}; try {{ Wait-Process -Id $p -Timeout 300 -ErrorAction Stop }} catch {{}}; "
        f"$files = @({watched}); $free = $false; "
        f"for ($i = 0; $i -lt {minutes * 60}; $i++) {{ $busy = $false; "
        "foreach ($f in $files) { if (Test-Path -LiteralPath $f) { try { "
        "$s = [System.IO.File]::Open($f, 'Open', 'ReadWrite', 'None'); $s.Dispose() } "
        "catch { $busy = $true } } }; "
        "if (-not $busy) { $free = $true; break }; Start-Sleep -Seconds 1 }; "
        f"if (-not $free) {{ Set-Content -LiteralPath '{_ps(result)}' "
        f"-Value 'timeout {_ps(label)}'; exit }}; "
        f"& '{program}' {args} *> $null; $rc = $LASTEXITCODE; "
        f"{after}"
        # The label stays in single quotes: nothing in it is ever expanded.
        f"Set-Content -LiteralPath '{_ps(result)}' -Value ('done {_ps(label)} ' + $rc)"
    )


def _spawn_after_exit(
    files: list,
    command: list,
    result: Path,
    label: str,
    then: list = None,
    minutes: int = WAIT_MINUTES,
) -> None:
    from minni_code.install import selfmanage

    script = after_exit_script(os.getpid(), files, command, result, label, then, minutes)
    selfmanage._spawn_hidden(["powershell", "-NoProfile", "-Command", script])


def icon_command(tool_dir: Path, bin_dir: Path) -> list:
    """The new install's Python stamping its launchers (winicon.py), for the helper's `then`."""
    python = Path(tool_dir) / TOOL_NAME / "Scripts" / "python.exe"
    launchers = [str(Path(bin_dir) / name) for name in BIN_PROGRAMS]
    return [str(python), "-m", "minni_code.install.winicon", *launchers]


def updates_dir() -> Path:
    from minni_code.core import config as config_module

    return config_module.user_home_dir() / UPDATES_DIR


def _schedule(http, version: str, out, spawn=None, minutes: int = WAIT_MINUTES):
    """Download and check the wheel, and leave the helper that installs it once every MinniCode
    window has closed. (uv, wheel) or None, with what went wrong said."""
    uv = find_uv()
    if uv is None:
        from minni_code.install import selfmanage

        out("uv was not found. Run the install line again to update:")
        out(f"  {selfmanage.WINDOWS_INSTALL_LINE}")
        return None
    folder = updates_dir()
    try:
        tool_dir, bin_dir = tool_dirs(uv)
        wheel = fetch_wheel(http, version, folder, out)
    except Exception as e:  # noqa: BLE001 - nothing was changed
        out(f"The update could not start ({e}). Nothing changed.")
        return None
    result = folder / RESULT_NAME
    _remove_quiet(result)
    (spawn or _spawn_after_exit)(
        watched_files(tool_dir, bin_dir),
        [str(uv), "tool", "install", "--force", str(wheel)],
        result,
        f"update {version}",
        then=icon_command(tool_dir, bin_dir),
        **({} if minutes == WAIT_MINUTES else {"minutes": minutes}),
    )
    return uv, wheel


def update_when_closed(http, version: str, out, spawn=None) -> int:
    """`minnicode update` in a uv install on Windows: download and check the wheel now, and
    leave a helper to install it once every MinniCode window has closed."""
    if _schedule(http, version, out, spawn) is None:
        return 1
    out(f"MinniCode {version} is downloaded and checked.")
    out("It installs as soon as every MinniCode window is closed. Close this one now.")
    return 0


# The helper waits this long when the new version runs here: a session can last a working day.
RUN_HERE_WAIT_MINUTES = 24 * 60
STAGING_PREFIX = "run-"  # updates/run-<version>: the new version, run here until the install


def stage(uv: Path, wheel: Path, version: str, run=None) -> Optional[Path]:
    """Install the wheel into a side folder that nothing is running from, for this terminal to
    start now; the real install is the helper's. The launcher, or None when it did not work."""
    folder = updates_dir()
    for old in folder.glob(STAGING_PREFIX + "*"):  # an earlier one, unless a window still runs it
        if old.name != STAGING_PREFIX + version:
            shutil.rmtree(old, ignore_errors=True)
    place = folder / (STAGING_PREFIX + version)
    env = {**_env(), "UV_TOOL_DIR": str(place / "tools"), "UV_TOOL_BIN_DIR": str(place / "bin")}
    command = [str(uv), "tool", "install", "--force", str(wheel)]
    try:
        if run is not None:
            code = run(command, env)
        else:
            code = subprocess.run(
                command,
                env=env,
                capture_output=True,
                timeout=600,
                stdin=subprocess.DEVNULL,
            ).returncode
    except (OSError, subprocess.SubprocessError):
        return None
    launcher = place / "bin" / BIN_PROGRAMS[0]
    return launcher if code == 0 and launcher.exists() else None


def update_and_run_here(
    http, version: str, out, argv: list, spawn=None, run=None, call=None
) -> int:
    """The required update in a uv install on Windows (required_update.py): the helper
    installs it once this window closes, and the new version starts now in this terminal from
    a side folder. When the side folder does not work, the old lines ask to close and reopen."""
    from minni_code.install import required_update

    scheduled = _schedule(http, version, out, spawn, RUN_HERE_WAIT_MINUTES)
    if scheduled is None:
        from minni_code.install import selfmanage

        out(required_update.FAILED)
        out(f"  {selfmanage.WINDOWS_INSTALL_LINE}")
        return 1
    launcher = stage(*scheduled, version, run)
    if launcher is None:
        out(f"MinniCode {version} is downloaded and checked.")
        out("It installs as soon as this window is closed. Close it, then run minnicode again.")
        return 0
    out(required_update.STARTING.format(latest=version))
    try:
        sys.stdout.flush()
        return required_update.run_child([str(launcher), *argv], call)
    except OSError:
        out("It installs as soon as this window is closed. Close it, then run minnicode again.")
        return 0


def uninstall_when_closed(out, spawn=None, home_kept: bool = True) -> int:
    """`minnicode uninstall` in a uv install on Windows: uv removes it once every MinniCode
    window has closed (a removal while it runs fails half way). When the home is gone (a
    purge), the helper's result goes to the temp folder, so the home is not made again; no
    launch reads an uninstall's result."""
    uv = find_uv()
    if uv is None:
        out("uv was not found. Remove MinniCode with: uv tool uninstall minnicode")
        return 1
    try:
        tool_dir, bin_dir = tool_dirs(uv)
    except Exception as e:  # noqa: BLE001
        out(f"uv could not say where MinniCode is ({e}). Close MinniCode, then run:")
        out("  uv tool uninstall minnicode")
        return 1
    if home_kept:
        folder = updates_dir()
        folder.mkdir(parents=True, exist_ok=True)
        result = folder / RESULT_NAME
    else:
        import tempfile

        result = Path(tempfile.gettempdir()) / f"minnicode-uninstall-{RESULT_NAME}"
    (spawn or _spawn_after_exit)(
        watched_files(tool_dir, bin_dir),
        [str(uv), "tool", "uninstall", TOOL_NAME],
        result,
        "uninstall",
    )
    out("uv removes MinniCode as soon as every MinniCode window is closed.")
    return 0


def report_last_update(out, home: Optional[Path] = None) -> None:
    """At launch: say how the last update left by `update_when_closed` went, once."""
    folder = home / UPDATES_DIR if home is not None else updates_dir()
    result = folder / RESULT_NAME
    try:
        text = result.read_text(encoding="utf-8-sig").strip()
    except OSError:
        return
    _remove_quiet(result)
    words = text.split()
    if len(words) >= 3 and words[0] == "done" and words[1] == "update":
        if words[-1] == "0":
            out(f"MinniCode was updated to {words[2]}.")
            for wheel in folder.glob("minnicode-*.whl"):
                _remove_quiet(wheel)
        else:
            out(f"The update to {words[2]} did not finish (uv exit {words[-1]}).")
            out("Run minnicode update again; your settings and memory are untouched.")
    elif len(words) >= 3 and words[0] == "timeout" and words[1] == "update":
        out(f"The update to {words[2]} did not run: a MinniCode window stayed open.")
        out("Close every MinniCode window after minnicode update next time.")


def exe_install_moves(exe: Path) -> bool:
    """An exe install moves to uv unless there is a folder beside the exe. The installer makes
    none, so one is another program's, which may run this exe as its engine: a move would delete
    the exe under it. True only when the folder could be read."""
    if sys.platform != "win32":
        return False
    try:
        return not any(entry.is_dir() for entry in exe.parent.iterdir())
    except OSError:
        return False
