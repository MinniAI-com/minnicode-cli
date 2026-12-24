"""Searching MinniCode's help (src/minni_code/help/search.py): plain word scoring over the rendered
docs, no network, capped answers. Twenty real questions, and three added after review, each find the
section that answers them in the top three. The terminal searches its own file; Desktop searches
both."""

import socket

import pytest

from minni_code import extensions
from minni_code.help import search
from tests.cases import each_case


@pytest.fixture(autouse=True)
def terminal():
    """The terminal, with nothing plugged in, until a test calls `in_desktop`."""
    extensions.unplug()
    yield
    extensions.unplug()


# (what a user asks, a part of the id of the section that answers it)
QUESTIONS = [
    ("my fleet won't start", "desktop-runbook/the-test-command-fails-on-the-project"),
    ("how do I change my key", "readme/4-choose-how-it-reaches-an-ai-model"),
    ("how do I change my API key", "readme/4-choose-how-it-reaches-an-ai-model"),
    ("what is the Safe Room", "fleets-guide/13-the-safe-room-and-the-fleet-tab"),
    ("update failed", "support-runbook/minnicode-update-the-new-version-failed-its-check"),
    ("how do I update minnicode", "readme/update-or-remove"),
    ("what is a playbook", "fleets-guide/15-playbooks-and-each-step-s-check"),
    ("how do I connect an MCP server", "guide/connect-other-tools-mcp"),
    ("how do I use Claude on my Anthropic key", "guide/use-claude-on-your-own-anthropic-key"),
    ("how do I sign in", "readme/3-sign-in-or-go-on-without-an-account"),
    ("where does minnicode keep my settings", "guide/where-minnicode-keeps-its-state"),
    ("how do I use a local model with ollama", "guide/keys-and-models-in-detail"),
    ("fleet budget reached", "desktop-runbook/budget-reached"),
    ("a task is blocked, try it again?", "desktop-runbook/is-blocked-try-it-again"),
    ("how do I uninstall minnicode", "guide/install-update-and-uninstall-in-detail"),
    ("my free OpenRouter key ran out of requests", "free-budget-exhausted-on-your-openrouter"),
    ("how do I give a fleet step its own check", "fleets-guide/15-playbooks-and-each-step"),
    ("Windows protected your PC", "desktop-runbook/windows-protected-your-pc"),
    ("how do I connect GitHub", "guide/connect-other-tools-mcp"),
    ("can a fleet resume after I close MinniCode", "fleets-guide/3-how-a-fleet-runs"),
    # Added after review: a how/what question about a feature finds the guide, not only
    # runbook messages that name it.
    ("how do I turn on auto mode", "guide/in-session-commands/3"),
    ("what is auto mode", "guide/everyday-use"),
    # The guide's "Retrying a blocked step" part: /4 since section 17 gained "One window at a
    # time" and the approval paragraphs grew.
    ("how do I retry a failed step", "fleets-guide/17-editing-a-fleet-and-retrying-a-step/4"),
]


def test_there_are_twenty_three_questions():
    assert len(QUESTIONS) == 23 and len({q for q, _ in QUESTIONS}) == 23


def _case_test_a_real_question_finds_its_section_in_the_top_three(question, expected):
    """In the terminal: a question about what only Desktop has finds none of its guides."""
    in_terminal = [s.id for s in search.search(question, 3)]
    if expected.startswith(("desktop-", "fleets-")):
        assert not any(sid.startswith(("desktop-", "fleets-")) for sid in in_terminal)
    else:
        assert any(expected in sid for sid in in_terminal), in_terminal


def _case_test_the_terminal_says_a_desktop_feature_is_in_desktop(question):
    text = search.answer(question)
    assert "MinniCode Desktop only" in text, text


def test_the_terminal_says_a_desktop_feature_is_in_desktop():
    each_case(
        _case_test_the_terminal_says_a_desktop_feature_is_in_desktop,
        "question",
        [
            "my fleet won't start",
            "how do I start a fleet",
            "what is the Safe Room",
            "how do I create a playbook",
            "how do I make a pipeline",
            "what is the night shift",
            "how do I use the review pane",
            "can I watch from my phone",
            "how do I switch branches",
            "run several agents at once",
        ],
    )


def test_a_real_question_finds_its_section_in_the_top_three():
    each_case(
        _case_test_a_real_question_finds_its_section_in_the_top_three,
        "question,expected",
        QUESTIONS,
    )


def test_the_answer_is_capped_and_says_where_each_part_comes_from():
    text = search.answer("key")
    assert len(text) <= search.CAP_CHARS
    assert text.startswith("MinniCode's help for 'key': 3 sections")
    assert text.count("\n## ") >= 1
    assert "\n(Support runbook" in text or "\n(README" in text
    small = search.answer("how do I change my key", cap_chars=900)
    assert len(small) <= 900 and "cut here" in small


def test_no_match_and_no_words():
    assert search.search("zzqx wwvy") == []
    assert "No help section matches" in search.answer("zzqx wwvy")
    assert search.search("the and of") == []  # stop words only


def test_titles_count_more_than_text_and_a_quoted_message_wins():
    message = "Cannot reach your local model server at"
    assert search.search(message, 1)[0].title.startswith(f'"{message}')
    plural = search.words("Playbooks fleets queries")
    assert plural == ["playbook", "fleet", "query"]


def test_a_how_to_question_leans_to_the_guides_and_trouble_to_the_runbook():
    how = search.search("how do I sign in", 1)[0]
    trouble = search.search("sign in failed", 1)[0]
    assert how.source == "README.md"
    assert trouble.source == "docs/SUPPORT.md"


def test_searching_never_touches_the_network(monkeypatch):
    def no_network(*args, **kwargs):
        raise AssertionError("the help searched the network")

    monkeypatch.setattr(socket, "socket", no_network)
    monkeypatch.setattr(socket, "create_connection", no_network)
    assert search.search("how do I update minnicode")
