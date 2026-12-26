"""
Key onboarding: every user runs MinniCode on their own free keys.

There is no shared key to fall back on. NVIDIA is offered first (free, no daily limit,
Nemotron 3.5 Super VL by default) and OpenRouter is the overflow (free, 50 requests a day). At
least one is asked for on every interactive launch until one is saved; each is checked with its
provider, then stored owner-only in the user config on this computer. An Anthropic
key (Claude, paid per use) is a third choice, never offered on its own. MinniCode calls the
providers itself (llm/direct.py), so a key goes only to its own provider and Minni never sees it.
"""

from __future__ import annotations

import re
import threading
import time
import webbrowser
from typing import Callable, Optional

from rich.console import Console
from rich.markup import escape

from minni_code import extensions
from minni_code.cli import settings
from minni_code.cli.settings import Chooser, Texter
from minni_code.core import eventlog
from minni_code.llm.pro import PRICE as PRO_PRICE

OPENROUTER_KEY_INFO_URL = "https://openrouter.ai/api/v1/auth/key"
KEYS_PAGE = "https://openrouter.ai/settings/keys"
ANTHROPIC_MODELS_URL = "https://api.anthropic.com/v1/models"
ANTHROPIC_KEYS_PAGE = "https://platform.claude.com/settings/keys"
NVIDIA_CHAT_URL = "https://integrate.api.nvidia.com/v1/chat/completions"
# The exact pages where a key is created (NVIDIA's own docs link this one).
# Signed out, each shows its sign-in first, then the keys.
NVIDIA_KEYS_PAGE = "https://build.nvidia.com/settings/api-keys"
# Stand-ins for the scenario tests (tests/scenarios/): a development checkout may
# send the key checks to a server on this computer, and wait less for Claude Code's sign-in.
# The installed MinniCode (exe or wheel) ignores both, as it ignores MINNICODE_ACCOUNT_URL.
KEY_CHECK_ENV = "MINNICODE_KEY_CHECK_URL"
CLAUDE_WAIT_ENV = "MINNICODE_CLAUDE_WAIT_S"
VALIDATE_TIMEOUT = 5.0
NVIDIA_VALIDATE_TIMEOUT = 20.0  # for every model asked, together
MAX_ATTEMPTS = 3

_PASTE = "paste"
_QUIT = "quit"
_NVIDIA = "nvidia"
_OPENROUTER = "openrouter"
_ANTHROPIC = "anthropic"
_CLAUDE = "claude"
_LOCAL = "local"
_PRO = "pro"
_PORT = "port"
_INSTALL = "install_ollama"
_PULL = "download_model"
_YES = "yes"
_RETRY = "retry"
_SKIP = "skip"
_BACK_WORDS = ("q", "quit", "back", "exit")

# Every option of the first-run and "Add or change a key" menu, in its order.
# Each one reports what happened through _key_result: saved (on), unchanged (already set up)
# or refused. A new option goes here, in config.PROVIDERS and in protocol.py's key_result
# enum, and gets its cases in tests/llm/test_key_status.py, which fails until it does.
KEY_OPTIONS = (
    (_NVIDIA, "NVIDIA key: free (recommended)"),
    (_OPENROUTER, "OpenRouter key: free, 50 requests a day"),
    (_ANTHROPIC, "Anthropic API key: Claude, paid per use"),
    (_CLAUDE, "My Claude subscription, through Claude Code"),
    (_LOCAL, "A model on this computer, no key needed"),
    (_PRO, f"MinniCode Pro: {PRO_PRICE}, no key of your own"),
)


def key_options() -> list:
    """KEY_OPTIONS as offered now: a Claude plan's sign-in only while it is switched on."""
    from minni_code.core import config as config_module

    return [row for row in KEY_OPTIONS if row[0] != _CLAUDE or config_module.CLAUDE_PLAN]


# Set by _drivers: the app's own answer functions were passed in. An app's control agent asks
# through them without an active reader, so the reader alone would say "terminal" and the key
# dialog would show "Quit" and "/settings".
_passed = threading.local()


def _in_app() -> bool:
    """An app answers these dialogs, not a terminal (pick_drivers)."""
    if getattr(_passed, "remote", False):
        return True
    return getattr(settings.active_reader(), "remote", False) is True


def _words(text: str) -> str:
    """Terminal words made right for the app: there is no /settings command there, only the
    Settings button."""
    # The command only, never the "/settings/" inside a link (build.nvidia.com/settings/api-keys
    # must not become "build.nvidia.comSettings/api-keys").
    return re.sub(r"(?<![\w./])/settings(?![\w/])", "Settings", text) if _in_app() else text


def _quit_label() -> str:
    """In the app this choice only closes the dialog; the app keeps running."""
    return "Not now" if _in_app() else "Quit"


# The steps show once a provider is picked, under its paste prompt, not with both guides and
# every other choice on one screen.
NVIDIA_STEPS = (
    f"1. Open {NVIDIA_KEYS_PAGE} and sign in (a free account works).\n"
    "2. Create an API key and copy it. It starts with nvapi-.\n"
    "3. Paste it here and press Enter. It stays hidden while you paste."
)
OPENROUTER_STEPS = (
    f"1. Open {KEYS_PAGE} and sign in (a free account works).\n"
    "2. Create a key and copy it. It starts with sk-or-.\n"
    "3. Paste it here and press Enter. It stays hidden while you paste."
)
ANTHROPIC_STEPS = (
    f"1. Open {ANTHROPIC_KEYS_PAGE} and sign in to the Claude Console.\n"
    "2. Create an API key and copy it. It starts with sk-ant-.\n"
    "3. Paste it here and press Enter. It stays hidden while you paste."
)

INTRO = (
    "NVIDIA and OpenRouter keys are free and take about a minute to get. An Anthropic key runs "
    "Claude and is paid per use. A key is saved only on this computer, and /settings changes this "
    "later."
)

ANTHROPIC_INTRO = (
    "With your own Anthropic API key MinniCode runs on Claude, straight from this computer to "
    "Anthropic. Anthropic bills your API account for what you use, apart from any Claude plan. "
    "The key is saved only on this computer."
)

OPENROUTER_INTRO = (
    "MinniCode runs on your own OpenRouter key. A free key works and takes about a minute; it "
    "is saved only on this computer."
)

# The words under a question that asks it in its title: no question here, or the card says it
# twice, and the word "free" is not used.
NVIDIA_OFFER = (
    "With an NVIDIA key MinniCode runs on Nemotron 3.5 Super VL, and your OpenRouter key becomes "
    "the backup. Getting one takes about a minute. Asked once; /settings can add it any time."
)

_STEPS = {
    "nvidia": NVIDIA_STEPS,
    "openrouter": OPENROUTER_STEPS,
    "anthropic": ANTHROPIC_STEPS,
}

CLAUDE_SIGN_IN_NOTE = (
    "Claude Code is installed but not signed in. MinniCode opens its sign-in in a separate "
    "window and waits here; once you have signed in there, it carries on by itself. MinniCode "
    "never sees your Claude login, and use counts against your Claude plan's limits."
)
CLAUDE_WAIT_S = 300
CLAUDE_POLL_S = 2.0

