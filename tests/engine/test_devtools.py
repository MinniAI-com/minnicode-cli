"""file_outline, numbered read_file, run_tests (pytest-aware), config fields, context-size
compaction, /remember."""

import io
import json
import sys
from types import SimpleNamespace

import pytest
from rich.console import Console

from minni_code.cli.commands import SessionState, handle_command
from minni_code.core import config as config_module
from minni_code.core.config import Config
from minni_code.engine import agent as agent_mod
from minni_code.engine import compaction
from minni_code.safety import AutoApprove
from minni_code.tools import DANGER_CLASS, EXECUTORS, TOOL_SCHEMAS, fs, testing
from minni_code.tools.fs import ToolError


def _cfg(root, **kw) -> Config:
    base = dict(provider="nvidia", model=None, root=str(root))
    base.update(kw)
    return Config(**base)


# --- outline + numbered read ---


def test_file_outline_python_uses_ast(tmp_path):
    (tmp_path / "m.py").write_text(
        "import os\n\nclass Thing:\n    def go(self, x):\n        pass\n\n\n"
        "async def fetch(url):\n    pass\n"
    )
    out = fs.file_outline(str(tmp_path), "m.py")
    assert out.startswith("m.py (9 lines)")
    assert "    3| class Thing" in out
    assert "    4| def go(self, x)" in out
    assert "    8| def fetch(url)" in out


def test_file_outline_other_languages_and_empty(tmp_path):
    (tmp_path / "a.js").write_text("export function hello() {}\nconst x = 1;\nclass Foo {}\n")
    out = fs.file_outline(str(tmp_path), "a.js")
    assert "function hello" in out and "class Foo" in out and "const x" in out
    (tmp_path / "empty.txt").write_text("just text\n")
    assert "no functions or classes" in fs.file_outline(str(tmp_path), "empty.txt")
    (tmp_path / "bad.py").write_text("def broken(:\n")
    assert "not parseable" in fs.file_outline(str(tmp_path), "bad.py")


def test_read_file_numbered_respects_ranges(tmp_path):
    (tmp_path / "f.txt").write_text("a\nb\nc\nd\n")
    assert fs.read_file(str(tmp_path), "f.txt", numbered=True).startswith("    1| a\n    2| b")
    out = fs.read_file(str(tmp_path), "f.txt", start_line=3, end_line=4, numbered=True)
    assert out == "    3| c\n    4| d\n"
    assert fs.read_file(str(tmp_path), "f.txt") == "a\nb\nc\nd\n"  # default unchanged


def test_new_tools_registered_safe():
    names = {t["function"]["name"] for t in TOOL_SCHEMAS}
    assert {"file_outline", "run_tests"} <= names
    assert DANGER_CLASS["file_outline"] == "safe" and DANGER_CLASS["run_tests"] == "safe"
    assert "file_outline" in EXECUTORS and "run_tests" in EXECUTORS
    read_schema = next(t for t in TOOL_SCHEMAS if t["function"]["name"] == "read_file")
    assert "numbered" in read_schema["function"]["parameters"]["properties"]


# --- run_tests ---


def test_run_tests_requires_configuration(tmp_path):
    testing.configure(None)
    with pytest.raises(ToolError, match="No test command configured"):
        testing.run_tests(str(tmp_path))
    testing.configure("python -m pytest -q")
    with pytest.raises(ToolError, match="not the configured test command"):
        testing.run_tests(str(tmp_path), command="rm -rf .")


def test_run_tests_parses_pytest_failures(tmp_path):
    (tmp_path / "test_x.py").write_text(
        "def test_ok():\n    assert 1 == 1\n\n\ndef test_bad():\n    assert 1 + 1 == 3, 'math'\n"
    )
    testing.configure(f'"{sys.executable}" -m pytest -v -p no:cacheprovider')

    out = testing.run_tests(str(tmp_path))

    assert out.startswith("exit code: 1")
    assert "1 failed, 1 passed" in out
    assert "FAILED test_x.py::test_bad" in out
    assert "E       assert" in out
    assert "test_ok" not in out  # passes are not listed


