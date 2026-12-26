"""
The Models screen: every way MinniCode reaches a model, on one screen, each with its status and
one action.

Rows: an NVIDIA key, an OpenRouter key, an Anthropic key, Claude (the person's plan, through
Claude Code; only while config.CLAUDE_PLAN is on), a model on this computer; then what sessions
start on, the model for this session (in a session only), and the way out. Picking a row runs that
option's own flow (onboarding.py) and comes back to the screen with what happened in its first line,
because a line printed under a full-screen box is not seen.

Shown at the first launch until something is set up (__main__.require_a_key), from /models, and
as the Provider group of the terminal's /settings. Nothing is chosen for the person: Claude is
offered when it is there, never turned on by itself. The first option set up becomes what
sessions start on, until the Start on row changes it.

Reading the screen sends nothing anywhere and reads no key: a saved key is known by its name
alone (keys.saved), so macOS does not ask. Only `claude auth status` runs, once per visit and
again after the Claude row.
"""

from __future__ import annotations

import types
from typing import Callable, Optional

from rich.console import Console
from rich.markup import escape

from minni_code import extensions
from minni_code.cli import onboarding, settings
from minni_code.cli.settings import Chooser, Texter
from minni_code.core import claude_host
from minni_code.core import config as config_module
from minni_code.llm.pro import PRICE as PRO_PRICE

TITLE = "Models"
INTRO = (
    "How MinniCode reaches a model. Pick a row to set it up or change it. Keys stay on this "
    "computer and go only to their own provider."
)
FIRST_INTRO = (
    "MinniCode needs one of these to run. NVIDIA and OpenRouter keys are free and take about a "
    "minute: NVIDIA allows about 40 requests a minute, OpenRouter 50 a day. An Anthropic key runs "
    "Claude, paid per use. Keys stay on this computer and go only to their own provider."
)

_DONE = "done"
QUIT = "quit"  # in run()'s answer: the person left the first launch's card with q
QUIT_NOTE = "Saved. Run minnicode again to start."
_START = "start"
_MODEL = "model"
KEY_ROWS = config_module.KEY_PROVIDERS
OPTION_ROWS = ("nvidia", "openrouter", "anthropic", "claude", "local", "pro")

_NAMES = {
    "nvidia": "NVIDIA",
    "openrouter": "OpenRouter",
    "anthropic": "Anthropic",
    "claude": "Claude",
    "local": "This computer",
    "pro": "MinniCode Pro",
}
SHORT = {
    "nvidia": "NVIDIA",
    "openrouter": "OpenRouter",
    "anthropic": "Anthropic",
    "claude": "Claude",
    "local": "this computer",
    "pro": "MinniCode Pro",
}
_FREE = {"nvidia": "Add free key", "openrouter": "Add free key", "anthropic": "Add key"}

# What Claude Code on this computer answered (claude_state).
ON, READY, SIGNED_OUT, MISSING, UNKNOWN = "on", "ready", "signed_out", "missing", "unknown"
CLAUDE_PAGE = "https://claude.com/claude-code"
CLAUDE_MISSING = (
    "Claude Code is not installed on this computer. To run MinniCode on your Claude "
    f"subscription, install it from {CLAUDE_PAGE}, sign in to it, then pick Claude here again: "
    "it connects in one step. MinniCode never sees your Claude login."
)
CLAUDE_CONNECTED = (
    "MinniCode runs the Claude Code on this computer, with its tools off, so Claude is only the "
    "model. It counts against your Claude plan's usage limits."
)


PRO_ABOUT = (
    "MinniCode Pro runs Kimi K3.1 Pro, DeepSeek V4 Pro and DeepSeek V4.1 Flash with no key of your "
    f"own, for {PRO_PRICE}. Your prompts go through Minni AI's LLMService to the model; Minni "
    "keeps usage counts and cost only, never your prompts."
)
PRO_SIGN_IN = "MinniCode Pro uses your minniai.com account. Sign in first."
PRO_PICK = "Which Pro model this session runs on. New sessions start on DeepSeek V4.1 Flash."

FROM_CLAUDE_CODE = (
    "Opened from Claude Code: Enter connects your Claude subscription, which is signed in here."
)


def _claude_status() -> tuple:
    """`claude auth status`, looked up when called (tests replace it: a test machine may have
    Claude Code signed in)."""
    from minni_code.llm import claudecli

    return claudecli.login_status()


