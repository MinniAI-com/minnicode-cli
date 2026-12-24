"""The CLI audit's follow-ups, apart from the icon (tests/install/test_winicon.py) and the memory
guard (tests/memory/test_auto_save.py)."""

import io
import sys

from rich.console import Console

from minni_code import __main__ as entry
from minni_code.cli import commands
from minni_code.cli import input as input_mod
from minni_code.safety import auto_mode_asks
from tests.cases import each_case

# --- 3. --help is not pitched as free models (the Open-LLM rule) ------------------------------


def test_the_help_line_names_keys_and_the_claude_plan_not_free_models():
    text = entry.build_parser().format_help()
    assert "free open models" not in text
    assert "your own keys" in text  # Minni AI wording


# --- 4. git pull asks in auto mode, like a merge ------------------------------------------------


def _case_test_a_git_pull_asks_in_auto_mode(tmp_path, command):
    assert auto_mode_asks(str(tmp_path), "run_shell", {"command": command})


def test_a_git_pull_asks_in_auto_mode(tmp_path):
    each_case(
        _case_test_a_git_pull_asks_in_auto_mode,
        "command",
        [
            "git pull",
            "git pull origin main",
            "git -C repo pull --rebase",
            "git.exe pull",
            'g"i"t pull',
            # Each shell's own escape: cmd drops a ^, sh a backslash (sh reads gi^t as a
            # program of that name, so that row passed nothing on Linux).
            "gi^t pull" if sys.platform == "win32" else "gi\\t pull",
        ],
        tmp_path=tmp_path,
    )


def _case_test_other_git_commands_still_run_unasked(tmp_path, command):
    assert auto_mode_asks(str(tmp_path), "run_shell", {"command": command}) is None


def test_other_git_commands_still_run_unasked(tmp_path):
    each_case(
        _case_test_other_git_commands_still_run_unasked,
        "command",
        ["git status", "git fetch origin", "git push", "pull-stats"],
        tmp_path=tmp_path,
    )


# --- 5. /spawn and /approve only where run tracking is on --------------------------------


def test_without_run_tracking_spawn_and_approve_are_not_offered():
    shown = input_mod.shown_commands()
    assert "/spawn" not in shown and "/approve" not in shown and "/plan" in shown
    text = commands._help_text()
    assert "/spawn" not in text and "/approve" not in text
    assert "/sessions" in text and "/mcp" in text  # the entries around them stay whole


def test_spawn_typed_without_tracking_says_so_plainly(tmp_path):
    out = io.StringIO()
    state = type("S", (), {})()
    state.console = Console(file=out, width=200)
    state.cfg = type("C", (), {"root": str(tmp_path)})()
    commands.handle_command("/spawn do things", state)
    text = out.getvalue()
    assert "not on here" in text and "minni login" not in text and "delegate_task" not in text
    commands.handle_command("/approve", state)
    assert "no run is waiting on you" in out.getvalue()


# --- 6. /provider typed alone: tests/engine/test_session_ux.py -----------------------------------

# --- 8. The input's hint fits the folder --------------------------------------------------------


def test_the_empty_input_says_enter_prompt_in_every_folder(tmp_path):
    # The empty input says "Enter Prompt" (it was a Try "..." per folder).
    from minni_code.cli import ui

    assert ui.PLACEHOLDER == "Enter Prompt"
    assert ui.placeholder(str(tmp_path)) == "Enter Prompt"  # an empty folder
    (tmp_path / "app.py").write_text("print(1)\n")
    (tmp_path / "tests").mkdir()
    assert ui.placeholder(str(tmp_path), "pytest -q") == "Enter Prompt"  # one with tests
    assert ui.placeholder(str(tmp_path / "gone")) == "Enter Prompt"


def test_the_reader_shows_the_folders_hint():
    seen = {}

    class Session:
        completer = None
        style = None

        def prompt(self, prompt, placeholder, default):
            seen["hint"] = placeholder[0][1]
            return "x"

    reader = input_mod.InputReader(Console(file=io.StringIO()), force_plain=True, hint=lambda: "H")
    reader._session, reader._style_theme = Session(), None
    reader._read_line("> ")
    assert seen["hint"] == "H"


# --- 9. /test with no test command offers the one it can detect ---------------------------------