MISSING_KEY_HELP = (
    "MinniCode needs your own NVIDIA, OpenRouter or Anthropic key. Run `minnicode` once to add "
    "one, or pass --nvidia-api-key / --openrouter-api-key / --anthropic-api-key (or set "
    "MINNI_NVIDIA_API_KEY / MINNI_OPENROUTER_API_KEY / MINNI_ANTHROPIC_API_KEY). Free keys: "
    f"{NVIDIA_KEYS_PAGE} and {KEYS_PAGE}. "
    "For a model server on this computer, set MINNI_LOCAL_PORT and MINNI_LOCAL_MODEL."
)

# A local model server. Ollama gives a model 4k tokens of context by default on a
# machine under 24 GiB of VRAM and cuts a longer prompt silently; one MinniCode request is
# about 6k, so this is said before the first request, not after the first failure.
LOCAL_INTRO = (
    "MinniCode can run on a model server on this computer: Ollama, LM Studio, llama.cpp, vLLM "
    "or anything with an OpenAI-compatible API. No key and no limits, and nothing you send "
    "leaves this computer: MinniCode talks to it only at 127.0.0.1."
)
LOCAL_CONTEXT_TIP = (
    "Give the model at least 32k tokens of context; MinniCode's instructions alone are about "
    "6k. Ollama: set OLLAMA_CONTEXT_LENGTH=32768 before it starts (or the context slider in "
    "its app). LM Studio: the model's Context Length setting. A coding model of 14B or more "
    "works best."
)
LOCAL_NO_SERVER = (
    "No local model server answered on 11434 (Ollama), 1234 (LM Studio), 8080 (llama.cpp) or "
    "8000 (vLLM). Start yours and try again, or type the port it listens on."
)
LOCAL_NEEDS_OLLAMA = (
    "No model server is on this computer yet. MinniCode can set one up for you: Ollama, a "
    "free program that runs models here. After that MinniCode starts it and downloads a "
    "model that fits this computer. No key, no limits, and nothing you send leaves it."
)
LOCAL_NEEDS_MODEL = (
    "Ollama is running and needs a model for MinniCode. MinniCode can download one that fits "
    "this computer and set it up with the context it needs."
)
LOCAL_NO_START = (
    "Ollama did not start. Open the Ollama app yourself (or run: ollama serve), then choose "
    "Look again."
)
LOCAL_NO_MODELS = (
    "Your local server at 127.0.0.1:{port} has no models yet. Download one there first "
    "(Ollama: ollama pull qwen3-coder; LM Studio: its Discover tab), then try again."
)


class KeyValidationError(Exception):
    pass


def _from_source() -> bool:
    from minni_code.install.selfmanage import install_kind

    return install_kind() == "source"


def key_check_url(provider: str) -> str:
    """Where a key is checked: the provider's own endpoint, or, in a development checkout with
    KEY_CHECK_ENV set to an http address on 127.0.0.1 or localhost, the scenario stand-in."""
    import os
    from urllib.parse import urlsplit

    real, path = {
        _OPENROUTER: (OPENROUTER_KEY_INFO_URL, "auth/key"),
        _ANTHROPIC: (ANTHROPIC_MODELS_URL, "models"),
    }.get(provider, (NVIDIA_CHAT_URL, "chat/completions"))
    override = (os.environ.get(KEY_CHECK_ENV) or "").rstrip("/")
    if not override or not _from_source():
        return real
    parts = urlsplit(override)
    if parts.scheme != "http" or parts.hostname not in ("127.0.0.1", "localhost"):
        return real
    return f"{override}/{provider}/{path}"


def claude_wait_s() -> float:
    """How long Claude Code's sign-in is waited for: CLAUDE_WAIT_S, or a shorter wait a
    development checkout names (the scenario tests' failed sign-in)."""
    import os

    raw = os.environ.get(CLAUDE_WAIT_ENV)
    if raw and _from_source():
        try:
            return max(0.0, min(float(raw), CLAUDE_WAIT_S))
        except ValueError:
            pass
    return CLAUDE_WAIT_S


def validate_openrouter_key(key: str, timeout: float = VALIDATE_TIMEOUT) -> None:
    """Raise KeyValidationError if `key` does not work. One lightweight
    read-only call to OpenRouter's own key-introspection endpoint -- no
    inference, no tokens spent."""
    import httpx

    from minni_code.core import keys

    problem = keys.format_problem("openrouter_api_key", key)
    if problem:
        raise KeyValidationError(problem)
    try:
        resp = httpx.get(
            key_check_url(_OPENROUTER),
            headers={"Authorization": f"Bearer {key}"},
            timeout=timeout,
        )
    except httpx.HTTPError as e:
        raise KeyValidationError(f"Could not reach openrouter.ai: {e}") from e
    if resp.status_code == 401:
        raise KeyValidationError("OpenRouter rejected that key (401 Unauthorized).")
    if resp.status_code != 200:
        raise KeyValidationError(f"OpenRouter returned HTTP {resp.status_code}.")
    _keep_key_facts(key, resp)


def _keep_key_facts(key: str, resp) -> None:
    """The same reply says whether the key's account bought credits and its `:free` day
    (llm/key_facts.py): kept, never the key, so a paid key is not held to a free key's limits."""
    from minni_code.core.config import user_home_dir
    from minni_code.llm import key_facts

    try:
        key_facts.save(user_home_dir(), key, key_facts.parse(resp.json()))
    except (ValueError, AttributeError, TypeError):
        pass  # no facts: the key is treated as a free one, as before


def refresh_key_facts(cfg) -> None:
    """Read what OpenRouter says about the person's key again, in the background, when the facts
    are missing or a day old (llm/key_facts.py). It spends nothing and never delays a launch."""
    key = getattr(cfg, "openrouter_api_key", "") or ""
    if not key:
        return
    from minni_code.core.config import user_home_dir
    from minni_code.llm import key_facts

    key_facts.refresh_soon(user_home_dir(), key, key_check_url(_OPENROUTER))


def validate_nvidia_key(key: str, timeout: float = NVIDIA_VALIDATE_TIMEOUT) -> None:
    """Raise KeyValidationError if NVIDIA refuses `key`. NVIDIA has no free
    key-introspection endpoint, so this asks a model for one token: one
    request on a key with no daily cap. Only a 401/403 means a bad key. A model that is
    down or slow says nothing about the key, so the chain's next one is asked, within
    `timeout` seconds for all of them; a key NVIDIA answered and never refused is accepted."""
    import httpx

    from minni_code.core import keys
    from minni_code.llm.plan import NVIDIA_CHAIN

    problem = keys.format_problem("nvidia_api_key", key)
    if problem:
        raise KeyValidationError(problem)
    deadline = time.monotonic() + timeout
    answered, unreached = False, None
    for n, model in enumerate(NVIDIA_CHAIN):
        left = deadline - time.monotonic()
        if left <= 0:
            break
        try:
            resp = httpx.post(
                key_check_url(_NVIDIA),
                headers={"Authorization": f"Bearer {key}"},
                json={
                    "model": model,
                    "messages": [{"role": "user", "content": "hi"}],
                    "max_tokens": 1,
                },
                timeout=left / (len(NVIDIA_CHAIN) - n),
            )
        except httpx.HTTPError as e:
            unreached = e
            if isinstance(e, httpx.ConnectError):
                break  # no connection: another model is on the same address
            continue
        if resp.status_code in (401, 403):
            raise KeyValidationError(f"NVIDIA rejected that key (HTTP {resp.status_code}).")
        answered = True
        if resp.status_code < 500 and resp.status_code not in (404, 408, 410):
            return
    if not answered:
        raise KeyValidationError(f"Could not reach NVIDIA: {unreached}") from unreached


