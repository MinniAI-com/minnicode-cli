"""Auto mode (/auto, --auto, /settings): every risky tool runs unasked except pull requests,
merges and a few risky steps; remembered per folder in the user config."""

import io
import json
import sys
import time
from types import SimpleNamespace

import pytest
from rich.console import Console

from minni_code import safety
from minni_code.cli import settings
from minni_code.cli.commands import SessionState, handle_command
from minni_code.cli.input import set_active_reader
from minni_code.core import config as config_module
from minni_code.core.config import Config, auto_mode_for_root, load_config, save_auto_mode
from minni_code.engine import session_life
from minni_code.safety import AutoApprove, confirm_action
from tests.cases import each_case


@pytest.fixture(autouse=True)
def _no_active_reader():
    set_active_reader(None)
    yield
    set_active_reader(None)


def _console(answers=()):
    buf = io.StringIO()
    console = Console(file=buf, force_terminal=False, width=120)
    it = iter(answers)
    console.input = lambda prompt="", **k: (buf.write(str(prompt)), next(it))[1]
    return console, buf


# Auto mode asks for permission only for PRs and merges.
def _case_test_auto_mode_asks_only_for_prs_and_merges(tool, args):
    console, buf = _console(["n"])
    assert confirm_action(console, tool, args, "preview", AutoApprove(auto_mode=True)) is False
    assert "Do you want to" in buf.getvalue()


def test_auto_mode_asks_only_for_prs_and_merges():
    each_case(
        _case_test_auto_mode_asks_only_for_prs_and_merges,
        "tool,args",
        [
            ("pr_create", {}),
            ("run_shell", {"command": "gh pr create --fill"}),
            ("run_shell", {"command": "gh pr merge 12 --merge"}),
            ("run_shell", {"command": "git merge --no-ff feature/x"}),
            ("run_shell", {"command": "pytest -q && git -C sub merge main"}),
            ("run_shell", {"command": "gh -R owner/repo pr create --fill"}),
            ("run_shell", {"command": "gh --repo owner/repo pr merge 12"}),
            ("run_shell", {"command": "gh --repo=owner/repo pr merge 12"}),
            ("run_shell", {"command": "gh.exe pr create --fill"}),
            ("run_shell", {"command": '"gh" pr merge 12'}),
            ("run_shell", {"command": "git.exe merge feature/x"}),
            ("run_shell", {"command": '"git" merge feature/x'}),
        ],
        autouse=("_no_active_reader",),
    )


def _case_test_auto_mode_runs_everything_else_unasked(tool, args):
    console, buf = _console([])
    assert confirm_action(console, tool, args, "preview", AutoApprove(auto_mode=True)) is True
    assert "Do you want to" not in buf.getvalue()
    # No "(auto mode: ...)" echo: the step's own line says what runs.
    assert "auto mode" not in buf.getvalue()


def test_auto_mode_runs_everything_else_unasked():
    each_case(
        _case_test_auto_mode_runs_everything_else_unasked,
        "tool,args",
        [
            ("write_file", {"path": "a.txt"}),
            ("delete_file", {"path": "a.txt"}),
            ("run_shell", {"command": "pytest"}),
            ("fetch_url", {"url": "https://example.com"}),
            ("git_commit", {"message": "x"}),
            ("git_push", {}),
            ("mcp_start", {"server": "x"}),
            ("mcp_call", {"server": "x"}),
            ("mcp_add", {"server": "x"}),
            ("github_token", {"action": "remove"}),
            ("save_memory", {"scope": "user"}),
            ("run_shell", {"command": "git push origin feature/x"}),
            ("run_shell", {"command": "git push origin main"}),
            ("run_shell", {"command": "winget install Git.Git"}),
            ("run_shell", {"command": 'python -c "print(1)"'}),
            ("run_shell", {"command": "git commit -m merge-notes"}),
        ],
        autouse=("_no_active_reader",),
    )


def _case_a_long_row_of_options(row, ending, asks):
    started = time.perf_counter()
    why = safety.auto_mode_asks("", "run_shell", {"command": row + ending})
    assert bool(why) == asks and time.perf_counter() - started < 2


def test_a_long_row_of_options_is_checked_at_once():
    """This once hung MinniCode: every two options more than doubled the time."""
    git, dashes, gh = "git" + " -c -c" * 18, "git" + " --a -!" * 18, "gh" + " --a -b" * 18
    each_case(
        _case_a_long_row_of_options,
        "row, ending, asks",
        [
            (git, " x", False),
            (git, " merge main", True),
            (git, " a=b pull", True),
            (dashes, " x", False),
            (dashes, " pull", True),
            (gh, " x", False),
            (gh, " c pr merge 1", True),
        ],
    )


def test_auto_mode_off_behaves_as_before():
    console, _ = _console(["n"])
    assert confirm_action(console, "write_file", {}, "p", AutoApprove(auto_mode=False)) is False


def test_save_and_read_back_per_folder(tmp_path):
    user = tmp_path / "u" / "config.json"
    here, other = str(tmp_path / "a"), str(tmp_path / "b")
    save_auto_mode(here, True, user)
    table = json.loads(user.read_text(encoding="utf-8"))["auto_mode"]
    assert auto_mode_for_root(table, here) is True
    assert auto_mode_for_root(table, other) is False
    save_auto_mode(here, False, user)
    table = json.loads(user.read_text(encoding="utf-8"))["auto_mode"]
    assert auto_mode_for_root(table, here) is False
    assert config_module.auto_mode_chosen(table, here)  # off is kept: not asked again
    assert not config_module.auto_mode_chosen(table, other)


