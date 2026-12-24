"""Harness audit fixes: run_tests offered only with a test command, pytest
through run_shell condensed, /review sees new files, /remember kind with a colon, the cost
script's call count, removed provider keys dropped from the user config."""

# The audit's tests are split by what each one protects; the rest:
#  tests/cli/test_harness_audit.py, tests/core/test_harness_audit.py,
#  tests/engine/test_harness_audit.py, tests/memory/test_harness_audit.py,
#  tests/support/test_harness_audit.py, tests/tools/test_harness_audit.py

import sys
from pathlib import Path

import pytest

from minni_code.memory import loader

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts" / "measure"))

import session_cost  # noqa: E402

# --- session_cost.py counts model requests, not scripted lines --------------------------------


def test_session_cost_excludes_scripted_assistant_lines(tmp_path):
    messages = [
        {"role": "system", "content": "s"},
        {"role": "user", "content": "=== ENVIRONMENT ===\nroot: x\n=== END ENVIRONMENT ==="},
        {"role": "assistant", "content": loader.ENV_ACK, "tool_calls": None},
        {"role": "user", "content": "do the thing"},
        {
            "role": "assistant",
            "content": None,
            "tool_calls": [
                {
                    "id": "c1",
                    "type": "function",
                    "function": {"name": "read_file", "arguments": "{}"},
                }
            ],
        },
        {"role": "tool", "tool_call_id": "c1", "content": "x"},
        {"role": "user", "content": "REMINDERS"},
        {"role": "assistant", "content": "Noted.", "tool_calls": None},
        {"role": "assistant", "content": "Done.", "tool_calls": None},
    ]
    session = {
        "id": "20261019-000000-abcd1234",
        "root": "C:\\work\\proj",
        "provider": "openrouter",
        "model": "m",
        "updated": "2026-10-19 00:00:00",
        "turns": 1,
        "usage": {"input_tokens": 10, "output_tokens": 1, "cached_input_tokens": 0},
        "messages": messages,
    }
    report = session_cost.analyze(session)

    assert report["calls"] == 2


# --- removed provider keys leave the user config ----------------------------------------------


def test_claude_code_cache_writes_are_priced_at_the_one_hour_rate():
    # Claude Code writes the 1-hour cache (2x input, $0.20/M on Haiku 5.5); the
    # report priced every write at the 5-minute rate.
    one = {"input_tokens": 1_000_000, "cache_write_input_tokens": 1_000_000}
    assert session_cost.calls_cost([{**one, "provider": "claude"}]) == pytest.approx(0.20)
    assert session_cost.calls_cost(
        [{**one, "provider": "openrouter", "model": "anthropic/claude-haiku-5.5"}]
    ) == pytest.approx(0.125)
