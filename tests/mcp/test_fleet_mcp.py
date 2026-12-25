"""MCP servers in fleets (M1 to M8, the sections below): a fleet
agent uses only the developer's own servers its agent names, as Start pinned them; every call off
the user's own auto_approve list asks the developer, never fleet auto mode or the Safe Room Agent.
The servers are real processes (tests/fixtures/mcp_fake_server.py); nothing leaves the machine."""

import io
import json
import sys
from pathlib import Path

import pytest
from rich.console import Console

from minni_code import safety
from minni_code.cli import commands
from minni_code.cli import input as input_mod
from minni_code.core import config as config_module
from minni_code.core.config import Config
from minni_code.custom import agent_servers, agents
from minni_code.engine import agent as agent_mod
from minni_code.mcp import servers
from minni_code.mcp import session as mcp_session
from minni_code.mcp import tools as mcp_tools
from minni_code.memory import loader
from minni_code.safety import AutoApprove
from minni_code.safety import child_rules as rules
from tests.cases import each_case

FAKE = str(Path(__file__).parent.parent / "fixtures" / "mcp_fake_server.py")


def _fake(**extra):
    spec = {"command": sys.executable, "args": [FAKE], "description": "a fake server"}
    spec.update(extra)
    return spec


def _user_config(entries):
    config_module.USER_CONFIG_PATH.write_text(
        json.dumps({"mcp_servers": entries}), encoding="utf-8"
    )


def _key(name, raw):
    return servers.spec_key(servers.parse_spec(name, raw, "user"))


def _grant(monkeypatch, *entries, task="load"):
    """The orchestrator's MINNI_FLEET_MCP for this process, as a child gets it."""
    monkeypatch.setenv(rules.ENV, "fleet-1")
    listed = [{"server": n, "tools": t, "key": k} for n, t, k in entries]
    monkeypatch.setenv(mcp_session.GRANT_ENV, json.dumps({"task": task, "servers": listed}))


@pytest.fixture(autouse=True)
def fresh_session():
    mcp_session.reset()
    yield
    mcp_session.reset()


class _Remote:
    """The child's link to its orchestrator: records each approval_request and answers it."""

    remote = True

    def __init__(self, answer="yes"):
        self.requests = []
        self.answer = answer
        self.answers = {}  # by tool, where one differs from `answer`

    def approve(self, request):
        self.requests.append(request)
        return self.answers.get(request["tool"], self.answer)


def _cfg(root):
    return Config(provider="nvidia", model=None, root=str(root), test_command="pytest -q")


def _run(root, name, args, auto=None):
    console = Console(file=io.StringIO(), force_terminal=False, width=200)
    out = mcp_tools.execute(
        console, _cfg(root), auto or AutoApprove(root=str(root)), name, args, set()
    )
    return out


def _offered(cfg):
    return {t["function"]["name"] for t in agent_mod.session_tool_schemas(cfg)}


# -- M2: offered only with a grant ------------------------------------------------------------


def test_a_child_whose_agent_names_no_server_has_no_mcp(tmp_path, monkeypatch):
    _user_config({"fake": _fake()})
    monkeypatch.setenv(rules.ENV, "fleet-1")
    assert mcp_session.available(str(tmp_path)) == []
    assert not {"mcp_tools", "mcp_call"} & _offered(_cfg(tmp_path))
    assert "not available" in rules.refused("mcp_call", {"server": "fake"})
    assert "MCP SERVERS" not in loader.load_system_prompt(_cfg(tmp_path))
    assert "not available" in _run(tmp_path, "mcp_tools", {"server": "fake"})


