"""The switch_model tool (model_search.switch_tool): MinniCode switches models when asked in
the chat. It is /model for the model:
one match switches, several come back as a list, and a paid model asks the person first."""

import pytest

from minni_code.cli import model_search
from minni_code.safety import child_rules as rules
from minni_code.tools import EXECUTORS
from minni_code.tools.schemas import CORE_TOOLS, DANGER_CLASS, TOOL_SCHEMAS
from tests.cases import each_case
from tests.cli.test_model_search import _answer, _State

FREE = "nvidia/nemotron-3-ultra-550b-a55b:free"


def _switch(state, can_ask=True, **args):
    return model_search.switch_tool(state.console, state.cfg, state.client, args, can_ask)


def test_one_match_switches_and_says_so(monkeypatch):
    asked = _answer(monkeypatch, "no")
    state = _State()
    result = _switch(state, model=FREE)
    assert state.cfg.model == FREE and result.startswith(f"Switched to {FREE} (openrouter)")
    assert asked == []  # a free model asks nothing


def test_several_matches_come_back_as_a_list_and_nothing_switches(monkeypatch):
    _answer(monkeypatch, "no")
    state = _State()
    result = _switch(state, model="deepseek")
    assert state.cfg.model is None
    assert result.startswith("3 models match 'deepseek'. Not switched yet.")
    assert "NVIDIA (1):\n- deepseek-ai/deepseek-v3.2: free" in result


def test_a_paid_model_asks_the_person_and_no_keeps_the_model(monkeypatch):
    asked = _answer(monkeypatch, "no")
    state = _State()
    state.cfg.model = FREE
    result = _switch(state, model="deepseek/deepseek-v4.1-flash")
    assert state.cfg.model == FREE and result.startswith("Not switched to deepseek")
    assert len(asked) == 1 and "is paid" in asked[0]


def test_a_paid_yes_is_shared_with_the_model_command(monkeypatch):
    asked = _answer(monkeypatch, "yes")
    state = _State()
    assert model_search.apply(state, "openrouter", "deepseek/deepseek-v4.1-flash")  # /model
    state.cfg.model = None
    result = _switch(state, model="deepseek/deepseek-v4.1-flash")
    assert result.startswith("Switched") and len(asked) == 1  # asked once, by /model


def test_a_run_that_cannot_ask_refuses_a_paid_model(monkeypatch):
    asked = _answer(monkeypatch, "yes")
    state = _State()
    result = _switch(state, can_ask=False, model="deepseek/deepseek-v4.1-flash")
    assert state.cfg.model is None and asked == []
    assert result.startswith("Not switched:") and "cannot ask" in result
    assert _switch(state, can_ask=False, model=FREE).startswith("Switched")


def test_an_openrouter_id_not_in_the_catalog_counts_as_paid(monkeypatch):
    # A full id the catalog lacks used to be taken as typed and switched unasked.
    asked = _answer(monkeypatch, "no")
    state = _State()
    unlisted = "openai/gpt-5:nitro"
    refused = _switch(state, can_ask=False, model=unlisted)
    assert state.cfg.model is None and asked == []
    # The tool refuses an unlisted id outright (it would not answer); a listed model's
    # OpenRouter variant still goes to the paid question.
    assert refused.startswith("Not switched: openai/gpt-5:nitro is not in OpenRouter's list")
    variant = "qwen/qwen3-coder:nitro"
    assert _switch(state, model=variant).startswith(f"Not switched to {variant}")
    assert len(asked) == 1 and "may be paid" in asked[0]
    asked.clear()
    assert not model_search.apply(state, "openrouter", unlisted)  # /model asks, as before
    assert asked == [
        f"{unlisted} is not in OpenRouter's list, so its price is unknown: it may be paid. Switch?"
    ]
    assert state.cfg.model is None


def test_an_unlisted_free_or_nvidia_id_switches_by_model_command_without_a_question(monkeypatch):
    asked = _answer(monkeypatch, "no")
    state = _State()
    assert model_search.apply(state, "openrouter", "someone/new-model:free")  # /model as typed
    state.cfg.nvidia_api_key = "nvapi-" + "a" * 64
    assert model_search.apply(state, "nvidia", "someone/new-model")  # NVIDIA serves all free
    assert asked == []


