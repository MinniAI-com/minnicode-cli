"""The side panel's Summary from the engine (lineage.py): the commit
checked out, and each agent that worked in the session with its time. The main agent's time is
the sum of its turns and each delegate_task run is one helper on the session's model; both are
kept in the saved session file, so a reopened chat shows the same lineage. Nothing of it reaches
the model."""

import json
import subprocess

import pytest

from minni_code.engine import lineage, sessions


@pytest.fixture(autouse=True)
def _fresh():
    lineage._BY_SESSION.clear()
    yield
    lineage._BY_SESSION.clear()


def _git(root, *args):
    subprocess.run(
        ["git", "-c", "user.name=T", "-c", "user.email=t@example.com", *args],
        cwd=root,
        check=True,
        capture_output=True,
    )


class _Cfg:
    def __init__(self, root):
        self.root = str(root)
        self.provider = "nvidia"
        self.model = "nemotron-3-ultra"


# ---- recording -------------------------------------------------------------------------------


def test_turns_add_up_to_the_main_agent_and_each_helper_run_is_its_own_row():
    lineage.turn_ended("s1", 12.4)
    lineage.turn_ended("s1", 3.9)
    lineage.helper_started("s1", "c1", "nemotron-3-ultra")
    rows = lineage.agents("s1", "nemotron-3-ultra", running=True)
    assert rows[0] == {
        "name": "MinniCode",
        "model": "nemotron-3-ultra",
        "kind": "main",
        "seconds": 16,
        "running": True,
    }
    assert rows[1]["kind"] == "helper" and rows[1]["running"] is True
    assert rows[1]["name"] == "Helper" and rows[1]["model"] == "nemotron-3-ultra"
    lineage.helper_finished("s1", "c1", 7.6)
    assert lineage.agents("s1", "m", running=False)[1] == {
        "name": "Helper",
        "model": "nemotron-3-ultra",
        "kind": "helper",
        "seconds": 7,
        "running": False,
    }


def test_a_session_with_nothing_recorded_has_the_main_agent_only_and_saves_nothing():
    assert lineage.agents("none", "m", running=False) == [
        {"name": "MinniCode", "model": "m", "kind": "main", "seconds": 0, "running": False}
    ]
    assert lineage.saved("none") is None


def test_the_helper_list_is_capped():
    for n in range(lineage.MAX_HELPERS + 5):
        lineage.helper_started("s1", f"c{n}", "m")
        lineage.helper_finished("s1", f"c{n}", 1)
    assert len(lineage.saved("s1")["helpers"]) == lineage.MAX_HELPERS


def test_a_broken_saved_lineage_gives_nothing_and_a_known_session_is_never_replaced():
    lineage.seed("s1", "not a dict")
    lineage.seed("s2", {"main_seconds": "x", "helpers": ["bad", {"seconds": -3}]})
    assert lineage.saved("s1") is None
    assert lineage.saved("s2") == {
        "main_seconds": 0.0,
        "helpers": [{"name": "Helper", "model": "", "seconds": 0.0}],
    }
    lineage.turn_ended("s3", 5)
    lineage.seed("s3", {"main_seconds": 99, "helpers": []})
    assert lineage.saved("s3")["main_seconds"] == 5


# ---- the saved session file --------------------------------------------------------------------


def test_the_lineage_round_trips_through_the_saved_session(tmp_path):
    sid = sessions.new_session_id()
    lineage.turn_ended(sid, 61.2)
    lineage.helper_started(sid, "c1", "mistral-large-4")
    lineage.helper_finished(sid, "c1", 14.0)
    folder = tmp_path / "sessions"
    path = sessions.save(sid, _Cfg(tmp_path), [{"role": "user", "content": "hi"}], {}, folder)
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["lineage"] == {
        "main_seconds": 61.2,
        "helpers": [{"name": "Helper", "model": "mistral-large-4", "seconds": 14.0}],
    }
    assert "lineage" not in json.dumps(data["messages"])  # never in the model's messages
    lineage._BY_SESSION.clear()  # a new process opens the saved chat
    sessions.load(sid, folder)
    rows = lineage.agents(sid, "m", running=False)
    assert [(r["kind"], r["seconds"]) for r in rows] == [("main", 61), ("helper", 14)]
    # and the next save keeps it
    again = sessions.save(sid, _Cfg(tmp_path), [{"role": "user", "content": "hi"}], {}, folder)
    assert json.loads(again.read_text(encoding="utf-8"))["lineage"]["main_seconds"] == 61.2