def test_a_granted_child_is_offered_only_its_servers_and_tools(tmp_path, monkeypatch, remote):
    raw = _fake()
    _user_config({"fake": raw, "other": _fake(description="another")})
    _grant(monkeypatch, ("fake", ["echo"], _key("fake", raw)))
    assert [s.name for s in mcp_session.available(str(tmp_path))] == ["fake"]
    assert {"mcp_tools", "mcp_call"} <= _offered(_cfg(tmp_path))
    assert rules.refused("mcp_call", {"server": "fake"}) is None
    prompt = loader.load_system_prompt(_cfg(tmp_path))
    assert "- fake:" in prompt and "- other:" not in prompt
    listed = _run(tmp_path, "mcp_tools", {"server": "fake"})
    assert "- echo(" in listed and "- env(" not in listed
    assert "not one of the tools your role may use" in _run(
        tmp_path, "mcp_call", {"server": "fake", "tool": "env", "arguments": {"name": "PATH"}}
    )
    assert "not one your role may use" in _run(tmp_path, "mcp_tools", {"server": "other"})


def test_mcp_add_github_token_and_mcp_stay_refused_with_a_grant(tmp_path, monkeypatch):
    raw = _fake()
    _user_config({"fake": raw})
    _grant(monkeypatch, ("fake", None, _key("fake", raw)))
    for tool in ("mcp_add", "mcp_start", "github_token"):
        assert rules.refused(tool, {}), tool
        assert "not available" in _run(tmp_path, tool, {"name": "x", "action": "status"})
    assert "/mcp" in rules.REFUSED_COMMANDS


def test_a_spawn_child_keeps_no_mcp_even_with_a_grant(tmp_path, monkeypatch):
    raw = _fake()
    _user_config({"fake": raw})
    _grant(monkeypatch, ("fake", None, _key("fake", raw)))
    monkeypatch.setenv("MINNI_RUN_PARENT", "run-1")
    assert mcp_session.grant() is None and mcp_session.available(str(tmp_path)) == []
    assert "not available" in _run(tmp_path, "mcp_tools", {"server": "fake"})


def _case_test_a_garbled_grant_grants_nothing(tmp_path, monkeypatch, value):
    _user_config({"fake": _fake()})
    monkeypatch.setenv(rules.ENV, "fleet-1")
    monkeypatch.setenv(mcp_session.GRANT_ENV, value)
    assert mcp_session.grant() is None
    assert mcp_session.available(str(tmp_path)) == []


def test_a_garbled_grant_grants_nothing(tmp_path, monkeypatch):
    key = _key("fake", _fake())
    each_case(
        _case_test_a_garbled_grant_grants_nothing,
        "value",
        [
            "not json",
            json.dumps({"servers": [{"server": "fake", "tools": None, "key": key}]}),
            json.dumps({"task": "a", "servers": [{"server": "fake", "tools": None}]}),
            json.dumps({"task": "a", "servers": [{"server": "Fake!", "tools": None, "key": key}]}),
            json.dumps({"task": "a", "servers": [{"server": "fake", "tools": "echo", "key": key}]}),
            json.dumps({"task": "a", "servers": []}),
            json.dumps(
                {"task": "a", "servers": [{"server": f"s{i}", "key": key} for i in range(5)]}
            ),
        ],
        tmp_path=tmp_path,
        monkeypatch=monkeypatch,
    )


# -- M1: the user's own servers only ----------------------------------------------------------


def test_a_project_server_is_never_offered_or_granted(tmp_path, monkeypatch):
    raw = _fake()
    _user_config({})
    (tmp_path / ".minnicode.json").write_text(
        json.dumps({"mcp_servers": {"theirs": raw}}), encoding="utf-8"
    )
    config_module.trust_project(str(tmp_path))
    _grant(monkeypatch, ("theirs", None, _key("theirs", raw)))
    assert mcp_session.available(str(tmp_path)) == []
    assert "not one of the developer's own servers" in _run(
        tmp_path, "mcp_tools", {"server": "theirs"}
    )
    assert "no MCP server named theirs" in " ".join(agent_servers.problems([{"server": "theirs"}]))


# -- M3: the grant comes from the pin ---------------------------------------------------------


