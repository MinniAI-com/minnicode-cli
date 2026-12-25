"""Other AI tools' MCP servers (mcp/external.py): each tool's user file
read from a scratch profile (tests/conftest.py points external.HOME and APP_DATA at the test
home, so no test reads the real profile), only the MCP part kept, repo files shown and never
imported, one row per server set up in several tools, no value ever shown, and nothing read in
a fleet or run child."""

import io
import json
from pathlib import Path

import pytest
from rich.console import Console

from minni_code.cli.commands import SessionState, handle_command, mcp_view
from minni_code.core import config as config_module
from minni_code.core.config import Config
from minni_code.mcp import external
from minni_code.mcp import session as mcp_session
from minni_code.safety import AutoApprove
from tests.cases import each_case

SECRET = "sk-live-" + "q" * 32
HEADER_SECRET = "ghp_" + "Z" * 36
# Python 3.10 has no tomllib: Codex's file is skipped there, with a note, and each test that
# has one checks that.
READS_CODEX = external._has_toml()


@pytest.fixture(autouse=True)
def fresh_session():
    mcp_session.reset()
    yield
    mcp_session.reset()


def _home() -> Path:
    return Path(external.HOME)


def _app() -> Path:
    return Path(external.APP_DATA)


def _write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _json(path: Path, data) -> Path:
    return _write(path, json.dumps(data))


def _state(root):
    buf = io.StringIO()
    console = Console(file=buf, force_terminal=False, width=240)
    state = SessionState(
        console=console,
        cfg=Config(provider="nvidia", model=None, root=str(root)),
        client=None,
        auto=AutoApprove(),
        messages=[{"role": "system", "content": "s"}],
        session_usage={"input_tokens": 0, "output_tokens": 0},
    )
    return state, buf


CODEX_TOML = f"""
model = "gpt-5"
api_key = "{SECRET}"

[mcp_servers.docs]
command = "docs-mcp"
args = ["--root", "."]
env = {{ DOCS_KEY = "{SECRET}" }}
env_vars = ["PASSED_THROUGH"]

[mcp_servers.remote]
url = "https://codex.example.com/mcp"
bearer_token_env_var = "REMOTE_TOKEN"
env_http_headers = {{ "X-Team" = "TEAM_ID" }}
"""


def _every_tool():
    """One server in each tool's user file, each file holding other keys that must be dropped."""
    _json(
        _home() / ".claude.json",
        {"mcpServers": {"cc": {"command": "cc-mcp"}}, "oauthAccount": {"email": "a@b.example"}},
    )
    _json(
        _app() / "Claude" / "claude_desktop_config.json",
        {"mcpServers": {"desk": {"command": "desk-mcp", "env": {"K": SECRET}}}, "theme": "x"},
    )
    _json(_home() / ".cursor" / "mcp.json", {"mcpServers": {"cur": {"command": "cur-mcp"}}})
    _write(
        _app() / "Code" / "User" / "mcp.json",
        '{\n  // VS Code allows comments\n  "inputs": [{"id": "tok", "type": "promptString",'
        ' "password": true}],\n  "servers": {"vs": {"type": "stdio", "command": "vs-mcp",'
        ' "env": {"VS_TOKEN": "${input:tok}", "HOME_DIR": "${env:HOME}"}},},\n}\n',
    )
    _json(
        _home() / ".copilot" / "mcp-config.json",
        {"mcpServers": {"cop": {"type": "http", "url": "https://copilot.example.com/mcp"}}},
    )
    _json(
        _app() / "devin" / "mcp_config.json",
        {
            "mcpServers": {
                "wind": {
                    "serverUrl": "https://wind.example.com/mcp",
                    "headers": {"Authorization": "Bearer ${env:WIND_TOKEN}"},
                }
            }
        },
    )
    _json(
        _home() / ".gemini" / "settings.json",
        {
            "theme": "dark",
            "mcpServers": {
                "gem": {
                    "httpUrl": "https://gem.example.com/mcp",
                    "headers": {"X-Key": HEADER_SECRET},
                },
                "gem-sse": {"url": "https://gem.example.com/sse"},
                "gem-cmd": {"command": "gem-mcp", "env": {"GEM_KEY": "$GEM_KEY"}},
            },
        },
    )
    _write(_home() / ".codex" / "config.toml", CODEX_TOML)


