"""selfmanage: `minnicode update` and `minnicode uninstall`. Update asks minniai.com for the
release tag with a bare GET (no key, no header of ours) and runs the official installer;
uninstall removes only what the installer put down and keeps MinniCode's home unless the user
says otherwise. No test reaches the network, the registry or a real install."""

import json
import subprocess
import sys
import time
import types

import httpx
import pytest

from minni_code import __version__
from minni_code.install import selfmanage
from tests.cases import each_case


def _http(tag, seen=None, status=200):
    def handler(request):
        if seen is not None:
            seen.append(request)
        return httpx.Response(status, content=json.dumps({"tag": tag, "assets": []}))

    return httpx.Client(transport=httpx.MockTransport(handler))


def _bump(version):
    major, minor, patch = (int(p) for p in version.split("."))
    return f"minnicode-v{major}.{minor}.{patch + 1}"


NEWER = _bump(__version__).removeprefix("minnicode-v")  # a release newer than this one


class Runs:
    def __init__(self, code=0, effect=None):
        self.cmds, self.code, self.effect = [], code, effect

    def __call__(self, cmd):
        self.cmds.append(cmd)
        if self.effect:
            self.effect()
        return self.code


@pytest.fixture
def no_windows(monkeypatch):
    """Keep uninstall off the real user PATH and from spawning a helper."""
    calls = {"path": [], "spawn": []}
    monkeypatch.setattr(selfmanage, "_remove_from_user_path", lambda f: calls["path"].append(f))
    monkeypatch.setattr(selfmanage, "_spawn_exe_cleanup", lambda e: calls["spawn"].append(e))
    return calls


# ---- what kind of install this is ---------------------------------------------------------


def test_install_kind():
    exe = "C:/Users/u/AppData/Local/MinniCode/MinniCode.exe"
    assert selfmanage.install_kind(True, exe, "C:/x") == "exe"
    uv = "/home/u/.local/share/uv/tools/minnicode"
    assert selfmanage.install_kind(False, uv + "/bin/python", uv) == "uv"
    assert selfmanage.install_kind(False, "/repo/.venv/bin/python", "/repo/.venv") == "source"


def test_parse_tag():
    assert selfmanage.parse_tag("minnicode-v0.7.0") == (0, 7, 0)
    assert selfmanage.parse_tag("0.10.2") == (0, 10, 2)
    assert selfmanage.parse_tag("minnicode-v0.10.0") > selfmanage.parse_tag("minnicode-v0.9.9")
    assert selfmanage.parse_tag("") is None
    assert selfmanage.parse_tag("latest") is None


# ---- update ------------------------------------------------------------------------------


def test_a_development_version_can_still_check_for_updates(monkeypatch):
    monkeypatch.setattr(selfmanage, "__version__", "0.15.0.dev1")
    monkeypatch.setattr(selfmanage, "latest_tag", lambda http=None: "minnicode-v0.14.0")
    lines = []

    assert selfmanage.update(check_only=True, kind="exe", out=lines.append) == 0

    assert "minnicode-v0.14.0 is available" in lines[0]


def test_the_version_check_is_a_bare_get_to_minniai(monkeypatch):
    monkeypatch.setenv("MINNI_NVIDIA_API_KEY", "nvapi-secret")
    seen = []
    assert selfmanage.latest_tag(_http("minnicode-v0.7.0", seen)) == "minnicode-v0.7.0"
    (request,) = seen
    assert request.method == "GET"
    assert str(request.url) == "https://minniai.com/install/minnicode/version"
    assert "authorization" not in request.headers
    assert "nvapi" not in str(request.url) + str(dict(request.headers))


def test_up_to_date_runs_nothing():
    run, out = Runs(), []
    code = selfmanage.update(
        kind="exe", http=_http(f"minnicode-v{__version__}"), run=run, out=out.append
    )
    assert code == 0 and run.cmds == []
    assert "up to date" in out[0]


def test_check_only_reports_and_runs_nothing():
    run, out = Runs(), []
    code = selfmanage.update(
        check_only=True, kind="exe", http=_http(_bump(__version__)), run=run, out=out.append
    )
    assert code == 0 and run.cmds == []
    assert "available" in out[0]


def test_an_unreachable_service_prints_the_install_line():
    out = []
    code = selfmanage.update(kind="uv", http=_http("x", status=503), run=Runs(), out=out.append)
    assert code == 1
    assert any("install line" in line for line in out)


def test_a_uv_install_reruns_the_posix_installer(monkeypatch):
    monkeypatch.setattr(selfmanage.sys, "platform", "linux")
    run = Runs()
    assert selfmanage.update(kind="uv", http=_http(_bump(__version__)), run=run, out=print) == 0
    assert run.cmds == [["sh", "-c", selfmanage.POSIX_INSTALL_LINE]]


def test_a_checkout_is_never_overwritten():
    run, out = Runs(), []
    code = selfmanage.update(kind="source", http=_http(_bump(__version__)), run=run, out=out.append)
    assert code == 1 and run.cmds == []
    assert "git pull" in out[-1]


def _case_test_the_probe_reads_only_a_clean_version_line(
    monkeypatch, tmp_path, stdout, code, expected
):
    import subprocess as sp

    monkeypatch.setattr(
        selfmanage.subprocess,
        "run",
        lambda *a, **kw: sp.CompletedProcess(a, code, stdout=stdout, stderr=""),
    )
    assert selfmanage.probe_version(tmp_path / "MinniCode.exe") == expected


def test_the_probe_reads_only_a_clean_version_line(monkeypatch, tmp_path):
    each_case(
        _case_test_the_probe_reads_only_a_clean_version_line,
        "stdout,code,expected",
        [("MinniCode 0.9.0\n", 0, "0.9.0"), ("MinniCode 0.9.0", 1, None), ("Traceback", 0, None)],
        monkeypatch=monkeypatch,
        tmp_path=tmp_path,
    )