def test_the_tool_refuses_an_id_the_live_catalog_does_not_list_and_names_the_listed_ones(
    monkeypatch,
):
    # "lets switch to kimi via nvidia" sent moonshotai/kimi-k2-instruct from the model's
    # memory; NVIDIA lists only kimi-k3.1-pro, so the switch "worked" and every reply fell back
    # to Nemotron.
    asked = _answer(monkeypatch, "no")
    state = _State(provider="nvidia")
    state.cfg.nvidia_api_key = "nvapi-" + "a" * 64
    state.client.rows = [*state.client.rows, ("nvidia", "moonshotai/kimi-k3.1-pro")]
    model_search.forget()
    result = _switch(state, model="moonshotai/kimi-k2-instruct")
    assert state.cfg.model is None and asked == []
    assert result.startswith(
        "Not switched: moonshotai/kimi-k2-instruct is not in NVIDIA's list of models now"
    )
    assert "- moonshotai/kimi-k3.1-pro: free" in result
    assert _switch(state, model="moonshotai/kimi-k3.1-pro").startswith(
        "Switched to moonshotai/kimi-k3.1-pro (nvidia)"
    )
    unknown = _switch(state, model="someone/new-model")
    assert unknown.startswith("Not switched:") and "Call list_models" in unknown
    model_search.forget()  # offline: only the built-in chains, so nothing can be judged
    state.client.rows = []
    assert _switch(state, model="someone/new-model").startswith("Switched")


def test_default_and_no_match_and_an_empty_name(monkeypatch):
    _answer(monkeypatch, "no")
    state = _State()
    state.cfg.model = FREE
    assert _switch(state, model="default").startswith("Switched to the default model")
    assert state.cfg.model is None
    assert _switch(state, model="zzzz").startswith("No model matches 'zzzz'. Not switched.")
    empty = _switch(state, model="  ")
    assert empty.startswith("Tool error") and "list_models" in empty  # never a guess


def test_list_true_shows_the_live_catalog_and_switches_nothing(monkeypatch):
    # Asked about DeepSeek V4, the model said from memory that
    # it did not exist, and that an OpenRouter key was missing; OpenRouter lists it.
    asked = _answer(monkeypatch, "yes")
    state = _State()
    result = _switch(state, model="deepseek v4", list=True)
    assert state.cfg.model is None and asked == []  # even one match switches nothing
    assert "in the live catalog, all listed. Nothing switched." in result
    assert "deepseek/deepseek-v4.1-flash" in result
    assert "once they name or confirm one" in result and "do not tell" not in result
    none = _switch(state, model="zzzz", list=True)
    assert none.startswith("No model in the catalog matches 'zzzz'.") and "Try fewer" in none
    everything = _switch(state, model="", list=True)  # a live run sent list true alone
    assert "are in the live catalog, all listed." in everything and state.cfg.model is None


def test_the_environment_turn_says_the_catalog_is_newer_than_training(tmp_path):
    from minni_code.memory import loader

    assert loader.MODELS_LINE in loader.environment_block(_State().cfg)
    assert 'list_models {"words": "<words>"}' in loader.MODELS_LINE
    assert "only once the person named or confirmed one model" not in loader.MODELS_LINE


def test_naming_a_model_is_the_choice_and_switches():
    """A request to switch to Opus on the Claude subscription was answered with "Use /model".
    Naming the model is
    the confirmation; /model is only the answer to how to change models."""
    from minni_code.memory import loader
    from minni_code.tools import schemas

    line = loader.MODELS_LINE
    assert '("switch to opus") is the person\'s choice: call switch_model' in line
    assert "never send them to /model instead" in line
    assert "not switch_model" not in line
    # The catalogue line, all a catalogued tool shows until load_tools, says the same.
    catalogue = schemas.catalogue(schemas.TOOL_SCHEMAS)
    shown = next(x for x in catalogue.splitlines() if x.startswith("switch_model("))
    assert 'the person named ("switch to opus")' in shown and "only once" not in shown


