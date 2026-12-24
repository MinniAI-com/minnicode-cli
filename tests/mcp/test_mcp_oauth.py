"""The MCP client, fourth part: OAuth sign-in to a remote server and
where its tokens are kept. The MCP server and its authorization server are one in-process fake
on a real socket (tests/fixtures/mcp_http_fake.py); the "browser" is a thread that follows the
authorization redirect to MinniCode's loopback listener."""

import io
import json
import os
import re
import sys
import threading
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit

import httpx
import pytest
from rich.console import Console

from minni_code.cli.commands import SessionState, handle_command
from minni_code.core import config as config_module
from minni_code.core.config import Config
from minni_code.mcp import oauth, tokens
from minni_code.mcp import servers as mcp
from minni_code.mcp import session as mcp_session
from minni_code.mcp import tools as mcp_tools
from minni_code.mcp.client import McpError
from minni_code.safety import AutoApprove
from tests.cases import each_case

sys.path.insert(0, str(Path(__file__).parent.parent / "fixtures"))
from mcp_http_fake import FakeHttpServer  # noqa: E402


@pytest.fixture(autouse=True)
def fresh_session():
    mcp_session.reset()
    yield
    mcp_session.reset()


@pytest.fixture
def fake():
    server = FakeHttpServer()
    server.oauth = True
    yield server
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


def _query(url: str) -> dict:
    return {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}


@pytest.fixture
def browser(monkeypatch):
    """A browser that signs in at once. `wrong_state_first` sends a forged answer to the
    listener before the real one; `error` answers with an error instead of signing in."""
    opened: list = []
    options = {"wrong_state_first": False, "error": None}

    def open_(url):
        opened.append(url)

        def go():
            if options["error"]:
                asked = _query(url)
                back = (
                    asked["redirect_uri"]
                    + "?"
                    + urlencode({"error": options["error"], "state": asked["state"]})
                )
                httpx.get(back)
                return
            location = httpx.get(url, follow_redirects=False).headers["location"]
            if options["wrong_state_first"]:
                forged = re.sub(r"state=[^&]+", "state=forged", location)
                options["forged_status"] = httpx.get(forged).status_code
            httpx.get(location)

        threading.Thread(target=go, daemon=True).start()
        return True

    monkeypatch.setattr(oauth, "open_browser", open_)
    return opened, options


def _spec(fake, **extra):
    raw = {"url": fake.url, "auth": "oauth", "description": "signs in", **extra}
    return mcp.parse_spec("remote", raw, "user")


def _user_config(fake, **extra):
    raw = {"url": fake.url, "auth": "oauth", "description": "signs in", **extra}
    config_module.USER_CONFIG_PATH.write_text(
        json.dumps({"mcp_servers": {"remote": raw}}), encoding="utf-8"
    )


def _state(root):
    buf = io.StringIO()
    console = Console(file=buf, force_terminal=False, width=400)
    state = SessionState(
        console=console,
        cfg=Config(provider="nvidia", model=None, root=str(root)),
        client=None,
        auto=AutoApprove(),
        messages=[{"role": "system", "content": "s"}],
        session_usage={"input_tokens": 0, "output_tokens": 0},
    )
    return state, buf


def _login(fake, browser, **extra):
    spec = _spec(fake, **extra)
    oauth.login(spec, lambda url: True, timeout=20)
    return spec


# --- configuration ---


def test_auth_oauth_parses_for_a_url():
    spec = mcp.parse_spec("n", {"url": "https://x.example/mcp", "auth": "oauth"}, "user")
    assert spec.auth == "oauth" and spec.client_id == ""


def _case_test_bad_auth_entries_are_refused(raw, why):
    with pytest.raises(mcp.McpConfigError, match=why):
        mcp.parse_spec("n", raw, "user")


def test_bad_auth_entries_are_refused():
    each_case(
        _case_test_bad_auth_entries_are_refused,
        "raw, why",
        [
            ({"url": "https://x.example/mcp", "auth": "basic"}, "auth must be"),
            ({"command": "x", "auth": "oauth"}, "needs a url"),
            ({"url": "https://x.example/mcp", "auth": "oauth", "client_id": 5}, "client_id"),
        ],
        autouse=("fresh_session",),
    )


# --- discovery ---


def test_the_challenge_header_is_read():
    header = 'Bearer resource_metadata="https://x.example/.well-known/r", scope="a b"'
    assert oauth.challenge_params(header) == {
        "resource_metadata": "https://x.example/.well-known/r",
        "scope": "a b",
    }


def test_discovery_follows_the_401_to_the_endpoints(fake):
    with httpx.Client() as http:
        meta = oauth.discover(http, fake.url, oauth.probe(http, fake.url))
    assert meta["token_endpoint"] == f"{fake.base}/as/token"
    assert meta["registration_endpoint"] == f"{fake.base}/as/register"
    assert meta["resource"] == fake.url and meta["scope"] == "read"


