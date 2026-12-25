"""A model pinned to one process by its environment reaches its config and nothing else, a model is
named the same whoever served it, and no chain names one that stopped answering."""

import argparse

import httpx
import pytest

from minni_code.core import config as config_module
from minni_code.llm import client, model_names, providers
from minni_code.llm import plan as plan_llm
from minni_code.safety import child_rules as rules
from minni_code.tools import shell


def test_a_label_follows_the_model_not_the_provider_that_served_it():
    assert model_names.label("nvidia/nemotron-3-ultra-550b-a55b:free") == "Nemotron 3 Ultra"
    assert model_names.label("claude-haiku-4-5") == "Claude Haiku 4.5"
    assert model_names.label("some/new-model") == "some/new-model"


@pytest.mark.usefixtures("claude_plan_on")
def test_the_pin_reaches_the_config_and_saves_nothing(monkeypatch, tmp_path):
    saved = tmp_path / "config.json"
    saved.write_text('{"use_claude": true}', encoding="utf-8")
    monkeypatch.setattr(config_module, "CONFIG_PATH", saved, raising=False)
    monkeypatch.setenv("MINNI_NVIDIA_API_KEY", "k")
    monkeypatch.setenv("MINNI_PROVIDER", "claude")
    monkeypatch.setenv("MINNI_MODEL", "haiku")
    loaded = config_module.load_config(argparse.Namespace())
    assert (loaded.provider, loaded.model) == ("claude", "haiku")
    assert saved.read_text(encoding="utf-8") == '{"use_claude": true}'


def test_a_childs_own_commands_never_see_the_pin(monkeypatch):
    monkeypatch.setenv("MINNI_PROVIDER", "claude")
    monkeypatch.setenv("MINNI_MODEL", "haiku")
    monkeypatch.delenv(rules.ENV, raising=False)
    env = shell.child_env()
    assert "MINNI_PROVIDER" not in env and "MINNI_MODEL" not in env


def test_a_retired_model_hands_over_to_the_next_one():
    assert 410 in plan_llm.TRANSIENT_STATUSES
    assert client.looks_like_model_gone("nvidia provider error (HTTP 410)")


DEAD = {
    "z-ai/glm-5.3",
    "nvidia/nemotron-3-super-120b-a12b",
    "poolside/laguna-s-2.1:free",
    "moonshotai/kimi-k2.6",
    "mistralai/mistral-large-4-1t-a52b",
    "nvidia/nemotron-3-ultra-550b-a55b",
    "nvidia/nemotron-3-ultra-550b-a55b:free",
}


def test_no_chain_names_a_model_found_dead():
    assert not {*plan_llm.NVIDIA_CHAIN, *plan_llm.OPENROUTER_CHAIN} & DEAD


def test_nvidia_list_leaves_out_what_cannot_chat():
    body = {"data": [{"id": "a/chat-1"}, {"id": "n/nemotron-3-embed-1b"}, {"id": "n/safety-guard"}]}
    http = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200, json=body)))
    assert providers.list_models(http, providers.NVIDIA) == ["a/chat-1"]