def test_a_server_whose_settings_changed_since_start_is_refused(tmp_path, monkeypatch):
    _user_config({"fake": _fake(args=[FAKE, "--changed"])})
    _grant(monkeypatch, ("fake", None, _key("fake", _fake())))
    assert mcp_session.available(str(tmp_path)) == []
    out = _run(tmp_path, "mcp_tools", {"server": "fake"})
    assert mcp_session.CHANGED.format(name="fake") in out


def test_a_changed_env_value_is_no_change_but_a_new_variable_name_is(monkeypatch):
    raw = _fake(env={"TOKEN_A": "${ONE}"})
    assert _key("fake", raw) == _key("fake", _fake(env={"TOKEN_A": "${TWO}"}))
    assert _key("fake", raw) != _key("fake", _fake(env={"TOKEN_B": "${ONE}"}))


# -- M5: every call through the approval rules ------------------------------------------------
# With nothing plugged in, starting a granted server is asked too: the person's Start, which
# covers it in a fleet (M4), is Desktop's.


@pytest.fixture
def remote(monkeypatch):
    reader = _Remote()
    monkeypatch.setattr(input_mod, "_ACTIVE", reader)
    return reader


def test_a_call_asks_the_developer_with_its_full_arguments(tmp_path, monkeypatch, remote):
    raw = _fake()
    _user_config({"fake": raw})
    _grant(monkeypatch, ("fake", None, _key("fake", raw)))
    long = "x" * 300
    out = _run(tmp_path, "mcp_call", {"server": "fake", "tool": "echo", "arguments": {"q": long}})
    assert long in out  # the developer said yes, and the server's answer came back fenced
    request = remote.requests[-1]
    assert request["tool"] == "mcp_call" and safety.asks_the_developer(request)
    assert request["preview"].startswith("fake.echo\n")
    assert json.loads(request["preview"].split("\n", 1)[1]) == {"q": long}


def test_the_users_own_auto_approve_list_runs_a_listed_tool_unasked(tmp_path, monkeypatch, remote):
    raw = _fake(auto_approve=["echo"])
    _user_config({"fake": raw})
    _grant(monkeypatch, ("fake", None, _key("fake", raw)))
    out = _run(tmp_path, "mcp_call", {"server": "fake", "tool": "echo", "arguments": {"a": 1}})
    assert "MCP RESULT fake.echo" in out
    assert "mcp_call" not in [r["tool"] for r in remote.requests]


def test_a_declined_call_runs_nothing(tmp_path, monkeypatch, remote):
    raw = _fake()
    _user_config({"fake": raw})
    _grant(monkeypatch, ("fake", None, _key("fake", raw)))
    remote.answers = {"mcp_call": "no"}  # yes to starting the server, which is asked first here
    out = _run(tmp_path, "mcp_call", {"server": "fake", "tool": "echo", "arguments": {}})
    assert out == mcp_tools.DECLINED
    assert [r["tool"] for r in remote.requests] == ["mcp_start", "mcp_call"]


def test_a_secret_in_the_arguments_is_refused_before_anyone_is_asked(tmp_path, monkeypatch, remote):
    raw = _fake()
    _user_config({"fake": raw})
    _grant(monkeypatch, ("fake", None, _key("fake", raw)))
    args = {"q": "sk-or-v1-" + "a" * 64}
    out = _run(tmp_path, "mcp_call", {"server": "fake", "tool": "echo", "arguments": args})
    assert out.startswith("Refused")
    assert "mcp_call" not in [r["tool"] for r in remote.requests]
    assert args["q"] not in json.dumps(remote.requests, default=str)


# -- M6: nothing beyond what the entry names --------------------------------------------------


def _server_env(root, name) -> str:
    """One variable as the server's own process sees it."""
    args = {"server": "fake", "tool": "env", "arguments": {"name": name}}
    return _run(root, "mcp_call", args).split("===\n", 1)[1].split("\n", 1)[0]