def test_a_server_without_resource_metadata_is_its_own_authorization_server(fake, browser):
    fake.legacy = True  # the 2025-03-26 spec, as Atlassian's hosted server still is
    with httpx.Client() as http:
        meta = oauth.discover(http, fake.url, oauth.probe(http, fake.url))
    assert meta["issuer"] == fake.base and meta["resource"] == fake.url
    spec = _login(fake, browser)
    assert oauth.load(spec)["access_token"] == "at-1"


def test_no_metadata_anywhere_is_an_error():
    with httpx.Client() as http, pytest.raises(McpError, match="where to sign in"):
        oauth.discover(http, "http://127.0.0.1:9/mcp", None)


def _case_test_discovery_refuses_an_unsafe_authorization_server(fake, override, why):
    fake.as_meta = override
    with httpx.Client() as http, pytest.raises(McpError, match=why):
        oauth.discover(http, fake.url, oauth.probe(http, fake.url))


def test_discovery_refuses_an_unsafe_authorization_server(fake):
    each_case(
        _case_test_discovery_refuses_an_unsafe_authorization_server,
        "override, why",
        [
            ({"code_challenge_methods_supported": None}, "PKCE"),
            ({"code_challenge_methods_supported": ["plain"]}, "PKCE"),
            ({"issuer": "https://elsewhere.example/as"}, "another issuer"),
            ({"token_endpoint": "http://evil.example/token"}, "token_endpoint"),
            ({"authorization_endpoint": None}, "authorization_endpoint"),
        ],
        fake=fake,
        autouse=("fresh_session",),
    )


def _case_test_the_resource_must_be_this_server(named, ok):
    if ok:
        assert oauth._resource({"resource": named}, "https://x.example/mcp")
    else:
        with pytest.raises(McpError, match="another resource"):
            oauth._resource({"resource": named}, "https://x.example/mcp")


def test_the_resource_must_be_this_server():
    each_case(
        _case_test_the_resource_must_be_this_server,
        "named, ok",
        [
            ("https://x.example/mcp", True),
            ("https://x.example", True),
            ("https://x.example/mcp/", True),
            ("https://other.example/mcp", False),
            ("https://x.example/mcp2", False),
            ("https://x.example/other", False),
        ],
        autouse=("fresh_session",),
    )


# --- sign-in ---


def test_sign_in_registers_uses_pkce_and_binds_the_resource(fake, browser):
    opened, _ = browser
    spec = _login(fake, browser)
    assert len(opened) == 1
    registered = fake.registrations[0]
    assert registered["token_endpoint_auth_method"] == "none"
    assert registered["redirect_uris"][0].startswith("http://127.0.0.1:")
    asked = fake.authorize_params[0]
    assert asked["code_challenge_method"] == "S256" and len(asked["state"]) >= 32
    assert asked["resource"] == fake.url and asked["scope"] == "read"
    assert asked["client_id"] == "client-1"
    form = fake.token_forms[0]
    assert form["grant_type"] == "authorization_code" and form["resource"] == fake.url
    assert "code_verifier" in form and form["code_verifier"] not in asked.values()
    record = oauth.load(spec)
    assert record["access_token"] == "at-1" and record["refresh_token"] == "rt-1"


def test_a_signed_in_server_starts_and_calls_with_its_token(fake, browser):
    spec = _login(fake, browser)
    server = mcp.Server(spec, os.getcwd())
    try:
        server.start(timeout=10)
        result = server.call("echo", {"message": "signed"}, timeout=10)
    finally:
        server.stop()
    assert result["content"][0]["text"] == "Echo: signed"
    session = [r for r in fake.posts() if r["body"].get("id") != "probe"]  # login's own probe
    assert session and all(r["headers"].get("Authorization") == "Bearer at-1" for r in session)


def test_a_configured_client_id_skips_registration(fake, browser):
    _login(fake, browser, client_id="my-app")
    assert fake.registrations == []
    assert fake.authorize_params[0]["client_id"] == "my-app"


def test_no_registration_and_no_client_id_says_what_to_add(fake, browser):
    fake.as_meta = {"registration_endpoint": None}
    with pytest.raises(McpError, match="client_id"):
        _login(fake, browser)
    assert browser[0] == []


def test_a_forged_answer_is_refused_and_the_real_one_still_counts(fake, browser):
    _, options = browser
    options["wrong_state_first"] = True
    spec = _login(fake, browser)
    assert options["forged_status"] == 400
    assert oauth.load(spec)["access_token"] == "at-1"