def test_batch_ids_are_listed_after_the_plain_models():
    # The cheapest ':batch' ids filled the rows shown for "deepseek".
    from minni_code.cli.model_search import Row

    rows = [Row("openrouter", f"deepseek/v4-{n}:batch", "", (0.01, 0.01)) for n in range(12)]
    rows.append(Row("openrouter", "deepseek/v4-flash", "", (0.09, 0.18)))
    listed = model_search.list_result("deepseek", rows).splitlines()
    assert listed[1] == "OpenRouter, paid (13):"
    assert listed[2].startswith("- deepseek/v4-flash: $0.09 in")


def test_every_model_is_listed_with_its_cost_and_no_cap():
    # Ten rows were shown, all NVIDIA's (free sorts first), so OpenRouter's models never
    # showed. Every model is listed, with its cost.
    from minni_code.cli.model_search import Row

    rows = [Row("nvidia", f"maker/model-{n}", "") for n in range(25)]
    rows += [Row("openrouter", f"lab/free-{n}:free", "") for n in range(5)]
    rows += [Row("openrouter", f"lab/paid-{n}", "", (1.0, 2.0)) for n in range(30)]
    result = model_search.list_result("", rows)
    lines = [x for x in result.splitlines() if x.startswith("- ")]
    assert len(lines) == 60 and "more)" not in result
    assert "NVIDIA (25):" in result and "OpenRouter, free (5):" in result
    assert "OpenRouter, paid (30):" in result
    assert all(": free" in x or "$1 in / $2 out per 1M" in x for x in lines)


def test_the_tool_index_says_to_look_models_up_not_answer_from_memory():
    from minni_code.tools.schemas import catalogue

    lines = catalogue(TOOL_SCHEMAS).splitlines()
    look = next(x for x in lines if x.startswith("list_models"))
    assert "words?" in look and "Which models exist" in look and "never from memory" in look
    switch = next(x for x in lines if x.startswith("switch_model"))
    assert "person named" in switch and "or confirmed" in switch and "list?" not in switch


def test_the_tool_is_catalogued_safe_and_never_a_fleet_childs():
    names = [s["function"]["name"] for s in TOOL_SCHEMAS]
    assert "switch_model" in names and "switch_model" not in CORE_TOOLS
    assert DANGER_CLASS["switch_model"] == "safe" and "switch_model" in EXECUTORS
    assert "switch_model" in rules.REFUSED_TOOLS
    schema = next(s for s in TOOL_SCHEMAS if s["function"]["name"] == "switch_model")
    assert len(schema["function"]["description"]) <= 400


def test_showing_the_models_is_its_own_tool_and_switches_nothing(monkeypatch):
    # "show me all models we can use" went to switch_model with no model; switch_model is
    # only for a model that is confirmed.
    from minni_code.engine import agent

    asked = _answer(monkeypatch, "yes")
    state = _State()
    shown = agent._execute_tool(
        state.console, state.cfg, agent.AutoApprove(), "list_models", {}, client=state.client
    )
    names = [s["function"]["name"] for s in TOOL_SCHEMAS]
    assert "list_models" in names and DANGER_CLASS["list_models"] == "safe"
    assert "list_models" in EXECUTORS and "list_models" in rules.REFUSED_TOOLS
    schema = next(s for s in TOOL_SCHEMAS if s["function"]["name"] == "switch_model")
    assert "list" not in schema["function"]["parameters"]["properties"]  # no list here
    result = model_search.list_result("", model_search.catalog(state.client))
    assert "Nothing switched." in result and state.cfg.model is None and asked == []
    assert "Nothing switched." in shown and state.cfg.model is None