def test_the_probe_survives_an_exe_that_will_not_launch(tmp_path):
    assert selfmanage.probe_version(tmp_path / "missing.exe") is None


# ---- uninstall ---------------------------------------------------------------------------


def _install(folder):
    folder.mkdir()
    for name in selfmanage.INSTALLED_FILES:
        (folder / name).write_text(name)
    (folder / "notes.txt").write_text("the user's own file")
    return folder / "MinniCode.exe"


def _home(path):
    path.mkdir()
    (path / ".env").write_text("MINNI_NVIDIA_API_KEY=nvapi-x")
    return path


def test_exe_uninstall_removes_only_installer_files(tmp_path, no_windows):
    exe = _install(tmp_path / "MinniCode")
    home = _home(tmp_path / "home")
    code = selfmanage.uninstall(
        kind="exe",
        ask=lambda q: "y",
        executable=exe,
        home=home,
        interactive=True,
        purge=False,
        out=print,
    )
    assert code == 0
    left = sorted(p.name for p in exe.parent.iterdir())
    assert left == ["MinniCode.exe", "notes.txt"]  # the running exe goes once it exits
    assert no_windows["path"] == [exe.parent]
    assert no_windows["spawn"] == [exe]
    assert (home / ".env").exists()


def test_uninstall_asks_about_the_home_and_keeps_it_by_default(tmp_path, no_windows):
    exe = _install(tmp_path / "MinniCode")
    home = _home(tmp_path / "home")
    questions = []

    def ask(q):
        questions.append(q)
        return "y" if q.startswith("Remove") else ""

    selfmanage.uninstall(
        kind="exe", ask=ask, executable=exe, home=home, interactive=True, out=print
    )
    assert len(questions) == 2 and str(home) in questions[1]
    assert home.exists()


def test_uninstall_deletes_the_home_on_yes(tmp_path, no_windows):
    exe = _install(tmp_path / "MinniCode")
    home = _home(tmp_path / "home")
    selfmanage.uninstall(
        kind="exe", ask=lambda q: "y", executable=exe, home=home, interactive=True, out=print
    )
    assert not home.exists()


def test_yes_keeps_the_home_and_purge_deletes_it(tmp_path, no_windows):
    exe = _install(tmp_path / "MinniCode")
    home = _home(tmp_path / "home")
    selfmanage.uninstall(kind="exe", yes=True, executable=exe, home=home, out=print)
    assert home.exists()
    selfmanage.uninstall(kind="exe", yes=True, purge=True, executable=exe, home=home, out=print)
    assert not home.exists()


def test_purge_never_deletes_the_profile_folder(tmp_path, no_windows, monkeypatch):
    exe = _install(tmp_path / "MinniCode")
    monkeypatch.setattr(selfmanage.Path, "home", classmethod(lambda cls: tmp_path))
    out = []
    selfmanage.uninstall(
        kind="exe", yes=True, purge=True, executable=exe, home=tmp_path, out=out.append
    )
    assert tmp_path.exists() and (tmp_path / "MinniCode").exists()
    assert any(line.startswith("Kept") for line in out)


def test_no_means_nothing_is_removed(tmp_path, no_windows):
    exe = _install(tmp_path / "MinniCode")
    home = _home(tmp_path / "home")
    code = selfmanage.uninstall(
        kind="exe", ask=lambda q: "n", executable=exe, home=home, interactive=True, out=print
    )
    assert code == 0
    assert len(list(exe.parent.iterdir())) == len(selfmanage.INSTALLED_FILES) + 1
    assert no_windows == {"path": [], "spawn": []}


def test_a_piped_uninstall_needs_yes(tmp_path, no_windows):
    exe = _install(tmp_path / "MinniCode")
    code = selfmanage.uninstall(kind="exe", executable=exe, interactive=False, out=print)
    assert code == 2
    assert (exe.parent / "minni.cmd").exists()


def test_uv_uninstall_runs_uv(tmp_path, monkeypatch):
    monkeypatch.setattr(selfmanage.sys, "platform", "linux")  # Windows: tests/install/test_winuv.py
    monkeypatch.setattr(selfmanage.shutil, "which", lambda name: "/usr/bin/uv")
    run = Runs()
    code = selfmanage.uninstall(kind="uv", yes=True, run=run, home=tmp_path / "absent", out=print)
    assert code == 0
    assert run.cmds == [["/usr/bin/uv", "tool", "uninstall", "minnicode"]]


def test_a_checkout_is_never_uninstalled(tmp_path):
    run, out = Runs(), []
    code = selfmanage.uninstall(kind="source", yes=True, run=run, home=tmp_path, out=out.append)
    assert code == 1 and run.cmds == []
    assert "pip uninstall" in out[-1]


# ---- command line ------------------------------------------------------------------------


def test_main_dispatches(monkeypatch):
    calls = []
    monkeypatch.setattr(selfmanage, "update", lambda **kw: calls.append(("update", kw)) or 0)
    monkeypatch.setattr(selfmanage, "uninstall", lambda **kw: calls.append(("un", kw)) or 0)
    selfmanage.main(["update", "--check"])
    selfmanage.main(["uninstall", "--yes", "--purge"])
    selfmanage.main(["uninstall", "--keep-data"])
    selfmanage.main(["uninstall"])
    assert calls == [
        ("update", {"check_only": True, "force": False, "version": None}),
        ("un", {"yes": True, "purge": True}),
        ("un", {"yes": False, "purge": False}),
        ("un", {"yes": False, "purge": None}),
    ]


