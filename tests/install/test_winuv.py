"""MinniCode on Windows as a uv tool (winuv.py): `minnicode update` moves an exe install to uv,
with the exe kept for an app that runs this engine. No test runs the real uv
(conftest.no_real_uv): each piece is stood in for here."""

import hashlib
import io
import json
import os
import subprocess
import sys
import time
import zipfile
from pathlib import Path

import httpx
import pytest

from minni_code import VERSION_LONG, __version__
from minni_code.install import required_update, selfmanage, winicon, winuv
from minni_code.memory import control
from tests.cases import each_case

WHEEL = b"PK-not-really-a-wheel"
VERSION = "9.9.9"


class Service:
    """minniai.com's download routes for the wheel, as MockTransport answers."""

    def __init__(self, latest=VERSION, wheel=WHEEL, sha=None):
        self.latest, self.wheel, self.seen = latest, wheel, []
        self.sha = sha or hashlib.sha256(wheel).hexdigest()

    def client(self):
        return httpx.Client(transport=httpx.MockTransport(self))

    def __call__(self, request):
        path = request.url.path
        self.seen.append((path, request.headers.get("user-agent")))
        asset = path.rsplit("/", 1)[-1]
        if asset == "version":
            return httpx.Response(200, content=json.dumps({"tag": f"minnicode-v{self.latest}"}))
        if asset == "MinniCode.whl":
            return httpx.Response(200, content=self.wheel)
        if asset == "MinniCode.whl.sha256":
            return httpx.Response(200, content=f"{self.sha}  MinniCode.whl")
        return httpx.Response(404)


class Runs:
    def __init__(self, codes=None):
        self.cmds, self.codes = [], dict(codes or {})

    def __call__(self, cmd):
        self.cmds.append(cmd)
        return self.codes.get(cmd[2] if len(cmd) > 2 else "", 0)


@pytest.fixture
def fake_uv(tmp_path, monkeypatch):
    """A uv that is only a path, with its tool folders in tmp_path, and every helper recorded."""
    uv = tmp_path / "uvbin" / "uv.exe"
    tool_dir, bin_dir = tmp_path / "tools", tmp_path / "bin"
    monkeypatch.setattr(winuv, "get_uv", lambda http, out: uv)
    monkeypatch.setattr(winuv, "find_uv", lambda: uv)
    monkeypatch.setattr(winuv, "tool_dirs", lambda u: (tool_dir, bin_dir))
    spawned = {"cleanup": [], "setup": [], "path": []}
    monkeypatch.setattr(
        selfmanage,
        "_spawn_exe_cleanup",
        lambda exe, also=(): spawned["cleanup"].append((exe, also)),
    )
    monkeypatch.setattr(selfmanage, "_spawn_setup_uninstall", lambda u: spawned["setup"].append(u))
    monkeypatch.setattr(
        selfmanage, "_remove_from_user_path", lambda f: spawned["path"].append(f) or True
    )
    return uv, tool_dir, bin_dir, spawned


def _exe(tmp_path, *extra):
    folder = tmp_path / "LocalAppData" / "MinniCode"
    folder.mkdir(parents=True)
    exe = folder / "MinniCode.exe"
    exe.write_bytes(b"OLD-EXE")
    for name in extra:
        (folder / name).write_text("x")
    return exe


def _move(tmp_path, exe, service, run, probe):
    out = []
    code = winuv.move_exe_install(
        service.client(), exe, VERSION, out.append, run, probe, tmp_path / "work"
    )
    return code, out


# ---- moving an exe install ---------------------------------------------------------------


def test_an_exe_install_moves_to_uv_and_retires_the_exe_only_after_the_check(
    tmp_path, fake_uv, monkeypatch
):
    uv, _, bin_dir, spawned = fake_uv
    stamped = []
    monkeypatch.setattr(
        winicon, "stamp_all", lambda folder, version: stamped.append((folder, version))
    )
    exe = _exe(tmp_path, "minnicode.cmd", "minni.cmd")
    run, probed = Runs(), []
    code, out = _move(tmp_path, exe, Service(), run, lambda p: probed.append(p) or VERSION)
    assert code == 0
    wheel = tmp_path / "work" / winuv.wheel_name(VERSION)
    assert run.cmds == [
        [str(uv), "tool", "install", "--force", str(wheel)],
        [str(uv), "tool", "update-shell"],
    ]
    assert stamped == [(bin_dir, VERSION)]  # MinniCode's icon and name on the new launchers
    assert probed == [bin_dir / "minnicode.exe"]
    assert spawned["path"] == [exe.parent]
    [(cleaned, also)] = spawned["cleanup"]
    assert cleaned == exe and "minnicode.cmd" in also and "minni.cmd" in also
    assert exe.name not in also
    assert exe.read_bytes() == b"OLD-EXE"  # the helper deletes it after exit, not now
    assert not wheel.exists()
    assert any("Moved." in line for line in out)


