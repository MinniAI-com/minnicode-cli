"""The MCP client, third part: remote servers over streamable HTTP,
the https and redirect rules, header tokens, Claude Code's server list read-only, /mcp import,
`minnicode mcp list --json` and a shared localhost server. Every HTTP server here is a real
socket in process (tests/fixtures/mcp_http_fake.py)."""

import io
import json
import os
import sys
import time
from pathlib import Path

import pytest
from rich.console import Console

from minni_code.cli.commands import DESCRIBE_EXAMPLE, SessionState, handle_command
from minni_code.core import config as config_module
from minni_code.core.config import Config
from minni_code.mcp import external
from minni_code.mcp import servers as mcp
from minni_code.mcp import session as mcp_session
from minni_code.mcp import tools as mcp_tools
from minni_code.mcp.client import McpError
from minni_code.safety import AutoApprove
from tests.cases import each_case

sys.path.insert(0, str(Path(__file__).parent.parent / "fixtures"))
from mcp_http_fake import SESSION, FakeHttpServer  # noqa: E402


@pytest.fixture(autouse=True)
def fresh_session():
    mcp_session.reset()
    yield
    mcp_session.reset()


@pytest.fixture
def fake():
    made = []

    def make(mode="json"):
        server = FakeHttpServer(mode)
        made.append(server)
        return server

    yield make
    for server in made:
        server.close()


@pytest.fixture
def answers(monkeypatch):
    script: list = []
    asked: list = []

    def ask(console, prompt):
        asked.append(prompt)
        if not script:
            raise AssertionError(f"unexpected prompt: {prompt}")
        return script.pop(0)

    monkeypatch.setattr("minni_code.safety.ask", ask)
    return script, asked


def _user_config(servers, **other):
    path = config_module.USER_CONFIG_PATH
    path.write_text(json.dumps({"mcp_servers": servers, **other}), encoding="utf-8")
    return path


def _server(url, **extra):
    spec = mcp.parse_spec("remote", {"url": url, "description": "a remote fake", **extra}, "user")
    return mcp.Server(spec, os.getcwd())


def _state(root):
    buf = io.StringIO()
    console = Console(file=buf, force_terminal=False, width=200)
    state = SessionState(
        console=console,
        cfg=Config(provider="nvidia", model=None, root=str(root)),
        client=None,
        auto=AutoApprove(),
        messages=[{"role": "system", "content": "s"}],
        session_usage={"input_tokens": 0, "output_tokens": 0},
    )
    return state, buf


# --- the URL rules ---


def _case_test_https_and_local_http_are_accepted(url):
    assert mcp.parse_spec("r", {"url": url}, "user").kind == "http"


def test_https_and_local_http_are_accepted():
    each_case(
        _case_test_https_and_local_http_are_accepted,
        "url",
        [
            "https://mcp.example.com/mcp",
            "http://localhost:8931/mcp",
            "http://127.0.0.1:8931/mcp",
            "http://[::1]:8931/mcp",
        ],
        autouse=("fresh_session",),
    )


def _case_test_other_urls_are_refused(url, why):
    with pytest.raises(mcp.McpConfigError, match=why):
        mcp.parse_spec("r", {"url": url}, "user")


def test_other_urls_are_refused():
    each_case(
        _case_test_other_urls_are_refused,
        "url, why",
        [
            ("http://mcp.example.com/mcp", "https"),
            ("http://10.0.0.5/mcp", "https"),
            ("ftp://mcp.example.com/", "http or https"),
            ("https:///mcp", "http or https"),
            ("https://user:pw@mcp.example.com/mcp", "user name or password"),
        ],
        autouse=("fresh_session",),
    )


# --- streamable HTTP ---


def test_an_http_server_starts_lists_and_calls(fake):
    srv = fake()
    server = _server(srv.url)
    try:
        server.start(timeout=10)
        assert server.state == "running" and server.proc is None
        assert [t["name"] for t in server.tools] == ["echo", "headers"]
        result = server.call("echo", {"message": "hi"}, timeout=10)
        assert result["content"][0]["text"] == "Echo: hi"
    finally:
        server.stop()


