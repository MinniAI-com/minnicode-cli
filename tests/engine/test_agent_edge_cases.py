"""Agent edge cases: blank/odd input, huge input, list-shaped tool args, non-UTF-8 shell
output, git tools outside a repo, context-window overflow hint, /plan with multi-line task."""

import io
import json
import sys

from rich.console import Console

from minni_code.core.config import Config
from minni_code.engine import agent as agent_mod
from minni_code.engine import session_life
from minni_code.llm.client import BackendError
from minni_code.safety import AutoApprove
from minni_code.tools import git, shell


def _cfg(root) -> Config:
    return Config(provider="nvidia", model=None, root=str(root))


class _Recorder:
    def __init__(self, reply="ok"):
        self.prompts = []
        self.reply = reply

    def turn_stream(
        self, messages, tools=None, tool_choice="auto", provider=None, model=None, **kwargs
    ):
        self.prompts.append(messages[-1]["content"])
        yield (
            "done",
            {
                "message": {"role": "assistant", "content": self.reply, "tool_calls": None},
                "finish_reason": "stop",
                "usage": {"input_tokens": 1, "output_tokens": 1},
            },
        )


class _Reader:
    def __init__(self, lines):
        self.lines = list(lines)
        self.mode = "plain"

    def read(self, prompt=""):
        if not self.lines:
            raise EOFError
        return self.lines.pop(0)


def _run(monkeypatch, root, lines, client=None):
    client = client or _Recorder()
    monkeypatch.setattr(session_life, "DirectClient", lambda *a, **k: client)
    monkeypatch.setattr(session_life, "InputReader", lambda console, **kw: _Reader(lines))
    code = session_life.run_session(_cfg(root), save_sessions=False)
    return code, client


def test_blank_inputs_are_ignored_and_bare_bang_is_usage(monkeypatch, tmp_path, capsys):
    code, client = _run(monkeypatch, tmp_path, ["", "   ", "\t", "!", "! ", "/", "/hlep"])
    out = capsys.readouterr().out
    assert code == 0 and client.prompts == []
    assert "usage: !<command>" in out
    assert "Unknown command /" in out and "Unknown command /hlep" in out


def test_slash_inside_text_is_not_a_command(monkeypatch, tmp_path, capsys):
    _, client = _run(monkeypatch, tmp_path, ["help me with /plan syntax", " /help"])
    assert client.prompts == ["help me with /plan syntax"]
    # " /help" is stripped and handled locally: the short help
    assert "/help all for the full list" in capsys.readouterr().out


def test_huge_and_multiline_input_pass_through_intact(monkeypatch, tmp_path):
    big = "x" * 20_000
    multi = "line one\nline two\n  indented\ttab"
    _, client = _run(monkeypatch, tmp_path, [big, multi])
    assert client.prompts == [big, multi]


def test_plan_with_multiline_task(monkeypatch, tmp_path):
    client = _Recorder(reply="1. do it")
    _run(monkeypatch, tmp_path, ["/plan add tests\nfor everything", "/go"], client)
    assert client.prompts[0].endswith("Task: add tests\nfor everything")
    # /go puts the plan's numbered steps on the todo list and says so.
    assert client.prompts[1].startswith(session_life.GO_INSTRUCTION)
    assert client.prompts[1].endswith("[ ] do it")


def test_plan_without_numbered_steps_sends_the_plain_go(monkeypatch, tmp_path):
    client = _Recorder(reply="Read the file, then change it.")
    _run(monkeypatch, tmp_path, ["/plan tidy", "/go"], client)
    assert client.prompts[1] == session_life.GO_INSTRUCTION


def test_plan_todos_reads_numbered_steps_only():
    plan = "Plan:\n1. Read app.py\n2) **Fix** the parser\n- a bullet\n10. Run tests\n3.x no"
    assert [t["text"] for t in session_life.plan_todos(plan)] == [
        "Read app.py",
        "**Fix** the parser",
        "Run tests",
    ]
    assert all(t["status"] == "pending" for t in session_life.plan_todos(plan))


def test_list_shaped_tool_args_are_reported_not_crashed(tmp_path):
    class _ListArgs:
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
                                    "function": {"name": "read_file", "arguments": "[1, 2]"},
                                }
                            ],
                        },
                        "finish_reason": "tool_calls",
                        "usage": None,
                    },
                )
            else:
                yield (
                    "done",
                    {
                        "message": {
                            "role": "assistant",
                            "content": "recovered",
                            "tool_calls": None,
                        },
                        "finish_reason": "stop",
                        "usage": None,
                    },
                )

    messages = [{"role": "system", "content": "s"}]
    ok = agent_mod.run_turn(
        Console(file=io.StringIO(), force_terminal=False),
        _cfg(tmp_path),
        _ListArgs(),
        AutoApprove(),
        messages,
        {"input_tokens": 0, "output_tokens": 0},
        "go",
    )
    assert ok
    tool_msg = next(m for m in messages if m["role"] == "tool")
    assert tool_msg["content"].startswith("Invalid arguments for read_file")