def test_a_setup_install_moves_through_its_own_uninstaller(tmp_path, fake_uv):
    _, _, _, spawned = fake_uv
    exe = _exe(tmp_path, selfmanage.SETUP_UNINSTALLER)
    code, _ = _move(tmp_path, exe, Service(), Runs(), lambda p: VERSION)
    assert code == 0
    assert spawned["setup"] == [exe.parent / selfmanage.SETUP_UNINSTALLER]
    assert spawned["path"] == [] and spawned["cleanup"] == []


def test_a_uv_install_that_fails_its_check_is_removed_and_the_exe_kept(tmp_path, fake_uv):
    uv, _, _, spawned = fake_uv
    exe = _exe(tmp_path)
    run = Runs()
    code, out = _move(tmp_path, exe, Service(), run, lambda p: None)
    assert code == 1
    assert run.cmds[-1] == [str(uv), "tool", "uninstall", "minnicode"]
    assert spawned == {"cleanup": [], "setup": [], "path": []}
    assert any("still works" in line for line in out)


def test_a_failed_uv_install_changes_nothing(tmp_path, fake_uv):
    _, _, _, spawned = fake_uv
    exe = _exe(tmp_path)
    run = Runs(codes={"install": 2})
    code, out = _move(tmp_path, exe, Service(), run, lambda p: VERSION)
    assert code == 1 and len(run.cmds) == 1
    assert spawned == {"cleanup": [], "setup": [], "path": []}


def test_a_checksum_mismatch_installs_nothing(tmp_path, fake_uv):
    _, _, _, spawned = fake_uv
    exe = _exe(tmp_path)
    run = Runs()
    code, out = _move(tmp_path, exe, Service(sha="0" * 64), run, lambda p: VERSION)
    assert code == 1 and run.cmds == []
    assert not list((tmp_path / "work").glob("*"))
    assert spawned == {"cleanup": [], "setup": [], "path": []}


def test_an_open_uv_minnicode_stops_the_move_before_uv_runs(tmp_path, fake_uv, monkeypatch):
    monkeypatch.setattr(winuv, "in_use", lambda t, b: True)
    exe = _exe(tmp_path)
    run = Runs()
    code, out = _move(tmp_path, exe, Service(), run, lambda p: VERSION)
    assert code == 1 and run.cmds == []
    assert any("Close it" in line for line in out)


def test_no_uv_means_nothing_changes(tmp_path, monkeypatch):
    def broken(http, out):
        raise ValueError("no network")

    monkeypatch.setattr(winuv, "get_uv", broken)
    exe = _exe(tmp_path)
    run = Runs()
    code, out = _move(tmp_path, exe, Service(), run, lambda p: VERSION)
    assert code == 1 and run.cmds == [] and exe.read_bytes() == b"OLD-EXE"


def test_the_wheel_request_names_only_the_installed_version(tmp_path, fake_uv):
    service = Service()
    _move(tmp_path, _exe(tmp_path), service, Runs(), lambda p: VERSION)
    paths = [p for p, _ in service.seen]
    assert f"/install/minnicode/v/{VERSION}/MinniCode.whl" in paths
    assert f"/install/minnicode/v/{VERSION}/MinniCode.whl.sha256" in paths
    assert {ua for _, ua in service.seen} == {selfmanage.USER_AGENT}


# ---- which installs move -----------------------------------------------------------------


def test_only_an_exe_with_no_folder_beside_it_moves(tmp_path, monkeypatch):
    """A folder there is another program's, which may run this exe as its engine."""
    monkeypatch.undo()  # the real rule, not conftest's stand-in
    monkeypatch.setattr(winuv.sys, "platform", "win32")
    exe = _exe(tmp_path)
    assert winuv.exe_install_moves(exe)
    (exe.parent / "app").mkdir()
    assert not winuv.exe_install_moves(exe)
    assert not winuv.exe_install_moves(tmp_path / "gone" / "MinniCode.exe")  # it cannot be read
    monkeypatch.setattr(winuv.sys, "platform", "darwin")
    assert not winuv.exe_install_moves(_exe(tmp_path / "b"))


