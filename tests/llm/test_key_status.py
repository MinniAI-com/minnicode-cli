"""A pasted model key says what happened to it: saved, already saved (nothing changed), or
refused. The terminal prints it; Desktop's control agent also sends `key_result`, which never
carries the key."""

import io

import pytest
from rich.console import Console

from minni_code.cli import onboarding, settings
from minni_code.core import keys
from tests import fake_keys as fk
from tests.cases import each_case


def scripted(answers):
    queue = list(answers)

    def driver(title, text, *rest, **kwargs):
        return queue.pop(0) if queue else None

    return driver


class AppConsole(Console):
    """Stands in for Desktop's control agent console: records what it would send."""

    key_results = True

    def __init__(self):
        super().__init__(file=io.StringIO(), force_terminal=False, width=100)
        self.sent = []

    def emit(self, type, **fields):
        self.sent.append({"type": type, **fields})


@pytest.fixture
def user_cfg(tmp_path, monkeypatch):
    path = tmp_path / "config.json"
    monkeypatch.setattr(settings, "USER_CONFIG_PATH", path)
    return path


def refuse(key):
    raise onboarding.KeyValidationError("NVIDIA rejected that key (HTTP 401).")


def paste(console, key, validate=lambda k: None):
    return onboarding._paste_and_save(console, onboarding._NVIDIA, scripted([key]), validate)


def test_a_new_key_is_checked_saved_and_reported(user_cfg):
    console = AppConsole()
    assert paste(console, fk.nvidia("1234")) == fk.nvidia("1234")
    assert onboarding._saved_key("nvidia_api_key") == fk.nvidia("1234")
    assert console.sent == [
        {
            "type": "key_result",
            "provider": "nvidia",
            "outcome": "saved",
            "text": "NVIDIA key saved.",
        }
    ]


def test_the_key_already_saved_is_not_checked_again_and_says_nothing_changed(user_cfg):
    keys.put("nvidia_api_key", fk.nvidia("1234"))
    checked = []
    console = AppConsole()
    assert paste(console, fk.nvidia("1234"), checked.append) == fk.nvidia("1234")
    assert checked == []  # no call to NVIDIA for a key it already has
    assert [m["outcome"] for m in console.sent] == ["unchanged"]
    assert "already saved" in console.sent[0]["text"]
    assert "already saved" in console.file.getvalue()


def test_a_refused_key_is_not_saved_and_says_so(user_cfg):
    keys.put("nvidia_api_key", fk.nvidia("1234"))
    console = AppConsole()
    assert paste(console, fk.nvidia("9999"), refuse) is None
    assert onboarding._saved_key("nvidia_api_key") == fk.nvidia("1234")
    assert [m["outcome"] for m in console.sent] == ["refused"]
    assert "not saved" in console.sent[0]["text"]


def test_no_result_ever_carries_the_key(user_cfg):
    console = AppConsole()
    paste(console, fk.nvidia("ef01"))
    paste(console, fk.nvidia("ef01"))
    paste(console, fk.nvidia("ef02"), refuse)
    assert len(console.sent) == 3
    assert not any("nvapi-" in m["text"] for m in console.sent)


def test_the_terminal_prints_each_outcome_and_sends_nothing(user_cfg):
    console = Console(file=io.StringIO(), force_terminal=False, width=100)
    paste(console, fk.nvidia("1234"))
    paste(console, fk.nvidia("1234"))
    paste(console, fk.nvidia("5678"), refuse)
    out = console.file.getvalue()
    assert "NVIDIA key saved" in out
    assert "already saved. Nothing changed." in out
    assert "rejected that key" in out


def test_a_key_saved_in_a_home_of_its_own_says_it_stays_there(user_cfg, tmp_path, monkeypatch):
    monkeypatch.setenv("MINNI_CODE_HOME", str(tmp_path / "home"))
    console = Console(file=io.StringIO(), force_terminal=False, width=200)
    paste(console, fk.nvidia("4321"))
    out = console.file.getvalue()
    assert "NVIDIA key saved" in out
    assert "MINNI_CODE_HOME is set" in out
    assert "deleting the folder deletes the key" in out


def test_a_normal_start_gets_no_home_note(monkeypatch):
    for name in ("MINNI_CODE_HOME", "MINNICODE_WORKSPACE"):
        monkeypatch.delenv(name, raising=False)
    assert keys.own_home_note() == ""  # reads the environment only, never the store