def test_an_old_session_file_without_a_lineage_loads_and_saves_without_one(tmp_path):
    folder = tmp_path / "sessions"
    sid = sessions.new_session_id()
    path = sessions.save(sid, _Cfg(tmp_path), [], {}, folder)
    assert "lineage" not in json.loads(path.read_text(encoding="utf-8"))
    sessions.load(sid, folder)
    assert lineage.agents(sid, "m", running=False)[1:] == []


# ---- the last commit --------------------------------------------------------------------------


def test_the_last_commit_is_its_short_hash_and_subject(tmp_path):
    _git(tmp_path, "init", "-q")
    (tmp_path / "a.txt").write_text("a\n")
    _git(tmp_path, "add", "a.txt")
    _git(tmp_path, "commit", "-q", "-m", "Add CSV export\n\nThe body is not shown.")
    found = lineage.last_commit(str(tmp_path))
    full = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=tmp_path, capture_output=True, text=True
    ).stdout.strip()
    assert found["subject"] == "Add CSV export"
    assert full.startswith(found["hash"]) and 4 <= len(found["hash"]) < len(full)


def test_a_long_subject_is_capped(tmp_path):
    _git(tmp_path, "init", "-q")
    _git(tmp_path, "commit", "-q", "--allow-empty", "-m", "x" * 500)
    assert len(lineage.last_commit(str(tmp_path))["subject"]) == lineage.MAX_SUBJECT_CHARS


def test_a_repo_with_no_commit_and_a_folder_with_no_git_give_none(tmp_path, monkeypatch):
    # Git never looks for a repository above the test's folder.
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path))
    empty = tmp_path / "empty"
    empty.mkdir()
    _git(empty, "init", "-q")
    assert lineage.last_commit(str(empty)) is None
    plain = tmp_path / "plain"
    plain.mkdir()
    assert lineage.last_commit(str(plain)) is None


def test_a_git_failure_gives_none_and_never_raises(tmp_path, monkeypatch):
    from minni_code.tools import git

    def broken(*a, **k):
        raise OSError("no git")

    monkeypatch.setattr(git, "_run_git", broken)
    assert lineage.last_commit(str(tmp_path)) is None


# ---- minnicode serve ---------------------------------------------------------------------------


# ---- broken saved lineages, odd numbers, git outside the lock ------------------------------------

BAD_LINEAGES = [
    5,
    True,
    "text",
    [1, 2],
    {"helpers": 5},
    {"helpers": True},
    {"helpers": 1.5},
    {"helpers": "abc"},
    {"helpers": {"a": 1}},
    {"helpers": [5, None, "x", [1], {"name": {"a": 1}, "model": [2], "seconds": "x"}]},
    {"main_seconds": [1], "helpers": None},
    {"main_seconds": {"a": 1}},
]


def _write_bad(folder, root):
    folder.mkdir()
    ids = []
    for n, bad in enumerate(BAD_LINEAGES):
        sid = f"20261207-0000{n:02d}-abcd{n:04d}"
        payload = {"id": sid, "root": str(root), "messages": [], "lineage": bad}
        (folder / f"{sid}.json").write_text(json.dumps(payload), encoding="utf-8")
        ids.append(sid)
    return ids


def test_a_saved_file_with_a_broken_lineage_still_lists_and_loads(tmp_path):
    folder = tmp_path / "sessions"
    ids = _write_bad(folder, tmp_path)
    assert {e["id"] for e in sessions.list_sessions(folder, limit=100)} == set(ids)
    for sid in ids:
        assert sessions.load(sid, folder)["id"] == sid  # never raises
        rows = lineage.agents(sid, "m", running=False)
        assert rows[0]["kind"] == "main"
        assert all(isinstance(r["seconds"], int) for r in rows)


def test_infinite_or_nan_seconds_count_as_none_and_never_overflow():
    lineage.seed(
        "s1",
        {
            "main_seconds": float("inf"),
            "helpers": [{"seconds": float("nan")}, {"seconds": float("-inf")}, {"seconds": 1e400}],
        },
    )
    lineage.turn_ended("s2", float("inf"))
    lineage.turn_ended("s2", float("nan"))
    lineage.helper_started("s2", "c1", "m")
    lineage.helper_finished("s2", "c1", float("inf"))
    for sid in ("s1", "s2"):
        rows = lineage.agents(sid, "m", running=False)
        assert [r["seconds"] for r in rows] == [0] * len(rows)
    assert json.loads(json.dumps(lineage.saved("s2"), allow_nan=False))