def test_update_moves_an_up_to_date_exe_install(tmp_path, monkeypatch):
    monkeypatch.setattr(winuv, "exe_install_moves", lambda exe: True)
    moved = []
    monkeypatch.setattr(
        winuv,
        "move_exe_install",
        lambda http, exe, version, out, run, probe, work: moved.append((exe, version)) or 0,
    )
    exe = _exe(tmp_path)
    code = selfmanage.update(
        kind="exe", http=Service(latest=__version__).client(), executable=exe, out=print
    )
    assert code == 0 and moved == [(exe, __version__)]


def test_an_update_that_says_so_never_moves(tmp_path, monkeypatch):
    """A program that runs the exe as its engine updates it with to_uv=False."""
    monkeypatch.setattr(winuv, "exe_install_moves", lambda exe: True)
    monkeypatch.setattr(winuv, "move_exe_install", lambda *a: pytest.fail("moved"))
    out = []
    selfmanage.update(
        kind="exe",
        http=Service(latest=__version__).client(),
        executable=_exe(tmp_path),
        out=out.append,
        to_uv=False,
    )
    assert "up to date" in out[0]


# ---- updating and removing a uv install on Windows ---------------------------------------


def test_a_uv_update_on_windows_waits_for_every_window_to_close(tmp_path, fake_uv, monkeypatch):
    uv, tool_dir, bin_dir, _ = fake_uv
    monkeypatch.setattr(selfmanage.sys, "platform", "win32")
    calls = []
    monkeypatch.setattr(winuv, "_spawn_after_exit", lambda *a, **k: calls.append((*a, k)))
    out, run = [], Runs()
    code = selfmanage.update(kind="uv", http=Service().client(), run=run, out=out.append)
    assert code == 0 and run.cmds == []  # nothing runs uv while this MinniCode is open
    [(files, command, result, label, extra)] = calls
    wheel = winuv.updates_dir() / winuv.wheel_name(VERSION)
    assert wheel.read_bytes() == WHEEL
    assert command == [str(uv), "tool", "install", "--force", str(wheel)]
    assert tool_dir / "minnicode" / "Scripts" / "python.exe" in files
    assert bin_dir / "minnicode.exe" in files
    assert result == winuv.updates_dir() / winuv.RESULT_NAME and label == f"update {VERSION}"
    # Then the new install's Python puts MinniCode's icon on its launchers (winicon.py).
    python = str(tool_dir / "minnicode" / "Scripts" / "python.exe")
    assert extra["then"][:3] == [python, "-m", "minni_code.install.winicon"]
    assert str(bin_dir / "minnicode.exe") in extra["then"]
    assert any("every MinniCode window is closed" in line for line in out)


def test_a_uv_uninstall_on_windows_waits_too(tmp_path, fake_uv, monkeypatch):
    uv, _, _, _ = fake_uv
    monkeypatch.setattr(selfmanage.sys, "platform", "win32")
    calls = []
    monkeypatch.setattr(winuv, "_spawn_after_exit", lambda *a, **k: calls.append((*a, k)))
    run = Runs()
    code = selfmanage.uninstall(kind="uv", yes=True, run=run, home=tmp_path / "absent", out=print)
    assert code == 0 and run.cmds == []
    assert calls[0][1] == [str(uv), "tool", "uninstall", "minnicode"]


def test_a_purge_on_windows_uv_leaves_the_home_deleted(tmp_path, fake_uv, monkeypatch):
    """The purge used to delete the home, then the helper's result folder made it again,
    without its owner-only access list, and "Deleted" was not true."""
    from minni_code.core import config as config_module

    monkeypatch.setattr(selfmanage.sys, "platform", "win32")
    calls = []
    monkeypatch.setattr(winuv, "_spawn_after_exit", lambda *a, **k: calls.append(a))
    home = config_module.user_home_dir()
    home.mkdir(parents=True, exist_ok=True)
    (home / "config.json").write_text("{}", encoding="utf-8")
    out = []
    code = selfmanage.uninstall(
        kind="uv", yes=True, purge=True, run=Runs(), home=home, out=out.append
    )
    assert code == 0 and f"Deleted {home}." in out
    assert not home.exists()
    result = Path(calls[0][2])
    assert home not in result.parents


def _case_test_the_next_launch_says_how_the_update_went_once(tmp_path, text, words):
    folder = tmp_path / winuv.UPDATES_DIR
    folder.mkdir()
    (folder / winuv.RESULT_NAME).write_text(text + "\n", encoding="utf-8")
    (folder / winuv.wheel_name("9.9.9")).write_bytes(WHEEL)
    out = []
    winuv.report_last_update(out.append, home=tmp_path)
    assert words in " ".join(out)
    assert not (folder / winuv.RESULT_NAME).exists()
    assert (folder / winuv.wheel_name("9.9.9")).exists() == (words != "updated to 9.9.9")
    winuv.report_last_update(out.append, home=tmp_path)
    assert len([line for line in out if words in line]) == 1