def claude_state(status: Callable[[], tuple], cfg) -> tuple[str, str]:
    """(ON, READY, SIGNED_OUT, MISSING or UNKNOWN, Claude Code's own detail). ON is the saved
    choice; it is said only while Claude Code is still signed in."""
    from minni_code.llm import claudecli

    if not config_module.CLAUDE_PLAN:
        return MISSING, claudecli.INSTALL_HELP  # no row shows it, so Claude Code is not asked
    try:
        ok, detail = status()
    except Exception as e:  # noqa: BLE001 - a status that fails is a row that says so
        return UNKNOWN, str(e)
    if ok:
        return (ON if getattr(cfg, "use_claude", False) else READY), detail
    if detail == claudecli.INSTALL_HELP:
        return MISSING, detail
    if detail == claudecli.LOGIN_HELP:
        return SIGNED_OUT, detail
    return UNKNOWN, detail


def _row(name: str, status: str, action: str) -> str:
    # Narrow enough for the setup card's numbered rows with "(Enter)" after one (76 wide: the
    # longest row, "This computer", "not set up" and "Set up (no key)", is 70 with both).
    # Wide enough for a key source's status, 21 letters, and two spaces: at 19 one runs into its
    # action.
    return f"{name:<15}{status:<23}{action}"


def pro_is_on(cfg) -> bool:
    return config_module.route_of(cfg)[0] == "pro" or getattr(cfg, "provider", "") == "pro"


def option_label(cfg, provider: str, claude: tuple[str, str]) -> str:
    """One option's row: its name, its status and what Enter does there."""
    name = _NAMES[provider]
    if provider in KEY_ROWS:
        key = getattr(cfg, f"{provider}_api_key", "")
        if f"{provider}_api_key" in config_module.plugged_keys(cfg):
            # A key source's, not the person's: no part of it is shown.
            return _row(name, extensions.keys().key_status, "Change")
        if not config_module._has(cfg, provider):
            return _row(name, "not set up", _FREE[provider])
        status = f"key ...{key[-4:]}" if len(key) >= 8 else "key saved"
        return _row(name, status, "Change")
    if provider == "claude":
        state = claude[0]
        if state == ON:
            return _row(name, "connected", "Change")
        if state == READY:
            return _row(name, "found, signed in", "Connect")
        if state == SIGNED_OUT:
            return _row(name, "found, signed out", "Sign in")
        if state == MISSING:
            return _row(name, "not installed", "How to get it")
        return _row(name, "found, not working", "Check again")
    if provider == "pro":
        if pro_is_on(cfg):
            return _row(name, "on", "Change")  # the model is on the Model row
        return _row(name, PRO_PRICE, "Set up")
    if getattr(cfg, "local_port", 0) and getattr(cfg, "local_model", ""):
        model = cfg.local_model if len(cfg.local_model) <= 17 else cfg.local_model[:16] + "~"
        return _row(name, model, "Change")
    return _row(name, "not set up", "Set up (no key)")


def start_row(cfg) -> str:
    ready = config_module.available_of(cfg)
    if not ready:
        return "Start on       (set one up above first)"
    label = onboarding.start_label(cfg, config_module.route_of(cfg)[0])
    return "Start on       " + label.split(" (")[0]  # the terms are on the option's own row


def rows_of(cfg, claude: tuple[str, str], in_session: bool, first_run: bool) -> list:
    offered = [p for p in OPTION_ROWS if p != "claude" or config_module.CLAUDE_PLAN]
    rows = [(p, option_label(cfg, p, claude)) for p in offered]
    ready = bool(config_module.available_of(cfg))
    if ready or not first_run:
        rows.append((_START, start_row(cfg)))
    if in_session:
        rows.append((_MODEL, f"Model          {cfg.model or 'provider default'} (this session)"))
    if first_run:
        rows.append((_DONE, "Start MinniCode" if ready else "Quit"))
    else:
        rows.append((_DONE, "Done"))
    return rows


