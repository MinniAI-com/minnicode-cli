"""Removing as well as adding, for apps, MCP servers and packages: Windows apps through winget,
choco and scoop (always asking), packages (the rules say uninstalls are fine), and /mcp remove."""

import io
import json

import pytest
from rich.console import Console

from minni_code.cli.commands import SessionState, handle_command
from minni_code.cli.input import set_active_reader
from minni_code.core import config as config_module
from minni_code.core.config import Config
from minni_code.mcp import github, tokens
from minni_code.safety import AutoApprove, confirm_action
from minni_code.tools import shell
from tests.cases import each_case

PAT = "github_pat_" + "b" * 40
ROOT = r"C:\Apps\project"


@pytest.fixture(autouse=True)
def _clean():
    set_active_reader(None)
    tokens.reset()
    yield
    set_active_reader(None)
    tokens.reset()


def _console(answers=()):
    buf = io.StringIO()
    console = Console(file=buf, force_terminal=False, width=200)
    it = iter(answers)
    console.input = lambda prompt="", **k: (buf.write(str(prompt)), next(it))[1]
    return console, buf


# --- Windows apps ---------------------------------------------------------------------------


def _case_test_the_gate_lets_app_managers_through(command):
    assert shell.command_escape_reason(ROOT, command) is None
    assert shell.app_manager(command) in shell.APP_MANAGERS


def test_the_gate_lets_app_managers_through():
    each_case(
        _case_test_the_gate_lets_app_managers_through,
        "command",
        [
            "winget install --id Git.Git --accept-source-agreements --accept-package-agreements",
            "winget uninstall Git.Git",
            "choco uninstall git -y",
            "scoop uninstall ripgrep",
            'powershell -c "winget uninstall Git.Git"',
        ],
        autouse=("_clean",),
    )


def test_other_system_package_managers_stay_refused():
    for command in ("apt install x", "brew install x", "sudo apt remove x"):
        assert "changes the machine" in shell.command_escape_reason(ROOT, command)
    assert shell.app_manager("pip install wingetx") is None
    assert shell.app_manager("echo winget-notes") is None

    # Auto mode (/auto) runs it unasked: it asks only for a PR or a merge.


def _case_test_an_app_change_asks_whatever_would_approve_it(auto):
    args = {"command": "winget uninstall Git.Git"}
    console, buf = _console(["n"])
    assert confirm_action(console, "run_shell", args, "", auto) is False
    console, buf = _console(["y"])
    assert confirm_action(console, "run_shell", args, "", auto) is True
    out = buf.getvalue()
    assert "it asks every time" in out and "Do you want to run this command?" in out


def test_an_app_change_asks_whatever_would_approve_it():
    each_case(
        _case_test_an_app_change_asks_whatever_would_approve_it,
        "auto",
        [
            AutoApprove(full_auto=True),
            AutoApprove(shell=True),
            AutoApprove(commands=["winget"]),
            AutoApprove(files=True),
        ],
        autouse=("_clean",),
    )


def test_an_app_change_is_never_offered_as_an_always_allow_rule():
    auto = AutoApprove(save_rule=lambda rule: None)
    console, buf = _console(["n"])
    confirm_action(console, "run_shell", {"command": "choco install git"}, "", auto)
    out = buf.getvalue()
    assert "always allow" not in out and "[y/N/q=quit]" in out
    console, buf = _console(["n"])
    confirm_action(console, "run_shell", {"command": "npm test"}, "", auto)
    assert "always allow" in buf.getvalue()  # ordinary commands still offer it


def test_the_rules_say_uninstalls_and_apps_are_allowed():
    from pathlib import Path

    import minni_code

    text = (
        Path(minni_code.__file__).parent / "memory" / "OnDemandMemory" / "boundaries.md"
    ).read_text(encoding="utf-8")
    for phrase in ("pip install/uninstall", "npm install/uninstall", "uv tool install/uninstall"):
        assert phrase in text
    assert "winget, choco or scoop" in text and "asks every time" in text


# --- /mcp remove ----------------------------------------------------------------------------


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


def _answers(state, *replies):
    it = iter(replies)
    state.console.input = lambda *a, **k: next(it)


def _write_user_servers(servers: dict):
    config_module.USER_CONFIG_PATH.write_text(
        json.dumps({"mcp_servers": servers}), encoding="utf-8"
    )


def test_mcp_remove_deletes_the_entry_the_token_and_the_saved_list(tmp_path, monkeypatch):
    from minni_code.mcp import servers as mcp_servers
    from minni_code.mcp import session

    monkeypatch.setattr(github, "gh_token", lambda timeout=0: None)
    _write_user_servers({"github": github.ENTRY, "other": {"command": "x"}})
    session.reset()
    github.save_token(PAT)
    cache = mcp_servers.cache_path("github")
    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_text("[]", encoding="utf-8")
    state, buf = _state(tmp_path)
    _answers(state, "y")
    handle_command("/mcp remove github", state)
    data = json.loads(config_module.USER_CONFIG_PATH.read_text(encoding="utf-8"))
    assert list(data["mcp_servers"]) == ["other"]
    assert github.saved_token() is None and not cache.exists()
    out = buf.getvalue()
    assert "Removed github." in out and "asks to connect GitHub again" in out
    session.reset()


def test_mcp_remove_asks_first_and_no_changes_nothing(tmp_path):
    from minni_code.mcp import session

    _write_user_servers({"other": {"command": "x"}})
    session.reset()
    state, buf = _state(tmp_path)
    _answers(state, "n")
    handle_command("/mcp remove other", state)
    data = json.loads(config_module.USER_CONFIG_PATH.read_text(encoding="utf-8"))
    assert "other" in data["mcp_servers"] and "Nothing changed." in buf.getvalue()
    session.reset()


def test_mcp_remove_leaves_a_projects_servers_to_the_project(tmp_path):
    from minni_code.mcp import session

    (tmp_path / ".minnicode.json").write_text(
        json.dumps({"mcp_servers": {"proj": {"command": "x"}}}), encoding="utf-8"
    )
    _write_user_servers({})
    session.reset()
    state, buf = _state(tmp_path)
    state.console.input = lambda *a, **k: pytest.fail("asked for a project server")
    handle_command("/mcp remove proj", state)
    assert "remove it there" in buf.getvalue()
    handle_command("/mcp remove nope", state)
    assert "MinniCode has no MCP server called nope" in buf.getvalue()
    session.reset()
