"""Dead ends found by a first-time-user walk (CLI and an app, Claude Haiku through the user's
own Claude login, sealed MINNI_CODE_HOME). One test per fix."""

# The walk's tests are split by what each one protects; the rest:
#  tests/memory/test_first_user_walk.py, tests/tools/test_first_user_walk.py
from tests import child_env


def _state(tmp_path):
    import io

    from rich.console import Console

    from minni_code.cli.commands import SessionState
    from minni_code.core.config import Config
    from minni_code.safety import AutoApprove

    out = io.StringIO()
    state = SessionState(
        console=Console(file=out, width=200),
        cfg=Config(provider="claude", model="haiku", root=str(tmp_path)),
        client=None,
        auto=AutoApprove(),
        messages=[{"role": "system", "content": "s"}],
        session_usage={},
        session_id="20261118-112618-a413f631",
    )
    return state, out


SAVED = [
    {
        "id": "20261118-112618-a413f631",
        "updated": "2026-11-18 11:27",
        "turns": 1,
        "provider": "claude",
        "model": "haiku",
        "root": "C:/proj",
    }
]


def test_resume_and_continue_are_not_unknown_commands(tmp_path, monkeypatch):
    # Walk step: a Claude Code user typed /resume and got "Unknown command /resume".
    from minni_code.cli import commands
    from minni_code.engine import sessions

    monkeypatch.setattr(sessions, "list_sessions", lambda *a, **k: SAVED)
    for typed in ("/resume", "/continue", "/sessions"):
        state, out = _state(tmp_path)
        commands.handle_command(typed, state)
        text = out.getvalue()
        assert "Unknown command" not in text, typed
        assert "20261118-112618-a413f631" in text
        # How to pick one up is on screen, not only in /help.
        assert "minnicode --resume <id>" in text and "minnicode --continue" in text


def test_new_for_a_project_that_exists_says_how_to_open_it(tmp_path, monkeypatch, capsys):
    # Walk step: a second `minnicode new demo` ended at "... already exists." (exit 2).
    import sys

    from minni_code import workspace
    from minni_code.cli import workspace_cli

    top = tmp_path / "MinniCode"
    top.mkdir()
    monkeypatch.setenv(workspace.ENV, str(top))
    for name in (
        workspace.ANY_ROOT_ENV,
        child_env.CHILD,
        "MINNI_RUN_PARENT",
        "MINNI_CODE_HOME",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "profile"))
    monkeypatch.setenv("HOME", str(tmp_path / "profile"))
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False, raising=False)
    assert workspace_cli.run(["new", "demo"]) == 0
    capsys.readouterr()
    assert workspace_cli.run(["new", "demo"]) == 2
    err = capsys.readouterr().err
    assert "already exists" in err
    assert "To open it: minnicode demo" in err
