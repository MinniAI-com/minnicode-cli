"""multi_edit, fetch_url, project memory + test command in the prompt, /plan + /go, /test."""

import io
import json
import sys

import httpx
import pytest
from rich.console import Console

from minni_code import memory
from minni_code.cli.commands import SessionState, handle_command
from minni_code.core.config import Config
from minni_code.engine import agent as agent_mod
from minni_code.engine import session_life
from minni_code.safety import AutoApprove
from minni_code.tools import DANGER_CLASS, EXECUTORS, PREVIEWS, TOOL_SCHEMAS, fs, web
from minni_code.tools.fs import ToolError


def _console():
    buf = io.StringIO()
    return Console(file=buf, force_terminal=False, width=200), buf


def _cfg(root, **kw) -> Config:
    base = dict(provider="nvidia", model=None, root=str(root))
    base.update(kw)
    return Config(**base)


# --- multi_edit ---


def test_multi_edit_applies_across_files_atomically(tmp_path):
    (tmp_path / "a.py").write_text("def old():\n    return 1\n")
    (tmp_path / "b.py").write_text("from a import old\nprint(old())\n")

    out = fs.multi_edit(
        str(tmp_path),
        [
            {"path": "a.py", "old_text": "def old():", "new_text": "def new():"},
            {"path": "b.py", "old_text": "old", "new_text": "new", "replace_all": True},
        ],
    )

    assert "2 edit(s) across 2 file(s)" in out
    assert (tmp_path / "a.py").read_text() == "def new():\n    return 1\n"
    assert (tmp_path / "b.py").read_text() == "from a import new\nprint(new())\n"


def test_multi_edit_rejects_everything_if_one_edit_fails(tmp_path):
    (tmp_path / "a.py").write_text("x = 1\n")

    with pytest.raises(ToolError, match=r"edit #2 \(a.py\): old_text not found"):
        fs.multi_edit(
            str(tmp_path),
            [
                {"path": "a.py", "old_text": "x = 1", "new_text": "x = 2"},
                {"path": "a.py", "old_text": "nope", "new_text": "y"},
            ],
        )

    assert (tmp_path / "a.py").read_text() == "x = 1\n"  # first edit was not written


def test_multi_edit_sequential_edits_see_earlier_ones(tmp_path):
    (tmp_path / "a.py").write_text("x = 1\n")

    fs.multi_edit(
        str(tmp_path),
        [
            {"path": "a.py", "old_text": "x = 1", "new_text": "x = 2"},
            {"path": "a.py", "old_text": "x = 2", "new_text": "x = 3"},
        ],
    )

    assert (tmp_path / "a.py").read_text() == "x = 3\n"


def test_multi_edit_preview_and_validation(tmp_path):
    (tmp_path / "a.py").write_text("x = 1\n")

    diff = fs.preview_multi_edit(
        str(tmp_path), [{"path": "a.py", "old_text": "x = 1", "new_text": "x = 9"}]
    )
    assert "-x = 1" in diff and "+x = 9" in diff
    assert "must have path" in fs.preview_multi_edit(str(tmp_path), [{"path": "a.py"}])
    with pytest.raises(ToolError, match="non-empty"):
        fs.multi_edit(str(tmp_path), [])


def test_new_tools_are_registered_and_risky():
    names = {t["function"]["name"] for t in TOOL_SCHEMAS}
    assert {"multi_edit", "fetch_url"} <= names
    assert DANGER_CLASS["multi_edit"] == "risky" and DANGER_CLASS["fetch_url"] == "risky"
    assert "multi_edit" in EXECUTORS and "fetch_url" in EXECUTORS
    assert "multi_edit" in PREVIEWS and "fetch_url" in PREVIEWS


