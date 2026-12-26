"""The Models screen (models_screen.py): every way MinniCode reaches a model on one
screen with its status, at the first launch, from /models and as the terminal's Provider group in
/settings. Claude is offered when Claude Code is on this computer, never turned on by itself."""

import io
import json
from types import SimpleNamespace

import pytest
from rich.console import Console

from minni_code.cli import models_screen, settings
from minni_code.core.config import Config
from minni_code.llm import claudecli
from tests import fake_keys as fk

SIGNED_IN = (True, "claude.ai")
SIGNED_OUT = (False, claudecli.LOGIN_HELP)
MISSING = (False, claudecli.INSTALL_HELP)


def scripted(answers):
    calls = []
    queue = list(answers)

    def driver(title, text, *rest, **kwargs):
        calls.append({"title": title, "text": text, "rows": rest[0] if rest else None})
        return queue.pop(0) if queue else None

    driver.calls = calls
    return driver


@pytest.fixture
def user_cfg(tmp_path, monkeypatch):
    path = tmp_path / "config.json"
    monkeypatch.setattr(settings, "USER_CONFIG_PATH", path)
    return path


def saved(path):
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def console():
    return Console(file=io.StringIO(), force_terminal=False, width=100)


def cfg(**kw):
    return Config(provider="nvidia", model=None, root=".", **kw)


def labels(call):
    return dict(call["rows"])


def run(c, choose, ask=None, claude=MISSING, **kw):
    return models_screen.run(
        console(),
        c,
        choose,
        ask or scripted([]),
        validators={"nvidia": lambda k: None, "openrouter": lambda k: None},
        claude=lambda: claude,
        **kw,
    )


@pytest.mark.usefixtures("claude_plan_on")
def test_a_first_run_with_nothing_shows_every_option_and_its_status(user_cfg):
    choose = scripted([None])
    assert run(cfg(), choose, first_run=True) == {}
    rows = labels(choose.calls[0])
    assert "not set up" in rows["nvidia"] and "Add free key" in rows["nvidia"]
    assert "not set up" in rows["openrouter"] and "Add free key" in rows["openrouter"]
    assert "not installed" in rows["claude"]
    assert "Set up" in rows["local"]
    assert "start" not in rows  # nothing to start on yet
    assert rows["done"] == "Quit"
    assert "model" not in rows  # no session yet
    assert "MinniCode needs one of these" in choose.calls[0]["text"]


def test_a_pasted_key_is_saved_becomes_the_start_and_the_screen_says_so(user_cfg):
    key = fk.nvidia("1234")
    choose = scripted(["nvidia", "done"])
    c = cfg()
    got = run(c, choose, scripted([key]), first_run=True)
    assert got == {"nvidia": key}
    assert c.nvidia_api_key == key and c.start_provider == "nvidia"
    assert saved(user_cfg)["start_provider"] == "nvidia"
    back = choose.calls[-1]
    assert back["title"] == models_screen.TITLE
    assert (
        "NVIDIA key saved" in back["text"].split("\n\n")[0]
    )  # the result is in the box, not under it
    rows = labels(back)
    assert "...1234" in rows["nvidia"] and rows["done"] == "Start MinniCode"


def test_a_refused_key_says_why_inside_the_screen(user_cfg):
    def refuse(key):
        from minni_code.cli import onboarding

        raise onboarding.KeyValidationError("NVIDIA rejected that key (HTTP 401).")

    choose = scripted(["nvidia", None])
    got = models_screen.run(
        console(),
        cfg(),
        choose,
        scripted([fk.nvidia(), "", ""]),
        validators={"nvidia": refuse},
        claude=lambda: MISSING,
        first_run=True,
    )
    assert got == {}
    assert "rejected" in choose.calls[-1]["text"]


@pytest.mark.usefixtures("claude_plan_on")
def test_claude_signed_in_is_offered_and_never_turned_on_by_itself(user_cfg):
    choose = scripted(["done"])
    c = cfg()
    assert run(c, choose, claude=SIGNED_IN, first_run=True) == {}
    assert "found, signed in" in labels(choose.calls[0])["claude"]
    assert "Connect" in labels(choose.calls[0])["claude"]
    assert not c.use_claude and "use_claude" not in saved(user_cfg)


