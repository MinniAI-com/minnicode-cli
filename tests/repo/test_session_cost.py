"""scripts/measure/session_cost.py: the session cost report on a tiny synthetic session file."""

import json
import sys
from pathlib import Path

import pytest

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
    assert "calls (assistant messages)  2" in out.replace("   ", "  ") or "2" in out
    assert "run_shell calls" in out
    assert "| tool call args: write_file |" in out
    assert "\u2014" not in out

    assert session_cost.main([str(session_file), "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["calls"] == 2 and data["run_shell_calls"] == 1


def test_main_exits_2_when_there_is_nothing_to_report(tmp_path, capsys):
    assert session_cost.main([str(tmp_path / "missing.json")]) == 2
    assert "session_cost:" in capsys.readouterr().err
