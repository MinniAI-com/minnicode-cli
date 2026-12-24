"""/settings: the menu logic through injected drivers, persistence to the user
config, and the real prompt_toolkit dialogs driven through a pipe."""

import io
import json
from types import SimpleNamespace

import pytest
from rich.console import Console

from minni_code.cli import settings, ui
from minni_code.cli.commands import HELP, SessionState, handle_command
from minni_code.cli.input import SLASH_COMMANDS
from minni_code.core.config import Config, load_config
from minni_code.llm.client import BackendError
from tests import fake_keys as fk


class Catalog:
    def __init__(self, models=("m-1", "m-2", "m-3"), error=None):
        self.models, self.error = list(models), error

    def list_models(self):
        if self.error == "down":
            raise BackendError("backend unreachable")
        info = {"default_model": "m-default", "models": self.models}
        if self.error:
            info["error"] = self.error
        return {"providers": {"nvidia": info, "other": {"models": ["x"]}}}


def scripted(answers):
    """A chooser/texter that returns the scripted answers in order and records
    every call (title, default) so a test can assert what was offered."""
    calls = []
    queue = list(answers)

    def driver(title, text, *rest):
        calls.append((title, rest[-1] if rest else None, rest[0] if len(rest) > 1 else None))
        return queue.pop(0) if queue else None

    driver.calls = calls
    return driver


@pytest.fixture
def state(tmp_path, monkeypatch):
    user_cfg = tmp_path.parent / "user" / "config.json"
    monkeypatch.setattr(settings, "USER_CONFIG_PATH", user_cfg)
    ui.set_theme("nebula")
    buf = io.StringIO()
    console = Console(file=buf, force_terminal=False, width=100)
    cfg = Config(
        provider="nvidia",
        model=None,
        root=str(tmp_path),
    )
    st = SessionState(
        console,
        cfg,
        Catalog(),
        SimpleNamespace(files=False, shell=False),
        [{"role": "system", "content": "sys"}],
        {"input_tokens": 0, "output_tokens": 0},
    )
    st.buf, st.user_cfg = buf, user_cfg
    return st


def user_config(state):
    return json.loads(state.user_cfg.read_text(encoding="utf-8"))


# --- persistence ---


def test_save_user_settings_merges_and_none_deletes(tmp_path):
    path = tmp_path / "cfg" / "config.json"
    settings.save_user_settings({"a": 1, "b": "x"}, path)
    settings.save_user_settings({"b": None, "c": [1]}, path)
    assert json.loads(path.read_text()) == {"a": 1, "c": [1]}
    assert not path.with_suffix(".json.tmp").exists()