def test_the_listener_takes_one_answer_with_the_right_state():
    callback = oauth.Callback("expected-state")
    try:
        assert httpx.get(callback.redirect_uri + "?state=nope&code=x").status_code == 400
        assert httpx.get(f"http://127.0.0.1:{callback.port}/other").status_code == 400
        good = httpx.get(callback.redirect_uri + "?state=expected-state&code=c1")
        assert good.status_code == 200
        assert callback.wait(5) == {"state": "expected-state", "code": "c1"}
        again = httpx.get(callback.redirect_uri + "?state=expected-state&code=c2")
        assert again.status_code == 400 and callback.result["code"] == "c1"
        assert callback.refused == 2
    finally:
        callback.close()


def test_the_listener_binds_only_to_loopback():
    callback = oauth.Callback("s")
    try:
        assert callback._httpd.server_address[0] == "127.0.0.1"
    finally:
        callback.close()


def test_declining_opens_no_browser_and_saves_nothing(fake, browser):
    spec = _spec(fake)
    with pytest.raises(oauth.SignInCancelled):
        oauth.login(spec, lambda url: False, timeout=5)
    assert browser[0] == [] and oauth.load(spec) is None


def test_a_refused_sign_in_says_so(fake, browser):
    _, options = browser
    options["error"] = "access_denied"
    with pytest.raises(McpError, match="access_denied"):
        _login(fake, browser)
    assert fake.token_forms == []


def test_no_browser_answer_times_out(fake, monkeypatch):
    monkeypatch.setattr(oauth, "open_browser", lambda url: True)
    with pytest.raises(McpError, match="no answer from the browser"):
        oauth.login(_spec(fake), lambda url: True, timeout=1)


# --- tokens in use ---


def test_an_expiring_token_is_refreshed_before_use(fake, browser):
    fake.expires_in = 30  # inside the refresh margin
    spec = _login(fake, browser)
    auth = oauth.Auth(spec)
    assert auth.token() == "at-2"
    assert fake.token_forms[-1]["grant_type"] == "refresh_token"
    assert fake.token_forms[-1]["refresh_token"] == "rt-1"
    assert fake.token_forms[-1]["resource"] == fake.url
    assert oauth.load(spec)["refresh_token"] == "rt-2"


def test_a_rejected_token_is_refreshed_once_mid_session(fake, browser):
    spec = _login(fake, browser)
    server = mcp.Server(spec, os.getcwd())
    try:
        server.start(timeout=10)
        fake.valid_tokens.clear()  # the server revoked at-1
        result = server.call("echo", {"message": "again"}, timeout=10)
    finally:
        server.stop()
    assert result["content"][0]["text"] == "Echo: again"
    assert oauth.load(spec)["access_token"] == "at-2"


def test_a_failed_refresh_asks_to_sign_in_again(fake, browser):
    spec = _login(fake, browser)
    server = mcp.Server(spec, os.getcwd())
    try:
        server.start(timeout=10)
        fake.valid_tokens.clear()
        fake.refresh_ok = False
        with pytest.raises(McpError, match="/mcp login remote"):
            server.call("echo", {"message": "x"}, timeout=10)
    finally:
        server.stop()


def test_starting_without_a_sign_in_is_signed_out(fake):
    server = mcp.Server(_spec(fake), os.getcwd())
    with pytest.raises(oauth.NeedsSignIn, match="/mcp login remote"):
        server.start(timeout=10)
    assert server.state == "signed out" and fake.requests == []


def test_a_sign_in_saved_for_another_url_is_not_used(fake, browser):
    spec = _login(fake, browser)
    moved = mcp.parse_spec("remote", {"url": fake.url + "2", "auth": "oauth"}, "user")
    assert oauth.load(spec) is not None and oauth.load(moved) is None


def test_a_401_without_auth_points_at_oauth(fake):
    server = mcp.Server(mcp.parse_spec("remote", {"url": fake.url}, "user"), os.getcwd())
    with pytest.raises(McpError, match='"auth": "oauth"'):
        server.start(timeout=10)


# --- the model and the commands ---


def _model_call(tmp_path, args):
    console = Console(file=io.StringIO(), force_terminal=False, width=400)
    out = mcp_tools.execute(
        console,
        Config(provider="nvidia", model=None, root=str(tmp_path)),
        AutoApprove(),
        "mcp_tools",
        args,
        set(),
    )
    return out, console.file.getvalue()


def test_the_model_path_asks_before_the_browser_then_lists(tmp_path, fake, browser, answers):
    _user_config(fake)
    script, asked = answers
    script += ["y", "y"]  # connect, then sign in
    out, shown = _model_call(tmp_path, {"server": "remote"})
    assert "Sign in to remote in your browser?" in asked[1]
    assert "echo" in out and "Signed in to remote" in shown
    assert "If no browser opens, visit:" in shown


