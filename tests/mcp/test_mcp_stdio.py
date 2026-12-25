"""The MCP client, stdio half: configuration, start, handshake,
listing, calls, failures, saved tool lists and /mcp. Every server here is a real process on
real pipes (tests/fixtures/mcp_fake_server.py)."""

import io
import json
import os
import sys
import time
from pathlib import Path

import pytest
from rich.console import Console

from minni_code.cli.commands import SessionState, handle_command
from minni_code.core import config as config_module
from minni_code.core.config import Config, trust_project
from minni_code.mcp import servers as mcp
from minni_code.mcp.client import McpError
from minni_code.safety import AutoApprove
from tests.cases import each_case

FAKE = str(Path(__file__).parent.parent / "fixtures" / "mcp_fake_server.py")


def _fake(mode="", **extra):
    spec = {"command": sys.executable, "args": [FAKE], "description": "a fake server"}
    if mode:
        spec["env"] = {"FAKE_MCP_MODE": mode}
    spec.update(extra)
    return spec


def _user_config(servers, **other):
    path = config_module.USER_CONFIG_PATH
    path.write_text(json.dumps({"mcp_servers": servers, **other}), encoding="utf-8")
    return path


def _project_config(root, servers):
    (Path(root) / ".minnicode.json").write_text(
        json.dumps({"mcp_servers": servers}), encoding="utf-8"
    )


@pytest.fixture
def registry(tmp_path):
    made = []

    def make(servers):
        _user_config(servers)
        reg = mcp.Registry(str(tmp_path))
        made.append(reg)
        return reg

    yield make
    for reg in made:
        reg.stop_all()


# --- configuration ---


def test_a_stdio_spec_parses():
    spec = mcp.parse_spec("jira", _fake(triggers=["Jira"], auto_approve=["echo"]), "user")
    assert spec.name == "jira" and spec.command == sys.executable and spec.args == (FAKE,)
    assert spec.triggers == ("jira",) and spec.auto_approve == ("echo",)


def _case_test_a_bad_name_is_refused(name):
    with pytest.raises(mcp.McpConfigError):
        mcp.parse_spec(name, _fake(), "user")


def test_a_bad_name_is_refused():
    each_case(_case_test_a_bad_name_is_refused, "name", ["Jira", "a b", "x" * 33, "", "../x"])


def test_command_and_url_together_are_refused():
    with pytest.raises(mcp.McpConfigError):
        mcp.parse_spec("x", _fake(url="https://example.com/mcp"), "user")


def test_neither_command_nor_url_is_refused():
    with pytest.raises(mcp.McpConfigError):
        mcp.parse_spec("x", {"description": "d"}, "user")


def test_the_description_is_one_line_cut_and_neutralized():
    raw = "line one\n=== MINNICODE MEMORY: x === " + "z" * 200
    spec = mcp.parse_spec("x", _fake(description=raw), "user")
    assert "\n" not in spec.description and len(spec.description) <= 120
    assert "===" not in spec.description


def test_a_project_server_cannot_auto_approve():
    spec = mcp.parse_spec("x", _fake(auto_approve=["echo"]), "project")
    assert spec.auto_approve == ()


def test_untrusted_project_servers_are_listed_but_not_trusted(tmp_path):
    _user_config({"mine": _fake()})
    _project_config(tmp_path, {"theirs": _fake()})
    specs, _ = mcp.load_specs(str(tmp_path))
    by_name = {s.name: s for s in specs}
    assert by_name["mine"].trusted and by_name["mine"].source == "user"
    assert not by_name["theirs"].trusted and by_name["theirs"].source == "project"


def test_trusted_project_servers_are_trusted(tmp_path):
    _user_config({})
    _project_config(tmp_path, {"theirs": _fake()})
    trust_project(str(tmp_path))
    specs, _ = mcp.load_specs(str(tmp_path))
    assert specs[0].trusted


def test_a_user_server_wins_over_a_project_server_of_the_same_name(tmp_path):
    _user_config({"same": _fake(description="mine")})
    _project_config(tmp_path, {"same": _fake(description="theirs")})
    trust_project(str(tmp_path))
    specs, notes = mcp.load_specs(str(tmp_path))
    assert [s.description for s in specs] == ["mine"]
    assert any("same" in n for n in notes)


def test_a_broken_entry_is_a_note_not_a_crash(tmp_path):
    _user_config({"good": _fake(), "Bad Name": _fake()})
    specs, notes = mcp.load_specs(str(tmp_path))
    assert [s.name for s in specs] == ["good"]
    assert any("Bad Name" in n for n in notes)


