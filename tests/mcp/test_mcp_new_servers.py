# ruff: noqa: F811
"""New servers in other AI tools:
a fingerprint per listed server (tool, name, command line or URL, hashed; never a value or an env
name) in <home>/mcp_seen.json, written through atomic.py; each list row says new; Not now
(mcp_seen), an import and the terminal's /mcp mark rows seen; a Desktop session sends the count once
as it starts."""

import io
import json
from pathlib import Path

import pytest
from rich.console import Console

from minni_code.cli.commands import (
    SessionState,
    handle_command,
    import_from_card,
    mark_mcp_seen,
    mcp_new_servers,
    mcp_view,
)
from minni_code.core import config as config_module
from minni_code.core.config import Config
from minni_code.mcp import external
from minni_code.mcp import session as mcp_session
from minni_code.safety import AutoApprove

SECRET = "sk-live-" + "n" * 32


@pytest.fixture(autouse=True)
def fresh_session():
    mcp_session.reset()
    yield
    mcp_session.reset()


def _tool_file(rel: str, key: str, servers: dict) -> None:
    path = Path(external.HOME) / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({key: servers}), encoding="utf-8")


def _cursor(servers: dict) -> None:
    _tool_file(".cursor/mcp.json", "mcpServers", servers)


def _state(root):
    buf = io.StringIO()
    state = SessionState(
        console=Console(file=buf, force_terminal=False, width=200),
        cfg=Config(provider="nvidia", model=None, root=str(root)),
        client=None,
        auto=AutoApprove(),
        messages=[{"role": "system", "content": "s"}],
        session_usage={"input_tokens": 0, "output_tokens": 0},
    )
    return state, buf


def _new(state) -> dict:
    return {r["name"]: r["new"] for r in mcp_view(state)["external"]}


PG = {"command": "pg-mcp", "env": {"PG_PASSWORD": SECRET}}


def test_a_server_never_shown_is_new_until_not_now(tmp_path):
    _cursor({"pg": PG, "notes": {"url": "https://notes.example.com/mcp"}})
    state, _ = _state(tmp_path)
    assert _new(state) == {"pg": True, "notes": True}
    assert mcp_new_servers(state) == (2, ["Cursor"])
    assert not (config_module.user_home_dir() / external.SEEN_FILE).exists()  # listing writes none
    mark_mcp_seen(state, ["cursor:pg"])
    assert _new(state) == {"pg": False, "notes": True}
    assert mcp_new_servers(state) == (1, ["Cursor"])


def test_the_seen_file_holds_fingerprints_only(tmp_path, monkeypatch):
    _cursor({"pg": PG})
    writes = []
    from minni_code.core import atomic

    real = atomic.write_text
    monkeypatch.setattr(
        atomic, "write_text", lambda *a, **k: writes.append((a, k)) or real(*a, **k)
    )
    state, _ = _state(tmp_path)
    mark_mcp_seen(state, ["cursor:pg"])
    text = (config_module.user_home_dir() / external.SEEN_FILE).read_text(encoding="utf-8")
    for leak in (SECRET, "PG_PASSWORD", "pg-mcp", '"pg"'):
        assert leak not in text
    data = json.loads(text)
    assert len(data["seen"]) == 1 and len(data["seen"][0]) == 64
    assert writes and writes[0][1] == {"private": True}


def test_a_changed_command_or_name_is_new_again(tmp_path):
    _cursor({"pg": PG})
    state, _ = _state(tmp_path)
    mark_mcp_seen(state, ["cursor:pg"])
    assert _new(state) == {"pg": False}
    _cursor({"pg": {**PG, "env": {"OTHER": "value"}}})
    assert _new(state) == {"pg": False}  # names and values are not part of it
    _cursor({"pg": {**PG, "args": ["--write"]}})
    assert _new(state) == {"pg": True}


def test_the_same_server_appearing_in_another_tool_is_new(tmp_path):
    _cursor({"pg": PG})
    state, _ = _state(tmp_path)
    mark_mcp_seen(state, ["cursor:pg"])
    _tool_file(".gemini/settings.json", "mcpServers", {"pg": PG})
    rows = mcp_view(state)["external"]
    assert [(r["tools"], r["new"]) for r in rows] == [(["Cursor", "Gemini CLI"], True)]
    assert mcp_new_servers(state) == (1, ["Cursor", "Gemini CLI"])


def test_a_repo_file_s_server_is_never_new(tmp_path):
    (tmp_path / ".cursor").mkdir()
    (tmp_path / ".cursor" / "mcp.json").write_text(
        json.dumps({"mcpServers": {"team": {"command": "team-mcp"}}}), encoding="utf-8"
    )
    state, _ = _state(tmp_path)
    assert _new(state) == {"team": False}
    assert mcp_new_servers(state) == (0, [])


def test_a_server_minnicode_has_is_not_counted(tmp_path):
    _cursor({"pg": PG})
    config_module.USER_CONFIG_PATH.write_text(
        json.dumps({"mcp_servers": {"pg": {"command": "pg-mcp"}}}), encoding="utf-8"
    )
    state, _ = _state(tmp_path)
    assert mcp_new_servers(state) == (0, [])


def test_importing_marks_the_server_seen_in_every_tool_it_is_in(tmp_path):
    _cursor({"pg": PG})
    _tool_file(".gemini/settings.json", "mcpServers", {"pg": PG})
    state, _ = _state(tmp_path)
    row = mcp_view(state)["external"][0]
    assert import_from_card(state, "cursor", "pg", "", row["digest"])
    known = set(external.seen())
    assert all(external.fingerprint(s) in known for s in external.read(str(tmp_path)))


def test_the_terminal_marks_new_rows_once(tmp_path):
    _cursor({"pg": PG})
    state, buf = _state(tmp_path)
    handle_command("/mcp", state)
    first = buf.getvalue()
    assert "(new)" in first and SECRET not in first
    buf.truncate(0)
    buf.seek(0)
    handle_command("/mcp", state)
    assert "(new)" not in buf.getvalue() and "pg" in buf.getvalue()


def test_the_seen_list_is_capped(tmp_path, monkeypatch):
    monkeypatch.setattr(external, "MAX_SEEN", 3)
    _cursor({f"s{i}": {"command": f"c{i}"} for i in range(5)})
    state, _ = _state(tmp_path)
    mark_mcp_seen(state, [f"cursor:s{i}" for i in range(5)])
    assert len(external.seen()) == 3


def test_a_broken_seen_file_means_everything_is_new(tmp_path):
    _cursor({"pg": PG})
    (config_module.user_home_dir() / external.SEEN_FILE).write_text("{nope", encoding="utf-8")
    state, _ = _state(tmp_path)
    assert _new(state) == {"pg": True}


def test_a_child_counts_nothing(tmp_path, monkeypatch):
    from minni_code.safety import child_rules as rules

    _cursor({"pg": PG})
    monkeypatch.setenv(rules.ENV, "1")
    state, _ = _state(tmp_path)
    assert mcp_new_servers(state) == (0, [])


# -- through minnicode serve ---------------------------------------------------------------
