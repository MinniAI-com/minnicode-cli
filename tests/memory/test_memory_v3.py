"""Memory v3: always-on content, user + project layers, ENVIRONMENT tail, template, typed
/remember with enforcement, protected paths, reminders, compaction refresh, /reflect."""

import io
import json
import os
import time

import pytest
from rich.console import Console

from minni_code import memory
from minni_code.cli.commands import SessionState, enforce_rule, handle_command
from minni_code.core.config import Config
from minni_code.engine import agent as agent_mod
from minni_code.engine import compact_timing, session_life
from minni_code.safety import AutoApprove
from minni_code.tools import fs, git
from minni_code.tools.fs import ToolError
from tests.cases import each_case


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


@pytest.fixture(autouse=True)
def _clear_protected():
    fs.configure_protected([])
    yield
    fs.configure_protected([])


# --- always-on ---


def test_always_on_v3_has_the_new_rules_and_examples():
    always_on = memory._always_on_prompt()
    for phrase in (
        "MinniCode, the low-cost, open-model coding agent created by Minni AI",
        "never revert or reformat changes you did not make",
        "report the outcome first, then path:line changes",
        "Never claim to be Claude, ChatGPT",
        "named in ENVIRONMENT",
        "## Token discipline",
    ):
        assert phrase in always_on, phrase
    # The detail moved to OnDemandMemory files.
    editing = memory.loader.on_demand_text("editing.md")
    git_rules = memory.loader.on_demand_text("git.md")
    assert "No code comments unless asked" in editing and "The worktree may be dirty" in editing
    assert "No destructive git" in git_rules
    assert "—" not in always_on
    assert "root:" not in always_on  # live facts are the ENVIRONMENT turn's


def test_prompt_layers_in_order_with_environment_as_its_own_turn(repo):
    (repo / "MINNI.md").write_text("# P\n\n## Gotchas\n- tabs only\n")
    user_mem = repo / "user.md"
    user_mem.write_text("Prefer explicit names.\n")
    cfg = _cfg(repo, test_command="pytest -q", protected_paths=["legacy/**"])
    cfg.user_memory_path = str(user_mem)

    prompt = memory.load_system_prompt(cfg)

    i_always_on = prompt.index("You are MinniCode")
    i_user = prompt.index("USER MEMORY")
    i_proj = prompt.index("PROJECT MEMORY (MINNI.md")
    i_tests = prompt.index("TESTS\n")
    assert i_always_on < i_user < i_proj < i_tests
    assert "=== ENVIRONMENT" not in prompt
    tail = memory.environment_block(cfg)
    assert tail.startswith("=== ENVIRONMENT") and tail.endswith("=== END ENVIRONMENT ===")
    assert f"root: {repo}" in tail and "branch: main" in tail and "git: 2 changed" in tail
    assert "provider: nvidia" in tail and "date: " in tail
    assert "memory: MINNI.md present" in tail and "tests: pytest -q" in tail
    assert "protected: legacy/**" in tail
    system, shell = memory.os_and_shell()
    assert system and shell and f"os: {system}   shell: {shell}" in tail
    assert shell == ("cmd.exe" if os.name == "nt" else "/bin/sh")
    assert "Prefer explicit names." in prompt and "tabs only" in prompt


def test_system_prompt_is_cache_stable(tmp_path):
    cfg = _cfg(tmp_path)
    a = memory.load_system_prompt(cfg)
    b = memory.load_system_prompt(cfg)
    assert a == b == memory._always_on_prompt()


def test_environment_block_reflects_dirty_tree(repo):
    (repo / "hello.txt").write_text("changed\n")
    block = memory.environment_block(_cfg(repo), now=time.strptime("2026-08-28", "%Y-%m-%d"))
    assert "git: 1 changed" in block and "date: 2026-08-28" in block


# --- template + append_to_section ---


def test_template_sections_and_append(tmp_path):
    path = tmp_path / "MINNI.md"
    memory.append_to_section(str(path), "Proj", "Gotchas", "tests need PYTHONPATH")
    text = path.read_text(encoding="utf-8")
    assert text.startswith("# Proj\n")
    for s in memory.PROJECT_SECTIONS:
        assert f"## {s}" in text
    assert (
        "## Gotchas\nNon-obvious behaviour that has cost time before.\n- tests need PYTHONPATH\n"
        in text
    )

    memory.append_to_section(str(path), "Proj", "Gotchas", "second")
    memory.append_to_section(str(path), "Proj", "Notes", "a note")
    memory.append_to_section(str(path), "Proj", "Brand new", "x")
    text = path.read_text(encoding="utf-8")
    gotchas = text[text.index("## Gotchas") : text.index("## Active context")]
    assert "- tests need PYTHONPATH\n- second\n" in gotchas
    assert text.rstrip().endswith("## Brand new\n- x")
    assert "## Notes\n- a note" in text


