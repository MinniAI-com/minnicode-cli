"""/remember, /forget and /memory routing between MINNI.md and the saved-memory
directory (src/minni_code/memory/memorydir.py), and their surfacing in /status."""

import io

from rich.console import Console

from minni_code.cli.commands import SessionState, handle_command
from minni_code.core.config import Config
from minni_code.memory import memorydir, signing
from minni_code.safety import AutoApprove


def _cfg(root, **kw) -> Config:
    base = dict(
        provider="nvidia",
        model=None,
        root=str(root),
        user_memory_path=str(root / "no-user-memory.md"),
    )
    base.update(kw)
    return Config(**base)


def _state(cfg):
    console = Console(file=io.StringIO(), force_terminal=False, width=200)
    return SessionState(
        console=console,
        cfg=cfg,
        client=None,
        auto=AutoApprove(),
        messages=[{"role": "system", "content": "s"}],
        session_usage={"input_tokens": 0, "output_tokens": 0},
    )


# --- /remember routing ---


def test_remember_plain_writes_memory_not_minni_md(tmp_path):
    cfg = _cfg(tmp_path)
    state = _state(cfg)

    handle_command("/remember tabs, not spaces, in this repo", state)

    assert not (tmp_path / "MINNI.md").exists()
    memories = memorydir.list_memories(str(tmp_path))
    assert len(memories) == 1
    assert "tabs" in memories[0]["description"]
    text = memorydir.read_memory(str(tmp_path), memories[0]["name"])
    assert "tabs, not spaces, in this repo" in text
    assert "tabs, not spaces, in this repo" in state.messages[0]["content"]


def test_remember_rule_writes_minni_md_not_memory(tmp_path):
    cfg = _cfg(tmp_path)
    state = _state(cfg)

    handle_command("/remember rule prefer httpx over requests", state)

    text = (tmp_path / "MINNI.md").read_text(encoding="utf-8")
    assert "## Conventions" in text and "- prefer httpx over requests" in text
    assert memorydir.list_memories(str(tmp_path)) == []


def test_remember_note_with_explicit_slug(tmp_path):
    cfg = _cfg(tmp_path)
    state = _state(cfg)

    handle_command("/remember note foo-bar: always squash merge commits", state)

    memories = memorydir.list_memories(str(tmp_path))
    assert [m["name"] for m in memories] == ["foo-bar"]
    text = memorydir.read_memory(str(tmp_path), "foo-bar")
    assert "always squash merge commits" in text


def test_remember_note_without_slug_derives_one(tmp_path):
    cfg = _cfg(tmp_path)
    state = _state(cfg)

    handle_command("/remember note the CI runner is slow on Mondays", state)

    memories = memorydir.list_memories(str(tmp_path))
    assert len(memories) == 1
    assert memories[0]["name"] == "the-ci-runner-is"  # first 4 words


def test_remember_local_still_writes_local_file_not_memory(tmp_path):
    cfg = _cfg(tmp_path)
    state = _state(cfg)

    handle_command("/remember local this box uses a proxy on 8080", state)

    assert (tmp_path / "MINNI.local.md").exists()
    assert memorydir.list_memories(str(tmp_path)) == []


# --- /forget ---


def test_forget_removes_file_and_index_line(tmp_path):
    cfg = _cfg(tmp_path)
    state = _state(cfg)
    memorydir.write_memory(str(tmp_path), "s1", "d", "note", "content")
    memorydir.write_memory(str(tmp_path), "s2", "d", "note", "content")

    handle_command("/forget s1", state)

    assert [m["name"] for m in memorydir.list_memories(str(tmp_path))] == ["s2"]
    index = memorydir.index_path(str(tmp_path)).read_text(encoding="utf-8")
    assert "s1" not in index and "s2" in index
    assert "forgot s1" in state.console.file.getvalue()


def test_forget_missing_errors(tmp_path):
    cfg = _cfg(tmp_path)
    state = _state(cfg)

    handle_command("/forget nope", state)

    out = state.console.file.getvalue()
    assert "no memory named nope" in out


# --- /memory ---


def test_memory_shows_the_index(tmp_path):
    cfg = _cfg(tmp_path)
    state = _state(cfg)
    memorydir.write_memory(str(tmp_path), "s1", "a fact worth knowing", "note", "content")

    handle_command("/memory", state)

    out = state.console.file.getvalue()
    assert "saved memories (1)" in out
    assert "s1: a fact worth knowing" in out


