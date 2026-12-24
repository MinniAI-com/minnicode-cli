"""What MinniCode starts on: the user's own saved choice of provider (`start_provider`,
user-only), asked once when more than one is set up and changeable in /settings ("Start on"),
which also switches the running session. /provider and
/model change only the running session."""

import io
import json
from types import SimpleNamespace

import pytest
from rich.console import Console

from minni_code.cli import onboarding, settings
from minni_code.core import config


def _console():
    return Console(file=io.StringIO(), force_terminal=False, width=120)


def _scripted(answers):
    queue = list(answers)

    def driver(title, text, *rest):
        return queue.pop(0) if queue else None

    return driver


@pytest.fixture
def user_cfg(tmp_path, monkeypatch):
    path = tmp_path / "config.json"
    monkeypatch.setattr(settings, "USER_CONFIG_PATH", path)
    return path


def _saved(path):
    return json.loads(path.read_text()) if path.exists() else {}


def _cfg(**kw):
    base = dict(provider="openrouter", model="m", root=".")
    base.update(kw)
    return config.Config(**base)


# --- the route --------------------------------------------------------------------------


def test_the_available_providers_in_their_default_order():
    assert config.available_providers("nv", "sk", True, "qwen") == [
        "local",
        "claude",
        "nvidia",
        "openrouter",
    ]
    assert config.available_providers("nv", "", False, "") == ["nvidia"]


def test_a_saved_start_choice_wins_over_the_default_order():
    assert config.default_route("nv", "sk", start_provider="nvidia")[0] == "nvidia"
    assert config.default_route("nv", "sk", True, "qwen", start_provider="openrouter")[0] == (
        "openrouter"
    )


def test_a_start_choice_that_is_not_set_up_falls_back_to_the_default_order():
    assert config.default_route("", "sk", start_provider="local") == config.default_route("", "sk")


def test_claude_users_without_a_saved_choice_still_start_on_claude():
    assert config.default_route("", "sk", True)[0] == "claude"