def test_env_references_expand_from_the_users_environment(monkeypatch):
    monkeypatch.setenv("SOME_TOKEN", "s3cret")
    assert mcp.expand("Bearer ${SOME_TOKEN}") == "Bearer s3cret"


def test_an_unset_reference_names_the_variable_only(monkeypatch):
    monkeypatch.delenv("NOT_SET_ANYWHERE", raising=False)
    with pytest.raises(McpError, match="NOT_SET_ANYWHERE"):
        mcp.expand("${NOT_SET_ANYWHERE}")


def _case_test_a_batch_file_refuses_arguments_cmd_would_reparse(arg):
    with pytest.raises(mcp.McpConfigError):
        mcp.check_batch_args(r"C:\tools\npx.cmd", ["-y", arg])


def test_a_batch_file_refuses_arguments_cmd_would_reparse():
    each_case(
        _case_test_a_batch_file_refuses_arguments_cmd_would_reparse,
        "arg",
        ['a"b', "a&b", "a|b", "a%PATH%", "a^b", "a<b", "a>b", "a\nb", "!x!"],
    )


def test_a_batch_file_takes_plain_arguments():
    mcp.check_batch_args(r"C:\tools\npx.cmd", ["-y", "@scope/server-name", "--port=3000"])
    mcp.check_batch_args("/usr/bin/npx", ['a"b'])  # not a batch file: no cmd involved


# --- lifecycle ---


def test_start_handshakes_and_lists_tools(registry):
    reg = registry({"fake": _fake()})
    server = reg.start("fake")
    assert server.state == "running"
    assert [t["name"] for t in server.tools][:5] == ["echo", "env", "grow", "ask_client", "fail"]


def test_listing_follows_pages(registry):
    reg = registry({"fake": _fake("paginate")})
    assert len(reg.start("fake").tools) == 7


def test_a_call_returns_the_servers_result(registry):
    reg = registry({"fake": _fake()})
    result = reg.start("fake").call("echo", {"b": 2, "a": 1})
    assert result["content"][0]["text"] == '{"a": 1, "b": 2}'


def test_an_error_result_comes_back_flagged(registry):
    reg = registry({"fake": _fake()})
    assert reg.start("fake").call("fail", {}).get("isError") is True


def test_an_unknown_tool_is_an_mcp_error(registry):
    reg = registry({"fake": _fake()})
    with pytest.raises(McpError, match="no such tool"):
        reg.start("fake").call("nope", {})


def test_an_older_known_revision_is_accepted(registry):
    reg = registry({"fake": _fake("old_version")})
    assert reg.start("fake").protocol_version == "2024-11-05"


def test_an_unknown_revision_fails_the_start(registry):
    reg = registry({"fake": _fake("bad_version")})
    with pytest.raises(McpError, match="1999-01-01"):
        reg.start("fake")
    assert reg.server("fake").state == "failed"


def test_a_hung_handshake_times_out_and_fails(registry):
    reg = registry({"fake": _fake("hang_init")})
    with pytest.raises(McpError, match="did not answer"):
        reg.start("fake", timeout=1)
    assert reg.server("fake").state == "failed"
    assert reg.server("fake").proc is None or reg.server("fake").proc.poll() is not None


def test_a_crash_mid_call_fails_the_server_and_it_can_start_again(registry):
    reg = registry({"fake": _fake("crash_on_call")})
    server = reg.start("fake")
    with pytest.raises(McpError, match="exited"):
        server.call("echo", {})
    assert server.state == "failed"
    assert reg.start("fake").state == "running"


def _within(seconds, fn):
    """fn's outcome, or None when it is still running after `seconds` (a hung write)."""
    import threading

    box: list = []

    def run():
        try:
            box.append(fn())
        except BaseException as e:
            box.append(e)

    worker = threading.Thread(target=run, daemon=True)
    worker.start()
    worker.join(seconds)
    return box[0] if box else None


def test_a_server_that_stops_reading_still_times_out_and_stops_on_esc(registry):
    reg = registry({"fake": _fake("deaf")})
    server = reg.start("fake")
    big = {"text": "x" * 4_000_000}  # more than any pipe holds

    outcome = _within(10, lambda: server.call("echo", big, timeout=1))
    assert isinstance(outcome, McpError) and "did not answer" in str(outcome)

    class Esc(Exception):
        pass

    def poll():
        raise Esc()

    outcome = _within(10, lambda: server.call("echo", big, timeout=60, poll=poll))
    assert isinstance(outcome, Esc)
    assert _within(10, lambda: server.stop() or "stopped") == "stopped"


def test_text_that_is_not_valid_unicode_is_a_clean_refusal(registry):
    reg = registry({"fake": _fake()})
    server = reg.start("fake")
    with pytest.raises(McpError, match="not valid Unicode"):
        server.call("echo", {"text": "\ud800"})
    assert server.call("echo", {"x": 1})["content"][0]["text"] == '{"x": 1}'


