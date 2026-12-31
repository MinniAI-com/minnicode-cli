"""What a conversation, a killed MinniCode or a child agent leaves on the disk goes away again."""

import os
import subprocess
import sys
import time
from types import SimpleNamespace

from minni_code.core import config as config_module
from minni_code.core import own_temp
from minni_code.engine import sessions
from minni_code.tools import shell


def _picture(folder, number, days=2):
    path = folder / f"{number:016x}.png"
    path.write_bytes(b"png")
    old = time.time() - days * 24 * 3600
    os.utime(path, (old, old))
    return path.name


def _save(saved, number, *pictures):
    marks = "\n".join(f"[Attached image: a.png (minni-image:{name})]" for name in pictures)
    messages = [{"role": "system", "content": "s"}, {"role": "user", "content": f"hi\n{marks}"}]
    cfg = SimpleNamespace(root="/p", provider="nvidia", model="m")
    sessions.save(f"20260101-{number:06d}-aaaaaaaa", cfg, messages, {}, sessions_dir=saved)


def test_a_dropped_conversation_takes_its_own_pictures_along(tmp_path, monkeypatch):
    monkeypatch.setattr(sessions, "MAX_SESSIONS_KEPT", 3)
    saved, folder = tmp_path / "sessions", tmp_path / "attachments"
    folder.mkdir()
    (folder / "notes.txt").write_text("not a picture of ours")
    own, shared, kept, orphan = (_picture(folder, n) for n in range(4))
    today = _picture(folder, 9, days=0)
    _save(saved, 1, own, shared)
    _save(saved, 2, shared)
    _save(saved, 3, kept)
    assert len(list(folder.iterdir())) == 6  # nothing was dropped yet
    _save(saved, 4)
    left = {path.name for path in folder.iterdir()}
    assert left == {shared, kept, today, "notes.txt"}, (own, orphan)


def test_a_file_that_cannot_be_read_keeps_every_picture(tmp_path, monkeypatch):
    monkeypatch.setattr(sessions, "MAX_SESSIONS_KEPT", 2)
    saved, folder = tmp_path / "sessions", tmp_path / "attachments"
    folder.mkdir()
    own = _picture(folder, 1)
    _save(saved, 1, own)
    _save(saved, 2)
    (saved / "20260101-000003-aaaaaaaa.json").write_text("{half a fi")
    _save(saved, 4)
    assert (folder / own).exists()


def test_a_deleted_conversation_takes_its_own_pictures_along(tmp_path):
    saved, folder = tmp_path / "sessions", tmp_path / "attachments"
    folder.mkdir()
    own, shared = _picture(folder, 1, days=0), _picture(folder, 2, days=0)
    other = _picture(folder, 3)
    _save(saved, 1, own, shared)
    _save(saved, 2, shared)
    sessions.delete("20260101-000001-aaaaaaaa", saved)
    assert {path.name for path in folder.iterdir()} == {shared, other}


def _ended_pid():
    done = subprocess.Popen([sys.executable, "-c", ""])
    done.wait()
    return done.pid


def test_the_output_a_killed_minnicode_left_is_removed_at_the_next_start():
    folder = os.path.join(str(config_module.user_home_dir()), "background")
    os.makedirs(folder, exist_ok=True)
    left, running = f"{_ended_pid()}-{'a' * 32}.log", f"{os.getpid()}-{'b' * 32}.log"
    for name in (left, left + ".exit", running, "mine.txt"):
        open(os.path.join(folder, name), "w").close()
    shell.remove_left_logs()
    assert sorted(os.listdir(folder)) == sorted([running, "mine.txt"])


def test_a_child_agents_folders_go_with_it(tmp_path):
    outside = tmp_path / "cache"
    outside.mkdir()
    (outside / "kept.txt").write_text("x")
    temp = tmp_path / "temp"
    temp.mkdir()
    code = (
        "import os, sys\nfrom minni_code.safety import child_rules\n"
        "child_rules.tool_env(dict(os.environ))\n"
        "if os.name != 'nt':\n"
        "    os.symlink(sys.argv[1], os.path.join(child_rules._EMPTY_HOME, 'linked'))\n"
        "if sys.argv[2] == 'killed':\n    os._exit(9)\n"
    )
    env = {**os.environ, "PYTHONPATH": os.pathsep.join(p for p in sys.path if p)}
    env.update({"TMPDIR": str(temp), "TEMP": str(temp), "TMP": str(temp)})
    for how in ("ended", "killed"):
        subprocess.run([sys.executable, "-c", code, str(outside), how], env=env, timeout=60)
        assert len(list(temp.iterdir())) == (0 if how == "ended" else 2), how
    subprocess.run([sys.executable, "-c", code, str(outside), "ended"], env=env, timeout=60)
    assert list(temp.iterdir()) == []  # the next one took what the killed one left
    assert (outside / "kept.txt").exists()


def test_a_running_process_keeps_its_folder(tmp_path, monkeypatch):
    monkeypatch.setattr(own_temp.tempfile, "tempdir", str(tmp_path))
    made = own_temp.make("minni-test-")
    assert own_temp.make("minni-test-") != made and os.path.isdir(made)


def test_the_next_session_knows_no_program_of_the_last(monkeypatch):
    monkeypatch.setitem(shell._ENDED, 4242, ("npm run secret-project", 0))
    shell.stop_all_background()
    assert not shell._ENDED