def test_load_config_reads_this_folder(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    user = tmp_path.parent / "u" / "config.json"
    save_auto_mode(str(tmp_path), True, user)
    assert load_config(SimpleNamespace(), user_config_path=user).auto_mode is True
    save_auto_mode(str(tmp_path), False, user)
    assert load_config(SimpleNamespace(), user_config_path=user).auto_mode is False


def test_a_project_file_cannot_turn_it_on(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    key = config_module._root_key(str(tmp_path))
    (tmp_path / ".minnicode.json").write_text(
        json.dumps({"auto_mode": {key: True}}), encoding="utf-8"
    )
    cfg = load_config(SimpleNamespace(), user_config_path=tmp_path.parent / "u" / "config.json")
    assert cfg.auto_mode is False
    assert "auto_mode" in config_module.USER_ONLY_KEYS


def _state(tmp_path, monkeypatch):
    user = tmp_path.parent / "u2" / "config.json"
    monkeypatch.setattr(config_module, "USER_CONFIG_PATH", user)
    console, buf = _console()
    cfg = Config(provider="nvidia", model=None, root=str(tmp_path))
    state = SessionState(
        console=console,
        cfg=cfg,
        client=None,
        auto=AutoApprove(),
        messages=[{"role": "system", "content": "s"}],
        session_usage={"input_tokens": 0, "output_tokens": 0},
    )
    return state, buf, user


def test_auto_command_toggles_and_saves(tmp_path, monkeypatch):
    state, buf, user = _state(tmp_path, monkeypatch)
    handle_command("/auto", state)
    assert state.auto.auto_mode is True and state.cfg.auto_mode is True
    saved = json.loads(user.read_text(encoding="utf-8"))["auto_mode"]
    assert auto_mode_for_root(saved, str(tmp_path)) is True
    handle_command("/auto off", state)
    assert state.auto.auto_mode is False and state.cfg.auto_mode is False
    saved = json.loads(user.read_text(encoding="utf-8"))["auto_mode"]
    assert saved == {config_module._root_key(str(tmp_path)): False}
    buf.truncate(0)
    handle_command("/auto status", state)
    assert "off" in buf.getvalue()
    buf.truncate(0)
    handle_command("/auto bogus", state)
    assert "usage: /auto" in buf.getvalue()


def test_settings_row_shows_auto_mode(tmp_path):
    cfg = Config(provider="nvidia", model=None, root=str(tmp_path), auto_mode=True)
    state = SimpleNamespace(cfg=cfg, client=None, console=None, save_sessions=True)
    label = dict(settings.menu_rows(state))["auto_mode"]
    assert "Auto mode" in label and "on" in label


def test_the_auto_flag_reaches_the_session(tmp_path, monkeypatch):
    from minni_code import __main__ as entry
    from minni_code.cli import onboarding, stop_signals
    from minni_code.install import required_update

    seen = []
    monkeypatch.setattr(session_life, "run_session", lambda cfg, **kw: seen.append(kw) or 0)
    monkeypatch.setattr(entry, "prepare", lambda: None)
    monkeypatch.setattr(required_update, "check_at_launch", lambda **kw: None)
    monkeypatch.setattr(onboarding, "refresh_key_facts", lambda cfg: None)
    monkeypatch.setattr(stop_signals, "install", lambda: None)
    monkeypatch.setenv("MINNI_NVIDIA_API_KEY", "test-key")
    monkeypatch.chdir(tmp_path)
    for flags in (["--auto"], []):
        monkeypatch.setattr(sys, "argv", ["minnicode", "-p", "hi", *flags])
        with pytest.raises(SystemExit) as ended:
            entry._main()
        assert ended.value.code == 0
    assert [kw["auto_mode"] for kw in seen] == [True, False]


class _Reader:
    def __init__(self, answer):
        self.answer, self.asked = answer, []

    def choose(self, options, default=None, letters=None, header=None):
        self.asked.append((options, default, header))
        return self.answer


def test_the_start_question_is_asked_until_the_folder_has_a_choice(tmp_path, monkeypatch):
    # At the start, the user is asked whether they want auto mode, and the answer is saved.
    from minni_code.cli.commands import auto_mode_unasked, offer_auto_mode

    state, _, user = _state(tmp_path, monkeypatch)
    assert auto_mode_unasked(state)
    esc = _Reader(None)
    offer_auto_mode(state, esc)
    # Yes is the default and listed first; Esc leaves it unasked.
    options, default, _ = esc.asked[0]
    assert default is True and options[0][0] is True
    assert auto_mode_unasked(state) and not user.exists()
    yes = _Reader(True)
    offer_auto_mode(state, yes)
    assert state.auto.auto_mode is True
    assert auto_mode_for_root(
        json.loads(user.read_text(encoding="utf-8"))["auto_mode"], str(tmp_path)
    )
    assert not auto_mode_unasked(state)
    again = _Reader(True)
    offer_auto_mode(state, again)
    assert again.asked == []


def test_no_is_saved_too_so_it_is_not_asked_again(tmp_path, monkeypatch):
    from minni_code.cli.commands import auto_mode_unasked, offer_auto_mode

    state, _, _ = _state(tmp_path, monkeypatch)
    offer_auto_mode(state, _Reader(False))
    assert state.auto.auto_mode is False
    assert not auto_mode_unasked(state)


def test_auto_from_the_command_line_skips_the_question(tmp_path, monkeypatch):
    from minni_code.cli.commands import auto_mode_unasked

    state, _, _ = _state(tmp_path, monkeypatch)
    state.auto.auto_mode = True  # --auto for this run
    assert not auto_mode_unasked(state)