def test_the_session_id_and_protocol_version_follow_the_handshake(fake):
    srv = fake()
    server = _server(srv.url)
    try:
        server.start(timeout=10)
        server.call("echo", {"message": "x"}, timeout=10)
    finally:
        server.stop()
    first, *rest = srv.posts()
    assert first["body"]["method"] == "initialize"
    assert "Mcp-Session-Id" not in first["headers"]
    assert "MCP-Protocol-Version" not in first["headers"]
    assert rest and all(r["headers"].get("Mcp-Session-Id") == SESSION for r in rest)
    assert all(r["headers"].get("MCP-Protocol-Version") == mcp.PROTOCOL_VERSION for r in rest)
    assert all("text/event-stream" in r["headers"].get("Accept", "") for r in srv.posts())


def test_stop_ends_the_session_on_the_server(fake):
    srv = fake()
    server = _server(srv.url)
    server.start(timeout=10)
    server.stop()
    deletes = [r for r in srv.requests if r["method"] == "DELETE"]
    assert deletes and deletes[0]["headers"].get("Mcp-Session-Id") == SESSION
    assert server.state == "not started"


def test_an_event_stream_answer_is_read_and_a_ping_in_it_answered(fake):
    srv = fake("sse")
    server = _server(srv.url)
    try:
        server.start(timeout=10)
        result = server.call("echo", {"message": "streamed"}, timeout=10)
        assert result["content"][0]["text"] == "Echo: streamed"
    finally:
        server.stop()
    replies = [r["body"] for r in srv.posts() if r["body"].get("id") == "srv-1"]
    assert replies and replies[0].get("result") == {}


def test_a_header_token_is_filled_from_the_environment(fake, monkeypatch):
    monkeypatch.setenv("FAKE_MCP_TOKEN", "tok-123456")
    srv = fake()
    server = _server(srv.url, headers={"Authorization": "Bearer ${FAKE_MCP_TOKEN}"})
    try:
        server.start(timeout=10)
    finally:
        server.stop()
    assert all(r["headers"].get("Authorization") == "Bearer tok-123456" for r in srv.posts())


def test_an_unset_header_variable_fails_by_name(fake, monkeypatch):
    monkeypatch.delenv("FAKE_MCP_TOKEN", raising=False)
    srv = fake()
    server = _server(srv.url, headers={"Authorization": "Bearer ${FAKE_MCP_TOKEN}"})
    with pytest.raises(McpError, match="FAKE_MCP_TOKEN"):
        server.start(timeout=10)
    assert srv.requests == [] and server.state == "failed"


def test_a_header_value_with_a_line_break_is_refused(fake, monkeypatch):
    monkeypatch.setenv("FAKE_MCP_TOKEN", "a\r\nX-Evil: 1")
    srv = fake()
    server = _server(srv.url, headers={"Authorization": "${FAKE_MCP_TOKEN}"})
    with pytest.raises(McpError, match="line break"):
        server.start(timeout=10)
    assert srv.requests == []


def test_a_redirect_to_another_host_is_refused_and_gets_nothing(fake, monkeypatch):
    monkeypatch.setenv("FAKE_MCP_TOKEN", "tok-123456")
    srv, other = fake(), fake()
    srv.redirect = other.url.replace("127.0.0.1", "localhost")
    server = _server(srv.url, headers={"Authorization": "Bearer ${FAKE_MCP_TOKEN}"})
    with pytest.raises(McpError, match="another address") as caught:
        server.start(timeout=10)
    assert other.requests == []
    assert "tok-123456" not in str(caught.value)


def test_a_redirect_on_the_same_origin_is_followed(fake):
    srv = fake()
    srv.redirect = srv.url + "2"
    server = _server(srv.url)
    try:
        server.start(timeout=10)
        assert server.state == "running"
    finally:
        server.stop()
    assert any(r["path"] == "/mcp2" for r in srv.posts())


