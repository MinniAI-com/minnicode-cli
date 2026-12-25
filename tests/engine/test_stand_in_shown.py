"""While another model answers for the chosen one, the status line says so and the model is told.
The case: Kimi K3.1 Pro chosen on NVIDIA; NVIDIA answered 503 busy on every call, Nemotron
answered each one, the grey note showed once, the status line still named the chosen model, and
Nemotron told the person "Already on moonshotai/kimi-k3.1-pro"."""

import io

from rich.console import Console

from minni_code.cli import ui
from minni_code.core.config import Config
from minni_code.engine import agent
from minni_code.safety import AutoApprove
from tests.cases import each_case

KIMI = "moonshotai/kimi-k3.1-pro"
NEMOTRON = "nvidia/nemotron-3-ultra-550b-a55b"
BUSY = "was busy (HTTP 503)"


class _Answers:
    """Every call answered by `model`; NVIDIA passed over Kimi first when it is not Kimi."""

    def __init__(self, model):
        self.model = model

    def turn_stream(
        self, messages, tools=None, tool_choice="auto", provider=None, model=None, **kwargs
    ):
        done = {
            "message": {"role": "assistant", "content": "Hello.", "tool_calls": None},
            "finish_reason": "stop",
            "usage": {"input_tokens": 5, "output_tokens": 1},
            "provider": "nvidia",
            "model": self.model,
        }
        if self.model != KIMI:
            done["passed_over"] = BUSY
        yield ("done", done)


def _text(line) -> str:
    return "".join(piece for _, piece in line)


def _turn(cfg, client, messages, said):
    console = Console(file=io.StringIO(), force_terminal=False, width=200)
    usage = {"input_tokens": 0, "output_tokens": 0}
    agent.run_turn(console, cfg, client, AutoApprove(), messages, usage, said)
    return console.file.getvalue()


def test_his_walk_kimi_busy_shows_on_the_status_line_and_the_model_is_told(tmp_path):
    cfg = Config(provider="nvidia", model=KIMI, root=str(tmp_path))
    messages = [{"role": "system", "content": "s"}]
    nemotron = _Answers(NEMOTRON)

    first = _turn(cfg, nemotron, messages, "switch to kimi model from nvidia")
    assert f"{KIMI} {BUSY}, answered by {NEMOTRON}" in first
    assert agent.standing_in_label(cfg) == "Kimi K3.1 Pro busy"
    line = ui.status_bar_text("nvidia", NEMOTRON, standing=agent.standing_in_label(cfg))
    assert "Nemotron 3 Ultra · NVIDIA (Kimi K3.1 Pro busy)" in _text(line)

    second = _turn(cfg, nemotron, messages, "hello")
    assert "answered by" not in second  # the grey note stays once a session
    asked = [m for m in messages if m["role"] == "user"][-1]["content"]
    assert asked.startswith("hello")
    assert f"Do not say you are {KIMI}" in asked and f"say {NEMOTRON}" in asked
    assert agent.standing_in_label(cfg) == "Kimi K3.1 Pro busy"  # still, on every reply


def test_once_the_chosen_model_answers_nothing_is_said(tmp_path):
    cfg = Config(provider="nvidia", model=KIMI, root=str(tmp_path))
    messages = [{"role": "system", "content": "s"}]
    _turn(cfg, _Answers(NEMOTRON), messages, "hello")
    _turn(cfg, _Answers(KIMI), messages, "hello again")
    assert agent.standing_in_label(cfg) == ""
    _turn(cfg, _Answers(KIMI), messages, "and again")
    assert "standing in" not in [m for m in messages if m["role"] == "user"][-1]["content"]


def test_a_switch_ends_the_stand_in(tmp_path):
    cfg = Config(provider="nvidia", model=KIMI, root=str(tmp_path))
    _turn(cfg, _Answers(NEMOTRON), [{"role": "system", "content": "s"}], "hello")
    cfg.model = "minimaxai/minimax-m3"
    assert agent.standing_in_label(cfg) == "" and agent._stand_in_note(cfg) == ""


def test_the_status_line_names_the_chosen_model_beside_the_one_answering():
    line = ui.status_bar_text("nvidia", NEMOTRON, standing="Kimi K3.1 Pro busy")
    assert "Nemotron 3 Ultra · NVIDIA (Kimi K3.1 Pro busy)" in _text(line)
    assert "(" not in _text(ui.status_bar_text("nvidia", NEMOTRON))


def test_the_stand_in_is_told_who_paused_the_chosen_model(tmp_path):
    # The note said Kimi "is paused for 116s after repeated provider errors" and Nemotron
    # told the person "NVIDIA paused Kimi for 116 seconds". The pause is
    # LLMService's circuit breaker: the note names it.
    from minni_code.llm import plan

    paused = Exception()
    paused.text = f"{KIMI} paused for 116s after repeated provider errors"
    why = plan.passed_over_text(503, paused)
    cfg = Config(provider="nvidia", model=KIMI, root=str(tmp_path))
    cfg._standing_in = {
        "chosen": ("nvidia", KIMI),
        "provider": "nvidia",
        "model": NEMOTRON,
        "why": why,
    }
    note = agent._stand_in_note(cfg)
    assert f"{KIMI} was paused for 116s by Minni's LLMService after the provider's" in note
    assert "NVIDIA" not in note