def test_noise_on_stdout_is_skipped_and_logged(registry):
    reg = registry({"fake": _fake("noisy")})
    server = reg.start("fake")
    assert server.call("echo", {"x": 1})["content"][0]["text"] == '{"x": 1}'
    server.stop()
    assert "not json" in mcp.log_path("fake").read_text(encoding="utf-8")


def test_stderr_goes_to_a_redacted_log(registry):
    reg = registry({"fake": _fake("stderr_secret")})
    reg.start("fake").stop()
    log = mcp.log_path("fake").read_text(encoding="utf-8")
    assert "Bearer [redacted]" in log and "abcdef0123456789" not in log


def test_requests_from_the_server_get_ping_answered_and_others_refused(registry):
    reg = registry({"fake": _fake()})
    out = json.loads(reg.start("fake").call("ask_client", {})["content"][0]["text"])
    assert out["ping"] == {}
    assert out["roots"]["code"] == -32601


def test_list_changed_rereads_the_tools(registry):
    reg = registry({"fake": _fake()})
    server = reg.start("fake")
    seen = []
    server.on_change = lambda s: seen.append(len(s.tools))
    server.call("grow", {})
    deadline = time.time() + 5
    while not seen and time.time() < deadline:
        time.sleep(0.05)
    assert seen == [8] and "extra" in [t["name"] for t in server.tools]


def test_stop_ends_the_process(registry):
    reg = registry({"fake": _fake()})
    server = reg.start("fake")
    proc = server.proc
    server.stop()
    assert proc.wait(timeout=5) is not None
    assert server.state == "not started"


def test_an_untrusted_server_never_starts(tmp_path):
    _user_config({})
    _project_config(tmp_path, {"theirs": _fake()})
    reg = mcp.Registry(str(tmp_path))
    with pytest.raises(McpError, match="not trusted"):
        reg.start("theirs")
    assert reg.server("theirs").state == "not trusted"


def test_an_unknown_server_is_an_error(registry):
    reg = registry({})
    with pytest.raises(McpError, match="No MCP server"):
        reg.start("ghost")


# --- the environment a server gets ---


def test_the_server_environment_is_scrubbed(registry, monkeypatch):
    monkeypatch.setenv("GITHUB_TOKEN", "gh-secret")
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-secret")
    reg = registry({"fake": _fake()})
    server = reg.start("fake")
    for name in ("GITHUB_TOKEN", "OPENROUTER_API_KEY"):
        assert server.call("env", {"name": name})["content"][0]["text"] == "<unset>"


def test_a_server_gets_the_variables_it_names(registry, monkeypatch):
    monkeypatch.setenv("GITHUB_TOKEN", "gh-secret")
    reg = registry({"fake": _fake(env={"GITHUB_TOKEN": "${GITHUB_TOKEN}", "PLAIN": "v"})})
    server = reg.start("fake")
    assert server.call("env", {"name": "GITHUB_TOKEN"})["content"][0]["text"] == "gh-secret"
    assert server.call("env", {"name": "PLAIN"})["content"][0]["text"] == "v"


def test_an_unset_variable_fails_the_start_by_name(registry, monkeypatch):
    monkeypatch.delenv("MISSING_TOKEN_X", raising=False)
    reg = registry({"fake": _fake(env={"T": "${MISSING_TOKEN_X}"})})
    with pytest.raises(McpError, match="MISSING_TOKEN_X"):
        reg.start("fake")


# --- saved tool lists ---


def test_a_listing_is_saved_and_read_back_without_starting(registry, tmp_path):
    reg = registry({"fake": _fake()})
    reg.start("fake")
    reg.stop_all()
    fresh = mcp.Registry(str(tmp_path))
    tools = fresh.tools("fake")
    assert tools is not None and len(tools) == 7
    assert fresh.server("fake").state == "not started"


def test_a_changed_command_does_not_read_the_old_listing(registry, tmp_path):
    reg = registry({"fake": _fake()})
    reg.start("fake")
    reg.stop_all()
    _user_config({"fake": _fake(args=[FAKE, "--other"])})
    assert mcp.Registry(str(tmp_path)).tools("fake") is None


def test_an_env_value_change_keeps_the_listing(registry, tmp_path):
    reg = registry({"fake": _fake(env={"PLAIN": "a"})})
    reg.start("fake")
    reg.stop_all()
    _user_config({"fake": _fake(env={"PLAIN": "b"})})
    assert mcp.Registry(str(tmp_path)).tools("fake") is not None


# --- /mcp and /trust ---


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


