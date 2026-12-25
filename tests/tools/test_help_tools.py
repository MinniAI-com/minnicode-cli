"""minnicode_help and minnicode_state (src/minni_code/tools/help_tools.py), and the "Read my errors"
permission: read only,
no approval, the terminal refuses "fleet", "setup" never shows a key, what is read from records
is redacted and fenced, the permission is asked once a session and kept in Settings."""

import io
import json
import os
import time

import pytest
from rich.console import Console

from minni_code import safety
from minni_code.cli.input import set_active_reader
from minni_code.core import config as config_module
from minni_code.core import eventlog, toolresult
from minni_code.core.config import Config, user_home_dir
from minni_code.engine import agent as agent_mod
from minni_code.engine import session_life
from minni_code.llm import textcalls
from minni_code.memory import loader
from minni_code.safety import AutoApprove
from minni_code.safety import child_rules as rules
from minni_code.safety.redact import redact
from minni_code.tools import EXECUTORS, help_tools
from tests.cases import each_case

NVIDIA = "nvapi-" + "Q" * 40
OPENROUTER = "sk-or-v1-" + "a1b2c3d4" * 6


def _console():
    return Console(file=io.StringIO(), force_terminal=False, width=200)


def _said(console) -> str:
    return " ".join(console.file.getvalue().split())


def _cfg(root, **kw) -> Config:
    base = dict(provider="nvidia", model="nvidia/nemotron-3-ultra", root=str(root))
    base.update(kw)
    return Config(**base)


@pytest.fixture(autouse=True)
def _clean_state():
    set_active_reader(None)
    yield
    set_active_reader(None)


@pytest.fixture
def asked(monkeypatch):
    """Answers the "Read my errors" question with what the test sets, and counts the asks."""
    calls = {"n": 0, "answer": "no"}

    def fake(console):
        calls["n"] += 1
        return calls["answer"]

    monkeypatch.setattr(help_tools, "_ask", fake)
    return calls


def _config() -> dict:
    path = config_module.USER_CONFIG_PATH
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def _state(console, cfg, auto, what):
    return help_tools.minnicode_state(console, cfg, auto, {"what": what})


# --- minnicode_help ---------------------------------------------------------------------


def test_help_runs_unasked_and_delivers_minnicode_md(tmp_path):
    console, loaded = _console(), set()
    result = agent_mod._execute_tool(
        console,
        _cfg(tmp_path),
        AutoApprove(),
        "minnicode_help",
        {"query": "how do I change my API key"},
        None,
        loaded,
    )
    assert "To change a key later" in result
    assert "=== MINNICODE MEMORY: minnicode.md ===" in result
    assert "Declined" not in _said(console) and "Help(how do I change my API key)" in _said(console)


def test_help_with_no_words_says_how_to_ask(tmp_path):
    assert "Ask with a few words" in help_tools.minnicode_help(str(tmp_path), "  ")


# --- minnicode_state: setup -------------------------------------------------------------


def test_setup_never_shows_a_key(tmp_path):
    cfg = _cfg(tmp_path, nvidia_api_key=NVIDIA, openrouter_api_key=OPENROUTER)
    text = _state(_console(), cfg, AutoApprove(), "setup")
    assert NVIDIA not in text and OPENROUTER not in text and "nvapi" not in text
    assert "NVIDIA key set up: yes" in text and "OpenRouter key set up: yes" in text
    assert "provider nvidia, model nvidia/nemotron-3-ultra" in text
    assert "signed in to a MinniCode account: no" in text
    assert "in the terminal" in text and "Read my errors: off" in text
    assert redact(text) == text


def test_setup_needs_no_permission(tmp_path, asked):
    _state(_console(), _cfg(tmp_path), AutoApprove(), "setup")
    assert asked["n"] == 0 and not safety.reads_outside("minnicode_state", {"what": "setup"})


def test_an_unknown_what_is_refused(tmp_path):
    assert _state(_console(), _cfg(tmp_path), AutoApprove(), "keys").startswith("Tool error")


# --- the permission ---------------------------------------------------------------------