def test_multi_edit_is_snapshotted_for_undo(tmp_path):
    (tmp_path / "a.py").write_text("x = 1\n")
    (tmp_path / "b.py").write_text("y = 1\n")
    console, _ = _console()
    from minni_code.engine.history import FileHistory

    history = FileHistory()
    agent_mod._execute_tool(
        console,
        _cfg(tmp_path),
        AutoApprove(files=True),
        "multi_edit",
        {
            "edits": [
                {"path": "a.py", "old_text": "x = 1", "new_text": "x = 2"},
                {"path": "b.py", "old_text": "y = 1", "new_text": "y = 2"},
            ]
        },
        history,
    )
    assert len(history) == 2
    history.undo()
    assert (tmp_path / "a.py").read_text() == "x = 1\n"
    assert (tmp_path / "b.py").read_text() == "y = 1\n"


# --- fetch_url ---


class _Resp:
    def __init__(self, text, content_type="text/html", status=200):
        self.text = text
        self.headers = {"content-type": content_type}
        self.status_code = status
        self.encoding = "utf-8"
        self.is_redirect = False

    def read(self) -> bytes:
        return self.text.encode("utf-8")

    def iter_bytes(self):  # web._read_capped reads a streamed body
        yield self.read()

    def close(self) -> None:
        pass


def _public(monkeypatch):
    """Make every hostname resolve to a public address for these tests."""
    monkeypatch.setattr(
        web.socket, "getaddrinfo", lambda host, _p: [(0, 0, 0, "", ("93.184.216.34", 0))]
    )


def test_fetch_url_strips_html_and_caps(monkeypatch):
    html = (
        "<html><head><style>x{}</style><script>bad()</script></head>"
        "<body><h1>Title</h1><p>Hello &amp; bye</p></body></html>"
    )
    _public(monkeypatch)
    monkeypatch.setattr(web, "_get", lambda client, url: _Resp(html))

    out = web.fetch_url(".", "https://example.com/doc")

    assert "Title" in out and "Hello & bye" in out
    assert "bad()" not in out and "<p>" not in out
    assert out.startswith("https://example.com/doc (text/html, HTTP 200)")

    monkeypatch.setattr(web, "_get", lambda client, url: _Resp("x" * 50_000, "text/plain"))
    capped = web.fetch_url(".", "https://example.com/big", max_chars=5000)
    assert "truncated at 5000" in capped


def test_fetch_url_refuses_non_http_and_reports_errors(monkeypatch):
    with pytest.raises(ToolError, match="http"):
        web.fetch_url(".", "file:///etc/passwd")

    def boom(client, url):
        raise httpx.ConnectError("nope")

    _public(monkeypatch)
    monkeypatch.setattr(web, "_get", boom)
    with pytest.raises(ToolError, match="Could not fetch"):
        web.fetch_url(".", "https://example.com")

    monkeypatch.setattr(web, "_get", lambda client, url: _Resp("gone", "text/plain", 404))
    with pytest.raises(ToolError, match="HTTP 404"):
        web.fetch_url(".", "https://example.com/missing")


# --- project memory and test command in the system prompt ---


def test_system_prompt_includes_project_memory_and_test_command(tmp_path):
    (tmp_path / "MINNI.md").write_text("Use tabs. Never touch legacy/.\n")

    cfg = _cfg(tmp_path, test_command="pytest -q")
    cfg.user_memory_path = str(tmp_path / "no-user-memory.md")
    prompt = memory.load_system_prompt(cfg)

    assert prompt.startswith(memory._always_on_prompt())
    assert "PROJECT MEMORY (MINNI.md" in prompt and "Use tabs." in prompt
    assert "test command is: pytest -q" in prompt


def test_system_prompt_without_memory_or_tests_is_just_the_always_on(tmp_path):
    cfg = _cfg(tmp_path)
    cfg.user_memory_path = str(tmp_path / "no-user-memory.md")
    assert memory.load_system_prompt(cfg) == memory._always_on_prompt()
    assert memory.load_system_prompt() == memory._always_on_prompt()
    # Live facts are the ENVIRONMENT turn's, never the system prompt's.
    assert memory.environment_block(cfg) not in memory.load_system_prompt(cfg)


