"""Searching MinniCode's help (src/minni_code/help/search.py): plain word scoring over the rendered
docs, no network, capped answers. Real questions each find the section that answers them in the top
three. An app that runs this engine adds a file of its own (extensions.help_parts)."""

import re
import socket

import pytest

from minni_code import extensions
from minni_code.help import search
from tests.cases import each_case


@pytest.fixture(autouse=True)
def terminal():
    """The terminal, with nothing plugged in."""
    extensions.unplug()
    yield
    extensions.unplug()


# (what a user asks, a part of the id of the section that answers it)
QUESTIONS = [
    ("how do I change my key", "readme/choose-a-model"),
    ("how do I change my API key", "readme/choose-a-model"),
    ("update failed", "support-runbook/minnicode-update-the-new-version-failed-its-check"),
    ("how do I update minnicode", "readme/update-or-remove"),
    ("how do I connect an MCP server", "guide/connect-other-tools-mcp"),
    ("how do I use Claude on my Anthropic key", "guide/use-claude-on-your-own-anthropic-key"),
    ("how do I sign in", "readme/sign-in-or-go-on-without-an-account"),
    ("where does minnicode keep my settings", "guide/where-minnicode-keeps-its-state"),
    ("how do I use a local model with ollama", "guide/keys-and-models-in-detail"),
    ("how do I uninstall minnicode", "guide/install-update-and-uninstall-in-detail"),
    ("my free OpenRouter key ran out of requests", "free-budget-exhausted-on-your-openrouter"),
    ("how do I connect GitHub", "guide/connect-other-tools-mcp"),
    # Added after review: a how/what question about a feature finds the guide, not only
    # runbook messages that name it.
    ("how do I turn on auto mode", "guide/in-session-commands/3"),
    ("what is auto mode", "readme/safety"),  # the section that defines it
]


def _case_test_a_real_question_finds_its_section_in_the_top_three(question, expected):
    found = [s.id for s in search.search(question, 3)]
    assert any(expected in sid for sid in found), found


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
    assert text.count("\n## ") == 3
    assert len(re.findall(r"\n\((?:Support runbook|README)", text)) == 3
    small = search.answer("how do I change my key", cap_chars=900)
    assert len(small) <= 900 and "cut here" in small


def test_no_match_and_no_words():
    assert search.search("zzqx wwvy") == []
    assert "No help section matches" in search.answer("zzqx wwvy")
    assert search.search("the and of") == []  # stop words only


def test_titles_count_more_than_text_and_a_quoted_message_wins():
    message = "Cannot reach your local model server at"
    assert search.search(message, 1)[0].title.startswith(f'"{message}')
    plural = search.words("Settings keys queries")
    assert plural == ["setting", "key", "query"]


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