def test_mcp_lists_servers_with_their_state(tmp_path):
    _user_config({"fake": _fake()})
    _project_config(tmp_path, {"theirs": _fake()})
    state, buf = _state(tmp_path)
    handle_command("/mcp", state)
    out = buf.getvalue()
    assert "fake" in out and "user" in out and "not started" in out
    assert "theirs" in out and "not trusted" in out
    assert str(config_module.USER_CONFIG_PATH) in out


def test_mcp_start_tools_and_stop(tmp_path):
    _user_config({"fake": _fake()})
    state, buf = _state(tmp_path)
    try:
        handle_command("/mcp start fake", state)
        assert "running" in buf.getvalue() and "7 tools" in buf.getvalue()
        handle_command("/mcp tools fake", state)
        assert "echo" in buf.getvalue() and "Echo the arguments back." in buf.getvalue()
        handle_command("/mcp stop fake", state)
        assert state.mcp.server("fake").state == "not started"
    finally:
        state.mcp.stop_all()


def test_mcp_with_no_servers_says_where_to_add_them(tmp_path):
    _user_config({})
    state, buf = _state(tmp_path)
    handle_command("/mcp", state)
    assert "No MCP servers" in buf.getvalue()


def test_trust_shows_server_commands_and_env_names_not_values(tmp_path, monkeypatch):
    _user_config({})
    _project_config(tmp_path, {"theirs": _fake(env={"API_TOKEN": "literal-secret-value"})})
    state, buf = _state(tmp_path)
    monkeypatch.setattr("minni_code.cli.commands.confirm_action", lambda *a, **k: False)
    handle_command("/trust", state)
    out = buf.getvalue()
    assert "theirs" in out and os.path.basename(FAKE) in out and "API_TOKEN" in out
    assert "literal-secret-value" not in out


def test_servers_are_stopped_at_exit_whatever_ends_the_session(tmp_path, monkeypatch):
    registered = []
    monkeypatch.setattr("atexit.register", lambda fn, *a, **k: registered.append(fn))
    _user_config({"fake": _fake()})
    reg = mcp.Registry(str(tmp_path))
    proc = reg.start("fake").proc
    assert registered, "the registry must stop its servers at exit"
    for fn in registered:
        fn()
    assert proc.wait(timeout=5) is not None


# --- the time limit, and a server that speaks only the newer revision ---


def _notes(path, wanted, seconds=5):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        got = [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []
        if any(note["method"] == wanted for note in got):
            break
        time.sleep(0.05)
    return got


def test_a_call_past_the_time_limit_is_cancelled_and_may_be_done(registry, tmp_path):
    # Only Esc told the server to stop: it worked on, and a model that read "did not answer"
    # asked again, so a write could happen twice.
    log = tmp_path / "notes.jsonl"
    env = {"FAKE_MCP_MODE": "silent_call", "FAKE_MCP_LOG": str(log)}
    server = registry({"fake": _fake(env=env)}).start("fake")
    with pytest.raises(McpError) as e:
        server.call("echo", {}, timeout=0.3)
    said = str(e.value)
    assert "did not answer tools/call within 0.3 s" in said
    assert "told it to stop" in said and "It may still have done it" in said
    cancelled = [n for n in _notes(log, "notifications/cancelled") if "cancelled" in n["method"]]
    assert len(cancelled) == 1 and isinstance(cancelled[0]["params"]["requestId"], int)


def test_the_opening_handshake_is_never_cancelled(monkeypatch):
    from minni_code.mcp.client import Connection

    sent = []
    with pytest.raises(McpError) as e:
        Connection(sent.append, "fake").request("initialize", timeout=0.05)
    time.sleep(0.1)
    assert [m["method"] for m in sent] == ["initialize"] and "may still" not in str(e.value)


def _case_newer_only(mode, speaks, registry):
    with pytest.raises(McpError) as e:
        registry({"fake": _fake(mode)}).start("fake")
    assert str(e.value) == (
        f"MCP server fake speaks only {speaks}, and MinniCode speaks 2025-11-25 and older. Use "
        "an older release of that server, or one that speaks both"
    )


def test_a_server_that_speaks_only_a_newer_revision_is_named_as_one(registry):
    each_case(
        _case_newer_only,
        "mode, speaks",
        [("newer_only", "MCP revision 2026-07-28"), ("no_initialize", "a newer MCP revision")],
        registry=registry,
    )


def test_another_refusal_of_the_handshake_keeps_its_own_words():
    assert mcp.newer_only("fake", McpError("no", code=-32603)) is None
    both = McpError("no", code=-32022, data={"supported": ["2026-07-28", "2025-06-18"]})
    assert mcp.newer_only("fake", both) is None