def test_a_refused_credential_says_so_without_the_token(fake, monkeypatch):
    monkeypatch.setenv("FAKE_MCP_TOKEN", "tok-123456")
    srv = fake()
    srv.status = 401
    server = _server(srv.url, headers={"Authorization": "Bearer ${FAKE_MCP_TOKEN}"})
    with pytest.raises(McpError, match="401") as caught:
        server.start(timeout=10)
    assert "tok-123456" not in str(caught.value) and server.state == "failed"


def test_a_server_error_is_reported_with_its_status(fake):
    srv = fake()
    srv.status = 500
    with pytest.raises(McpError, match="500"):
        _server(srv.url).start(timeout=10)


def test_an_http_server_that_speaks_only_a_newer_revision_is_named_as_one(fake):
    # It read "the server answered HTTP 400 (... Unsupported protocol version ...)".
    srv = fake()
    srv.status = 400
    data = {"supported": ["2026-07-28"], "requested": "2025-11-25"}
    error = {"code": -32022, "message": "Unsupported protocol version", "data": data}
    srv.error = {"jsonrpc": "2.0", "id": 1, "error": error}
    with pytest.raises(McpError, match="speaks only MCP revision 2026-07-28, and MinniCode"):
        _server(srv.url).start(timeout=10)


def test_a_lost_session_fails_the_server(fake):
    srv = fake()
    server = _server(srv.url)
    try:
        server.start(timeout=10)
        srv.expire_after = srv.answered
        with pytest.raises(McpError, match="ended the session"):
            server.call("echo", {"message": "x"}, timeout=10)
        assert server.state == "failed"
    finally:
        server.stop()


def test_an_answer_that_is_not_json_is_an_error(fake):
    srv = fake()
    srv.content_type = "text/html"
    with pytest.raises(McpError, match="text/html"):
        _server(srv.url).start(timeout=10)


def test_an_unreachable_server_is_an_error():
    with pytest.raises(McpError, match="could not reach"):
        _server("http://127.0.0.1:9/mcp").start(timeout=5)


def test_esc_against_a_hung_server_returns_at_once():
    import threading
    import time

    import httpx

    from minni_code.mcp.http import HttpTransport

    release = threading.Event()
    seen: list = []

    def handler(request):
        seen.append(json.loads(request.content)["method"])
        release.wait(20)  # the server never answers, not even the cancel
        return httpx.Response(202)

    transport = HttpTransport(
        "https://mcp.example.com/mcp",
        {},
        "remote",
        None,
        lambda reason: None,
        http=httpx.Client(transport=httpx.MockTransport(handler)),
    )

    class Esc(Exception):
        pass

    def poll():
        if seen:
            raise Esc()

    began = time.monotonic()
    try:
        with pytest.raises(Esc):
            transport.connection.request("tools/call", {"name": "slow"}, timeout=30, poll=poll)
        assert time.monotonic() - began < 5
    finally:
        release.set()


def test_text_that_is_not_valid_unicode_is_a_clean_refusal_over_http(fake):
    srv = fake()
    server = _server(srv.url).start(timeout=10)
    try:
        with pytest.raises(McpError, match="not valid Unicode"):
            server.call("echo", {"message": "\ud800"}, timeout=10)
        with pytest.raises(McpError, match="not valid Unicode"):
            server.transport.connection.notify("notifications/x", {"t": "\ud800"})
    finally:
        server.stop()


def test_the_start_preview_of_an_http_server_names_the_url_and_header_names(fake, answers):
    srv = fake()
    _user_config(
        {"remote": {"url": srv.url, "headers": {"X-Api-Key": "${FAKE_MCP_TOKEN}"}}},
    )
    script, asked = answers
    script.append("n")
    console = Console(file=io.StringIO(), force_terminal=False, width=200)
    buf = console.file
    out = mcp_tools.execute(
        console,
        Config(provider="nvidia", model=None, root=os.getcwd()),
        AutoApprove(),
        "mcp_tools",
        {"server": "remote"},
        set(),
    )
    text = buf.getvalue()
    assert "Connect to MCP server remote" in text and srv.url in text
    assert "X-Api-Key" in text and srv.requests == []
    assert out == mcp_tools.DECLINED