def test_run_tests_allows_listed_alternative_command(tmp_path):
    (tmp_path / "test_y.py").write_text("def test_fine():\n    assert True\n")
    base = f'"{sys.executable}" -m pytest'
    testing.configure(f"{base} -q", allowed_commands=[base])

    out = testing.run_tests(str(tmp_path), command=f"{base} -q test_y.py -x")

    assert out.startswith("exit code: 0") and "1 passed" in out


def test_summarize_output_non_pytest_falls_back_to_tail():
    out = testing.summarize_output("\n".join(f"line {i}" for i in range(50)), 2)
    assert out.startswith("exit code: 2") and "line 49" in out and "line 10" not in out


# --- config fields ---


def test_config_reads_auto_approve_commands_and_compact_threshold(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    for var in ("MINNI_BACKEND_URL", "MINNI_API_KEY", "MINNI_PROVIDER", "MINNI_MODEL"):
        monkeypatch.delenv(var, raising=False)
    (tmp_path / ".minnicode.json").write_text(
        json.dumps(
            {"auto_approve_commands": ["python -m pytest", " ", 7], "compact_at_tokens": 1234}
        )
    )
    config_module.trust_project(str(tmp_path), tmp_path / "none.json")
    args = SimpleNamespace(backend_url=None, api_key=None, provider=None, model=None)
    cfg = config_module.load_config(args, user_config_path=tmp_path / "none.json")
    assert cfg.auto_approve_commands == ["python -m pytest", "7"]
    assert cfg.compact_at_tokens == 1234
    assert Config(provider="p", model=None, root=".").compact_at_tokens == 600_000


# --- context-size compaction ---


class _SummaryClient:
    def __init__(self):
        self.calls = 0

    def turn(self, messages, tools=None, provider=None, model=None):
        self.calls += 1
        return {"message": {"content": "summary"}, "usage": {"input_tokens": 3, "output_tokens": 1}}


def test_compacts_by_measured_context_size(tmp_path):
    console = Console(file=io.StringIO(), force_terminal=False)
    messages = [{"role": "system", "content": "s"}]
    for i in range(4):
        messages.append({"role": "user", "content": f"q{i}"})
        messages.append({"role": "assistant", "content": f"a{i}", "tool_calls": None})
    client = _SummaryClient()
    state = SessionState(
        console=console,
        cfg=_cfg(tmp_path, compact_at_tokens=5000),
        client=client,
        auto=AutoApprove(),
        messages=messages,
        session_usage={"input_tokens": 0, "output_tokens": 0},
    )
    state.stats["context_tokens"] = 4000
    agent_mod._maybe_compact(state)
    assert client.calls == 0 and len(state.messages) == 9  # below threshold, below 40 messages

    state.stats["context_tokens"] = 6000
    agent_mod._maybe_compact(state)
    assert client.calls == 1
    head = compaction.head_length(state.messages)  # system + the ENVIRONMENT turn
    assert head == 3  # the ENVIRONMENT turn is put back
    assert len(state.messages) - head < 8 and state.messages[head]["content"].startswith("[")
    assert "compacted conversation" in console.file.getvalue()
    assert state.stats["context_tokens"] == 0


# --- /remember ---


def test_remember_appends_and_refreshes_prompt(tmp_path):
    console = Console(file=io.StringIO(), force_terminal=False)
    state = SessionState(
        console=console,
        cfg=_cfg(tmp_path),
        client=None,
        auto=AutoApprove(),
        messages=[{"role": "system", "content": "old"}],
        session_usage={"input_tokens": 0, "output_tokens": 0},
    )
    # Plain text (no recognized kind) now saves a memory instead of
    # appending to MINNI.md's Notes section.
    handle_command("/remember tests live in tests/, run with pytest -q", state)
    assert not (tmp_path / "MINNI.md").exists()
    assert "tests live in tests/" in state.messages[0]["content"]

    # The text can still carry an enforceable shape even though it is
    # saved as a memory, not appended to MINNI.md.
    handle_command("/remember never touch legacy/", state)
    assert state.cfg.protected_paths == ["legacy/**"]
    handle_command("/remember", state)  # usage, no crash