def test_replacing_a_key_in_settings_with_the_same_key_says_it_is_already_saved(user_cfg, tmp_path):
    from types import SimpleNamespace

    from minni_code.core.config import Config

    keys.put("nvidia_api_key", fk.nvidia("1234"))
    console = AppConsole()
    cfg = Config(provider="nvidia", model=None, root=str(tmp_path))
    cfg.nvidia_api_key = fk.nvidia("1234")
    client = SimpleNamespace(set_nvidia_api_key=lambda key: None)
    state = SimpleNamespace(console=console, cfg=cfg, client=client)
    # Replace the key > Paste my NVIDIA key > the same key > (start question closed)
    settings._set_nvidia_key(
        state, scripted(["replace", onboarding._PASTE]), scripted([fk.nvidia("1234")])
    )
    assert [m["outcome"] for m in console.sent] == ["unchanged"]


# --- every option of Add or change a key. An option added to onboarding.KEY_OPTIONS fails the
# first test until it has a case for each outcome here, and is in config.PROVIDERS and the
# protocol's enum.


def _paste_case(provider):
    name = f"{provider}_api_key"

    def run(console, outcome, monkeypatch):
        if outcome == "unchanged":
            keys.put(name, fk.of(provider, "1234"))
        key = fk.of(provider, "1234") if outcome == "unchanged" else fk.of(provider, "5678")
        validate = refuse if outcome == "refused" else (lambda k: None)
        onboarding._paste_and_save(console, provider, scripted([key]), validate)

    return run


def _claude_case(console, outcome, monkeypatch):
    from minni_code.llm import claudecli

    status = (False, claudecli.INSTALL_HELP) if outcome == "refused" else (True, "claude.ai")
    monkeypatch.setattr(claudecli, "login_status", lambda: status)
    if outcome == "unchanged":
        settings.save_user_settings({"use_claude": True})
    onboarding.enable_claude(console, scripted([]))


def _local_case(console, outcome, monkeypatch):
    if outcome == "unchanged":
        settings.save_user_settings({"local_port": 11434, "local_model": "qwen3-coder:30b"})
    if outcome == "refused":  # nothing ever answers; "Look again" until the tries run out
        probe = lambda port: None  # noqa: E731
        choose = scripted([onboarding._RETRY] * 10)
    else:
        probe = lambda port: ["qwen3-coder:30b"] if port == 11434 else None  # noqa: E731
        choose = scripted([(11434, "qwen3-coder:30b")])
    onboarding.setup_local(console, choose, scripted([]), probe=probe)


def _pro_case(console, outcome, monkeypatch):
    from minni_code import account
    from minni_code.llm import pro

    monkeypatch.setattr(pro, "plan", lambda: pro.ON)
    monkeypatch.setattr(pro, "billing", lambda: (pro.OTHER, ""))
    signed_in = outcome != "refused"
    monkeypatch.setattr(account, "saved", lambda: {"email": "a@b.c"} if signed_in else None)
    if outcome == "unchanged":
        settings.save_user_settings({"start_provider": "pro"})
    onboarding.choose_pro(console, scripted([]))


CASES = {
    onboarding._NVIDIA: _paste_case(onboarding._NVIDIA),
    onboarding._OPENROUTER: _paste_case(onboarding._OPENROUTER),
    onboarding._ANTHROPIC: _paste_case(onboarding._ANTHROPIC),
    onboarding._CLAUDE: _claude_case,
    onboarding._LOCAL: _local_case,
    onboarding._PRO: _pro_case,
}
OUTCOMES = ("saved", "unchanged", "refused")


def test_every_option_has_its_cases_a_provider_and_a_protocol_value():
    from minni_code.core import config

    options = {key for key, _ in onboarding.KEY_OPTIONS}
    assert options == set(CASES) == set(config.PROVIDERS)


def _case_test_each_option_reports_each_outcome_once(option, outcome, user_cfg, monkeypatch):
    console = AppConsole()
    CASES[option](console, outcome, monkeypatch)
    assert [(m["provider"], m["outcome"]) for m in console.sent] == [(option, outcome)]
    assert console.sent[0]["text"].strip()


@pytest.mark.usefixtures("claude_plan_on")
def test_each_option_reports_each_outcome_once(user_cfg, monkeypatch):
    each_case(
        _case_test_each_option_reports_each_outcome_once,
        "option",
        list(CASES),
        "outcome",
        OUTCOMES,
        user_cfg=user_cfg,
        monkeypatch=monkeypatch,
    )


