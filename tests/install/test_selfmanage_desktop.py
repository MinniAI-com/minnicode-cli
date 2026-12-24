"""The Desktop app's update path: download, check, unpack safely, swap, put back.
No network: httpx.MockTransport answers."""

import hashlib
import io
import zipfile

import httpx
import pytest

from minni_code.install import selfmanage
from tests.cases import each_case


def zip_bytes(files: dict, extra=None) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, data in files.items():
            z.writestr(name, data)
        for info, data in extra or []:
            z.writestr(info, data)
    return buf.getvalue()


def server(zipped: bytes, sha: str = None, status: int = 200):
    sha = sha or hashlib.sha256(zipped).hexdigest()

    def handler(request: httpx.Request) -> httpx.Response:
        if status != 200:
            return httpx.Response(status)
        if request.url.path.endswith(".sha256"):
            return httpx.Response(200, text=f"{sha}  MinniCode-Desktop.zip\n")
        return httpx.Response(200, content=zipped)

    return httpx.Client(transport=httpx.MockTransport(handler))


@pytest.fixture
def install(tmp_path):
    """An install folder with a Desktop app 1.0 in it."""
    (tmp_path / "MinniCode.exe").write_text("exe")
    app = tmp_path / "Desktop"
    app.mkdir()
    (app / "MinniCode Desktop.exe").write_text("old app")
    return tmp_path


APP_FILES = {"MinniCode Desktop.exe": "new app", "resources/app.asar": "asar"}


def say():
    lines = []
    return lines, lines.append


# ---- unpacking ----------------------------------------------------------------------------


def _case_test_unpacking_refuses_an_entry_outside_the_folder(tmp_path, name):
    archive = tmp_path / "x.zip"
    archive.write_bytes(zip_bytes({"ok.txt": "fine", name: "evil"}))
    with pytest.raises(ValueError):
        selfmanage._safe_unzip(archive, tmp_path / "out")
    assert not (tmp_path / "evil.txt").exists()


def test_unpacking_refuses_an_entry_outside_the_folder(tmp_path):
    each_case(
        _case_test_unpacking_refuses_an_entry_outside_the_folder,
        "name",
        ["../evil.txt", "a/../../evil.txt", "/abs/evil.txt", "C:/evil.txt", "C:evil.txt"],
        tmp_path=tmp_path,
    )


def test_unpacking_refuses_a_link(tmp_path):
    info = zipfile.ZipInfo("link")
    info.external_attr = 0o120777 << 16
    archive = tmp_path / "x.zip"
    archive.write_bytes(zip_bytes({}, extra=[(info, "/etc/passwd")]))
    with pytest.raises(ValueError, match="link"):
        selfmanage._safe_unzip(archive, tmp_path / "out")


def test_unpacking_refuses_a_zip_bomb(tmp_path, monkeypatch):
    monkeypatch.setattr(selfmanage, "MAX_DESKTOP_UNPACKED_BYTES", 10)
    archive = tmp_path / "x.zip"
    archive.write_bytes(zip_bytes({"big.txt": "x" * 100}))
    with pytest.raises(ValueError, match="more than a release"):
        selfmanage._safe_unzip(archive, tmp_path / "out")


# ---- staging ------------------------------------------------------------------------------


def test_stage_unpacks_into_desktop_new_and_writes_the_marker_last(install):
    lines, out = say()
    ok = selfmanage.stage_desktop(server(zip_bytes(APP_FILES)), install, "1.1.0", out)
    assert ok is True
    new = install / "Desktop.new"
    assert (new / "MinniCode Desktop.exe").read_text() == "new app"
    assert (new / "resources" / "app.asar").read_text() == "asar"
    assert selfmanage.staged_desktop(install) == "1.1.0"
    assert (install / "Desktop" / "MinniCode Desktop.exe").read_text() == "old app"
    assert not list(install.glob("*.download"))


def test_a_wrong_checksum_stages_nothing_and_keeps_the_app(install):
    lines, out = say()
    http = server(zip_bytes(APP_FILES), sha="0" * 64)
    assert selfmanage.stage_desktop(http, install, "1.1.0", out) is False
    assert not (install / "Desktop.new").exists()
    assert "checksum" in " ".join(lines) and "unchanged" in " ".join(lines)
    assert (install / "Desktop" / "MinniCode Desktop.exe").read_text() == "old app"


def test_an_evil_archive_stages_nothing(install):
    lines, out = say()
    bad = zip_bytes({"../escape.txt": "x"})
    assert selfmanage.stage_desktop(server(bad), install, "1.1.0", out) is False
    assert not (install / "Desktop.new").exists() and not (install.parent / "escape.txt").exists()


def test_a_release_without_a_desktop_build_is_not_an_error(install):
    lines, out = say()
    assert selfmanage.stage_desktop(server(b"", status=404), install, "0.9.0", out) is None
    assert lines == []


def test_a_half_download_is_not_complete(install):
    (install / "Desktop.new").mkdir()
    (install / "Desktop.new" / "partial.bin").write_text("x")
    assert selfmanage.staged_desktop(install) is None
    assert selfmanage.swap_desktop(install, lambda t: None) == "nothing"
    assert (install / "Desktop" / "MinniCode Desktop.exe").read_text() == "old app"


# ---- swapping -----------------------------------------------------------------------------


def stage(install, version="1.1.0"):
    selfmanage.stage_desktop(server(zip_bytes(APP_FILES)), install, version, lambda t: None)


def test_swap_puts_the_new_app_in_place_and_drops_the_old(install):
    stage(install)
    assert selfmanage.swap_desktop(install, lambda t: None) == "done"
    assert (install / "Desktop" / "MinniCode Desktop.exe").read_text() == "new app"
    assert not (install / "Desktop" / ".complete").exists()
    assert not (install / "Desktop.new").exists() and not (install / "Desktop.old").exists()