def _case_test_the_test_command_is_detected_from_the_projects_files(tmp_path, files, expected):
    from minni_code.tools import testing

    for name, text in files.items():
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(text)
    assert testing.detect_command(str(tmp_path)) == expected


def test_the_test_command_is_detected_from_the_projects_files(tmp_path):
    each_case(
        _case_test_the_test_command_is_detected_from_the_projects_files,
        "files, expected",
        [
            ({"package.json": '{"scripts": {"test": "vitest run"}}'}, "npm test"),
            (
                {"package.json": '{"scripts": {"test": "echo \\"Error: no test specified\\""}}'},
                None,
            ),
            ({"tests/test_app.py": "def test_x(): pass\n"}, "python -m pytest -q"),
            ({"pyproject.toml": "[tool.pytest.ini_options]\n"}, "python -m pytest -q"),
            ({"Cargo.toml": "[package]\n"}, "cargo test"),
            ({"go.mod": "module x\n"}, "go test ./..."),
            ({"app.py": "print(1)\n"}, None),
            ({}, None),
        ],
        tmp_path=tmp_path,
    )


def _test_state(tmp_path):
    from minni_code.cli.commands import SessionState
    from minni_code.core.config import Config
    from minni_code.safety import AutoApprove

    out = io.StringIO()
    state = SessionState(
        console=Console(file=out, width=200),
        cfg=Config(provider="nvidia", model=None, root=str(tmp_path)),
        client=None,
        auto=AutoApprove(),
        messages=[{"role": "system", "content": "s"}],
        session_usage={},
        session_id="t",
    )
    return state, out


def _run_test_command(state, monkeypatch, answer):
    from minni_code import safety
    from minni_code.tools import shell

    ran = []
    monkeypatch.setattr(safety, "ask", lambda console, prompt: answer)
    monkeypatch.setattr(shell, "run_shell", lambda root, cmd, timeout=None: ran.append(cmd) or "ok")
    commands.handle_command("/test", state)
    return ran


def test_test_offers_the_detected_command_and_saves_it_on_a_yes(tmp_path, monkeypatch):
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_app.py").write_text("def test_x(): pass\n")
    state, out = _test_state(tmp_path)
    assert _run_test_command(state, monkeypatch, "y") == ["python -m pytest -q"]
    assert state.cfg.test_command == "python -m pytest -q"
    saved = (tmp_path / ".minnicode.json").read_text()
    assert "python -m pytest -q" in saved


def test_test_runs_nothing_on_a_no(tmp_path, monkeypatch):
    (tmp_path / "go.mod").write_text("module x\n")
    state, out = _test_state(tmp_path)
    assert _run_test_command(state, monkeypatch, "") == []
    assert state.cfg.test_command is None and not (tmp_path / ".minnicode.json").exists()
    assert "/settings" in out.getvalue()


def test_a_command_waiting_for_trust_is_never_guessed_past(tmp_path, monkeypatch):
    (tmp_path / "go.mod").write_text("module x\n")
    state, out = _test_state(tmp_path)
    state.cfg.untrusted_project_keys = ["test_command"]
    assert _run_test_command(state, monkeypatch, "y") == []
    assert "/trust" in out.getvalue()


# --- 10. diagnose leaves the user's own slips out -----------------------------------------------


def _case_test_the_users_own_slips_are_not_problems(message):
    from minni_code.support import diagnose

    assert diagnose.problem_message({"kind": "error", "message": message}) is None


def test_the_users_own_slips_are_not_problems():
    each_case(
        _case_test_the_users_own_slips_are_not_problems,
        "message",
        [
            "usage: /provider nvidia|openrouter|claude|local",
            "Unknown command /provdier. Type /help.",
            "no memory named x; no saved memories",
            commands.NO_TEST_COMMAND,
            commands.UNTRUSTED_TEST_COMMAND,
            "/spawn needs Minni run tracking (your company's Minni admin turns it on).",
            "/spawn is for teams with Minni run tracking, which is not on here.",
            "'abc' is not a number",
        ],
    )


def test_real_errors_still_are():
    from minni_code.support import diagnose

    for message in ("Compaction failed: boom", "The update did not finish: x"):
        assert diagnose.problem_message({"kind": "error", "message": message}) == message