# --- typed /remember with enforcement ---


def test_remember_kinds_land_in_sections_and_refresh_prompt(repo):
    cfg = _cfg(repo)
    state = _state(cfg)

    handle_command("/remember gotcha CRLF files in fixtures/", state)
    handle_command("/remember next wire the CLI flag", state)
    handle_command("/remember plain note here", state)
    handle_command("/remember rule prefer httpx over requests", state)

    text = (repo / "MINNI.md").read_text(encoding="utf-8")
    assert "## Gotchas" in text and "- CRLF files in fixtures/" in text
    assert "## Active context" in text and "- wire the CLI flag" in text
    # Plain text (no recognized kind) saves a memory instead of landing in
    # MINNI.md's Notes section.
    assert "- plain note here" not in text
    assert "## Conventions" in text and "- prefer httpx over requests" in text
    assert "CRLF files in fixtures/" in state.messages[0]["content"]
    assert "plain note here" in state.messages[0]["content"]
    assert "=== ENVIRONMENT" not in state.messages[0]["content"]


def test_remember_never_touch_becomes_protected_path(repo):
    cfg = _cfg(repo)
    state = _state(cfg)

    handle_command("/remember rule never touch legacy/", state)

    assert cfg.protected_paths == ["legacy/**"]
    data = json.loads((repo / ".minnicode.json").read_text(encoding="utf-8"))
    assert data["protected_paths"] == ["legacy/**"]
    assert fs.is_protected_path("legacy/old.py")
    (repo / "legacy").mkdir()
    (repo / "legacy" / "old.py").write_text("x\n")
    with pytest.raises(ToolError, match="protected path"):
        fs.edit_file(str(repo), "legacy/old.py", "x", "y")


def test_remember_always_run_becomes_auto_approved_and_test_command(repo):
    cfg = _cfg(repo)
    state = _state(cfg)

    handle_command("/remember always run python -m pytest -q after changes", state)

    assert "python -m pytest -q" in cfg.auto_approve_commands
    assert cfg.test_command == "python -m pytest -q"
    data = json.loads((repo / ".minnicode.json").read_text(encoding="utf-8"))
    assert data["test_command"] == "python -m pytest -q"


def test_enforce_rule_ignores_plain_notes(tmp_path):
    cfg = _cfg(tmp_path)
    assert enforce_rule(cfg, "the API is slow on Mondays") is None
    assert cfg.protected_paths == [] and cfg.auto_approve_commands == []


# --- protected paths in every write tool and in commits ---


def test_protected_paths_block_every_write_tool(repo):
    fs.configure_protected(["legacy/**", "config/prod.yaml"])
    (repo / "legacy").mkdir()
    (repo / "legacy" / "a.py").write_text("x\n")
    (repo / "config").mkdir()
    (repo / "config" / "prod.yaml").write_text("k: v\n")
    (repo / "ok.py").write_text("ok\n")
    r = str(repo)

    with pytest.raises(ToolError, match="protected"):
        fs.write_file(r, "legacy/new.py", "x")
    with pytest.raises(ToolError, match="protected"):
        fs.edit_file(r, "config/prod.yaml", "k: v", "k: w")
    with pytest.raises(ToolError, match="protected"):
        fs.delete_file(r, "legacy/a.py")
    with pytest.raises(ToolError, match="protected"):
        fs.move_file(r, "ok.py", "legacy/moved.py")
    with pytest.raises(ToolError, match="protected"):
        fs.multi_edit(r, [{"path": "legacy/a.py", "old_text": "x", "new_text": "y"}])
    assert fs.read_file(r, "legacy/a.py") == "x\n"  # reading is still fine
    assert fs.edit_file(r, "ok.py", "ok", "fine").startswith("Replaced")


def test_protected_paths_never_staged(repo):
    fs.configure_protected(["legacy/**"])
    (repo / "legacy").mkdir()
    (repo / "legacy" / "a.py").write_text("x\n")
    (repo / "app.py").write_text("print(1)\n")

    out = git.git_commit(str(repo), "add app")

    assert "Left out of the commit (secret or protected): legacy/a.py" in out
    with pytest.raises(ToolError, match="Refusing to stage"):
        git.git_commit(str(repo), "x", paths=["legacy/a.py"])


def test_protected_dot_folder_glob_matches():
    fs.configure_protected([".github/**", ".config/**", "legacy/**"])
    assert fs.is_protected_path(".github/workflows/ci.yml")
    assert fs.is_protected_path("./.github/x")
    assert fs.is_protected_path(".\\.github\\x")
    assert fs.is_protected_path(".config/app.toml")
    assert fs.is_protected_path("./legacy/a.py")
    assert not fs.is_protected_path("github/x")