@pytest.mark.usefixtures("claude_plan_on")
def test_connecting_claude_saves_it_and_makes_it_the_start(user_cfg):
    choose = scripted(["claude", "done"])
    c = cfg()
    assert run(c, choose, claude=SIGNED_IN, first_run=True) == {"claude": "1"}
    assert c.use_claude and saved(user_cfg)["use_claude"] is True
    assert saved(user_cfg)["start_provider"] == "claude"
    assert "connected" in labels(choose.calls[-1])["claude"]


@pytest.mark.usefixtures("claude_plan_on")
def test_claude_signed_out_offers_its_own_sign_in(user_cfg):
    choose = scripted(["claude", "quit", None])
    c = cfg()
    assert run(c, choose, claude=SIGNED_OUT, first_run=True) == {}
    assert "found, signed out" in labels(choose.calls[0])["claude"]
    assert choose.calls[1]["title"] == "Sign in to Claude Code"
    assert not c.use_claude


def test_claude_not_installed_says_how_to_get_it(user_cfg):
    choose = scripted(["claude", "open", None])
    run(cfg(), choose, first_run=True)
    assert choose.calls[1]["title"] == "Claude"
    assert models_screen.CLAUDE_PAGE in choose.calls[1]["text"]
    assert models_screen.CLAUDE_PAGE in choose.calls[2]["text"]  # the link, in the next box


@pytest.mark.usefixtures("claude_plan_on")
def test_a_second_option_does_not_change_the_start_and_says_so(user_cfg):
    choose = scripted(["openrouter", "claude", "done"])
    c = cfg(nvidia_api_key=fk.nvidia())
    run(c, choose, scripted([fk.openrouter()]), claude=SIGNED_IN)
    assert c.start_provider == "nvidia"  # what sessions started on before
    assert saved(user_cfg)["start_provider"] == "nvidia"
    said = choose.calls[-1]["text"].split("\n\n")[0]
    assert "Claude subscription on" in said and "Sessions still start on NVIDIA" in said


def test_start_on_picks_what_sessions_start_on(user_cfg):
    choose = scripted(["start", "openrouter", "done"])
    c = cfg(nvidia_api_key=fk.nvidia(), openrouter_api_key=fk.openrouter())
    run(c, choose)
    assert c.start_provider == "openrouter" and saved(user_cfg)["start_provider"] == "openrouter"
    assert "Sessions start on OpenRouter" in choose.calls[-1]["text"].split("\n\n")[0]


def test_a_saved_key_can_be_replaced_or_removed(user_cfg):
    choose = scripted(["nvidia", "remove", "done"])
    c = cfg(nvidia_api_key=fk.nvidia(), start_provider="nvidia")
    run(c, choose)
    assert choose.calls[1]["title"] == "NVIDIA key"
    assert c.nvidia_api_key == "" and c.start_provider == ""
    assert "not set up" in labels(choose.calls[-1])["nvidia"]
    assert "NVIDIA key removed" in choose.calls[-1]["text"].split("\n\n")[0]


def test_a_saved_key_not_read_yet_shows_as_saved_without_reading_it(user_cfg, monkeypatch):
    from minni_code.core import keys

    monkeypatch.setattr(keys, "get", lambda name: pytest.fail("the screen read a key"))
    choose = scripted([None])
    run(cfg(nvidia_saved=True), choose)
    assert "key saved" in labels(choose.calls[0])["nvidia"]


def test_a_local_model_is_set_up_from_its_row(user_cfg):
    choose = scripted(["local", (11434, "qwen3-coder"), "done"])
    c = cfg()
    got = run(c, choose, probe=lambda port: ["qwen3-coder"] if port == 11434 else None)
    assert got == {"local": (11434, "qwen3-coder")}
    assert c.local_model == "qwen3-coder" and c.start_provider == "local"
    assert "qwen3-coder" in labels(choose.calls[-1])["local"]


