"""minnicode_propose and the "Fix things for me" permission (src/minni_code/tools/fix_tools.py): the
helper proposes, only the user's click applies. The permission is asked once a session; a run nobody
watches proposes nothing; the tool refuses every kind and settings row off its allowlist; nothing is
applied without Apply (the terminal's y, the app's message), and Apply meets the same engine checks
as the user's own button; the outcome reaches the model with the next message."""

import pytest

from minni_code.cli import settings
from minni_code.cli.input import set_active_reader
from minni_code.core import config as config_module
from minni_code.engine import agent as agent_mod
from minni_code.safety import AutoApprove
from minni_code.safety import child_rules as rules
from minni_code.tools import EXECUTORS, fix_tools
from tests.cases import each_case
from tests.tools.test_help_tools import _cfg, _config, _console, _said

COMPACT = {"kind": "setting", "change": {"row": "compact", "value": "100000"}, "why": "Long runs."}


@pytest.fixture(autouse=True)
def _clean_state(monkeypatch):
    # settings.py binds the path at import; conftest redirects only config's.
    monkeypatch.setattr(settings, "USER_CONFIG_PATH", config_module.USER_CONFIG_PATH)
    set_active_reader(None)
    fix_tools.reset()
    yield
    set_active_reader(None)
    fix_tools.reset()


@pytest.fixture
def asked(monkeypatch):
    """Answers the "Fix things for me" question with what the test sets, and counts the asks."""
    calls = {"n": 0, "answer": "no"}

    def fake(console):
        calls["n"] += 1
        return calls["answer"]

    monkeypatch.setattr(fix_tools, "_ask", fake)
    return calls


class _Menu:
    """The terminal's arrow-key menu, answered by the test with one pick per question."""

    def __init__(self, *picks):
        self.picks, self.calls = list(picks), []

    def can_choose(self):
        return True

    def choose(self, options, default=None, letters=None, header=None, guard=False):
        self.calls.append((options, default, header, guard))
        return self.picks.pop(0)


def _propose(console, cfg, args, auto=None):
    return fix_tools.minnicode_propose(console, cfg, auto or AutoApprove(), args)


# --- the permission ---------------------------------------------------------------------


def _case_test_a_run_nobody_watches_never_asks_and_proposes_nothing(tmp_path, asked, flag):
    fix_tools.set_fixes_allowed(True)  # even with the permission on: nobody could apply it
    auto = AutoApprove()
    setattr(auto, flag, True)
    console = _console()
    assert _propose(console, _cfg(tmp_path), COMPACT, auto) == fix_tools.NOT_ALLOWED
    assert asked["n"] == 0 and "proposes" not in _said(console)


def test_a_run_nobody_watches_never_asks_and_proposes_nothing(tmp_path, asked):
    each_case(
        _case_test_a_run_nobody_watches_never_asks_and_proposes_nothing,
        "flag",
        ["non_interactive", "one_shot"],
        tmp_path=tmp_path,
        asked=asked,
        autouse=("_clean_state",),
    )


def test_an_invalid_proposal_is_refused_before_anything_is_asked(tmp_path, asked):
    text = _propose(_console(), _cfg(tmp_path), {**COMPACT, "change": {"row": "compact"}})
    assert text.startswith("Tool error") and asked["n"] == 0


def test_the_terminal_asks_in_its_guarded_menu_with_yes_and_not_now(tmp_path):
    menu = _Menu("no")
    set_active_reader(menu)
    assert not fix_tools.may_propose(_console(), _cfg(tmp_path), AutoApprove())
    options, default, header, guard = menu.calls[0]
    assert options == [("yes", "Yes"), ("no", "Not now")]
    assert default == "no" and guard is True and fix_tools.ASK in header


def test_the_settings_row_turns_it_on_and_off(tmp_path):
    from types import SimpleNamespace

    state = SimpleNamespace(console=_console(), cfg=_cfg(tmp_path), save_sessions=True)
    assert dict(settings.menu_rows(state))["helper_fixes"].endswith("off")
    settings._set_helper_fixes(state, lambda *a: True, lambda *a: None)
    assert fix_tools.fixes_allowed() and dict(settings.menu_rows(state))["helper_fixes"].endswith(
        "on"
    )
    settings._set_helper_fixes(state, lambda *a: False, lambda *a: None)
    assert not fix_tools.fixes_allowed()
    assert settings.ROW_SCOPE["helper_fixes"] == "shared"
    assert "helper_fixes" in config_module.USER_ONLY_KEYS