def test_run_shell_survives_non_utf8_output(tmp_path):
    cmd = f'"{sys.executable}" -c "import sys; sys.stdout.buffer.write(b\'ok \\xff\\xfe bad\\n\')"'
    out = shell.run_shell(str(tmp_path), cmd)
    assert out.startswith("exit code: 0") and "ok" in out and "bad" in out


def test_git_tools_outside_a_repo_say_so(tmp_path):
    assert git.git_status(str(tmp_path)).startswith("(not a git repository")
    assert git.git_diff(str(tmp_path)).startswith("(git diff failed")


def test_context_overflow_error_gets_compact_hint(tmp_path, capsys):
    class _Overflow:
        def turn_stream(self, *a, **k):
            raise BackendError(
                "Backend error 503: nvidia provider error: This model's maximum context length "
                "is 131072 tokens. However, you requested 140000 tokens"
            )
            yield  # pragma: no cover

    messages = [{"role": "system", "content": "s"}]
    ok = agent_mod.run_turn(
        Console(force_terminal=False, width=200),
        _cfg(tmp_path),
        _Overflow(),
        AutoApprove(),
        messages,
        {"input_tokens": 0, "output_tokens": 0},
        "hi",
    )
    out = capsys.readouterr().out
    assert not ok and "/compact" in out
    assert messages == [{"role": "system", "content": "s"}]
    assert agent_mod.looks_like_context_overflow("prompt is too long")
    assert not agent_mod.looks_like_context_overflow("rate limited")


def test_json_mode_with_failed_turn_reports_ok_false(monkeypatch, tmp_path, capsys):
    class _Fail:
        def turn_stream(self, *a, **k):
            raise BackendError("down")
            yield  # pragma: no cover

    monkeypatch.setattr(session_life, "DirectClient", lambda *a, **k: _Fail())
    code = session_life.run_session(
        _cfg(tmp_path), one_shot="x", save_sessions=False, json_output=True
    )
    data = json.loads(capsys.readouterr().out)
    assert code == 1 and data["ok"] is False and data["result"] == ""


class _CtrlC(_Reader):
    """A line, or a Ctrl+C (the string "^C") at the prompt."""

    def read(self, prompt=""):
        line = super().read(prompt)
        if line == "^C":
            raise KeyboardInterrupt
        return line


def test_one_ctrl_c_at_the_prompt_clears_it_and_two_in_a_row_exit(monkeypatch, tmp_path, capsys):
    """One Ctrl+C with "/help" typed used to end the session (seen on macOS)."""
    client = _Recorder()
    monkeypatch.setattr(session_life, "DirectClient", lambda *a, **k: client)
    reader = _CtrlC(["^C", "still here", "^C", "^C", "never read"])
    monkeypatch.setattr(session_life, "InputReader", lambda console, **kw: reader)
    code = session_life.run_session(_cfg(tmp_path), save_sessions=False)
    assert code == 0 and client.prompts == ["still here"]
    assert reader.lines == ["never read"]  # the second Ctrl+C in a row left
    assert session_life.CTRL_C_HINT in capsys.readouterr().out


class _SlowCtrlC(_CtrlC):
    """Each Ctrl+C comes 100 s after the one before: the clock moves only at a Ctrl+C, so the
    test does not depend on how often a session start reads it (its file locks do)."""

    now = 100.0

    def read(self, prompt=""):
        if self.lines and self.lines[0] == "^C":
            _SlowCtrlC.now += 100.0
        return super().read(prompt)


def test_a_ctrl_c_long_after_the_last_only_clears_the_prompt(monkeypatch, tmp_path):
    monkeypatch.setattr(_SlowCtrlC, "now", 100.0)
    monkeypatch.setattr(agent_mod.time, "monotonic", lambda: _SlowCtrlC.now)
    client = _Recorder()
    monkeypatch.setattr(session_life, "DirectClient", lambda *a, **k: client)
    reader = _SlowCtrlC(["^C", "^C", "hi", "^C"])
    monkeypatch.setattr(session_life, "InputReader", lambda console, **kw: reader)
    session_life.run_session(_cfg(tmp_path), save_sessions=False)
    assert client.prompts == ["hi"]


def test_exit_after_a_turn_says_the_session_was_saved(monkeypatch, tmp_path, capsys):
    """/exit used to leave with no word of where the session went."""
    monkeypatch.setattr(session_life, "DirectClient", lambda *a, **k: _Recorder())
    monkeypatch.setattr(session_life, "InputReader", lambda console, **kw: _CtrlC(["hi", "/exit"]))
    assert session_life.run_session(_cfg(tmp_path)) == 0
    assert session_life.RESUME_NOTE in capsys.readouterr().out


def test_exit_says_nothing_of_a_save_when_sessions_are_not_saved(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(session_life, "DirectClient", lambda *a, **k: _Recorder())
    monkeypatch.setattr(session_life, "InputReader", lambda console, **kw: _CtrlC(["hi", "/exit"]))
    session_life.run_session(_cfg(tmp_path), save_sessions=False)
    assert session_life.RESUME_NOTE not in capsys.readouterr().out
