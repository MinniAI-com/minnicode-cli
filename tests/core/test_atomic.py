"""src/minni_code/core/atomic.py: every file MinniCode writes is written whole or not at all."""

import os
import stat
import sys

import pytest

from minni_code.core import atomic


def test_writes_bytes_and_text_exactly(tmp_path):
    target = tmp_path / "a.txt"
    atomic.write_bytes(target, b"one\r\ntwo\n")
    assert target.read_bytes() == b"one\r\ntwo\n"
    atomic.write_text(target, "x\r\ny\n")
    assert target.read_bytes() == b"x\r\ny\n"  # no newline translation, ever


def test_no_temp_file_is_left_behind(tmp_path):
    target = tmp_path / "a.txt"
    atomic.write_text(target, "hi")
    assert [p.name for p in tmp_path.iterdir()] == ["a.txt"]


def test_a_failure_mid_write_keeps_the_old_content_and_no_temp(tmp_path, monkeypatch):
    target = tmp_path / "a.txt"
    target.write_bytes(b"old")

    def boom(fd):
        raise OSError("disk full")

    monkeypatch.setattr(atomic.os, "fsync", boom)
    with pytest.raises(OSError, match="disk full"):
        atomic.write_bytes(target, b"new")
    assert target.read_bytes() == b"old"
    assert [p.name for p in tmp_path.iterdir()] == ["a.txt"]


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX permission bits")
def test_an_overwrite_keeps_the_file_mode(tmp_path):
    target = tmp_path / "run.sh"
    target.write_text("old")
    os.chmod(target, 0o755)
    atomic.write_text(target, "new")
    assert stat.S_IMODE(os.stat(target).st_mode) == 0o755


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX permission bits")
def test_a_new_file_gets_the_umask_default_not_0600(tmp_path):
    old = os.umask(0o022)
    try:
        atomic.write_text(tmp_path / "new.py", "x")
    finally:
        os.umask(old)
    assert stat.S_IMODE(os.stat(tmp_path / "new.py").st_mode) == 0o644


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX permission bits")
def test_private_writes_are_owner_only_on_posix(tmp_path):
    atomic.write_text(tmp_path / "config.json", "{}", private=True)
    assert stat.S_IMODE(os.stat(tmp_path / "config.json").st_mode) == 0o600


def test_a_locked_target_is_retried_then_written_in_place(tmp_path, monkeypatch):
    target = tmp_path / "a.txt"
    target.write_text("old")
    calls = []

    def locked(src, dst):
        calls.append(dst)
        raise PermissionError("in use")

    monkeypatch.setattr(atomic.os, "replace", locked)
    monkeypatch.setattr(atomic.time, "sleep", lambda s: None)
    atomic.write_text(target, "new")
    assert len(calls) == atomic.REPLACE_ATTEMPTS
    assert target.read_text() == "new"
    assert [p.name for p in tmp_path.iterdir()] == ["a.txt"]


def test_a_lock_that_clears_uses_the_atomic_path(tmp_path, monkeypatch):
    target = tmp_path / "a.txt"
    target.write_text("old")
    real = os.replace
    state = {"n": 0}

    def flaky(src, dst):
        state["n"] += 1
        if state["n"] < 3:
            raise PermissionError("scanner")
        return real(src, dst)

    monkeypatch.setattr(atomic.os, "replace", flaky)
    monkeypatch.setattr(atomic.time, "sleep", lambda s: None)
    atomic.write_text(target, "new")
    assert state["n"] == 3
    assert target.read_text() == "new"


def test_two_writers_never_share_a_temp_name(tmp_path, monkeypatch):
    seen = []
    real = os.open

    def spy(path, flags, mode=0o777):
        seen.append(os.path.basename(path))
        return real(path, flags, mode)

    monkeypatch.setattr(atomic.os, "open", spy)
    atomic.write_text(tmp_path / "s.json", "1")
    atomic.write_text(tmp_path / "s.json", "2")
    assert len(set(seen)) == 2


def test_a_failed_tool_write_leaves_the_users_file_whole(tmp_path, monkeypatch):
    from minni_code.tools import fs

    (tmp_path / "app.py").write_text("print('old')\n")
    monkeypatch.setattr(atomic.os, "fsync", lambda fd: (_ for _ in ()).throw(OSError("no space")))
    with pytest.raises(OSError):
        fs.edit_file(str(tmp_path), "app.py", "old", "new")
    assert (tmp_path / "app.py").read_text() == "print('old')\n"
    assert [p.name for p in tmp_path.iterdir()] == ["app.py"]


def test_a_failed_session_save_keeps_the_previous_save(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from minni_code.engine import sessions

    cfg = SimpleNamespace(root=str(tmp_path), provider="nvidia", model="m")
    sid = sessions.new_session_id()
    sessions.save(sid, cfg, [{"role": "user", "content": "one"}], {}, sessions_dir=tmp_path)
    monkeypatch.setattr(atomic.os, "fsync", lambda fd: (_ for _ in ()).throw(OSError("no space")))
    with pytest.raises(OSError):
        sessions.save(sid, cfg, [{"role": "user", "content": "two"}], {}, sessions_dir=tmp_path)
    assert sessions.load(sid, sessions_dir=tmp_path)["messages"][0]["content"] == "one"