def test_the_launcher_hands_update_and_uninstall_over_before_any_key_prompt(monkeypatch):
    from minni_code import __main__ as main_mod

    seen = []
    monkeypatch.setattr(selfmanage, "main", lambda argv: seen.append(argv) or 7)

    def boom(*a, **kw):
        raise AssertionError("update and uninstall must not need a key or create a home")

    monkeypatch.setattr(main_mod.config_module, "ensure_user_home", boom)
    monkeypatch.setattr(main_mod, "require_a_key", boom)
    for argv in (["update", "--check"], ["uninstall", "--yes"]):
        monkeypatch.setattr(sys, "argv", ["minnicode", *argv])
        with pytest.raises(SystemExit) as exit_info:
            main_mod.main()
        assert exit_info.value.code == 7
    assert seen == [["update", "--check"], ["uninstall", "--yes"]]


def test_the_help_names_both_commands():
    from minni_code.__main__ import build_parser

    text = build_parser().format_help()
    assert "minnicode update" in text and "minnicode uninstall" in text


# ---- more update cases -------------------------------------------------------------------


def test_force_reinstalls_the_same_version(monkeypatch):
    monkeypatch.setattr(selfmanage.sys, "platform", "linux")
    run = Runs()
    code = selfmanage.update(
        force=True, kind="uv", http=_http(f"minnicode-v{__version__}"), run=run, out=print
    )
    assert code == 0 and len(run.cmds) == 1


def test_an_unusable_tag_is_not_trusted():
    out = []
    code = selfmanage.update(kind="exe", http=_http("latest"), run=Runs(), out=out.append)
    assert code == 1
    assert "no usable release tag" in out[0]


def test_a_uv_install_on_windows_points_at_the_windows_installer(monkeypatch):
    monkeypatch.setattr(selfmanage.sys, "platform", "win32")
    run, out = Runs(), []
    code = selfmanage.update(kind="uv", http=_http(_bump(__version__)), run=run, out=out.append)
    assert code == 1 and run.cmds == []
    assert selfmanage.WINDOWS_INSTALL_LINE in out[-1]


def test_the_installer_runs_without_secrets_in_its_environment(monkeypatch):
    monkeypatch.setenv("MINNI_NVIDIA_API_KEY", "nvapi-secret")
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-secret")
    monkeypatch.setenv("GITHUB_TOKEN", "ghp-secret")
    seen = {}
    monkeypatch.setattr(selfmanage.subprocess, "call", lambda cmd, env: seen.update(env) or 0)
    assert selfmanage._run(["x"]) == 0
    assert seen
    for name in ("MINNI_NVIDIA_API_KEY", "OPENROUTER_API_KEY", "GITHUB_TOKEN"):
        assert name not in seen


def test_startup_cleanup_tolerates_no_old_exe(tmp_path):
    selfmanage.cleanup_old_exe(tmp_path / "MinniCode.exe")  # nothing to delete: no error


def test_the_launcher_deletes_the_set_aside_exe_when_frozen(monkeypatch, tmp_path):
    from minni_code import __main__ as main_mod

    exe = tmp_path / "MinniCode.exe"
    (tmp_path / "MinniCode.exe.old").write_text("old")
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(exe))
    monkeypatch.setattr(sys, "argv", ["minnicode", "--version"])
    with pytest.raises(SystemExit):
        main_mod.main()
    assert not (tmp_path / "MinniCode.exe.old").exists()


# ---- the Windows pieces ------------------------------------------------------------------


class FakeWinreg(types.SimpleNamespace):
    """Just enough of winreg for the user PATH: one value, its type kept."""

    HKEY_CURRENT_USER, KEY_READ, KEY_WRITE, REG_EXPAND_SZ = 1, 2, 4, 2

    def __init__(self, value):
        super().__init__(value=value, kind=self.REG_EXPAND_SZ, writes=0)

    def OpenKey(self, *a):
        return self

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def QueryValueEx(self, key, name):
        if self.value is None:
            raise FileNotFoundError
        return self.value, self.kind

    def SetValueEx(self, key, name, reserved, kind, value):
        self.value, self.kind, self.writes = value, kind, self.writes + 1


@pytest.fixture
def fake_winreg(monkeypatch):
    def install(value):
        reg = FakeWinreg(value)
        monkeypatch.setitem(sys.modules, "winreg", reg)
        monkeypatch.setattr(selfmanage.sys, "platform", "win32")
        monkeypatch.setattr(selfmanage, "_broadcast_environment_change", lambda: None)
        return reg

    return install


def test_path_removal_drops_only_the_install_folder(fake_winreg, tmp_path):
    folder = tmp_path / "MinniCode"
    reg = fake_winreg(f"C:\\Tools;{folder}\\;%USERPROFILE%\\bin;{str(folder).upper()}")
    assert selfmanage._remove_from_user_path(folder) is True
    assert reg.value == "C:\\Tools;%USERPROFILE%\\bin"
    assert reg.kind == FakeWinreg.REG_EXPAND_SZ


def test_path_removal_leaves_an_unrelated_path_alone(fake_winreg, tmp_path):
    reg = fake_winreg("C:\\Tools;C:\\MinniCodeOther")
    assert selfmanage._remove_from_user_path(tmp_path / "MinniCode") is False
    assert reg.writes == 0
    fake_winreg(None)  # no user PATH at all
    assert selfmanage._remove_from_user_path(tmp_path) is False


def test_path_removal_is_windows_only(monkeypatch, tmp_path):
    monkeypatch.setattr(selfmanage.sys, "platform", "linux")
    assert selfmanage._remove_from_user_path(tmp_path) is False