def test_memory_with_name_shows_that_file(tmp_path):
    cfg = _cfg(tmp_path)
    state = _state(cfg)
    memorydir.write_memory(str(tmp_path), "s1", "d", "note", "the actual content")

    handle_command("/memory s1", state)

    out = state.console.file.getvalue()
    assert "the actual content" in out


def test_memory_with_missing_name_errors(tmp_path):
    cfg = _cfg(tmp_path)
    state = _state(cfg)

    handle_command("/memory nope", state)

    out = state.console.file.getvalue()
    assert "no memory named nope" in out


# --- memory upkeep: use, the stale mark, put away, keep (memory/upkeep.py) ---


def _model_memory(root, name, content, saved=None):
    from tests.memory.test_memory_save_step import saved_then_gone

    saved_then_gone(
        root,
        content,
        lambda: memorydir.write_memory(
            str(root),
            name,
            f"About {name}",
            "project",
            content,
            origin=memorydir.Origin(by="model"),
        ),
    )
    if saved:
        path = memorydir.on_demand_dir(str(root)) / f"{name}.md"
        meta, body = memorydir.parse_memory_file(path.read_text(encoding="utf-8"))
        meta["saved"] = saved
        path.write_text(signing.sign(memorydir.render_memory_file(meta, body)), encoding="utf-8")


def test_memory_shows_each_memorys_use_and_the_stale_mark(tmp_path):
    from minni_code.memory import usage
    from minni_code.tools import memory_tools

    state = _state(_cfg(tmp_path))
    _model_memory(tmp_path, "runner", "Run the suite with the quiet flag before each commit.")
    _model_memory(tmp_path, "parser", "The parser is in src/gone/parser.py.")
    for _ in range(3):
        usage.session_started(str(tmp_path))
    memory_tools.recall_memory(str(tmp_path), "runner")
    usage.session_started(str(tmp_path))

    handle_command("/memory", state)

    out = state.console.file.getvalue()
    assert "runner: About runner (today, by the model, used 1 time, last 1 session ago)" in out
    assert "parser: About parser (today, by the model, never used, the files it names are" in out


def test_memory_archived_lists_the_reason_and_keep_brings_one_back(tmp_path):
    from minni_code.memory import upkeep, usage

    state = _state(_cfg(tmp_path))
    _model_memory(tmp_path, "parser", "The parser is in src/gone/parser.py.")
    _model_memory(
        tmp_path, "faded", "A long fact the model saved and nobody used.", "2026-01-01T10:00Z"
    )
    for _ in range(31):
        usage.session_started(str(tmp_path))
    assert sorted(upkeep.at_session_start(str(tmp_path))) == ["faded", "parser"]

    handle_command("/memory", state)
    assert "2 memories put away: /memory archived" in state.console.file.getvalue()
    handle_command("/memory archived", state)
    out = state.console.file.getvalue()
    assert "put away (2)" in out
    assert "faded: About faded" in out and "put away: not used" in out
    assert "parser: About parser" in out and "put away: files gone" in out

    handle_command("/memory keep faded", state)
    assert "brought back faded; it stays from now on" in state.console.file.getvalue()
    assert "About faded" in state.messages[0]["content"]
    assert [m["name"] for m in memorydir.list_memories(str(tmp_path))] == ["faded"]

    handle_command("/forget parser", state)
    assert "forgot parser (it was put away)" in state.console.file.getvalue()
    assert memorydir.list_archived(str(tmp_path)) == []


def test_memory_keep_without_a_name_or_on_a_missing_one_says_so(tmp_path):
    state = _state(_cfg(tmp_path))
    handle_command("/memory keep", state)
    handle_command("/memory keep nope", state)
    out = state.console.file.getvalue()
    assert "usage: /memory keep <name>" in out and "no memory named nope" in out


# --- /status ---


def test_status_shows_memory_count(tmp_path):
    cfg = _cfg(tmp_path)
    state = _state(cfg)

    handle_command("/status", state)
    assert "memories: 0" in state.console.file.getvalue()

    memorydir.write_memory(str(tmp_path), "s1", "d", "note", "content")
    state.console.file.truncate(0)
    state.console.file.seek(0)
    handle_command("/status", state)
    assert "memories: 1" in state.console.file.getvalue()
