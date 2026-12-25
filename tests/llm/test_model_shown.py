"""NVIDIA first, then OpenRouter, and the user always sees which model: whatever model answers
from OpenRouter is named, never just "openrouter"."""

from types import SimpleNamespace

import httpx
import pytest

from minni_code.cli import onboarding
from minni_code.core import config
from minni_code.llm import plan, providers
from minni_code.llm.client import MinniClient, answered_route

NV, OR = "n-key", "o-key"


def models(*args):
    return [c.spec.name + ":" + c.model for c in plan.coding_plan(*args)]


def test_nvidia_goes_first_with_both_keys():
    assert config.available_providers(NV, OR) == ["nvidia", "openrouter"]
    assert config.default_route(NV, OR)[0] == "nvidia"
    assert models(None, None, OR, NV)[0].startswith("nvidia:")
    assert models(None, None, OR, NV)[-1].startswith("openrouter:")


def test_openrouter_alone_still_works():
    assert config.default_route("", OR)[0] == "openrouter"
    assert all(m.startswith("openrouter:") for m in models(None, None, OR, ""))


def test_a_choice_of_openrouter_is_kept():
    assert config.default_route(NV, OR, start_provider="openrouter")[0] == "openrouter"
    assert models("openrouter", None, OR, NV)[0].startswith("openrouter:")


def test_a_person_with_no_key_is_asked_for_nvidia_first():
    assert config.default_route("", "")[0] == "nvidia"


def test_each_start_choice_names_its_model():
    cfg = SimpleNamespace(local_model="")
    assert "Nemotron 3.5 Super VL" in onboarding.start_label(cfg, "openrouter")
    assert "Nemotron 3.5 Super VL" in onboarding.start_label(cfg, "nvidia")
    assert "50 requests a day" in onboarding.start_label(cfg, "openrouter")


def test_a_failure_names_the_model_as_well_as_the_provider():
    def refuse(request):
        return httpx.Response(503, json={"error": "busy"})

    runner = plan.Runner(httpx.Client(transport=httpx.MockTransport(refuse)))
    cand = plan.Candidate(providers.OPENROUTER, "recursive/flint-v1.0:free", OR)
    with pytest.raises(plan.Failed) as caught:
        runner.turn([cand], messages=[{"role": "user", "content": "hi"}], max_tokens=10)
    assert "openrouter provider error (HTTP 503)" in str(caught.value.detail)
    assert "recursive/flint-v1.0:free" in str(caught.value.detail)


def session(provider="nvidia", model="nvidia/nemotron-3-ultra-550b-a55b"):
    return SimpleNamespace(provider=provider, model=model)


def answered(cfg, provider, model):
    client = MinniClient.__new__(MinniClient)
    client.calls, client.answered, client.counter = [], None, None
    client._count(
        {"provider": provider, "model": model}, {"provider": cfg.provider, "model": cfg.model}
    )
    return client


def test_a_fallback_shows_the_openrouter_model_that_answered():
    cfg = session()
    client = answered(cfg, "openrouter", "recursive/flint-v1.0:free")
    assert answered_route(cfg, client) == ("openrouter", "recursive/flint-v1.0:free")


class _FallsBack(MinniClient):
    """A transport whose plan answers with another model and writes it into the payload, as
    plan.succeeded does."""

    def __init__(self):
        super().__init__(sleep=lambda s: None)

    def _turn_once(self, payload):
        payload["provider"], payload["model"] = "nvidia", "nvidia/nemotron-3-ultra-550b-a55b"
        return {"provider": "nvidia", "model": "nvidia/nemotron-3-ultra-550b-a55b", "usage": {}}

    def _stream_once(self, payload):
        yield ("done", self._turn_once(payload))


def test_a_fallback_shows_what_answered_after_the_plan_rewrote_the_request():
    # The status bar showed "Kimi K3.1 Pro" under a reply that said Kimi was unavailable and
    # Nemotron answered.
    cfg = session("openrouter", "moonshotai/kimi-k3.1-pro")
    client = _FallsBack()
    client.turn([{"role": "user", "content": "hi"}], provider=cfg.provider, model=cfg.model)
    assert answered_route(cfg, client) == ("nvidia", "nvidia/nemotron-3-ultra-550b-a55b")
    client = _FallsBack()
    list(
        client.turn_stream(
            [{"role": "user", "content": "hi"}], provider=cfg.provider, model=cfg.model
        )
    )
    assert answered_route(cfg, client) == ("nvidia", "nvidia/nemotron-3-ultra-550b-a55b")


def test_before_any_reply_the_choice_shows():
    cfg = session()
    assert answered_route(cfg, SimpleNamespace()) == (cfg.provider, cfg.model)


def test_changing_the_model_shows_the_new_choice_at_once():
    cfg = session()
    client = answered(cfg, "openrouter", "recursive/flint-v1.0:free")
    cfg.model = "mistralai/mistral-large-4-1t-a52b"
    assert answered_route(cfg, client) == ("nvidia", cfg.model)


def test_claude_keeps_its_own_name():
    cfg = session("claude", "haiku")
    client = answered(cfg, "claude", "claude-haiku-4-5")
    assert answered_route(cfg, client) == ("claude", "haiku")


def test_the_fallback_note_says_why_the_picked_model_did_not_answer():
    # The fallback note named no reason; NVIDIA had answered 529 "overloaded" (llm/plan.py's
    # passed_over).
    from rich.console import Console

    from minni_code.engine import agent

    console = Console(record=True, width=200)
    cfg = SimpleNamespace(model="moonshotai/kimi-k3.1-pro")
    result = {
        "provider": "nvidia",
        "model": "nvidia/nemotron-3-ultra-550b-a55b",
        "passed_over": "was overloaded (HTTP 529)",
    }
    agent._note_router_fallback(console, cfg, result)
    assert console.export_text().strip() == (
        "(moonshotai/kimi-k3.1-pro was overloaded (HTTP 529), answered by "
        "nvidia/nemotron-3-ultra-550b-a55b on nvidia)"
    )


def test_claude_answering_under_its_gateway_id_is_no_stand_in(monkeypatch):
    # Through a key source's route, Claude's "haiku" answered as
    # claude-haiku-5-5 and the line said "(haiku was unavailable, answered by claude-haiku-5-5
    # on claude)". The same model under its gateway id is said nothing about; Nemotron answering
    # past that route's Claude cap still is.
    from rich.console import Console

    from minni_code.engine import agent

    cfg = SimpleNamespace(provider="claude", model="haiku")
    console = Console(record=True, width=200)
    agent._note_router_fallback(console, cfg, {"provider": "claude", "model": "claude-haiku-5-5"})
    assert console.export_text().strip() == ""
    agent._note_router_fallback(
        console, cfg, {"provider": "nvidia", "model": "nvidia/nemotron-3-ultra-550b-a55b"}
    )
    assert "haiku was unavailable, answered by nvidia/nemotron" in console.export_text()
