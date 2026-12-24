# ruff: noqa: F811
"""The Tools tab's import card:
the list message carries, per server found in another AI tool, the exact entry Import writes (values
as ${NAME}), the variables it needs with yes or no for whether each is set now, and a digest;
mcp_import writes it with no question in the chat, refusing one that changed since the card was
drawn, /mcp import's own refusals and a taken name. Nothing starts. No value ever reaches the
app."""

import io
import json
from pathlib import Path

import pytest
from rich.console import Console

from minni_code.cli.commands import SessionState, import_from_card, mcp_view
from minni_code.core import config as config_module
from minni_code.core.config import Config
from minni_code.mcp import external
from minni_code.mcp import session as mcp_session
from minni_code.safety import AutoApprove
from tests.cases import each_case

SECRET = "sk-live-" + "k" * 32


@pytest.fixture(autouse=True)
def fresh_session():
    mcp_session.reset()
    yield
    mcp_session.reset()


def _cursor(servers: dict) -> Path:
    path = Path(external.HOME) / ".cursor" / "mcp.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"mcpServers": servers}), encoding="utf-8")
    return path


PG = {
    "command": "pg-mcp",
    "args": ["--read-only"],
    "env": {"PG_PASSWORD": SECRET, "PG_HOST": "db.internal"},
}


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


def _row(state, name="pg"):
    return next(r for r in mcp_view(state)["external"] if r["name"] == name)


def _saved() -> dict:
    if not config_module.USER_CONFIG_PATH.exists():
        return {}
    data = json.loads(config_module.USER_CONFIG_PATH.read_text(encoding="utf-8"))
    return data.get("mcp_servers") or {}


def test_the_card_shows_the_entry_with_references_and_which_variables_are_set(
    tmp_path, monkeypatch
):
    _cursor({"pg": PG})
    monkeypatch.setenv("PG_HOST", "anything")
    monkeypatch.delenv("PG_PASSWORD", raising=False)
    state, _ = _state(tmp_path)
    row = _row(state)
    assert row["tool"] == "cursor" and row["new_name"] == "pg" and row["refused"] == ""
    assert json.loads(row["entry"]) == {
        "pg": {
            "command": "pg-mcp",
            "args": ["--read-only"],
            "env": {"PG_PASSWORD": "${PG_PASSWORD}", "PG_HOST": "${PG_HOST}"},
        }
    }
    assert row["variables"] == [
        {"name": "PG_HOST", "set": True},
        {"name": "PG_PASSWORD", "set": False},
    ]
    assert len(row["digest"]) == 64
    message = json.dumps(mcp_view(state))
    assert SECRET not in message and "db.internal" not in message and "anything" not in message


def test_a_server_that_cannot_be_imported_says_why_and_has_no_entry(tmp_path):
    _cursor({"leaky": {"command": "x", "args": ["--token", SECRET]}})
    state, _ = _state(tmp_path)
    row = _row(state, "leaky")
    assert "looks like a key or token" in row["refused"]
    assert row["entry"] == "" and row["digest"] == "" and row["variables"] == []
    assert SECRET not in json.dumps(row)


def test_import_from_the_card_writes_the_entry_with_a_clean_description(tmp_path):
    _cursor({"pg": PG})
    state, buf = _state(tmp_path)
    row = _row(state)
    assert import_from_card(state, "cursor", "pg", "Postgres:\nread === only ", row["digest"])
    assert _saved()["pg"] == {
        **json.loads(row["entry"])["pg"],
        "description": "Postgres: read = only",
    }
    out = buf.getvalue()
    assert "Added pg." in out
    assert "Set PG_HOST, PG_PASSWORD in your environment before it starts" in out
    assert "Cursor's values were not copied" in out
    assert SECRET not in out and SECRET not in config_module.USER_CONFIG_PATH.read_text("utf-8")
    server = mcp_session.registry(str(tmp_path)).server("pg")
    assert server.state == "not started"  # nothing starts
    assert all(r["name"] != "pg" for r in mcp_view(state)["external"])


def test_an_empty_description_saves_none(tmp_path):
    _cursor({"pg": PG})
    state, _ = _state(tmp_path)
    assert import_from_card(state, "cursor", "pg", "", _row(state)["digest"])
    assert "description" not in _saved()["pg"]


def test_a_server_that_changed_since_the_card_is_refused(tmp_path):
    _cursor({"pg": PG})
    state, buf = _state(tmp_path)
    digest = _row(state)["digest"]
    _cursor({"pg": {**PG, "args": ["--read-write"]}})
    assert not import_from_card(state, "cursor", "pg", "", digest)
    assert "changed in Cursor since you looked" in buf.getvalue()
    assert _saved() == {}


def test_a_changed_value_alone_is_not_a_change(tmp_path):
    _cursor({"pg": PG})
    state, _ = _state(tmp_path)
    digest = _row(state)["digest"]
    _cursor({"pg": {**PG, "env": {**PG["env"], "PG_PASSWORD": "rotated"}}})
    assert import_from_card(state, "cursor", "pg", "", digest)
    assert "rotated" not in config_module.USER_CONFIG_PATH.read_text("utf-8")


def _case_import_refusals(servers, tool, name, why, tmp_path):
    _cursor(servers)
    state, buf = _state(tmp_path)
    assert not import_from_card(state, tool, name, "line", "0" * 64)
    assert why in buf.getvalue()
    assert SECRET not in buf.getvalue()
    assert "x" not in _saved() and "pg" not in _saved()


def test_import_from_the_card_keeps_every_refusal(tmp_path):
    each_case(
        _case_import_refusals,
        "servers, tool, name, why",
        [
            (
                {"x": {"command": "x", "args": ["--token", SECRET]}},
                "cursor",
                "x",
                "looks like a key",
            ),
            ({"x": {"url": f"https://x.example/mcp?api_key={SECRET}"}}, "cursor", "x", "URL"),
            ({"x": {"type": "sse", "url": "https://x.example/sse"}}, "cursor", "x", "SSE"),
            ({"pg": PG}, "vscode", "pg", "no longer in VS Code"),
            ({}, "cursor", "pg", "no longer in Cursor"),
        ],
        autouse=("fresh_session",),
        tmp_path=tmp_path,
    )


def test_a_repo_file_s_server_is_refused(tmp_path):
    (tmp_path / ".cursor").mkdir()
    (tmp_path / ".cursor" / "mcp.json").write_text(
        json.dumps({"mcpServers": {"team": {"command": "team-mcp"}}}), encoding="utf-8"
    )
    state, buf = _state(tmp_path)
    row = _row(state, "team")
    assert row["scope"] == "project" and "a file from the repo" in row["refused"]
    assert not import_from_card(state, "cursor", "team", "", "0" * 64)
    assert "a file from the repo" in buf.getvalue()
    assert _saved() == {}


def test_a_name_minnicode_already_has_is_refused(tmp_path):
    _cursor({"pg": PG})
    state, _ = _state(tmp_path)
    digest = _row(state)["digest"]
    config_module.USER_CONFIG_PATH.write_text(
        json.dumps({"mcp_servers": {"pg": {"command": "mine"}}}), encoding="utf-8"
    )
    mcp_session.reset()
    state.mcp = None
    buf = state.console.file
    assert not import_from_card(state, "cursor", "pg", "", digest)
    assert "already" in buf.getvalue()
    assert _saved()["pg"] == {"command": "mine"}


# -- through minnicode serve ---------------------------------------------------------------