# --- Claude Code's server list ---

CLAUDE_TOKEN = "ghp_" + "a" * 36
ARG_TOKEN = "sk-" + "b" * 24
ENV_SECRET = "secret-value-1"


def _claude_files(home, root):
    data = {
        "numStartups": 3,
        "oauthAccount": {"emailAddress": "someone@example.com"},
        "mcpServers": {
            "github": {
                "type": "http",
                "url": "https://api.githubcopilot.com/mcp/",
                "headers": {"Authorization": f"Bearer {CLAUDE_TOKEN}"},
            },
            "fs": {
                "type": "stdio",
                "command": "npx",
                "args": ["-y", "@modelcontextprotocol/server-filesystem"],
                "env": {"FS_KEY": ENV_SECRET, "FS_ROOT": "${HOME_DIR}"},
            },
            "old": {"type": "sse", "url": "https://old.example.com/sse"},
            "My_Server": {"command": "mine"},
        },
        "projects": {
            str(root).replace("\\", "/"): {
                "mcpServers": {"pg": {"command": "pg-mcp", "args": ["--token", ARG_TOKEN]}}
            },
            "C:/elsewhere": {"mcpServers": {"not-this-project": {"command": "no"}}},
        },
    }
    path = Path(home) / ".claude.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    (Path(root) / ".mcp.json").write_text(
        json.dumps({"mcpServers": {"team": {"command": "team-mcp"}}}), encoding="utf-8"
    )
    return path


def test_claude_code_servers_are_read_with_their_scope(tmp_path, isolated_home):
    _claude_files(isolated_home, tmp_path)
    found = {s.name: s for s in external.read(str(tmp_path))}
    assert set(found) == {"github", "fs", "old", "My_Server", "pg", "team"}
    assert found["github"].scope == "user" and found["github"].kind == "http"
    assert found["old"].kind == "sse"
    assert found["pg"].scope == "local" and found["team"].scope == "project"
    assert found["fs"].env_names == ("FS_KEY", "FS_ROOT")
    assert found["github"].header_names == ("Authorization",)


def test_no_claude_code_file_means_no_servers(tmp_path):
    assert external.read(str(tmp_path)) == []


def test_a_broken_claude_code_file_means_no_servers(tmp_path, isolated_home):
    (Path(isolated_home) / ".claude.json").write_text("{nope", encoding="utf-8")
    assert external.read(str(tmp_path)) == []


def test_mcp_marks_shared_servers_and_lists_claude_only_ones_without_values(
    tmp_path, isolated_home
):
    _claude_files(isolated_home, tmp_path)
    _user_config({"gh": {"url": "https://api.githubcopilot.com/mcp/"}})
    state, buf = _state(tmp_path)
    handle_command("/mcp", state)
    out = buf.getvalue()
    assert "also in Claude Code" in out
    assert "Found in other tools" in out and "pg" in out and "team" in out
    assert "not-this-project" not in out
    for secret in (CLAUDE_TOKEN, ARG_TOKEN, ENV_SECRET, "someone@example.com"):
        assert secret not in out


def test_import_copies_a_server_with_values_turned_into_references(
    tmp_path, isolated_home, answers
):
    _claude_files(isolated_home, tmp_path)
    _user_config({}, theme="dark")
    script, asked = answers
    script += ["the local files", "y"]
    state, buf = _state(tmp_path)
    handle_command("/mcp import fs", state)
    saved = json.loads(config_module.USER_CONFIG_PATH.read_text(encoding="utf-8"))
    entry = saved["mcp_servers"]["fs"]
    assert entry["command"] == "npx" and entry["description"] == "the local files"
    assert entry["env"] == {"FS_KEY": "${FS_KEY}", "FS_ROOT": "${HOME_DIR}"}
    assert saved["theme"] == "dark"
    out = buf.getvalue()
    assert asked[0] == "Description: "
    assert "Describe the fs MCP server in one line: it is all the model sees" in out
    assert DESCRIBE_EXAMPLE in out
    assert ENV_SECRET not in out and ENV_SECRET not in json.dumps(saved)
    assert "FS_KEY" in out  # the variable the user now sets
    assert mcp_session.registry(str(tmp_path)).server("fs").spec.description == "the local files"