def _load(tmp_path, monkeypatch, user, project=None):
    monkeypatch.chdir(tmp_path)
    for var in ("MINNI_PROVIDER", "MINNI_MODEL", "MINNI_LOCAL_PORT", "MINNI_LOCAL_MODEL"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.delenv("MINNI_OPENROUTER_API_KEY", raising=False)
    monkeypatch.delenv("MINNI_NVIDIA_API_KEY", raising=False)
    monkeypatch.setenv("MINNI_CODE_HOME", str(tmp_path / "home"))
    path = tmp_path / "user.json"
    path.write_text(json.dumps(user), encoding="utf-8")
    if project is not None:
        (tmp_path / ".minnicode.json").write_text(json.dumps(project), encoding="utf-8")
    return config.load_config(SimpleNamespace(), user_config_path=path)


def test_the_saved_start_choice_starts_the_session(tmp_path, monkeypatch):
    cfg = _load(
        tmp_path,
        monkeypatch,
        {"nvidia_api_key": "nv", "openrouter_api_key": "sk", "start_provider": "nvidia"},
    )
    assert (cfg.provider, cfg.start_provider) == ("nvidia", "nvidia")


def test_a_start_choice_no_longer_set_up_is_said_once(tmp_path, monkeypatch, capsys):
    cfg = _load(tmp_path, monkeypatch, {"openrouter_api_key": "sk", "start_provider": "local"})
    assert cfg.provider == "openrouter"
    err = capsys.readouterr().err
    assert "local" in err and "Start on" in err


def test_a_project_file_cannot_set_the_start_choice(tmp_path, monkeypatch):
    cfg = _load(
        tmp_path,
        monkeypatch,
        {"nvidia_api_key": "nv", "openrouter_api_key": "sk"},
        project={"start_provider": "openrouter"},
    )
    assert cfg.start_provider == ""
    assert cfg.provider == "nvidia"


# --- asked once -------------------------------------------------------------------------


def test_with_two_options_and_no_choice_it_asks_once_and_saves(user_cfg):
    cfg = _cfg(nvidia_api_key="nv", openrouter_api_key="sk")
    picked = onboarding.ask_start_choice(_console(), cfg, _scripted(["nvidia"]))
    assert picked == "nvidia"
    assert _saved(user_cfg) == {"start_provider": "nvidia"}
    assert (cfg.provider, cfg.start_provider) == ("nvidia", "nvidia")


def test_closing_the_question_keeps_the_default_and_never_asks_again(user_cfg):
    cfg = _cfg(nvidia_api_key="nv", openrouter_api_key="sk")
    onboarding.ask_start_choice(_console(), cfg, _scripted([None]))
    assert _saved(user_cfg) == {"start_provider": "nvidia"}
    assert onboarding.ask_start_choice(_console(), cfg, _scripted(["nvidia"])) is None


def test_one_option_or_a_choice_already_made_is_never_asked(user_cfg):
    def never(*a):
        raise AssertionError("should not ask")

    assert onboarding.ask_start_choice(_console(), _cfg(openrouter_api_key="sk"), never) is None
    both = _cfg(nvidia_api_key="nv", openrouter_api_key="sk", start_provider="nvidia")
    assert onboarding.ask_start_choice(_console(), both, never) is None


# --- /settings --------------------------------------------------------------------------


def _state(cfg):
    return SimpleNamespace(
        cfg=cfg, console=_console(), save_sessions=True, client=SimpleNamespace(set_local=print)
    )


def test_the_start_on_row_lists_what_is_set_up_and_switches_this_session_too(user_cfg):
    cfg = _cfg(nvidia_api_key="nv", openrouter_api_key="sk", start_provider="openrouter")
    state = _state(cfg)
    assert "OpenRouter" in dict(settings.menu_rows(state))["start"]
    offered = []

    def choose(title, text, rows, default):
        offered.extend(value for value, _ in rows)
        return "nvidia"

    settings.HANDLERS["start"](state, choose, _scripted([]))
    assert offered == ["nvidia", "openrouter"]
    assert _saved(user_cfg) == {"start_provider": "nvidia"}
    assert cfg.start_provider == "nvidia"
    assert (cfg.provider, cfg.model) == ("nvidia", config.DEFAULT_MODELS["nvidia"])


def test_the_start_on_row_switches_to_the_local_model(user_cfg):
    cfg = _cfg(openrouter_api_key="sk", local_port=1234, local_model="qwen")
    state = _state(cfg)
    settings.HANDLERS["start"](state, lambda *a: "local", _scripted([]))
    assert cfg.start_provider == "local"
    assert (cfg.provider, cfg.model) == ("local", "qwen")


def test_adding_an_option_offers_it_as_the_start(user_cfg, monkeypatch):
    monkeypatch.setattr(onboarding, "ask_for_nvidia_key", lambda *a, **k: "nvapi-new")
    cfg = _cfg(openrouter_api_key="sk")
    state = _state(cfg)
    state.client = SimpleNamespace(set_nvidia_api_key=lambda k: None)
    settings.HANDLERS["nvidia_key"](state, _scripted(["yes"]), _scripted([]))
    assert _saved(user_cfg)["start_provider"] == "nvidia"
    assert cfg.provider == "nvidia"  # and this session runs on it now


def test_declining_the_offer_keeps_the_old_start_so_launch_does_not_ask(user_cfg, monkeypatch):
    monkeypatch.setattr(onboarding, "ask_for_nvidia_key", lambda *a, **k: "nvapi-new")
    cfg = _cfg(openrouter_api_key="sk")
    state = _state(cfg)
    state.client = SimpleNamespace(set_nvidia_api_key=lambda k: None)
    settings.HANDLERS["nvidia_key"](state, _scripted(["no"]), _scripted([]))
    assert _saved(user_cfg)["start_provider"] == "openrouter"
    assert cfg.provider == "openrouter"  # this session is unchanged


def test_removing_the_local_model_clears_it_as_the_start(user_cfg):
    cfg = _cfg(
        provider="local",
        model="q",
        local_port=11434,
        local_model="q",
        openrouter_api_key="sk",
        start_provider="local",
    )
    state = _state(cfg)
    state.client = SimpleNamespace(set_local=lambda local: None)
    settings.HANDLERS["local"](state, _scripted([settings._LOCAL_REMOVE]), _scripted([]))
    assert cfg.start_provider == ""
    assert "start_provider" not in _saved(user_cfg)
    assert cfg.provider == "openrouter"
