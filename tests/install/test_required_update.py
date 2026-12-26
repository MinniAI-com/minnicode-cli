"""A newer release must be installed before MinniCode can be used
(src/minni_code/install/required_update.py)."""

import httpx

from minni_code.install import required_update, selfmanage
from tests import child_env

__version__ = "0.19.0"  # a release as installed; a checkout's own version may be a dev one


def _http(tag=None, fail=False):
    def handle(request):
        assert request.url == httpx.URL(selfmanage.VERSION_URL)
        assert "authorization" not in request.headers
        if fail:
            raise httpx.ConnectError("offline", request=request)
        return httpx.Response(200, json={"tag": tag})

    return httpx.Client(transport=httpx.MockTransport(handle))


def _bumped():
    return "minnicode-v0.19.1"


def _launch(monkeypatch, http, code=0, kind="exe", release=True, platform=None):
    for name in (
        "PYTEST_CURRENT_TEST",
        "MINNICODE_NO_NOTICES",
        required_update.JUST_UPDATED_ENV,
        child_env.CHILD,
        required_update.RUN_CHILD_ENV,
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(required_update, "__version__", __version__)
    if platform:
        monkeypatch.setattr(required_update.sys, "platform", platform)
    said, ran, started = [], [], []

    def update(**kw):
        ran.append(kw)
        return code

    def relaunch(kind, latest, argv, out):
        started.append(("new", kind, latest, argv))
        return 7  # the new version's own exit code

    def run_here(http, latest, out, argv):
        started.append(("here", latest, argv))
        return 8

    stopped = required_update.check_at_launch(
        http=http,
        out=said.append,
        update=update,
        release=release,
        kind=kind,
        argv=["my-project", "--model", "x"],
        relaunch=relaunch,
        run_here=run_here,
    )
    _launch.started = started
    return stopped, said, ran


def test_a_newer_release_updates_and_starts_the_new_version_here(monkeypatch):
    # The new version starts in the current terminal; the user is not asked to open a new one.
    stopped, said, ran = _launch(monkeypatch, _http(_bumped()), platform="linux", kind="uv")
    assert len(ran) == 1 and ran[0]["app"] == "skip"
    assert _launch.started == [("new", "uv", "0.19.1", ["my-project", "--model", "x"])]
    assert stopped == 7  # this launch ends with the new version's exit code
    assert "has to update before it can be used" in "\n".join(said)


def test_a_windows_uv_install_runs_the_new_version_from_the_side_folder(monkeypatch):
    stopped, _, ran = _launch(monkeypatch, _http(_bumped()), platform="win32", kind="uv")
    assert not ran and stopped == 8
    assert _launch.started == [("here", "0.19.1", ["my-project", "--model", "x"])]


def test_the_same_or_an_older_release_starts_as_before(monkeypatch):
    for tag in (f"minnicode-v{__version__}", "minnicode-v0.1.0"):
        stopped, said, ran = _launch(monkeypatch, _http(tag))
        assert stopped is None and not ran and not said


def test_offline_it_starts_as_before(monkeypatch):
    stopped, said, ran = _launch(monkeypatch, _http(fail=True))
    assert stopped is None and not ran and not said


def test_a_failed_update_stops_the_launch_with_the_install_line(monkeypatch):
    stopped, said, _ = _launch(monkeypatch, _http(_bumped()), code=1)
    assert stopped == 1 and not _launch.started
    assert required_update.FAILED in said
    assert any("minniai.com/install" in line for line in said)


def test_a_dev_build_or_a_checkout_never_checks(monkeypatch):
    def no_call(request):
        raise AssertionError("no request")

    http = httpx.Client(transport=httpx.MockTransport(no_call))
    assert _launch(monkeypatch, http, release=False)[0] is None
    assert _launch(monkeypatch, http, kind="source")[0] is None


def test_children_rigs_and_tests_never_check(monkeypatch):
    for name in (
        "MINNICODE_NO_NOTICES",
        child_env.CHILD,
        required_update.RUN_CHILD_ENV,
        "PYTEST_CURRENT_TEST",
        required_update.JUST_UPDATED_ENV,
    ):
        monkeypatch.setenv(name, "1")
        assert not required_update.applies(release=True, kind="exe")
        monkeypatch.delenv(name)
    assert required_update.applies(release=True, kind="exe")


# --- starting the new version in this terminal ------------------------------------------------


def test_on_windows_the_new_exe_runs_here_and_its_exit_code_is_returned(monkeypatch, tmp_path):
    exe = tmp_path / "MinniCode.exe"
    exe.write_text("")
    monkeypatch.setattr(required_update.sys, "platform", "win32")
    monkeypatch.setattr(required_update.sys, "executable", str(exe))
    seen = {}

    def call(command, env):
        seen.update(command=command, env=env)
        return 3

    said = []
    code = required_update.start_new("exe", "0.19.1", ["-c"], said.append, call=call)
    assert code == 3 and seen["command"] == [str(exe), "-c"]
    assert seen["env"][required_update.JUST_UPDATED_ENV] == "1"
    assert said == ["Updated. Starting MinniCode 0.19.1 here."]


def test_on_macos_and_linux_the_new_command_replaces_this_process(monkeypatch, tmp_path):
    program = tmp_path / "minnicode"
    program.write_text("")
    monkeypatch.setattr(required_update.sys, "platform", "linux")
    seen = {}

    def execve(path, args, env):
        seen.update(path=path, args=args, env=env)
        raise SystemExit(0)  # exec never returns

    try:
        required_update.start_new(
            "uv", "0.19.1", ["p"], lambda line: None, execve=execve, which=lambda n: str(program)
        )
    except SystemExit:
        pass
    assert seen["path"] == str(program) and seen["args"] == [str(program), "p"]
    assert seen["env"][required_update.JUST_UPDATED_ENV] == "1"


def test_when_the_new_command_is_not_found_it_asks_to_run_it_again(monkeypatch, tmp_path):
    monkeypatch.setattr(required_update.sys, "platform", "linux")
    monkeypatch.setattr(required_update.os.path, "expanduser", lambda p: str(tmp_path / "gone"))
    said = []
    code = required_update.start_new("uv", "0.19.1", [], said.append, which=lambda n: None)
    assert code == 0 and said == ["Updated. Run minnicode again to start 0.19.1."]


def test_the_waiting_process_ignores_ctrl_c_while_the_new_one_runs():
    import signal

    before = signal.getsignal(signal.SIGINT)
    during = []
    required_update.run_child(
        ["x"], call=lambda c, env: during.append(signal.getsignal(signal.SIGINT))
    )
    assert during == [signal.SIG_IGN] and signal.getsignal(signal.SIGINT) == before


# --- Windows uv: the side folder --------------------------------------------------------------


def _windows(monkeypatch, tmp_path, schedule=True):
    from minni_code.install import winuv

    monkeypatch.setattr(winuv, "updates_dir", lambda: tmp_path)
    spawned = {}

    def fake_schedule(http, version, out, spawn=None, minutes=winuv.WAIT_MINUTES):
        spawned["minutes"] = minutes
        return (tmp_path / "uv.exe", tmp_path / "minnicode.whl") if schedule else None

    monkeypatch.setattr(winuv, "_schedule", fake_schedule)
    return winuv, spawned


def test_windows_runs_the_new_version_from_the_side_folder_and_installs_after(
    monkeypatch, tmp_path
):
    winuv, spawned = _windows(monkeypatch, tmp_path)
    (tmp_path / "run-0.19.0").mkdir()  # an older side folder is cleared
    installs = []

    def run(command, env):
        installs.append(env["UV_TOOL_DIR"])
        bin_dir = tmp_path / "run-0.19.1" / "bin"
        bin_dir.mkdir(parents=True)
        (bin_dir / "minnicode.exe").write_text("")
        return 0

    ran, said = [], []
    code = winuv.update_and_run_here(
        None, "0.19.1", said.append, ["p"], run=run, call=lambda c, env: ran.append(c) or 4
    )
    assert code == 4 and spawned["minutes"] == winuv.RUN_HERE_WAIT_MINUTES
    assert installs == [str(tmp_path / "run-0.19.1" / "tools")]
    assert ran == [[str(tmp_path / "run-0.19.1" / "bin" / "minnicode.exe"), "p"]]
    assert not (tmp_path / "run-0.19.0").exists()
    assert said == ["Updated. Starting MinniCode 0.19.1 here."]


def test_windows_without_a_side_folder_says_close_and_reopen(monkeypatch, tmp_path):
    winuv, _ = _windows(monkeypatch, tmp_path)
    said = []
    code = winuv.update_and_run_here(None, "0.19.1", said.append, [], run=lambda c, env: 1)
    assert code == 0 and "Close it, then run minnicode again." in said[-1]


def test_windows_when_the_download_fails_it_stops_with_the_install_line(monkeypatch, tmp_path):
    winuv, _ = _windows(monkeypatch, tmp_path, schedule=False)
    said = []
    assert winuv.update_and_run_here(None, "0.19.1", said.append, []) == 1
    assert required_update.FAILED in said


def test_the_helper_waits_as_long_as_it_is_told():
    from pathlib import Path

    from minni_code.install import winuv

    script = winuv.after_exit_script(1, [], ["uv"], Path("r.txt"), "update x", minutes=1440)
    assert "-lt 86400;" in script
    assert f"-lt {winuv.WAIT_MINUTES * 60};" in winuv.after_exit_script(
        1, [], ["uv"], Path("r.txt"), "update x"
    )