def test_the_cleanup_helper_is_not_detached(monkeypatch, tmp_path):
    """PowerShell started with DETACHED_PROCESS exits without running its script, so the
    exe was never deleted. The helper gets no console window instead, and leaves a
    kill-on-close job when it may."""
    launches = []

    def popen(cmd, creationflags, **kw):
        launches.append((cmd, creationflags))
        if creationflags & 0x01000000:
            raise OSError("breakaway not allowed")

    monkeypatch.setattr(selfmanage.subprocess, "Popen", popen)
    selfmanage._spawn_exe_cleanup(tmp_path / "it's here" / "MinniCode.exe")
    (cmd, first), (_, second) = launches
    assert first & 0x01000000 and not second & 0x01000000
    for flags in (first, second):
        assert not flags & 0x00000008  # DETACHED_PROCESS
        assert flags & 0x08000000  # CREATE_NO_WINDOW
    assert "it''s here" in cmd[-1]  # a quote in the path cannot end the string


def _case_test_the_cleanup_helper_really_deletes_the_exe(tmp_path, extra):
    folder = tmp_path / "MinniCode"
    folder.mkdir()
    exe = folder / "MinniCode.exe"
    exe.write_text("exe")
    if extra:
        (folder / "notes.txt").write_text("the user's own file")
    selfmanage._spawn_exe_cleanup(exe)
    deadline = time.time() + 60
    while exe.exists() and time.time() < deadline:
        time.sleep(0.25)
    time.sleep(1)
    assert not exe.exists()
    assert folder.exists() == extra  # an emptied folder goes; one with the user's files stays


@pytest.mark.skipif(sys.platform != "win32", reason="the helper is PowerShell on Windows")
def test_the_cleanup_helper_really_deletes_the_exe(tmp_path):
    each_case(
        _case_test_the_cleanup_helper_really_deletes_the_exe,
        "extra",
        [False, True],
        tmp_path=tmp_path,
    )


@pytest.mark.skipif(sys.platform != "win32", reason="junctions are Windows")
def test_purge_leaves_a_linked_home_alone(tmp_path, no_windows):
    exe = _install(tmp_path / "MinniCode")
    target = _home(tmp_path / "real_home")
    link = tmp_path / "home"
    subprocess.run(
        ["cmd", "/c", "mklink", "/J", str(link), str(target)], check=True, capture_output=True
    )
    out = []
    selfmanage.uninstall(
        kind="exe", yes=True, purge=True, executable=exe, home=link, out=out.append
    )
    assert (target / ".env").exists()
    assert any("link" in line for line in out)


# ---- a chosen release: --version and --list ------------------------------------------------


def _routes(seen=None, tags=None, missing=()):
    """minniai.com's pinned routes: /v/<version>/version and /releases."""

    def handler(request):
        if seen is not None:
            seen.append(request)
        path = request.url.path
        if path.endswith("/releases"):
            return httpx.Response(200, content=json.dumps({"tags": tags or []}))
        version = path.split("/v/", 1)[1].split("/", 1)[0] if "/v/" in path else ""
        if not version or version in missing:
            return httpx.Response(404, content=json.dumps({"detail": "release asset not found"}))
        return httpx.Response(
            200, content=json.dumps({"tag": f"minnicode-v{version}", "assets": []})
        )

    return httpx.Client(transport=httpx.MockTransport(handler))


@pytest.fixture
def at_0_26(monkeypatch):
    monkeypatch.setattr(selfmanage, "__version__", "0.26.0")
    monkeypatch.setattr(selfmanage.sys, "platform", "linux")


def test_install_line_pins_a_version_on_both_platforms():
    assert selfmanage.install_line(True, "0.7.0") == (
        "$env:MINNICODE_VERSION = '0.7.0'; irm https://minniai.com/install | iex"
    )
    assert selfmanage.install_line(False, "0.7.0") == (
        "curl -fsSL https://minniai.com/install | MINNICODE_VERSION=0.7.0 sh"
    )
    assert selfmanage.install_line(True) == selfmanage.WINDOWS_INSTALL_LINE
    assert selfmanage.install_line(False) == selfmanage.POSIX_INSTALL_LINE


def test_a_rollback_runs_the_pinned_installer_and_says_how_to_return(at_0_26):
    run, out, seen = Runs(), [], []
    code = selfmanage.update(
        kind="uv", http=_routes(seen), run=run, out=out.append, version="0.24.0"
    )
    assert code == 0
    assert run.cmds == [["sh", "-c", selfmanage.install_line(False, "0.24.0")]]
    assert str(seen[0].url) == "https://minniai.com/install/minnicode/v/0.24.0/version"
    rolled = "Rolling MinniCode back from dev (0.26.0) to minnicode-v0.24.0"
    assert any(rolled in line for line in out)
    assert any("minnicode update" in line for line in out)


def _case_test_a_version_that_is_not_digits_and_dots_never_runs_anything(at_0_26, bad):
    run, out, seen = Runs(), [], []
    code = selfmanage.update(kind="uv", http=_routes(seen), run=run, out=out.append, version=bad)
    assert code == 1 and run.cmds == [] and seen == []
    assert "is not a version" in out[0]


def test_a_version_that_is_not_digits_and_dots_never_runs_anything(at_0_26):
    each_case(
        _case_test_a_version_that_is_not_digits_and_dots_never_runs_anything,
        "bad",
        ["latest", "0.7", "0.7.0; rm -rf ~", "1.2.3.4", ""],
        at_0_26=at_0_26,
    )


def _refused_before_any_download(at_0_26, old):
    # Each of them can run a program named in a project's git settings (GHSA-6qq3-6j9q-256p).
    run, out, seen = Runs(), [], []
    code = selfmanage.update(kind="uv", http=_routes(seen), run=run, out=out.append, version=old)
    assert code == 1 and run.cmds == [] and seen == []
    assert out[0].startswith(f"MinniCode {old} is no longer offered") and "git settings" in out[0]
    assert "The oldest you can install is 0.24.0." in out[0]
    assert out[1] == "For the newest, run: minnicode update"


