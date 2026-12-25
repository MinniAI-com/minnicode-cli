"""scripts/measure/session_cost.py: the session cost report on a tiny synthetic session file."""

import json
import re
import sys
from pathlib import Path

import pytest

from minni_code.memory import loader

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts" / "measure"))

import session_cost  # noqa: E402

BIG = "x" * 400  # 100 tokens at chars / 4


def _session(messages, usage, session_id="20261015-120000-abcd1234"):
    return {
        "id": session_id,
        "root": "C:\\work\\proj",
        "provider": "nvidia",
        "model": "nvidia/nemotron-3-ultra",
        "updated": "2026-10-15 12:00:00",
        "turns": 1,
        "usage": usage,
        "messages": messages,
    }


def _call(call_id, name, args):
    return {
        "id": call_id,
        "type": "function",
        "function": {"name": name, "arguments": json.dumps(args)},
    }


@pytest.fixture
def session_file(tmp_path):
    messages = [
        {"role": "system", "content": "s" * 40},
        {"role": "user", "content": "u" * 80},
        {
            "role": "assistant",
            "content": None,
            "tool_calls": [
                _call("c1", "write_file", {"path": "a.py", "content": BIG}),
                _call("c2", "run_shell", {"command": "pytest -q"}),
            ],
        },
        {"role": "tool", "tool_call_id": "c1", "content": "Wrote a.py"},
        {"role": "tool", "tool_call_id": "c2", "content": "r" * 200},
        {"role": "assistant", "content": "Done." + "a" * 35, "tool_calls": None},
    ]
    usage = {"input_tokens": 1_000, "output_tokens": 50, "cached_input_tokens": 200}
    path = tmp_path / "20261015-120000-abcd1234.json"
    path.write_text(json.dumps(_session(messages, usage)), encoding="utf-8")
    return path


def test_report_counts_calls_tokens_shell_runs_and_cost(session_file):
    report = session_cost.analyze(json.loads(session_file.read_text(encoding="utf-8")))

    assert report["calls"] == 2
    assert report["input_tokens"] == 1_000
    assert report["cached_input_tokens"] == 200
    assert report["output_tokens"] == 50
    assert report["reasoning_tokens"] == 0
    assert report["run_shell_calls"] == 1
    assert report["run_tests_calls"] == 0
    # 800 uncached at $0.10/M + 200 cached at $0.01/M + 50 out at $0.50/M
    assert report["cost_usd_haiku"] == pytest.approx((800 * 0.10 + 200 * 0.01 + 50 * 0.50) / 1e6)
    assert report["compacted"] is False


def test_breakdown_is_per_kind_and_per_tool_name(session_file):
    report = session_cost.analyze(json.loads(session_file.read_text(encoding="utf-8")))
    kinds = report["breakdown"]

    assert kinds["system"] == 10
    assert kinds["user"] == 20
    assert kinds["assistant text"] == 10
    assert kinds["tool call args: write_file"] > 100  # the 400-char content plus the JSON around it
    assert kinds["tool call args: run_shell"] < 10
    assert kinds["tool result: run_shell"] == 50
    assert kinds["tool result: write_file"] == session_cost.approx_tokens("Wrote a.py")
    assert report["final_conversation_tokens"] == sum(kinds.values())
    # Largest first, so the biggest spender tops the table.
    assert list(kinds)[0] == "tool call args: write_file"


def test_the_prices_it_counts_with():
    # Dollars per million tokens. A change here is a change of what the script reports.
    assert session_cost.HAIKU_PRICES == {
        "input": 0.10,
        "output": 0.50,
        "cache_read": 0.01,
        "cache_write": 0.125,
    }


def test_claude_code_cache_writes_are_priced_at_the_one_hour_rate():
    # Claude Code writes the 1-hour cache (2x input, $0.20/M on Haiku 5.5); the
    # report priced every write at the 5-minute rate.
    one = {"input_tokens": 1_000_000, "cache_write_input_tokens": 1_000_000}
    assert session_cost.calls_cost([{**one, "provider": "claude"}]) == pytest.approx(0.20)
    assert session_cost.calls_cost(
        [{**one, "provider": "openrouter", "model": "anthropic/claude-haiku-5.5"}]
    ) == pytest.approx(0.125)


def test_session_cost_excludes_scripted_assistant_lines():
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


def test_compacted_session_is_flagged():
    messages = [
        {"role": "system", "content": "s"},
        {
            "role": "user",
            "content": "[12 earlier messages summarized -- written by the model]\nsummary",
        },
        {
            "role": "assistant",
            "content": "Got it, continuing with that context.",
            "tool_calls": None,
        },
    ]
    report = session_cost.analyze(_session(messages, {"input_tokens": 1, "output_tokens": 1}))
    assert report["compacted"] is True
    assert "compacted" in session_cost.render(report)


def test_resolve_session_by_path_id_and_newest(session_file, tmp_path):
    older = tmp_path / "20261014-090000-00000000.json"
    older.write_text(json.dumps(_session([], {}, older.stem)), encoding="utf-8")
    (tmp_path / "notes.json").write_text("{}", encoding="utf-8")  # not a session id: ignored

    assert session_cost.resolve_session(str(session_file), tmp_path) == session_file
    assert session_cost.resolve_session(session_file.stem, tmp_path) == session_file
    assert session_cost.resolve_session(None, tmp_path) == session_file  # the newest wins
    with pytest.raises(FileNotFoundError):
        session_cost.resolve_session("20261013-000000-deadbeef", tmp_path)
    with pytest.raises(FileNotFoundError):
        session_cost.resolve_session(None, tmp_path / "empty")


def test_main_prints_the_report_and_json(session_file, capsys):
    assert session_cost.main([str(session_file)]) == 0
    out = capsys.readouterr().out
    assert re.search(r"^calls \(assistant messages\) +2$", out, re.M)
    assert "run_shell calls" in out
    assert "| tool call args: write_file |" in out
    assert "\u2014" not in out

    assert session_cost.main([str(session_file), "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["calls"] == 2 and data["run_shell_calls"] == 1


def test_main_exits_2_when_there_is_nothing_to_report(tmp_path, capsys):
    assert session_cost.main([str(tmp_path / "missing.json")]) == 2
    assert "session_cost:" in capsys.readouterr().err