def validate_anthropic_key(key: str, timeout: float = VALIDATE_TIMEOUT) -> None:
    """Raise KeyValidationError if Anthropic refuses `key`. Asks for the list of its models:
    no model runs and nothing is billed."""
    import httpx

    from minni_code.core import keys
    from minni_code.llm.anthropic_api import API_VERSION

    problem = keys.format_problem("anthropic_api_key", key)
    if problem:
        raise KeyValidationError(problem)
    try:
        resp = httpx.get(
            key_check_url(_ANTHROPIC),
            params={"limit": 1},
            headers={"x-api-key": key, "anthropic-version": API_VERSION},
            timeout=timeout,
        )
    except httpx.HTTPError as e:
        raise KeyValidationError(f"Could not reach Anthropic: {e}") from e
    if resp.status_code in (401, 403):
        raise KeyValidationError(f"Anthropic rejected that key (HTTP {resp.status_code}).")
    if resp.status_code != 200:
        raise KeyValidationError(f"Anthropic returned HTTP {resp.status_code}.")


# The validator is named, not held: it is looked up when a key is checked, so a
# replaced module attribute (tests, a future provider switch) is the one used.
_PROVIDERS = {
    _OPENROUTER: ("OpenRouter", KEYS_PAGE, "openrouter_api_key", "validate_openrouter_key"),
    _NVIDIA: ("NVIDIA", NVIDIA_KEYS_PAGE, "nvidia_api_key", "validate_nvidia_key"),
    _ANTHROPIC: (
        "Anthropic",
        ANTHROPIC_KEYS_PAGE,
        "anthropic_api_key",
        "validate_anthropic_key",
    ),
}
_KEY_STARTS = {_NVIDIA: "nvapi-", _OPENROUTER: "sk-or-", _ANTHROPIC: "sk-ant-"}


def claude_ready(console: Console) -> bool:
    """True when the user's own `claude` is installed and signed in; else says what to do.
    MinniCode never handles the login itself."""
    from minni_code.llm import claudecli

    ok, detail = claudecli.login_status()
    if not ok:
        console.print(f"[red]{escape(detail)}[/red]")
        missing = detail == claudecli.INSTALL_HELP
        _key_result(
            console, "claude", "refused", CLAUDE_NOT_INSTALLED if missing else CLAUDE_NOT_SIGNED_IN
        )
    return ok


def enable_claude(
    console: Console,
    choose: Optional[Chooser] = None,
    status: Optional[Callable[[], tuple]] = None,
    launch: Optional[Callable[[], bool]] = None,
    wait_s: Optional[float] = None,
    sleep: Callable[[float], None] = time.sleep,
) -> bool:
    """Turn on "use my Claude subscription", then save use_claude. Claude Code installed but
    signed out, with a chooser to ask: offer its sign-in in a new window and wait here until
    it is done (claudecli.open_login_window). Not installed: say how, and go back."""
    from minni_code.core import config as config_module
    from minni_code.llm import claudecli

    if not config_module.CLAUDE_PLAN:
        source = extensions.keys()
        source.fetch()
        if not source.claude_key():
            console.print(f"[red]{escape(config_module.CLAUDE_PLAN_OFF)}[/red]")
            _key_result(console, "claude", "refused", config_module.CLAUDE_PLAN_OFF)
            return False

        def status():  # its Claude is on its own key: no sign-in is needed
            return True, source.claude_note

    status = status or claudecli.login_status
    wait_s = claude_wait_s() if wait_s is None else wait_s
    ok, detail = status()
    if not ok and choose is not None and detail != claudecli.INSTALL_HELP:
        ok = _sign_in_to_claude(
            console, choose, status, launch or claudecli.open_login_window, wait_s, sleep
        )
    elif not ok:
        console.print(f"[red]{escape(detail)}[/red]")
        _key_result(console, "claude", "refused", CLAUDE_NOT_INSTALLED)
    if not ok:
        return False
    was_on = config_module._read_json(settings.USER_CONFIG_PATH).get("use_claude") is True
    settings.save_user_settings({"use_claude": True})
    if was_on:
        console.print("[yellow]Claude subscription is already on.[/yellow] Nothing changed.")
        _key_result(console, "claude", "unchanged", CLAUDE_ALREADY_ON)
    else:
        console.print(
            "[green]Claude subscription on.[/green] It counts against your Claude plan's usage "
            "limits."
        )
        _key_result(console, "claude", "saved", CLAUDE_ON)
    return True


# What an app keeps on screen for the Claude choice (key_result). In an app,
# picking Claude makes it the start (settings._set_claude).
CLAUDE_ON = "Claude subscription on. New sessions start on Claude."
CLAUDE_ALREADY_ON = "Claude subscription is already on. New sessions start on Claude."
CLAUDE_NOT_INSTALLED = (
    "Claude Code is not installed on this computer, so Claude was not turned on. Install it, "
    "sign in with claude auth login, then pick Claude again."
)
CLAUDE_NOT_SIGNED_IN = (
    "Claude Code is still not signed in, so Claude was not turned on. Sign in with claude auth "
    "login, then pick Claude again."
)


def _sign_in_to_claude(console, choose, status, launch, wait_s, sleep) -> bool:
    """Claude Code's sign-in in its own window, this terminal waiting. True once signed in."""
    rows = [(_YES, "Open the Claude Code sign-in"), (_QUIT, "Back")]
    if choose("Sign in to Claude Code", CLAUDE_SIGN_IN_NOTE, rows, _YES) != _YES:
        return False
    return _wait_for_claude(console, choose, status, launch, wait_s, sleep)


def _popup(choose, title: str, text: str, rows: list, default):
    """A choice in an app's own pop-up window (input_request popup). The terminal never gets
    one: its status is a printed line."""
    return choose(title, text, rows, default, popup=True)


def _sign_in_result(choose, signed_in: bool, detail: str) -> None:
    """An app: the sign-in's outcome, and its error if there is one, stays in a pop-up until a
    button is pressed. Continue after a sign-in, Dismiss after a failure."""
    if choose is None or not _in_app():
        return
    if signed_in:
        text = f"Claude Code is signed in ({detail})."
        _popup(choose, "Signed in to Claude Code", text, [(_YES, "Continue")], _YES)
    else:
        text = f"{CLAUDE_NOT_SIGNED_IN} Error: {detail}"
        _popup(choose, "Claude Code sign-in failed", text, [(_QUIT, "Dismiss")], _QUIT)


