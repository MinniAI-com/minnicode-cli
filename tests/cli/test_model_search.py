"""Finding a model by a word (model_search.py): `/model DeepSeek` shows every available DeepSeek
model, every model on OpenRouter and NVIDIA is listed, and a paid model needs a confirmation. Also
the slash menu completing `/model <words>`."""

import time

import httpx
import pytest
from prompt_toolkit.document import Document

from minni_code.cli import model_search, settings
from minni_code.cli.input import slash_completer
from minni_code.cli.model_search import Row
from minni_code.llm import direct, plan, providers

ROWS = [
    Row("openrouter", "deepseek/deepseek-v4.1-flash", "", (0.27, 1.1), 163_840),
    Row("openrouter", "deepseek/deepseek-chat", "", (0.5, 2.0)),
    Row("nvidia", "deepseek-ai/deepseek-v3.2", "", None, 128_000),
    Row("openrouter", "moonshotai/kimi-k3.1-pro", "", (1.0, 4.0)),
    Row("openrouter", "moonshotai/kimi-k3.1-pro:batch", "", (0.6, 2.4)),
    Row("nvidia", "nvidia/nemotron-3-ultra-550b-a55b"),
    Row("openrouter", "nvidia/nemotron-3-ultra-550b-a55b:free", "", None, 262_144),
    Row("openrouter", "nvidia/nemotron-nano-text", "no tool calls"),
    Row("nvidia", "nvidia/llama-3.1-nemotron-parse", "not chat"),
    Row("openrouter", "qwen/qwen3-coder", "", (0.2, 0.8)),
]


class _Client:
    def __init__(self, rows=ROWS, limits=None):
        self.rows = rows
        self.calls = 0
        self.limits = limits

    def every_model(self):
        self.calls += 1
        return self.rows


def _ids(rows):
    return [r.id for r in rows]


def test_deepseek_finds_every_deepseek_model_of_both_providers_free_first():
    found = model_search.matches("DeepSeek", ROWS)
    assert _ids(found) == [
        "deepseek-ai/deepseek-v3.2",  # NVIDIA, free
        "deepseek/deepseek-v4.1-flash",  # $0.27 + $1.1
        "deepseek/deepseek-chat",  # $0.5 + $2
    ]


def test_nemo_finds_the_nemotron_models_free_before_paid():
    found = model_search.matches("nemo", ROWS)
    assert {r.provider for r in found} == {"nvidia", "openrouter"}
    assert all(r.price is None for r in found)
    assert "nvidia/nemotron-nano-text" in _ids(found)


def test_a_provider_name_narrows_the_search():
    assert _ids(model_search.matches("nvidia deepseek", ROWS)) == ["deepseek-ai/deepseek-v3.2"]


def test_each_row_says_its_provider_price_context_and_why_it_may_not_work():
    by_id = {r.id: r for r in ROWS}
    assert (
        model_search.describe(by_id["deepseek/deepseek-v4.1-flash"])
        == "OpenRouter, $0.27 in / $1.1 out per 1M, 164k context"
    )
    assert model_search.describe(by_id["deepseek-ai/deepseek-v3.2"]) == "NVIDIA, free, 128k context"
    assert (
        model_search.describe(by_id["nvidia/nemotron-nano-text"])
        == "OpenRouter, free, no tool calls"
    )
    assert model_search.describe(Row("claude", "sonnet")) == "Claude, your Claude plan"
    assert model_search.describe(Row("local", "qwen3")) == "Local model, on this computer"
    assert model_search.price_label(Row("openrouter", "x/y", "", (-1.0, -1.0))) == (
        "paid, price not listed"
    )
    assert model_search.window_label(1_048_576) == "1.05M context"


def test_an_exact_id_prefers_the_sessions_provider():
    nemo = "nvidia/nemotron-3-ultra-550b-a55b"
    assert model_search.resolve(nemo, ROWS, "nvidia")[0] == ("nvidia", nemo)
    assert model_search.resolve("qwen/qwen3-coder", ROWS, "nvidia")[0] == (
        "openrouter",
        "qwen/qwen3-coder",
    )


def test_a_single_match_is_taken_several_go_to_the_picker():
    assert model_search.resolve("coder", ROWS, "openrouter")[0] == (
        "openrouter",
        "qwen/qwen3-coder",
    )
    picked, found = model_search.resolve("deepseek", ROWS, "openrouter")
    assert picked is None and len(found) == 3


def test_a_full_id_outside_the_list_is_still_taken_as_typed():
    assert model_search.resolve("mistralai/new", ROWS, "nvidia") == (
        ("nvidia", "mistralai/new"),
        [],
    )
    assert model_search.resolve("gpt", ROWS, "nvidia") == (None, [])


