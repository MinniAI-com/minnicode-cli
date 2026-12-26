"""What a capability walk found: every command, tool, skill, MCP server, image, branch task and
resume, run live."""

import os
from pathlib import Path
from types import SimpleNamespace

from rich.console import Console

from minni_code.cli import commands, event_fields
from minni_code.engine import agent, capture_fields, session_life, sessions, transcript
from minni_code.memory import loader
from minni_code.safety import AutoApprove

TAG = "<reasoning_effort>3</reasoning_effort>"


# --- a control tag at the end of a real answer was shown to the user


CALL = '<tool_call>{"name":"search_files","arguments":{}}</tool_call>'


def test_a_risky_call_with_a_missing_argument_is_answered_without_asking(tmp_path, monkeypatch):
    asked = []
    monkeypatch.setattr(agent, "confirm_action", lambda *a, **k: asked.append(a) or True)
    console = Console(record=True, width=80)
    cfg = SimpleNamespace(root=str(tmp_path))
    out = agent._execute_tool(console, cfg, AutoApprove(), "git_commit", {})
    assert out.startswith("Invalid arguments for git_commit")
    assert asked == []


# --- one approved edit left two undo steps for one file


def test_multi_edit_snapshots_each_file_once():
    args = {
        "edits": [
            {"path": "tests/test_shop.py", "old_text": "a", "new_text": "b"},
            {"path": "shop.py", "old_text": "c", "new_text": "d"},
            {"path": "tests/test_shop.py", "old_text": "e", "new_text": "f"},
        ]
    }
    assert agent._snapshot_paths("multi_edit", args) == ["tests/test_shop.py", "shop.py"]


# --- /test said "add a test command" when the project had one waiting for /trust


def test_no_test_command_names_trust_when_one_is_waiting():
    waiting = SimpleNamespace(test_command=None, untrusted_project_keys=["test_command"])
    assert "/trust" in commands._no_test_command(waiting)
    nothing = SimpleNamespace(test_command=None, untrusted_project_keys=[])
    assert commands._no_test_command(nothing) == commands.NO_TEST_COMMAND


# --- a saved session's title


def test_the_title_is_never_minnicodes_own_instruction():
    init = session_life.INIT_INSTRUCTION.format(memory_file="MINNI.md")
    assert transcript.user_title(init) == ""
    assert transcript.user_title(session_life.GO_INSTRUCTION) == ""
    assert transcript.user_title(session_life.REVIEW_INSTRUCTION + "git status:\n") == ""
    assert transcript.user_title(session_life.PLAN_INSTRUCTION + "add an average function") == (
        "add an average function"
    )


def test_a_session_keeps_its_first_title_through_compaction(tmp_path, monkeypatch):
    monkeypatch.setattr(sessions, "_TITLES", {})
    cfg = SimpleNamespace(root=str(tmp_path), provider="claude", model="haiku")
    sid = "20261110-100000-aaaa1111"
    first = [{"role": "user", "content": "fix the login bug"}]
    sessions.save(sid, cfg, first, {}, tmp_path)
    # /compact dropped the first message; /init's instruction is now the oldest user turn.
    later = [
        {"role": "user", "content": session_life.INIT_INSTRUCTION.format(memory_file="MINNI.md")}
    ]
    sessions.save(sid, cfg, later, {}, tmp_path)
    assert sessions.load(sid, tmp_path)["title"] == "fix the login bug"
    # A new process resuming it reads the title back from the file.
    monkeypatch.setattr(sessions, "_TITLES", {})
    sessions.save(sid, cfg, later, {}, tmp_path)
    assert sessions.load(sid, tmp_path)["title"] == "fix the login bug"


# --- a closed "New task on a branch" session could not be found again


def test_a_branch_task_is_the_developers_and_an_agents_folder_is_not():
    # In this OS's own spelling: a session's root is a path of the computer it ran on.
    shop = Path(os.sep, "MinniCode", "shop")
    base = shop / ".minnicode" / "worktrees"
    run = capture_fields.RUN_KEY
    assert not sessions.is_agents({"root": str(base / "add-median")})
    assert not sessions.is_agents({"root": str(base / "add-median"), run: capture_fields.CHAT})
    assert sessions.is_agents({"root": str(base / "plan-531126-api"), run: capture_fields.CHILD})
    assert sessions.is_agents({"root": str(base / "r_ab12cd34")})
    assert not sessions.is_agents({"root": str(shop), run: capture_fields.CHILD})


# --- a resumed session showed memory fence lines in the Terminal tab


def test_a_shown_result_leaves_out_the_memory_delivered_with_it():
    saved = (
        "started in the background (pid 17992)"
        f"\n\n{loader.MEMORY_FENCE}running.md ===\n# Running and opening\n- a rule\n"
        f"{loader.MEMORY_END}"
    )
    fields = event_fields.tool_result_fields(
        "run_shell", {"command": "python -m http.server"}, saved, ""
    )
    assert "MINNICODE MEMORY" not in fields["summary"] + fields["body"]
    assert fields["summary"].startswith("started in the background")