def _wait_for_claude(console, choose, status, launch, wait_s, sleep) -> bool:
    """Open Claude Code's sign-in and wait for it. True once signed in."""
    if launch():
        console.print("Opened the Claude Code sign-in in a new window. Finish it there.")
    else:
        console.print(
            "Run [bold]claude auth login[/bold] in another terminal and finish the sign-in there."
        )
    console.print("[dim]Waiting here for Claude Code. Ctrl+C stops waiting.[/dim]")
    deadline = time.monotonic() + wait_s
    detail = "Claude Code did not answer"
    try:
        while time.monotonic() < deadline:
            sleep(CLAUDE_POLL_S)
            ok, detail = status()
            if ok:
                console.print("[green]Claude Code is signed in.[/green]")
                _sign_in_result(choose, True, detail)
                return True
    except KeyboardInterrupt:
        console.print("[dim]Stopped waiting.[/dim]")
        return False
    console.print("[red]Claude Code is still not signed in.[/red] Pick it again once it is.")
    _key_result(console, "claude", "refused", CLAUDE_NOT_SIGNED_IN)
    waited = f"{wait_s / 60:g} minutes" if wait_s >= 60 else f"{wait_s:g} seconds"
    _sign_in_result(choose, False, f"{detail} (waited {waited})")
    return False


_SIGN_IN = "sign_in"
_REPLACE = "replace"
_CHECK = "check"


def claude_status_text(signed_in: bool, detail: str, on: bool) -> str:
    """Claude's status: a printed line in the terminal, the text of an app's
    pop-up. From `claude auth status` and the saved use_claude; sentences, since an app's
    dialog joins lines."""
    from minni_code.llm import claudecli

    if detail == claudecli.INSTALL_HELP:
        said = (
            "Claude Code is not installed on this computer. Install it from "
            "https://claude.com/claude-code and sign in with claude auth login."
        )
    elif signed_in:
        said = f"Claude Code is installed and signed in ({detail})."
    elif detail == claudecli.LOGIN_HELP:
        said = "Claude Code is installed but not signed in."
    else:
        said = f"Claude Code is installed, but its sign-in could not be checked: {detail}"
    said += f" Your Claude subscription is {'on' if on else 'off'} in MinniCode."
    note = claudecli.billing_note()
    if note:
        said += f" {note}"
    return said


def _claude_on() -> bool:
    from minni_code.core import config as config_module

    return config_module._read_json(settings.USER_CONFIG_PATH).get("use_claude") is True


def claude_status(
    console: Console,
    choose: Chooser,
    status: Optional[Callable[[], tuple]] = None,
    launch: Optional[Callable[[], bool]] = None,
    wait_s: Optional[float] = None,
    sleep: Callable[[float], None] = time.sleep,
) -> bool:
    """The Claude choice of Add or change a key. The terminal prints the status and goes on
    (enable_claude). An app shows it in a pop-up with the next step: sign in, turn on,
    keep on or check again. True once the subscription is on; Close reports nothing."""
    from minni_code.llm import claudecli

    status = status or claudecli.login_status
    wait_s = claude_wait_s() if wait_s is None else wait_s
    ok, detail = status()
    text = claude_status_text(ok, detail, _claude_on())
    if not _in_app():
        console.print(f"[dim]Claude: {escape(text)}[/dim]")
        first = [(ok, detail)]  # enable_claude's first look is this one, not a second run

        def looked():
            return first.pop() if first else status()

        return enable_claude(console, choose, looked, launch, wait_s, sleep)
    launch = launch or claudecli.open_login_window
    console.print(f"Claude: {escape(text)}")  # the line stays in Settings after the pop-up
    for _ in range(MAX_ATTEMPTS + 2):  # Check again is a look, not a failed try
        if detail == claudecli.INSTALL_HELP:
            rows = [(_RETRY, "Check again")]
        elif not ok:
            rows = [(_SIGN_IN, "Open the Claude Code sign-in"), (_RETRY, "Check again")]
        elif _claude_on():
            rows = [(_YES, "Keep it on"), (_RETRY, "Check again")]
        else:
            rows = [(_YES, "Turn it on")]
        rows.append((_QUIT, "Close"))
        choice = _popup(choose, "Claude subscription", text, rows, rows[0][0])
        if choice == _RETRY:
            ok, detail = status()
            text = claude_status_text(ok, detail, _claude_on())
            continue
        if choice == _SIGN_IN:
            if not _wait_for_claude(console, choose, status, launch, wait_s, sleep):
                return False
            return enable_claude(console, None, status=status)
        if choice == _YES:
            return enable_claude(console, None, status=status)
        return False
    return False


# What each key's status adds after "is saved" in an app's pop-up. Check the saved key sends
# the saved key to its own provider, once.
_KEY_TERMS = {
    _OPENROUTER: (
        "A free key has 50 requests a day. Check the saved key asks OpenRouter whether it "
        "still accepts it, without spending a request."
    ),
    _NVIDIA: (
        "An NVIDIA key is free, about 40 requests a minute. Check the saved key asks NVIDIA "
        "for one token, to see whether it still accepts it."
    ),
    _ANTHROPIC: (
        "Anthropic bills your account for what Claude uses. Check the saved key asks Anthropic "
        "whether it still accepts it, which costs nothing."
    ),
}


# What a key gives, said while there is none yet.
_ABOUT = {
    _OPENROUTER: OPENROUTER_INTRO,
    _NVIDIA: NVIDIA_OFFER,
    _ANTHROPIC: ANTHROPIC_INTRO,
}


def _key_place(config_key: str) -> str:
    from minni_code.core import keys

    return (
        "your system's credential store" if keys.saved(config_key) else "MinniCode's settings file"
    )


def key_status_text(provider: str, key: str, place: str, terms: bool = True) -> str:
    """A key's status: whether one is saved, its end and where. Reading it never
    sends the key anywhere."""
    name = _PROVIDERS[provider][0]
    if not key:
        return f"No {name} key yet."
    end = f"ending {key[-4:]}" if len(key) >= 8 else "(short)"
    said = f"An {name} key is saved, {end}, in {place}."
    return f"{said} {_KEY_TERMS[provider]}" if terms else said


def key_status(
    console: Console,
    provider: str,
    choose: Chooser,
    ask_text: Texter,
    validate: Optional[Callable[[str], None]] = None,
    opener: Optional[Callable[[str], bool]] = None,
) -> Optional[str]:
    """The NVIDIA, OpenRouter or Anthropic choice of Add or change a key. The terminal prints the
    status and asks for the paste. An app shows it in a pop-up: paste, replace or check the
    saved key. The key saved now, or None when the person went back (nothing reported)."""
    name, _, config_key, validator = _PROVIDERS[provider]
    key = _saved_key(config_key)
    line = key_status_text(provider, key, _key_place(config_key) if key else "", terms=False)
    if not _in_app():
        console.print(f"[dim]{escape(line)}[/dim]")
        said: list = []
        for _ in range(MAX_ATTEMPTS):  # a refused key is asked again here, not from the menu
            pasted = _paste_and_save(console, provider, ask_text, validate, opener, said)
            opener = None
            if pasted is not None:
                return pasted or None
        return None
    console.print(escape(line))  # the line stays in Settings after the pop-up
    for _ in range(MAX_ATTEMPTS + 2):
        key = _saved_key(config_key)
        text = key_status_text(provider, key, _key_place(config_key) if key else "")
        if not key:
            text += " " + _words(_ABOUT[provider])
            rows = [(_PASTE, f"Paste my {name} key")]
        else:
            rows = [(_REPLACE, "Replace the key"), (_CHECK, "Check the saved key")]
        rows.append((_QUIT, "Close"))
        choice = _popup(choose, f"{name} key", text, rows, rows[0][0])
        if choice == _CHECK:
            if _check_saved(console, provider, key, validate or globals()[validator]):
                return key
            continue
        if choice not in (_PASTE, _REPLACE):
            return None
        pasted = None
        for _ in range(MAX_ATTEMPTS):  # a refused key is asked again here
            pasted = _paste_and_save(console, provider, ask_text, validate, opener)
            opener = None  # opened once; a retry keeps the same tab
            if pasted is not None:
                break
        if pasted:
            return pasted
        # back from the paste, or every paste refused: the pop-up again
    return None