def test_the_next_launch_says_how_the_update_went_once(tmp_path):
    each_case(
        _case_test_the_next_launch_says_how_the_update_went_once,
        "text, words",
        [
            ("done update 9.9.9 0", "updated to 9.9.9"),
            ("done update 9.9.9 2", "did not finish"),
            ("timeout update 9.9.9", "stayed open"),
        ],
        tmp_path=tmp_path,
    )


def test_no_result_says_nothing(tmp_path):
    out = []
    winuv.report_last_update(out.append, home=tmp_path)
    assert out == []


# ---- getting uv --------------------------------------------------------------------------


def _uv_zip() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as archive:
        for name in winuv.UV_PROGRAMS:
            archive.writestr(name, f"{name} bytes")
    return buf.getvalue()


def _uv_routes(body):
    return httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200, content=body)))


def test_uv_is_downloaded_pinned_and_checked(tmp_path, monkeypatch):
    monkeypatch.undo()
    monkeypatch.setattr(winuv.shutil, "which", lambda name: None)
    monkeypatch.setattr(winuv, "uv_bin_dir", lambda: tmp_path / "bin")
    body = _uv_zip()
    name = winuv.UV_ZIPS["AMD64"][0]
    monkeypatch.setitem(winuv.UV_ZIPS, "AMD64", (name, hashlib.sha256(body).hexdigest()))
    uv = winuv.get_uv(_uv_routes(body), print, machine="AMD64")
    assert uv == tmp_path / "bin" / "uv.exe" and uv.read_text() == "uv.exe bytes"
    assert sorted(p.name for p in (tmp_path / "bin").iterdir()) == sorted(winuv.UV_PROGRAMS)


def test_a_uv_download_that_does_not_match_its_pin_leaves_nothing(tmp_path, monkeypatch):
    monkeypatch.undo()
    monkeypatch.setattr(winuv.shutil, "which", lambda name: None)
    monkeypatch.setattr(winuv, "uv_bin_dir", lambda: tmp_path / "bin")
    with pytest.raises(ValueError, match="checksum"):
        winuv.get_uv(_uv_routes(_uv_zip()), print, machine="AMD64")
    assert list((tmp_path / "bin").iterdir()) == []


def test_uv_on_path_is_used_as_it_is(tmp_path, monkeypatch):
    monkeypatch.undo()
    monkeypatch.setattr(winuv.shutil, "which", lambda name: str(tmp_path / "uv.exe"))
    assert winuv.get_uv(None, print) == tmp_path / "uv.exe"


def test_the_uv_pin_is_a_real_version_with_both_processors():
    assert set(winuv.UV_ZIPS) == {"AMD64", "ARM64"}
    for name, sha in winuv.UV_ZIPS.values():
        assert name.endswith("-pc-windows-msvc.zip") and len(sha) == 64
    assert winuv.UV_URL.startswith("https://github.com/astral-sh/uv/releases/download/")


# ---- the real Windows pieces -------------------------------------------------------------


