"""GitHub's hosted MCP server in one step (mcp/github.py): /mcp add github,
the token from the GitHub CLI's login or a pasted one, and never sent anywhere but GitHub."""

import io
import json

import pytest
from rich.console import Console

from minni_code.cli.commands import SessionState, handle_command
from minni_code.core import config as config_module
from minni_code.core import filelock
from minni_code.core.config import Config
from minni_code.mcp import github, tokens
from minni_code.mcp import servers as mcp
from minni_code.mcp.oauth import NeedsSignIn
from minni_code.safety import AutoApprove
from tests.cases import each_case

GH = "gho_" + "a" * 36
PAT = "github_pat_" + "b" * 40


@pytest.fixture(autouse=True)
def _fresh_store():
    tokens.reset()
    yield
    tokens.reset()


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


def test_only_githubs_own_mcp_address_takes_the_github_sign_in():
    assert github.url_ok("https://api.githubcopilot.com/mcp/")
    assert github.url_ok("https://API.githubcopilot.com/mcp/readonly")
    for bad in (
        "https://evil.example/mcp/",
        "https://api.githubcopilot.com.evil.example/mcp/",
        "https://api.githubcopilot.com:8443/mcp/",
        "http://api.githubcopilot.com/mcp/",
    ):
        assert not github.url_ok(bad), bad
    with pytest.raises(mcp.McpConfigError, match="works only with"):
        mcp.parse_spec("gh", {"url": "https://evil.example/mcp/", "auth": "github"}, "user")
    spec = mcp.parse_spec("github", dict(github.ENTRY), "user")
    assert spec.auth == "github" and spec.url == github.URL


def test_token_shapes():
    assert github.looks_like_token(GH) and github.looks_like_token(PAT)
    assert github.looks_like_token("ghp_" + "c" * 36)
    for bad in ("", "hunter2", "ghp_short", "Bearer " + GH, GH + " x"):
        assert not github.looks_like_token(bad), bad


def test_the_gh_login_comes_first_then_the_saved_token():
    github.save_token(PAT)
    assert github.GitHubAuth(gh=lambda: GH).token() == GH
    assert github.GitHubAuth(gh=lambda: None).token() == PAT
    github.forget_token()
    with pytest.raises(NeedsSignIn, match="gh auth login"):
        github.GitHubAuth(gh=lambda: None).token()


def test_a_refused_token_that_does_not_change_asks_for_a_new_sign_in():
    tokens_seen = iter([GH, GH])
    auth = github.GitHubAuth(gh=lambda: next(tokens_seen))
    auth.token()
    with pytest.raises(NeedsSignIn, match="refused your gh login"):
        auth.refresh()
    fresh = iter([GH, "gho_" + "z" * 36])
    auth = github.GitHubAuth(gh=lambda: next(fresh))
    auth.token()
    auth.refresh()  # gh had a new token by then: no error
    assert auth.token() == "gho_" + "z" * 36


def test_save_token_refuses_what_is_not_a_github_token():
    with pytest.raises(ValueError, match="does not look like a GitHub token"):
        github.save_token("my password")
    assert github.saved_token() is None


def test_mcp_add_github_writes_the_entry_and_says_where_the_token_comes_from(tmp_path, monkeypatch):
    monkeypatch.setattr(github, "gh_token", lambda timeout=0: GH)
    state, buf = _state(tmp_path)
    handle_command("/mcp add github", state)
    data = json.loads(config_module.USER_CONFIG_PATH.read_text(encoding="utf-8"))
    assert data["mcp_servers"]["github"]["auth"] == "github"
    assert data["mcp_servers"]["github"]["url"] == github.URL
    out = buf.getvalue()
    assert "GitHub connected" in out and "GitHub CLI login" in out
    assert GH not in out and GH not in config_module.USER_CONFIG_PATH.read_text(encoding="utf-8")
    handle_command("/mcp add github", state)
    assert "already set up" in buf.getvalue()


def test_mcp_add_without_any_sign_in_says_how_to_get_one(tmp_path, monkeypatch):
    monkeypatch.setattr(github, "gh_token", lambda timeout=0: None)
    state, buf = _state(tmp_path)
    handle_command("/mcp add github", state)
    out = buf.getvalue()
    assert "gh auth login" in out and "/mcp login github" in out
    handle_command("/mcp add jira", state)
    assert "MinniCode doesn't know a server called jira" in buf.getvalue()