def test_problems_asks_once_a_session_and_not_now_refuses(tmp_path, asked):
    console, cfg, auto = _console(), _cfg(tmp_path), AutoApprove()
    assert _state(console, cfg, auto, "problems") == help_tools.NOT_ALLOWED
    assert _state(console, cfg, auto, "problems") == help_tools.NOT_ALLOWED
    assert asked["n"] == 1  # never twice in one session
    assert help_tools.SETTING not in _config()
    assert "asked again in a later session" in _said(console)
    # A later session asks again.
    asked["answer"] = "yes"
    assert _state(console, _cfg(tmp_path), auto, "problems").startswith(help_tools.FENCE_START)
    assert asked["n"] == 2


def test_yes_saves_the_setting_and_it_is_not_asked_again(tmp_path, asked):
    asked["answer"] = "yes"
    console, cfg = _console(), _cfg(tmp_path)
    assert _state(console, cfg, AutoApprove(), "problems").startswith(help_tools.FENCE_START)
    assert _config()[help_tools.SETTING] is True
    assert "saved: MinniCode's helper reads your errors" in _said(console)
    _state(console, _cfg(tmp_path), AutoApprove(), "problems")  # another session
    assert asked["n"] == 1


def _case_test_a_run_nobody_watches_reads_nothing_and_does_not_ask(tmp_path, asked, flag):
    # `minnicode -p --json` sets non_interactive; a plain `minnicode -p` only one_shot.
    auto = AutoApprove()
    setattr(auto, flag, True)
    cfg = _cfg(tmp_path)
    assert _state(_console(), cfg, auto, "problems") == help_tools.NOT_ALLOWED
    assert asked["n"] == 0 and not getattr(cfg, "_helper_asked", False)
    assert not help_tools.take_feedback(_console(), cfg, auto, "feedback: x")
    assert asked["n"] == 0


def test_a_run_nobody_watches_reads_nothing_and_does_not_ask(tmp_path, asked):
    each_case(
        _case_test_a_run_nobody_watches_reads_nothing_and_does_not_ask,
        "flag",
        ["non_interactive", "one_shot"],
        tmp_path=tmp_path,
        asked=asked,
        autouse=("_clean_state",),
    )


class _Menu:
    """The terminal's arrow-key menu, answered by the test."""

    def __init__(self, pick):
        self.pick, self.calls = pick, []

    def can_choose(self):
        return True

    def choose(self, options, default=None, letters=None, header=None, guard=False):
        self.calls.append((options, default, header, guard))
        return self.pick


def test_the_terminal_asks_in_its_menu_with_yes_and_not_now(tmp_path):
    menu = _Menu("no")
    set_active_reader(menu)
    assert not help_tools.may_read_errors(_console(), _cfg(tmp_path), AutoApprove())
    options, default, header, guard = menu.calls[0]
    assert options == [("yes", "Yes"), ("no", "Not now")]
    assert default == "no" and guard is True
    assert help_tools.ASK in header


def test_the_settings_row_turns_it_on_and_off(tmp_path):
    from types import SimpleNamespace

    from minni_code.cli import settings

    state = SimpleNamespace(console=_console(), cfg=_cfg(tmp_path), save_sessions=True)
    assert dict(settings.menu_rows(state))["helper_reads_errors"].endswith("off")
    settings._set_helper_errors(state, lambda *a: True, lambda *a: None)
    assert help_tools.errors_allowed() and _config()[help_tools.SETTING] is True
    assert dict(settings.menu_rows(state))["helper_reads_errors"].endswith("on")
    settings._set_helper_errors(state, lambda *a: False, lambda *a: None)
    assert not help_tools.errors_allowed()
    assert settings.ROW_SCOPE["helper_reads_errors"] == "shared"
    assert "helper_reads_errors" in config_module.USER_ONLY_KEYS


# --- minnicode_state: problems ----------------------------------------------------------


def test_problems_matches_the_runbook_and_redacts(tmp_path):
    help_tools.set_errors_allowed(True)
    eventlog.record("error", "Cannot reach your local model server at 127.0.0.1:11434")
    eventlog.record("error", f"something new broke near {NVIDIA}")
    text = _state(_console(), _cfg(tmp_path), AutoApprove(), "problems")
    assert text.startswith(help_tools.FENCE_START) and text.endswith(help_tools.FENCE_END)
    assert "Cannot reach your local model server" in text
    assert "Fix:" in text and "Errors the runbook does not know" in text
    assert NVIDIA not in text and "Q" * 20 not in text
    assert len(text) <= help_tools.CAP_CHARS
    assert redact(text) == text


