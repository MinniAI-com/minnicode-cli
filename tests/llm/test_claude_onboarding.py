"""Choosing the user's own Claude subscription: the onboarding option, the /settings row,
the saved use_claude flag and where a session starts. The `claude` program is never run:
claudecli.login_status is replaced."""

import io
import json
from types import SimpleNamespace

import pytest
from rich.console import Console

from minni_code.__main__ import require_a_key
from minni_code.cli import onboarding, settings
from minni_code.core.config import Config, default_route, load_config
from minni_code.llm import claudecli
from minni_code.llm.client import MinniClient

pytestmark = pytest.mark.usefixtures("claude_plan_on")

SIGNED_IN = (True, "claude.ai")
SIGNED_OUT = (False, claudecli.LOGIN_HELP)


def scripted(answers):
    queue = list(answers)
    seen = []

    def driver(title, text, *rest):
        seen.append(rest[0] if rest else None)
        return queue.pop(0) if queue else None

    driver.seen = seen
    return driver


@pytest.fixture
def console():
    return Console(file=io.StringIO(), force_terminal=False, width=100)


@pytest.fixture
def user_cfg(tmp_path, monkeypatch):
    path = tmp_path / "user" / "config.json"
    monkeypatch.setattr(settings, "USER_CONFIG_PATH", path)
    return path


def saved(path):
    return json.loads(path.read_text()) if path.exists() else {}


def signed(monkeypatch, status):
    monkeypatch.setattr(claudecli, "login_status", lambda: status)


# --- onboarding ---


def test_first_launch_offers_claude_next_to_the_keys(console, user_cfg):
    choose = scripted([onboarding._QUIT])
    onboarding.ask_for_keys(console, choose, scripted([]))
    values = [v for v, _ in choose.seen[0]]
    assert onboarding._CLAUDE in values and onboarding._NVIDIA in values


def test_picking_claude_when_signed_in_saves_the_flag_and_asks_for_no_key(
    console, user_cfg, monkeypatch
):
    signed(monkeypatch, SIGNED_IN)
    got = onboarding.ask_for_keys(console, scripted([onboarding._CLAUDE]), scripted([]))
    assert got == {"claude": "1"}
    assert saved(user_cfg) == {"use_claude": True}


def test_picking_claude_when_not_signed_in_offers_its_sign_in_and_back_asks_again(
    console, user_cfg, monkeypatch
):
    signed(monkeypatch, SIGNED_OUT)
    launched = []
    monkeypatch.setattr(claudecli, "open_login_window", lambda: launched.append(1) or True)
    choose = scripted([onboarding._CLAUDE, onboarding._QUIT, onboarding._QUIT])
    assert onboarding.ask_for_keys(console, choose, scripted([])) == {}
    assert launched == [] and not user_cfg.exists()


def test_claude_signed_out_opens_its_sign_in_and_carries_on_once_signed_in(console, user_cfg):
    answers = iter([SIGNED_OUT, SIGNED_OUT, SIGNED_OUT, SIGNED_IN])
    launched, slept = [], []
    ok = onboarding.enable_claude(
        console,
        scripted([onboarding._YES]),
        status=lambda: next(answers),
        launch=lambda: launched.append(1) or True,
        sleep=slept.append,
    )
    assert ok and launched == [1] and len(slept) == 3
    assert saved(user_cfg) == {"use_claude": True}
    out = console.file.getvalue()
    assert "new window" in out and "Claude Code is signed in." in out


def test_no_window_names_the_command_and_still_waits(console, user_cfg):
    answers = iter([SIGNED_OUT, SIGNED_IN])
    ok = onboarding.enable_claude(
        console,
        scripted([onboarding._YES]),
        status=lambda: next(answers),
        launch=lambda: False,
        sleep=lambda s: None,
    )
    assert ok and "claude auth login" in console.file.getvalue()


def test_claude_never_signed_in_gives_up_after_the_wait(console, user_cfg):
    ok = onboarding.enable_claude(
        console,
        scripted([onboarding._YES]),
        status=lambda: SIGNED_OUT,
        launch=lambda: True,
        wait_s=0,
        sleep=lambda s: None,
    )
    assert not ok and not user_cfg.exists()
    assert "still not signed in" in console.file.getvalue()


