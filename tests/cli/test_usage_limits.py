"""Usage in the status bar and /usage, the Claude limit summary, and the once-per-session
warnings before a plan or key limit."""

import io
from types import SimpleNamespace

import pytest
from rich.console import Console

from minni_code.cli import ui
from minni_code.engine import agent
from minni_code.llm import claudecli
from tests.cases import each_case


@pytest.fixture(autouse=True)
def _no_stale_limit(monkeypatch):
    monkeypatch.setattr(claudecli, "LAST_LIMIT", None)


def _console():
    return Console(file=io.StringIO(), force_terminal=False, width=200)


def test_short_count():
    assert ui.short_count(950) == "950"
    assert ui.short_count(12345) == "12.3k"
    assert ui.short_count(2_500_000) == "2.5M"


def test_status_bar_has_the_usage_segment_in_both_themes():
    try:
        ui.set_theme("nebula")
        parts = ui.status_bar_text("nvidia", "m", "OpenRouter 3/50 today", "12.3k in / 800 out")
        assert "12.3k in / 800 out" in "".join(text for _, text in parts)
        parts = ui.status_bar_text("nvidia", "m", "", "12.3k in / 800 out")
        assert "12.3k in / 800 out" in "".join(text for _, text in parts)
    finally:
        ui.set_theme("nebula")


def test_requests_label_on_claude_says_claude_subscription(monkeypatch):
    """On Claude the label says Claude Subscription, with no window or reset. The window and
    its reset stay in /status."""
    for limit in (
        None,
        {"status": "allowed_warning"},
        {"status": "allowed", "rateLimitType": "five_hour", "resetsAt": 9e9},
    ):
        monkeypatch.setattr(claudecli, "LAST_LIMIT", limit)
        label = agent._requests_label(SimpleNamespace(provider="claude"), None)
        assert label == "Claude Subscription"
    parts = ui.status_bar_text("claude", "opus", label, "Tokens Used: 1k in / 2 out")
    line = "".join(text for _, text in parts)
    assert "Claude Subscription" in line and "five hour" not in line and "resets" not in line
    assert (
        agent._usage_label({"input_tokens": 12345, "output_tokens": 800})
        == "Tokens Used: 12.3k in / 800 out"
    )


def _case_test_openrouter_warning_says_how_to_keep_going(has_key, expected):
    console = _console()
    stats = {"budget": {"day_used": 45, "day_limit": 50}}
    client = SimpleNamespace(has_nvidia_key=has_key)
    agent._warn_budget_once(console, stats, client, "openrouter")
    agent._warn_budget_once(console, stats, client, "openrouter")
    out = console.file.getvalue()
    assert out.count("45 of today's 50") == 1 and expected in out


def test_openrouter_warning_says_how_to_keep_going():
    each_case(
        _case_test_openrouter_warning_says_how_to_keep_going,
        "has_key, expected",
        [(True, "/provider nvidia"), (False, "resets at midnight UTC")],
        autouse=("_no_stale_limit",),
    )


def test_openrouter_warns_again_at_three_left_and_only_once():
    # Once near the limit (80%), and a last time at 3 requests left.
    console = _console()
    stats = {"budget": {"day_used": 40, "day_limit": 50}}
    client = SimpleNamespace(has_nvidia_key=False)
    agent._warn_budget_once(console, stats, client, "openrouter")
    stats["budget"] = {"day_used": 47, "day_limit": 50}
    agent._warn_budget_once(console, stats, client, "openrouter")
    agent._warn_budget_once(console, stats, client, "openrouter")
    out = console.file.getvalue()
    assert out.count("40 of today's 50") == 1
    assert out.count("Only 3 model requests are left today") == 1
    assert "NVIDIA key in /settings" in out


def test_a_session_that_starts_with_three_left_warns_once_with_the_last_warning():
    console = _console()
    stats = {"budget": {"day_used": 48, "day_limit": 50}}
    client = SimpleNamespace(has_nvidia_key=False)
    agent._warn_budget_once(console, stats, client, "openrouter")
    agent._warn_budget_once(console, stats, client, "openrouter")
    out = console.file.getvalue()
    assert out.count("Only 2 model requests are left today") == 1
    assert "of today's 50" not in out