def test_an_empty_catalog_takes_any_id_and_breaks_nothing():
    model_search.forget()
    assert model_search.resolve("anything", [], "openrouter") == (("openrouter", "anything"), [])
    assert model_search.matches("deepseek", []) == []

    class Broken:
        def every_model(self):
            raise RuntimeError("offline")

    assert model_search.catalog(object()) == []  # a client with no list at all
    rows = model_search.catalog(Broken())
    # Offline: the built-in chains stand in, and the list says it is partial.
    assert {(r.provider, r.id) for r in rows} == {
        *(("nvidia", m) for m in plan.NVIDIA_CHAIN),
        *(("openrouter", m) for m in plan.OPENROUTER_CHAIN),
    }


def test_an_offline_provider_is_filled_from_its_chain_and_read_again_later(monkeypatch):
    model_search.forget()
    client = _Client([Row("nvidia", "deepseek-ai/deepseek-v3.2")])
    rows = model_search.catalog(client)
    assert model_search.partial(client)
    assert {r.id for r in rows if r.provider == "openrouter"} == set(plan.OPENROUTER_CHAIN)

    class _State:
        pass

    state = _State()
    state.client = client
    assert "Offline" in model_search.intro(state, len(rows))
    model_search.catalog(client)
    assert client.calls == 1  # not per keystroke
    monkeypatch.setattr(model_search, "RETRY_S", 0.0)
    model_search.catalog(client)
    assert client.calls == 2


def test_the_list_is_read_once_a_session_and_sorted_free_first():
    model_search.forget()
    client = _Client()
    rows = model_search.catalog(client)
    assert all(r.price is None for r in rows[:5])
    assert rows[-1].id == "moonshotai/kimi-k3.1-pro"  # the dearest last
    assert not model_search.partial(client)
    model_search.catalog(client)
    assert client.calls == 1


def test_a_window_the_catalog_leaves_out_comes_from_the_limits_cache():
    model_search.forget()

    class Limits:
        def window(self, provider, model):
            return (
                131_072
                if (provider, model) == ("nvidia", "nvidia/nemotron-3-ultra-550b-a55b")
                else None
            )

    rows = model_search.catalog(_Client(limits=Limits()))
    nemo = [r for r in rows if r.id == "nvidia/nemotron-3-ultra-550b-a55b"][0]
    assert nemo.window == 131_072


def _completions(text, rows):
    completer = slash_completer(models=lambda: rows)
    return list(completer.get_completions(Document(text), None))


def test_the_slash_menu_completes_model_words_with_provider_and_price():
    found = _completions("/model kimi", ROWS)
    assert [c.text for c in found] == ["moonshotai/kimi-k3.1-pro:batch", "moonshotai/kimi-k3.1-pro"]
    assert "OpenRouter, $0.6 in / $2.4 out per 1M" in str(found[0].display_meta)


def test_the_slash_menu_still_completes_commands():
    assert "/model" in [c.text for c in _completions("/mod", ROWS)]


def test_a_list_not_read_yet_completes_nothing_and_is_read_in_the_background():
    model_search.forget()
    client = _Client()
    assert model_search.cached(client) == []
    for _ in range(50):
        if model_search.cached(client):
            break
        time.sleep(0.02)
    assert _ids(model_search.cached(client)) == _ids(model_search.catalog(client))


class _State:
    def __init__(self, provider="openrouter"):
        from minni_code.core import config

        self.cfg = config.Config(provider=provider, model=None, root=".")
        self.cfg.nvidia_api_key = ""
        self.cfg.openrouter_api_key = "sk-or-v1-" + "a" * 64
        self.client = _Client()
        self.console = __import__("rich.console").console.Console(record=True, width=120)
        model_search.forget()
        model_search.catalog(self.client)


def _answer(monkeypatch, answer):
    """answer: a value, or "enter" for the first choice (what Enter picks)."""
    asked = []

    def pick_value(choose, title, intro, rows, current):
        asked.append(intro)
        return rows[0][0] if answer == "enter" else answer

    monkeypatch.setattr(settings, "_pick_value", pick_value)
    monkeypatch.setattr(settings, "pick_drivers", lambda console: (None, None))
    return asked


def test_a_free_model_switches_without_a_question(monkeypatch):
    asked = _answer(monkeypatch, "no")
    state = _State()
    assert model_search.apply(state, "openrouter", "nvidia/nemotron-3-ultra-550b-a55b:free")
    assert state.cfg.model == "nvidia/nemotron-3-ultra-550b-a55b:free"
    assert asked == []


