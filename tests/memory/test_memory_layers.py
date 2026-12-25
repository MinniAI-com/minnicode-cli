"""Memory layers added on top of v3: MINNI.local.md (per-machine, uncommitted project memory)
and nested MINNI.md files loaded once per session when a file under their directory is touched."""

import io

from rich.console import Console

from minni_code import memory
from minni_code.cli.commands import SessionState, handle_command
from minni_code.core.config import Config
from minni_code.engine import agent as agent_mod
from minni_code.memory import memorydir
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


def _state(cfg, messages=None, client=None):
    console = Console(file=io.StringIO(), force_terminal=False, width=200)
    return SessionState(
        console=console,
        cfg=cfg,
        client=client,
        auto=AutoApprove(),
        messages=messages or [{"role": "system", "content": "s"}],
        session_usage={"input_tokens": 0, "output_tokens": 0},
    )


# --- local_memory_file ---


def test_local_memory_file_name():
    assert memory.local_memory_file("MINNI.md") == "MINNI.local.md"
    assert memory.local_memory_file("PROJECT.md") == "PROJECT.local.md"
    assert memory.local_memory_file("NOTES") == "NOTES.local.md"


# --- loaded in the system prompt ---


def test_local_memory_loaded_after_project_memory(tmp_path):
    (tmp_path / "MINNI.md").write_text("# P\n\n## Notes\n- shared note\n")
    (tmp_path / "MINNI.local.md").write_text("machine-specific path: D:\\dev\n")
    cfg = _cfg(tmp_path)

    prompt = memory.load_system_prompt(cfg)

    i_proj = prompt.index("PROJECT MEMORY (MINNI.md")
    i_local = prompt.index(
        "PROJECT MEMORY, LOCAL (MINNI.local.md, this machine only, not committed; may have "
        "been written by you in an earlier session)"
    )
    assert i_proj < i_local
    assert "machine-specific path" in prompt


def test_absent_local_memory_omits_the_section(tmp_path):
    (tmp_path / "MINNI.md").write_text("# P\n")
    cfg = _cfg(tmp_path)

    prompt = memory.load_system_prompt(cfg)

    assert "PROJECT MEMORY, LOCAL" not in prompt


def test_environment_block_reports_both_memory_files(tmp_path):
    (tmp_path / "MINNI.md").write_text("# P\n")
    block = memory.environment_block(_cfg(tmp_path))
    assert "memory: MINNI.md present, MINNI.local.md absent" in block

    (tmp_path / "MINNI.local.md").write_text("x\n")
    block = memory.environment_block(_cfg(tmp_path))
    assert "memory: MINNI.md present, MINNI.local.md present" in block


# --- ensure_local_excluded ---


def test_ensure_local_excluded_appends_once_and_is_idempotent(repo):
    memory.ensure_local_excluded(str(repo), "MINNI.md")
    exclude = (repo / ".git" / "info" / "exclude").read_text(encoding="utf-8")
    assert exclude.count("MINNI.local.md") == 1

    memory.ensure_local_excluded(str(repo), "MINNI.md")
    exclude = (repo / ".git" / "info" / "exclude").read_text(encoding="utf-8")
    assert exclude.count("MINNI.local.md") == 1


def test_ensure_local_excluded_does_nothing_without_git_info(tmp_path):
    # tmp_path has no .git at all here -- no repo fixture used.
    memory.ensure_local_excluded(str(tmp_path), "MINNI.md")
    assert not (tmp_path / ".git").exists()


# --- /remember local ---


def test_remember_local_writes_local_file_not_project_file(repo):
    cfg = _cfg(repo)
    state = _state(cfg)

    handle_command("/remember local this box uses a proxy on 8080", state)

    local_text = (repo / "MINNI.local.md").read_text(encoding="utf-8")
    assert "## Notes" in local_text and "- this box uses a proxy on 8080" in local_text
    assert not (repo / "MINNI.md").exists()
    assert memorydir.list_memories(str(repo)) == []
    assert "this box uses a proxy on 8080" in state.messages[0]["content"]

    exclude = (repo / ".git" / "info" / "exclude").read_text(encoding="utf-8")
    assert "MINNI.local.md" in exclude


def test_remember_local_never_enforced(repo):
    cfg = _cfg(repo)
    state = _state(cfg)

    handle_command("/remember local never touch legacy/", state)

    assert cfg.protected_paths == []
    assert not (repo / ".minnicode.json").exists()


# --- /memory shows the local file too ---


def test_show_memory_includes_local_file(repo):
    cfg = _cfg(repo)
    state = _state(cfg)
    handle_command("/remember gotcha tabs only", state)
    handle_command("/remember local machine note", state)
    said = len(state.console.file.getvalue())

    handle_command("/memory", state)

    out = state.console.file.getvalue()[said:]
    assert "tabs only" in out
    assert "MINNI.local.md" in out and "machine note" in out


# --- /status shows both files' presence and line counts ---


def test_status_reports_both_memory_files(repo):
    cfg = _cfg(repo)
    state = _state(cfg)
    handle_command("/remember gotcha plain note", state)  # lands in MINNI.md, unlike plain text
    handle_command("/remember local machine note", state)

    handle_command("/status", state)

    out = state.console.file.getvalue()
    assert "MINNI.md (present" in out
    assert "MINNI.local.md (present" in out


# --- nested_memory_files ---