def test_a_release_before_the_oldest_offered_is_refused_before_any_download(at_0_26):
    each_case(
        _refused_before_any_download,
        "old",
        ["0.23.0", "0.22.0", "0.8.4", "0.5.0"],
        at_0_26=at_0_26,
    )


def _gone(body):
    return httpx.Client(transport=httpx.MockTransport(lambda _r: httpx.Response(410, **body)))


def _the_sites_own_answer(at_0_26, body, said):
    run, out = Runs(), []
    code = selfmanage.update(kind="uv", http=_gone(body), run=run, out=out.append, version="0.25.0")
    assert code == 1 and run.cmds == []
    assert out == [said, "For the newest, run: minnicode update"]


def test_a_release_the_site_stops_offering_later_shows_the_sites_own_sentence(at_0_26):
    """So a later change of the oldest release needs no new MinniCode, and nobody reads "410"."""
    site = "MinniCode 0.25.0 is no longer offered; the oldest is 0.26.0."
    ours = "MinniCode 0.25.0 is no longer offered."
    each_case(
        _the_sites_own_answer,
        "body, said",
        [
            ({"json": {"detail": site}}, site),
            ({"json": {"detail": f"\x1b[31m{site}\n"}}, f"[31m{site}"),  # no colour, no new line
            ({"json": {"detail": "x" * 999}}, "x" * 300),
            ({"json": {"detail": ["odd"]}}, ours),
            ({"json": ["odd"]}, ours),
            ({"text": "<html>gone</html>"}, ours),
        ],
        at_0_26=at_0_26,
    )


def test_an_unknown_release_points_at_the_list(at_0_26):
    run, out = Runs(), []
    code = selfmanage.update(
        kind="uv", http=_routes(missing={"9.9.9"}), run=run, out=out.append, version="9.9.9"
    )
    assert code == 1 and run.cmds == []
    assert any("minnicode update --list" in line for line in out)


def test_the_installed_version_is_not_reinstalled_unless_forced(at_0_26):
    run, out = Runs(), []
    assert (
        selfmanage.update(kind="uv", http=_routes(), run=run, out=out.append, version="0.26.0") == 0
    )
    assert run.cmds == [] and "already installed" in out[0]
    selfmanage.update(kind="uv", http=_routes(), run=run, out=print, version="0.26.0", force=True)
    assert run.cmds == [["sh", "-c", selfmanage.install_line(False, "0.26.0")]]


def test_a_newer_pinned_version_is_an_update(at_0_26):
    out = []
    selfmanage.update(kind="uv", http=_routes(), run=Runs(), out=out.append, version="0.27.0")
    assert any("Updating MinniCode dev (0.26.0) to minnicode-v0.27.0" in line for line in out)


def test_list_marks_the_installed_and_the_unrunnable_releases(at_0_26):
    out = []
    tags = [f"minnicode-v{v}" for v in ("0.27.0", "0.26.0", "0.24.0", "0.23.0")] + ["junk"]
    assert selfmanage.list_releases(_routes(tags=tags), out=out.append) == 0
    assert "  0.26.0  (installed)" in out
    assert "  0.24.0" in out
    assert "  0.23.0  (no longer offered)" in out
    assert not any("junk" in line for line in out)


def test_main_dispatches_version_and_list(monkeypatch):
    calls = []
    monkeypatch.setattr(selfmanage, "update", lambda **kw: calls.append(("update", kw)) or 0)
    monkeypatch.setattr(selfmanage, "list_releases", lambda: calls.append(("list", {})) or 0)
    selfmanage.main(["update", "--version", "0.24.0"])
    selfmanage.main(["update", "--list"])
    assert calls == [
        ("update", {"check_only": False, "force": False, "version": "0.24.0"}),
        ("list", {}),
    ]
    with pytest.raises(SystemExit):
        selfmanage.main(["update", "--version", "0.7.0", "--list"])


# ---- the installer's environment ------------------------------------------------
# A PowerShell 7 terminal passes its own module folders on in PSModulePath. Windows PowerShell
# 5.1, started by minnicode update with that path, could not load Get-FileHash and the update
# failed ("The term 'Get-FileHash' is not recognized"). The installer gets no PSModulePath.


def _case_test_the_installer_never_inherits_a_module_path(monkeypatch, name):
    monkeypatch.setenv(name, r"C:\Program Files\PowerShell\7\Modules")
    env = selfmanage._scrubbed_env()
    assert not [k for k in env if k.upper() == "PSMODULEPATH"]
    assert env.get("PATH") or env.get("Path")  # everything else still goes


def test_the_installer_never_inherits_a_module_path(monkeypatch):
    each_case(
        _case_test_the_installer_never_inherits_a_module_path,
        "name",
        ["PSModulePath", "PSMODULEPATH", "psmodulepath"],
        monkeypatch=monkeypatch,
    )


def test_the_install_line_runs_with_that_environment(monkeypatch):
    monkeypatch.setenv("PSModulePath", r"C:\Program Files\PowerShell\7\Modules")
    seen = {}
    monkeypatch.setattr(selfmanage.subprocess, "call", lambda cmd, env: seen.update(env=env) or 0)
    selfmanage._run(["powershell", "-Command", "x"])
    assert not [k for k in seen["env"] if k.upper() == "PSMODULEPATH"]


