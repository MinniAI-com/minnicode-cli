"""`minnicode diagnose`: the runbook's fixes for what went wrong on this computer, and the
index it matches against (rendered from docs/SUPPORT.md and Desktop's runbook). Nothing
here touches the network."""

import importlib.util
import json
import socket
import sys
import time
from pathlib import Path

import pytest

from minni_code.core import eventlog
from minni_code.support import diagnose, report
from tests.cases import each_case

ENTRIES = diagnose.ENTRIES  # the terminal's runbook


ROOT = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location(
    "render_support", ROOT / "scripts" / "render" / "render_support.py"
)
render = importlib.util.module_from_spec(_spec)
sys.modules["render_support"] = render
_spec.loader.exec_module(render)

NOW = time.mktime((2026, 10, 19, 12, 0, 0, 0, 0, -1))


def _at(days_ago: float) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(NOW - days_ago * 86400))


def _error(message, days_ago=1):
    return {"at": _at(days_ago), "v": "0.10.0", "kind": "error", "message": message}


def _build(
    tmp_path,
    events,
    config=None,
    env=None,
    which=lambda name: None,
    port_open=lambda p: True,
    days=7,
):
    home = tmp_path / "home"
    (home / "logs").mkdir(parents=True, exist_ok=True)
    if config is not None:
        (home / "config.json").write_text(
            config if isinstance(config, str) else json.dumps(config), encoding="utf-8"
        )
    env = {"MINNI_OPENROUTER_API_KEY": "set"} if env is None else env
    return diagnose.build(
        home, days=days, now=NOW, env=env, events=events, which=which, port_open=port_open
    )


# --- the index ---


def test_the_shipped_index_is_a_fresh_render_of_the_runbook():
    rendered = render.render()
    assert "support_index.py" in rendered  # Desktop's too, where its package is
    for name, text in rendered.items():
        shipped = render.target_of(name).read_text(encoding="utf-8")
        assert shipped == text, "run: python scripts/render/render_support.py"


def test_the_index_covers_the_runbook_and_every_pattern_compiles():
    assert len(ENTRIES) >= 80
    for entry in ENTRIES:
        assert entry["patterns"] and entry["section"]
        for pattern in entry["patterns"]:
            diagnose.re.compile(pattern)


def test_no_indexed_fix_speaks_of_the_customer():
    for entry in ENTRIES:
        assert "customer" not in (entry["cause"] + entry["fix"]).lower(), entry["heading"]


def test_placeholders_become_wildcards():
    pattern = render.pattern_for("Cannot reach your local model server at 127.0.0.1:PORT")
    assert diagnose.re.search(pattern, "Cannot reach your local model server at 127.0.0.1:1234")
    pattern = render.pattern_for("MCP server …: command not found: …")
    assert diagnose.re.search(pattern, "MCP server github: command not found: npx")


def test_a_quoted_label_is_not_a_pattern():
    assert render.quoted_parts('"/mcp import": "is in this project\'s .mcp.json"') == [
        "is in this project's .mcp.json"
    ]


def test_a_pattern_with_too_little_text_is_dropped():
    assert render.pattern_for("…") is None
    assert render.pattern_for("five hour") is None


def test_parse_reads_cause_and_fix_across_lines():
    runbook = (
        "## 9. Things\n\n"
        '### "Something specific went wrong here"\n'
        "- **Cause:** the first line\n  and its second line.\n"
        "- **Fix:** do this.\n\n"
        "### A symptom with no quoted message\n- **Cause:** not indexed.\n"
    )
    entries = render.parse(runbook)
    assert entries == [
        {
            "section": "9. Things",
            "heading": '"Something specific went wrong here"',
            "patterns": (render.pattern_for("Something specific went wrong here"),),
            "cause": "the first line and its second line.",
            "fix": "do this.",
            "id": "something-specific-went-wrong-here",  # a stable id per entry
        }
    ]


# --- matching the event log ---


def test_a_known_error_is_matched_with_its_count_and_fix(tmp_path):
    events = [
        _error("Cannot reach your local model server at 127.0.0.1:11434", 3),
        _error("Cannot reach your local model server at 127.0.0.1:11434", 1),
    ]
    text, found = _build(tmp_path, events)
    assert found
    assert "Cannot reach your local model server" in text
    assert "(2 times, last 2026-10-18" in text
    assert "Fix: start it (`ollama serve`" in text
    assert "support runbook, section 7. Settings" in text


def test_an_unknown_error_is_listed_for_support(tmp_path):
    text, found = _build(tmp_path, [_error("Something nobody wrote down")])
    assert found
    assert "Errors the runbook does not know yet:" in text
    assert "Something nobody wrote down   (once" in text


def test_old_events_are_left_out(tmp_path):
    events = [_error("Something nobody wrote down", days_ago=10)]
    text, found = _build(tmp_path, events)
    assert not found and "No problems found in the last 7 days." in text
    text, found = _build(tmp_path, events, days=14)
    assert found


def test_an_empty_log_finds_nothing(tmp_path):
    text, found = _build(tmp_path, [])
    assert not found
    assert "No problems found" in text and "Nothing was sent anywhere" in text