def test_nested_memory_files_nearest_first_excludes_root_and_caps(tmp_path):
    (tmp_path / "MINNI.md").write_text("# root, never returned\n")
    (tmp_path / "a").mkdir()
    (tmp_path / "a" / "MINNI.md").write_text("outer note")
    (tmp_path / "a" / "b").mkdir()
    (tmp_path / "a" / "b" / "MINNI.md").write_text("x" * 5000)
    (tmp_path / "a" / "b" / "c.py").write_text("pass\n")

    results = memory.nested_memory_files(str(tmp_path), "MINNI.md", "a/b/c.py")

    assert [rel for rel, _ in results] == ["a/b/MINNI.md", "a/MINNI.md"]
    nearest_content = results[0][1]
    assert nearest_content.startswith("x" * 100)
    assert nearest_content.endswith("[...memory file truncated...]")
    assert len(nearest_content) == memory.MAX_NESTED_MEMORY_CHARS + len(
        "\n[...memory file truncated...]"
    )
    assert results[1][1] == "outer note"


def test_nested_memory_files_none_between_root_and_touched_file(tmp_path):
    (tmp_path / "a" / "b").mkdir(parents=True)
    (tmp_path / "a" / "b" / "c.py").write_text("pass\n")
    assert memory.nested_memory_files(str(tmp_path), "MINNI.md", "a/b/c.py") == []


def test_nested_memory_files_root_or_outside_returns_empty(tmp_path):
    (tmp_path / "MINNI.md").write_text("# root\n")
    assert memory.nested_memory_files(str(tmp_path), "MINNI.md", ".") == []
    assert memory.nested_memory_files(str(tmp_path), "MINNI.md", "") == []
    assert memory.nested_memory_files(str(tmp_path), "MINNI.md", "../outside.py") == []


# --- agent.py: attaching nested MINNI.md to a tool result ---


def _tool_console():
    return Console(file=io.StringIO(), force_terminal=False, width=200)


def test_nested_memory_attached_to_tool_result_once_per_session(tmp_path):
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "MINNI.md").write_text("src note\n")
    (tmp_path / "src" / "x.py").write_text("pass\n")
    cfg = _cfg(tmp_path)
    loaded = set()

    first = agent_mod._execute_tool(
        _tool_console(), cfg, AutoApprove(), "read_file", {"path": "src/x.py"}, None, loaded
    )
    assert "PROJECT MEMORY (src/MINNI.md, loaded because you touched src/x.py" in first
    assert "src note" in first
    assert loaded == {"src/MINNI.md"}

    second = agent_mod._execute_tool(
        _tool_console(), cfg, AutoApprove(), "read_file", {"path": "src/x.py"}, None, loaded
    )
    assert "PROJECT MEMORY" not in second

    loaded.clear()  # what /clear does to state.loaded_nested_memory
    third = agent_mod._execute_tool(
        _tool_console(), cfg, AutoApprove(), "read_file", {"path": "src/x.py"}, None, loaded
    )
    assert "PROJECT MEMORY (src/MINNI.md" in third


def test_nested_memory_not_attached_on_tool_failure(tmp_path):
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "MINNI.md").write_text("src note\n")
    cfg = _cfg(tmp_path)
    loaded = set()

    result = agent_mod._execute_tool(
        _tool_console(),
        cfg,
        AutoApprove(),
        "read_file",
        {"path": "src/missing.py"},
        None,
        loaded,
    )

    assert result.startswith("Tool error:")
    assert "PROJECT MEMORY" not in result
    assert loaded == set()


def test_nested_memory_touching_the_root_itself_attaches_nothing(tmp_path):
    (tmp_path / "MINNI.md").write_text("# root\n")
    (tmp_path / "x.py").write_text("pass\n")
    cfg = _cfg(tmp_path)
    loaded = set()

    result = agent_mod._execute_tool(
        _tool_console(), cfg, AutoApprove(), "list_dir", {"path": "."}, None, loaded
    )

    assert "PROJECT MEMORY" not in result
    assert loaded == set()


def test_nested_memory_multi_edit_attaches_from_every_touched_file(tmp_path):
    (tmp_path / "a").mkdir()
    (tmp_path / "a" / "MINNI.md").write_text("a note")
    (tmp_path / "a" / "one.py").write_text("x = 1\n")
    (tmp_path / "b").mkdir()
    (tmp_path / "b" / "MINNI.md").write_text("b note")
    (tmp_path / "b" / "two.py").write_text("y = 2\n")
    cfg = _cfg(tmp_path)
    loaded = set()

    result = agent_mod._execute_tool(
        _tool_console(),
        cfg,
        AutoApprove(files=True),
        "multi_edit",
        {
            "edits": [
                {"path": "a/one.py", "old_text": "x = 1", "new_text": "x = 2"},
                {"path": "b/two.py", "old_text": "y = 2", "new_text": "y = 3"},
            ]
        },
        None,
        loaded,
    )

    assert "a/MINNI.md" in result and "a note" in result
    assert "b/MINNI.md" in result and "b note" in result
    assert {k for k in loaded if ":" not in k} == {"a/MINNI.md", "b/MINNI.md"}


# --- /clear resets the loaded-nested-memory set ---


def test_clear_resets_loaded_nested_memory(tmp_path):
    cfg = _cfg(tmp_path)
    state = _state(cfg)
    state.loaded_nested_memory.add("src/MINNI.md")

    handle_command("/clear", state)

    assert state.loaded_nested_memory == set()