def test_every_tool_s_user_file_is_read_and_tagged(tmp_path):
    _every_tool()
    found = {s.name: s for s in external.read(str(tmp_path))}
    tools = {name: s.tool for name, s in found.items()}
    assert tools == {
        "cc": "claude-code",
        "desk": "claude-desktop",
        "cur": "cursor",
        "vs": "vscode",
        "cop": "vscode",
        "wind": "windsurf",
        "gem": "gemini",
        "gem-sse": "gemini",
        "gem-cmd": "gemini",
        **({"docs": "codex", "remote": "codex"} if READS_CODEX else {}),
    }
    assert all(s.scope == "user" for s in found.values())
    assert found["wind"].kind == "http" and found["wind"].url == "https://wind.example.com/mcp"
    assert found["gem"].kind == "http" and found["gem-sse"].kind == "sse"
    assert found["cop"].kind == "http" and found["cur"].kind == "stdio"
    if READS_CODEX:
        assert found["docs"].env_names == ("DOCS_KEY", "PASSED_THROUGH")
        assert found["remote"].headers == {
            "Authorization": "Bearer ${REMOTE_TOKEN}",
            "X-Team": "${TEAM_ID}",
        }
    assert (
        found["desk"].tool_label == "Claude Desktop" and found["desk"].ref == "claude-desktop:desk"
    )


def test_the_older_windsurf_file_is_read_too(tmp_path):
    _json(
        _home() / ".codeium" / "windsurf" / "mcp_config.json",
        {"mcpServers": {"old-wind": {"command": "w"}}},
    )
    assert [s.tool for s in external.read(str(tmp_path))] == ["windsurf"]


def test_codex_home_moves_codex_s_file(tmp_path, monkeypatch):
    elsewhere = tmp_path / "codex-home"
    _write(elsewhere / "config.toml", '[mcp_servers.moved]\ncommand = "m"\n')
    default = _write(_home() / ".codex" / "config.toml", '[mcp_servers.default]\ncommand = "d"\n')
    monkeypatch.setenv("CODEX_HOME", str(elsewhere))
    if READS_CODEX:
        assert [s.name for s in external.read(str(tmp_path))] == ["moved"]
        return
    default.unlink()  # the note is about the moved file
    scan = external.scan(str(tmp_path))
    assert scan.servers == [] and "Python 3.11" in scan.notes[0]


def test_codex_is_skipped_with_a_note_on_python_3_10(tmp_path, monkeypatch):
    monkeypatch.setattr(external, "_has_toml", lambda: False)
    assert external.scan(str(tmp_path)).notes == []  # no Codex file, nothing to say
    _write(_home() / ".codex" / "config.toml", CODEX_TOML)
    scan = external.scan(str(tmp_path))
    assert scan.servers == []
    assert scan.notes and "Python 3.11" in scan.notes[0]
    state, buf = _state(tmp_path)
    handle_command("/mcp", state)
    assert "Python 3.11" in buf.getvalue()
    assert "Python 3.11" in " ".join(mcp_view(state)["notes"])


def _case_missing_or_broken(rel, text):
    base = _app() if rel.startswith("APP/") else _home()
    _write(base / rel.removeprefix("APP/"), text)
    assert external.read(str(_home() / "project")) == []


def test_a_broken_or_odd_file_gives_no_servers():
    each_case(
        _case_missing_or_broken,
        "rel, text",
        [
            (".cursor/mcp.json", "{nope"),
            (".cursor/mcp.json", "[1, 2]"),
            (".cursor/mcp.json", '{"mcpServers": ["a"]}'),
            (".cursor/mcp.json", '{"mcpServers": {"x": {"args": ["no command"]}}}'),
            (".cursor/mcp.json", '{"mcpServers": {"x": "npx"}}'),
            ("APP/Code/User/mcp.json", '{"servers": {"x": {"command": 5}}}'),
            (".gemini/settings.json", '{"mcpServers": {"": {"command": "x"}}}'),
            (".codex/config.toml", "[mcp_servers.x\ncommand ="),
            (".codex/config.toml", '[mcp_servers.x]\nargs = ["no command"]\n'),
            ("APP/Claude/claude_desktop_config.json", ""),
        ],
        autouse=("fresh_session",),
    )


