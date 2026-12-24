"""github_token: the model checks, removes and adds the user's GitHub sign-in by asking; a new token
is pasted into a hidden prompt and never passes through the model."""

import io
import json

import pytest
from rich.console import Console

from minni_code.cli import clipboard
from minni_code.core import config as config_module
from minni_code.core.config import Config
from minni_code.mcp import github, tokens
from minni_code.mcp import servers as mcp_servers
from minni_code.mcp import session as mcp_session
from minni_code.mcp import tools as mcp_tools
from minni_code.mcp.oauth import NeedsSignIn
from minni_code.safety import AutoApprove
from minni_code.tools.schemas import DANGER_CLASS, TOOL_SCHEMAS

GH = "gho_" + "a" * 36
PAT = "github_pat_" + "b" * 40


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    tokens.reset()
    mcp_session.reset()
    monkeypatch.setattr(github, "gh_token", lambda timeout=0: None)
    monkeypatch.setattr("webbrowser.open", lambda *a, **k: True)
    monkeypatch.setattr(clipboard, "copy", lambda text: True)
    yield
    tokens.reset()
    mcp_session.reset()


@pytest.fixture
def started(monkeypatch):
    calls = []

    def start(self, timeout=0):
        calls.append(self.spec.name)
        self.state = "running"
        return self

    monkeypatch.setattr(mcp_servers.Server, "start", start)
    return calls


def _run(tmp_path, args, answers=(), auto=None, secret=None):
    buf = io.StringIO()
    console = Console(file=buf, force_terminal=False, width=200)
    replies = iter(answers)
    console.input = lambda prompt="", password=False, **k: (secret if password else next(replies))
    cfg = Config(provider="nvidia", model=None, root=str(tmp_path))
    out = mcp_tools.execute(console, cfg, auto or AutoApprove(), "github_token", args, set())
    return out, buf.getvalue()


def _entries():
    data = json.loads(config_module.USER_CONFIG_PATH.read_text(encoding="utf-8"))
    return data.get("mcp_servers", {})


def test_the_tool_is_offered_always_and_takes_no_token():
    names = [t["function"]["name"] for t in TOOL_SCHEMAS]
    assert "github_token" in names and DANGER_CLASS["github_token"] == "risky"
    schema = next(t for t in TOOL_SCHEMAS if t["function"]["name"] == "github_token")
    assert set(schema["function"]["parameters"]["properties"]) == {"action", "which"}


def test_status_says_there_is_no_sign_in(tmp_path):
    out, _ = _run(tmp_path, {"action": "status"})
    assert "Token: none" in out and "not set up" in out


def test_add_reads_a_hidden_paste_saves_it_sets_up_github_and_connects(tmp_path, started):
    out, shown = _run(tmp_path, {"action": "add"}, secret=PAT)
    assert github.saved_token() == PAT
    assert "github" in _entries() and started == ["github"]
    assert "GitHub connected." in out and "Set up GitHub" in out
    assert PAT not in out and PAT not in shown
    assert github.TOKEN_PAGE in shown and "copied to your clipboard" in shown


def test_add_with_nothing_pasted_is_declined(tmp_path):
    out, _ = _run(tmp_path, {"action": "add"}, secret="")
    assert out == mcp_tools.DECLINED and github.saved_token() is None


def test_add_refuses_what_is_not_a_token(tmp_path):
    out, _ = _run(tmp_path, {"action": "add"}, secret="hunter2")
    assert out.startswith("Not saved") and github.saved_token() is None


def test_a_token_in_the_arguments_is_refused_and_never_saved(tmp_path):
    out, _ = _run(tmp_path, {"action": "add", "which": PAT}, secret=PAT)
    assert "never pass a token" in out and "revoke" in out
    assert github.saved_token() is None


def test_remove_asks_then_deletes_the_saved_token(tmp_path):
    github.save_token(PAT)
    out, _ = _run(tmp_path, {"action": "remove"}, answers=["n"])
    assert out == mcp_tools.DECLINED and github.saved_token() == PAT
    out, _ = _run(tmp_path, {"action": "remove"}, answers=["y"])
    assert "saved GitHub token is deleted" in out and github.saved_token() is None


def test_remove_gh_signs_the_github_cli_out(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(github, "gh_logout", lambda timeout=0: calls.append(1) or "")
    out, _ = _run(tmp_path, {"action": "remove", "which": "gh"}, answers=["y"])
    assert calls == [1] and "signed out of github.com" in out


def test_auto_mode_removes_without_asking(tmp_path):
    github.save_token(PAT)
    out, _ = _run(tmp_path, {"action": "remove"}, auto=AutoApprove(auto_mode=True))
    assert github.saved_token() is None and "deleted" in out


def test_a_bad_action_is_an_error(tmp_path):
    out, _ = _run(tmp_path, {"action": "rotate"})
    assert "action must be status, remove or add" in out


def test_a_refused_gh_login_falls_back_to_the_saved_token():
    github.save_token(PAT)
    auth = github.GitHubAuth(gh=lambda: GH)
    assert auth.token() == GH
    auth.refresh()  # GitHub said 401 to the gh login
    assert auth.token() == PAT
    with pytest.raises(NeedsSignIn, match="the token saved"):
        auth.refresh()  # and then to the saved one too


def test_clipboard_copy_never_raises(monkeypatch):
    monkeypatch.undo()
    monkeypatch.setattr(clipboard, "_command", lambda: ["no-such-clipboard-tool-xyz"])
    assert clipboard.copy("https://example.com") is False
    assert clipboard.note("") == ""
