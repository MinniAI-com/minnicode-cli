"""v2: input reader, shell escape, /init + /review prompts, --json, secret-safe commits,
move/delete/todo tools, changed-files line, context tokens."""

import io
import json
import subprocess

import pytest
from rich.console import Console

from minni_code.cli.commands import SessionState, handle_command
from minni_code.cli.input import SLASH_COMMANDS, InputReader
from minni_code.core.config import Config
from minni_code.engine import agent as agent_mod
from minni_code.engine.history import FileHistory
from minni_code.safety import AutoApprove
from minni_code.tools import DANGER_CLASS, EXECUTORS, PREVIEWS, TOOL_SCHEMAS, fs, git, todo
from minni_code.tools.fs import ToolError


def _console():
    buf = io.StringIO()
    return Console(file=buf, force_terminal=False, width=200), buf


def _cfg(root, **kw) -> Config:
    base = dict(provider="nvidia", model=None, root=str(root))
    base.update(kw)
    return Config(**base)


def _state(root, client=None):
    console, buf = _console()
    return (
        SessionState(
            console=console,
            cfg=_cfg(root),
            client=client,
            auto=AutoApprove(),
            messages=[{"role": "system", "content": "s"}],
            session_usage={"input_tokens": 0, "output_tokens": 0},
        ),
        buf,
    )


# --- input reader ---


def test_input_reader_plain_fallback_and_backslash_continuation():
    console, _ = _console()
    lines = iter(["first \\", "second \\", "third"])
    console.input = lambda *a, **k: next(lines)
    reader = InputReader(console, force_plain=True)

    assert reader.mode == "plain"
    assert reader.read("you> ") == "first \nsecond \nthird"


def test_slash_command_list_matches_help_and_dispatcher():
    for cmd in SLASH_COMMANDS:
        assert cmd.startswith("/")
    assert {"/plan", "/go", "/init", "/review", "/undo", "/models"} <= set(SLASH_COMMANDS)


# --- shell escape, /init, /review, /memory ---


class _RecordingClient:
    def __init__(self):
        self.prompts = []

    def turn_stream(
        self, messages, tools=None, tool_choice="auto", provider=None, model=None, **kwargs
    ):
        self.prompts.append(messages[-1]["content"])
        yield (
            "done",
            {
                "message": {"role": "assistant", "content": "done", "tool_calls": None},
                "finish_reason": "stop",
                "usage": {"input_tokens": 1234, "output_tokens": 1},
            },
        )


class _ScriptedReader:
    def __init__(self, lines):
        self.lines = list(lines)
        self.mode = "plain"

    def read(self, prompt=""):
        if not self.lines:
            raise EOFError
        return self.lines.pop(0)


def _run_scripted(monkeypatch, tmp_path, lines, client=None):
    client = client or _RecordingClient()
    monkeypatch.setattr(agent_mod, "DirectClient", lambda *a, **k: client)
    monkeypatch.setattr(agent_mod, "InputReader", lambda console, **kw: _ScriptedReader(lines))
    code = agent_mod.run_session(_cfg(tmp_path), save_sessions=False)
    return code, client


def test_shell_escape_runs_without_model_and_feeds_context(monkeypatch, tmp_path, capsys):
    code, client = _run_scripted(
        monkeypatch, tmp_path, ["!python -c \"print('hi from shell')\"", "what did that print?"]
    )

    out = capsys.readouterr().out
    assert code == 0
    assert "hi from shell" in out
    assert client.prompts == ["what did that print?"]


def test_init_and_review_send_canned_prompts(monkeypatch, repo):
    (repo / "hello.txt").write_text("changed\n")
    code, client = _run_scripted(monkeypatch, repo, ["/init", "/review"])

    assert code == 0
    assert client.prompts[0].startswith("Set up the project memory file.")
    assert "MINNI.md" in client.prompts[0]
    assert client.prompts[1].startswith(agent_mod.REVIEW_INSTRUCTION)
    assert "+changed" in client.prompts[1]


def test_review_with_clean_tree_does_not_call_model(monkeypatch, repo, capsys):
    code, client = _run_scripted(monkeypatch, repo, ["/review"])
    assert code == 0 and client.prompts == []
    assert "nothing to review" in capsys.readouterr().out