def test_no_files_means_no_servers(tmp_path):
    assert external.scan(str(tmp_path)).servers == []


def test_a_file_too_big_is_not_read(tmp_path, monkeypatch):
    _json(_home() / ".cursor" / "mcp.json", {"mcpServers": {"cur": {"command": "c"}}})
    monkeypatch.setattr(external, "MAX_FILE_BYTES", 10)
    assert external.read(str(tmp_path)) == []


def test_comments_and_trailing_commas_are_read_but_strings_are_kept():
    text = '{"a": "http://x//y", /* c */ "b": [1, 2,], // end\n "c": "/*kept*/",}'
    assert json.loads(external._strip_jsonc(text)) == {
        "a": "http://x//y",
        "b": [1, 2],
        "c": "/*kept*/",
    }


def test_no_value_reaches_mcp_or_the_list_message(tmp_path):
    _every_tool()
    state, buf = _state(tmp_path)
    handle_command("/mcp", state)
    out = buf.getvalue()
    message = json.dumps(mcp_view(state))
    for shown in (out, message):
        for value in (SECRET, HEADER_SECRET, "a@b.example", "oauthAccount", "theme"):
            assert value not in shown
    assert "Found in other tools" in out
    for label in ("Claude Code", "Claude Desktop", "Cursor", "VS Code", "Windsurf", "Gemini"):
        assert label in out
    assert "Codex" in out


def test_the_list_message_names_each_row_s_tools_and_its_ref(tmp_path):
    _json(_home() / ".cursor" / "mcp.json", {"mcpServers": {"pg": {"command": "pg-mcp"}}})
    _json(
        _app() / "Code" / "User" / "mcp.json",
        {"servers": {"postgres": {"command": "pg-mcp"}}},
    )
    state, _ = _state(tmp_path)
    rows = mcp_view(state)["external"]
    shown = ("name", "scope", "kind", "target", "tools", "ref")
    assert [{k: r[k] for k in shown} for r in rows] == [
        {
            "name": "pg",
            "scope": "user",
            "kind": "stdio",
            "target": "pg-mcp",
            "tools": ["Cursor", "VS Code"],
            "ref": "cursor:pg",
        }
    ]


def test_a_server_minnicode_has_says_which_other_tools_have_it(tmp_path):
    _json(_home() / ".cursor" / "mcp.json", {"mcpServers": {"pg": {"command": "pg-mcp"}}})
    _json(_home() / ".gemini" / "settings.json", {"mcpServers": {"pg": {"command": "pg-mcp"}}})
    config_module.USER_CONFIG_PATH.write_text(
        json.dumps({"mcp_servers": {"pg": {"command": "pg-mcp"}}}), encoding="utf-8"
    )
    state, buf = _state(tmp_path)
    handle_command("/mcp", state)
    assert "(also in Cursor, Gemini CLI)" in buf.getvalue()
    view = mcp_view(state)
    assert view["servers"][0]["also_in"] == ["Cursor", "Gemini CLI"]
    assert view["servers"][0]["also_in_claude"] is False
    assert view["external"] == []


PROJECT_FILES = [
    (".mcp.json", "mcpServers", "claude-code"),
    (".cursor/mcp.json", "mcpServers", "cursor"),
    (".vscode/mcp.json", "servers", "vscode"),
    (".gemini/settings.json", "mcpServers", "gemini"),
]


def _case_repo_files_are_shown_never_imported(rel, key, tool, tmp_path):
    _json(tmp_path / rel, {key: {"team": {"command": "team-mcp"}}})
    found = external.read(str(tmp_path))
    assert [(s.name, s.scope, s.tool, s.where) for s in found] == [("team", "project", tool, rel)]
    with pytest.raises(external.ImportRefused, match=rel.replace(".", r"\.")):
        external.import_entry(found[0])
    state, buf = _state(tmp_path)
    handle_command("/mcp", state)
    assert "(this repo)" in buf.getvalue()
    handle_command("/mcp import team", state)
    assert "a file from the repo" in buf.getvalue()
    assert not config_module.USER_CONFIG_PATH.exists()


