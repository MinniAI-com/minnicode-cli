"""MinniCode does not run on a Claude plan's sign-in (config.CLAUDE_PLAN is off): nothing offers
it, somebody who used it is told why and carries on with what else is set up, and their saved
choice is left alone. Claude on their own Anthropic key is offered instead."""

import argparse
import io
import json
from types import SimpleNamespace

import pytest
from rich.console import Console

from minni_code.__main__ import _resume_on_its_model
from minni_code.cli import commands, model_search, models_screen, onboarding, settings
from minni_code.core import config, keys
from minni_code.llm import claudecli
from tests import child_env
from tests import fake_keys as fk


@pytest.fixture
def was_on(tmp_path, monkeypatch):
    """A person who ran MinniCode on their Claude plan and has an NVIDIA key."""
    path = tmp_path / "config.json"
    saved = {"use_claude": True, "start_provider": "claude", "nvidia_api_key": fk.nvidia()}
    path.write_text(json.dumps(saved), encoding="utf-8")
    monkeypatch.setattr(config, "USER_CONFIG_PATH", path)
    monkeypatch.setattr(settings, "USER_CONFIG_PATH", path)
    monkeypatch.chdir(tmp_path)

    def asked(*a, **k):
        raise AssertionError("Claude Code was asked")

    monkeypatch.setattr(claudecli, "login_status", asked)
    monkeypatch.setattr(models_screen, "_claude_status", asked)
    return path


def _console():
    return Console(file=io.StringIO(), width=200)


def _state(cfg):
    client = SimpleNamespace(set_anthropic_api_key=lambda k: None, every_model=lambda: [])
    return SimpleNamespace(cfg=cfg, console=_console(), client=client, stats={}, messages=[])


def test_the_switch_is_off():
    assert config.CLAUDE_PLAN is False


def test_a_session_starts_on_what_else_is_set_up_and_says_why(was_on, capsys):
    before = was_on.read_text(encoding="utf-8")
    cfg = config.load_config(argparse.Namespace())
    assert cfg.provider == "nvidia" and cfg.use_claude is False
    assert "does not run on a Claude plan" in capsys.readouterr().err
    assert was_on.read_text(encoding="utf-8") == before


def test_asking_for_it_by_name_is_refused_with_the_reason(was_on, capsys, monkeypatch):
    cfg = config.load_config(argparse.Namespace(provider="claude", model="opus"))
    assert (cfg.provider, cfg.model) == ("nvidia", config.DEFAULT_MODELS["nvidia"])
    assert config.CLAUDE_PLAN_OFF in capsys.readouterr().err
    state = _state(cfg)
    assert commands._claude_ready(state.console, cfg) is False
    assert "Anthropic API key" in " ".join(state.console.file.getvalue().split())
    # A child agent never moves to a model its plan did not pin: its first call is refused.
    monkeypatch.setenv(child_env.CHILD, "f1")
    assert config.load_config(argparse.Namespace(provider="claude")).provider == "claude"


def test_no_screen_offers_it(was_on):
    cfg = config.load_config(argparse.Namespace())
    asked = {}

    def choose(title, text, rows, default=None, **kw):
        asked.setdefault(title, (text, [key for key, _ in rows]))
        return None

    models_screen.run(_console(), cfg, choose=choose, ask_text=lambda *a, **k: "")
    text, rows = asked[models_screen.TITLE]
    assert config.CLAUDE_PLAN_OFF in text
    assert "anthropic" in rows and "claude" not in rows
    assert not settings.offered(_state(cfg), "claude")
    assert settings.offered(_state(cfg), "anthropic_key")
    assert "claude" not in dict(onboarding.key_options())
    assert "claude" not in config.offered_providers()


def test_a_saved_session_that_ran_on_it_opens_on_another_model(was_on, capsys):
    cfg = config.load_config(argparse.Namespace())
    capsys.readouterr()
    _resume_on_its_model(argparse.Namespace(), cfg, {"provider": "claude", "model": "sonnet"})
    assert cfg.provider == "nvidia"
    assert "does not run on a Claude plan" in capsys.readouterr().out


def test_moving_to_the_anthropic_key(was_on, monkeypatch):
    """The key is saved, and read only when it is switched to; the price is asked first."""
    keys.put("anthropic_api_key", fk.anthropic("1234"))
    cfg = config.load_config(argparse.Namespace())
    assert cfg.provider == "nvidia" and "anthropic" in config.available_of(cfg)
    state = _state(cfg)
    said = []

    def choose(title, text, rows, default=None, **kw):
        said.append(text)
        return answers.pop(0)

    answers = ["no", "yes"]
    assert not model_search.apply(state, "anthropic", "claude-opus-5-6", choose)
    assert cfg.provider == "nvidia"
    assert model_search.apply(state, "anthropic", "claude-opus-5-6", choose)
    assert (cfg.provider, cfg.model) == ("anthropic", "claude-opus-5-6")
    assert cfg.anthropic_api_key == fk.anthropic("1234")
    assert "billed to your Anthropic account" in said[0]