def test_a_setup_failures_output_never_reaches_the_model(tmp_path):
    help_tools.set_errors_allowed(True)
    eventlog.record(
        "error", "The fleet did not start: setup failed. Its output ends:\nSETUP-OUTPUT-HERE"
    )
    text = help_tools.problems_text()
    assert "SETUP-OUTPUT-HERE" not in text and "setup's output left out" in text


# --- minnicode_state: fleet -------------------------------------------------------------


NO_FLEET = "Tool error: what must be one of setup, problems, reports."


def test_the_terminal_has_no_fleet_to_show(tmp_path, asked):
    text = _state(_console(), _cfg(tmp_path), AutoApprove(), "fleet")
    assert text == NO_FLEET
    assert asked["n"] == 0


@pytest.fixture
def profile(tmp_path, monkeypatch):
    """A profile folder that names its user, holding MinniCode's home."""
    folder = tmp_path / "Users" / "alice-private"
    home = folder / ".minni_code"
    (home / "desktop" / "logs").mkdir(parents=True)
    monkeypatch.setenv("USERPROFILE", str(folder))
    monkeypatch.setenv("HOME", str(folder))
    monkeypatch.setenv("MINNI_CODE_HOME", str(home))
    return folder


def test_the_users_name_never_reaches_problems(profile):
    home = profile / ".minni_code"
    (home / "config.json").write_text("{not json", encoding="utf-8")
    now = time.time()
    stamp = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now))
    (home / "desktop" / "logs" / "main.log").write_text(
        f"{stamp} ERROR could not open {profile}{os.sep}proj{os.sep}a.txt\n", encoding="utf-8"
    )
    text = help_tools.fenced(help_tools.problems_text(now))
    assert "Your settings file cannot be read" in text and "could not open" in text
    assert f"~{os.sep}.minni_code{os.sep}config.json is not valid JSON" in text
    assert "alice-private" not in text


def test_a_long_fleet_record_is_capped_on_a_line(tmp_path):
    body = "\n".join(f"line {n} " + "x" * 80 for n in range(200))
    text = help_tools.fenced(body)
    assert len(text) <= help_tools.CAP_CHARS and "cut here" in text
    assert text.endswith(help_tools.FENCE_END)


# --- reading outside, children, providers -----------------------------------------------


def _run_state(tmp_path, auto, what):
    return agent_mod._execute_tool(
        _console(), _cfg(tmp_path), auto, "minnicode_state", {"what": what}, None, set()
    )


def test_problems_and_fleet_count_as_reading_outside(tmp_path, asked):
    assert safety.reads_outside("minnicode_state", {"what": "problems"})
    assert safety.reads_outside("minnicode_state", {"what": "fleet"})
    assert not safety.reads_outside("minnicode_help", {"query": "x"})
    help_tools.set_errors_allowed(True)
    auto = AutoApprove()
    _run_state(tmp_path, auto, "problems")
    assert auto.read_outside is True
    call = {"function": {"name": "minnicode_state", "arguments": '{"what": "fleet"}'}}
    assert session_life.read_outside([{"role": "assistant", "tool_calls": [call]}])
    setup = {"function": {"name": "minnicode_state", "arguments": '{"what": "setup"}'}}
    assert not session_life.read_outside([{"role": "assistant", "tool_calls": [setup]}])


def test_a_refused_read_does_not_count_as_reading_outside(tmp_path, asked):
    # Not now, and "fleet" in the terminal: nothing was read, so saves stay silent.
    auto = AutoApprove()
    assert _run_state(tmp_path, auto, "problems") == help_tools.NOT_ALLOWED
    assert _run_state(tmp_path, auto, "fleet") == NO_FLEET
    assert auto.read_outside is False and safety.silent_save(auto, {"scope": "user"})


def _resumed(what, result):
    call = {
        "id": "c1",
        "function": {"name": "minnicode_state", "arguments": json.dumps({"what": what})},
    }
    messages = [{"role": "assistant", "content": "", "tool_calls": [call]}]
    if result is not None:
        messages.append(toolresult.message("c1", toolresult.own_words(result)))
    return session_life.read_outside(messages)