def test_a_long_list_is_shown_to_the_person_and_summed_up_for_the_model():
    # The full model list (~6,900 tokens) went into the conversation; now the screen gets every
    # row and the model a summary, while a short match still goes to the model whole.
    import io

    from rich.console import Console

    from minni_code.cli import ui
    from minni_code.cli.model_search import Row

    rows = [Row("nvidia", f"maker/model-{n}", "") for n in range(25)]
    rows += [Row("openrouter", f"lab/paid-{n}", "", (1.0, 2.0)) for n in range(30)]
    summary = model_search.for_model("", rows)
    assert summary.startswith("55 models are in the live catalog (NVIDIA 25, OpenRouter paid 30)")
    assert "shown to the person on their screen" in summary and "maker/model-0" not in summary
    assert len(summary) < 700
    short = model_search.for_model("paid-1", rows)  # paid-1, paid-10..19: 11 rows
    assert short == model_search.list_result("paid-1", rows) and "lab/paid-12" in short

    console = Console(file=io.StringIO(), width=120)
    shown = model_search.list_result("", rows)
    ui.print_tool_result(console, shown, name="list_models", args={})
    screen = console.file.getvalue()
    assert "55 models, with the cost of each:" in screen
    assert all(f"maker/model-{n}: free" in screen for n in range(25))
    assert "lab/paid-29: $1 in / $2 out per 1M" in screen and "more" not in screen


def test_list_models_through_the_loop_returns_the_summary(monkeypatch):
    from minni_code.cli.model_search import Row
    from minni_code.engine import agent

    rows = [Row("openrouter", f"lab/paid-{n}", "", (1.0, 2.0)) for n in range(30)]
    monkeypatch.setattr(model_search, "catalog", lambda client: rows)
    state = _State()
    result = agent._execute_tool(
        state.console, state.cfg, agent.AutoApprove(), "list_models", {}, client=state.client
    )
    assert result.startswith("30 models are in the live catalog") and "lab/paid-3" not in result


# --- each way a person asks: the words a model passes on, as the person said them ------------

SHAPES = [
    # (what the person typed, what the model sends as `model`, what it lands on)
    ("switch to opus", "opus", ("claude", "opus")),
    ("switch to opus using my claude sub", "opus using my claude sub", ("claude", "opus")),
    ("switch to opus using my claude sub", "Claude opus", ("claude", "opus")),
    ("go back to Claude", "Claude", ("claude", "sonnet")),
    ("go back to Claude", "back to claude", ("claude", "sonnet")),
    (
        "use haiku for the rest of this (mid-task)",
        "haiku for the rest of this",
        ("claude", "haiku"),
    ),
    (
        "use the free nemotron on openrouter",
        "nemotron ultra free",
        ("openrouter", "nvidia/nemotron-3-ultra-550b-a55b:free"),
    ),
]


def _with_claude(monkeypatch):
    from minni_code.cli import commands
    from tests.cli import test_model_search as tms

    monkeypatch.setattr(commands, "_claude_ready", lambda console, cfg=None: True)
    state = _State()
    state.client = tms._Client(
        rows=list(tms.ROWS) + [tms.Row("claude", m) for m in ("sonnet", "opus", "haiku")]
    )
    model_search.forget()
    model_search.catalog(state.client)
    return state


def _case_test_each_way_of_asking_lands_on_the_model(typed, sent, lands, monkeypatch):
    _answer(monkeypatch, "no")
    state = _with_claude(monkeypatch)
    result = _switch(state, model=sent)
    assert (state.cfg.provider, state.cfg.model) == lands, (typed, result)
    assert result.startswith("Switched to")


def test_each_way_of_asking_lands_on_the_model(monkeypatch):
    each_case(
        _case_test_each_way_of_asking_lands_on_the_model,
        "typed,sent,lands",
        SHAPES,
        monkeypatch=monkeypatch,
    )


def test_use_kimi_with_two_kimis_lists_them_and_switches_nothing(monkeypatch):
    """ "use Kimi" where two Kimi ids exist: the list comes back for the person, never a guess."""
    _answer(monkeypatch, "no")
    state = _with_claude(monkeypatch)
    result = _switch(state, model="use kimi")
    assert state.cfg.model is None and result.startswith("2 models match 'use kimi'")


def test_words_no_model_holds_never_switch(monkeypatch):
    _answer(monkeypatch, "no")
    state = _with_claude(monkeypatch)
    assert _switch(state, model="the rest of this").startswith("No model matches")
    assert state.cfg.model is None