def test_a_paid_model_asks_with_its_price_and_no_keeps_the_current_model(monkeypatch):
    asked = _answer(monkeypatch, "no")
    state = _State()
    state.cfg.model = "nvidia/nemotron-3-ultra-550b-a55b:free"
    assert not model_search.apply(state, "openrouter", "deepseek/deepseek-v4.1-flash")
    assert state.cfg.model == "nvidia/nemotron-3-ultra-550b-a55b:free"
    assert asked == [
        "deepseek/deepseek-v4.1-flash is paid: about $0.27 in / $1.1 out per 1M tokens "
        "(OpenRouter pricing). Switch?"
    ]
    assert "Kept nvidia/nemotron-3-ultra-550b-a55b:free" in state.console.export_text()


def test_a_yes_switches_and_is_asked_once_a_session_for_that_model(monkeypatch):
    asked = _answer(monkeypatch, "yes")
    state = _State()
    assert model_search.apply(state, "openrouter", "deepseek/deepseek-v4.1-flash")
    assert state.cfg.model == "deepseek/deepseek-v4.1-flash"
    assert model_search.apply(state, "openrouter", "deepseek/deepseek-v4.1-flash")
    assert len(asked) == 1
    assert model_search.apply(state, "openrouter", "qwen/qwen3-coder")
    assert len(asked) == 2  # another paid model asks again


def test_a_model_that_cannot_call_tools_switches_with_a_warning(monkeypatch):
    _answer(monkeypatch, "no")
    state = _State()
    assert model_search.apply(state, "openrouter", "nvidia/nemotron-nano-text")
    assert "cannot call tools" in state.console.export_text()


def test_a_picked_model_of_the_other_provider_switches_provider_when_its_key_is_there(
    monkeypatch,
):
    from minni_code.core import config

    _answer(monkeypatch, "no")
    state = _State("nvidia")
    monkeypatch.setattr(config, "fill_keys", lambda cfg, client=None: True)
    assert model_search.apply(state, "openrouter", "nvidia/nemotron-3-ultra-550b-a55b:free")
    assert (state.cfg.provider, state.cfg.model) == (
        "openrouter",
        "nvidia/nemotron-3-ultra-550b-a55b:free",
    )


def test_a_model_of_a_provider_with_no_key_is_refused(monkeypatch):
    from minni_code.core import config

    _answer(monkeypatch, "no")
    state = _State("openrouter")
    monkeypatch.setattr(config, "fill_keys", lambda cfg, client=None: False)
    assert not model_search.apply(state, "nvidia", "deepseek-ai/deepseek-v3.2")
    assert state.cfg.provider == "openrouter"
    assert "No NVIDIA key yet" in state.console.export_text()


def test_the_local_model_needs_one_set_up(monkeypatch):
    _answer(monkeypatch, "no")
    state = _State("openrouter")
    assert not model_search.apply(state, "local", "qwen3")
    assert "No local model is set up yet" in state.console.export_text()


def _catalog_transport(request):
    if "nvidia" in str(request.url):
        return httpx.Response(
            200,
            json={
                "data": [
                    {"id": "deepseek-ai/deepseek-v3.2"},
                    {"id": "nvidia/nv-embedqa-e5-v5"},
                    {"id": "nvidia/llama-3.1-nemoguard-8b-content-safety"},
                    {"id": "nvidia/nemotron-parse"},
                ]
            },
        )
    return httpx.Response(
        200,
        json={
            "data": [
                {
                    "id": "deepseek/deepseek-v4.1-flash",
                    "supported_parameters": ["tools"],
                    "pricing": {"prompt": "0.00000027", "completion": "0.0000011"},
                    "context_length": 163840,
                },
                {
                    "id": "nvidia/nemotron:free",
                    "supported_parameters": ["tools"],
                    "pricing": {"prompt": "0", "completion": "0"},
                },
                {
                    "id": "some/zero-priced",
                    "supported_parameters": ["tools"],
                    "pricing": {"prompt": "0", "completion": "0"},
                },
                {
                    "id": "some/text-only",
                    "supported_parameters": [],
                    "pricing": {"prompt": "0.000001", "completion": "0.000002"},
                },
                {"id": "openrouter/auto", "pricing": {"prompt": "-1", "completion": "-1"}},
            ]
        },
    )


def _http():
    return httpx.Client(transport=httpx.MockTransport(_catalog_transport))