class _Visit:
    """One visit of the screen: the drivers, the config, the live session if there is one, and
    what was set up so far (run's return value)."""

    def __init__(self, console, cfg, choose, ask_text, state, validators, claude, probe, opener):
        self.console, self.cfg, self.state = console, cfg, state
        self.choose, self.ask_text = choose, ask_text
        self.validators = validators or {}
        self.claude_status = claude
        self.probe = probe
        self.opener = opener
        self.opened: set = set()
        self.got: dict = {}

    @property
    def client(self):
        return getattr(self.state, "client", None) if self.state is not None else None

    def _became_ready(self, provider: str, before: list) -> None:
        """The first option set up is what sessions start on, until changed on the screen. With
        others set up before and no saved choice, what they started on stays."""
        cfg = self.cfg
        ready = config_module.available_of(cfg)
        if getattr(cfg, "start_provider", "") in ready:
            if cfg.start_provider != provider:
                self.console.print(
                    f"Sessions still start on {SHORT[cfg.start_provider]}; Start on changes that."
                )
            return
        start = before[0] if before else provider  # what route_of picked before
        cfg.start_provider = start
        settings.save_user_settings({"start_provider": start})
        if start != provider:
            self.console.print(f"Sessions still start on {SHORT[start]}; Start on changes that.")
        if self.state is not None and start == provider:
            settings._use_now(self.state, provider)

    def _key(self, provider: str) -> None:
        from minni_code.core import keys

        cfg = self.cfg
        name, _, config_key, _ = onboarding._PROVIDERS[provider]
        if config_module._has(cfg, provider):
            choice = self.choose(
                f"{name} key",
                f"An {name} key is saved on this computer. Replacing it checks the new one with "
                f"{name} first; removing it forgets it here.",
                [("replace", "Replace the key"), ("remove", "Remove the key"), ("back", "Back")],
                "back",
            )
            if choice == "remove":
                self._remove_key(provider, keys)
            if choice != "replace":
                return
        before = config_module.available_of(cfg)
        page = None if provider in self.opened else self.opener
        self.opened.add(provider)
        key = onboarding.key_status(
            self.console, provider, self.choose, self.ask_text, self.validators.get(provider), page
        )
        if not key:
            return
        setattr(cfg, config_key, key)
        setattr(cfg, f"{provider}_saved", True)
        if self.client is not None and hasattr(self.client, f"set_{config_key}"):
            getattr(self.client, f"set_{config_key}")(key)
        self.got[provider] = key
        self._became_ready(provider, before)

    def _remove_key(self, provider: str, keys) -> None:
        cfg = self.cfg
        name, _, config_key, _ = onboarding._PROVIDERS[provider]
        keys.delete(config_key)
        setattr(cfg, config_key, "")
        setattr(cfg, f"{provider}_saved", False)
        if self.client is not None and hasattr(self.client, f"set_{config_key}"):
            getattr(self.client, f"set_{config_key}")("")
        self.got.pop(provider, None)
        self._forget_start(provider)
        self.console.print(f"{name} key removed from this computer.")

    def _forget_start(self, provider: str) -> None:
        """An option that is gone is no longer the start, and the session moves off it."""
        cfg = self.cfg
        if getattr(cfg, "start_provider", "") == provider:
            cfg.start_provider = ""
            settings.save_user_settings({"start_provider": None})
        if self.state is not None and cfg.provider == provider:
            cfg.provider, cfg.model = config_module.route_of(cfg)
            settings._mark_switch(self.state, cfg.provider, cfg.model)

    def _claude(self, claude: tuple[str, str]) -> None:
        cfg = self.cfg
        state, detail = claude
        if state == MISSING:
            choice = self.choose(
                "Claude",
                CLAUDE_MISSING,
                [("open", "Open the Claude Code page"), ("check", "Check again"), ("back", "Back")],
                "open",
            )
            if choice == "open":
                if self.opener is not None and self.opener(CLAUDE_PAGE):
                    self.console.print(f"Opened {CLAUDE_PAGE} in your browser.")
                else:
                    self.console.print(f"Claude Code: {CLAUDE_PAGE}")
            return
        if state == UNKNOWN:
            # Found but not answering (e.g. a broken second install on PATH says "Exec format
            # error"): what it said, and what to do.
            why = detail.removeprefix("Could not check Claude's sign-in: ")
            self.console.print(
                f"Claude Code was found but did not answer ({escape(why)}). Reinstall it from "
                f"{CLAUDE_PAGE}, then pick Claude again."
            )
            return
        if state == ON:
            others = [p for p in config_module.available_of(cfg) if p != "claude"]
            rows = []
            if self.state is not None and cfg.provider != "claude":
                rows.append(("use", "Use Claude for this session"))
            if others:
                rows.append(("off", "Disconnect Claude"))
            rows.append(("back", "Back"))
            choice = self.choose(
                "Claude", f"Connected ({detail}). {CLAUDE_CONNECTED}", rows, rows[0][0]
            )
            if choice == "use":
                settings._switch_to_claude(self.state)
            elif choice == "off":
                cfg.use_claude = False
                settings.save_user_settings({"use_claude": None})
                self.got.pop("claude", None)
                self._forget_start("claude")
                self.console.print("Claude disconnected. Your Claude Code sign-in is untouched.")
            return
        before = config_module.available_of(cfg)
        if state == READY:
            ok = onboarding.enable_claude(self.console, None, status=lambda: (True, detail))
        else:  # signed out: Claude Code's own sign-in in its own window, waited for here
            ok = onboarding.enable_claude(self.console, self.choose, status=self.claude_status)
        if ok:
            cfg.use_claude = True
            self.got["claude"] = "1"
            self._became_ready("claude", before)

    def _local(self) -> None:
        from minni_code.core.config import local_of

        cfg = self.cfg
        if cfg.local_port and cfg.local_model:
            fallback = "on" if cfg.local_cloud_fallback else "off"
            choice = self.choose(
                "Model on this computer",
                f"{cfg.local_model} at 127.0.0.1:{cfg.local_port}. Nothing you send leaves this "
                "computer unless the cloud fallback is on.",
                [
                    ("change", "Pick another model or server"),
                    ("fallback", f"Use my cloud keys when it fails: {fallback}"),
                    ("remove", "Stop using a local model"),
                    ("back", "Back"),
                ],
                "change",
            )
            if choice == "fallback":
                cfg.local_cloud_fallback = not cfg.local_cloud_fallback
                settings.save_user_settings({"local_cloud_fallback": cfg.local_cloud_fallback})
                if self.client is not None and hasattr(self.client, "set_local"):
                    self.client.set_local(local_of(cfg))
                self.console.print(
                    "A failing local model now moves on to your cloud keys."
                    if cfg.local_cloud_fallback
                    else "A local session stays on this computer."
                )
                return
            if choice == "remove":
                cfg.local_port, cfg.local_model = 0, ""
                settings.save_user_settings({"local_port": None, "local_model": None})
                if self.client is not None and hasattr(self.client, "set_local"):
                    self.client.set_local(None)
                self.got.pop("local", None)
                self._forget_start("local")
                self.console.print("No local model now.")
                return
            if choice != "change":
                return
        before = config_module.available_of(cfg)
        picked = onboarding.setup_local(self.console, self.choose, self.ask_text, self.probe)
        if not picked:
            return
        cfg.local_port, cfg.local_model = picked
        if self.client is not None and hasattr(self.client, "set_local"):
            self.client.set_local(local_of(cfg))
        self.got["local"] = picked
        if self.state is not None and cfg.provider == "local":
            cfg.model = cfg.local_model  # a changed model on the running local session
        self._became_ready("local", before)

    def _pro(self) -> None:
        """MinniCode Pro: the minniai.com sign-in when there is none, then one of the three models.
        Picking it makes it what sessions start on, once the account has the plan, which is paid
        on minniai.com (onboarding.pro_plan_ready)."""
        from minni_code import account
        from minni_code.llm import pro

        cfg = self.cfg
        if not account.saved():
            choice = self.choose(
                "MinniCode Pro",
                f"{PRO_ABOUT}\n{PRO_SIGN_IN}",
                [("sign_in", "Sign in to minniai.com"), ("back", "Back")],
                "sign_in",
            )
            if choice != "sign_in":
                return
            try:
                account.ask(self.console, note=account.PRO_NOTE)
            except account.AccountError as e:
                self.console.print(escape(str(e)))
                return
            if not account.saved():
                return
        billing = pro.billing() if pro_is_on(cfg) else (pro.OTHER, "")
        if billing[0] == pro.LATE:
            onboarding.pro_card(self.choose, pro.PAST_DUE, [("back", "Back")], "back", billing)
            return
        if not onboarding.pro_plan_ready(self.console, self.choose):
            return
        current = cfg.model if getattr(cfg, "provider", "") == "pro" else pro.DEFAULT_MODEL
        picked = onboarding.pro_card(
            self.choose,
            f"{PRO_ABOUT}\n{PRO_PICK}",
            [(m, n) for m, n in pro.MODELS] + [("back", "Back")],
            current if current in pro.MODEL_IDS else pro.DEFAULT_MODEL,
            billing,
        )
        if picked not in pro.MODEL_IDS:
            return
        cfg.start_provider = "pro"
        settings.save_user_settings({"start_provider": "pro"})
        self.got["pro"] = picked
        if self.state is not None:
            settings._mark_switch(self.state, "pro", picked)
            cfg.provider, cfg.model = "pro", picked
        now = f" This session runs on {pro.name_of(picked)} now." if self.state is not None else ""
        self.console.print(f"Sessions start on MinniCode Pro.{now}")

    def _start(self) -> None:
        cfg = self.cfg
        ready = config_module.available_of(cfg)
        if not ready:
            self.console.print("Set up one of the options above first.")
            return
        current = config_module.route_of(cfg)[0]
        text = "What every new session starts on."
        if self.state is not None:
            text += " This session switches to it now too."
        picked = self.choose(
            "Start on",
            text,
            [(p, onboarding.start_label(cfg, p)) for p in ready] + [("back", "Back")],
            current,
        )
        if picked not in ready:
            return
        cfg.start_provider = picked
        settings.save_user_settings({"start_provider": picked})
        if self.state is not None:
            settings._use_now(self.state, picked)
        now = " This session runs on it now." if self.state is not None else ""
        self.console.print(f"Sessions start on {SHORT[picked]}.{now}")