def test_mcp_login_and_logout_github_save_and_delete_a_pasted_token(tmp_path, monkeypatch):
    monkeypatch.setattr(github, "gh_token", lambda timeout=0: None)
    state, buf = _state(tmp_path)
    handle_command("/mcp add github", state)
    answers = iter([PAT])
    state.console.input = lambda *a, **k: next(answers)
    handle_command("/mcp login github", state)
    assert github.saved_token() == PAT
    assert "Saved." in buf.getvalue() and PAT not in buf.getvalue()
    handle_command("/mcp logout github", state)
    assert github.saved_token() is None


# --- 'Connect GitHub?' (commands.offer_github) -----


def _answers(state, *replies):
    it = iter(replies)
    state.console.input = lambda *a, **k: next(it)


@pytest.fixture
def started(monkeypatch):
    calls = []
    from minni_code.cli import commands

    monkeypatch.setattr(commands, "start_github", lambda state: calls.append(1))
    monkeypatch.setattr(github, "gh_token", lambda timeout=0: GH)
    return calls


def test_enter_at_the_start_question_connects_github(tmp_path, started):
    from minni_code.cli import commands

    state, buf = _state(tmp_path)
    _answers(state, "")
    commands.offer_github(state, "start")
    out = buf.getvalue()
    assert "your repositories, issues, pull requests" in out and "GitHub connected" in out
    assert out.count("Connect GitHub?") == 0  # asked once, by the prompt itself
    assert commands.github_connected(state) and started == [1]
    commands.offer_github(state, "task")  # connected: never asked again
    assert buf.getvalue().count("your repositories, issues") == 1


def test_no_at_start_asks_once_more_on_a_github_task(tmp_path, started):
    from minni_code.cli import commands

    state, buf = _state(tmp_path)
    _answers(state, "n", "n")
    commands.offer_github(state, "start")
    commands.offer_github(state, "start")  # once per session at start
    commands.offer_github(state, "task")
    commands.offer_github(state, "task")  # and once on a task
    assert buf.getvalue().count("Connect GitHub? [") == 0  # the prompt text went to input
    assert buf.getvalue().count("Not now; asked again in 7 days.") == 2
    assert not commands.github_connected(state) and started == []


def test_never_stops_the_question_for_good(tmp_path, started):
    from minni_code.cli import commands

    state, buf = _state(tmp_path)
    _answers(state, "never")
    commands.offer_github(state, "start")
    data = json.loads(config_module.USER_CONFIG_PATH.read_text(encoding="utf-8"))
    assert data["github_prompt"] == "never"
    fresh, buf2 = _state(tmp_path)
    fresh.console.input = lambda *a, **k: pytest.fail("asked after never")
    commands.offer_github(fresh, "start")
    commands.offer_github(fresh, "task")
    assert "Connect GitHub?" not in buf2.getvalue()


def test_a_project_file_cannot_turn_the_question_off(tmp_path):
    assert "github_prompt" in config_module.USER_ONLY_KEYS


def test_start_github_connects_only_the_users_own_github_entry(tmp_path, monkeypatch):
    import threading

    from minni_code.cli import commands
    from minni_code.mcp import servers

    state, _ = _state(tmp_path)
    config_module.USER_CONFIG_PATH.write_text(
        json.dumps({"mcp_servers": {"github": github.ENTRY}}), encoding="utf-8"
    )
    from minni_code.mcp import session

    session.reset()
    done = threading.Event()
    monkeypatch.setattr(servers.Registry, "start", lambda self, name, timeout=0: done.set())
    commands.start_github(state)
    assert done.wait(5)
    assert "github" in commands.mcp_registry(state).allowed
    session.reset()


def test_the_entry_tells_the_model_to_prefer_the_github_tools():
    assert "instead of gh" in github.ENTRY["description"]


def test_github_task_words():
    from minni_code.cli import commands

    for text in ("look at issue 12", "open a PR for this", "check the GitHub Actions run"):
        assert commands.GITHUB_TASK.search(text), text
    for text in ("prepare the release notes", "fix the parser", "/mcp"):
        assert not commands.GITHUB_TASK.search(text), text


def test_no_question_without_a_person_at_a_terminal():
    from types import SimpleNamespace

    from minni_code.engine.agent import _can_ask_here

    assert _can_ask_here(SimpleNamespace(mode="plain")) is False
    assert _can_ask_here(None) is False


def _stamp(days_ago):
    import datetime

    when = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=days_ago)
    config_module._merge_user_config(
        config_module.USER_CONFIG_PATH, {"github_not_now": when.isoformat(timespec="seconds")}
    )