def test_a_running_app_locks_its_folder_and_the_swap_waits(install, monkeypatch):
    stage(install)
    real = selfmanage.Path.rename

    def locked(self, target):
        if self.name == "Desktop":
            raise PermissionError("in use")
        return real(self, target)

    monkeypatch.setattr(selfmanage.Path, "rename", locked)
    assert selfmanage.swap_desktop(install, lambda t: None) == "locked"
    assert (install / "Desktop" / "MinniCode Desktop.exe").read_text() == "old app"
    assert selfmanage.staged_desktop(install) == "1.1.0"  # still waiting for a restart


def test_a_failed_swap_puts_the_old_app_back(install, monkeypatch):
    stage(install)
    real = selfmanage.Path.rename

    def fail_second(self, target):
        if self.name == "Desktop.new":
            raise OSError("disk error")
        return real(self, target)

    monkeypatch.setattr(selfmanage.Path, "rename", fail_second)
    lines, out = say()
    assert selfmanage.swap_desktop(install, out) == "failed"
    assert (install / "Desktop" / "MinniCode Desktop.exe").read_text() == "old app"
    assert selfmanage.staged_desktop(install) == "1.1.0"
    assert "disk error" in " ".join(lines)


# ---- the terminal and the app -------------------------------------------------------------


def test_update_swaps_the_app_after_the_exe_in_a_terminal(install, monkeypatch):
    monkeypatch.setattr(selfmanage, "latest_tag", lambda http=None: "v99.0.0")
    monkeypatch.setattr(selfmanage, "_update_exe", lambda *a, **k: 0)
    lines, out = say()
    code = selfmanage.update(
        kind="exe",
        http=server(zip_bytes(APP_FILES)),
        executable=install / "MinniCode.exe",
        out=out,
    )
    assert code == 0
    assert (install / "Desktop" / "MinniCode Desktop.exe").read_text() == "new app"
    assert "updated to 99.0.0" in " ".join(lines)


def test_update_in_a_terminal_with_the_app_running_says_what_to_do(install, monkeypatch):
    monkeypatch.setattr(selfmanage, "latest_tag", lambda http=None: "v99.0.0")
    monkeypatch.setattr(selfmanage, "_update_exe", lambda *a, **k: 0)
    real = selfmanage.Path.rename
    monkeypatch.setattr(
        selfmanage.Path,
        "rename",
        lambda self, t: (
            (_ for _ in ()).throw(PermissionError("in use"))
            if self.name == "Desktop"
            else real(self, t)
        ),
    )
    lines, out = say()
    selfmanage.update(
        kind="exe", http=server(zip_bytes(APP_FILES)), executable=install / "MinniCode.exe", out=out
    )
    assert "Close MinniCode Desktop to finish the update" in " ".join(lines)
    assert selfmanage.staged_desktop(install) == "99.0.0"


def test_update_for_the_app_only_stages(install, monkeypatch):
    monkeypatch.setattr(selfmanage, "latest_tag", lambda http=None: "v99.0.0")
    monkeypatch.setattr(selfmanage, "_update_exe", lambda *a, **k: 0)
    lines, out = say()
    selfmanage.update(
        kind="exe",
        http=server(zip_bytes(APP_FILES)),
        executable=install / "MinniCode.exe",
        out=out,
        desktop="stage",
    )
    assert (install / "Desktop" / "MinniCode Desktop.exe").read_text() == "old app"
    assert selfmanage.staged_desktop(install) == "99.0.0" and "Restart the app" in " ".join(lines)


def test_no_desktop_folder_means_nothing_to_do(tmp_path, monkeypatch):
    (tmp_path / "MinniCode.exe").write_text("exe")
    monkeypatch.setattr(selfmanage, "latest_tag", lambda http=None: "v99.0.0")
    monkeypatch.setattr(selfmanage, "_update_exe", lambda *a, **k: 0)
    boom = httpx.Client(transport=httpx.MockTransport(lambda r: pytest.fail("no request")))
    assert selfmanage.update(kind="exe", http=boom, executable=tmp_path / "MinniCode.exe") == 0


def test_finish_desktop_waits_for_the_app_then_swaps_and_relaunches(install):
    stage(install)
    running = iter([True, True, False])
    launched = []
    waits = []
    code = selfmanage.finish_desktop(
        executable=install / "MinniCode.exe",
        wait_pid=4242,
        relaunch=True,
        out=lambda t: None,
        alive=lambda pid: next(running),
        sleep=waits.append,
        launch=launched.append,
    )
    assert code == 0 and len(waits) == 2
    assert launched == [[str(install / "Desktop" / "MinniCode Desktop.exe")]]
    assert (install / "Desktop" / "MinniCode Desktop.exe").read_text() == "new app"


def test_finish_desktop_gives_up_when_the_app_will_not_close(install):
    stage(install)
    lines, out = say()
    code = selfmanage.finish_desktop(
        executable=install / "MinniCode.exe",
        wait_pid=1,
        out=out,
        alive=lambda pid: True,
        sleep=lambda s: None,
        timeout=0.5,
    )
    assert code == 1 and "still running" in " ".join(lines)
    assert selfmanage.staged_desktop(install) == "1.1.0"


def test_the_finish_command_is_on_the_command_line():
    args = selfmanage.build_parser().parse_args(
        ["update", "--finish-desktop", "--wait-pid", "12", "--relaunch"]
    )
    assert args.finish_desktop and args.wait_pid == 12 and args.relaunch