def test_a_resumed_session_counts_only_a_real_read(tmp_path, asked):
    assert not _resumed("problems", help_tools.NOT_ALLOWED)
    assert not _resumed("fleet", NO_FLEET)
    help_tools.set_errors_allowed(True)
    assert _resumed("problems", _run_state(tmp_path, AutoApprove(), "problems"))
    assert _resumed("fleet", None)  # a call whose result is missing counts, to be safe
    fetch = {"id": "w", "function": {"name": "fetch_url", "arguments": "{}"}}
    refused = {"role": "tool", "tool_call_id": "w", "content": "Tool error: blocked"}
    assert session_life.read_outside([{"role": "assistant", "tool_calls": [fetch]}, refused])


def test_the_state_tool_runs_through_the_loop_without_an_approval(tmp_path):
    console, loaded = _console(), set()
    result = agent_mod._execute_tool(
        console, _cfg(tmp_path), AutoApprove(), "minnicode_state", {"what": "setup"}, None, loaded
    )
    assert "NVIDIA key set up: no" in result and "minnicode:minnicode.md" in loaded
    assert "MinniCode state(setup)" in _said(console)


def test_fleet_children_and_helpers_do_not_get_the_help_tools():
    from minni_code.engine import subagent

    names = {"minnicode_help", "minnicode_state"}
    for name in names:
        assert name in rules.REFUSED_TOOLS
        assert "MinniCode's help is for the developer" in rules.refused(name, {})
    assert not {t["function"]["name"] for t in subagent._schemas()} & names


def test_every_provider_can_call_them(tmp_path):
    # A local model's call written as text is lifted for either tool (llm/textcalls.py).
    written = '{"name": "minnicode_help", "arguments": {"query": "x"}}'
    _, calls = textcalls.lift(written, EXECUTORS)
    assert [c["function"]["name"] for c in calls] == ["minnicode_help"]
    # The claude provider sees them in load_tools' list, like every catalogued tool.
    for provider in ("claude", "nvidia", "local"):
        tools = agent_mod.session_tool_schemas(_cfg(tmp_path, provider=provider))
        listing = json.dumps(tools)
        assert "minnicode_help(query)" in listing and "minnicode_state(what=setup|" in listing


def test_the_system_prompt_is_the_same_with_or_without_the_help(tmp_path, monkeypatch):
    cfg = _cfg(tmp_path)
    with_help = loader.load_system_prompt(cfg)
    without = tuple(d for d in loader.ON_DEMAND if d.file != "minnicode.md")
    monkeypatch.setattr(loader, "ON_DEMAND", without)
    assert loader.load_system_prompt(cfg) == with_help
    assert loader.on_demand_text("minnicode.md").splitlines()[0] not in with_help
    # Using the tools, and saving the permission, changes nothing the prompt is built from.
    help_tools.set_errors_allowed(True)
    for name, args in (
        ("minnicode_help", {"query": "fleet"}),
        ("minnicode_state", {"what": "setup"}),
        ("minnicode_state", {"what": "problems"}),
    ):
        agent_mod._execute_tool(_console(), cfg, AutoApprove(), name, args, None, set())
    assert loader.load_system_prompt(cfg) == with_help


# --- feedback ---------------------------------------------------------------------------


def test_feedback_is_kept_only_with_read_my_errors(tmp_path, asked):
    console, cfg = _console(), _cfg(tmp_path)
    assert help_tools.is_feedback("Feedback: the retry button is hard to find")
    assert not help_tools.is_feedback("feedback:  ") and not help_tools.is_feedback("my feedback")
    assert not help_tools.take_feedback(console, cfg, AutoApprove(), "feedback: first")
    path = user_home_dir() / help_tools.FEEDBACK_FILE
    assert not path.exists() and "feedback not kept" in _said(console)
    help_tools.set_errors_allowed(True)
    assert help_tools.take_feedback(console, cfg, AutoApprove(), f"feedback: hard {NVIDIA}")
    entry = json.loads(path.read_text(encoding="utf-8").splitlines()[-1])
    assert entry["text"].startswith("hard ") and NVIDIA not in entry["text"]
    assert "nothing was sent" in _said(console)