def test_the_model_command_keeps_its_strict_search(monkeypatch):
    # The forgiving words are switch_model's only: /model with filler still asks for a name.
    state = _with_claude(monkeypatch)
    chosen, found = model_search.resolve("opus using my claude sub", state.client.rows, "nvidia")
    assert chosen is None and found == []


def test_asking_again_for_a_model_that_is_skipped_says_so(monkeypatch):
    # "try glm again" got "Already on z-ai/glm-5.3-flash. Nothing
    # changed." while GLM, hung at NVIDIA, was skipped for 10 minutes and Nemotron answered.
    _answer(monkeypatch, "no")
    state = _State()
    nemo = "nvidia/nemotron-3-ultra-550b-a55b"
    state.cfg.model = FREE
    state.client.skipped_for = lambda model: 540.0 if model == FREE else 0.0
    state.client.answered = {"asked": ("openrouter", FREE), "provider": "openrouter", "model": nemo}
    again = _switch(state, model=FREE)
    assert again.startswith(f"Already set to {FREE} (openrouter), but it failed on its last try")
    assert "skipped for about 9 more minutes; nvidia/nemotron-3-ultra-550b-a55b answers" in again
    assert "Switching again will not help" in again
    state.client.skipped_for = lambda model: 0.0  # not skipped, but the last reply was another's
    state.client.answered["model"] = "other/model"
    again = _switch(state, model=FREE)
    assert "did not answer its last call and other/model answered instead" in again
    state.client.answered = {"asked": ("openrouter", FREE), "provider": "openrouter", "model": FREE}
    assert _switch(state, model=FREE) == f"Already on {FREE} (openrouter). Nothing changed."


def test_the_breaker_says_how_long_a_model_is_still_skipped():
    from minni_code.llm import plan

    now = [1000.0]
    breaker = plan.Breaker(clock=lambda: now[0])
    assert breaker.seconds_left("m") == 0.0
    breaker.trip("m")
    now[0] += 60.0
    assert breaker.seconds_left("m") == plan.DEAD_OPEN_S - 60.0
    assert breaker.is_open("m")  # reading it changed nothing


def test_a_provider_the_person_named_narrows_the_list_and_one_match_says_switch(monkeypatch):
    # "switch to minimax llm from nvidia" called list_models with no provider, got four paid
    # OpenRouter models beside NVIDIA's one, and asked which, though the person named NVIDIA.
    from minni_code.engine import agent

    asked = _answer(monkeypatch, "yes")
    state = _State()
    auto = agent.AutoApprove()
    auto.last_message = "switch to deepseek from nvidia"
    told = agent._execute_tool(
        state.console, state.cfg, auto, "list_models", {"words": "deepseek"}, client=state.client
    )
    assert "deepseek-ai/deepseek-v3.2" in told and "deepseek/deepseek-chat" not in told
    assert told.endswith(
        "Exactly one model matches and the person asked to switch: call switch_model with "
        "deepseek-ai/deepseek-v3.2 now, without asking which one."
    )
    assert state.cfg.model is None and asked == []  # it still switches nothing itself
    auto.last_message = "what deepseek models are on nvidia?"  # a question: no nudge
    told = agent._execute_tool(
        state.console, state.cfg, auto, "list_models", {"words": "deepseek"}, client=state.client
    )
    assert "Exactly one" not in told and "deepseek/deepseek-chat" not in told
    auto.last_message = "switch to deepseek"  # no provider named: both providers, no nudge
    told = agent._execute_tool(
        state.console, state.cfg, auto, "list_models", {"words": "deepseek"}, client=state.client
    )
    assert "deepseek/deepseek-chat" in told and "Exactly one" not in told
    assert model_search.provider_said("use nvidia or openrouter") == ""  # both: neither
    assert model_search.provider_said("from NVDA please") == "nvidia"