def _case_test_going_back_reports_nothing(option, user_cfg, monkeypatch):
    from minni_code.llm import claudecli

    console = AppConsole()
    if option in (onboarding._NVIDIA, onboarding._OPENROUTER, onboarding._ANTHROPIC):
        onboarding._paste_and_save(console, option, scripted([""]), lambda k: None)
    elif option == onboarding._CLAUDE:  # signed out, and the sign-in offer turned down
        monkeypatch.setattr(claudecli, "login_status", lambda: (False, claudecli.LOGIN_HELP))
        onboarding.enable_claude(console, scripted([onboarding._QUIT]))
    elif option == onboarding._PRO:
        pass  # no step to back out of: picking it in the menu is the whole choice
    else:
        onboarding.setup_local(
            console, scripted([onboarding._QUIT]), scripted([]), probe=lambda p: None
        )
    assert console.sent == []


@pytest.mark.usefixtures("claude_plan_on")
def test_going_back_reports_nothing(user_cfg, monkeypatch):
    each_case(
        _case_test_going_back_reports_nothing,
        "option",
        list(CASES),
        user_cfg=user_cfg,
        monkeypatch=monkeypatch,
    )


# --- the status of NVIDIA, OpenRouter and Claude: a pop-up only in Desktop's window, and the
# status as text in the terminal and in Desktop. The terminal prints one line and goes on as
# before; Desktop asks the same question in its own pop-up (input_request popup) and keeps the
# line in Settings. Reading a status sends nothing.

PROVIDERS = (onboarding._OPENROUTER, onboarding._NVIDIA)
NAME = {onboarding._OPENROUTER: "OpenRouter", onboarding._NVIDIA: "NVIDIA"}
KEY_NAME = {onboarding._OPENROUTER: "openrouter_api_key", onboarding._NVIDIA: "nvidia_api_key"}


def app_chooser(answers):
    """Desktop's chooser: answers in order, keeps each question and whether it was a pop-up."""
    queue, seen = list(answers), []

    def driver(title, text, rows, default=None, popup=False):
        seen.append({"title": title, "text": text, "rows": [v for v, _ in rows], "popup": popup})
        return queue.pop(0) if queue else None

    driver.seen = seen
    return driver


def terminal_chooser(answers):
    """The terminal's chooser takes no popup: a pop-up asked of it would raise."""
    queue, seen = list(answers), []

    def driver(title, text, rows, default=None):
        seen.append(title)
        return queue.pop(0) if queue else None

    driver.seen = seen
    return driver


def no_call(key):
    raise AssertionError("the saved key was sent without being asked")


@pytest.fixture
def in_app(monkeypatch):
    monkeypatch.setattr(onboarding, "_in_app", lambda: True)


@pytest.fixture
def in_terminal(monkeypatch):
    monkeypatch.setattr(onboarding, "_in_app", lambda: False)


def terminal_console():
    return Console(file=io.StringIO(), force_terminal=False, width=200)


def _case_test_the_terminal_prints_the_key_status_and_asks_for_the_paste_as_before(
    provider, user_cfg, in_terminal
):
    keys.put(KEY_NAME[provider], fk.of(provider, "7777"))
    console = terminal_console()
    choose = terminal_chooser([])
    got = onboarding.key_status(
        console, provider, choose, scripted([fk.of(provider, "8888")]), lambda k: None
    )
    assert got == fk.of(provider, "8888") and choose.seen == []  # no window, no pop-up
    out = console.file.getvalue()
    assert f"An {NAME[provider]} key is saved, ending 7777" in out
    assert fk.of(provider, "7777")[:24] not in out


def test_the_terminal_prints_the_key_status_and_asks_for_the_paste_as_before(user_cfg, in_terminal):
    each_case(
        _case_test_the_terminal_prints_the_key_status_and_asks_for_the_paste_as_before,
        "provider",
        PROVIDERS,
        user_cfg=user_cfg,
        in_terminal=in_terminal,
    )


def _case_test_the_terminal_with_no_key_says_so(provider, user_cfg, in_terminal):
    console = terminal_console()
    onboarding.key_status(console, provider, terminal_chooser([]), scripted([""]), no_call)
    assert f"No {NAME[provider]} key yet." in console.file.getvalue()


def test_the_terminal_with_no_key_says_so(user_cfg, in_terminal):
    each_case(
        _case_test_the_terminal_with_no_key_says_so,
        "provider",
        PROVIDERS,
        user_cfg=user_cfg,
        in_terminal=in_terminal,
    )