def test_project_memory_is_capped(tmp_path, monkeypatch):
    monkeypatch.setattr(memory.project, "MAX_MEMORY_FILE_CHARS", 100)
    (tmp_path / "NOTES.md").write_text("a" * 500)
    text = memory.load_project_memory(str(tmp_path), "NOTES.md")
    assert text.startswith("a" * 100) and "truncated" in text


# --- /plan and /go ---


class _PlanClient:
    def __init__(self):
        self.calls = []

    def turn_stream(
        self, messages, tools=None, tool_choice="auto", provider=None, model=None, **kwargs
    ):
        self.calls.append({"tools": tools, "last": messages[-1]["content"]})
        yield ("text", "1. read a.py\n2. edit it\n")
        yield (
            "done",
            {
                "message": {
                    "role": "assistant",
                    "content": "1. read a.py\n2. edit it\n",
                    "tool_calls": None,
                },
                "finish_reason": "stop",
                "usage": {"input_tokens": 9, "output_tokens": 4},
            },
        )


def test_plan_turn_disables_tools_and_records_plan(tmp_path):
    console, buf = _console()
    client = _PlanClient()
    state = SessionState(
        console=console,
        cfg=_cfg(tmp_path),
        client=client,
        auto=AutoApprove(),
        messages=[{"role": "system", "content": "s"}],
        session_usage={"input_tokens": 0, "output_tokens": 0},
    )

    ok = session_life.plan_turn(state, "rename old to new")

    assert ok is True
    assert client.calls[0]["tools"] is None
    assert client.calls[0]["last"].startswith(session_life.PLAN_INSTRUCTION)
    assert state.last_plan.startswith("1. read a.py")
    assert [m["role"] for m in state.messages] == ["system", "user", "assistant"]
    assert "/go" in buf.getvalue()
    assert state.session_usage == {"input_tokens": 9, "output_tokens": 4}


# --- /test ---


def test_test_command_runs_configured_command(tmp_path):
    console, buf = _console()
    cfg = _cfg(tmp_path, test_command=f'"{sys.executable}" -c "print(\'tests ran\')"')
    state = SessionState(
        console=console,
        cfg=cfg,
        client=None,
        auto=AutoApprove(),
        messages=[{"role": "system", "content": "s"}],
        session_usage={"input_tokens": 0, "output_tokens": 0},
    )

    handle_command("/test", state)

    out = buf.getvalue()
    assert "tests ran" in out and "exit code: 0" in out

    state.cfg.test_command = None
    handle_command("/test", state)
    assert "No test_command configured" in buf.getvalue()


def test_status_shows_memory_and_tests(repo):
    console, buf = _console()
    (repo / "MINNI.md").write_text("notes\n")
    state = SessionState(
        console=console,
        cfg=_cfg(repo, test_command="pytest"),
        client=None,
        auto=AutoApprove(),
        messages=[{"role": "system", "content": "s"}],
        session_usage={"input_tokens": 0, "output_tokens": 0},
    )
    handle_command("/status", state)
    out = buf.getvalue()
    assert "memory:   MINNI.md (present, 1 lines)" in out and "tests:    pytest" in out


def test_config_round_trip_json(tmp_path):
    # A .minnicode.json written by hand is what /status and the prompt read.
    data = {"test_command": "pytest -q", "memory_file": "AGENTS.md", "auto_approve_edits": False}
    (tmp_path / ".minnicode.json").write_text(json.dumps(data))
    from minni_code.core.config import load_file_config, trust_project

    trust_project(str(tmp_path), tmp_path / "none.json")  # the user wrote it, so they trust it
    assert {
        k: v
        for k, v in load_file_config(str(tmp_path), user_path=tmp_path / "none.json").items()
        if k != "trusted_projects"
    } == data