def test_context_tokens_are_on_the_status_line_not_after_each_reply(monkeypatch, tmp_path, capsys):
    # A footer after every reply repeated the status line.
    _run_scripted(monkeypatch, tmp_path, ["hello"])
    assert "context ~" not in capsys.readouterr().out
    label = agent_mod._usage_label({"input_tokens": 1500, "output_tokens": 20})
    assert label == "Tokens Used: 1.5k in / 20 out"  # no context part
    assert agent_mod._usage_label({"input_tokens": 0, "output_tokens": 0}) == ""  # nothing ran


def test_memory_command(tmp_path):
    state, buf = _state(tmp_path)
    handle_command("/memory", state)
    assert "No MINNI.md" in buf.getvalue()
    (tmp_path / "MINNI.md").write_text("remember this\n")
    handle_command("/memory", state)
    assert "remember this" in buf.getvalue()


# --- --json one-shot ---


def test_json_one_shot_prints_only_json(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(agent_mod, "DirectClient", lambda *a, **k: _RecordingClient())

    code = agent_mod.run_session(
        _cfg(tmp_path), one_shot="hi", save_sessions=False, json_output=True
    )

    out = capsys.readouterr().out
    data = json.loads(out)
    assert code == 0
    assert data["ok"] is True and data["result"] == "done"
    assert data["usage"] == {"input_tokens": 1234, "output_tokens": 1, "cached_input_tokens": 0}
    assert data["changed_files"] == [] and data["session_id"] is None
    assert data["provider"] == "nvidia" and data["model"] is None
    assert data["calls"] == 1 and data["tool_calls"] == 0 and data["context_tokens"] == 1234


def test_json_output_counts_tool_calls_and_turns(monkeypatch, tmp_path, capsys):
    (tmp_path / "f.py").write_text("x = 1\n")

    class _EditClient:
        def __init__(self):
            self.n = 0

        def turn_stream(
            self, messages, tools=None, tool_choice="auto", provider=None, model=None, **kwargs
        ):
            self.n += 1
            if self.n == 1:
                yield (
                    "done",
                    {
                        "message": {
                            "role": "assistant",
                            "content": None,
                            "tool_calls": [
                                {
                                    "id": "c1",
                                    "type": "function",
                                    "function": {
                                        "name": "edit_file",
                                        "arguments": json.dumps(
                                            {
                                                "path": "f.py",
                                                "old_text": "x = 1",
                                                "new_text": "x = 2",
                                            }
                                        ),
                                    },
                                }
                            ],
                        },
                        "finish_reason": "tool_calls",
                        "usage": {"input_tokens": 5, "output_tokens": 5},
                    },
                )
            else:
                yield (
                    "done",
                    {
                        "message": {"role": "assistant", "content": "done", "tool_calls": None},
                        "finish_reason": "stop",
                        "usage": {"input_tokens": 50, "output_tokens": 1},
                    },
                )

    monkeypatch.setattr(agent_mod, "DirectClient", lambda *a, **k: _EditClient())

    code = agent_mod.run_session(
        _cfg(tmp_path, auto_approve_edits=True),
        one_shot="edit it",
        save_sessions=False,
        json_output=True,
    )
    data = json.loads(capsys.readouterr().out)
    assert code == 0
    assert data["calls"] == 2  # two backend round trips: the tool call, then the final reply
    assert data["tool_calls"] == 1
    assert data["context_tokens"] == 50


# --- tools: move / delete / todos ---


def test_move_and_delete_with_undo(tmp_path):
    (tmp_path / "a.txt").write_text("A\n")
    console, _ = _console()
    history = FileHistory()

    agent_mod._execute_tool(
        console,
        _cfg(tmp_path),
        AutoApprove(files=True),
        "move_file",
        {"path": "a.txt", "new_path": "sub/b.txt"},
        history,
    )
    assert not (tmp_path / "a.txt").exists()
    assert (tmp_path / "sub" / "b.txt").read_text() == "A\n"
    assert len(history) == 2
    history.undo(str(tmp_path))  # restores a.txt
    history.undo(str(tmp_path))  # removes sub/b.txt
    assert (tmp_path / "a.txt").read_text() == "A\n"
    assert not (tmp_path / "sub" / "b.txt").exists()

    console2, buf = _console()
    console2.input = lambda *a, **k: "y"
    agent_mod._execute_tool(
        console2, _cfg(tmp_path), AutoApprove(), "delete_file", {"path": "a.txt"}, history
    )
    assert not (tmp_path / "a.txt").exists()
    assert "Delete a.txt" in buf.getvalue()  # preview shown before the prompt
    history.undo(str(tmp_path))
    assert (tmp_path / "a.txt").read_text() == "A\n"


def test_move_refuses_overwrite_and_delete_refuses_secrets(tmp_path):
    (tmp_path / "a.txt").write_text("A")
    (tmp_path / "b.txt").write_text("B")
    (tmp_path / ".env").write_text("X=1")
    with pytest.raises(ToolError, match="already exists"):
        fs.move_file(str(tmp_path), "a.txt", "b.txt")
    assert "REFUSED" in fs.preview_move_file(str(tmp_path), "a.txt", "b.txt")
    with pytest.raises(ToolError, match="secrets file"):
        fs.delete_file(str(tmp_path), ".env")


def test_todos_tool_and_status(tmp_path):
    todo.clear_todos()
    out = todo.update_todos(
        str(tmp_path),
        [{"text": "read code", "status": "done"}, {"text": "write tests", "status": "in_progress"}],
    )
    assert "1/2 done" in out and "[x] read code" in out and "[>] write tests" in out
    with pytest.raises(ToolError, match="status"):
        todo.update_todos(str(tmp_path), [{"text": "x", "status": "later"}])

    state, buf = _state(tmp_path)
    handle_command("/status", state)
    assert "[>] write tests" in buf.getvalue()
    handle_command("/clear", state)
    assert todo.current_todos() == []


def test_new_tools_registered():
    names = {t["function"]["name"] for t in TOOL_SCHEMAS}
    assert {"update_todos", "delete_file", "move_file"} <= names
    assert DANGER_CLASS["update_todos"] == "safe"
    assert DANGER_CLASS["delete_file"] == "risky" and DANGER_CLASS["move_file"] == "risky"
    assert all(n in EXECUTORS for n in ("update_todos", "delete_file", "move_file"))
    assert all(n in PREVIEWS for n in ("delete_file", "move_file"))


# --- changed-files line ---


def test_changed_files_line_after_turn(tmp_path, capsys):
    (tmp_path / "f.py").write_text("x = 1\n")

    class _EditClient:
        def __init__(self):
            self.n = 0

        def turn_stream(
            self, messages, tools=None, tool_choice="auto", provider=None, model=None, **kwargs
        ):
            self.n += 1
            if self.n == 1:
                yield (
                    "done",
                    {
                        "message": {
                            "role": "assistant",
                            "content": None,
                            "tool_calls": [
                                {
                                    "id": "c1",
                                    "type": "function",
                                    "function": {
                                        "name": "edit_file",
                                        "arguments": json.dumps(
                                            {
                                                "path": "f.py",
                                                "old_text": "x = 1",
                                                "new_text": "x = 2",
                                            }
                                        ),
                                    },
                                }
                            ],
                        },
                        "finish_reason": "tool_calls",
                        "usage": {"input_tokens": 5, "output_tokens": 5},
                    },
                )
            else:
                yield (
                    "done",
                    {
                        "message": {"role": "assistant", "content": "edited", "tool_calls": None},
                        "finish_reason": "stop",
                        "usage": {"input_tokens": 50, "output_tokens": 1},
                    },
                )

    console = Console(force_terminal=False, width=200)
    history = FileHistory()
    ok = agent_mod.run_turn(
        console,
        _cfg(tmp_path),
        _EditClient(),
        AutoApprove(files=True),
        [{"role": "system", "content": "s"}],
        {"input_tokens": 0, "output_tokens": 0},
        "edit it",
        history,
        {},
    )
    out = capsys.readouterr().out
    assert ok and "Update(f.py)" in out
    # No footer after the reply: the edit is in the transcript above.
    assert "changed f.py" not in out and "context ~" not in out


# --- secret-safe git commit ---


def _git(cwd, *args):
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=False)


def test_git_commit_never_stages_secret_files(repo):
    (repo / ".env").write_text("TOKEN=abc\n")
    (repo / "app.py").write_text("print(1)\n")

    preview = git.preview_git_commit(str(repo), "add app")
    assert "Left out (secret or protected): .env" in preview

    out = git.git_commit(str(repo), "add app")

    assert "Left out of the commit (secret or protected): .env" in out
    committed = _git(repo, "show", "--name-only", "--format=", "HEAD").stdout.split()
    assert "app.py" in committed and ".env" not in committed
    assert ".env" in _git(repo, "status", "--porcelain").stdout  # still untracked, not deleted


def test_git_commit_refuses_explicit_secret_path(repo):
    (repo / "id_rsa").write_text("key\n")
    with pytest.raises(ToolError, match="Refusing to stage"):
        git.git_commit(str(repo), "oops", paths=["id_rsa"])