def test_ctrl_c_stops_waiting_for_claude(console, user_cfg):
    def stop(seconds):
        raise KeyboardInterrupt

    ok = onboarding.enable_claude(
        console,
        scripted([onboarding._YES]),
        status=lambda: SIGNED_OUT,
        launch=lambda: True,
        sleep=stop,
    )
    assert not ok and "Stopped waiting." in console.file.getvalue()


def test_claude_not_installed_says_how_and_offers_no_sign_in(console, user_cfg):
    choose = scripted([])
    ok = onboarding.enable_claude(console, choose, status=lambda: (False, claudecli.INSTALL_HELP))
    assert not ok and choose.seen == [] and "Install Claude Code" in console.file.getvalue()


def cfg(**kw):
    base = dict(
        openrouter_api_key="",
        nvidia_api_key="",
        use_claude=False,
        provider="openrouter",
        model="m",
        provider_pinned=False,
    )
    return SimpleNamespace(**{**base, **kw})


def _never(*a):
    raise AssertionError("should not ask")


def test_a_saved_claude_choice_never_asks_for_a_key():
    require_a_key(cfg(use_claude=True), interactive=True, ask=_never, offer=_never)


def test_choosing_claude_at_the_prompt_moves_the_session_to_claude():
    c = cfg()
    require_a_key(c, interactive=True, ask=lambda: {"claude": "1"})
    assert c.use_claude and (c.provider, c.model) == ("claude", "sonnet")


def test_a_pinned_provider_is_not_moved_by_choosing_claude():
    c = cfg(provider_pinned=True)
    require_a_key(c, interactive=True, ask=lambda: {"claude": "1"}, ask_pinned=lambda: "sk-or")
    assert c.provider == "openrouter"


def test_start_route_is_claude_when_chosen_else_the_keys():
    assert default_route("", "sk-or", True)[0] == "claude"
    assert default_route("nv", "", True)[0] == "claude"
    assert default_route("nv", "", False)[0] == "nvidia"


def test_the_user_file_starts_sessions_on_claude_but_a_project_file_cannot(tmp_path, monkeypatch):
    root = tmp_path / "proj"
    root.mkdir()
    monkeypatch.chdir(root)
    (root / ".minnicode.json").write_text(json.dumps({"use_claude": True}))
    user = tmp_path / "u.json"
    user.write_text("{}")
    assert load_config(SimpleNamespace(), user_config_path=user).use_claude is False
    user.write_text(json.dumps({"use_claude": True}))
    c = load_config(SimpleNamespace(), user_config_path=user)
    assert c.use_claude and (c.provider, c.model) == ("claude", "sonnet")


# --- /settings ---


class _Client(MinniClient):
    pass


@pytest.fixture
def state(tmp_path, user_cfg):
    buf = io.StringIO()
    conf = Config(provider="nvidia", model=None, root=str(tmp_path), nvidia_api_key="nvapi-1")
    return SimpleNamespace(
        console=Console(file=buf, force_terminal=False, width=100), cfg=conf, buf=buf
    )


def test_the_settings_row_shows_the_state(state):
    rows = dict(settings.menu_rows(SimpleNamespace(**{**state.__dict__, "save_sessions": True})))
    assert "off" in rows["claude"]
    state.cfg.use_claude = True
    rows = dict(settings.menu_rows(SimpleNamespace(**{**state.__dict__, "save_sessions": True})))
    assert "on" in rows["claude"]


def test_turning_claude_on_checks_the_login_saves_and_switches(state, user_cfg, monkeypatch):
    signed(monkeypatch, SIGNED_IN)
    settings._set_claude(state, scripted(["on"]), scripted([]))
    assert state.cfg.use_claude and (state.cfg.provider, state.cfg.model) == ("claude", "sonnet")
    assert saved(user_cfg)["use_claude"] is True


def test_turning_claude_on_while_signed_out_changes_nothing(state, user_cfg, monkeypatch):
    signed(monkeypatch, SIGNED_OUT)
    launched = []
    monkeypatch.setattr(claudecli, "open_login_window", lambda: launched.append(1) or True)
    choose = scripted(["on"])  # then nothing: the sign-in offer is turned down
    settings._set_claude(state, choose, scripted([]))
    assert not state.cfg.use_claude and state.cfg.provider == "nvidia"
    assert not user_cfg.exists() and launched == []
    assert len(choose.seen) == 2  # the Claude menu, then the offer to sign in