@pytest.mark.skipif(sys.platform != "win32", reason="Windows PowerShell")
def test_windows_powershell_finds_get_filehash_from_a_powershell_7_terminal(monkeypatch):
    seven = r"C:\Program Files\PowerShell\7\Modules"
    monkeypatch.setenv("PSModulePath", seven + ";" + r"C:\Program Files\PowerShell\Modules")
    probe = (
        "if (Get-Command Get-FileHash -ErrorAction SilentlyContinue) { 'found' } else { 'gone' }"
    )
    try:
        out = subprocess.run(
            ["powershell", "-NoProfile", "-Command", probe],
            env=selfmanage._scrubbed_env(),
            capture_output=True,
            text=True,
            timeout=60,
        ).stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        pytest.skip("no usable powershell.exe")
    assert out == "found"


# ---- the native Windows update ------------------------------------------------
# minnicode update on Windows no longer starts PowerShell: Defender's machine learning blocked
# "powershell -Command irm ... | iex" started by MinniCode (Trojan:Win32/Commando.A!ml), and a
# blocked launch left no MinniCode.exe at all. MinniCode downloads the exe itself, checks it
# against the published SHA-256, swaps it in, runs it once, and puts the old one back on any
# failure.

import hashlib  # noqa: E402

NEW_EXE = b"NEW-MINNICODE-EXE"


class Service:
    """minniai.com's download routes, as MockTransport answers."""

    def __init__(self, latest=NEWER, exe=NEW_EXE, sha=None, fail=()):
        self.latest, self.exe, self.fail, self.seen = latest, exe, set(fail), []
        self.sha = sha or hashlib.sha256(exe).hexdigest()

    def client(self):
        return httpx.Client(transport=httpx.MockTransport(self))

    def __call__(self, request):
        path = request.url.path
        self.seen.append(path)
        asset = path.rsplit("/", 1)[-1]
        if asset in self.fail:
            raise httpx.ConnectError("connection dropped", request=request)
        if asset == "version":
            pinned = path.split("/v/", 1)[1].split("/", 1)[0] if "/v/" in path else self.latest
            return httpx.Response(200, content=json.dumps({"tag": f"minnicode-v{pinned}"}))
        if asset == "MinniCode.exe":
            return httpx.Response(200, content=self.exe)
        if asset == "MinniCode.exe.sha256":
            return httpx.Response(200, content=f"{self.sha}  MinniCode.exe")
        return httpx.Response(404)


def _installed(tmp_path, text=b"OLD-EXE"):
    exe = tmp_path / "MinniCode.exe"
    exe.write_bytes(text)
    return exe


def _exe_update(exe, service, probe, version=None, run=None):
    out = []
    code = selfmanage.update(
        kind="exe",
        http=service.client(),
        run=run or Runs(),
        executable=exe,
        out=out.append,
        probe=probe,
        version=version,
    )
    return code, out


def test_an_exe_update_downloads_checks_swaps_and_never_starts_powershell(tmp_path):
    exe, service, run = _installed(tmp_path), Service(), Runs()
    code, out = _exe_update(exe, service, lambda p: NEWER, run=run)
    assert code == 0
    assert run.cmds == []  # no PowerShell, no install line, nothing for Defender to flag
    assert exe.read_bytes() == NEW_EXE
    assert (tmp_path / "MinniCode.exe.old").read_bytes() == b"OLD-EXE"
    assert not (tmp_path / "MinniCode.exe.download").exists()
    assert f"Updated to {NEWER}" in out[-1]
    # The exe and its checksum come from the release the version route named, by version.
    assert f"/install/minnicode/v/{NEWER}/MinniCode.exe" in service.seen
    assert f"/install/minnicode/v/{NEWER}/MinniCode.exe.sha256" in service.seen
    assert not (tmp_path / selfmanage.ROLLBACK_NAME).exists()
    assert selfmanage.ROLLBACK_NAME in selfmanage.INSTALLED_FILES  # uninstall removes it
    selfmanage.cleanup_old_exe(exe)
    assert not (tmp_path / "MinniCode.exe.old").exists()


def test_a_pinned_exe_update_downloads_exactly_that_release(tmp_path, monkeypatch):
    monkeypatch.setattr(selfmanage, "__version__", "0.26.0")
    exe, service = _installed(tmp_path), Service()
    code, _ = _exe_update(exe, service, lambda p: "0.24.0", version="0.24.0")
    assert code == 0 and exe.read_bytes() == NEW_EXE
    assert all("/v/0.24.0/" in p for p in service.seen)


def test_a_checksum_mismatch_changes_nothing(tmp_path):
    exe, service = _installed(tmp_path), Service(sha="0" * 64)
    code, out = _exe_update(exe, service, lambda p: NEWER)
    assert code == 1
    assert exe.read_bytes() == b"OLD-EXE"
    assert sorted(p.name for p in tmp_path.iterdir()) == ["MinniCode.exe"]
    assert "does not match" in " ".join(out) and "nothing changed" in out[-1]


def _case_test_a_dropped_download_changes_nothing(tmp_path, asset):
    exe = _installed(tmp_path)
    code, out = _exe_update(exe, Service(fail={asset}), lambda p: NEWER)
    assert code == 1
    assert sorted(p.name for p in tmp_path.iterdir()) == ["MinniCode.exe"]
    assert "nothing changed" in out[-1]


def test_a_dropped_download_changes_nothing(tmp_path):
    each_case(
        _case_test_a_dropped_download_changes_nothing,
        "asset",
        ["MinniCode.exe", "MinniCode.exe.sha256"],
        tmp_path=tmp_path,
    )


def test_a_new_exe_that_does_not_start_is_rolled_back(tmp_path):
    exe = _installed(tmp_path)
    code, out = _exe_update(exe, Service(), lambda p: None)
    assert code == 1
    assert exe.read_bytes() == b"OLD-EXE"
    assert not (tmp_path / "MinniCode.exe.old").exists()
    assert "rolled back" in out[-1]


