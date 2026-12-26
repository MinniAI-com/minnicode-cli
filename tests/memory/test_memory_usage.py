"""The use log of saved memories (memory/usage.py): a new
session counts once, a recall of a saved memory counts, and the file holds
names, counts and dates, never a memory's text."""

import io
import json

import pytest
from rich.console import Console

from minni_code.core import config as config_module
from minni_code.engine import session_life
from minni_code.memory import memorydir, usage
from minni_code.tools import memory_tools
from minni_code.tools.fs import ToolError
from tests import child_env

SECRET_TEXT = "the deploy box answers on port 4471 behind the blue door"


def _save(root, name="deploy-port", scope="project"):
    memorydir.write_memory(
        str(root),
        name,
        "Where the deploy box answers",
        "project",
        SECRET_TEXT,
        scope=scope,
        origin=memorydir.Origin(by="model"),
    )


def _start(root, monkeypatch, **kw):
    monkeypatch.setenv("MINNI_NVIDIA_API_KEY", "test-key")
    cfg = config_module.Config(provider="nvidia", model=None, root=str(root))
    state, _ = session_life.start_session(cfg, Console(file=io.StringIO(), width=120), None, **kw)
    return state


def test_a_new_session_counts_once(tmp_path, monkeypatch):
    _save(tmp_path)
    _start(tmp_path, monkeypatch)
    _start(tmp_path, monkeypatch)
    use = usage.read(str(tmp_path))
    assert use.sessions == 2
    assert use.of("deploy-port").since == 1 and use.of("deploy-port").recalls == 0


def test_a_resume_a_one_shot_run_and_a_child_agent_or_run_child_count_nothing(
    tmp_path, monkeypatch
):
    _save(tmp_path)
    resume = {"id": "20261208-120000-abcd1234", "messages": [], "usage": {}, "turns": 1}
    _start(tmp_path, monkeypatch, resume=resume)
    _start(tmp_path, monkeypatch, one_shot=True)
    monkeypatch.setenv(child_env.CHILD, "1")
    _start(tmp_path, monkeypatch)
    monkeypatch.delenv(child_env.CHILD)
    monkeypatch.setenv("MINNI_RUN_PARENT", "run-1")
    _start(tmp_path, monkeypatch)
    monkeypatch.delenv("MINNI_RUN_PARENT")
    monkeypatch.setenv("MINNI_CONTROL_CASE", "pre-interface")
    _start(tmp_path, monkeypatch)
    assert usage.read(str(tmp_path)).sessions == 0
    assert not usage.path(str(tmp_path)).exists()


def test_a_recall_counts_with_the_session_and_the_date(tmp_path):
    _save(tmp_path)
    usage.session_started(str(tmp_path))
    usage.session_started(str(tmp_path))
    memory_tools.recall_memory(str(tmp_path), "deploy-port")
    memory_tools.recall_memory(str(tmp_path), "deploy-port.md")
    entry = usage.read(str(tmp_path)).of("deploy-port")
    assert entry.recalls == 2 and entry.last_session == 2
    assert memorydir._parse_stamp(entry.last) is not None


def test_a_recall_of_minnicodes_own_topic_or_a_miss_counts_nothing(tmp_path):
    from minni_code.memory import loader

    topic = loader.ON_DEMAND[0].file[:-3]
    memory_tools.recall_memory(str(tmp_path), topic)
    with pytest.raises(ToolError, match="no memory named"):
        memory_tools.recall_memory(str(tmp_path), "no-such-memory")
    assert usage.read(str(tmp_path)).memories == {}
    assert not usage.path(str(tmp_path)).exists()


def test_a_user_memory_recall_is_logged_in_the_user_tier_without_a_session(tmp_path):
    _save(tmp_path, "my-editor", scope="user")
    memory_tools.recall_memory(str(tmp_path), "my-editor")
    entry = usage.read(str(tmp_path), "user").of("my-editor")
    assert entry.recalls == 1 and entry.last_session is None
    assert usage.read(str(tmp_path)).memories == {}


def test_the_file_holds_no_memory_text(tmp_path):
    _save(tmp_path)
    usage.session_started(str(tmp_path))
    memory_tools.recall_memory(str(tmp_path), "deploy-port")
    text = usage.path(str(tmp_path)).read_text(encoding="utf-8")
    assert "4471" not in text and "deploy box" not in text and "blue door" not in text
    data = json.loads(text)
    assert set(data) == {"sessions", "memories"}
    assert set(data["memories"]["deploy-port"]) <= {"recalls", "last_session", "last", "since"}


def test_a_name_no_longer_on_disk_is_dropped_and_a_bad_file_reads_empty(tmp_path):
    _save(tmp_path, "one")
    _save(tmp_path, "two")
    usage.session_started(str(tmp_path))
    memorydir.delete_memory(str(tmp_path), "one")
    usage.session_started(str(tmp_path))
    assert set(usage.read(str(tmp_path)).memories) == {"two"}
    usage.path(str(tmp_path)).write_text("{not json", encoding="utf-8")
    assert usage.read(str(tmp_path)).sessions == 0
    assert usage.session_started(str(tmp_path)) == 1  # written again


def test_a_broken_log_never_fails_a_recall(tmp_path, monkeypatch):
    _save(tmp_path)

    def broken(*a, **k):
        raise OSError("disk full")

    monkeypatch.setattr(usage, "_write", broken)
    assert SECRET_TEXT in memory_tools.recall_memory(str(tmp_path), "deploy-port")
