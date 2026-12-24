"""--continue and --resume pick a conversation up on its own provider and model when that provider
is still set up (a Kimi session on NVIDIA used to come back on Sonnet through the Claude
plan). Otherwise one line says what it carries on with and why."""

import argparse

import pytest

from minni_code import __main__ as main_mod
from minni_code.core.config import Config

KIMI = "moonshotai/kimi-k3.1-pro"


@pytest.fixture(autouse=True)
def _no_env(monkeypatch):
    monkeypatch.delenv("MINNI_MODEL", raising=False)


def _cfg(**kw):
    base = dict(provider="claude", model="sonnet", root=".", use_claude=True)
    base.update(kw)
    return Config(**base)


def _resume(provider="nvidia", model=KIMI):
    return {"id": "s1", "provider": provider, "model": model, "messages": []}


def test_a_session_comes_back_on_its_own_model_when_set_up(capsys):
    cfg = _cfg(nvidia_api_key="nvapi-k")
    main_mod._resume_on_its_model(argparse.Namespace(model=None), cfg, _resume())
    assert (cfg.provider, cfg.model) == ("nvidia", KIMI)
    assert capsys.readouterr().out == ""


def test_a_provider_not_set_up_now_says_what_it_carries_on_with(capsys):
    cfg = _cfg()
    main_mod._resume_on_its_model(argparse.Namespace(model=None), cfg, _resume())
    assert (cfg.provider, cfg.model) == ("claude", "sonnet")
    out = capsys.readouterr().out
    assert f"This session was on {KIMI} (NVIDIA), but NVIDIA is not set up now." in out
    assert "It carries on with sonnet (Claude)." in out and "/models sets NVIDIA up" in out


def test_a_paid_model_is_not_switched_to_unasked(capsys):
    paid = "moonshotai/kimi-k3"
    cfg = _cfg(openrouter_api_key="sk-or-v1-k")
    main_mod._resume_on_its_model(argparse.Namespace(model=None), cfg, _resume("openrouter", paid))
    assert cfg.provider == "claude"
    assert f"/model {paid} switches back after its price question" in capsys.readouterr().out


def test_a_choice_made_now_wins(capsys):
    cfg = _cfg(nvidia_api_key="nvapi-k", provider_pinned=True)
    main_mod._resume_on_its_model(argparse.Namespace(model=None), cfg, _resume())
    assert cfg.provider == "claude"
    cfg = _cfg(nvidia_api_key="nvapi-k")
    main_mod._resume_on_its_model(argparse.Namespace(model="opus"), cfg, _resume())
    assert cfg.provider == "claude" and capsys.readouterr().out == ""


def test_a_local_session_runs_the_local_model_set_up_now():
    cfg = _cfg(local_model="qwen-now")
    main_mod._resume_on_its_model(argparse.Namespace(model=None), cfg, _resume("local", "qwen-old"))
    assert (cfg.provider, cfg.model) == ("local", "qwen-now")
