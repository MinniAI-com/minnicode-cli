"""The per-call usage log: every answered model call is recorded by the client,
saved with the session, carried over a resume, and priced call by call in the cost report."""

import json
import sys
from pathlib import Path
from types import SimpleNamespace

from minni_code.engine import sessions
from minni_code.llm.client import MinniClient, call_record

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts" / "measure"))

import session_cost  # noqa: E402


def _answer(**usage):
    return {
        "message": {"role": "assistant", "content": "ok"},
        "finish_reason": "stop",
        "usage": usage,
        "provider": "claude",
        "model": "claude-sonnet-5-5",
    }


def test_each_answered_call_is_recorded_with_its_request_shape():
    client = MinniClient(sleep=lambda s: None)
    client._turn_once = lambda payload: _answer(
        input_tokens=1200,
        cache_read_input_tokens=900,
        cache_write_input_tokens=200,
        output_tokens=30,
    )
    tools = [{"type": "function", "function": {"name": "read_file"}}]
    client.turn([{"role": "user", "content": "hi"}], tools=tools, provider="claude")
    client.turn([{"role": "user", "content": "again"}])
    assert len(client.calls) == 2
    assert client.calls[0] == {
        "provider": "claude",
        "model": "claude-sonnet-5-5",
        "input_tokens": 1200,
        "cache_read_input_tokens": 900,
        "cache_write_input_tokens": 200,
        "output_tokens": 30,
        "tools": 1,
        "messages": 1,
    }
    assert client.calls[1]["tools"] == 0


def test_a_streamed_call_is_recorded_once():
    client = MinniClient(sleep=lambda s: None)
    client._stream_once = lambda payload: iter(
        [("text", "o"), ("text", "k"), ("done", _answer(input_tokens=10, output_tokens=2))]
    )
    events = list(client.turn_stream([{"role": "user", "content": "hi"}]))
    assert events[-1][0] == "done"
    assert [c["input_tokens"] for c in client.calls] == [10]


def test_the_log_is_saved_with_the_session_and_only_when_there_is_one(tmp_path):
    cfg = SimpleNamespace(root=str(tmp_path), provider="claude", model="claude-sonnet-5-5")
    record = call_record(_answer(input_tokens=10, output_tokens=1), {"tools": [], "messages": []})
    path = sessions.save(
        "20261026-120000-abcd1234", cfg, [], {"input_tokens": 10}, tmp_path, [record]
    )
    assert json.loads(path.read_text(encoding="utf-8"))["calls"] == [record]
    bare = sessions.save("20261026-120001-abcd1234", cfg, [], {"input_tokens": 0}, tmp_path)
    assert "calls" not in json.loads(bare.read_text(encoding="utf-8"))


def test_the_report_lists_every_call_and_prices_cache_writes():
    calls = [
        {
            "model": "m",
            "input_tokens": 1_000_000,
            "cache_read_input_tokens": 0,
            "cache_write_input_tokens": 1_000_000,
            "output_tokens": 0,
            "tools": 12,
        },
        {
            "model": "m",
            "input_tokens": 1_000_000,
            "cache_read_input_tokens": 1_000_000,
            "cache_write_input_tokens": 0,
            "output_tokens": 1_000_000,
            "tools": 12,
        },
    ]
    data = {"id": "x", "turns": 1, "usage": {}, "messages": [], "calls": calls}
    report = session_cost.analyze(data)
    p = session_cost.HAIKU_PRICES
    assert report["cost_usd_haiku"] == round(p["cache_write"] + p["cache_read"] + p["output"], 6)
    text = session_cost.render(report)
    assert "Model calls (2):" in text and "| 1 | m | 1,000,000 | 0 | 1,000,000 | 0 | 12 |" in text
    assert "priced call by call" in text