def _case_test_desktop_shows_the_key_status_in_a_pop_up_and_close_reports_nothing(
    provider, user_cfg, in_app
):
    keys.put(KEY_NAME[provider], fk.of(provider, "7777"))
    console = AppConsole()
    choose = app_chooser([onboarding._QUIT])
    assert onboarding.key_status(console, provider, choose, scripted([]), no_call) is None
    window = choose.seen[0]
    assert window["popup"] is True and window["title"] == f"{NAME[provider]} key"
    assert "ending 7777" in window["text"]
    assert fk.of(provider, "7777")[:24] not in window["text"]
    assert window["rows"] == [onboarding._REPLACE, onboarding._CHECK, onboarding._QUIT]
    assert console.sent == []
    assert "ending 7777" in console.file.getvalue()  # the line stays in Settings


def test_desktop_shows_the_key_status_in_a_pop_up_and_close_reports_nothing(user_cfg, in_app):
    each_case(
        _case_test_desktop_shows_the_key_status_in_a_pop_up_and_close_reports_nothing,
        "provider",
        PROVIDERS,
        user_cfg=user_cfg,
        in_app=in_app,
    )


def _case_test_desktop_pop_up_with_no_key_offers_the_paste(provider, user_cfg, in_app):
    console = AppConsole()
    choose = app_chooser([onboarding._PASTE])
    got = onboarding.key_status(
        console, provider, choose, scripted([fk.of(provider, "1234")]), lambda k: None
    )
    assert choose.seen[0]["rows"] == [onboarding._PASTE, onboarding._QUIT]
    assert got == fk.of(provider, "1234")
    assert [m["outcome"] for m in console.sent] == ["saved"]


def test_desktop_pop_up_with_no_key_offers_the_paste(user_cfg, in_app):
    each_case(
        _case_test_desktop_pop_up_with_no_key_offers_the_paste,
        "provider",
        PROVIDERS,
        user_cfg=user_cfg,
        in_app=in_app,
    )


def _case_test_desktop_replaces_the_saved_key(provider, user_cfg, in_app):
    keys.put(KEY_NAME[provider], fk.of(provider, "1111"))
    console = AppConsole()
    got = onboarding.key_status(
        console,
        provider,
        app_chooser([onboarding._REPLACE]),
        scripted([fk.of(provider, "2222")]),
        lambda k: None,
    )
    assert got == fk.of(provider, "2222")
    assert onboarding._saved_key(KEY_NAME[provider]) == fk.of(provider, "2222")
    assert [m["outcome"] for m in console.sent] == ["saved"]


def test_desktop_replaces_the_saved_key(user_cfg, in_app):
    each_case(
        _case_test_desktop_replaces_the_saved_key,
        "provider",
        PROVIDERS,
        user_cfg=user_cfg,
        in_app=in_app,
    )


def _case_test_checking_the_saved_key_asks_its_provider_once(provider, user_cfg, in_app):
    keys.put(KEY_NAME[provider], fk.of(provider, "7777"))
    checked, console = [], AppConsole()
    got = onboarding.key_status(
        console, provider, app_chooser([onboarding._CHECK]), scripted([]), checked.append
    )
    assert got == fk.of(provider, "7777") and checked == [fk.of(provider, "7777")]
    assert [m["outcome"] for m in console.sent] == ["unchanged"]
    assert "accepted" in console.sent[0]["text"]
    assert fk.of(provider, "7777")[:24] not in console.sent[0]["text"]


def test_checking_the_saved_key_asks_its_provider_once(user_cfg, in_app):
    each_case(
        _case_test_checking_the_saved_key_asks_its_provider_once,
        "provider",
        PROVIDERS,
        user_cfg=user_cfg,
        in_app=in_app,
    )


def _case_test_a_refused_saved_key_is_kept_and_the_pop_up_comes_back(provider, user_cfg, in_app):
    keys.put(KEY_NAME[provider], fk.of(provider, "7777"))
    console = AppConsole()
    choose = app_chooser([onboarding._CHECK, onboarding._QUIT])
    assert onboarding.key_status(console, provider, choose, scripted([]), refuse) is None
    assert len(choose.seen) == 2
    assert onboarding._saved_key(KEY_NAME[provider]) == fk.of(provider, "7777")
    assert [m["outcome"] for m in console.sent] == ["refused"]