def test_feedback_is_capped_in_length_and_in_lines(tmp_path, monkeypatch):
    monkeypatch.setattr(help_tools, "FEEDBACK_KEEP", 3)
    for n in range(5):
        help_tools.save_feedback(f"note {n} " + "y" * 5000)
    lines = (user_home_dir() / help_tools.FEEDBACK_FILE).read_text(encoding="utf-8").splitlines()
    assert len(lines) == 3 and json.loads(lines[-1])["text"].startswith("note 4")
    assert all(len(json.loads(x)["text"]) <= help_tools.FEEDBACK_CHARS for x in lines)


def test_a_feedback_message_still_reaches_the_model(tmp_path, monkeypatch):
    from minni_code.cli.commands import SessionState
    from minni_code.engine.history import FileHistory

    help_tools.set_errors_allowed(True)
    seen = []

    def fake_turn(console, cfg, client, auto, messages, usage, text, *rest, **kw):
        seen.append(text)
        return True

    monkeypatch.setattr(session_life, "run_turn", fake_turn)
    monkeypatch.setattr(session_life, "_save_session", lambda *a, **k: None)
    monkeypatch.setattr(session_life, "_maybe_compact", lambda *a, **k: None)
    monkeypatch.setattr(session_life, "_can_watch_keys", lambda *a: False)
    state = SessionState(
        console=_console(),
        cfg=_cfg(tmp_path),
        client=None,
        auto=AutoApprove(),
        messages=[{"role": "system", "content": "s"}],
        session_usage={"input_tokens": 0, "output_tokens": 0},
    )
    state.history = FileHistory()
    assert session_life.handle_input(state, "feedback: the plan view is slow") == "turn"
    assert seen == ["feedback: the plan view is slow"]
    assert (user_home_dir() / help_tools.FEEDBACK_FILE).exists()


# --- the reports this computer sent ---------------------------------------------------------


def _sent_copy(report_id: str, **report) -> None:
    from minni_code.support import reports

    folder = reports.copies_dir()
    folder.mkdir(parents=True, exist_ok=True)
    body = {
        "schema": 1,
        "report_id": report_id,
        "version": "0.18.2",
        "os": "windows",
        "os_release": "11",
        "front_end": "desktop",
        "errors": [{"kind": "error", "count": 3}],
        "crash_types": ["ReadTimeout"],
        "runbook": [{"id": "provider-timeout", "count": 2}],
        "unmatched": 1,
        "error_lines": [
            {"kind": "error", "text": "NVIDIA did not answer", "count": 2, "runbook": None}
        ],
        "crash": [],
        "feedback": "",
        "ai_ok": False,
        **report,
    }
    copy = {
        "report_id": report_id,
        "sent_at": "2026-11-28T10:00:00Z",
        "delete_after": "2027-02-26T10:00:00+00:00",
        "sent_as": "person@example.com",
        "report": body,
    }
    (folder / f"{report_id}.json").write_text(json.dumps(copy), encoding="utf-8")


def test_reports_reads_the_sent_copies_never_feedback_or_account(tmp_path, asked, monkeypatch):
    from minni_code.support import reports

    def no_request(*a, **k):
        raise AssertionError("reading sent reports made a request")

    monkeypatch.setattr(reports, "_client", no_request)
    rid = "3f0c9a52-6b1e-4c2a-9d7e-0f6a1b2c3d4e"
    _sent_copy(rid, feedback="call me on 555 0100, my token is in the notes", ai_ok=True)
    console, cfg, auto = _console(), _cfg(tmp_path), AutoApprove()
    assert _state(console, cfg, auto, "reports") == help_tools.NOT_ALLOWED  # asks first
    assert asked["n"] == 1
    help_tools.set_errors_allowed(True)
    out = _state(console, _cfg(tmp_path), auto, "reports")
    assert out.startswith(help_tools.FENCE_START) and out.endswith(help_tools.FENCE_END)
    for shown in (rid, "0.18.2", "desktop", "error 3", "ReadTimeout", "provider-timeout"):
        assert shown in out, shown
    assert "NVIDIA did not answer" in out and "AI reading allowed: yes" in out
    assert "feedback, which is not shown here" in out
    for hidden in ("555 0100", "token is in the notes", "person@example.com"):
        assert hidden not in out, hidden
    assert safety.reads_outside("minnicode_state", {"what": "reports"})


def test_reports_with_no_copies_says_so(tmp_path):
    help_tools.set_errors_allowed(True)
    out = _state(_console(), _cfg(tmp_path), AutoApprove(), "reports")
    assert "None: this computer has no copies of sent reports." in out