def _resumed_after_a_stand_in(tmp_path) -> tuple:
    """Two turns a stand-in answered, saved and loaded back as a resume does: the messages, the
    messages read back, and the folder they were saved in."""
    from minni_code.engine import sessions

    cfg = Config(provider="nvidia", model=KIMI, root=str(tmp_path))
    messages = [{"role": "system", "content": "s"}]
    _turn(cfg, _Answers(NEMOTRON), messages, "hello")
    _turn(cfg, _Answers(NEMOTRON), messages, "are we on kimi? what model are we on")
    assert "standing in" in messages[-2]["content"]  # the model was told

    store = tmp_path / "sessions"
    sid = sessions.new_session_id()
    sessions.save(sid, cfg, messages, {"input_tokens": 0, "output_tokens": 0}, store)
    return messages, sessions.load(sid, store)["messages"], store


def test_a_resumed_session_does_not_show_the_note_as_his_words(tmp_path):
    # Nor in the session's title, or its search.
    from minni_code.engine import sessions, transcript

    messages, _, store = _resumed_after_a_stand_in(tmp_path)
    # A session whose first message carried it is titled with the person's words only.
    assert transcript.user_title(messages[-2]["content"]) == "are we on kimi? what model are we on"
    assert sessions.search("standing", sessions_dir=store) == []


def test_words_typed_like_the_note_stay_unless_minnicode_added_them_at_the_end():
    # Only MinniCode's own line, at the end, is left out.
    cfg = Config(provider="nvidia", model=KIMI, root="/tmp")
    cfg._standing_in = {
        "chosen": ("nvidia", KIMI),
        "provider": "nvidia",
        "model": NEMOTRON,
        "why": BUSY,
    }
    note = agent._stand_in_note(cfg)
    typed = "why does it say" + note + "\n\nand then this"
    assert agent.without_stand_in_note(typed) == typed
    assert agent.without_stand_in_note("hello" + note) == "hello"


def test_a_long_stand_in_note_keeps_the_mode_on_the_model_line(monkeypatch):
    # In 0.21.0, at 120 columns, "(Zzqx Not A Real Model unavailable)" pushed "auto mode on"
    # onto a line of its own. The counts shorten, then the note, first.
    monkeypatch.setattr(ui, "_line_width", lambda: 120)

    def case(standing, usage):
        parts = ui.status_bar_text(
            "nvidia",
            NEMOTRON,
            usage=usage,
            mode="auto",
            folder="proj3",
            standing=standing,
        )
        text = "".join(t for _, t in parts[1:])
        assert "\n" not in text and "auto mode on" in text and len(text) <= 120
        model = "".join(t for style, t in parts if style == "class:model")
        assert model.startswith("Nemotron 3 Ultra · NVIDIA (") and model.endswith(")")

    each_case(
        case,
        "standing, usage",
        [
            ("Zzqx Not A Real Model unavailable", "Tokens Used: 102.0k in / 20.7k out"),
            (
                "Zzqx Not A Real Model Extra Long Name unavailable",
                "Tokens Used: 1.2M in / 900k out",
            ),
        ],
    )


def _a_dead_saved_choice(tmp_path, provider, chosen, status, first, why):
    import json

    import httpx

    from minni_code.llm.direct import DirectClient

    def answer(request):
        model = json.loads(request.content)["model"]
        if model == chosen:
            detail = "Function 'f': Not found for account 'a'"
            return httpx.Response(status, json={"status": status, "detail": detail})
        chunk = {"choices": [{"delta": {"content": "Hello."}, "finish_reason": "stop"}]}
        return httpx.Response(200, content=f"data: {json.dumps(chunk)}\n\ndata: [DONE]\n\n")

    http = httpx.Client(transport=httpx.MockTransport(answer))
    client = DirectClient(**{f"{provider}_api_key": "k"}, http=http, sleep=lambda s: None)
    cfg = Config(provider=provider, model=chosen, root=str(tmp_path))
    messages = [{"role": "system", "content": "s"}]
    said = [_turn(cfg, client, messages, f"hello {n}") for n in range(5)]  # past the breaker

    assert f"({chosen} {why}, answered by {first} on {provider})" in said[0]
    assert all("Hello." in text for text in said)
    assert not any("answered by" in text for text in said[1:])
    assert agent.standing_in_label(cfg) == "Nemotron 3 Ultra unavailable"


def test_a_saved_choice_nvidia_took_down_still_gets_answers_and_says_so_once(tmp_path):
    """Nemotron 3 Ultra: 404 on every call to NVIDIA, and never up on OpenRouter, whose only
    host for it is NVIDIA. A project's settings or a resumed session can still name it."""
    from minni_code.llm import plan

    gone, busy = "is not served now (HTTP 404)", "was busy (HTTP 503)"
    each_case(
        _a_dead_saved_choice,
        "provider,chosen,status,first,why",
        [
            ("nvidia", NEMOTRON, 404, plan.NVIDIA_CHAIN[0], gone),
            ("openrouter", f"{NEMOTRON}:free", 404, plan.OPENROUTER_CHAIN[0], gone),
            ("openrouter", f"{NEMOTRON}:free", 503, plan.OPENROUTER_CHAIN[0], busy),
        ],
        tmp_path=tmp_path,
    )