def test_a_refused_saved_key_is_kept_and_the_pop_up_comes_back(user_cfg, in_app):
    each_case(
        _case_test_a_refused_saved_key_is_kept_and_the_pop_up_comes_back,
        "provider",
        PROVIDERS,
        user_cfg=user_cfg,
        in_app=in_app,
    )


def test_each_pop_up_names_its_own_terms(user_cfg, in_app):
    keys.put("nvidia_api_key", fk.nvidia("7777"))
    keys.put("openrouter_api_key", "sk-or-saved-key-8888")
    texts = {}
    for provider in PROVIDERS:
        choose = app_chooser([onboarding._QUIT])
        onboarding.key_status(AppConsole(), provider, choose, scripted([]), no_call)
        texts[provider] = choose.seen[0]["text"]
    assert "40 requests a minute" in texts[onboarding._NVIDIA]
    assert "50 requests a day" in texts[onboarding._OPENROUTER]


def _case_test_add_a_key_in_desktop_opens_the_pop_up_after_the_menu(provider, user_cfg, in_app):
    console = AppConsole()
    choose = app_chooser([provider, onboarding._QUIT, onboarding._QUIT])
    assert onboarding.ask_for_keys(console, choose, scripted([]), {provider: no_call}) == {}
    assert [(w["title"], w["popup"]) for w in choose.seen[:2]] == [
        ("Pick the model MinniCode runs on", False),
        (f"{NAME[provider]} key", True),
    ]
    assert console.sent == []


def test_add_a_key_in_desktop_opens_the_pop_up_after_the_menu(user_cfg, in_app):
    each_case(
        _case_test_add_a_key_in_desktop_opens_the_pop_up_after_the_menu,
        "provider",
        PROVIDERS,
        user_cfg=user_cfg,
        in_app=in_app,
    )


def claude_in_app(monkeypatch, status, on=False, answers=(onboarding._QUIT,)):
    from minni_code.llm import claudecli

    monkeypatch.setattr(claudecli, "login_status", lambda: status)
    if on:
        settings.save_user_settings({"use_claude": True})
    console, choose = AppConsole(), app_chooser(list(answers))
    got = onboarding.claude_status(console, choose, launch=lambda: True, sleep=lambda s: None)
    return got, console, choose


@pytest.mark.usefixtures("claude_plan_on")
def test_the_terminal_prints_claudes_status_and_goes_on_as_before(
    user_cfg, monkeypatch, in_terminal
):
    from minni_code.llm import claudecli

    looks = []
    monkeypatch.setattr(claudecli, "login_status", lambda: looks.append(1) or (True, "claude.ai"))
    console = terminal_console()
    choose = terminal_chooser([])
    assert onboarding.claude_status(console, choose) is True
    assert choose.seen == [] and looks == [1]  # one look, shared with enable_claude
    out = console.file.getvalue()
    assert "Claude: Claude Code is installed and signed in (claude.ai)." in out
    assert "Claude subscription on" in out


def test_desktop_claude_not_installed_says_how_and_close_reports_nothing(
    user_cfg, monkeypatch, in_app
):
    from minni_code.llm import claudecli

    got, console, choose = claude_in_app(monkeypatch, (False, claudecli.INSTALL_HELP))
    window = choose.seen[0]
    assert not got and window["popup"] is True and window["title"] == "Claude subscription"
    assert "not installed" in window["text"] and "claude.com/claude-code" in window["text"]
    assert window["rows"] == [onboarding._RETRY, onboarding._QUIT]
    assert console.sent == []


def test_desktop_claude_signed_out_offers_the_sign_in(user_cfg, monkeypatch, in_app):
    from minni_code.llm import claudecli

    _, console, choose = claude_in_app(monkeypatch, (False, claudecli.LOGIN_HELP))
    window = choose.seen[0]
    assert "not signed in" in window["text"] and "is off" in window["text"]
    assert window["rows"] == [onboarding._SIGN_IN, onboarding._RETRY, onboarding._QUIT]
    assert console.sent == []


@pytest.mark.usefixtures("claude_plan_on")
def test_desktop_claude_signed_in_and_off_turns_it_on(user_cfg, monkeypatch, in_app):
    got, console, choose = claude_in_app(
        monkeypatch, (True, "claude.ai"), answers=[onboarding._YES]
    )
    assert choose.seen[0]["rows"] == [onboarding._YES, onboarding._QUIT]
    assert got and [m["outcome"] for m in console.sent] == ["saved"]


