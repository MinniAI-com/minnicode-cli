"""A turn asked to remember something ends with a save, or the person reads that nothing was
saved (memory/save_check.py). A free model answered "Understood. I'll keep that going forward."
with no save call at all. Offline: a scripted client, no provider."""

import io

import pytest
from rich.console import Console

from minni_code.core import events
from minni_code.core.config import Config
from minni_code.engine import agent as agent_mod
from minni_code.engine import nudges
from minni_code.memory import memorydir, save_check
from minni_code.safety import AutoApprove
from minni_code.tools import shell, todo
from tests.cases import each_case
from tests.memory.test_project_facts import Scripted

ASK = "Remember that I prefer British spelling in comments."
SAVE = (
    "save_memory",
    {
        "name": "british-spelling",
        "description": "The user prefers British spelling in comments",
        "content": "The user prefers British spelling in comments.",
        "scope": "user",
    },
)
# What the model really answered, word for word, with no tool call.
FALSE_PROMISE = "Understood. I'll keep British spelling preferences in comments going forward."


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    todo.clear_todos()
    monkeypatch.setattr(shell, "ONE_SHOT", False)
    yield
    todo.clear_todos()


def _turn(root, script, ask=ASK, auto=None):
    client = Scripted(script)
    console = Console(file=io.StringIO(), force_terminal=False, width=200)
    cfg = Config(provider="fake", model=None, root=str(root))
    messages = [{"role": "system", "content": "s"}]
    stats = {}
    ok = agent_mod.run_turn(
        console,
        cfg,
        client,
        auto or AutoApprove(),
        messages,
        {"input_tokens": 0, "output_tokens": 0},
        ask,
        stats=stats,
        loaded_nested_memory=set(),
        typed=ask,
    )
    assert ok is True
    asked = [m for m in messages if m["role"] == "user" and m["content"] == save_check.NUDGE]
    assert nudges.is_nudge(save_check.NUDGE)  # history never shows it as the person's words
    return client, len(asked), console.file.getvalue()


def _saved(root):
    return [m["name"] for m in memorydir.list_memories(str(root), "user")]


def test_a_promise_with_no_save_is_asked_again_and_then_saved(tmp_path):
    seen = []
    unsubscribe = events.subscribe(seen.append)
    try:
        client, asked, out = _turn(tmp_path, [FALSE_PROMISE, [SAVE], "Saved."])
    finally:
        unsubscribe()

    assert asked == 1 and client.calls == 3
    assert events.Nudged("save") in seen
    assert _saved(tmp_path) == ["i-prefer-british-spelling"]
    assert "Remembered for you" in out and save_check.NOT_SAVED not in out


def test_when_the_model_still_saves_nothing_the_person_is_told(tmp_path):
    client, asked, out = _turn(tmp_path, [FALSE_PROMISE, "Saved."])

    assert asked == 1 and client.calls == 2  # asked once, never in a loop
    assert _saved(tmp_path) == []
    assert out.count(f"{save_check.NOT_SAVED} {save_check.SAVE_IT_YOURSELF}") == 1


def test_a_save_that_failed_is_not_a_save(tmp_path):
    bad = ("save_memory", {**SAVE[1], "type": "nonsense"})
    _client, asked, out = _turn(tmp_path, [[bad], "Saved your preference.", "Done."])

    assert asked == 1 and _saved(tmp_path) == []
    assert save_check.NOT_SAVED in out


def test_a_save_that_worked_costs_no_further_call(tmp_path):
    client, asked, out = _turn(tmp_path, [[SAVE], "Got it."])

    assert asked == 0 and client.calls == 2
    assert _saved(tmp_path) == ["i-prefer-british-spelling"] and save_check.NOT_SAVED not in out