def _check_saved(console, provider: str, key: str, validate) -> bool:
    """Ask the provider about the key already saved, once, on the person's choice."""
    name = _PROVIDERS[provider][0]
    source = extensions.keys()
    if source.owns(key):
        # A key source's key is for its own route alone, never the provider.
        text = source.not_checked(name)
        console.print(escape(text))
        _key_result(console, provider, "unchanged", text)
        return True
    console.print(f"Checking the saved key ending {key[-4:]} with {name}...")
    try:
        validate(key)
    except KeyValidationError as e:
        console.print(f"[red]{escape(str(e))}[/red] Replace the key to keep using {name}.")
        _key_result(console, provider, "refused", f"{e} Replace the key to keep using it.")
        return False
    text = f"{name} accepted the saved key. Nothing changed."
    console.print(f"[green]{escape(text)}[/green]")
    _key_result(console, provider, "unchanged", text)
    return True


START_LABELS = {
    "local": "A model on this computer",
    "claude": "Claude subscription",
    "openrouter": "OpenRouter (free, 50 requests a day)",
    "nvidia": "NVIDIA (free key)",
    "anthropic": "Anthropic (paid per use)",
    "pro": "MinniCode Pro (DeepSeek V4.1 Flash)",
}


def start_label(cfg, provider: str) -> str:
    """A provider as a choice, with the model it starts on: "OpenRouter" alone says too little."""
    from minni_code.core import config as config_module
    from minni_code.llm import model_names

    label = START_LABELS.get(provider, provider)
    if provider == "local" and getattr(cfg, "local_model", ""):
        label += f" ({cfg.local_model})"
    elif provider in config_module.KEY_PROVIDERS:
        name, _, terms = label.partition(" (")
        model = model_names.label(config_module.DEFAULT_MODELS[provider])
        label = f"{name}: {model} ({terms}"
    return label


def ask_start_choice(console: Console, cfg, choose: Optional[Chooser] = None) -> Optional[str]:
    """Once, when more than one provider is set up and no start choice is saved: which one
    every session starts on. Closing the question keeps the default and saves it, so it is
    never asked again; /settings, Start on, changes it. The saved provider, or None when
    nothing was asked."""
    from minni_code.core import config as config_module

    ready = config_module.available_of(cfg)
    if len(ready) < 2 or getattr(cfg, "start_provider", "") in ready:
        return None
    if choose is None:
        choose, _ = settings.pick_drivers(console)
    default = config_module.route_of(cfg)[0]
    picked = choose(
        "What should MinniCode start on?",
        "Every session starts here. /provider switches for one session; /settings, Start on, "
        "changes this later.",
        [(p, start_label(cfg, p)) for p in ready],
        default,
    )
    picked = picked if picked in ready else default
    settings.save_user_settings({"start_provider": picked})
    cfg.start_provider = picked
    cfg.provider, cfg.model = config_module.route_of(cfg)
    return picked


def _open_page(url: str) -> bool:
    """Open the key page in the user's browser and put the link on the clipboard. True when a
    browser took it. Best effort: a terminal with no browser just keeps the printed link."""
    import os

    from minni_code.cli import clipboard

    if os.environ.get("MINNICODE_NO_NOTICES"):
        return False  # tests and rigs never open a window
    clipboard.copy(url)
    try:
        return bool(webbrowser.open(url, new=2))
    except Exception:
        return False


def _paste_and_save(
    console: Console,
    provider: str,
    ask_text: Texter,
    validate: Optional[Callable[[str], None]],
    open_page: Optional[Callable[[str], None]] = None,
    said: Optional[list] = None,
) -> Optional[str]:
    """One paste: open the key page, ask, check, save. The key; "" when nothing was pasted
    (the person went back); None when the provider refused it. `said` holds why earlier pastes
    were refused: the newest opens the box, because a line printed under a full-screen box is
    not seen."""
    name, page, config_key, validator = _PROVIDERS[provider]
    default_validate = globals()[validator]
    if open_page is not None and open_page(page):
        console.print(f"[dim]Opened {escape(page)} in your browser; the link is copied too.[/dim]")
    # Hidden while pasted (otherwise the key stands in plain text on screen and in the
    # scrollback, where a screen share or recording would show it). Only its end is shown.
    title = f"Paste your {name} key"
    # A line-by-line prompt (settings.plain_text) comes right under the reason printed below,
    # so it is not said again there (no refusal twice in a row); a box,
    # full-screen or the app's, covers that line, so it opens with it.
    inline = getattr(ask_text, "inline", False) is True
    steps = _STEPS[provider] if inline else _after_refusal(said, _STEPS[provider])
    if not _in_app():
        steps += "\nEnter on its own goes back."
    if settings.takes_secret(ask_text):
        raw = ask_text(title, steps, "", secret=True)
    else:
        raw = ask_text(title, steps, "")
    if not (raw or "").strip() or raw.strip().lower() in _BACK_WORDS:
        return ""  # nothing, or a way out typed where a key goes (e.g. "q")
    key, problem = _key_in(provider, raw)
    from minni_code.core import keys

    if not problem and key == _saved_key(config_key):
        # Pasting the saved key again is reported as unchanged, not as a new save.
        text = f"That {name} key is already saved. Nothing changed."
        console.print(f"[yellow]{escape(text)}[/yellow]")
        _key_result(console, provider, "unchanged", text)
        return key
    from minni_code.core import keys as keys_module

    problem = problem or keys_module.format_problem(config_key, key)
    if not problem:  # only a key of the right shape is sent, so only then "Checking"
        console.print(f"Checking the key ending {key[-4:]} with {name}...")
    try:
        if problem:
            raise KeyValidationError(problem)
        (validate or default_validate)(key)
        where = keys.put(config_key, key)
    except (KeyValidationError, keys_module.KeyStoreError) as e:
        if said is not None:
            said.append(str(e))
        eventlog.record("error", f"{name} key not saved: {e}")
        console.print(f"[red]{escape(str(e))}[/red] Check the key and paste it again.")
        _key_result(console, provider, "refused", f"{e} The key was not saved.")
        return None
    console.print(f"[green]{name} key saved[/green] in {where}. MinniCode uses your own account.")
    note = keys.own_home_note()
    if note:
        console.print(f"[yellow]{escape(note)}[/yellow]")
    _key_result(console, provider, "saved", f"{name} key saved.")
    return key