def test_each_tool_s_repo_file_is_shown_and_never_imported(tmp_path):
    each_case(
        _case_repo_files_are_shown_never_imported,
        "rel, key, tool",
        PROJECT_FILES,
        autouse=("fresh_session",),
        tmp_path=tmp_path,
    )


def test_codex_s_repo_file_is_shown_and_never_imported(tmp_path):
    _write(tmp_path / ".codex" / "config.toml", '[mcp_servers.team]\ncommand = "t"\n')
    found = external.read(str(tmp_path))
    if not READS_CODEX:
        assert found == []
        return
    assert [(s.scope, s.tool) for s in found] == [("project", "codex")]
    with pytest.raises(external.ImportRefused, match="a file from the repo"):
        external.import_entry(found[0])


def test_a_repo_row_stays_apart_from_the_same_server_in_a_user_file(tmp_path):
    _json(tmp_path / ".mcp.json", {"mcpServers": {"pg": {"command": "pg-mcp"}}})
    _json(_home() / ".cursor" / "mcp.json", {"mcpServers": {"pg": {"command": "pg-mcp"}}})
    rows = external.group(external.read(str(tmp_path)))
    assert sorted((r.scope, r.tools) for r in rows) == [
        ("project", ("Claude Code",)),
        ("user", ("Cursor",)),
    ]
    assert external.find(str(tmp_path), "pg").scope == "user"


def test_one_server_in_several_tools_is_one_row(tmp_path):
    for path in (_home() / ".cursor" / "mcp.json", _home() / ".gemini" / "settings.json"):
        _json(path, {"mcpServers": {"gh": {"url": "https://api.example.com/mcp/"}}})
    _json(_home() / ".claude.json", {"mcpServers": {"gh": {"url": "https://api.example.com/mcp"}}})
    rows = external.group(external.read(str(tmp_path)))
    assert len(rows) == 1 and rows[0].tools == ("Claude Code", "Cursor", "Gemini CLI")
    state, buf = _state(tmp_path)
    handle_command("/mcp", state)
    out = buf.getvalue()
    assert out.count("https://api.example.com/mcp") == 1
    assert "Claude Code, Cursor, Gemini CLI" in out


def test_a_name_two_tools_use_differently_needs_the_tool(tmp_path, monkeypatch):
    _json(_home() / ".cursor" / "mcp.json", {"mcpServers": {"db": {"command": "pg-mcp"}}})
    _json(
        _app() / "Code" / "User" / "mcp.json",
        {"servers": {"db": {"command": "mysql-mcp"}}},
    )
    with pytest.raises(external.ImportRefused) as refused:
        external.find(str(tmp_path), "db")
    assert "cursor:db" in str(refused.value) and "vscode:db" in str(refused.value)
    assert external.find(str(tmp_path), "vscode:db").command == "mysql-mcp"
    assert external.find(str(tmp_path), "cursor:db").command == "pg-mcp"
    assert external.find(str(tmp_path), "gemini:db") is None
    state, buf = _state(tmp_path)
    handle_command("/mcp import db", state)
    assert "names different servers" in buf.getvalue()
    assert not config_module.USER_CONFIG_PATH.exists()
    answers = ["MySQL", "y"]
    monkeypatch.setattr("minni_code.safety.ask", lambda console, prompt: answers.pop(0))
    handle_command("/mcp import vscode:db", state)
    saved = json.loads(config_module.USER_CONFIG_PATH.read_text(encoding="utf-8"))
    assert saved["mcp_servers"]["db"]["command"] == "mysql-mcp"
    assert "VS Code's values were not copied" not in buf.getvalue()  # it names no variable


def _case_references(value, kept):
    assert external._reference(value, "VAR") == kept