def test_every_openrouter_model_is_listed_with_its_price_and_context():
    rows = providers.every_model(_http(), providers.PROVIDERS["openrouter"])
    by_id = {r[0]: r for r in rows}
    assert set(by_id) == {
        "deepseek/deepseek-v4.1-flash",
        "nvidia/nemotron:free",
        "some/zero-priced",
        "some/text-only",
        "openrouter/auto",
    }
    assert by_id["deepseek/deepseek-v4.1-flash"][2:] == ((0.27, 1.1), 163840)
    assert by_id["nvidia/nemotron:free"][2] is None
    assert by_id["some/zero-priced"][2] is None  # a zero price is free
    assert by_id["some/text-only"][1:3] == ("no tool calls", (1.0, 2.0))
    assert by_id["openrouter/auto"][2] == (-1.0, -1.0)


def test_nvidia_lists_every_model_and_marks_the_non_chat_ones():
    # NVIDIA's whole list, its own models and the hosted ones. Embeddings and guards were left
    # out; now they are listed, marked "not chat".
    rows = providers.every_model(_http(), providers.PROVIDERS["nvidia"])
    assert [(r[0], r[1]) for r in rows] == [
        ("deepseek-ai/deepseek-v3.2", ""),
        ("nvidia/llama-3.1-nemoguard-8b-content-safety", "not chat"),
        ("nvidia/nemotron-parse", "not chat"),
        ("nvidia/nv-embedqa-e5-v5", "not chat"),
    ]


@pytest.mark.usefixtures("claude_plan_on")
def test_the_client_lists_claude_and_the_local_model_beside_both_catalogs(monkeypatch):
    monkeypatch.setattr(direct.claudecli, "find_claude", lambda: "claude")
    client = direct.DirectClient.__new__(direct.DirectClient)
    client._http = _http()
    client._anthropic_api_key, client.anthropic_saved = "", False
    client._local = plan.Local(port=11434, model="qwen3") if hasattr(plan, "Local") else None
    rows = client.every_model()
    providers_seen = {r[0] for r in rows}
    assert {"nvidia", "openrouter", "claude"} <= providers_seen
    if client._local is not None:
        assert ("local", "qwen3", "", None, None) in rows


def test_list_models_keeps_the_free_filter_for_its_own_callers():
    spec = providers.PROVIDERS["openrouter"]
    assert providers.list_models(_http(), spec) == ["nvidia/nemotron:free"]


def test_a_paid_model_on_a_key_with_no_credit_says_so_plainly():
    exc = providers.ProviderHTTPError(402, '{"error":{"message":"Insufficient credits"}}')

    class Cand:
        spec = providers.PROVIDERS["openrouter"]
        model = "deepseek/deepseek-v4.1-flash"

    failed = plan.permanent(Cand(), exc)
    assert not failed.retryable
    assert failed.detail.startswith(
        "deepseek/deepseek-v4.1-flash is a paid model, and your OpenRouter key has no credit"
    )
    assert plan.CREDITS_PAGE in failed.detail
    exc403 = providers.ProviderHTTPError(403, "This request requires more credits")
    assert plan._no_credit(403, exc403)
    assert not plan._no_credit(403, providers.ProviderHTTPError(403, "invalid key"))


def test_enter_declines_a_paid_model_and_leaves_the_model_unchanged(monkeypatch):
    asked = _answer(monkeypatch, "enter")
    state = _State()
    assert not model_search.apply(state, "openrouter", "qwen/qwen3-coder")
    assert state.cfg.model is None and len(asked) == 1


def test_an_unlisted_price_still_asks_and_says_so(monkeypatch):
    asked = _answer(monkeypatch, "no")
    state = _State()
    state.client.rows = [*ROWS, Row("openrouter", "openrouter/auto", "", (-1.0, -1.0))]
    model_search.forget()
    model_search.catalog(state.client)
    assert not model_search.apply(state, "openrouter", "openrouter/auto")
    assert asked == ["openrouter/auto is paid, price not listed (OpenRouter pricing). Switch?"]


def test_auto_mode_and_yes_do_not_answer_the_paid_question(monkeypatch):
    asked = _answer(monkeypatch, "enter")
    state = _State()
    state.cfg.auto_mode = True
    state.cfg.auto_approve_all = True
    assert not model_search.apply(state, "openrouter", "deepseek/deepseek-chat")
    assert len(asked) == 1


