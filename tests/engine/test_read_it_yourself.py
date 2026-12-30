"""A local model that stops before doing the work is nudged to do it (nudges.py,
_read_it_yourself_nudge). On qwen2.5-coder 7b: "Please provide the relevant
code snippet" with app.py in the folder, then "I'll fix this" with no edit."""

import io

from rich.console import Console

from minni_code.core.config import Config
from minni_code.engine import nudges as nudges_mod
from minni_code.engine.agent import run_turn
from minni_code.safety import AutoApprove


class _Replies:
    def __init__(self, replies):
        self.replies, self.seen = list(replies), []

    def turn_stream(self, messages, tools=None, tool_choice="auto", **kwargs):
        self.seen.append([m.get("content") for m in messages])
        text = self.replies.pop(0)
        yield ("text", text)
        yield (
            "done",
            {
                "message": {"role": "assistant", "content": text},
                "finish_reason": "stop",
                "usage": None,
            },
        )


def _turn(tmp_path, provider, replies, typed="Fix add in app.py."):
    cfg = Config(provider=provider, model="m", root=str(tmp_path))
    client = _Replies(replies)
    console = Console(file=io.StringIO(), width=120)
    messages: list = []
    usage = {"input_tokens": 0, "output_tokens": 0}
    run_turn(console, cfg, client, AutoApprove(), messages, usage, typed)
    return client, messages


def test_stopping_short_is_nudged_up_to_the_limit_then_the_turn_ends(tmp_path):
    replies = ["Please provide the relevant code snippet so I can fix it."] + [
        "I'll fix this now."
    ] * nudges_mod.READ_NUDGES_MAX
    client, messages = _turn(tmp_path, "local", replies)
    nudges = [m for m in messages if m.get("content") == nudges_mod.READ_IT_YOURSELF_NUDGE]
    assert len(nudges) == nudges_mod.READ_NUDGES_MAX
    assert len(client.seen) == nudges_mod.READ_NUDGES_MAX + 1  # the last one ends the turn


def test_a_cloud_model_and_a_real_answer_are_never_nudged(tmp_path):
    client, _ = _turn(tmp_path, "openrouter", ["Please provide the code."])
    assert len(client.seen) == 1
    client, _ = _turn(tmp_path, "local", ["Fixed: add now returns a + b."])
    assert len(client.seen) == 1


def test_a_message_that_is_only_a_rule_is_never_nudged(tmp_path):
    """ "Always use tabs" orders nothing now: the reply that will write tabs is the answer."""
    said = "Understood. I'll write tabs from now on."
    assert nudges_mod._stops_short(said) and nudges_mod._only_announces(said)
    for typed in (
        "always use tabs",
        "From now on, use tabs, never spaces. Thanks!",
        "always use tabs\nnever write a comment",
    ):
        for provider in ("local", "claude"):
            client, _ = _turn(tmp_path, provider, [said], typed)
            assert len(client.seen) == 1, typed
    for typed in (
        "always use tabs. Fix add in app.py.",
        "fix app.py, and from now on use tabs",
        "never ask, just fix app.py",
        "always use tabs, then rename app.py to main.py",
    ):
        client, _ = _turn(tmp_path, "local", [said, "Fixed: it is done."], typed)
        assert len(client.seen) == 2, typed


def test_what_counts_as_stopping_short():
    for text in (
        "Please provide the relevant code snippet.",
        "Could you please provide the path to the file?",
        "Let's start by finding the add function in app.py.",
        "Understood. I'll read the app.py file to see the function.",
        "The bug is a minus sign. I'll fix this and then prove it works.",
    ):
        assert nudges_mod._stops_short(text), text
    for text in ("Fixed: add returns a + b now.", "Done. The tests pass.", ""):
        assert not nudges_mod._stops_short(text), text


def test_haiku_announcing_a_step_and_stopping_is_nudged(tmp_path):
    """Haiku on the claude provider: one sentence, 250 blanks, "<br>", no tool call."""
    said = "I'll start by mapping the game and finding the current item code." + " " * 250 + "<br>"
    assert nudges_mod._only_announces(said) and nudges_mod._stops_short(said)
    client, messages = _turn(tmp_path, "claude", [said, "Done: items changed, 40 tests pass."])
    assert len(client.seen) == 2
    assert [m for m in messages if m.get("content") == nudges_mod.READ_IT_YOURSELF_NUDGE]
    for answer in (
        "Done. The tests pass.",
        "I'll fix the second bug next if you want. Shall I?",
        "The cause is the minus sign. " * 30 + "I'll fix this now.",
    ):
        assert not nudges_mod._only_announces(answer), answer
    client, _ = _turn(tmp_path, "claude", ["Fixed: add returns a + b now."])
    assert len(client.seen) == 1