def test_the_model_path_declined_sign_in_opens_nothing(tmp_path, fake, browser, answers):
    _user_config(fake)
    script, _ = answers
    script += ["y", "n"]
    out, _ = _model_call(tmp_path, {"server": "remote"})
    assert out == mcp_tools.DECLINED and browser[0] == []


def test_mcp_login_and_logout(tmp_path, fake, browser):
    _user_config(fake)
    state, buf = _state(tmp_path)
    handle_command("/mcp", state)
    assert "signed out" in buf.getvalue()
    handle_command("/mcp login remote", state)
    out = buf.getvalue()
    assert "Signed in to remote" in out and f"{fake.base}/as/authorize" in out
    assert "readable only by you" in out  # the file fallback said once
    spec = state.mcp.server("remote").spec
    assert oauth.load(spec) is not None
    handle_command("/mcp logout remote", state)
    assert oauth.load(spec) is None and "tokens are deleted" in buf.getvalue()


def test_mcp_login_on_a_server_without_oauth_says_so(tmp_path, fake):
    config_module.USER_CONFIG_PATH.write_text(
        json.dumps({"mcp_servers": {"plain": {"url": fake.url}}}), encoding="utf-8"
    )
    state, buf = _state(tmp_path)
    handle_command("/mcp login plain", state)
    assert "does not sign in through the browser" in buf.getvalue()


# --- the token store ---


def test_the_file_store_is_owner_only_and_in_the_home(isolated_home):
    store = tokens.store()
    assert store.system is None  # MINNI_CODE_TOKEN_STORE=file in tests
    store.put("mcp/x", "value-1")
    assert store.get("mcp/x") == "value-1"
    assert tokens.file_path() == Path(isolated_home) / "mcp" / "tokens.json"
    assert "readable only by you" in store.notice
    store.delete("mcp/x")
    assert store.get("mcp/x") is None


class _Broken:
    where = "a broken store"

    def put(self, key, value):
        raise tokens.StoreError("no")

    def get(self, key):
        raise tokens.StoreError("no")

    def delete(self, key):
        raise tokens.StoreError("no")


def test_a_store_that_fails_falls_back_to_the_file_and_says_so():
    store = tokens.TokenStore(_Broken())
    store.put("mcp/y", "v")
    assert store.get("mcp/y") == "v" and store.notice
    store.delete("mcp/y")
    assert store.get("mcp/y") is None


def test_a_working_store_keeps_nothing_in_the_file():
    class Memory:
        where = "memory"

        def __init__(self):
            self.data = {}

        def put(self, key, value):
            self.data[key] = value

        def get(self, key):
            return self.data.get(key)

        def delete(self, key):
            self.data.pop(key, None)

    store = tokens.TokenStore(Memory())
    store.file.put("mcp/z", "old")
    store.put("mcp/z", "new")
    assert store.get("mcp/z") == "new" and store.file.get("mcp/z") is None
    assert store.notice is None


def test_the_keychain_gets_the_value_on_stdin_never_in_argv(monkeypatch):
    calls = []

    def run(argv, stdin=""):
        calls.append((argv, stdin))
        return 0, "secret-value\n"

    monkeypatch.setattr(tokens, "_run", run)
    keychain = tokens._Keychain()
    keychain.put("mcp/k", "secret-value")
    # put first clears old parts and reads the value back, so the write is not the
    # first call; no call ever carries the value in argv.
    writes = [stdin for argv, stdin in calls if argv == ["security", "-i"]]
    assert len(writes) == 1 and "secret-value".encode().hex() in writes[0]
    assert all("secret-value" not in " ".join(argv) for argv, _ in calls)
    assert keychain.get("mcp/k") == "secret-value"


def test_the_secret_service_gets_the_value_on_stdin(monkeypatch):
    calls = []
    monkeypatch.setattr(
        tokens, "_run", lambda argv, stdin="": calls.append((argv, stdin)) or (0, "")
    )
    tokens._SecretService().put("mcp/k", "secret-value")
    argv, stdin = calls[0]
    assert argv[:2] == ["secret-tool", "store"] and stdin == "secret-value"
    assert "secret-value" not in " ".join(argv)


def _case_test_windows_credential_manager_round_trip(size):
    store = tokens._Windows()
    key = f"test/{os.getpid()}-{size}"
    value = "x" * size
    try:
        store.put(key, value)
        assert store.get(key) == value
    finally:
        store.delete(key)
    assert store.get(key) is None


@pytest.mark.skipif(
    sys.platform != "win32" or os.environ.get("MINNI_TEST_CREDENTIAL_STORE") != "1",
    reason="writes to the real Windows Credential Manager; set MINNI_TEST_CREDENTIAL_STORE=1",
)
def test_windows_credential_manager_round_trip():
    each_case(
        _case_test_windows_credential_manager_round_trip,
        "size",
        [100, 7000],
        autouse=("fresh_session",),
    )