def test_switch_model_takes_the_provider_the_person_named(monkeypatch):
    # "switch to minimax from nvidia" sent switch_model {"model": "minimax"}; five matched,
    # one on NVIDIA, and it asked which, though the person named NVIDIA.
    from minni_code.engine import agent

    asked = _answer(monkeypatch, "no")
    state = _State()
    state.cfg.nvidia_api_key = "nvapi-" + "a" * 64
    auto = agent.AutoApprove()
    auto.last_message = "switch to deepseek from nvidia"
    result = agent._execute_tool(
        state.console, state.cfg, auto, "switch_model", {"model": "deepseek"}, client=state.client
    )
    assert result.startswith("Switched to deepseek-ai/deepseek-v3.2 (nvidia)")
    assert (state.cfg.provider, state.cfg.model) == ("nvidia", "deepseek-ai/deepseek-v3.2")
    assert asked == []
    state = _State()  # no provider named: the list, as before
    auto.last_message = "switch to deepseek"
    result = agent._execute_tool(
        state.console, state.cfg, auto, "switch_model", {"model": "deepseek"}, client=state.client
    )
    assert result.startswith("3 models match 'deepseek'. Not switched yet.")
    assert state.cfg.model is None


# --- the person's own words when the model sends an id from its memory (the person said
# "kimi k.3.1" and the model looked for kimi-k2) ----------------------------------------------


def _walk_catalog(monkeypatch):
    from tests.cli import test_model_search as tms

    state = _with_claude(monkeypatch)
    state.cfg.provider = "nvidia"
    state.cfg.nvidia_api_key = "nvapi-" + "a" * 64
    state.client.rows = [
        *state.client.rows,
        tms.Row("nvidia", "moonshotai/kimi-k3.1-pro"),
        tms.Row("openrouter", "anthropic/claude-haiku-5.5", "", (0.1, 0.5)),
        tms.Row("openrouter", "anthropic/claude-haiku-4.5", "", (1.0, 5.0)),
    ]
    model_search.forget()
    model_search.catalog(state.client)
    return state


def _said(state, model, said):
    args = {"model": model}
    return model_search.switch_tool(state.console, state.cfg, state.client, args, said=said)


WALK = [
    # (the person's message, the id the model sent from memory, where it lands)
    (
        "switch to kimi k3.1 model from nvidia",
        "moonshotai/kimi-k2-instruct",
        ("nvidia", "moonshotai/kimi-k3.1-pro"),
    ),
    ("change to haiku using my own claude subscription", "claude-3-5-haiku-20241022", None),
]


def _case_test_an_id_from_memory_lands_on_the_model_the_person_named(
    said, sent, lands, monkeypatch
):
    asked = _answer(monkeypatch, "no")
    state = _walk_catalog(monkeypatch)
    result = _said(state, sent, said)
    lands = lands or ("claude", "haiku")
    assert (state.cfg.provider, state.cfg.model) == lands, result
    assert result.startswith(f"Switched to {lands[1]} ({lands[0]})") and asked == []


def test_an_id_from_memory_lands_on_the_model_the_person_named(monkeypatch):
    each_case(
        _case_test_an_id_from_memory_lands_on_the_model_the_person_named,
        "said,sent,lands",
        WALK,
        monkeypatch=monkeypatch,
    )


def test_their_words_decide_only_when_they_name_one_listed_model(monkeypatch):
    _answer(monkeypatch, "no")
    state = _walk_catalog(monkeypatch)
    # A provider's name alone picks nothing: no NVIDIA model holds "glm", so no switch to
    # NVIDIA's default.
    result = _said(state, "z-ai/glm-4.5", "switch to glm from nvidia")
    assert result.startswith("Not switched: z-ai/glm-4.5") and state.cfg.model is None
    # Not a request to switch: the model's id is judged alone.
    result = _said(state, "moonshotai/kimi-k2-instruct", "what is kimi k3.1 from nvidia like")
    assert result.startswith("Not switched:") and state.cfg.model is None
    # "claude haiku" with Claude set up is the Claude provider's Haiku, not OpenRouter's two.
    result = _said(state, "claude-3-5-haiku-20241022", "switch to claude haiku")
    assert (state.cfg.provider, state.cfg.model) == ("claude", "haiku"), result


@pytest.mark.usefixtures("claude_plan_on")
def test_the_person_naming_their_claude_subscription_names_the_claude_provider():
    assert model_search.provider_said("haiku using my own claude subscription") == "claude"
    assert model_search.provider_said("switch to claude haiku") == ""  # OpenRouter has it too
    assert model_search.provider_said("my claude sub from openrouter") == ""  # both: neither