def test_turning_claude_off_returns_to_the_users_key(state, user_cfg):
    state.cfg.use_claude = True
    state.cfg.provider, state.cfg.model = "claude", "sonnet"
    settings.save_user_settings({"use_claude": True})
    settings._set_claude(state, scripted(["off"]), scripted([]))
    assert not state.cfg.use_claude and state.cfg.provider == "nvidia"
    assert "use_claude" not in saved(user_cfg)


def test_turning_claude_off_with_no_other_key_is_refused(state, user_cfg):
    state.cfg.use_claude, state.cfg.nvidia_api_key = True, ""
    state.cfg.provider = "claude"
    settings.save_user_settings({"use_claude": True})
    settings._set_claude(state, scripted(["off"]), scripted([]))
    assert state.cfg.use_claude and state.cfg.provider == "claude"
    assert saved(user_cfg)["use_claude"] is True


# --- Desktop's Settings (the control agent) ---


def test_in_desktop_turning_claude_on_makes_it_the_start_and_asks_nothing_more(
    state, user_cfg, monkeypatch
):
    signed(monkeypatch, SIGNED_IN)
    state.in_app = True
    choose = scripted(["on"])
    settings._set_claude(state, choose, scripted([]))
    assert saved(user_cfg)["start_provider"] == "claude" and state.cfg.start_provider == "claude"
    assert state.switched_to == ("claude", "sonnet")
    assert len(choose.seen) == 1  # no "Start on this from now on?" question
    assert "Claude is on." in state.buf.getvalue()


def test_in_desktop_claude_already_on_offers_start_on_claude_and_saves_it(
    state, user_cfg, monkeypatch
):
    # The reported bug: Claude saved on, sessions starting on a key, and "Use Claude for this
    # session" only switched the control agent's state.
    signed(monkeypatch, SIGNED_IN)
    state.in_app = True
    state.cfg.use_claude, state.cfg.start_provider = True, "nvidia"
    settings.save_user_settings({"use_claude": True, "start_provider": "nvidia"})
    choose = scripted(["switch"])
    settings._set_claude(state, choose, scripted([]))
    labels = dict(choose.seen[0])
    assert labels["switch"] == "Start on Claude"
    assert saved(user_cfg)["start_provider"] == "claude"
    assert state.switched_to == ("claude", "sonnet")


def test_in_desktop_a_second_visit_still_reports_the_switch(state, user_cfg, monkeypatch):
    # The control agent's state is kept between visits: already on Claude, it must still say so.
    signed(monkeypatch, SIGNED_IN)
    state.in_app = True
    state.cfg.use_claude = True
    state.cfg.provider, state.cfg.model = "claude", "sonnet"
    settings._set_claude(state, scripted(["switch"]), scripted([]))
    assert state.switched_to == ("claude", "sonnet")


def test_in_the_terminal_claude_already_on_still_switches_only_this_session(
    state, user_cfg, monkeypatch
):
    signed(monkeypatch, SIGNED_IN)
    state.cfg.use_claude, state.cfg.start_provider = True, "nvidia"
    settings.save_user_settings({"use_claude": True, "start_provider": "nvidia"})
    choose = scripted(["switch"])
    settings._set_claude(state, choose, scripted([]))
    assert dict(choose.seen[0])["switch"] == "Use Claude for this session"
    assert state.cfg.provider == "claude"
    assert saved(user_cfg)["start_provider"] == "nvidia"


# --- MinniAILLMService is gone ---


def test_the_tester_route_is_gone_and_a_stale_password_is_ignored(tmp_path, monkeypatch, capsys):
    from minni_code.llm import providers

    assert "minniai" not in providers.PROVIDERS and not hasattr(providers, "MINNIAI")
    monkeypatch.chdir(tmp_path)
    user = tmp_path / "u.json"
    user.write_text(json.dumps({"minniai_password": "old", "nvidia_api_key": "nvapi-1"}))
    c = load_config(SimpleNamespace(provider="minniai"), user_config_path=user)
    assert not hasattr(c, "minniai_password")
    assert c.provider == "nvidia"  # "minniai" was refused, so the key's own route wins
    assert "ignoring provider" in capsys.readouterr().err


def test_q_on_the_first_launch_card_ends_the_launch_with_what_was_saved(capsys):
    from minni_code.cli import models_screen

    with pytest.raises(SystemExit) as done:
        require_a_key(
            cfg(), interactive=True, ask=lambda: {"claude": "1", models_screen.QUIT: True}
        )
    assert done.value.code == 0
    assert models_screen.QUIT_NOTE in capsys.readouterr().out