def test_import_keeps_the_scheme_of_an_authorization_header(tmp_path, isolated_home, answers):
    _claude_files(isolated_home, tmp_path)
    script, _ = answers
    script += ["GitHub issues", "y"]
    state, _ = _state(tmp_path)
    handle_command("/mcp import github", state)
    saved = json.loads(config_module.USER_CONFIG_PATH.read_text(encoding="utf-8"))
    assert saved["mcp_servers"]["github"]["headers"] == {"Authorization": "Bearer ${GITHUB_TOKEN}"}


def test_import_renames_a_claude_name_to_a_slug(tmp_path, isolated_home, answers):
    _claude_files(isolated_home, tmp_path)
    script, _ = answers
    script += ["mine", "y"]
    state, _ = _state(tmp_path)
    handle_command("/mcp import My_Server", state)
    saved = json.loads(config_module.USER_CONFIG_PATH.read_text(encoding="utf-8"))
    assert "my-server" in saved["mcp_servers"]


def test_import_declined_writes_nothing(tmp_path, isolated_home, answers):
    _claude_files(isolated_home, tmp_path)
    script, _ = answers
    script += ["files", "n"]
    state, _ = _state(tmp_path)
    handle_command("/mcp import fs", state)
    assert not config_module.USER_CONFIG_PATH.exists()


def _case_import_refusals(name, why, tmp_path, answers):
    _claude_files(external.HOME, tmp_path)
    state, buf = _state(tmp_path)
    handle_command(f"/mcp import {name}", state)
    out = buf.getvalue()
    assert why in out and ARG_TOKEN not in out
    assert not config_module.USER_CONFIG_PATH.exists()


def test_import_refusals(tmp_path, answers):
    each_case(
        _case_import_refusals,
        "name, why",
        [
            ("pg", "looks like a key"),
            ("team", ".mcp.json"),
            ("old", "SSE"),
            ("nothing", "None of your other AI tools has a server called nothing"),
        ],
        tmp_path=tmp_path,
        answers=answers,
        autouse=("fresh_session",),
    )


# --- minnicode mcp list --json ---


def test_mcp_list_json_names_servers_and_variable_names_only(tmp_path, monkeypatch, capsys):
    from minni_code.mcp import cli

    _user_config(
        {
            "jira": {
                "command": "jira-mcp",
                "env": {"JIRA_TOKEN": "literal-secret-value"},
                "description": "Jira",
            },
            "gh": {"url": "https://api.githubcopilot.com/mcp/", "headers": {"A": "B"}},
        }
    )
    monkeypatch.chdir(tmp_path)
    assert cli.main(["list", "--json"]) == 0
    out = capsys.readouterr().out
    data = json.loads(out)
    by_name = {s["name"]: s for s in data["servers"]}
    assert by_name["jira"]["kind"] == "stdio" and by_name["jira"]["command"] == "jira-mcp"
    assert by_name["jira"]["env"] == ["JIRA_TOKEN"] and by_name["jira"]["description"] == "Jira"
    assert by_name["gh"]["url"] == "https://api.githubcopilot.com/mcp/"
    assert by_name["gh"]["headers"] == ["A"]
    assert "literal-secret-value" not in out


def test_mcp_list_without_json_is_readable(tmp_path, monkeypatch, capsys):
    from minni_code.mcp import cli

    _user_config({"jira": {"command": "jira-mcp", "description": "Jira"}})
    monkeypatch.chdir(tmp_path)
    assert cli.main(["list"]) == 0
    assert "jira" in capsys.readouterr().out


def test_mcp_cli_rejects_an_unknown_command(capsys):
    from minni_code.mcp import cli

    assert cli.main(["frobnicate"]) == 2


# --- a localhost server shared with Claude Code ---