@pytest.mark.skipif(sys.platform != "win32", reason="Windows file locks")
def test_a_running_program_reads_as_in_use_and_a_closed_one_does_not(tmp_path):
    tool_dir, bin_dir = tmp_path / "tools", tmp_path / "bin"
    scripts = tool_dir / "minnicode" / "Scripts"
    scripts.mkdir(parents=True)
    bin_dir.mkdir()
    # Any program that runs on its own, under the tool's interpreter's name.
    python = scripts / "python.exe"
    python.write_bytes((Path(os.environ["SystemRoot"]) / "System32" / "PING.EXE").read_bytes())
    assert not winuv.in_use(tool_dir, bin_dir)
    proc = subprocess.Popen(
        [str(python), "-n", "30", "127.0.0.1"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
    )
    try:
        time.sleep(1)
        assert winuv.in_use(tool_dir, bin_dir)
    finally:
        proc.kill()
        proc.wait()
    time.sleep(0.5)
    assert not winuv.in_use(tool_dir, bin_dir)


@pytest.mark.skipif(sys.platform != "win32", reason="the helper is Windows PowerShell")
def test_the_after_exit_helper_waits_runs_once_and_says_how_it_went(tmp_path):
    marker = tmp_path / "ran.txt"
    result = tmp_path / "result.txt"
    sleeper = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(2)"])
    command = [sys.executable, "-c", f"open(r'{marker}', 'w').write('ran')"]
    script = winuv.after_exit_script(
        sleeper.pid, [tmp_path / "absent.exe"], command, result, "update 9.9.9"
    )
    started = time.monotonic()
    subprocess.run(["powershell", "-NoProfile", "-Command", script], timeout=120, check=True)
    assert time.monotonic() - started >= 1  # it waited for the process
    assert marker.read_text() == "ran"
    assert result.read_text(encoding="utf-8-sig").strip() == "done update 9.9.9 0"
    sleeper.wait()


@pytest.mark.skipif(sys.platform != "win32", reason="the helper is Windows PowerShell")
def test_the_helper_survives_curly_quotes_and_never_expands_the_label(tmp_path):
    # PowerShell ends a single-quoted string at ’ too: a profile folder named O’Brien broke the
    # script. The label is never expanded, whatever it holds.
    folder = tmp_path / "O’Brien ‘x’"
    folder.mkdir()
    marker, result = folder / "ran.txt", folder / "result.txt"
    command = [sys.executable, "-c", f"open(r'{marker}', 'w').write('ran')"]
    script = winuv.after_exit_script(
        os.getpid() + 999_999, [folder / "absent.exe"], command, result, "update $(whoami)"
    )
    subprocess.run(["powershell", "-NoProfile", "-Command", script], timeout=120, check=True)
    assert marker.read_text() == "ran"
    assert result.read_text(encoding="utf-8-sig").strip() == "done update $(whoami) 0"


def test_the_launch_note_names_the_move(monkeypatch, capsys):
    from minni_code import __main__ as main_mod

    monkeypatch.setattr(selfmanage, "install_kind", lambda: "exe")
    monkeypatch.setattr(winuv, "exe_install_moves", lambda exe: True)
    main_mod._windows_install_notes()
    assert "minnicode update" in capsys.readouterr().out
    monkeypatch.setattr(winuv, "exe_install_moves", lambda exe: False)
    main_mod._windows_install_notes()
    assert capsys.readouterr().out == ""


def test_the_launch_note_never_stops_a_launch(monkeypatch):
    from minni_code import __main__ as main_mod

    def broken():
        raise OSError("no")

    monkeypatch.setattr(selfmanage, "install_kind", broken)
    main_mod._windows_install_notes()


def test_nothing_downloads_through_powershell():
    text = Path(winuv.__file__).read_text(encoding="utf-8")
    assert "Invoke-WebRequest" not in text and "irm " not in text and "iex" not in text


def test_version_prints_only_the_version_line_even_when_a_note_is_due(monkeypatch, capsys):
    """`minnicode --version` is read by programs: the updater's probe (selfmanage.probe_version),
    release.py, the install line and an older MinniCode updating to this one. The 0.16.0 release
    check stopped on the move note printed above it; every 0.15.x update to 0.16.0
    would have rolled back."""
    from minni_code import __main__ as main_mod

    monkeypatch.setattr(selfmanage, "install_kind", lambda: "exe")
    monkeypatch.setattr(winuv, "exe_install_moves", lambda exe: True)
    monkeypatch.setattr(winuv.sys, "platform", "win32")
    monkeypatch.setattr(main_mod.sys, "argv", ["minnicode", "--version"])
    with pytest.raises(SystemExit) as done:
        main_mod._main()
    assert done.value.code in (0, None)
    assert capsys.readouterr().out == f"MinniCode {VERSION_LONG}\n"


def test_the_note_is_shown_only_in_a_terminal_on_windows(monkeypatch):
    from minni_code import __main__ as main_mod

    class Launched(Exception):
        """The launch got past the note: far enough."""

    def past_the_note():
        raise Launched

    class Screen(io.StringIO):
        def __init__(self, tty):
            super().__init__()
            self.isatty = lambda: tty

    noted = []
    monkeypatch.setattr(main_mod, "_windows_install_notes", lambda: noted.append(True))
    monkeypatch.setattr(required_update, "check_at_launch", lambda **kw: None)
    monkeypatch.setattr(control, "control_case", past_the_note)
    monkeypatch.setattr(sys, "argv", ["minnicode", "-p", "hello"])
    for platform, tty, shown in (("win32", True, 1), ("win32", False, 0), ("linux", True, 0)):
        noted.clear()
        with monkeypatch.context() as at:
            at.setattr(sys, "platform", platform)
            at.setattr(sys, "stdout", Screen(tty))
            with pytest.raises(Launched):
                main_mod._main()
        assert len(noted) == shown, (platform, tty)
