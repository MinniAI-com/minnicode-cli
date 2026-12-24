"""One copy of each MCP server, and a second add says the server is already there. Two entries are
the same server when servers.target_key says so, whatever they are named: the URL with scheme and
host in lower case, no default port and no trailing slash, or the program without its folder or
Windows launcher extension plus the arguments exactly. Every add path refuses a second copy naming
the one there; a shared name alone is not the same server, so a found server of that name stays
listed with why it cannot be imported."""

import io
import json
from pathlib import Path

import pytest
from rich.console import Console

from minni_code.cli.commands import (
    SessionState,
    add_server,
    handle_command,
    import_from_card,
    mcp_new_servers,
    mcp_view,
)
from minni_code.core import config as config_module
from minni_code.core.config import Config
from minni_code.mcp import external, servers
from minni_code.mcp import session as mcp_session
from minni_code.mcp import tools as mcp_tools
from minni_code.safety import AutoApprove
from tests.cases import each_case

HAVE = "MinniCode already has this server, as {name}. /mcp lists it."


@pytest.fixture(autouse=True)
def fresh_session(monkeypatch):
    mcp_session.reset()

    def ask(console, prompt):
        raise AssertionError(f"unexpected prompt: {prompt}")

    monkeypatch.setattr("minni_code.safety.ask", ask)
    yield
    mcp_session.reset()


def _user(entries: dict) -> None:
    config_module.USER_CONFIG_PATH.write_text(
        json.dumps({"mcp_servers": entries}), encoding="utf-8"
    )


def _saved() -> dict:
    if not config_module.USER_CONFIG_PATH.exists():
        return {}
    data = json.loads(config_module.USER_CONFIG_PATH.read_text(encoding="utf-8"))
    return data.get("mcp_servers") or {}


def _tool_file(rel: str, servers_: dict, key: str = "mcpServers") -> None:
    path = Path(external.HOME) / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({key: servers_}), encoding="utf-8")


def _cursor(servers_: dict) -> None:
    _tool_file(".cursor/mcp.json", servers_)


def _state(root):
    buf = io.StringIO()
    state = SessionState(
        console=Console(file=buf, force_terminal=False, width=300),
        cfg=Config(provider="nvidia", model=None, root=str(root)),
        client=None,
        auto=AutoApprove(),
        messages=[{"role": "system", "content": "s"}],
        session_usage={"input_tokens": 0, "output_tokens": 0},
    )
    return state, buf


# --- what counts as the same server ---


def _case_same(a, b, same):
    ka, kb = servers.target_key(*a), servers.target_key(*b)
    assert (ka == kb) is same, (ka, kb)


def test_the_same_server_however_it_is_written():
    npx = ("npx", ["-y", "pg-mcp"], "")
    each_case(
        _case_same,
        "a, b, same",
        [
            (npx, ("npx.cmd", ["-y", "pg-mcp"], ""), True),
            (npx, ("NPX.EXE", ["-y", "pg-mcp"], ""), True),
            (npx, (r"C:\Program Files\nodejs\npx.cmd", ["-y", "pg-mcp"], ""), True),
            (npx, ("/usr/local/bin/npx", ["-y", "pg-mcp"], ""), True),
            (("run.ps1", [], ""), ("run", [], ""), True),
            (("tool.bat", [], ""), ("tool", [], ""), True),
            (npx, ("npx", ["-y", "PG-MCP"], ""), False),  # arguments exactly
            (npx, ("npx", ["pg-mcp", "-y"], ""), False),
            (npx, ("npx", ["-y", "pg-mcp", "--ro"], ""), False),
            (npx, ("uvx", ["-y", "pg-mcp"], ""), False),
            (("tool.sh", [], ""), ("tool", [], ""), False),  # not a Windows launcher
            (
                ("", [], "https://Api.Example.COM/mcp"),
                ("", [], "https://api.example.com/mcp/"),
                True,
            ),
            (
                ("", [], "HTTPS://api.example.com:443/mcp"),
                ("", [], "https://api.example.com/mcp"),
                True,
            ),
            (("", [], "http://localhost:80/mcp"), ("", [], "http://LOCALHOST/mcp/"), True),
            (("", [], "http://localhost:8080/mcp"), ("", [], "http://localhost/mcp"), False),
            (
                ("", [], "https://api.example.com/MCP"),
                ("", [], "https://api.example.com/mcp"),
                False,
            ),
            (
                ("", [], "https://x.example/mcp?team=A"),
                ("", [], "https://x.example/mcp?team=a"),
                False,
            ),
            (("", [], "https://x.example/mcp"), ("", [], "http://x.example/mcp"), False),
            (("", [], "https://x.example/mcp"), ("x.example", [], ""), False),
        ],
    )