def test_other_tools_references_become_minnicode_s():
    each_case(
        _case_references,
        "value, kept",
        [
            ("${input:token}", "${VAR}"),
            ("${env:GITHUB_TOKEN}", "${GITHUB_TOKEN}"),
            ("Bearer ${env:WIND_TOKEN}", "Bearer ${WIND_TOKEN}"),
            ("Bearer ${input:tok}", "Bearer ${VAR}"),
            ("$GEM_KEY", "${GEM_KEY}"),
            ("%GEM_KEY%", "${GEM_KEY}"),
            ("$5 off", "${VAR}"),
        ],
        autouse=("fresh_session",),
    )


def test_import_from_vscode_makes_its_inputs_keys_to_fill(tmp_path):
    _every_tool()
    name, entry, names = external.import_entry(external.find(str(tmp_path), "vs"))
    assert name == "vs"
    assert entry["env"] == {"VS_TOKEN": "${VS_TOKEN}", "HOME_DIR": "${HOME}"}
    assert names == ["HOME", "VS_TOKEN"]


def test_import_from_codex_and_windsurf_keeps_variable_names(tmp_path):
    _every_tool()
    docs = external.find(str(tmp_path), "docs")
    if READS_CODEX:
        _, docs, names = external.import_entry(docs)
        assert docs["env"] == {"DOCS_KEY": "${DOCS_KEY}", "PASSED_THROUGH": "${PASSED_THROUGH}"}
        assert SECRET not in json.dumps(docs)
    else:
        assert docs is None
    _, wind, names = external.import_entry(external.find(str(tmp_path), "wind"))
    assert wind == {
        "url": "https://wind.example.com/mcp",
        "headers": {"Authorization": "Bearer ${WIND_TOKEN}"},
    }
    assert names == ["WIND_TOKEN"]


def _case_import_refusals(raw, why):
    _json(_home() / ".cursor" / "mcp.json", {"mcpServers": {"x": raw}})
    with pytest.raises(external.ImportRefused, match=why):
        external.import_entry(external.find(str(_home() / "project"), "x"))


def test_import_refuses_what_minnicode_cannot_fill():
    each_case(
        _case_import_refusals,
        "raw, why",
        [
            ({"command": "x", "args": ["--key", "${input:key}"]}, "filled in by Cursor"),
            ({"command": "x", "args": ["${env:ROOT}"]}, "filled in by Cursor"),
            ({"url": "https://x.example/${input:path}"}, "filled in by Cursor"),
            ({"type": "ws", "url": "wss://x.example/mcp"}, "WebSocket"),
            ({"type": "sse", "url": "https://x.example/sse"}, "SSE"),
            ({"command": "x", "args": ["--token", "abc"]}, "looks like a key"),
        ],
        autouse=("fresh_session",),
    )


def test_a_fleet_or_run_child_reads_no_other_tool(tmp_path, monkeypatch):
    from minni_code.safety import child_rules as rules

    _every_tool()
    _json(tmp_path / ".cursor" / "mcp.json", {"mcpServers": {"team": {"command": "t"}}})
    monkeypatch.setenv(rules.ENV, "1")
    reads = []
    monkeypatch.setattr(external, "_read_text", lambda path: reads.append(path))
    monkeypatch.setattr(config_module, "_read_json", lambda path: reads.append(path) or {})
    assert external.scan(str(tmp_path)).servers == []
    assert reads == []


def test_minnicode_never_writes_another_tool_s_file(tmp_path, monkeypatch):
    _every_tool()
    before = {p: p.read_bytes() for p in _home().rglob("*") if p.is_file()}
    assert len(before) >= 8  # every tool's own file
    answers = ["desk", "y"]
    monkeypatch.setattr("minni_code.safety.ask", lambda console, prompt: answers.pop(0))
    state, _ = _state(tmp_path)
    handle_command("/mcp", state)
    handle_command("/mcp import desk", state)
    after = {p: p.read_bytes() for p in before}
    assert before == after
    saved = json.loads(config_module.USER_CONFIG_PATH.read_text(encoding="utf-8"))
    assert saved["mcp_servers"]["desk"] == {
        "command": "desk-mcp",
        "env": {"K": "${K}"},
        "description": "desk",
    }