def _key_in(provider: str, pasted: str) -> tuple[str, str]:
    """(the key in what was pasted, what is wrong with it or ""). The key alone, or the one key
    inside a "Bearer ..." line, quotes or a code sample."""
    text = pasted.strip()
    start = _KEY_STARTS[provider]
    alone = not re.search(r"[\s\"']", text)
    if alone and (text.startswith(start) or start not in text):
        return text, ""  # a key as it is, or one word the check itself refuses
    from minni_code.core import keys

    found = keys.find_in(_PROVIDERS[provider][2], text)
    if len(found) == 1:
        return found[0], ""
    name = _PROVIDERS[provider][0]
    if found:
        return text, f"That text holds more than one {name} key. Paste only the one to use."
    return text, f"There is no {name} key in that text. A key starts with {start}."


def _after_refusal(said: Optional[list], text: str) -> str:
    """A box's text, opened by why the last paste was not saved."""
    return f"Not saved: {said[-1]}\n\n{text}" if said else text


def _saved_key(config_key: str) -> str:
    """The key saved now: the credential store's, else config.json's (no store answers)."""
    from minni_code.core import config as config_module
    from minni_code.core import keys

    stored = keys.get(config_key)
    if stored:
        return stored
    value = config_module._read_json(settings.USER_CONFIG_PATH).get(config_key)
    return value if isinstance(value, str) else ""


PRO_ON = "Sessions start on MinniCode Pro, on DeepSeek V4.1 Flash. /model picks another Pro model."
# An app: no session is open to type /model in, and its menu has no Pro models.
PRO_ON_APP = "Sessions start on MinniCode Pro, on DeepSeek V4.1 Flash."
PRO_ALREADY_ON = "Sessions already start on MinniCode Pro. Nothing changed."
PRO_IS_ON = "Sessions start on MinniCode Pro."
# "billing" may be in a project's name, so a report to Minni must not keep it (reports.py).
# not report words
PRO_BILLING_ROW = "Manage billing on minniai.com"
PRO_BILLING_OPENED = "minniai.com is open in your browser. Manage your plan there."
PRO_BILLING_ADDRESS = "No browser opened here. Open this address to manage your plan:\n{url}"
PRO_ENDING = "Your MinniCode Pro plan is cancelled."
PRO_ENDING_ON = "Your MinniCode Pro plan is cancelled. It works until {day}."


PRO_SUBSCRIBE = (
    f"You are signed in as {{email}}. MinniCode Pro is {PRO_PRICE}. You pay for it on minniai.com, "
    "signed in there with the same account."
)
PRO_OPENED = (
    "minniai.com is open in your browser. Subscribe there, then come back here and pick "
    '"I have paid".'
)
PRO_ADDRESS = (
    "No browser opened here. Open this address to subscribe, then come back and pick "
    '"I have paid":\n{url}'
)
PRO_NOT_YET = (
    "minniai.com does not show MinniCode Pro on this account yet. If you just paid, wait a few "
    "seconds and check again."
)
PRO_NOW_ON = "Your account is on MinniCode Pro."


def pro_plan_ready(console, choose, refused=None) -> bool:
    """True once the signed-in account is on MinniCode Pro (llm/pro.plan), so it may become the
    start (a person with no plan is never told "Sessions start on MinniCode Pro"). With no plan: the
    way to the website to pay, and the check again after. Anything else is said, `refused` hears it
    too, and nothing changes."""
    from minni_code import account
    from minni_code.llm import pro

    stop = {pro.LATE: pro.PAST_DUE, pro.CLOSED: pro.NOT_OPEN}
    note, current, check, asked = "", "subscribe", True, False
    while True:
        if check:
            try:
                plan, words = pro.plan(), ""
            except pro.NoAnswer as e:
                plan, words = None, str(e)
            if plan == pro.ON:
                if asked:
                    console.print(PRO_NOW_ON)
                return True
            if plan in stop or (plan is None and not asked):
                words = _words(stop.get(plan, words))
                console.print(escape(words))
                if refused:
                    refused(words)
                return False
            note = words or (PRO_NOT_YET if asked else "")
        text = PRO_SUBSCRIBE.format(email=account.email())
        choice = choose(
            "MinniCode Pro",
            f"{text}\n{note}" if note else text,
            [
                ("subscribe", "Subscribe on minniai.com"),
                ("paid", "I have paid (check again)"),
                ("back", "Back"),
            ],
            current,
        )
        asked, check = True, choice == "paid"
        if choice == "subscribe":
            url = pro.subscribe_url()
            note = PRO_OPENED if account._open_browser(url) else PRO_ADDRESS.format(url=url)
            current = "paid"
        elif choice != "paid":
            return False


def pro_ending(day: str) -> str:
    return PRO_ENDING_ON.format(day=day) if day else PRO_ENDING


def pro_card(choose, text: str, rows: list, current, billing: tuple, **kind):
    """The card of a MinniCode Pro that is already on. A person who pays also gets the way to
    their account on the website, above the last row (the app does not name cancelling; the
    help says how). A cancelled plan says until when it works. The choice, once
    it is not billing."""
    from minni_code import account
    from minni_code.llm import pro

    state, day = billing
    note = pro_ending(day) if state == pro.ENDING else ""
    if state in (pro.PAYING, pro.LATE):
        rows = [*rows[:-1], ("account", PRO_BILLING_ROW), rows[-1]]
    while True:
        picked = choose("MinniCode Pro", f"{text}\n{note}" if note else text, rows, current, **kind)
        if picked != "account":
            return picked
        url = pro.account_url()
        opened = account._open_browser(url)
        note = PRO_BILLING_OPENED if opened else PRO_BILLING_ADDRESS.format(url=url)


def choose_pro(console, choose) -> bool:
    """MinniCode Pro as what sessions start on (llm/pro.py): it needs the minniai.com sign-in and
    the plan, which is paid on the website. True when it is now the start."""
    from minni_code import account
    from minni_code.core import config as config_module
    from minni_code.llm import pro

    if not account.saved():
        console.print(pro.SIGN_IN)
        _key_result(console, _PRO, "refused", pro.SIGN_IN)
        return False
    on = config_module._read_json(settings.USER_CONFIG_PATH).get("start_provider") == _PRO
    billing = pro.billing() if on else (pro.OTHER, "")
    if billing[0] in (pro.PAYING, pro.LATE):
        text = pro.PAST_DUE if billing[0] == pro.LATE else PRO_IS_ON
        console.print(escape(text))  # the line stays in Settings after the pop-up
        kind = {"popup": True} if _in_app() else {}
        pro_card(choose, text, [(_QUIT, "Close")], _QUIT, billing, **kind)
        return True
    if not pro_plan_ready(console, choose, lambda t: _key_result(console, _PRO, "refused", t)):
        return False
    if on:
        said = PRO_ALREADY_ON
        if billing[0] == pro.ENDING:
            said = f"{said} {pro_ending(billing[1])}"
        console.print(said)
        _key_result(console, _PRO, "unchanged", said)
        return True
    settings.save_user_settings({"start_provider": _PRO})
    said = PRO_ON_APP if _in_app() else PRO_ON
    console.print(said)
    _key_result(console, _PRO, "saved", said)
    return True


def _key_result(console, provider: str, outcome: str, text: str) -> None:
    """An app's lasting word on a pasted key (saved, refused or already added): the notes go when
    the dialog closes, this stays until dismissed. Only the control agent's console asks for it
    (`key_results`); a terminal has already printed the same line. Never the key itself."""
    if getattr(console, "key_results", False) is True:
        console.emit("key_result", provider=provider, outcome=outcome, text=text)