@pytest.mark.usefixtures("claude_plan_on")
def test_desktop_claude_already_on_keeps_it_on_and_says_unchanged(user_cfg, monkeypatch, in_app):
    got, console, choose = claude_in_app(
        monkeypatch, (True, "claude.ai"), on=True, answers=[onboarding._YES]
    )
    assert "is on" in choose.seen[0]["text"]
    assert choose.seen[0]["rows"] == [onboarding._YES, onboarding._RETRY, onboarding._QUIT]
    assert got and [m["outcome"] for m in console.sent] == ["unchanged"]


def test_desktop_claude_check_again_looks_again(user_cfg, monkeypatch, in_app):
    from minni_code.llm import claudecli

    answers = iter([(False, claudecli.INSTALL_HELP), (True, "claude.ai")])
    monkeypatch.setattr(claudecli, "login_status", lambda: next(answers))
    choose = app_chooser([onboarding._RETRY, onboarding._QUIT])
    onboarding.claude_status(AppConsole(), choose, launch=lambda: True, sleep=lambda s: None)
    assert "not installed" in choose.seen[0]["text"] and "signed in" in choose.seen[1]["text"]


@pytest.mark.usefixtures("claude_plan_on")
def test_desktop_sign_in_success_stays_in_a_pop_up_until_continue(user_cfg, monkeypatch, in_app):
    from minni_code.llm import claudecli

    answers = iter([(False, claudecli.LOGIN_HELP), (False, claudecli.LOGIN_HELP)])
    monkeypatch.setattr(claudecli, "login_status", lambda: next(answers, (True, "claude.ai")))
    launched, console = [], AppConsole()
    choose = app_chooser([onboarding._SIGN_IN, onboarding._YES])
    got = onboarding.claude_status(
        console, choose, launch=lambda: launched.append(1) or True, sleep=lambda s: None
    )
    assert got and launched == [1]
    result = choose.seen[1]
    assert result["popup"] is True and result["title"] == "Signed in to Claude Code"
    assert "signed in (claude.ai)" in result["text"]
    assert result["rows"] == [onboarding._YES]  # Continue, the one way out
    assert [m["outcome"] for m in console.sent] == ["saved"]


def test_desktop_sign_in_failure_shows_the_error_until_dismiss(user_cfg, monkeypatch, in_app):
    from minni_code.llm import claudecli

    monkeypatch.setattr(
        claudecli, "login_status", lambda: (False, "Could not check Claude's sign-in: timed out")
    )
    console = AppConsole()
    choose = app_chooser([onboarding._SIGN_IN, onboarding._QUIT])
    got = onboarding.claude_status(
        console, choose, launch=lambda: True, wait_s=0.05, sleep=lambda s: None
    )
    assert not got
    result = choose.seen[1]
    assert result["popup"] is True and result["title"] == "Claude Code sign-in failed"
    assert "Error: Could not check Claude's sign-in: timed out" in result["text"]
    assert result["rows"] == [onboarding._QUIT]  # Dismiss
    assert [m["outcome"] for m in console.sent] == ["refused"]


@pytest.mark.usefixtures("claude_plan_on")
def test_desktop_settings_sign_in_shows_its_result_pop_up_too(user_cfg, monkeypatch, in_app):
    from minni_code.llm import claudecli

    answers = iter([(False, claudecli.LOGIN_HELP)])
    console = AppConsole()
    choose = app_chooser([onboarding._YES, onboarding._YES])
    ok = onboarding.enable_claude(
        console,
        choose,
        status=lambda: next(answers, (True, "claude.ai")),
        launch=lambda: True,
        sleep=lambda s: None,
    )
    assert ok
    assert [w["title"] for w in choose.seen] == [
        "Sign in to Claude Code",
        "Signed in to Claude Code",
    ]


@pytest.mark.usefixtures("claude_plan_on")
def test_the_terminal_sign_in_has_no_result_pop_up(user_cfg, in_terminal):
    from minni_code.llm import claudecli

    answers = iter([(False, claudecli.LOGIN_HELP)])
    choose = terminal_chooser([onboarding._YES])
    ok = onboarding.enable_claude(
        terminal_console(),
        choose,
        status=lambda: next(answers, (True, "claude.ai")),
        launch=lambda: True,
        sleep=lambda s: None,
    )
    assert ok and choose.seen == ["Sign in to Claude Code"]