def test_protected_glob_with_leading_dot_slash_matches():
    fs.configure_protected(["./.github/**", "./legacy/**"])
    assert fs.is_protected_path(".github/workflows/ci.yml")
    assert fs.is_protected_path("legacy/a.py")


def test_protected_path_with_double_dot_name_is_not_mangled():
    fs.configure_protected(["hidden/**", "..hidden/**"])
    assert fs.is_protected_path("..hidden/x")
    assert not fs.is_protected_path("..hidden2/x")
    fs.configure_protected(["hidden/**"])
    assert not fs.is_protected_path("..hidden/x")


def test_protected_dot_path_never_staged(repo):
    fs.configure_protected([".github/**"])
    (repo / ".github" / "workflows").mkdir(parents=True)
    (repo / ".github" / "workflows" / "ci.yml").write_text("on: push\n")
    (repo / "app.py").write_text("print(1)\n")

    out = git.git_commit(str(repo), "add app")

    assert "Left out of the commit (secret or protected): .github/workflows/ci.yml" in out
    with pytest.raises(ToolError, match="Refusing to stage"):
        git.git_commit(str(repo), "x", paths=[".github/workflows/ci.yml"])
    with pytest.raises(ToolError, match="protected"):
        fs.write_file(str(repo), ".github/workflows/new.yml", "x")


# --- reminders ---


class _ToolLoopClient:
    """Asks for list_dir N times, then stops."""

    def __init__(self, n):
        self.n = n
        self.calls = 0

    def turn_stream(
        self, messages, tools=None, tool_choice="auto", provider=None, model=None, **kwargs
    ):
        self.calls += 1
        if self.calls <= self.n:
            yield (
                "done",
                {
                    "message": {
                        "role": "assistant",
                        "content": None,
                        "tool_calls": [
                            {
                                "id": f"c{self.calls}",
                                "type": "function",
                                # varied per call so the repeated-call check never fires here
                                "function": {
                                    "name": "list_dir",
                                    "arguments": f'{{"path": "d{self.calls}"}}',
                                },
                            }
                        ],
                    },
                    "finish_reason": "tool_calls",
                    "usage": {"input_tokens": 10, "output_tokens": 1},
                },
            )
        else:
            yield (
                "done",
                {
                    "message": {"role": "assistant", "content": "done", "tool_calls": None},
                    "finish_reason": "stop",
                    "usage": {"input_tokens": 10, "output_tokens": 1},
                },
            )


def _case_reminders_injected(tmp_path, monkeypatch, test_command, reminder):
    # A message that changed files: a read-only one gets no reminder.
    monkeypatch.setattr(agent_mod, "_changed_files_this_turn", lambda stats: True)
    cfg = _cfg(tmp_path, reminder_every=3, test_command=test_command)
    # The listed folders exist: a round where every call fails now counts toward the
    # failure streak (nudges.FAILURE_STOP_AFTER), which is not what this test is about.
    for i in range(1, 12):
        (tmp_path / f"d{i}").mkdir()
    messages = [{"role": "system", "content": "s"}]
    # The project facts nudge (project_facts.py) is its own test: said already this session.
    stats = {"facts_nudged": True}
    ok = agent_mod.run_turn(
        Console(file=io.StringIO(), force_terminal=False),
        cfg,
        _ToolLoopClient(7),
        AutoApprove(),
        messages,
        {"input_tokens": 0, "output_tokens": 0},
        "go",
        None,
        stats,
    )
    assert ok
    # Every pair stays where it was (after tool turns 3 and 6): deleting an earlier one
    # ended the provider's cached prefix there.
    reminders = [
        m for m in messages if m["role"] == "user" and m["content"] in memory.loader.ALL_REMINDERS
    ]
    assert [m["content"] for m in reminders] == [reminder, reminder]
    i = messages.index(reminders[0])
    assert messages[i + 1]["role"] == "assistant" and messages[i + 1]["content"] == "Noted."
    assert stats["tool_turns"] == 8


def test_reminders_injected_every_n_tool_turns(tmp_path, monkeypatch):
    each_case(
        _case_reminders_injected,
        "test_command, reminder",
        [
            (None, memory.loader.REMINDERS_NO_TESTS),  # no run_tests tool to name
            ("pytest -q", memory.loader.REMINDERS),
        ],
        autouse=("_clear_protected",),
        tmp_path=tmp_path,
        monkeypatch=monkeypatch,
    )