def _drivers(console, choose, ask_text):
    """The dialog drivers, plus the page opener: the real browser only in a real
    session (drivers not injected), so tests and scripts never open one."""
    _passed.remote = getattr(choose, "remote", False) is True
    opener = _open_page if choose is None and ask_text is None else None
    if choose is None or ask_text is None:
        default_choose, default_text = settings.pick_drivers(console)
        choose = choose or default_choose
        ask_text = ask_text or default_text
    return choose, ask_text, opener


def ask_for_openrouter_key(
    console: Console,
    choose: Optional[Chooser] = None,
    ask_text: Optional[Texter] = None,
    validate: Optional[Callable[[str], None]] = None,
    title: str = "OpenRouter key needed",
    intro: str = "",
    leave: str = "",
) -> Optional[str]:
    """Ask for an OpenRouter key until a valid one is pasted, the person quits, or
    MAX_ATTEMPTS pastes fail. Saves and returns the key, or None."""
    return _ask_one(
        console, _OPENROUTER, choose, ask_text, validate, title, intro or OPENROUTER_INTRO, leave
    )


def ask_for_nvidia_key(
    console: Console,
    choose: Optional[Chooser] = None,
    ask_text: Optional[Texter] = None,
    validate: Optional[Callable[[str], None]] = None,
    title: str = "NVIDIA key",
    intro: str = "",
    leave: str = "",
) -> Optional[str]:
    """Same as ask_for_openrouter_key, for the NVIDIA key."""
    return _ask_one(
        console, _NVIDIA, choose, ask_text, validate, title, intro or _words(NVIDIA_OFFER), leave
    )


def ask_for_anthropic_key(
    console: Console,
    choose: Optional[Chooser] = None,
    ask_text: Optional[Texter] = None,
    validate: Optional[Callable[[str], None]] = None,
    title: str = "Anthropic key",
    intro: str = "",
    leave: str = "",
) -> Optional[str]:
    """Same as ask_for_openrouter_key, for the Anthropic key."""
    return _ask_one(
        console, _ANTHROPIC, choose, ask_text, validate, title, intro or ANTHROPIC_INTRO, leave
    )


def _ask_one(
    console, provider, choose, ask_text, validate, title, intro, leave: str = ""
) -> Optional[str]:
    choose, ask_text, opener = _drivers(console, choose, ask_text)
    name = _PROVIDERS[provider][0]
    thing = "key"
    said: list = []
    for _ in range(MAX_ATTEMPTS):
        text = _after_refusal(said, intro)
        choice = choose(
            title,
            text,
            [(_PASTE, f"Paste my {name} {thing}"), (_QUIT, leave or _quit_label())],
            _PASTE,
        )
        if choice != _PASTE:
            return None
        key = _paste_and_save(console, provider, ask_text, validate, opener, said)
        opener = None  # opened once; a retry keeps the same tab
        if key:
            return key
    console.print(f"[red]No working key yet.[/red] {MISSING_KEY_HELP}")
    return None


def _default_probe(port: int) -> Optional[list]:
    """The model ids a server on 127.0.0.1:`port` offers, or None when nothing answers."""
    import httpx

    from minni_code.llm import providers

    try:
        with httpx.Client() as http:
            return providers.list_models(
                http, providers.local_spec(port), timeout=providers.LOCAL_CONNECT_TIMEOUT_S
            )
    except (httpx.HTTPError, providers.ProviderHTTPError, ValueError, AttributeError):
        return None


def setup_local(
    console: Console,
    choose: Optional[Chooser] = None,
    ask_text: Optional[Texter] = None,
    probe: Optional[Callable[[int], Optional[list]]] = None,
    machine=None,
) -> Optional[tuple]:
    """Find a model server on this computer, pick its model, save both. (port, model), or
    None when the person goes back. Only 127.0.0.1 is ever asked.

    With nothing installed yet, `machine` (local_setup.Machine) does the rest on a choice:
    installs Ollama, starts it, downloads a model that fits the computer. A caller that passes
    its own `probe` (a test) gets no machine unless it passes one too."""
    from minni_code.install import local_setup
    from minni_code.llm.providers import LOCAL_SERVERS, check_port

    choose, ask_text, opener = _drivers(console, choose, ask_text)
    if machine is None and probe is None:
        machine = local_setup.this_machine()
    probe = probe or _default_probe
    started = False
    # Installing, starting and downloading are steps forward, not failed tries.
    for _ in range(MAX_ATTEMPTS + (3 if machine else 0)):
        found = [(port, name, probe(port)) for port, name in LOCAL_SERVERS]
        found = [(port, name, models) for port, name, models in found if models is not None]
        if machine and not found and not started:
            path = machine.find_ollama()
            if path:
                started = True  # once: a server that will not start is not started again
                console.print("[dim]Ollama is installed but not running. Starting it...[/dim]")
                if machine.start(path):
                    continue
                console.print(f"[red]{LOCAL_NO_START}[/red]")
        rows = [
            ((port, model), f"{model}   ({name}, port {port})")
            for port, name, models in found
            for model in models
            # MinniCode's own 32k copies stay out of the list: picking a model uses its copy.
            if not (machine and model.startswith(local_setup.COPY_PREFIX))
        ]
        offer, wanted = None, None
        if machine:
            ollama = next((m for port, _, m in found if port == local_setup.OLLAMA_PORT), None)
            if ollama is not None:
                wanted = machine.recommended()
                if not {wanted[0], local_setup.copy_name(wanted[0])} & set(ollama):
                    label = f"Download {wanted[0]} for me ({wanted[1]:g} GB: {wanted[2]})"
                    offer = (_PULL, label)
            elif not found and not machine.find_ollama():
                label = (
                    "Install Ollama for me"
                    if machine.has_winget()
                    else "Open the Ollama download page"
                )
                offer = (_INSTALL, label)
        if found and not rows and offer is None:
            console.print(LOCAL_NO_MODELS.format(port=found[0][0]))
        if rows:
            note = LOCAL_INTRO
        elif offer and offer[0] == _INSTALL:
            note = LOCAL_NEEDS_OLLAMA
        elif offer:
            note = LOCAL_NEEDS_MODEL
        else:
            note = LOCAL_NO_SERVER
        if offer:
            rows.append(offer)
        rows += [(_PORT, "My server listens on another port"), (_RETRY, "Look again")]
        choice = choose("A model on this computer", note, rows + [(_QUIT, "Back")], rows[0][0])
        if choice in (None, _QUIT):
            return None
        if choice == _RETRY:
            continue
        if choice == _INSTALL:
            _install_ollama(console, choose, machine, opener)
            continue
        if choice == _PULL:
            model = _download_model(console, machine, wanted[0], wanted[1])
            if model is None:
                continue
            choice = (local_setup.OLLAMA_PORT, model)
        if choice == _PORT:
            raw = (
                ask_text(
                    "Port",
                    "Your server's port at 127.0.0.1 (Ollama uses 11434, LM Studio 1234)",
                    "",
                )
                or ""
            )
            if not raw.strip():
                continue
            try:
                port = check_port(int(raw.strip()))
            except ValueError:
                console.print(f"[red]{escape(raw.strip())} is not a port number.[/red]")
                continue
            models = probe(port)
            if models is None:
                console.print(f"[red]Nothing answered at 127.0.0.1:{port}.[/red]")
                continue
            if not models:
                console.print(LOCAL_NO_MODELS.format(port=port))
                continue
            choice = choose(
                f"Model on port {port}",
                LOCAL_INTRO,
                [((port, m), m) for m in models] + [(_QUIT, "Back")],
                (port, models[0]),
            )
            if choice in (None, _QUIT):
                return None
        port, model = choice
        if machine and port == local_setup.OLLAMA_PORT:
            # Ollama gives a model 4k of context on most computers; the copy has 32k, so
            # the person has nothing to set. Making it again is harmless and takes a moment.
            model = machine.make_copy(model) or model
        from minni_code.core import config as config_module

        before = config_module._read_json(settings.USER_CONFIG_PATH)
        if before.get("local_port") == port and before.get("local_model") == model:
            text = LOCAL_ALREADY.format(model=model, port=port)
            console.print(f"[yellow]{escape(text)}[/yellow]")
            _key_result(console, "local", "unchanged", text)
            return port, model
        settings.save_user_settings({"local_port": port, "local_model": model})
        _key_result(console, "local", "saved", LOCAL_ON.format(model=model, port=port))
        console.print(
            f"[green]Local model saved:[/green] {escape(model)} at 127.0.0.1:{port}. "
            + _words(
                "MinniCode starts on it; the cloud is never used for it unless you turn that on "
                "in /settings."
            )
        )
        if not model.startswith(local_setup.COPY_PREFIX):  # MinniCode's copy has its 32k
            console.print(LOCAL_CONTEXT_TIP)
        return port, model
    _key_result(console, "local", "refused", LOCAL_NOT_SET_UP)
    return None


