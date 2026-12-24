"""A switch to an OpenRouter "~" alias failed with a bare "HTTP 400", the next question failed
the same way, and "/model nvidia/nemotron-3-ultra-..."
asked to pay for OpenRouter's copy of a model NVIDIA serves free."""

# The model walk's tests are split by what each one protects; the rest:
#  tests/cli/test_model_walk.py, tests/llm/test_model_walk.py

import io

from rich.console import Console

from minni_code.core.config import Config
from minni_code.engine import agent
from minni_code.llm.client import BackendError


def _console():
    return Console(file=io.StringIO(), force_terminal=False, width=200)


def _cfg():
    cfg = Config(provider="openrouter", model="~deepseek/deepseek-flash-latest", root=".")
    cfg.switched_from = ("nvidia", "moonshotai/kimi-k3.1-pro")
    return cfg


def test_a_new_model_refusing_its_first_reply_goes_back():
    console, cfg = _console(), _cfg()
    error = BackendError("openrouter provider error (HTTP 400) on ~deepseek/x: not allowed")
    assert agent.switch_back(console, cfg, error) is True
    assert (cfg.provider, cfg.model) == ("nvidia", "moonshotai/kimi-k3.1-pro")
    assert cfg.switched_from is None
    said = console.file.getvalue()
    assert "refused its first reply (HTTP 400)" in said and "back on moonshotai/kimi" in said


def test_busy_down_too_long_or_no_switch_never_go_back():
    for text, overflow in (
        ("openrouter provider error (HTTP 429) on m", False),
        ("openrouter provider error (HTTP 503) on m", False),
        ("openrouter provider error (HTTP 400): too long for m", True),
        ("no status at all", False),
    ):
        cfg = _cfg()
        assert not agent.switch_back(_console(), cfg, BackendError(text, overflow=overflow))
        assert cfg.model == "~deepseek/deepseek-flash-latest"
    cfg = _cfg()
    cfg.switched_from = None
    assert not agent.switch_back(_console(), cfg, BackendError("x (HTTP 400) on m"))


def test_claudes_unknown_model_goes_back_too():
    from minni_code.llm import claudecli

    console = _console()
    cfg = Config(provider="claude", model="nvidia/no-such-model", root=".")
    cfg.switched_from = ("claude", "haiku")
    error = BackendError(claudecli.UNKNOWN_MODEL.format(model="nvidia/no-such-model"))
    assert agent.switch_back(console, cfg, error) is True
    assert cfg.model == "haiku" and "(model unknown)" in console.file.getvalue()


def test_the_model_is_told_the_switch_was_undone():
    messages = []
    cfg = _cfg()
    error = BackendError("openrouter provider error (HTTP 400) on ~deepseek/x: not allowed")
    assert agent.switch_back(_console(), cfg, error, messages)
    assert messages[-1]["role"] == "user"
    assert "did not work" in messages[-1]["content"]
    assert "back on moonshotai/kimi-k3.1-pro" in messages[-1]["content"]