def test_the_tool_asks_for_the_persons_words_not_an_id_from_memory():
    text = next(
        s["function"]["description"]
        for s in TOOL_SCHEMAS
        if s["function"]["name"] == "switch_model"
    )
    assert "never an id from memory" in text and "By id or words" not in text


# --- "claude" names the Claude provider ("switch to claude sonnet" listed five OpenRouter
# anthropic/claude-sonnet ids beside the Claude row) -------------------------------------------


def _with_openrouter_sonnets(monkeypatch):
    from tests.cli import test_model_search as tms

    state = _walk_catalog(monkeypatch)
    state.client.rows = [
        *state.client.rows,
        tms.Row("openrouter", "anthropic/claude-sonnet-5", "", (2.0, 10.0)),
        tms.Row("openrouter", "anthropic/claude-sonnet-5.5", "", (2.0, 10.0)),
        tms.Row("openrouter", "anthropic/claude-sonnet-4.6", "", (3.0, 15.0)),
    ]
    model_search.forget()
    model_search.catalog(state.client)
    return state


CLAUDE_WORD = [
    # (the person's message, what the model sent)
    ("switch to claude sonnet", "claude sonnet"),  # the person's words, word for word
    ("switch to claude sonnet", "anthropic/claude-sonnet-5.5"),  # an id from the list
    ("use claude opus", "opus claude"),
    # A Claude model's name alone, with Claude set up.
    ("switch to sonnet 5.5", "sonnet 5.5"),
    ("switch to sonnet 5.5", "anthropic/claude-sonnet-5.5"),
]


def _case_test_claude_and_a_model_name_pick_the_claude_provider(said, sent, monkeypatch):
    asked = _answer(monkeypatch, "no")
    state = _with_openrouter_sonnets(monkeypatch)
    result = _said(state, sent, said)
    model = "opus" if "opus" in said else "sonnet"
    assert (state.cfg.provider, state.cfg.model) == ("claude", model), result
    assert asked == []  # no paid OpenRouter question


def test_claude_and_a_model_name_pick_the_claude_provider(monkeypatch):
    each_case(
        _case_test_claude_and_a_model_name_pick_the_claude_provider,
        "said,sent",
        CLAUDE_WORD,
        monkeypatch=monkeypatch,
    )


def test_openrouters_claude_copies_only_when_the_person_names_openrouter(monkeypatch):
    _answer(monkeypatch, "no")
    state = _with_openrouter_sonnets(monkeypatch)
    result = _said(state, "claude sonnet", "switch to claude sonnet on openrouter")
    assert (state.cfg.provider, state.cfg.model) == ("nvidia", None), result
    assert "anthropic/claude-sonnet-5.5" in result  # OpenRouter's, for the person to pick


def test_without_claude_set_up_the_word_claude_lists_as_before(monkeypatch):
    from tests.cli import test_model_search as tms

    _answer(monkeypatch, "no")
    state = _State()
    state.client.rows = [
        *state.client.rows,
        tms.Row("openrouter", "anthropic/claude-sonnet-5", "", (2.0, 10.0)),
        tms.Row("openrouter", "anthropic/claude-sonnet-5.5", "", (2.0, 10.0)),
    ]
    model_search.forget()
    model_search.catalog(state.client)
    result = _said(state, "claude sonnet", "switch to claude sonnet")
    assert state.cfg.model is None and result.startswith("2 models match")


def test_a_claude_name_on_openrouter_stays_openrouters(monkeypatch):
    _answer(monkeypatch, "no")
    state = _with_openrouter_sonnets(monkeypatch)
    result = _said(state, "sonnet 5.5", "switch to sonnet 5.5 on openrouter")
    assert state.cfg.provider != "claude", result


# --- a model on two providers ----------------------------------------------------------------

KIMI = "moonshotai/kimi-k3.1-pro"