def test_not_now_quiets_the_start_question_for_seven_days(tmp_path, started):
    # "Not now" quiets the question for 7 days; before, it came back at every launch.
    from minni_code.cli import commands

    state, _ = _state(tmp_path)
    _answers(state, "n")
    commands.offer_github(state, "start")
    data = json.loads(config_module.USER_CONFIG_PATH.read_text(encoding="utf-8"))
    assert "github_not_now" in data and data.get("github_prompt") != "never"
    fresh, buf = _state(tmp_path)
    fresh.console.input = lambda *a, **k: pytest.fail("asked at start within 7 days")
    commands.offer_github(fresh, "start")
    assert "Connect GitHub?" not in buf.getvalue()


def test_a_github_task_still_asks_after_not_now(tmp_path, started):
    from minni_code.cli import commands

    _stamp(1)
    state, _ = _state(tmp_path)
    asked = []
    state.console.input = lambda *a, **k: asked.append(1) or "n"
    commands.offer_github(state, "start")
    commands.offer_github(state, "task")
    assert asked == [1]


def _case_test_the_start_question_comes_back_after_seven_days(tmp_path, started, days_ago):
    from minni_code.cli import commands

    _stamp(days_ago)
    state, _ = _state(tmp_path)
    assert commands.github_offer_due(state, "start")


def test_the_start_question_comes_back_after_seven_days(tmp_path, started):
    each_case(
        _case_test_the_start_question_comes_back_after_seven_days,
        "days_ago",
        [7, 30],
        tmp_path=tmp_path,
        started=started,
        autouse=("_fresh_store",),
    )


def _case_test_a_bad_or_future_stamp_does_not_quiet_it(tmp_path, started, stamp):
    from minni_code.cli import commands

    config_module._merge_user_config(config_module.USER_CONFIG_PATH, {"github_not_now": stamp})
    state, _ = _state(tmp_path)
    assert commands.github_offer_due(state, "start")


def test_a_bad_or_future_stamp_does_not_quiet_it(tmp_path, started):
    each_case(
        _case_test_a_bad_or_future_stamp_does_not_quiet_it,
        "stamp",
        ["not a date", 12345, "2999-01-01T00:00:00+00:00"],
        tmp_path=tmp_path,
        started=started,
        autouse=("_fresh_store",),
    )


def test_a_project_file_cannot_set_not_now(tmp_path):
    assert "github_not_now" in config_module.USER_ONLY_KEYS


def test_the_start_checks_never_copy_an_unreadable_config(tmp_path, monkeypatch):
    """Two read-only checks at every start used the read meant for a write,
    which copies a config that does not parse to config.json.bak and warns."""
    from minni_code.cli import commands

    path = config_module.USER_CONFIG_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("{not json", encoding="utf-8")
    monkeypatch.setattr(commands, "github_connected", lambda state: False)
    state, _ = _state(tmp_path)
    assert commands.github_offer_due(state, "start") is True
    assert commands.auto_mode_unasked(state) is True
    assert sorted(p.name for p in path.parent.glob("config.json*")) == ["config.json"]
    assert path.read_text(encoding="utf-8") == "{not json"


def test_connecting_github_keeps_a_server_another_minnicode_just_added(tmp_path, monkeypatch):
    """add_github read mcp_servers outside config.json's lock, so a server
    saved by another process before its write was dropped."""
    import threading

    from minni_code.cli import commands

    monkeypatch.setattr(github, "gh_token", lambda timeout=0: GH)
    path = config_module.USER_CONFIG_PATH
    read, other_done = threading.Event(), threading.Event()
    real_read = config_module.read_user_config_for_update
    first = threading.get_ident()

    def slow_read(p):
        data = real_read(p)
        if threading.get_ident() == first and not read.is_set():
            read.set()
            other_done.wait(1)  # the other process saves now, unless the lock holds it
        return data

    monkeypatch.setattr(config_module, "read_user_config_for_update", slow_read)

    def other_process():
        read.wait(5)
        with filelock.locked(path):  # as the other process's own add does
            servers = real_read(path).get("mcp_servers") or {}
            config_module._merge_user_config(
                path, {"mcp_servers": {**servers, "mine": {"command": "x"}}}
            )
        other_done.set()

    other = threading.Thread(target=other_process)
    other.start()
    state, _ = _state(tmp_path)
    commands.add_github(state)
    other.join(5)
    servers = json.loads(path.read_text(encoding="utf-8"))["mcp_servers"]
    assert "github" in servers and "mine" in servers