def test_a_shared_name_alone_is_not_the_same_server():
    mine = servers.parse_spec("pg", {"command": "pg-mcp"}, "user")
    theirs = external.ExternalServer(name="pg", scope="user", kind="stdio", command="other-pg")
    assert not external.matches(mine, theirs)
    same = external.ExternalServer(name="db", scope="user", kind="stdio", command="pg-mcp.cmd")
    assert external.matches(mine, same)


# --- every add path refuses a second copy ---


def test_typed_mcp_add_is_refused_naming_the_one_there(tmp_path):
    _user({"pg": {"command": "npx", "args": ["-y", "pg-mcp"]}})
    state, buf = _state(tmp_path)
    handle_command("/mcp add db npx.cmd -y pg-mcp", state)
    assert HAVE.format(name="pg") in buf.getvalue()
    assert set(_saved()) == {"pg"}


def test_the_add_form_is_refused(tmp_path):
    _user({"docs": {"url": "https://docs.example.com/mcp"}})
    state, buf = _state(tmp_path)
    assert not add_server(state, "docs2", {"env": [], "url": "https://DOCS.example.com/mcp/"})
    assert HAVE.format(name="docs") in buf.getvalue()
    assert set(_saved()) == {"docs"}


def test_the_models_mcp_add_is_refused_before_it_asks(tmp_path):
    _user({"pg": {"command": "pg-mcp"}})
    console = Console(file=io.StringIO(), force_terminal=False, width=200)
    cfg = Config(provider="nvidia", model=None, root=str(tmp_path))
    out = mcp_tools.execute(
        console, cfg, AutoApprove(), "mcp_add", {"name": "db", "command": "pg-mcp.exe"}, set()
    )
    assert HAVE.format(name="pg") in out  # a normal tool error, nothing asked
    assert set(_saved()) == {"pg"}


def test_a_project_server_counts_and_is_named_as_the_project_s(tmp_path):
    _user({})
    (tmp_path / ".minnicode.json").write_text(
        json.dumps({"mcp_servers": {"team": {"command": "team-mcp"}}}), encoding="utf-8"
    )
    state, buf = _state(tmp_path)
    handle_command("/mcp add mine team-mcp", state)
    assert (
        "MinniCode already has this server, as team in this project's .minnicode.json. "
        "/mcp lists it." in buf.getvalue()
    )
    assert _saved() == {}


def test_typed_mcp_import_is_refused(tmp_path):
    _user({"pg": {"command": "pg-mcp"}})
    _cursor({"postgres": {"command": "pg-mcp.cmd"}})
    state, buf = _state(tmp_path)
    handle_command("/mcp import postgres", state)
    assert HAVE.format(name="pg") in buf.getvalue()
    assert set(_saved()) == {"pg"}


def test_the_import_card_is_refused_when_the_server_arrived_since(tmp_path):
    _cursor({"postgres": {"command": "pg-mcp"}})
    state, buf = _state(tmp_path)
    row = next(r for r in mcp_view(state)["external"] if r["name"] == "postgres")
    _user({"pg": {"command": "C:/tools/pg-mcp.exe"}})
    mcp_session.reset()
    state.mcp = None
    assert not import_from_card(state, "cursor", "postgres", "", row["digest"])
    assert HAVE.format(name="pg") in buf.getvalue()
    assert set(_saved()) == {"pg"}