def _both(monkeypatch, answer="yes"):
    """A session on NVIDIA where Kimi K3.1 Pro is on NVIDIA (free) and OpenRouter (paid)."""
    asked = _answer(monkeypatch, answer)
    state = _State(provider="nvidia")
    state.cfg.nvidia_api_key = "nvapi-" + "a" * 64
    state.client.rows = [*state.client.rows, ("nvidia", KIMI)]
    model_search.forget()
    return state, asked


def test_the_provider_argument_reaches_the_other_providers_copy(monkeypatch):
    # "lets switch to kimi on openrouter", then "kimi-k3.1": it went to NVIDIA's copy.
    state, asked = _both(monkeypatch)
    result = _switch(state, model="kimi-k3.1", provider="openrouter")
    assert (state.cfg.provider, state.cfg.model) == ("openrouter", KIMI)
    assert result.startswith(f"Switched to {KIMI} (openrouter)")
    assert len(asked) == 1 and "is paid" in asked[0]  # the paid question is still the person's


def test_a_provider_written_into_the_id_or_the_words_is_read(monkeypatch):
    def check(words):
        state, _ = _both(monkeypatch)
        result = _switch(state, model=words)
        assert (state.cfg.provider, state.cfg.model) == ("openrouter", KIMI), (words, result)

    each_case(
        check,
        "words",
        [
            f"openrouter/{KIMI}",
            f"{KIMI} on openrouter",
            f"openrouter {KIMI}",
            "kimi k3.1 pro via openrouter",
        ],
    )


def test_a_correction_naming_both_providers_moves_to_the_other_one(monkeypatch):
    # "you switched to it on nvidia, i said openrouter" answered "Already set to ... (nvidia)".
    state, _ = _both(monkeypatch)
    assert _switch(state, model=KIMI).startswith(f"Switched to {KIMI} (nvidia)")
    result = _said(state, KIMI, "you switched to it on nvidia, i said openrouter")
    assert (state.cfg.provider, state.cfg.model) == ("openrouter", KIMI), result


def test_a_switch_says_when_another_provider_has_the_same_model(monkeypatch):
    state, _ = _both(monkeypatch)
    result = _switch(state, model=KIMI)
    assert state.cfg.provider == "nvidia"  # the free copy first, as before
    assert "OpenRouter (paid) also has this model." in result and "provider" in result
    again = _switch(state, model=KIMI)
    assert again.startswith("Already on") and "OpenRouter (paid) also has this model." in again
    # A model on one provider says nothing more.
    assert "also has" not in _switch(state, model="deepseek-ai/deepseek-v3.2")


def test_a_makers_prefix_that_is_a_provider_name_is_still_the_id(monkeypatch):
    state, _ = _both(monkeypatch)
    nemo = "nvidia/nemotron-3-ultra-550b-a55b"
    assert model_search.split_provider(nemo, model_search.catalog(state.client)) == ("", nemo)
    assert _switch(state, model=nemo).startswith(f"Switched to {nemo} (nvidia)")
    assert (state.cfg.provider, state.cfg.model) == ("nvidia", nemo)


def test_the_model_command_takes_a_provider_and_says_when_two_have_the_id(monkeypatch):
    state, asked = _both(monkeypatch)
    assert model_search.pick(state, KIMI) == ("nvidia", KIMI)  # free first, as before
    assert model_search.pick(state, f"openrouter {KIMI}") == ("openrouter", KIMI)
    assert model_search.pick(state, f"{KIMI} on openrouter") == ("openrouter", KIMI)
    rows = model_search.catalog(state.client)
    assert model_search.also_on(rows, "nvidia", KIMI) == "OpenRouter (paid) also has this model."
    assert model_search.also_on(rows, "openrouter", KIMI) == "NVIDIA (free) also has this model."
    assert model_search.also_on(rows, "openrouter", "qwen/qwen3-coder") == ""


def test_the_schema_offers_the_provider():
    schema = next(t for t in TOOL_SCHEMAS if t["function"]["name"] == "switch_model")
    props = schema["function"]["parameters"]["properties"]
    assert props["provider"]["enum"] == ["nvidia", "openrouter", "anthropic", "claude"]
    assert schema["function"]["parameters"]["required"] == ["model"]