# --- what may be proposed -----------------------------------------------------------------


def _case_test_every_row_off_the_allowlist_is_refused(tmp_path, asked, row):
    fix_tools.set_fixes_allowed(True)
    text = _propose(_console(), _cfg(tmp_path), {**COMPACT, "change": {"row": row, "value": "1"}})
    assert text.startswith("Tool error: the helper cannot propose a change to")
    assert "keys, sign-in" in text.lower() and asked["n"] == 0


def test_every_row_off_the_allowlist_is_refused(tmp_path, asked):
    each_case(
        _case_test_every_row_off_the_allowlist_is_refused,
        "row",
        [
            "nvidia_key",
            "openrouter_key",
            "claude",
            "local",
            "save_sessions",
            "test_command",
            "allowed",
            "auto_mode",
            "auto_mode_guard",
            "pipeline_claude",
            "memory_sources",
            "memory_upkeep",
            "memory_delivery",
            "helper_reads_errors",
            "helper_fixes",
            "helper_sends_reports",
            "reports",
            "account",
            "",
        ],
        tmp_path=tmp_path,
        asked=asked,
        autouse=("_clean_state",),
    )


def _case_test_an_unknown_kind_is_refused(tmp_path, kind):
    text = _propose(_console(), _cfg(tmp_path), {**COMPACT, "kind": kind})
    assert text.startswith("Tool error: kind must be one of") and "proposes nothing else" in text


def test_an_unknown_kind_is_refused(tmp_path):
    each_case(
        _case_test_an_unknown_kind_is_refused,
        "kind",
        ["delete", "shell", "SETTINGS_SET", "fleet_resume", ""],
        tmp_path=tmp_path,
        autouse=("_clean_state",),
    )


def test_a_proposal_carrying_a_secret_or_too_much_or_no_why_is_refused(tmp_path):
    cfg = _cfg(tmp_path)
    key = "nvapi-" + "Q" * 40
    secret = {**COMPACT, "change": {"row": "model", "value": key}}
    assert _propose(_console(), cfg, secret) == fix_tools.SECRET
    big = {**COMPACT, "change": {"row": "model", "value": "x" * (fix_tools.MAX_CHANGE + 1)}}
    assert "at most" in _propose(_console(), cfg, big)
    assert _propose(_console(), cfg, {**COMPACT, "why": "  "}) == fix_tools.NEEDS_WHY


def test_the_tool_is_never_an_approval_and_a_fleet_child_never_gets_it():
    from minni_code.tools.schemas import DANGER_CLASS

    assert DANGER_CLASS["minnicode_propose"] == "safe"
    assert "minnicode_propose" in rules.HELP_TOOLS and "minnicode_propose" in rules.REFUSED_TOOLS
    assert EXECUTORS["minnicode_propose"]("/x").endswith("not available here")


# --- the terminal: a card and a typed y ---------------------------------------------------


def _case_test_the_terminal_applies_only_on_y_whatever_the_approval_mode(tmp_path, mode):
    fix_tools.set_fixes_allowed(True)
    auto = AutoApprove()
    if mode != "plain":
        setattr(auto, mode, True)  # no approval mode answers the card
    menu = _Menu("no")
    set_active_reader(menu)
    console, cfg = _console(), _cfg(tmp_path)
    text = _propose(console, cfg, COMPACT, auto)
    assert text.startswith("The user did not apply it") and cfg.compact_at_tokens == 600_000
    assert "compact_at_tokens" not in _config()
    options, default, _, guard = menu.calls[0]
    assert options == [("yes", "Apply"), ("no", "Dismiss")] and default == "no" and guard
    said = _said(console)
    assert "MinniCode's helper proposes: Set Compact at to 100,000 tokens" in said
    assert "New: 100,000 tokens" in said and "Why: Long runs." in said


def test_the_terminal_applies_only_on_y_whatever_the_approval_mode(tmp_path):
    each_case(
        _case_test_the_terminal_applies_only_on_y_whatever_the_approval_mode,
        "mode",
        ["plain", "auto_mode", "full_auto", "files"],
        tmp_path=tmp_path,
        autouse=("_clean_state",),
    )


def test_the_terminals_y_calls_the_same_function_settings_set_reaches(tmp_path, monkeypatch):
    fix_tools.set_fixes_allowed(True)
    calls = []
    real = fix_tools.apply_setting
    monkeypatch.setattr(
        fix_tools,
        "apply_setting",
        lambda state, row, value: calls.append(row) or real(state, row, value),
    )
    set_active_reader(_Menu("yes"))
    cfg = _cfg(tmp_path)
    text = _propose(_console(), cfg, COMPACT)
    assert text == "The user applied it: Compact at is now 100,000 tokens."
    assert calls == ["compact"] and cfg.compact_at_tokens == 100_000
    assert _config()["compact_at_tokens"] == 100_000 and cfg._helper_env_stale is True