def test_a_new_exe_that_reports_another_version_is_rolled_back(tmp_path):
    exe = _installed(tmp_path)
    code, out = _exe_update(exe, Service(), lambda p: "0.1.0")
    assert code == 1 and exe.read_bytes() == b"OLD-EXE"
    assert "0.1.0" in " ".join(out)


def test_a_probe_that_raises_still_rolls_back(tmp_path):
    def boom(p):
        raise OSError("blocked by antivirus")

    exe = _installed(tmp_path)
    code, out = _exe_update(exe, Service(), boom)
    assert code == 1 and exe.read_bytes() == b"OLD-EXE"


def test_ctrl_c_mid_swap_puts_the_old_exe_back_then_stops(tmp_path, monkeypatch):
    exe = _installed(tmp_path)
    real_rename = selfmanage.Path.rename

    def rename(self, target):
        if self.name == "MinniCode.exe.download":
            raise KeyboardInterrupt
        return real_rename(self, target)

    monkeypatch.setattr(selfmanage.Path, "rename", rename)
    with pytest.raises(KeyboardInterrupt):
        _exe_update(exe, Service(), lambda p: NEWER)
    assert exe.read_bytes() == b"OLD-EXE"
    assert not (tmp_path / "MinniCode.exe.download").exists()


def test_when_putting_the_old_exe_back_fails_the_exact_fix_is_printed(tmp_path, monkeypatch):
    exe = _installed(tmp_path)
    real_rename = selfmanage.Path.rename

    def rename(self, target):
        if self.name in ("MinniCode.exe.download", "MinniCode.exe.old"):
            raise PermissionError("in use")
        return real_rename(self, target)

    monkeypatch.setattr(selfmanage.Path, "rename", rename)
    code, out = _exe_update(exe, Service(), lambda p: NEWER)
    assert code == 1
    text = " ".join(out)
    assert "Rename-Item" in text and "MinniCode.exe.old" in text
    assert "unchanged" not in text  # never claim nothing changed when it did


def test_a_running_exe_that_cannot_be_moved_aside_changes_nothing(tmp_path, monkeypatch):
    exe = _installed(tmp_path)
    real_rename = selfmanage.Path.rename

    def rename(self, target):
        if self.name == "MinniCode.exe":
            raise PermissionError("locked")
        return real_rename(self, target)

    monkeypatch.setattr(selfmanage.Path, "rename", rename)
    code, out = _exe_update(exe, Service(), lambda p: NEWER)
    assert code == 1 and exe.read_bytes() == b"OLD-EXE"
    assert sorted(p.name for p in tmp_path.iterdir()) == ["MinniCode.exe"]


def test_an_oversized_download_is_refused(tmp_path, monkeypatch):
    monkeypatch.setattr(selfmanage, "MAX_EXE_BYTES", 4)
    exe = _installed(tmp_path)
    code, out = _exe_update(exe, Service(), lambda p: NEWER)
    assert code == 1 and exe.read_bytes() == b"OLD-EXE"
    assert sorted(p.name for p in tmp_path.iterdir()) == ["MinniCode.exe"]


def test_a_rollback_works_even_after_the_new_exe_deleted_the_set_aside_one(tmp_path):
    # Running the new exe to check it starts runs its startup cleanup, which deletes
    # MinniCode.exe.old (every version does). The rollback must not depend on that file.
    exe = _installed(tmp_path)

    def probe_that_cleans_up(p):
        selfmanage.cleanup_old_exe(p)
        return "0.1.0"  # and then fails the check

    code, out = _exe_update(exe, Service(), probe_that_cleans_up)
    assert code == 1
    assert exe.read_bytes() == b"OLD-EXE"
    assert sorted(p.name for p in tmp_path.iterdir()) == ["MinniCode.exe"]


def test_each_update_outcome_is_recorded_in_the_local_event_log(tmp_path):
    from minni_code.core import eventlog

    _exe_update(_installed(tmp_path), Service(), lambda p: NEWER)
    last = eventlog.recent(1)[0]
    assert (last["kind"], last["outcome"], last["to"]) == ("update", "updated", NEWER)
    _exe_update(_installed(tmp_path), Service(sha="0" * 64), lambda p: NEWER)
    assert eventlog.recent(1)[0]["outcome"] == "checksum_mismatch"


# ---- minnicode update names its version -------------------------------------
# minniai.com counts updates by the version they came from (its downloads.client_kind). The
# label carries the installed version and nothing else: no key, no name, no machine.


def test_every_update_request_names_the_installed_minnicode_and_nothing_more(tmp_path):
    seen = []
    service = Service()

    def handler(request):
        seen.append(dict(request.headers))
        return service(request)

    exe = _installed(tmp_path)
    selfmanage.update(
        kind="exe",
        http=httpx.Client(transport=httpx.MockTransport(handler)),
        run=Runs(),
        executable=exe,
        out=lambda *_: None,
        probe=lambda p: NEWER,
    )
    assert len(seen) >= 3  # the version check, the checksum and the exe
    for headers in seen:
        assert headers["user-agent"] == f"MinniCode/{__version__}"
        assert "authorization" not in headers and "x-api-key" not in headers


def test_list_and_check_name_the_installed_minnicode_too():
    seen = []

    def handler(request):
        seen.append(request.headers["user-agent"])
        return httpx.Response(200, content=json.dumps({"tags": [], "tag": "minnicode-v0.0.1"}))

    http = httpx.Client(transport=httpx.MockTransport(handler))
    selfmanage.list_releases(http, out=lambda *_: None)
    selfmanage.update(kind="uv", http=http, run=Runs(), out=lambda *_: None, check_only=True)
    assert seen and set(seen) == {f"MinniCode/{__version__}"}