def run(
    console: Console,
    cfg,
    choose: Optional[Chooser] = None,
    ask_text: Optional[Texter] = None,
    state=None,
    first_run: bool = False,
    validators: Optional[dict] = None,
    claude: Optional[Callable[[], tuple]] = None,
    probe=None,
) -> dict:
    """The screen, until Done (or Esc). `state` is the running session, when there is one: what
    is set up here applies to it at once. Returns what this visit set up, as ask_for_keys did:
    {"nvidia": key, "openrouter": key, "anthropic": key, "claude": "1", "local": (port, model)}."""
    real = choose is None and ask_text is None
    choose, ask_text, _ = onboarding._drivers(console, choose, ask_text)
    visit = _Visit(
        console,
        cfg,
        choose,
        ask_text,
        state,
        validators,
        claude or (lambda: _claude_status()),
        probe,
        onboarding._open_page if real else None,
    )
    heard = types.SimpleNamespace(console=console)
    said: list = []
    claude_now = claude_state(visit.claude_status, cfg)
    last = None
    for _ in range(100):  # every pass is the person's own choice; this only stops a stuck driver
        ready = bool(config_module.available_of(cfg))
        rows = rows_of(cfg, claude_now, state is not None, first_run)
        # First launch with something set up: Enter starts. Otherwise the first option, since the
        # person came here to change something (Done first would close at once).
        # Opened from Claude Code with Claude signed in: Enter connects that subscription.
        from_claude = claude_now[0] == READY and claude_host.inside_claude_code()
        first = "claude" if from_claude else "nvidia"
        default = last if last is not None else (_DONE if ready and first_run else first)
        intro = FIRST_INTRO if first_run and not ready else INTRO
        if from_claude and last is None:
            intro = f"{intro}\n{FROM_CLAUDE_CODE}"
        if last is None and config_module.claude_plan_was_on():
            intro = f"{config_module.CLAUDE_PLAN_OFF}\n{intro}"
        plugged = config_module.plugged_keys(cfg)
        if plugged:
            intro = extensions.keys().status(plugged) + ".\n" + intro
        choice = choose(TITLE, settings._with_said(said, intro), rows, default)
        if choice is None and first_run and visit.got:
            # q (or Esc) on the first launch's card leaves, as its footer says, keeping what was
            # set up; it does not start MinniCode the way Enter does.
            return {**visit.got, QUIT: True}
        if choice in (None, _DONE):
            break
        last = choice
        with settings._heard(heard, said):
            if choice in KEY_ROWS:
                visit._key(choice)
            elif choice == "claude":
                visit._claude(claude_now)
                claude_now = claude_state(visit.claude_status, cfg)
            elif choice == "local":
                visit._local()
            elif choice == "pro":
                visit._pro()
            elif choice == _START:
                visit._start()
            elif choice == _MODEL and state is not None:
                settings._set_model(state, choose, ask_text)
        if first_run and config_module.available_of(cfg) and choice in OPTION_ROWS:
            last = _DONE  # something is set up: Enter now starts MinniCode
    return visit.got