def test_add_user_entry_refuses_it_under_the_lock(tmp_path):
    _user({"pg": {"command": "pg-mcp", "args": ["--ro"]}})
    with pytest.raises(servers.McpConfigError) as e:
        servers.add_user_entry("db", {"command": "PG-MCP.CMD", "args": ["--ro"]})
    assert str(e.value) == HAVE.format(name="pg")
    servers.add_user_entry("db", {"command": "pg-mcp", "args": ["--rw"]})
    assert set(_saved()) == {"pg", "db"}


def test_mcp_add_github_is_refused_when_another_name_holds_github_s_server(tmp_path):
    _user({"copilot": {"url": "https://API.githubcopilot.com/mcp"}})
    state, buf = _state(tmp_path)
    handle_command("/mcp add github", state)
    assert HAVE.format(name="copilot") in buf.getvalue()
    assert set(_saved()) == {"copilot"}


def test_description_on_a_server_you_have_still_edits_it(tmp_path):
    _user({"pg": {"command": "pg-mcp"}})
    state, buf = _state(tmp_path)
    handle_command('/mcp add pg --description "Postgres: read-only"', state)
    assert _saved()["pg"] == {"command": "pg-mcp", "description": "Postgres: read-only"}
    assert "already" not in buf.getvalue()


# --- the list: a shared name, and one server in two tools ---


def test_a_different_server_with_a_taken_name_is_listed_with_why(tmp_path):
    _user({"pg": {"command": "pg-mcp"}})
    _cursor({"pg": {"command": "other-pg"}})
    state, buf = _state(tmp_path)
    view = mcp_view(state)
    row = next(r for r in view["external"] if r["name"] == "pg")
    taken = (
        "MinniCode already has a different server named pg, so this one cannot be imported "
        "under that name. /mcp remove pg first, or add this one under another name with "
        "/mcp add."
    )
    assert row["refused"] == taken
    assert row["entry"] == "" and row["digest"] == "" and row["new"] is False
    assert view["servers"][0]["also_in"] == []
    assert mcp_new_servers(state) == (0, [])
    handle_command("/mcp", state)
    assert taken in buf.getvalue()
    assert "(new)" not in buf.getvalue()
    handle_command("/mcp import pg", state)
    assert buf.getvalue().count(taken) == 2
    assert _saved() == {"pg": {"command": "pg-mcp"}}


def test_a_taken_name_from_the_project_says_where_to_change_it(tmp_path):
    _user({})
    (tmp_path / ".minnicode.json").write_text(
        json.dumps({"mcp_servers": {"pg": {"command": "team-pg"}}}), encoding="utf-8"
    )
    _cursor({"pg": {"command": "other-pg"}})
    state, _ = _state(tmp_path)
    row = next(r for r in mcp_view(state)["external"] if r["name"] == "pg")
    assert "in this project's .minnicode.json" in row["refused"]
    assert "Rename or remove that one there first" in row["refused"]


def test_the_same_server_under_another_name_stays_out_of_found_and_marks_also_in(tmp_path):
    _user({"pg": {"command": "pg-mcp"}})
    _cursor({"postgres": {"command": r"C:\tools\pg-mcp.cmd"}})
    state, buf = _state(tmp_path)
    view = mcp_view(state)
    assert view["external"] == []
    assert view["servers"][0]["also_in"] == ["Cursor"]
    handle_command("/mcp", state)
    assert "(also in Cursor)" in buf.getvalue()


def test_two_tools_holding_the_same_server_are_one_row_naming_both(tmp_path):
    _cursor(
        {
            "pg": {"command": "npx", "args": ["-y", "pg-mcp"]},
            "docs": {"url": "https://docs.example.com/mcp"},
        }
    )
    _tool_file(".gemini/settings.json", {"pg": {"command": "npx.cmd", "args": ["-y", "pg-mcp"]}})
    _tool_file(
        ".codeium/windsurf/mcp_config.json",
        {"docs": {"serverUrl": "https://Docs.example.com:443/mcp/"}},
    )
    state, _ = _state(tmp_path)
    rows = {r["name"]: r["tools"] for r in mcp_view(state)["external"]}
    assert rows == {"pg": ["Cursor", "Gemini CLI"], "docs": ["Cursor", "Windsurf"]}
    assert mcp_new_servers(state) == (2, ["Cursor", "Windsurf", "Gemini CLI"])