# ---- the new exe must not inherit the running exe's PyInstaller state -------------
# The frozen bootloader leaves _PYI_* variables in its environment. The new exe, probed at the
# same path, read them as its own and stopped ("invalid originating onefile parent process"), so
# every native update from 0.8.5 to 0.8.7 rolled back. Reproduced by hand with the real 0.8.7 exe.


def test_the_probe_and_the_installer_never_inherit_pyinstaller_state(monkeypatch):
    for name in ("_PYI_ARCHIVE_FILE", "_PYI_APPLICATION_HOME_DIR", "_PYI_PARENT_PROCESS_LEVEL"):
        monkeypatch.setenv(name, "from-the-running-exe")
    env = selfmanage._scrubbed_env()
    assert not [k for k in env if k.upper().startswith("_PYI_")]
    assert env["PYINSTALLER_RESET_ENVIRONMENT"] == "1"


def test_the_probe_starts_the_new_exe_with_that_environment(monkeypatch, tmp_path):
    import subprocess as sp

    monkeypatch.setenv("_PYI_ARCHIVE_FILE", str(tmp_path / "MinniCode.exe"))
    seen = {}

    def fake_run(*a, **kw):
        seen.update(env=kw["env"])
        return sp.CompletedProcess(a, 0, stdout="MinniCode 0.9.0\n", stderr="")

    monkeypatch.setattr(selfmanage.subprocess, "run", fake_run)
    assert selfmanage.probe_version(tmp_path / "MinniCode.exe") == "0.9.0"
    assert "_PYI_ARCHIVE_FILE" not in seen["env"]
    assert seen["env"]["PYINSTALLER_RESET_ENVIRONMENT"] == "1"


def test_purge_deletes_mcp_sign_ins_from_the_credential_store(tmp_path, no_windows, monkeypatch):
    from minni_code.mcp import tokens

    class Memory:
        where = "memory"

        def __init__(self):
            self.data = {"mcp/notion": "t1", "mcp/other": "t2"}

        def put(self, key, value):
            self.data[key] = value

        def get(self, key):
            return self.data.get(key)

        def delete(self, key):
            self.data.pop(key, None)

    memory = Memory()
    monkeypatch.setattr(tokens, "store", lambda: tokens.TokenStore(memory))
    exe = _install(tmp_path / "MinniCode")
    home = _home(tmp_path / "home")
    (home / "config.json").write_text(
        '{"mcp_servers": {"notion": {"url": "https://mcp.notion.com/mcp", "auth": "oauth"}}}',
        encoding="utf-8",
    )
    selfmanage.uninstall(kind="exe", yes=True, purge=True, executable=exe, home=home, out=print)
    assert not home.exists()
    assert memory.data == {"mcp/other": "t2"}  # only MinniCode's configured servers


# ---- a MinniCode-Setup install --------------------------------------------------------------


def test_a_setup_install_hands_uninstall_to_its_own_uninstaller(tmp_path, no_windows, monkeypatch):
    # Setup's uninstaller also removes the shortcuts and the Apps & features entry, which the
    # one-line uninstall would leave behind.
    exe = _install(tmp_path / "MinniCode")
    (exe.parent / selfmanage.SETUP_UNINSTALLER).write_text("inno")
    spawned = []
    monkeypatch.setattr(selfmanage, "_spawn_hidden", lambda cmd: spawned.append(cmd))
    out = []
    code = selfmanage.uninstall(
        kind="exe", yes=True, executable=exe, home=_home(tmp_path / "home"), out=out.append
    )
    assert code == 0
    script = spawned[0][-1]
    assert str(exe.parent / "unins000.exe") in script and "/VERYSILENT" in script
    assert f"$p = {selfmanage.os.getpid()};" in script and "Wait-Process -Id $p" in script
    assert no_windows["path"] == [] and no_windows["spawn"] == []  # the uninstaller does both
    assert (tmp_path / "home" / ".env").exists()  # --yes keeps the home
    assert "Apps & features" in " ".join(out)


@pytest.mark.skipif(sys.platform != "win32", reason="the registry is Windows")
def test_an_update_writes_the_new_version_into_the_setup_entry(monkeypatch):
    import winreg

    key = r"Software\MinniCodeTests\UninstallEntry"
    monkeypatch.setattr(selfmanage, "SETUP_UNINSTALL_KEY", key)
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, key) as k:
        winreg.SetValueEx(k, "DisplayVersion", 0, winreg.REG_SZ, "0.11.2")
    try:
        assert selfmanage.set_setup_version("0.12.0") is True
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as k:
            assert winreg.QueryValueEx(k, "DisplayVersion")[0] == "0.12.0"
    finally:
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, key)
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, r"Software\MinniCodeTests")


def test_a_one_line_install_has_no_setup_entry_to_update():
    assert selfmanage.set_setup_version("0.12.0") is False  # conftest points at a missing key


def test_a_successful_update_updates_the_setup_entry(tmp_path, monkeypatch):
    seen = []
    monkeypatch.setattr(selfmanage, "set_setup_version", lambda v: seen.append(v) or True)
    exe, service = _installed(tmp_path), Service()
    code, _ = _exe_update(exe, service, lambda p: NEWER)
    assert code == 0 and seen == [NEWER]


def test_uninstall_leaves_another_programs_folder_alone(tmp_path, monkeypatch):
    """Only the program itself knows what is in it (extensions.AppBeside)."""
    exe = tmp_path / "MinniCode.exe"
    exe.write_text("exe")
    (tmp_path / "app").mkdir()
    monkeypatch.setattr(selfmanage, "_remove_from_user_path", lambda folder: False)
    monkeypatch.setattr(selfmanage, "_spawn_exe_cleanup", lambda path: None)
    assert selfmanage._uninstall_exe(exe, lambda line: None) == 0
    assert (tmp_path / "app").is_dir()