def test_in_a_session_the_change_applies_to_it(user_cfg):
    client = SimpleNamespace(set_nvidia_api_key=lambda k: setattr(client, "nvidia", k))
    c = cfg(use_claude=True, start_provider="claude")
    c.provider = "claude"
    state = SimpleNamespace(cfg=c, client=client, console=console())
    key = fk.nvidia("9999")
    choose = scripted(["nvidia", "start", "nvidia", "done"])
    run(c, choose, scripted([key]), claude=SIGNED_IN, state=state)
    assert client.nvidia == key
    assert c.provider == "nvidia" and c.start_provider == "nvidia"
    assert labels(choose.calls[0])["done"] == "Done" and "model" in labels(choose.calls[0])


def test_the_first_launch_opens_the_screen(user_cfg, monkeypatch):
    from minni_code.__main__ import require_a_key

    seen = {}

    def fake(console, c, first_run=False, **kw):
        seen["first_run"] = first_run
        c.use_claude = True
        return {"claude": "1"}

    monkeypatch.setattr(models_screen, "run", fake)
    c = cfg()
    require_a_key(c, interactive=True)
    assert seen == {"first_run": True}
    assert c.provider == "claude"


def test_no_key_and_claude_signed_in_still_asks(user_cfg, monkeypatch):
    """Claude is offered on the screen, not made the default by itself."""
    from minni_code.__main__ import require_a_key

    monkeypatch.setattr(models_screen, "_claude_status", lambda: SIGNED_IN)
    asked = []
    with pytest.raises(SystemExit):
        require_a_key(cfg(), interactive=True, ask=lambda: asked.append(1) or {})
    assert asked == [1] and "use_claude" not in saved(user_cfg)


def test_settings_provider_group_is_the_screen_in_the_terminal(tmp_path, monkeypatch):
    from minni_code.cli.commands import SessionState

    monkeypatch.setattr(settings, "USER_CONFIG_PATH", tmp_path / "config.json")
    c = cfg(nvidia_api_key=fk.nvidia())
    state = SessionState(
        console(),
        c,
        SimpleNamespace(list_models=lambda: {}),
        SimpleNamespace(files=False, shell=False),
        [],
        {},
    )
    choose = scripted(["provider", "done", None])
    settings.run_settings(state, choose, scripted([]))
    first = labels(choose.calls[0])
    assert first["provider"].startswith("Models") and "1 of 4 set up" in first["provider"]
    assert choose.calls[1]["title"] == models_screen.TITLE
    assert choose.calls[2]["title"] == settings.MENU_TITLE  # Done goes back to the groups


def test_the_screen_shows_results_not_the_questions_asked_on_the_way(user_cfg, monkeypatch):
    """In the numbered boxes, the paste box's own steps opened the screen."""
    buf = io.StringIO()
    con = Console(file=buf, force_terminal=False, width=100)
    texts = []
    answers = iter(["1", "", "q"])  # NVIDIA, then Enter alone goes back, then quit

    def ask(prompt):
        return next(answers)

    settings_choose = settings.plain_choose(con)

    def choose(title, text, rows, default):
        texts.append(text)
        return settings_choose(title, text, rows, default)

    monkeypatch.setattr(settings, "_ask", lambda console, prompt: ask(prompt))
    monkeypatch.setattr(settings, "_ask_secret", lambda console, prompt: ask(prompt))
    models_screen.run(con, cfg(), choose, settings.plain_text(con), claude=lambda: MISSING)
    assert "Paste it here" not in texts[-1] and "Open https" not in texts[-1]
    assert texts[-1].startswith("No NVIDIA key yet.")


def test_the_same_refusal_twice_shows_once(user_cfg):
    """Two pastes refused for the same reason showed the line twice."""
    choose = scripted(["nvidia", None])
    models_screen.run(
        console(),
        cfg(),
        choose,
        scripted(["nvapi-short", "nvapi-short", "nvapi-short"]),
        claude=lambda: MISSING,
        first_run=True,
    )
    said = choose.calls[-1]["text"].split("\n\n")[0]
    assert said.count("That is not an NVIDIA key") == 1


