"""MinniCode does not run on a Claude plan's sign-in: that provider is switched off
(config.CLAUDE_PLAN). This is a stand-in for it. The engine asks this module for the names below,
and each one answers that the plan is off.

It differs on purpose from the module in the MinniCode people install, which holds the code that
is switched off there. Both behave the same. A Claude model on your own Anthropic key does not go
through here, except for the model names."""

from typing import Optional

MODELS = ("sonnet", "opus", "haiku")
DEFAULT_MODEL = "sonnet"
CLAUDE_IDS = {
    "haiku": "claude-haiku-5-5",
    "sonnet": "claude-sonnet-5-5",
    "opus": "claude-opus-5-5",
}
LOGIN_HELP = (
    "Claude Code is not signed in on this computer. Run `claude auth login` once, then retry."
)
INSTALL_HELP = (
    "The `claude` program was not found. Install Claude Code (https://claude.com/claude-code), "
    "run `claude auth login`, then retry."
)
UNKNOWN_MODEL = (
    "Claude does not know the model {model}, or your plan cannot use it. Choose haiku, sonnet "
    "or opus (the model button in Desktop, /model in the terminal), or type a full Claude "
    "model id."
)
LAST_LIMIT: Optional[dict] = None
CLOSING_MIN = 80


def display_name(model_id: str) -> str:
    """'claude-sonnet-5-5' -> 'Sonnet 5.5', 'claude-haiku-4-5-20251001' -> 'Haiku 4.5',
    'claude-opus-5-5[1m]' -> 'Opus 5.5 (1M context)'; anything else as it is."""
    text = str(model_id or "").strip()
    wide = text.lower().endswith("[1m]")
    core = text[:-4] if wide else text
    parts = core.split("-")
    if len(parts) < 3 or parts[0].lower() != "claude" or not parts[1].isalpha():
        return text
    numbers = [p for p in parts[2:] if p.isdigit() and len(p) <= 2]
    if not numbers:
        return text
    name = f"{parts[1].capitalize()} {'.'.join(numbers)}"
    return name + (" (1M context)" if wide else "")


def full_id(model) -> str:
    """The id of a Claude model the person named: "haiku" is claude-haiku-5-5."""
    name = str(model or "").strip() or DEFAULT_MODEL
    return CLAUDE_IDS.get(name.lower(), name)


class Session:
    """What a session on the plan would keep between calls: nothing."""


def _off(*_args, **_kwargs):
    from minni_code.core import config
    from minni_code.llm.client import BackendError

    raise BackendError(config.CLAUDE_PLAN_OFF)


turn = stream = run_step = list_models = _off


def find_claude() -> Optional[str]:
    return None


def known_model() -> Optional[str]:
    return None


def login_status(timeout: float = 0) -> tuple[bool, str]:
    return False, INSTALL_HELP


def open_login_window(exe: Optional[str] = None) -> bool:
    return False


def billing_note() -> Optional[str]:
    return None


def limit_summary(info: Optional[dict] = None) -> str:
    return ""


def limit_share(info: Optional[dict] = None) -> Optional[float]:
    return None


def limit_kind(info: Optional[dict] = None) -> str:
    return ""


def _closing_text(text: str, calls: Optional[list[dict]]) -> str:
    return text


def _tool_lines(tools: list[dict]) -> str:
    return ""