def test_mcp_shows_a_localhost_server_that_already_answers(tmp_path, fake):
    srv = fake()
    _user_config({"shared": {"url": srv.url, "description": "shared"}})
    state, buf = _state(tmp_path)
    handle_command("/mcp", state)
    assert f"answering on 127.0.0.1:{srv.port}" in buf.getvalue()
    assert srv.requests == []  # a port probe, no MCP request


# --- masking and references ---


def _case_test_credential_arguments_are_hidden(args, shown):
    assert external.mask_args(args) == shown


def test_credential_arguments_are_hidden():
    each_case(
        _case_test_credential_arguments_are_hidden,
        "args, shown",
        [
            (["-y", "pkg"], ["-y", "pkg"]),
            (["--token", "abc123"], ["--token", "[hidden]"]),
            (["--api-key=abc123"], ["--api-key=[hidden]"]),
            (["--max-tokens", "500"], ["--max-tokens", "500"]),
            (["sk-" + "c" * 24], ["[hidden]"]),
        ],
        autouse=("fresh_session",),
    )


KEY = "s3cr3tVALUE99x"
SHOWN_ARGS = [
    ([f"postgres://app:{KEY}@db.example/x"], ["postgres://app:[hidden]@db.example/x"]),
    (["--dsn", f"https://{KEY}@sentry.example/1"], ["--dsn", "https://[hidden]@sentry.example/1"]),
    (["-e", f"API_KEY={KEY}"], ["-e", "API_KEY=[hidden]"]),
    ([f"Server=db;User=app;Password={KEY}"], ["Server=db;User=app;Password=[hidden]"]),
    (["--secret-key", KEY], ["--secret-key", "[hidden]"]),
    (["--pat", KEY, "--port", "80"], ["--pat", "[hidden]", "--port", "80"]),
    (["--no-key", "--port=80"], ["--no-key", "--port=80"]),
    (["-y", "@scope/pkg@1.2.3", "C:/x", "a=b"], ["-y", "@scope/pkg@1.2.3", "C:/x", "a=b"]),
    # A password that is not written as an address asks, up to the last `@` before the host.
    (["postgres://u:p@ss@host/db"], ["postgres://u:[hidden]@host/db"]),
    (["postgres://u:p/ss@host/db"], ["postgres://u:[hidden]@host/db"]),
    (["postgres://u:p@s/s@host/db"], ["postgres://u:[hidden]"]),
    (["postgres://u:12/ss@host/db"], ["postgres://u:[hidden]"]),
    (["redis://:p w@h:1/0"], ["redis://:[hidden]@h:1/0"]),
    (["https://evil.example:80/@good.example"], ["https://evil.example:80/@good.example"]),
    (["git+https://k@h.example/o/r@v1"], ["git+https://[hidden]@h.example/o/r@v1"]),
    # A connection string's value goes to its `;`.
    (["Password=hunter 2;"], ["Password=[hidden];"]),
    (["Server=db;Password=a 'b;c' d;Port=1"], ["Server=db;Password=[hidden];Port=1"]),
    (["x=1;Shared Access Key=ab==;y=2"], ["x=1;Shared Access Key=[hidden];y=2"]),
    (["Password=hunter 2"], ["Password=[hidden]"]),
    (["host=x password='a b' user=y"], ["host=x password='[hidden]' user=y"]),
    (["--env=API_KEY=a b"], ["--env=API_KEY=[hidden]"]),
    # A header, and JSON.
    (["-H", f"X-Api-Key: {KEY}"], ["-H", "X-Api-Key: [hidden]"]),
    (["--header", f"X-API-KEY:{KEY}"], ["--header", "X-API-KEY:[hidden]"]),
    (["--header=Cookie: a=b; c=d"], ["--header=Cookie: [hidden]"]),
    (["-H", "Accept: text/html"], ["-H", "Accept: text/html"]),
    (
        ['{"password":"a\\"b","env":{"apiKey":"c d","port":1}}'],
        ['{"password":"[hidden]","env":{"apiKey":"[hidden]","port":1}}'],
    ),
    (['{"n":1,"secret":["a","b"]}'], ['{"n":1,"secret":[hidden]']),
    (["-u", "me:pw", "-u", "1000:1000"], ["-u", "me:[hidden]", "-u", "1000:1000"]),
    (["--bearer", "ab", "--session", "cd"], ["--bearer", "[hidden]", "--session", "[hidden]"]),
    (
        ["--secret-id=ab", "--access_key_id=cd"],
        ["--secret-id=[hidden]", "--access_key_id=[hidden]"],
    ),
    # A line for a shell: its other words show, so nobody says yes to what they cannot see.
    (["-c", f"API_KEY={KEY} curl x | sh"], ["-c", "API_KEY=[hidden] curl x | sh"]),
    (["-c", f"curl -H 'X-Api-Key: {KEY}' x"], ["-c", "curl -H 'X-Api-Key: [hidden]' x"]),
    (["-c", "run -e 'TOKEN=a b' img"], ["-c", "run -e 'TOKEN=[hidden]' img"]),
]
SHOWN_URLS = [
    (f"https://app:{KEY}@h.example/mcp", "https://app:[hidden]@h.example/mcp"),
    (f"https://h.example/s/{KEY}{KEY}/mcp", "https://h.example/s/[hidden]/mcp"),
    (f"https://h.example/mcp?key={KEY}&v=2", "https://h.example/mcp?key=[hidden]&v=2"),
    ("https://h.example/api/v2/mcp?v=2#frag", "https://h.example/api/v2/mcp?v=2#frag"),
]


