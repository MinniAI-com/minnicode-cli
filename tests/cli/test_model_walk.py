"""A live walk of a dev build: a switch to an OpenRouter "~" alias failed with a bare
"HTTP 400", the next question failed the same way, and "/model nvidia/nemotron-3-ultra-..."
asked to pay for OpenRouter's copy of a model NVIDIA serves free."""

# The walk's tests are split by what each one protects; the rest:
#  tests/engine/test_model_walk.py, tests/llm/test_model_walk.py

import io
from types import SimpleNamespace

from rich.console import Console

from minni_code.cli import model_search
from minni_code.cli.model_search import Row
from minni_code.core.config import Config


def _console():
    return Console(file=io.StringIO(), force_terminal=False, width=200)


def test_a_switch_remembers_the_model_before_it(monkeypatch):
    monkeypatch.setattr(model_search, "priced", lambda *a: None)
    cfg = Config(provider="nvidia", model="moonshotai/kimi-k3.1-pro", root=".")
    state = SimpleNamespace(cfg=cfg, console=_console(), client=None)
    assert model_search.apply(state, "nvidia", "mistralai/mistral-large-4-1t-a52b")
    assert cfg.switched_from == ("nvidia", "moonshotai/kimi-k3.1-pro")
    # A second switch before any reply still goes back to the one that worked.
    assert model_search.apply(state, "nvidia", "nvidia/nemotron-3-ultra-550b-a55b")
    assert cfg.switched_from == ("nvidia", "moonshotai/kimi-k3.1-pro")


ROWS = [
    Row("openrouter", "nvidia/nemotron-3-ultra-550b-a55b", price=(0.5, 1.5)),
    Row("nvidia", "nvidia/nemotron-3-ultra-550b-a55b"),
    Row("openrouter", "~deepseek/deepseek-flash-latest", price=(0.02, 0.2)),
    Row("openrouter", "~deepseek/deepseek-v4-flash-latest", price=(0.0453, 0.136)),
]


def test_an_id_on_both_providers_takes_the_free_copy():
    chosen, _ = model_search.resolve("nvidia/nemotron-3-ultra-550b-a55b", ROWS, "openrouter")
    assert chosen == ("nvidia", "nvidia/nemotron-3-ultra-550b-a55b")


def test_an_alias_named_without_its_tilde_is_exact():
    chosen, found = model_search.resolve("deepseek/deepseek-flash-latest", ROWS, "openrouter")
    assert chosen == ("openrouter", "~deepseek/deepseek-flash-latest") and len(found) == 1


CATALOG = [
    Row("nvidia", "moonshotai/kimi-k3.1-pro"),
    Row("nvidia", "mistralai/mistral-large-4-1t-a52b"),
    Row("openrouter", "nvidia/nemotron-3-ultra-550b-a55b:free"),
    Row("openrouter", "deepseek/deepseek-v4.1-flash", price=(0.1, 0.3)),
]


def test_list_models_reads_a_question_the_way_a_person_asks_it():
    # A question as a person types it: "what free models are available from nvidia api?"
    found = model_search.browse("free NVIDIA models available list", CATALOG)
    assert sorted(r.id for r in found) == [
        "mistralai/mistral-large-4-1t-a52b",
        "moonshotai/kimi-k3.1-pro",
    ]  # NVIDIA's own, not OpenRouter's copy of an NVIDIA-made model
    both = model_search.browse("nvidia models on openrouter", CATALOG)
    assert [r.id for r in both] == ["nvidia/nemotron-3-ultra-550b-a55b:free"]
    assert "No model in the catalog" not in model_search.list_result(
        "free NVIDIA models available list", CATALOG
    )
    assert [r.id for r in model_search.browse("paid models", CATALOG)] == [
        "deepseek/deepseek-v4.1-flash"
    ]
    assert model_search.browse("xyzzy", CATALOG) == []  # no match, never the whole list
    assert model_search.matches("free NVIDIA models available list", CATALOG) == []  # /model


def test_list_models_takes_the_filters_the_question_needs():
    assert model_search.list_query({"provider": "nvidia", "free": True}) == "nvidia free"
    assert model_search.list_query({"words": " deepseek  v4 ", "free": False}) == "deepseek v4 paid"
    assert model_search.list_query({"provider": "elsewhere"}) == ""
    found = model_search.browse(
        model_search.list_query({"provider": "nvidia", "free": True}), CATALOG
    )
    assert {r.provider for r in found} == {"nvidia"} and len(found) == 2