LOCAL_ON = "Local model saved: {model} at 127.0.0.1:{port}."
LOCAL_ALREADY = "That local model is already set up ({model}, port {port}). Nothing changed."
LOCAL_NOT_SET_UP = (
    "No local model was set up: no model server answered on this computer after a few tries. "
    "Start Ollama or LM Studio, then pick it again."
)


def _install_ollama(console: Console, choose: Chooser, machine, opener) -> None:
    """Get Ollama onto the computer: winget after a yes on Windows, the download page
    elsewhere. The menu looks again afterwards either way."""
    from minni_code.install import local_setup

    if not machine.has_winget():
        if opener is not None:
            opener(local_setup.DOWNLOAD_PAGE)
        console.print(
            f"Get Ollama at {local_setup.DOWNLOAD_PAGE} and install it. "
            "Then choose Look again: MinniCode starts it and offers a model."
        )
        return
    sure = choose(
        "Install Ollama",
        "MinniCode will run this Windows command: winget install Ollama.Ollama. Windows "
        "downloads Ollama from its publisher and installs it for your account. It is free "
        "and takes a few minutes.",
        [(_YES, "Yes, install it"), (_QUIT, "Back")],
        _QUIT,
    )
    if sure != _YES:
        return
    console.print("[dim]Installing Ollama. This takes a few minutes...[/dim]")
    worked, said = machine.install()
    if worked:
        console.print(f"[green]{escape(said)}[/green]")
    else:
        console.print(
            f"[red]{escape(said)}[/red] You can install it yourself from "
            f"{local_setup.DOWNLOAD_PAGE}, then choose Look again."
        )


def _download_model(console: Console, machine, model: str, gigabytes: float) -> Optional[str]:
    """Have Ollama download `model`. The model, or None when the download did not finish."""
    console.print(
        f"[dim]Downloading {escape(model)} ({gigabytes:g} GB) through Ollama. "
        "This can take a while; nothing else is needed from you.[/dim]"
    )
    worked, why = machine.pull(model, lambda step: console.print(f"[dim]  {escape(step)}[/dim]"))
    if not worked:
        console.print(
            f"[red]The download did not finish: {escape(why)}[/red] "
            "Choose it again to carry on where it stopped."
        )
        return None
    return model  # setup_local makes the 32k copy, as for any Ollama model picked


def ask_for_keys(
    console: Console,
    choose: Optional[Chooser] = None,
    ask_text: Optional[Texter] = None,
    validators: Optional[dict] = None,
    probe: Optional[Callable[[int], Optional[list]]] = None,
) -> dict:
    """First launch with no key: NVIDIA first, OpenRouter second, at least one
    required. After one is saved, the other is offered once as optional. Returns
    {"nvidia": key, "openrouter": key} with whatever was saved (empty: quit). An Anthropic key
    is enough by itself: no other provider ever stands in for it."""
    choose, ask_text, opener = _drivers(console, choose, ask_text)
    validators = validators or {}
    saved: dict = {}
    opened: set = set()
    for _ in range(MAX_ATTEMPTS):
        choice = choose(
            "Pick the model MinniCode runs on",
            _words(INTRO),
            [*key_options(), (_QUIT, _quit_label())],
            _NVIDIA,
        )
        if choice == _CLAUDE:
            if claude_status(console, choose):
                return {"claude": "1"}
            if _in_app():
                continue  # An app: the pop-up was closed, the menu again
            return saved
        if choice == _PRO:
            if choose_pro(console, choose):
                from minni_code.llm import pro

                return {"pro": pro.DEFAULT_MODEL}
            if _in_app():
                continue
            return saved
        if choice == _LOCAL:
            local = setup_local(console, choose, ask_text, probe)
            if local:
                return {"local": local}  # no cloud key offered: the point is to stay local
            continue
        if choice not in _PROVIDERS:
            return saved
        page = None if choice in opened else opener
        key = key_status(console, choice, choose, ask_text, validators.get(choice), page)
        opened.add(choice)
        if key:
            saved[choice] = key
            break
    else:
        console.print(f"[red]No working key yet.[/red] {MISSING_KEY_HELP}")
        return saved
    if _ANTHROPIC in saved:
        return saved
    other = _OPENROUTER if _NVIDIA in saved else _NVIDIA
    name = _PROVIDERS[other][0]
    note = (
        "Optional: an OpenRouter key is the backup when NVIDIA is busy."
        if other == _OPENROUTER
        else _words(NVIDIA_OFFER)
    )
    if (
        choose(f"Add {name} too?", note, [(_PASTE, f"Paste my {name} key"), (_SKIP, "Skip")], _SKIP)
        == _PASTE
    ):
        key = _paste_and_save(console, other, ask_text, validators.get(other), opener)
        if key:
            saved[other] = key
    return saved


def offer_nvidia_once(
    console: Console,
    choose: Optional[Chooser] = None,
    ask_text: Optional[Texter] = None,
    validate: Optional[Callable[[str], None]] = None,
) -> Optional[str]:
    """For a user who has only an OpenRouter key: offer NVIDIA one time, ever.
    Whatever they answer, it is not asked again (nvidia_offer_done)."""
    choose, ask_text, opener = _drivers(console, choose, ask_text)
    settings.save_user_settings({"nvidia_offer_done": True})
    if (
        choose(
            "Add an NVIDIA key?",
            _words(NVIDIA_OFFER),
            [(_PASTE, "Paste my NVIDIA key"), (_SKIP, "Not now")],
            _SKIP,
        )
        != _PASTE
    ):
        return None
    return _paste_and_save(console, _NVIDIA, ask_text, validate, opener)