def test_a_proposal_never_switches_to_a_paid_model(monkeypatch):
    from minni_code.tools import fix_tools

    driver = fix_tools._Scripted("deepseek/deepseek-chat")
    state = _State()
    assert not model_search.apply(state, "openrouter", "deepseek/deepseek-chat", driver.choose)
    assert state.cfg.model is None
    assert "needs your own yes" in driver.refused
    free = fix_tools._Scripted("nvidia/nemotron-3-ultra-550b-a55b:free")
    assert free.choose(
        "Model", "", [("openrouter nvidia/nemotron-3-ultra-550b-a55b:free", "x")]
    ) == ("openrouter nvidia/nemotron-3-ultra-550b-a55b:free")


def test_a_p_run_with_a_paid_model_names_its_price_and_a_free_one_says_nothing():
    line = model_search.paid_line("openrouter", "deepseek/deepseek-v4.1-flash", _http())
    assert line == (
        "Running on a paid model. deepseek/deepseek-v4.1-flash is paid: about $0.27 in / $1.1 "
        "out per 1M tokens (OpenRouter pricing)."
    )
    assert model_search.paid_line("openrouter", "nvidia/nemotron:free", _http()) == ""
    assert model_search.paid_line("nvidia", "deepseek-ai/deepseek-v3.2", _http()) == ""


def test_rows_of_a_provider_with_no_key_say_so_and_how_to_add_one(monkeypatch):
    # NVIDIA's models were listed with no word that NVIDIA had no key.
    seen = {}

    def pick_value(choose, title, intro, rows, current):
        seen["intro"], seen["rows"] = intro, dict(rows)
        return None

    monkeypatch.setattr(settings, "_pick_value", pick_value)
    state = _State("openrouter")  # an OpenRouter key, no NVIDIA one
    model_search.choose_row(state, "Models", "Pick one.", ROWS, choose=lambda *a, **k: None)
    nvidia = seen["rows"]["nvidia nvidia/nemotron-3-ultra-550b-a55b"]
    free = seen["rows"]["openrouter nvidia/nemotron-3-ultra-550b-a55b:free"]
    assert "NVIDIA, needs a key, free" in nvidia and model_search.NEEDS_KEY not in free
    assert seen["intro"] == "Pick one." + model_search.NEEDS_KEY_HOW
    state.cfg.nvidia_api_key = "nvapi-k"
    model_search.choose_row(state, "Models", "Pick one.", ROWS, choose=lambda *a, **k: None)
    assert seen["intro"] == "Pick one." and model_search.NEEDS_KEY not in str(seen["rows"])


def test_on_pro_a_search_puts_the_pro_copy_before_a_provider_with_no_key(monkeypatch):
    # "/model kimi-k3.1" on Pro, then Enter, said "No NVIDIA key yet".
    def first_row(choose, title, intro, rows, current):
        return rows[0][0]

    monkeypatch.setattr(settings, "_pick_value", first_row)
    monkeypatch.setattr(settings, "pick_drivers", lambda console: (None, None))
    ours = "moonshotai/kimi-k3.1-pro"

    def picked(query, provider="pro", nvidia_key="", nvidia_id="moonshotai/kimi-k3.1"):
        state = _State(provider)
        state.cfg.openrouter_api_key = ""
        state.cfg.nvidia_api_key = nvidia_key
        state.client = _Client([Row("nvidia", nvidia_id), Row("pro", ours)])
        return model_search.pick(state, query)

    assert picked("kimi-k3.1") == ("pro", ours)
    assert picked(ours, nvidia_id=ours) == ("pro", ours)
    assert picked("kimi-k3.1", nvidia_key="nvapi-k") == ("nvidia", "moonshotai/kimi-k3.1")
    assert picked("kimi-k3.1", provider="openrouter")[0] == "nvidia"  # not on Pro: as before
    assert picked("nvidia kimi-k3.1")[0] == "nvidia"  # asked for by name


def test_the_list_opens_on_the_model_that_was_typed(monkeypatch):
    # "/model deepseek-v4-pro" on Pro, then Enter, kept V4.1 Flash.
    monkeypatch.setattr(
        settings, "_pick_value", lambda choose, title, intro, rows, current: current
    )
    monkeypatch.setattr(settings, "pick_drivers", lambda console: (None, None))
    flash, v4 = "deepseek/deepseek-v4.1-flash", "deepseek/deepseek-v4-pro"
    state = _State("pro")
    state.cfg.model = flash
    state.client = _Client([Row("pro", flash), Row("pro", v4), Row("openrouter", v4, "", (1, 2))])
    assert model_search.pick(state, "deepseek-v4-pro") == ("pro", v4)
    assert model_search.pick(state, "DeepSeek V4 Pro") == ("pro", v4)
    assert model_search.pick(state, "deepseek") == ("pro", flash)  # no one name: as before