def test_q_on_the_first_launch_card_after_setup_quits_keeping_the_key(user_cfg):
    """The card said "q goes back", and q started MinniCode like Enter."""
    key = fk.nvidia("1234")
    choose = scripted(["nvidia", None])  # a key, then q
    c = cfg()
    got = run(c, choose, scripted([key]), first_run=True)
    assert got == {"nvidia": key, models_screen.QUIT: True}
    assert c.nvidia_api_key == key  # what was set up stays


def test_the_first_launch_card_says_q_quits_in_both_its_states(monkeypatch):
    monkeypatch.setattr(settings, "_ask", lambda console, prompt: "q")
    monkeypatch.setattr(settings, "active_reader", lambda: object())  # no resize watcher
    for last in ("Quit", "Start MinniCode"):
        out = io.StringIO()
        choose = settings.plain_choose(Console(file=out, width=72, color_system=None))
        assert choose("Models", "text", [("nvidia", "NVIDIA"), ("done", last)], "done") is None
        assert "q quits." in out.getvalue() and "q goes back" not in out.getvalue()


def _pro_visit(monkeypatch, user_cfg, answers, signed_in=True, state=None):
    from minni_code import account
    from minni_code.llm import pro

    monkeypatch.setattr(pro, "plan", lambda: pro.ON)
    monkeypatch.setattr(account, "saved", lambda: {"email": "a@b.c"} if signed_in else None)
    asked = []
    monkeypatch.setattr(account, "ask", lambda con, *a, **k: asked.append(True) or "")
    c = cfg(nvidia_api_key="nvapi-k")
    choose = scripted(answers)
    visit = models_screen._Visit(
        console(), c, choose, None, state, None, lambda: MISSING, None, None
    )
    visit._pro()
    return c, choose, asked


def test_minni_pro_offers_its_three_models_with_flash_preselected(monkeypatch, user_cfg):
    from minni_code.llm import pro

    c, choose, _ = _pro_visit(monkeypatch, user_cfg, [pro.DEFAULT_MODEL])
    rows = choose.calls[-1]["rows"]
    assert [r[0] for r in rows][:3] == list(pro.MODEL_IDS)
    assert "for $19.99 a month." in choose.calls[-1]["text"]
    assert saved(user_cfg)["start_provider"] == "pro"
    assert c.start_provider == "pro"
    assert models_screen.option_label(c, "pro", MISSING).split()[2] == "on"


def test_minni_pro_signs_in_first_and_picks_nothing_when_backed_out(monkeypatch, user_cfg):
    c, choose, asked = _pro_visit(monkeypatch, user_cfg, ["back"], signed_in=False)
    assert asked == []  # Back: no sign-in started
    assert "start_provider" not in saved(user_cfg)
    c, choose, asked = _pro_visit(monkeypatch, user_cfg, ["sign_in"], signed_in=False)
    assert asked == [True]
    assert "start_provider" not in saved(user_cfg)  # still signed out: nothing set


def test_a_status_never_runs_into_its_action():
    """A key source's rows read "Minni AI's LLMServiceChange"."""
    row = models_screen._row("NVIDIA", "Minni AI's LLMService", "Change")
    assert "LLMService  Change" in row


def test_the_pro_model_picked_at_first_launch_runs_the_first_session(user_cfg, monkeypatch):
    """Picking DeepSeek V4 Pro on the first screen started on V4.1 Flash."""
    from minni_code.__main__ import require_a_key
    from minni_code.llm import pro

    def picks(model):
        def fake(console, c, first_run=False, **kw):
            c.start_provider = "pro"
            return {"pro": model}

        monkeypatch.setattr(models_screen, "run", fake)
        c = cfg()
        require_a_key(c, interactive=True)
        return c.provider, c.model

    assert [picks(m) for m in pro.MODEL_IDS] == [("pro", m) for m in pro.MODEL_IDS]


def test_signing_in_for_pro_says_pro_runs_on_the_account(monkeypatch, user_cfg):
    from minni_code import account

    out = console()
    monkeypatch.setattr(
        account, "_ways_at_terminal", lambda *a: dict(google=True, signup=False, password=False)
    )
    with out.capture() as got:
        account.ask(out, lambda prompt: "q", note=account.PRO_NOTE)
    assert "runs on your minniai.com account" in got.get()
