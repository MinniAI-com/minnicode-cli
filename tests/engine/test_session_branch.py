"""A saved session carries its folder's git branch: save records it from
git's own HEAD file, list_sessions and `minnicode serve`'s `sessions` list carry it, and it is ""
outside a repo, on a detached HEAD, or in a file saved before it existed."""

import json

from minni_code.core.config import Config
from minni_code.engine import sessions


def _repo(folder, head="ref: refs/heads/feat/login\n"):
    (folder / ".git").mkdir(parents=True)
    (folder / ".git" / "HEAD").write_text(head, encoding="utf-8")
    return folder


def _save(session_id, root, sessions_dir):
    cfg = Config(provider="nvidia", model="m", root=str(root))
    messages = [{"role": "user", "content": "hello"}, {"role": "assistant", "content": "hi"}]
    return sessions.save(session_id, cfg, messages, {}, sessions_dir=sessions_dir)


def test_save_and_list_carry_the_branch(tmp_path):
    root = _repo(tmp_path / "proj")
    store = tmp_path / "sessions"
    path = _save("20261207-100000-aaaa1111", root, store)
    assert json.loads(path.read_text(encoding="utf-8"))["branch"] == "feat/login"
    assert sessions.list_sessions(store)[0]["branch"] == "feat/login"


def test_a_subfolder_of_a_repo_reads_the_repo_top(tmp_path):
    root = _repo(tmp_path / "proj")
    (root / "src" / "deep").mkdir(parents=True)
    assert sessions.branch_of(root / "src" / "deep") == "feat/login"


def test_a_worktree_reads_the_gitdir_its_dotgit_file_names(tmp_path):
    gitdir = tmp_path / "main" / ".git" / "worktrees" / "wt"
    gitdir.mkdir(parents=True)
    (gitdir / "HEAD").write_text("ref: refs/heads/task-1\n", encoding="utf-8")
    absolute = tmp_path / "wt-abs"
    absolute.mkdir()
    (absolute / ".git").write_text(f"gitdir: {gitdir}\n", encoding="utf-8")
    relative = tmp_path / "main" / "wt-rel"
    relative.mkdir()
    (relative / ".git").write_text("gitdir: ../.git/worktrees/wt\n", encoding="utf-8")
    assert [sessions.branch_of(absolute), sessions.branch_of(relative)] == ["task-1", "task-1"]


def test_no_branch_is_empty_and_a_save_never_fails_for_it(tmp_path):
    plain = tmp_path / "plain"
    plain.mkdir()
    detached = _repo(tmp_path / "detached", head="0123456789abcdef0123456789abcdef01234567\n")
    broken = tmp_path / "broken"
    broken.mkdir()
    (broken / ".git").write_text("not a gitdir line\n", encoding="utf-8")
    missing = tmp_path / "missing"
    missing.mkdir()
    (missing / ".git").write_text(f"gitdir: {tmp_path / 'gone'}\n", encoding="utf-8")
    got = [sessions.branch_of(f) for f in (plain, detached, broken, missing, "", None)]
    assert got == ["", "", "", "", "", ""]
    store = tmp_path / "sessions"
    path = _save("20261207-100000-bbbb2222", missing, store)
    assert json.loads(path.read_text(encoding="utf-8"))["branch"] == ""


def test_an_old_file_without_a_branch_lists_as_empty(tmp_path):
    store = tmp_path / "sessions"
    store.mkdir()
    old = {"id": "x", "root": str(tmp_path), "provider": "nvidia", "model": "m", "turns": 1}
    (store / "20261101-100000-cccc3333.json").write_text(json.dumps(old), encoding="utf-8")
    assert sessions.list_sessions(store)[0]["branch"] == ""