def test_the_persons_no_is_not_asked_past(tmp_path):
    """A save after reading a web page asks. Told no, the model is not sent back to try again."""
    auto = AutoApprove(non_interactive=True)

    class ReadThePage(Scripted):
        def turn_stream(self, *a, **k):
            auto.read_outside = True
            yield from super().turn_stream(*a, **k)

    client = ReadThePage([[SAVE], "Saved."])
    console = Console(file=io.StringIO(), force_terminal=False, width=200)
    messages = [{"role": "system", "content": "s"}]
    agent_mod.run_turn(
        console,
        Config(provider="fake", model=None, root=str(tmp_path)),
        client,
        auto,
        messages,
        {"input_tokens": 0, "output_tokens": 0},
        ASK,
        stats={},
    )

    assert client.calls == 2 and _saved(tmp_path) == []
    assert save_check.NOT_SAVED in console.file.getvalue()


def test_a_one_shot_run_is_not_told_to_type_a_command(tmp_path, monkeypatch):
    monkeypatch.setattr(shell, "ONE_SHOT", True)
    _client, _asked, out = _turn(tmp_path, [FALSE_PROMISE, "Saved."])

    assert save_check.NOT_SAVED in out and "/remember" not in out


def test_an_edit_of_the_projects_notes_counts_as_a_save(tmp_path):
    write = ("write_file", {"path": "MINNI.md", "content": "# p\n\nBritish spelling.\n"})
    _client, asked, out = _turn(tmp_path, [[write], "Noted."], auto=AutoApprove(files=True))

    assert (tmp_path / "MINNI.md").is_file()
    assert asked == 0 and save_check.NOT_SAVED not in out


def test_a_question_about_the_save_waits_for_the_answer(tmp_path):
    question = "Should I save that for every project, or only this one?"
    client, asked, out = _turn(tmp_path, [question])

    assert asked == 0 and client.calls == 1 and save_check.NOT_SAVED not in out


def _case_what_asks_for_a_save(text):
    assert save_check.asks_to_save(text)


def _case_what_does_not(text):
    assert not save_check.asks_to_save(text)


def _case_a_reply_that_claims_a_save(reply, preference, claims):
    assert save_check.claims_a_save(reply, preference) is claims


def test_a_claim_nobody_asked_for_is_checked_too(tmp_path):
    client, asked, out = _turn(
        tmp_path, ["Done. I'll remember that.", "Nothing to save."], ask="use tabs here"
    )
    assert asked == 1 and save_check.NOT_SAVED in out


def test_ordinary_work_is_left_alone(tmp_path):
    client, asked, out = _turn(tmp_path, ["The test is fixed."], ask="Fix the failing test.")
    assert asked == 0 and client.calls == 1 and save_check.NOT_SAVED not in out


def test_what_asks_for_a_save():
    each_case(
        _case_what_asks_for_a_save,
        "text",
        [
            "remember that I prefer tabs over spaces",
            "Remember I like dark mode",
            "hey, remember that I prefer pnpm over npm",
            "Please remember that we deploy on Fridays.",
            "Fix the test. Also remember that I use zsh",
            "can you remember my timezone is EST?",
            "I want you to remember this: the staging box is slow",
            "remember: no semicolons",
            "don't forget that I use fish",
            "memorize my editor, it is vim",
            "save that to your memory",
            "Save this as a memory",
        ],
    )


def test_what_does_not():
    each_case(
        _case_what_does_not,
        "text",
        [
            "remember to run the tests after",
            "do you remember that bug we fixed?",
            "I can't remember my password logic, explain auth.py",
            "make the form remember my choice",
            "the app should remember that the user logged in",
            "add a remember me checkbox",
            "store it in memory instead of on disk",
            "put these in a memory map",
            "Fix the failing test.",
            "",
        ],
    )


def test_a_reply_that_claims_a_save():
    each_case(
        _case_a_reply_that_claims_a_save,
        "reply,preference,claims",
        [
            ("I've saved that to my memory.", False, True),
            ("I'll remember that.", False, True),
            ("Saved. I'll keep answers concise.", True, True),
            ("Your preference is saved.", True, True),
            ("I have not saved this to my memory.", False, False),
            ("Nothing was saved to your memory.", False, False),
            ("The theme preference is saved in config.json.", False, False),
            ("The rows are stored in memory until the flush.", False, False),
            ("Understood.", True, False),
        ],
    )