def test_the_terminal_without_a_menu_takes_a_typed_y(tmp_path, monkeypatch):
    from minni_code import safety

    fix_tools.set_fixes_allowed(True)
    answers = iter(["y"])
    monkeypatch.setattr(safety, "ask", lambda console, prompt: next(answers))
    cfg = _cfg(tmp_path)
    assert _propose(_console(), cfg, {**COMPACT, "change": {"row": "reminder", "value": "6"}})
    assert cfg.reminder_every == 6 and _config()["reminder_every"] == 6


def test_a_settings_change_refreshes_the_environment_after_the_turn(tmp_path, monkeypatch):
    from minni_code.cli import commands
    from minni_code.cli.commands import SessionState
    from minni_code.engine.history import FileHistory

    cfg = _cfg(tmp_path)
    refreshed = []
    monkeypatch.setattr(commands, "_refresh_environment", lambda state: refreshed.append(1))
    monkeypatch.setattr(
        agent_mod, "run_turn", lambda *a, **k: setattr(cfg, "_helper_env_stale", True)
    )
    monkeypatch.setattr(agent_mod, "_save_session", lambda *a, **k: None)
    monkeypatch.setattr(agent_mod, "_maybe_compact", lambda *a, **k: None)
    monkeypatch.setattr(agent_mod, "_can_watch_keys", lambda *a: False)
    state = SessionState(
        console=_console(),
        cfg=cfg,
        client=None,
        auto=AutoApprove(),
        messages=[{"role": "system", "content": "s"}],
        session_usage={"input_tokens": 0, "output_tokens": 0},
    )
    state.history = FileHistory()
    assert agent_mod.handle_input(state, "make the runs longer") == "turn"
    assert refreshed == [1] and cfg._helper_env_stale is False


def _case_test_a_settings_value_meets_its_rows_check(tmp_path, row, value, check):
    text = _propose(_console(), _cfg(tmp_path), {**COMPACT, "change": {"row": row, "value": value}})
    assert text.startswith("Tool error") and check in text


def test_a_settings_value_meets_its_rows_check(tmp_path):
    each_case(
        _case_test_a_settings_value_meets_its_rows_check,
        "row, value, check",
        [
            ("compact", "1,000", "a number from 5,000"),
            ("compact", "lots", "whole number"),
            ("reminder", "-1", "whole number"),
            ("start", "openrouter", "not set up here"),
        ],
        tmp_path=tmp_path,
        autouse=("_clean_state",),
    )


def test_a_model_is_picked_only_from_the_providers_list(tmp_path):
    from types import SimpleNamespace

    class Client:
        def list_models(self):
            return {"providers": {"nvidia": {"models": ["a/one", "b/two"], "default_model": "a"}}}

    cfg = _cfg(tmp_path)
    state = SimpleNamespace(cfg=cfg, console=_console(), client=Client())
    assert fix_tools.apply_setting(state, "model", "b/two") == (True, "Model is now b/two.")
    ok, said = fix_tools.apply_setting(state, "model", "c/three")
    assert not ok and "not one of the choices" in said and cfg.model == "b/two"
    ok, said = fix_tools.apply_setting(state, "auto_mode", "on")
    assert not ok and "cannot propose" in said


# --- an app: the card, Apply, the outcome --------------------------------------------------


def test_a_cards_summary_and_lines_are_plain_text():
    hidden = "".join(chr(cp) for cp in (0x200B, 0x200F, 0x2028, 0x2029, 0x202E, 0x2066, 0x1B))
    proposal = fix_tools.Proposal(
        id="p1",
        change={"kind": "settings_set", "row": "model", "value": "m"},
        summary=f"Set Model to a{hidden}b",
        details=[f"New: a{hidden}b", "  Hint for the planner: keep\nthe line"],
    )
    fix_tools._clean_card(proposal)
    assert proposal.summary == "Set Model to ab"
    assert proposal.details == ["New: ab", "  Hint for the planner: keep\nthe line"]


# --- fleets: the same engine checks as the Fleet tab's own buttons --------------------------


# --- playbooks: a new one only -----------------------------------------------------------


# --- served: Desktop's engine and VS Code's ------------------------------------------------