def test_config_loads_theme_and_save_sessions(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    user = tmp_path.parent / "u.json"
    user.write_text(json.dumps({"theme": "blue", "save_sessions": False}))
    cfg = load_config(SimpleNamespace(), user_config_path=user)
    assert cfg.theme == "blue" and cfg.save_sessions is False
    user.write_text("{}")
    cfg = load_config(SimpleNamespace(), user_config_path=user)
    assert cfg.theme == "nebula" and cfg.save_sessions is True


# --- menu ---


def test_menu_lists_every_setting_with_current_values(state):
    state.cfg.model, state.cfg.test_command = "m-2", "pytest -q"
    rows = dict(settings.menu_rows(state))
    assert set(rows) == {
        "model",
        "auto_mode",
        "nvidia_key",
        "anthropic_key",
        "local",
        "start",
        "openrouter_key",
        "compact",
        "reminder",
        "thinking",
        "test_command",
        "allowed",
        "save_sessions",
        "memory_sources",
        "memory_upkeep",
        "memory_delivery",
        "memory_capture",
        "admin_mode",
        "helper_reads_errors",
        "helper_fixes",
        "helper_sends_reports",
        "reports_ai_reading",
        "reports",
    }
    assert "none for this folder" in rows["allowed"]
    assert rows["helper_sends_reports"].endswith("off")  # off until the user says yes
    assert rows["helper_reads_errors"].endswith("off")  # off until the user says yes
    assert rows["helper_fixes"].endswith("off")
    assert "m-2" in rows["model"] and "nvidia" in rows["model"]
    assert rows["nvidia_key"].endswith("not set")  # the why lives in the hint line
    assert "600,000" in rows["compact"]
    assert "every 12" in rows["reminder"]
    assert "pytest -q" in rows["test_command"]
    assert "on" in rows["save_sessions"]
    assert rows["openrouter_key"].endswith("not set")
    assert "(" not in rows["openrouter_key"] and "(" not in rows["local"]


def test_menu_has_two_levels_and_every_row_has_a_hint(state):
    groups = dict(settings.group_rows(state))
    assert list(groups) == ["provider", "session", "project"]
    assert groups["provider"].startswith("Models")  # the terminal's Models screen
    assert "600k" in groups["session"] and "no test command" in groups["project"]
    keys = [k for k, _ in settings.menu_rows(state)]
    assert [k for g, _, _ in settings.GROUPS for k, _ in settings.rows_in(g, state)] == keys
    assert set(keys) | set(groups) <= set(settings.HINTS)
    assert all(len(settings.one_line(h)) == len(h) for h in settings.HINTS.values())


def test_opening_a_group_then_esc_returns_to_the_groups(state):
    choose = scripted(["session", None, None])
    settings.run_settings(state, choose=choose, ask_text=scripted([]))
    titles = [c[0] for c in choose.calls]
    assert titles == ["MinniCode settings", "Settings > Session", "MinniCode settings"]
    assert [v for v, _ in choose.calls[1][2]] == [
        "compact",
        "reminder",
        "thinking",
        "save_sessions",
        "memory_sources",
        "memory_upkeep",
        "memory_delivery",
        "memory_capture",
        "admin_mode",
        "helper_reads_errors",
        "helper_fixes",
        "helper_sends_reports",
        "reports_ai_reading",
        "reports",
    ]


def test_key_row_shows_only_the_last_four_characters(state):
    state.cfg.openrouter_api_key = "sk-or-v1-abcdef123456"
    row = dict(settings.menu_rows(state))["openrouter_key"]
    assert "...3456" in row and "abcdef" not in row


def test_replacing_the_key_updates_config_client_and_file(state, monkeypatch):
    from minni_code.cli import onboarding

    monkeypatch.setattr(onboarding, "validate_openrouter_key", lambda key: None)
    sent = []
    state.client.set_openrouter_api_key = sent.append
    settings.run_settings(
        state,
        choose=scripted(["openrouter_key", onboarding._PASTE, "done"]),
        ask_text=scripted([fk.openrouter("0e0e")]),
    )
    assert state.cfg.openrouter_api_key == fk.openrouter("0e0e")
    assert sent == [fk.openrouter("0e0e")]
    assert json.loads(state.user_cfg.read_text())["openrouter_api_key"] == fk.openrouter("0e0e")


def test_esc_on_the_menu_changes_nothing(state):
    settings.run_settings(state, choose=scripted([None]), ask_text=scripted([]))
    assert state.cfg.model is None and not state.user_cfg.exists()


def test_done_leaves_the_menu(state):
    choose = scripted(["done"])
    settings.run_settings(state, choose=choose, ask_text=scripted([]))
    assert len(choose.calls) == 1


def test_model_pick_from_live_catalog_applies_for_this_session_only(state):
    # A pick here used to persist to config.json and win over the
    # free default on every future launch. It is session-only now -- see
    # config.DEFAULT_PROVIDER/DEFAULT_MODEL_ID and settings._set_model.
    choose = scripted(["model", "m-2", "done"])
    settings.run_settings(state, choose=choose, ask_text=scripted([]))
    assert state.cfg.model == "m-2"
    assert not state.user_cfg.exists()  # nothing written to disk at all
    title, default, _ = choose.calls[1]
    assert "nvidia" in title and default == ""  # current = provider default
    assert "model set to m-2" in state.buf.getvalue()
    assert "for this session" in state.buf.getvalue()


def test_model_default_option_clears_the_override(state):
    state.cfg.model = "m-3"
    settings.run_settings(state, choose=scripted(["model", "", None]), ask_text=scripted([]))
    assert state.cfg.model is None
    assert not state.user_cfg.exists()  # still never written


def test_model_offers_provider_default_first_then_the_catalog(state):
    seen = {}

    def choose(title, text, options, default):
        if title.startswith("Model"):
            seen["options"] = options
            return None
        return "model" if "options" not in seen else None

    settings.run_settings(state, choose=choose, ask_text=scripted([]))
    values = [v for v, _ in seen["options"]]
    assert values == ["", "m-1", "m-2", "m-3"]
    assert "m-default" in seen["options"][0][1]


def test_model_falls_back_to_text_when_backend_is_down(state):
    state.client = Catalog(error="down")
    ask = scripted(["typed-model"])
    settings.run_settings(state, choose=scripted(["model", None]), ask_text=ask)
    assert state.cfg.model == "typed-model"
    assert "backend unreachable" in state.buf.getvalue()
    assert ask.calls[0][0] == "Model id"


def test_model_falls_back_to_text_when_provider_reports_an_error(state):
    state.client = Catalog(models=(), error="NVIDIA_API_KEY not set")
    settings.run_settings(state, choose=scripted(["model", None]), ask_text=scripted(["m-x"]))
    assert state.cfg.model == "m-x"
    assert "NVIDIA_API_KEY not set" in state.buf.getvalue()


def test_there_is_one_theme_and_no_theme_setting(state):
    # One colour scheme, and no setting to choose another.
    assert list(ui.THEMES) == ["nebula"]
    assert "theme" not in settings.HANDLERS and "theme" not in dict(settings.menu_rows(state))
    assert ui.set_theme("blue") == "nebula"  # a theme saved by an older version


def test_unknown_theme_name_falls_back_to_default():
    assert ui.set_theme("neon-pink") == "nebula"
    assert ui.accent() == "#8f7bff"


def test_compact_preset_and_custom_and_invalid(state):
    settings.run_settings(state, choose=scripted(["compact", 100_000, None]), ask_text=scripted([]))
    assert state.cfg.compact_at_tokens == 100_000
    assert user_config(state)["compact_at_tokens"] == 100_000

    settings.run_settings(
        state, choose=scripted(["compact", "custom", None]), ask_text=scripted(["80,000"])
    )
    assert state.cfg.compact_at_tokens == 80_000

    settings.run_settings(
        state, choose=scripted(["compact", "custom", None]), ask_text=scripted(["lots"])
    )
    assert state.cfg.compact_at_tokens == 80_000
    assert "not a number" in state.buf.getvalue()

    settings.run_settings(
        state, choose=scripted(["compact", "custom", None]), ask_text=scripted(["100"])
    )
    assert state.cfg.compact_at_tokens == 80_000
    assert "at least 5,000" in state.buf.getvalue()


def test_reminder_off_and_custom(state):
    settings.run_settings(state, choose=scripted(["reminder", 0, None]), ask_text=scripted([]))
    assert state.cfg.reminder_every == 0
    assert user_config(state)["reminder_every"] == 0
    assert "reminders off" in state.buf.getvalue()

    settings.run_settings(
        state, choose=scripted(["reminder", "custom", None]), ask_text=scripted(["9"])
    )
    assert state.cfg.reminder_every == 9
    settings.run_settings(
        state, choose=scripted(["reminder", "custom", None]), ask_text=scripted(["-1"])
    )
    assert state.cfg.reminder_every == 9


def test_test_command_goes_to_the_project_config_and_refreshes_the_prompt(state, tmp_path):
    from minni_code.tools import testing

    settings.run_settings(
        state, choose=scripted(["test_command", None]), ask_text=scripted(["pytest -q tests"])
    )
    assert state.cfg.test_command == "pytest -q tests"
    project = json.loads((tmp_path / ".minnicode.json").read_text())
    assert project["test_command"] == "pytest -q tests"
    assert not state.user_cfg.exists()  # project setting, not a user one
    assert state.messages[0]["content"] != "sys"  # system prompt rebuilt
    assert testing._TEST_COMMAND == "pytest -q tests"
    assert ".minnicode.json" in state.buf.getvalue()


def test_save_sessions_toggle_updates_live_state_and_persists(state):
    settings.run_settings(
        state, choose=scripted(["save_sessions", False, None]), ask_text=scripted([])
    )
    assert state.save_sessions is False and state.cfg.save_sessions is False
    assert user_config(state)["save_sessions"] is False
    settings.run_settings(
        state, choose=scripted(["save_sessions", True, None]), ask_text=scripted([])
    )
    assert state.save_sessions is True


def test_cancelling_a_submenu_returns_to_the_menu(state):
    choose = scripted(["save_sessions", None, "compact", None, None])
    settings.run_settings(state, choose=choose, ask_text=scripted([]))
    titles = [c[0] for c in choose.calls]
    assert titles == [
        "MinniCode settings",
        "Save sessions",
        "Settings > Session",
        "Compact at",
        "Settings > Session",
        "MinniCode settings",
    ]
    assert ui.theme_name() == "nebula"


def test_slash_settings_is_wired_into_commands_help_and_completion(state, monkeypatch):
    called = {}
    monkeypatch.setattr(settings, "run_settings", lambda st, **kw: called.setdefault("state", st))
    assert handle_command("/settings", state) is True
    assert called["state"] is state
    assert "/settings" in HELP and "/settings" in SLASH_COMMANDS


def test_agent_save_session_honours_the_live_toggle(state, monkeypatch):
    from minni_code.engine import agent

    writes = []
    monkeypatch.setattr(agent.sessions, "save", lambda *a, **k: writes.append(a))
    state.save_sessions = False
    agent._save_session(state)
    assert writes == []
    state.save_sessions = True
    agent._save_session(state)
    assert len(writes) == 1


# --- plain console drivers ---


def _plain_console(answers):
    buf = io.StringIO()
    console = Console(file=buf, force_terminal=False, width=100)
    queue = list(answers)
    console.input = lambda *a, **kw: queue.pop(0)
    return console, buf


def test_plain_choose_by_number_enter_keeps_and_q_backs_out():
    console, buf = _plain_console(["2", "", "q", "9", "abc", "2"])
    choose = settings.plain_choose(console)
    options = [("a", "Alpha"), ("b", "Beta")]
    assert choose("T", "text", options, "a") == "b"
    assert choose("T", "text", options, "a") == "a"
    assert choose("T", "text", options, "a") is None
    # A wrong number and wrong text ask again; the next right one counts.
    assert choose("T", "text", options, "a") == "b"
    out = buf.getvalue()
    assert "1  Alpha   (Enter)" in out and "2  Beta" in out
    assert "Enter alone picks 1." in out
    assert "not a number between 1 and 2" in out


def test_plain_text_enter_keeps_dash_clears():
    console, _ = _plain_console(["", "-", "new"])
    ask = settings.plain_text(console)
    assert ask("T", "t", "old") == "old"
    assert ask("T", "t", "old") == ""
    assert ask("T", "t", "old") == "new"


def test_pick_drivers_uses_plain_console_without_an_editor(state):
    from minni_code.cli.input import set_active_reader

    set_active_reader(None)
    choose, ask = settings.pick_drivers(state.console)
    assert choose.__name__ == "choose" and ask.__name__ == "ask_text"


# --- the real dialogs, driven through a pipe ---


def _run_dialog(keys, fn, *args):
    from prompt_toolkit.application import create_app_session
    from prompt_toolkit.input import create_pipe_input
    from prompt_toolkit.output import DummyOutput

    with create_pipe_input() as pipe:
        with create_app_session(input=pipe, output=DummyOutput()):
            pipe.send_text(keys)
            return fn(*args)


OPTIONS = [("m-1", "m-1  first"), ("m-2", "m-2  second"), ("other", "zzz  unrelated")]


def test_dialog_choose_enter_picks_the_default():
    assert _run_dialog("\r", settings.dialog_choose, "T", "t", OPTIONS, "m-2") == "m-2"


def test_dialog_choose_arrow_keys_move():
    assert _run_dialog("\x1b[B\r", settings.dialog_choose, "T", "t", OPTIONS, "m-1") == "m-2"
    assert _run_dialog(
        "\x1b[B\x1b[B\x1b[B\r", settings.dialog_choose, "T", "t", OPTIONS, "m-1"
    ) == (
        "other"
    )  # clamped at the end
    assert _run_dialog("\x1b[A\r", settings.dialog_choose, "T", "t", OPTIONS, "m-1") == "m-1"


def test_dialog_choose_typing_filters_and_backspace_clears():
    assert _run_dialog("zz\r", settings.dialog_choose, "T", "t", OPTIONS, "m-1") == "other"
    assert _run_dialog("zz\x7f\x7f\r", settings.dialog_choose, "T", "t", OPTIONS, "m-1") == "m-1"
    assert _run_dialog("nomatch\r", settings.dialog_choose, "T", "t", OPTIONS, "m-1") is None


def test_dialog_choose_ctrl_c_backs_out():
    assert _run_dialog("\x03", settings.dialog_choose, "T", "t", OPTIONS, "m-1") is None


def test_dialog_text_enter_accepts_and_ctrl_c_cancels():
    assert _run_dialog(" extra\r", settings.dialog_text, "T", "t", "base") == "base extra"
    assert _run_dialog("\x03", settings.dialog_text, "T", "t", "base") is None


def test_dialog_renders_title_rows_and_hint_through_vt100():
    from prompt_toolkit.application import create_app_session
    from prompt_toolkit.data_structures import Size
    from prompt_toolkit.input import create_pipe_input
    from prompt_toolkit.output.vt100 import Vt100_Output

    screen = io.StringIO()
    output = Vt100_Output(screen, lambda: Size(rows=30, columns=90), term="xterm")
    with create_pipe_input() as pipe:
        with create_app_session(input=pipe, output=output):
            pipe.send_text("\x1b[B\r")
            picked = settings.dialog_choose("Colour theme", "pick one", OPTIONS, "m-1")
    assert picked == "m-2"
    rendered = screen.getvalue()
    for needle in ("Colour theme", "pick one", "m-1  first", "m-2  second", "Enter picks"):
        assert needle in rendered


def test_thinking_is_picked_and_saved(state):
    assert state.cfg.thinking == "off"
    settings.run_settings(state, choose=scripted(["thinking", "auto", None]), ask_text=scripted([]))
    assert state.cfg.thinking == "auto"
    assert user_config(state)["thinking"] == "auto"
    assert "thinking auto" in state.buf.getvalue()