def test_update_failures_read_like_the_screen_and_match(tmp_path):
    event = {
        "at": _at(1),
        "kind": "update",
        "message": "it did not start",
        "outcome": "rolled_back",
    }
    ok = {"at": _at(1), "kind": "update", "message": "", "outcome": "updated"}
    text, _ = _build(tmp_path, [event, ok])
    assert "so the update was rolled back" in text and "Fix:" in text
    assert diagnose.problem_message(ok) is None


def test_a_crash_is_matched(tmp_path):
    event = {"at": _at(1), "kind": "crash", "message": "ValueError", "report": "crash-1.txt"}
    text, found = _build(tmp_path, [event])
    assert found and "MinniCode stopped on an unexpected error" in text


def test_sessions_and_recovered_overflows_are_not_problems():
    assert diagnose.problem_message({"kind": "session", "message": "start"}) is None
    assert diagnose.problem_message({"kind": "overflow", "message": "summarized"}) is None


# --- setup checks ---


def test_a_broken_settings_file_is_reported_not_raised(tmp_path):
    text, found = _build(tmp_path, [], config="{not json")
    assert found and "Your settings file cannot be read" in text


def test_nothing_set_up_is_reported(tmp_path):
    text, _ = _build(tmp_path, [], config={}, env={})
    assert "Nothing is set up for MinniCode to run on" in text


def test_a_key_in_the_settings_counts_as_set_up(tmp_path):
    text, found = _build(tmp_path, [], config={"nvidia_api_key": "nvapi-x"}, env={})
    assert not found


@pytest.mark.usefixtures("claude_plan_on")
def test_claude_without_the_program_is_reported(tmp_path):
    text, _ = _build(tmp_path, [], config={"use_claude": True}, env={})
    assert "the `claude` program is not found" in text
    text, found = _build(tmp_path, [], config={"use_claude": True}, env={}, which=lambda n: "/x")
    assert not found


def test_a_silent_local_server_is_reported(tmp_path):
    config = {"local_model": "qwen3", "local_port": 1234}
    text, _ = _build(tmp_path, [], config=config, env={}, port_open=lambda p: False)
    assert "Nothing answers at 127.0.0.1:1234" in text
    _, found = _build(tmp_path, [], config=config, env={}, port_open=lambda p: True)
    assert not found


def test_an_mcp_server_whose_program_is_missing_is_reported(tmp_path):
    config = {
        "openrouter_api_key": "k",
        "mcp_servers": {"github": {"command": "npx"}, "web": {"url": "https://x"}},
    }
    text, _ = _build(tmp_path, [], config=config, env={})
    assert (
        "MCP server github: `npx` is not found" in text and "web" not in text.split("MCP")[-1][:5]
    )


def test_the_local_port_check_connects_only_to_localhost(monkeypatch):
    seen = []

    def fake(address, timeout):
        seen.append(address)
        raise OSError("refused")

    monkeypatch.setattr(socket, "create_connection", fake)
    assert diagnose._port_open(11434) is False
    assert seen == [("127.0.0.1", 11434)]


# --- the command and the report ---


def test_main_reads_the_real_home_and_exits_one_when_something_is_found(
    tmp_path, monkeypatch, capsys
):
    monkeypatch.setenv("MINNI_CODE_HOME", str(tmp_path))
    monkeypatch.setenv("MINNI_OPENROUTER_API_KEY", "k")
    eventlog.record("error", "Something nobody wrote down")
    assert diagnose.main([]) == 1
    assert "Something nobody wrote down" in capsys.readouterr().out


def test_the_report_starts_with_the_runbook_matches(tmp_path, monkeypatch):
    monkeypatch.setenv("MINNI_CODE_HOME", str(tmp_path))
    eventlog.record("error", "Cannot reach your local model server at 127.0.0.1:11434")
    text = report.build(tmp_path)
    head = text.split("== system")[0]
    assert "== known problems" in head and "Cannot reach your local model server" in head


def test_the_report_is_written_even_if_matching_fails(tmp_path, monkeypatch):
    monkeypatch.setenv("MINNI_CODE_HOME", str(tmp_path))

    def broken(home, days=7):
        raise RuntimeError("boom")

    monkeypatch.setattr(diagnose, "summary_for_report", broken)
    assert "could not match the runbook (RuntimeError)" in report.build(tmp_path)


def _case_test_diagnose_imports_no_network_client(module):
    source = (ROOT / "src" / "minni_code" / "support" / "diagnose.py").read_text(encoding="utf-8")
    assert f"import {module}" not in source and f"from {module}" not in source


def test_diagnose_imports_no_network_client():
    each_case(
        _case_test_diagnose_imports_no_network_client,
        "module",
        ["httpx", "urllib.request", "http.client"],
    )


def test_long_lines_wrap_under_their_text():
    text = "1. Title\n   Fix: " + "word " * 40 + "\n"
    wrapped = diagnose.wrap(text, 60).splitlines()
    assert all(len(line) <= 60 for line in wrapped)
    assert wrapped[1].startswith("   Fix: ") and wrapped[2].startswith("        word")