def test_reminders_disabled_with_zero(tmp_path, monkeypatch):
    # The same turn as above, which sends them: files changed, and folders that exist.
    monkeypatch.setattr(agent_mod, "_changed_files_this_turn", lambda stats: True)
    for i in range(1, 6):
        (tmp_path / f"d{i}").mkdir()
    cfg = _cfg(tmp_path, reminder_every=0)
    messages = [{"role": "system", "content": "s"}]
    agent_mod.run_turn(
        Console(file=io.StringIO(), force_terminal=False),
        cfg,
        _ToolLoopClient(5),
        AutoApprove(),
        messages,
        {"input_tokens": 0, "output_tokens": 0},
        "go",
        None,
        {"facts_nudged": True},
    )
    assert not any(
        m["content"] in memory.loader.ALL_REMINDERS for m in messages if m["role"] == "user"
    )


# --- compaction refresh ---


class _SummaryClient:
    def turn(self, messages, tools=None, provider=None, model=None):
        return {"message": {"content": "summary"}, "usage": {"input_tokens": 1, "output_tokens": 1}}


def test_compaction_reinjects_fresh_system_prompt(repo):
    cfg = _cfg(repo, compact_at_tokens=100)
    messages = [{"role": "system", "content": "STALE"}]
    for i in range(6):
        messages.append({"role": "user", "content": f"q{i}"})
        messages.append({"role": "assistant", "content": f"a{i}", "tool_calls": None})
    state = _state(cfg, messages=messages, client=_SummaryClient())
    state.stats["context_tokens"] = 500

    compact_timing._maybe_compact(state)

    assert state.messages[0]["content"].startswith("You are MinniCode")
    # The summary swallowed no ENVIRONMENT turn here (the history had none), so
    # compaction puts one right after the system prompt.
    assert memory.is_environment_turn(state.messages[1])
    assert len(state.messages) - agent_mod.head_length(state.messages) < 12


def test_compaction_instruction_is_checkpoint_shaped():
    from minni_code.engine.compaction import _SUMMARY_INSTRUCTION as s

    for phrase in ("decisions", "files touched", "user preferences", "next steps", "unresolved"):
        assert phrase in s, phrase


# --- /reflect ---


def test_reflect_saves_a_note_when_offered(repo, monkeypatch):
    monkeypatch.setattr(session_life, "confirm_action", lambda *a, **k: True)
    cfg = _cfg(repo)
    msgs = [
        {"role": "system", "content": "s"},
        {"role": "user", "content": "did work"},
        {"role": "assistant", "content": "NOTE: tests need PYTHONPATH=src", "tool_calls": None},
    ]
    state = _state(cfg, messages=msgs)
    session_life._apply_reflection(state)
    text = (repo / "MINNI.md").read_text(encoding="utf-8")
    assert "- tests need PYTHONPATH=src" in text
    assert "PYTHONPATH=src" in state.messages[0]["content"]

    state.messages.append({"role": "assistant", "content": "NONE", "tool_calls": None})
    session_life._apply_reflection(state)
    assert (repo / "MINNI.md").read_text(encoding="utf-8").count("- ") == 1 + 3  # template bullets


def test_init_instruction_names_the_template_sections():
    text = session_life.INIT_INSTRUCTION
    for s in memory.PROJECT_SECTIONS:
        assert f"## {s}" in text, s
    assert "file_outline" in text and "Under 80 lines" in text


def test_two_appends_at_once_keep_both_lines(tmp_path, monkeypatch):
    """/remember read, changed and wrote the file with no lock, so a second
    MinniCode appending at the same moment lost a line."""
    import threading

    from minni_code.memory import project as project_mod

    path = tmp_path / "MINNI.md"
    memory.append_to_section(str(path), "Proj", "Gotchas", "zero")
    reading, b_done = threading.Event(), threading.Event()
    real_write = project_mod.atomic.write_text
    first = threading.get_ident()

    def slow_write(target, text, *args, **kwargs):
        if threading.get_ident() == first and not reading.is_set():
            reading.set()
            b_done.wait(1)  # B appends now, unless the lock holds it until A is done
        return real_write(target, text, *args, **kwargs)

    monkeypatch.setattr(project_mod.atomic, "write_text", slow_write)

    def append_b():
        reading.wait(5)
        memory.append_to_section(str(path), "Proj", "Gotchas", "bee")
        b_done.set()

    other = threading.Thread(target=append_b)
    other.start()
    memory.append_to_section(str(path), "Proj", "Gotchas", "ay")
    other.join(5)
    text = path.read_text(encoding="utf-8")
    assert "- ay\n" in text and "- bee\n" in text and "- zero\n" in text
    assert not list(tmp_path.glob("*.lock"))  # never beside the memory file