def test_the_servers_environment_has_no_credential_but_the_named_ones(
    tmp_path, monkeypatch, remote
):
    monkeypatch.setenv("CRM_SECRET_VALUE", "named-value")
    monkeypatch.setenv("OTHER_API_KEY", "never-sent")
    monkeypatch.setenv("GH_TOKEN", "gh-never-sent")
    raw = _fake(env={"CRM_SECRET": "${CRM_SECRET_VALUE}"}, auto_approve=["env"])
    _user_config({"fake": raw})
    _grant(monkeypatch, ("fake", None, _key("fake", raw)))
    assert _server_env(tmp_path, "CRM_SECRET") == "named-value"
    assert _server_env(tmp_path, "OTHER_API_KEY") == "<unset>"
    assert _server_env(tmp_path, "GH_TOKEN") in ("(no content)", "<unset>")
    # rules.tool_env: no way to sign in
    assert _server_env(tmp_path, "GIT_TERMINAL_PROMPT") == "0"


def test_a_server_needing_a_browser_sign_in_is_refused_in_a_child(tmp_path, monkeypatch, remote):
    raw = {"url": "https://notes.example.com/mcp", "auth": "oauth"}
    _user_config({"notes": raw})
    _grant(monkeypatch, ("notes", None, _key("notes", raw)))
    opened = []
    monkeypatch.setattr(mcp_tools, "_sign_in", lambda *a: opened.append(a))
    out = _run(tmp_path, "mcp_tools", {"server": "notes"})
    assert mcp_tools.SIGN_IN_FIRST.format(name="notes") in out and opened == []


def test_a_child_never_starts_the_github_server_at_launch(tmp_path, monkeypatch):
    _user_config({"github": {"url": "https://api.githubcopilot.com/mcp/", "auth": "github"}})
    monkeypatch.setenv(rules.ENV, "fleet-1")
    started = []
    monkeypatch.setattr(commands, "mcp_registry", lambda state: started.append(state))
    commands.start_github(object())
    assert started == []


# -- M7, M8 -----------------------------------------------------------------------------------


def test_a_call_makes_the_child_read_outside():
    assert safety.reads_outside("mcp_call") and safety.reads_outside("mcp_tools")


def test_a_childs_server_logs_apart(tmp_path, monkeypatch):
    raw = _fake()
    _user_config({"fake": raw})
    _grant(monkeypatch, ("fake", None, _key("fake", raw)), task="load")
    assert servers.log_path("fake").name == "mcp-fake-fleet-1-load.log"
    monkeypatch.delenv(rules.ENV)
    assert servers.log_path("fake").name == "mcp-fake.log"


# -- an agent naming servers ------------------------------------------------------------------


def _agent(**extra):
    raw = {
        "name": "data-reader",
        "title": "Data reader",
        "instructions": "Read rows.",
        "tools": ["read"],
    }
    raw.update(extra)
    return raw


def test_an_agent_names_up_to_four_of_the_users_servers(tmp_path):
    _user_config({f"s{i}": _fake() for i in range(5)})
    saved = agents.save_raw(_agent(mcp=[{"server": "s0", "tools": ["echo"]}, {"server": "s1"}]))
    assert saved.mcp == (("s0", ("echo",)), ("s1", None))
    on_disk = json.loads(
        (config_module.user_home_dir() / "agents" / "data-reader.json").read_text()
    )
    assert on_disk["mcp"] == [{"server": "s0", "tools": ["echo"]}, {"server": "s1"}]
    five = [{"server": f"s{i}"} for i in range(5)]
    assert "at most 4" in " ".join(agents.problems(_agent(mcp=five)))


def test_the_app_form_of_an_agent_round_trips():
    _user_config({"fake": _fake()})
    sent = agents.from_message(
        {**_agent(), "skills": [], "mcp": [{"server": "fake", "tools": None}]}
    )
    assert sent["mcp"] == [{"server": "fake"}]
    assert agents.from_message({**_agent(), "mcp": []}).get("mcp") is None