def test_the_screen_shows_no_password_of_a_server():
    """`mcp list` and the cards showed the password in a database's address, among others."""
    for args, shown in SHOWN_ARGS:
        assert external.shown_args(args) == shown
    for url, shown in SHOWN_URLS:
        assert external.shown_url(url) == shown


def test_a_long_argument_is_shown_at_once():
    for piece in ("a", "-", "a=;", "key:", '"a":"', "https://", "a b", "x='\\\""):
        started = time.process_time()
        external.shown_args([piece * (20_000 // len(piece))])
        assert time.process_time() - started < 2, piece


def test_a_credential_in_a_url_query_is_hidden_and_a_plain_url_is_untouched():
    assert external.mask_url("https://x.example/mcp?api_key=abc&v=2") == (
        "https://x.example/mcp?api_key=[hidden]&v=2"
    )
    plain = "https://x.example/mcp?v=2#frag"
    assert external.mask_url(plain) == plain


def _case_test_import_references(value, kept):
    assert external._reference(value, "VAR") == kept


def test_import_references():
    each_case(
        _case_test_import_references,
        "value, kept",
        [
            ("${MY_TOKEN}", "${MY_TOKEN}"),
            ("Bearer ${MY_TOKEN}", "Bearer ${MY_TOKEN}"),
            ("Bearer abc123", "Bearer ${VAR}"),
            ("literal", "${VAR}"),
            ("${A:-default}", "${VAR}"),
        ],
        autouse=("fresh_session",),
    )


def _case_test_claude_names_become_slugs(name, slug):
    assert external.slug(name) == slug


def test_claude_names_become_slugs():
    each_case(
        _case_test_claude_names_become_slugs,
        "name, slug",
        [("My_Server", "my-server"), ("a.b c", "a-b-c"), ("--x--", "x"), ("!!", "")],
        autouse=("fresh_session",),
    )


# --- the model over HTTP ---


def test_the_model_calls_an_http_server_after_approval(tmp_path, fake, answers):
    srv = fake("sse")
    _user_config({"remote": {"url": srv.url, "description": "remote"}})
    script, asked = answers
    script += ["y", "y"]  # connect, then the call
    console = Console(file=io.StringIO(), force_terminal=False, width=200)
    cfg = Config(provider="nvidia", model=None, root=str(tmp_path))
    out = mcp_tools.execute(
        console,
        cfg,
        AutoApprove(full_auto=True),
        "mcp_call",
        {"server": "remote", "tool": "echo", "arguments": {"message": "over http"}},
        set(),
    )
    assert "Echo: over http" in out and "=== MCP RESULT remote.echo" in out
    assert len(asked) == 2
