import functools
import os
import re
import sys
import time
from contextlib import contextmanager
from math import ceil
from typing import Callable, Optional

from rich.cells import cell_len
from rich.console import Console, Group
from rich.control import Control
from rich.live import Live
from rich.live_render import LiveRender
from rich.markup import escape
from rich.segment import ControlType, Segment
from rich.spinner import Spinner
from rich.table import Table
from rich.text import Text

from minni_code import extensions
from minni_code.core import interrupt, tool_records, toolresult

# Terminal control sequences arriving in model text, tool output or a backend
# error body are not display: they retitle the window (OSC 0), write the
# viewer's clipboard (OSC 52), forge a hyperlink (OSC 8), or clear and reset
# the screen. Rich escapes its own markup and strips five control codes, but
# never ESC (0x1b) or the C1 range, so
# every dynamic string goes through here before it reaches a Console. Newline
# and tab are the only control characters worth keeping.
# Plus the invisible Unicode that reorders or hides text: bidi overrides
# (U+202E made "echo safe *.py" read as a delete), zero-width joiners and
# spaces, isolates, BOM, and the TAG block (a known hidden-instruction
# carrier). None of them belong in code or in an approval line.
_CONTROL_CHARS = re.compile(
    r"[\x00-\x08\x0b-\x1f\x7f-\x9f"
    r"\u200b-\u200f\u202a-\u202e\u2060-\u2064\u2066-\u2069\ufeff"
    r"\U000e0000-\U000e007f]"
)


def _events(console) -> bool:
    """Whether this console turns what is printed into protocol events (`minnicode serve`,
    frontend.EventConsole). An attribute, never isinstance: frontend imports this module."""
    return getattr(console, "emits_events", False) is True


def is_app(console) -> bool:
    """Whether this console sends events to an app instead of drawing."""
    return _events(console)


def sanitize(text) -> str:
    """Strip terminal control characters. Use on anything the user did not
    type: model replies, tool results, file contents, backend errors."""
    return _CONTROL_CHARS.sub("", str(text))


# What sanitize() takes out, and the characters that draw nothing or read as a plain space: in
# the line a person approves, each is shown by its number.
_UNSEEN_CHARS = re.compile(
    _CONTROL_CHARS.pattern[:-1]
    + "\u00a0\u00ad\u034f\u061c\u115f\u1160\u1680\u17b4\u17b5\u180b-\u180f"
    "\u2000-\u200a\u2028\u2029\u202f\u205f\u2065\u206a-\u206f\u2800\u3000\u3164\ufe00-\ufe0f\uffa0"
    "\ufff0-\ufffb\U000e0080-\U000e0fff]"
)


def _by_number(match: re.Match) -> str:
    return f"[U+{ord(match.group()):04X}]"


def reveal(text) -> str:
    """Text a person is about to approve: a character that sanitize() would take out is shown as
    [U+200B]. The command runs with it, so a box without it shows another command."""
    return _CONTROL_CHARS.sub(_by_number, str(text))


def reveal_all(text) -> str:
    """reveal() for a command, a path or an address: also the characters that draw nothing or
    look like a space, which the text of a file may hold for good reasons (an emoji does)."""
    return _UNSEEN_CHARS.sub(_by_number, str(text))


def clean(text) -> str:
    """sanitize() plus Rich markup escaping: the standard treatment for any
    dynamic string printed to the console."""
    return escape(sanitize(text))


# The colour theme (there is one; a "theme" left in an older config falls back to it). "accent"
# colours the banner, tool-call names, hints and the spinner; "panel" is the border of the
# model's reply panels; "hex" is the same accent for prompt_toolkit dialogs, which do not take
# Rich colour names.
THEMES = {
    "nebula": {
        "accent": "#8f7bff",
        "panel": "#7c3aed",
        "hex": "#6344dd",
        "about": "Minni gradient wordmark, violet panels",
    },
}
DEFAULT_THEME = "nebula"
_theme = {"name": DEFAULT_THEME, **THEMES[DEFAULT_THEME]}


def set_theme(name: str) -> str:
    """Switch the live theme; an unknown name falls back to the default.
    Returns the name actually applied."""
    key = str(name or "").strip().lower()
    if key not in THEMES:
        key = DEFAULT_THEME
    _theme.clear()
    _theme.update({"name": key, **THEMES[key]})
    return key


def theme_name() -> str:
    return _theme["name"]


def accent() -> str:
    return _theme["accent"]


def theme_hex() -> str:
    return _theme["hex"]


def _theme_inline_code() -> None:
    """Inline `code` in a reply in the theme's light violet, not Rich's teal block. Rich copies its
    defaults into its default theme on import, so both are set."""
    from rich import default_styles, themes
    from rich.style import Style

    code = Style.parse("bold #c4b8ff")
    default_styles.DEFAULT_STYLES["markdown.code"] = code
    themes.DEFAULT.styles["markdown.code"] = code  # the theme every Console starts from


_theme_inline_code()

# Nebula's grey, for the words around a question before a session starts.
SETUP_GREY = "#a8a4c4"


def setup_card(
    console: Console, title: str, text: str = "", body=None, foot: str = "", label: str = "setup"
) -> None:
    """A question before a session starts (the sign-in, the model, a key) in one rounded box in
    the theme's colour, drawn the way the banner is. `title`, `text` and `foot` are plain words,
    never markup; `body` is any renderable (the numbered choices)."""
    from rich import box
    from rich.panel import Panel

    parts = [Text(title, style="bold")]
    if text:
        parts.append(Text(text, style=SETUP_GREY))
    if body is not None:
        parts += [Text(""), body]
    if foot:
        parts += [Text(""), Text(foot, style=SETUP_GREY)]
    console.print()
    console.print(
        Panel(
            Group(*parts),
            title=Text.assemble(("MinniCode", "bold default"), (f" \u00b7 {label}", SETUP_GREY)),
            title_align="left",
            border_style=accent(),
            box=box.ROUNDED,
            padding=(1, 2),
            width=card_width(console),
        )
    )


def card_width(console: Console) -> int:
    return min(console.width, 76)


def _columns() -> int:
    import os
    import sys

    return os.get_terminal_size(sys.__stdout__.fileno()).columns


class redraw_when_narrower:
    """While a setup card waits for its answer, redraw it when the window gets narrower than it
    was drawn: a terminal re-wraps what is already on screen and a box's right edge falls onto
    the next line (e.g. the Claude app's panel opened narrower than the card). Clears the
    screen and calls `redraw`, which draws the card and its prompt again and returns the width
    it drew. Only in a terminal; a pipe, a test or an app never starts the watch."""

    POLL_S = 0.25

    def __init__(self, console: Console, drawn: int, redraw, columns=None):
        import threading

        self.console, self.drawn, self.redraw = console, drawn, redraw
        self.columns = columns or _columns
        self._stop = threading.Event()
        self._thread = None
        self.redraws = 0

    def check(self) -> bool:
        """One look: redraws and says True when the window is now narrower than the card."""
        try:
            cols = self.columns()
        except (OSError, ValueError):
            return False
        if cols >= self.drawn:
            return False
        self.console.file.write("[2J[H")
        self.console.file.flush()
        self.drawn = self.redraw()
        self.redraws += 1
        return True

    def _watch(self) -> None:
        while not self._stop.wait(self.POLL_S):
            self.check()

    def __enter__(self):
        import threading

        if self.console.is_terminal:
            self._thread = threading.Thread(target=self._watch, daemon=True)
            self._thread.start()
        return self

    def __exit__(self, *exc) -> None:
        self._stop.set()


def banner_text() -> str:
    a = accent()
    return f"[bold {a}]MinniCode[/bold {a}] [dim]- a Minni AI product[/dim]"


def _line_width() -> int:
    """The terminal's width less one column: a rule that fills the last column makes some
    terminals wrap an empty line under it."""
    import shutil

    return max(20, shutil.get_terminal_size((100, 30)).columns - 1)


# The input area's two marks, shared by the prompt, the in-turn input line and the status
# lines; tests read them from here, so a restyle changes this line, not a test.
PROMPT_MARK = "\u276f "
RULE = "\u2500"


def prompt_text():
    """The input area, Claude Code style: a rule across the window and
    an arrow under it; the status lines under the input draw the closing rule. A callable,
    so the rule follows a resize; InputReader's plain fallback shows '> ' instead."""

    def message():
        return [("class:rule", RULE * _line_width() + "\n"), ("class:prompt", PROMPT_MARK)]

    return message


# The hint in the empty input, the same in every folder and all session long; no suggestions
# follow the conversation (tests/cli/test_cli_audit_followups.py).
PLACEHOLDER = "Enter Prompt"


def placeholder(root: str, test_command: Optional[str] = None) -> str:
    """The input's hint: the same in every folder."""
    return PLACEHOLDER


# What the status line says about approvals, by mode (Shift+Tab cycles normal, edits, auto).
_MODE_LABELS = {
    "auto": ("class:mode-auto", "\u23f5\u23f5 auto mode on"),
    "edits": ("class:mode-edits", "\u23f5\u23f5 accept edits on"),
    "all": ("class:mode-auto", "\u23f5\u23f5 everything runs unasked (auto_approve_all)"),
}


def _fit(text: str, room: int) -> str:
    return text if len(text) <= room else text[: max(0, room - 1)].rstrip() + "\u2026"


def status_bar_text(
    provider: str,
    model: Optional[str],
    requests: str = "",
    usage: str = "",
    mode: str = "",
    folder: str = "",
    standing: str = "",
):
    """Under the input, Claude Code's layout: the
    closing rule; the model, the folder, the key's day count or plan limit (`requests`) and
    this session's tokens (`usage`), split by '|'; then the approval mode or the hints. Each
    line fits the window: the end goes behind an ellipsis, so the terminal never cuts a Claude
    plan's limit text mid-number."""
    width = _line_width()
    # Flush with the input's marker and the rules, not two columns in.
    room = width
    base = model_status(provider, model)
    # Narrow windows lose detail before anything is cut (e.g. at 80 columns): first
    # the output count, then the reset time and "used".
    short_usage = usage.split(" / ")[0]
    short_requests = re.sub(r",\s*resets in .*$", "", requests)
    tries = (
        (requests, usage),
        (requests, short_usage),
        (short_requests, short_usage),
        (short_requests.replace(" used", ""), short_usage),
        (short_requests.replace(" used", ""), ""),  # "Tokens Used:" goes before a cut
    )

    def named(note: str) -> str:
        # The chosen model, while this one answers for it ("Kimi K3.1 Pro busy").
        return f"{base} ({note})" if note else base

    def fitting(name: str, keep: int) -> Optional[str]:
        lines = [" | ".join(p for p in (name, folder, r, u) if p) for r, u in tries]
        return next((t for t in lines if len(t) <= keep), None)

    def pro_fits(name: str) -> Optional[str]:
        # MinniCode Pro's three shares are kept whole: the folder goes first, then the top-up.
        if not requests.startswith("Pro used: "):
            return None
        shares = requests.replace("Pro used: ", "Pro: ")
        lines = (f"{name} | {r}" for r in (shares, shares.split(", top-up")[0]))
        return next((t for t in lines if len(t) <= room), None)

    name = named(standing)
    full = fitting(name, room) or pro_fits(name) or _fit(fitting(name, 10**6), room)
    label = _MODE_LABELS.get(mode)
    if label and standing and len(full) + 2 + len(label[1]) > room:
        # Keep the mode beside the model (a long note such as "(Zzqx Not A Real Model
        # unavailable)" would push it onto a second line): the note goes behind an ellipsis
        # first, and the mode takes a line of its own only when that is not enough.
        keep = room - 2 - len(label[1])
        left = len(standing) - (len(full) - keep)
        if left >= 8:
            short = named(_fit(standing, left))
            line = fitting(short, keep)
            if line:
                name, full = short, line
    # No hints line under it ("? /help for commands \u00b7 shift+tab for auto modes"): both are
    # in /help.
    right, second = [], []
    if label:
        if len(full) + 2 + len(label[1]) <= room:
            # The mode at the right of the model line.
            right = [("", " " * (room - len(full) - len(label[1]))), label]
        else:  # no room beside the model: the mode takes a line of its own
            tail = " (shift+tab to cycle)"
            if len(label[1]) + len(tail) > room:
                tail = ""
            second = [("", "\n"), (label[0], _fit(label[1], room)), ("class:hint", tail)]
    return [
        ("class:rule", RULE * width + "\n"),
        ("class:model", full[: len(name)]),
        ("class:status", full[len(name) :]),
        *right,
        *second,
    ]


def short_count(n: int) -> str:
    """950 -> '950', 12345 -> '12.3k', 2500000 -> '2.5M' (the status bar's token counts)."""
    n = int(n or 0)
    if n < 1000:
        return str(n)
    if n < 1_000_000:
        return f"{n / 1000:.1f}k"
    return f"{n / 1_000_000:.1f}M"


def dialog_bg() -> str:
    return "#0f1326" if theme_name() == "nebula" else "#1c1c1c"


def sent_band_bg() -> str:
    """The shade behind a sent prompt: lighter than a dark terminal's own ground."""
    return "#1f2747" if theme_name() == "nebula" else "#33323f"


def sent_prompt(text: str, width: int) -> Text:
    """A sent prompt for the transcript: the input's mark, then the message, each line padded to
    the window's width on sent_band_bg(), so it reads as the person's and not MinniCode's."""
    import textwrap

    band = f"on {sent_band_bg()}"
    room = max(10, width - cell_len(PROMPT_MARK))
    lines = []
    for line in text.splitlines() or [""]:
        lines += textwrap.wrap(sanitize(line), room, replace_whitespace=False) or [""]
    out = Text()
    for i, body in enumerate(lines):
        mark = PROMPT_MARK if i == 0 else " " * cell_len(PROMPT_MARK)
        pad = max(0, width - cell_len(mark) - cell_len(body))
        out.append(mark, style=f"bold {accent()} {band}")
        out.append(body + " " * pad, style=f"bright_white {band}")
        if i < len(lines) - 1:
            out.append("\n")
    out.no_wrap = False
    return out


# The names people know the coding chains' models by (llm/plan.py); any other id is shown as it
# is (so the status line does not say "nvidia/nemotron-3-ultra-550b-a55b").
MODEL_NAMES = {
    "nvidia/nemotron-3-ultra-550b-a55b": "Nemotron 3 Ultra",
    "nvidia/nemotron-3.5-super-vl-120b-a12b": "Nemotron 3.5 Super VL",
    "nvidia/nemotron-3.5-super-vl": "Nemotron 3.5 Super VL",
    "mistralai/mistral-large-4-1t-a52b": "Mistral Large 4",
    "cohere/north-mini-code": "North Mini Code",
    "recursive/flint-v1.0": "Flint 1.0",
    "nvidia/nemotron-3.5-lightning": "Nemotron 3.5 Lightning",
    "nvidia/nemotron-3.5-lightning-30b-a3b": "Nemotron 3.5 Lightning",
    "deepseek/deepseek-v4-pro": "DeepSeek V4 Pro",
    "deepseek/deepseek-v4.1-flash": "DeepSeek V4.1 Flash",
}
_PROVIDER_NAMES = {
    "nvidia": "NVIDIA",
    "openrouter": "OpenRouter",
    "anthropic": "Anthropic",
    "pro": "MinniCode Pro",
}


def model_status(provider: str, model: Optional[str]) -> str:
    """The live "<model>" (or "<provider>/default") text shown in both the
    startup header and the bottom status bar -- one place so they can never
    drift apart, and so the rule that the model is already the fully-qualified
    catalog id (never prefixed with the provider again, which would read
    "nvidia/nvidia/...") lives in one function. On Claude the version Claude Code
    reported ("Sonnet 5.5") once a reply has come back; the alias ("Sonnet") before."""
    if provider in ("claude", "anthropic"):
        from minni_code.llm import claudecli

        alias = (model or "").strip()
        if provider == "anthropic" and alias:
            name = claudecli.display_name(alias)
            return f"Claude {name.capitalize() if name.isalpha() else name} \u00b7 Anthropic"
        if extensions.keys().claude_key():
            # On a key source's key the full id answers, never `claude`, so its version is the
            # id's ("sonnet" is claude-sonnet-5-5, "Sonnet 5.5"), not the last `claude` run's.
            return claudecli.display_name(claudecli.full_id(alias))
        live = claudecli.known_model()  # this run, else the last run
        if live and (not alias or alias.lower() in live.lower()):
            return claudecli.display_name(live)
        if alias.lower().startswith("claude-"):
            return claudecli.display_name(alias)
        if alias.isalpha():
            return alias.capitalize()
    if not model:
        # No model chosen is the provider's default, named as such (not "nvidia/default").
        from minni_code.core.config import DEFAULT_MODELS

        model = DEFAULT_MODELS.get(provider)
    known = MODEL_NAMES.get((model or "").removesuffix(":free"))
    if provider in _PROVIDER_NAMES and model:
        # A model MinniCode has no name for reads from its id: "moonshotai/kimi-k3.1-pro" on
        # NVIDIA is "Kimi K3.1 Pro · NVIDIA".
        return f"{known or readable_model(model)} \u00b7 {_PROVIDER_NAMES[provider]}"
    return model or f"{provider}/default"


_ACRONYMS = {"ai", "vl", "gpt", "glm", "it", "pii", "omni"}


def readable_model(model_id: str) -> str:
    """A catalog id as a name: the part after the maker, words capitalised, a size as "12B" and
    the active parameters ("a3b") left out ("moonshotai/kimi-k3.1-pro" is "Kimi K3.1 Pro")."""
    name = model_id.removesuffix(":free").rsplit("/", 1)[-1]
    words = []
    for word in re.split(r"[-_: ]+", name):
        if not word or re.fullmatch(r"a\d+(\.\d+)?[bmt]", word, re.IGNORECASE):
            continue  # active parameters ("a3b"): the size before it says enough
        if re.fullmatch(r"\d+(\.\d+)?[bmt]", word, re.IGNORECASE):
            words.append(word.upper())  # "12B": Gemma 3 12B and 4B are not the same model
            continue
        if word.lower() in _ACRONYMS:
            words.append(word.upper())
        elif word[:1].isalpha() and any(c.isdigit() for c in word):
            words.append(
                word[:1].upper() + word[1:].upper() if len(word) <= 3 else word.capitalize()
            )
        else:
            words.append(word.capitalize())
    return " ".join(words) or model_id


class ReplayConsole(Console):
    """A Console that keeps what it printed, so a window resize can clear the screen and the
    scrollback and print it all again at the new width, as Claude Code does. Otherwise Windows
    Terminal pushes the blank rows that hold the input at the bottom into its scrollback each
    time the window gets shorter; resized again and again, they pile up into blank space above
    the input and a scrollbar."""

    def __init__(self, *args, **kwargs):
        # No ":name:" emoji codes: a model id ("flint-v1.1:free: ...") or anything quoted from a
        # file, a page or the person would show as an emoji (an error line would read
        # "flint-v1.1🆓").
        kwargs.setdefault("emoji", False)
        super().__init__(*args, **kwargs)
        self._drawn: list = []
        self._replaying = False

    def print(self, *objects, **kwargs) -> None:
        # A bare Control is Rich's Live asking for a redraw: nothing of its own to keep. A print
        # of nothing is a blank line and is kept: `all()` of no objects is True, so without this
        # check every blank line would be dropped and a resize would draw the session with none.
        redraw = bool(objects) and all(isinstance(o, Control) for o in objects)
        if not self._replaying and not redraw:
            self._drawn.append(lambda: Console.print(self, *objects, **kwargs))
        super().print(*objects, **kwargs)

    def draw(self, paint) -> None:
        """Runs `paint`, several writes that belong together (the banner's image and the
        lines beside it), and keeps it as one step."""
        if self._replaying:
            paint()
            return
        self._replaying = True
        try:
            paint()
        finally:
            self._replaying = False
        self._drawn.append(paint)

    def replay(self) -> None:
        """Clears the screen and the scrollback, then prints everything again at the width
        the terminal has now."""
        self.file.write("\x1b[2J\x1b[3J\x1b[H")
        self._replaying = True
        try:
            for paint in self._drawn:
                paint()
        finally:
            self._replaying = False
        self.file.flush()


def print_banner(
    console: Console,
    provider: str,
    model: Optional[str],
    root: str,
    live=None,
) -> None:
    """The header: a card as wide as what it holds, in the theme's colour, 'MinniCode' and the
    build (a version, or a filled label) in its top border; inside, the Minni Labs logo
    (src/minni_code/cli/logo.py, a Sixel image) beside the tagline and two labelled rows,
    Folder and Model; under a divider, the tips. A terminal that cannot draw images gets the
    same card without the logo. root is always the launch directory. Whose key answers is not
    on it; /status says it.
    live, when given, returns the session's (provider, model) now, so a card a resize prints
    again names the model /model switched to. The approval mode is on the status lines (an
    auto row here would go out of date as soon as /auto changed it)."""
    if _events(console):
        return  # the app has its own header: `ready` carries the provider, model and folder
    draw = getattr(console, "draw", None)

    def paint() -> None:
        p, m = live() if live is not None else (provider, model)
        name = model_status(p, m)
        # "Nemotron 3 Ultra via NVIDIA"; the status line keeps its " · NVIDIA".
        dot = f" · {_PROVIDER_NAMES.get(p, '')}"
        if p in _PROVIDER_NAMES and name.endswith(dot):
            name = f"{name[: -len(dot)]} via {_PROVIDER_NAMES[p]}"
        elif p == "claude":
            name = f"{name[:1].upper()}{name[1:]} via Claude"
        _print_banner_box(console, root, name)

    console.print()
    if draw is not None:
        draw(paint)  # the card and its image are one step when a resize prints it again
    else:
        paint()
    console.print()


# The card's measurements: at most 86 columns wide, so a wide
# window does not stretch it; 2 columns of space inside each side; a row of space above and
# under the rows; 3 columns between the logo and the text; labels in one 8-column column.
# Labels and quiet text in the design's #8a8a8a (the terminal's own "dim" is darker), values in
# the terminal's own text colour, the commands and a build's label in the theme's colour.
_BANNER_GREY = "#8a8a8a"
_BANNER_MAX = 86
_BANNER_SIDE = 2
_BANNER_GAP = 3
_BANNER_LABEL = 8
_BANNER_LIT_TEXT = "bold #111111"
_BANNER_TAGLINE = "Low-cost, open-model coding agent"
_BANNER_MEMORY = "Powered by MinniMemoryMCP"
_BANNER_COMPANY = " by Minni AI"
_BANNER_TIPS = (("/help", "commands"), ("/settings", "keys and model"), ("esc", "stops a reply"))


def path_tail(path: str, room: int) -> str:
    """The end of a path too long for `room`, which names the folder: '.../walk/p2', from a
    folder separator where one fits, so the end of the path (the folder /cd moved to) is
    shown."""
    if len(path) <= room or room < 2:
        return path
    end = path[-(room - 1) :]
    cuts = [end.find(sep) for sep in ("\\", "/") if sep in end]
    if cuts and 0 < min(cuts) < len(end) - 1:
        end = end[min(cuts) :]
    return "…" + end


def _banner_rows(root: str, model: str) -> list:
    grey = _BANNER_GREY

    def row(label: str, value: str) -> Text:
        # The label quieter than its value.
        return Text.assemble((label.ljust(_BANNER_LABEL), grey), sanitize(value))

    return [
        Text.assemble((_BANNER_TAGLINE, "bold"), (_BANNER_COMPANY, grey)),
        # Under the tagline, not a row; the identity line is "preloaded with the MinniMemory
        # interface".
        Text(_BANNER_MEMORY, style=grey),
        Text(""),
        row("Folder", root),
        row("Model", model),
    ]


def _banner_tips() -> Text:
    tips = Text()
    for n, (key, what) in enumerate(_BANNER_TIPS):
        if n:
            tips.append("   ")
        tips.append(key, style=accent())
        tips.append(f" {what}", style=_BANNER_GREY)
    return tips


def _print_banner_box(console: Console, root: str, model: str) -> None:
    from rich.segment import Segment

    from minni_code.cli import logo

    a = accent()
    version = _shown_version()
    state = (
        Text(f" {version.upper()} ", style=f"{_BANNER_LIT_TEXT} on {a}")
        if not version.startswith("v")
        else Text(version, style=_BANNER_GREY)
    )
    head = Text.assemble(("╭─ ", a), ("MinniCode", "bold default"), (" ", a))
    tail = Text.assemble((" ", a), state, (" ─╮", a))
    room = min(_BANNER_MAX, max(20, console.width - 1))
    rows = _banner_rows(root, model)
    # The logo only with room for the text beside it.
    logo_w = logo.COLS + _BANNER_GAP
    image = can_draw_images(console) and room - 2 - 2 * _BANNER_SIDE >= logo_w + 40
    # The card is as wide as what it holds, at most the room there is: a short folder makes a
    # narrower card, never one with an empty right.
    need = max((logo_w if image else 0) + max(r.cell_len for r in rows), _banner_tips().cell_len)
    width = min(room, max(need + 2 + 2 * _BANNER_SIDE, head.cell_len + tail.cell_len + 1))
    inner = width - 2 - 2 * _BANNER_SIDE
    folder_room = inner - (logo_w if image else 0) - _BANNER_LABEL
    if len(root) > folder_room:
        rows = _banner_rows(path_tail(root, folder_room), model)
    grid = Table.grid()
    if image:
        grid.add_column(width=logo_w)
    grid.add_column(ratio=1, no_wrap=True, overflow="ellipsis")
    if image:
        grid.add_row(Text("\n" * (logo.ROWS - 1)), Group(*rows))
    else:
        grid.add_row(Group(*rows))
    options = console.options.update(width=inner)
    body = console.render_lines(grid, options, pad=True)
    tips = console.render_lines(
        _banner_tips(), options.update(no_wrap=True, overflow="ellipsis"), pad=True
    )

    def framed(lines) -> list:
        out = []
        for segments in lines:
            line = Text(no_wrap=True, overflow="crop")
            line.append("│" + " " * _BANNER_SIDE, style=a)
            for seg in Segment.strip_links(segments):
                line.append(seg.text, style=seg.style)
            line.append(" " * _BANNER_SIDE + "│", style=a)
            out.append(line)
        return out

    fill = max(1, width - head.cell_len - tail.cell_len)
    # No row of space above or under the rows.
    card = [Text.assemble(head, ("─" * fill, a), tail)]
    card += framed(body)
    card += [Text("├" + "─" * (width - 2) + "┤", style=a)]
    card += framed(tips)
    card.append(Text("╰" + "─" * (width - 2) + "╯", style=a))
    for line in card:
        line.no_wrap = True
        line.overflow = "crop"
        console.print(line)
    if image:
        # The card is on screen, so drawing the image scrolls nothing: from the line under it,
        # save the cursor, go up to the first row inside it (past the bottom border, the tips,
        # the divider and the rows), in past the border and its
        # space, draw, come back.
        up = len(body) + 3
        console.file.write(
            "\x1b7" + f"\x1b[{up}A" + f"\x1b[{2 + _BANNER_SIDE}G" + logo.SIXEL + "\x1b8"
        )
        console.file.flush()


def _shown_version() -> str:
    """The banner's version: "v0.15.3" for a release, "dev (0.x.y)" for any other build, as
    `--version` has it, unless a key source names the build itself."""
    from minni_code import IS_RELEASE, VERSION_LONG, __version__

    return extensions.keys().build_label or (f"v{__version__}" if IS_RELEASE else VERSION_LONG)


# Terminals known to draw Sixel images, by what they set in the environment: Windows Terminal
# (WT_SESSION; Sixel since 1.22), WezTerm and iTerm2 (TERM_PROGRAM).
_SIXEL_PROGRAMS = ("WezTerm", "iTerm.app")


def can_draw_images(console: Console) -> bool:
    """Whether the banner draws the icon image: a real terminal, colour on, and one of the
    terminals that draw Sixel. Elsewhere an image would print as noise."""
    import os

    if not console.is_terminal or console.no_color or console.color_system is None:
        return False
    if os.environ.get("MINNI_NO_LOGO"):
        return False
    if os.environ.get("WT_SESSION") or os.environ.get("TERM_PROGRAM", "") in _SIXEL_PROGRAMS:
        return True
    # Windows Terminal set as the default terminal takes over a console that Windows started
    # (PowerShell from the Start menu) and sets no WT_SESSION there. So without the variables,
    # ask: Windows, who hosts the
    # console window; elsewhere, the terminal itself.
    return console.file in (sys.stdout, sys.__stdout__) and _sixel_by_probe()


_WT_SIXEL_SINCE = (1, 22)
_DA1_TIMEOUT_S = 0.2


@functools.lru_cache(maxsize=1)
def _sixel_by_probe() -> bool:
    """Asked once per process (the banner draws again on a resize). Never raises."""
    try:
        if sys.platform == "win32":
            return _hosted_by_windows_terminal()
        return _terminal_answers_sixel()
    except Exception:
        return False


def _hosted_by_windows_terminal() -> bool:
    """Whether this console's window belongs to Windows Terminal 1.22 or later. Windows
    Terminal owns the hidden window of every console it hosts, the default-terminal handoff
    included; a classic console window, a pipe or another terminal is not owned by it."""
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32.GetConsoleWindow.restype = wintypes.HWND
    user32.GetAncestor.restype = wintypes.HWND
    user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
    user32.GetWindow.restype = wintypes.HWND
    user32.GetWindow.argtypes = [wintypes.HWND, wintypes.UINT]
    hwnd = kernel32.GetConsoleWindow()
    if not hwnd:
        return False
    ga_rootowner, gw_owner = 3, 4
    for owner in (user32.GetWindow(hwnd, gw_owner), user32.GetAncestor(hwnd, ga_rootowner)):
        if owner and owner != hwnd:
            image = _window_program(owner, kernel32, user32)
            if image and _is_sixel_windows_terminal(image):
                return True
    return False


def _window_program(hwnd, kernel32, user32) -> str:
    """The full path of the program that owns a window, or "" when Windows will not say."""
    import ctypes
    from ctypes import wintypes

    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    if not pid.value:
        return ""
    kernel32.OpenProcess.restype = wintypes.HANDLE
    handle = kernel32.OpenProcess(0x1000, False, pid.value)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(1024)
        size = wintypes.DWORD(len(buf))
        if not kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
            return ""
        return buf.value
    finally:
        kernel32.CloseHandle(handle)


def _is_sixel_windows_terminal(image: str) -> bool:
    """Windows Terminal (or its Preview) at 1.22 or later, by the program's path. A path with
    no version in it (a portable copy) counts, as WT_SESSION always has."""
    name = image.replace("/", "\\").rsplit("\\", 1)[-1].lower()
    if name != "windowsterminal.exe":
        return False
    found = re.search(r"WindowsTerminal(?:Preview)?_(\d+)\.(\d+)\.", image, re.IGNORECASE)
    return not found or (int(found.group(1)), int(found.group(2))) >= _WT_SIXEL_SINCE


def _terminal_answers_sixel() -> bool:
    """Ask the terminal (macOS, Linux): its primary device attributes reply lists 4 when it
    draws Sixel. Only on a real terminal at both ends; nothing waits past _DA1_TIMEOUT_S."""
    import select
    import termios

    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        return False
    fd = sys.stdin.fileno()
    old = termios.tcgetattr(fd)
    quiet = termios.tcgetattr(fd)
    quiet[3] &= ~(termios.ECHO | termios.ICANON)  # the reply is neither shown nor line-buffered
    try:
        termios.tcsetattr(fd, termios.TCSANOW, quiet)
        os.write(sys.stdout.fileno(), b"\x1b[c")
        reply, end = b"", time.monotonic() + _DA1_TIMEOUT_S
        while (left := end - time.monotonic()) > 0:
            ready, _, _ = select.select([fd], [], [], left)
            if not ready:
                break
            reply += os.read(fd, 256)
            if _da1_end(reply):
                break
        return _da1_says_sixel(reply)
    finally:
        termios.tcsetattr(fd, termios.TCSANOW, old)


def _da1_end(reply: bytes) -> bool:
    return re.search(rb"\x1b\[\?[0-9;]*c", reply) is not None


def _da1_says_sixel(reply: bytes) -> bool:
    """Whether a primary device attributes reply (ESC [ ? 62 ; 4 ; 22 c) lists 4, Sixel."""
    found = re.search(rb"\x1b\[\?([0-9;]*)c", reply)
    return bool(found) and b"4" in found.group(1).split(b";")


def _visible(text: str) -> bool:
    """Whether a reply has anything to show once control characters are dropped: a reply of
    only invisible characters would print an empty panel."""
    return bool(sanitize(text or "").strip())


def _response_panel(text: str) -> Table:
    """A reply in the transcript: an accent dot and the Markdown beside it, no box, the way
    Claude Code shows one. expand=True pads every row to the full width, which
    _ReflowLiveRender's row count relies on."""
    # Markdown() renders without Rich markup parsing, so escaping is wrong
    # here, but control characters still reach the terminal through it: model
    # text carrying OSC 52 would write the viewer's clipboard.
    # Imported here, not with the module: rich.markdown and markdown_it cost about 70 ms of
    # every engine start, which draws no reply.
    from rich.markdown import Markdown

    grid = Table.grid(expand=True)
    grid.add_column(width=2, no_wrap=True)
    grid.add_column(ratio=1)
    # hyperlinks=False: Rich would turn [label](url) into a real OSC 8
    # link whose visible label can lie about its target.
    grid.add_row(Text(BULLET, style=accent()), Markdown(sanitize(text or ""), hyperlinks=False))
    _FOLD["run"] = False  # a reply ends a run of folded read calls
    return Group(Text(""), grid)


class _ReflowLiveRender(LiveRender):
    """Rich erases the previous live frame by moving the cursor up its row count. Terminals
    that re-wrap on resize (Windows Terminal, iTerm2, GNOME Terminal) split each full-width
    row of that frame into ceil(old_width / new_width) rows when the window gets narrower,
    so the stock count undershoots and the top of the old panel stays on screen above every
    later frame and above the final reply. This counts the rows at the width
    the terminal has now. Every row of a Panel is padded to the same width, which is what
    makes the count exact. The legacy Windows console truncates instead of re-wrapping, so
    it keeps the stock count."""

    def __init__(self, renderable, console: Console, **kwargs):
        super().__init__(renderable, **kwargs)
        self._console = console

    def rows_on_screen(self) -> int:
        if self._shape is None:
            return 0
        width, height = self._shape
        current = self._console.size.width
        if self._console.legacy_windows or current <= 0 or width <= current:
            return height
        return height * ceil(width / current)

    def position_cursor(self) -> Control:
        height = self.rows_on_screen()
        if not height:
            return Control()
        return Control(
            ControlType.CARRIAGE_RETURN,
            (ControlType.ERASE_IN_LINE, 2),
            *(((ControlType.CURSOR_UP, 1), (ControlType.ERASE_IN_LINE, 2)) * (height - 1)),
        )

    def restore_cursor(self) -> Control:
        height = self.rows_on_screen()
        if not height:
            return Control()
        return Control(
            ControlType.CARRIAGE_RETURN,
            *(((ControlType.CURSOR_UP, 1), (ControlType.ERASE_IN_LINE, 2)) * height),
        )


# Synchronized output (DEC mode 2026): the terminal shows a frame only once it is whole, so
# the erase and the redraw never show apart. Terminals without it ignore the codes. The panel
# erases and redraws every row 12 times a second, which would otherwise flash.
_FRAME_START = "\x1b[?2026h"
_FRAME_END = "\x1b[?2026l"
LIVE_FPS = 8


class _RawCode:
    """A terminal code with no width, written as is."""

    def __init__(self, code: str):
        self.code = code

    def __rich_console__(self, console, options):
        yield Segment(self.code, None, [(ControlType.BELL,)])


# How long the window must keep one size before a turn's screen is printed again at it
# (input.RESIZE_SETTLE_S at the prompt).
RESIZE_SETTLE_S = 0.15
_RESIZE_PENDING = False  # the window changed size during a turn and was not printed again


def replay_soon() -> None:
    """Ask for the session to be printed again at the next frame or prompt, as after a resize.
    For a menu taller than the room under the last line: it scrolls the window, and once it
    is erased its rows would stay empty between the last line and the input at the bottom."""
    global _RESIZE_PENDING
    _RESIZE_PENDING = True


def replay_if_resized(console) -> None:
    """At the prompt: a resize the last turn ended before printing again, printed now."""
    global _RESIZE_PENDING
    if _RESIZE_PENDING and isinstance(console, ReplayConsole):
        _RESIZE_PENDING = False
        console.replay()


class _AtBottom:
    """A live frame with the input and status lines on the window's last rows: blank rows go
    above them while the screen has room, rather than right under the spinner with the empty
    window below. Those lines are the frame's last rows in every view, and the spinner block
    (Thinking and the tasks) sits right above them, never under the last message with the gap
    below it."""

    def __init__(self, inner, live: "_SyncLive"):
        self.inner, self.live = inner, live

    def _glued(self, console, options) -> int:
        """How many of the frame's last rows go to the bottom: the spinner block with the
        input and status lines under it, else the input and status lines alone."""
        pinned = len(steering_rows()) + len(status_rows())
        if not pinned:
            return 0
        inner = self.inner
        if isinstance(inner, Group) and inner.renderables:
            inner = inner.renderables[-1]  # a reply's live view: its panel, then the spinner
        if isinstance(inner, _Busy):
            return len(console.render_lines(inner, options, pad=False))
        return pinned

    def __rich_console__(self, console, options):
        lines = console.render_lines(self.inner, options, pad=False)
        natural = len(lines)
        pinned = self._glued(console, options)
        room = self.live.room
        gap = 0
        if room is not None and pinned and natural >= pinned:
            gap = max(0, min(room, options.size.height or room) - natural)
            # Taller than the room: the screen scrolled, so the frame now ends on the last row.
            self.live.room = max(room, natural)
        for n, line in enumerate(lines):
            if n == natural - pinned:
                for _ in range(gap):
                    yield Segment.line()
            yield from line
            yield Segment.line()


class _SyncLive(Live):
    """A Live whose every frame is one synchronized update, with the input at the bottom."""

    room: Optional[int] = None  # rows from the frame's top row to the window's last row
    _size: Optional[tuple] = None  # the window's size at the last frame
    _resized_at: Optional[float] = None
    _replaying = False

    def start(self, refresh: bool = False) -> None:
        self.room = None
        self._size, self._resized_at = None, None
        if self.console.is_terminal and not self.console.legacy_windows:
            from minni_code.cli import cursor_rows

            self.room = cursor_rows.rows_below()
        super().start(refresh)

    def stop(self) -> None:
        # Rich ends a stop with a new line under the last frame, then climbs it to erase. A
        # frame on the window's last row would make that line scroll the window, a row a step, so
        # the last frame is drawn at its own height, with no rows above the input.
        if self.transient:
            self.room = None
        # Its line is the stop's own, not the session's: kept, every step would print a blank row
        # when the session is printed again after a resize.
        console = self.console
        keeping = isinstance(console, ReplayConsole) and not console._replaying
        if keeping:
            console._replaying = True
        try:
            super().stop()
        finally:
            if keeping:
                console._replaying = False

    def refresh(self) -> None:
        with self._lock:
            self._after_resize()
            super().refresh()

    def _after_resize(self) -> None:
        """A resize while a turn runs, as at the prompt (reflow_safe_resize): once the window
        keeps one size, the screen and scrollback are cleared and the session printed again at
        the new width, then the frame is drawn fresh. Without it every resize leaves spinner
        frames behind and the text above keeps its old width.

        Never while Rich holds its output back (a stop's last frame, a print in progress): the
        room would then be read before the session was written, and the stop's erase would climb
        the whole window. A resize that the turn ends before is
        printed again at the next frame or at the prompt (replay_if_resized)."""
        global _RESIZE_PENDING
        console = self.console
        if not isinstance(console, ReplayConsole) or not console.is_terminal:
            return
        size = tuple(console.size)
        now = time.monotonic()
        if self._size is not None and size != self._size:
            _RESIZE_PENDING, self._resized_at = True, now
        self._size = size
        if not _RESIZE_PENDING or console._buffer_index:
            return
        if self._resized_at is not None and now - self._resized_at < RESIZE_SETTLE_S:
            return
        _RESIZE_PENDING, self._resized_at = False, None
        self._replaying = True
        try:
            console.replay()
        finally:
            self._replaying = False
        self._live_render._shape = None  # the cleared frame has nothing left to erase
        if self.room is not None:
            from minni_code.cli import cursor_rows

            self.room = cursor_rows.rows_below()

    def get_renderable(self):
        renderable = super().get_renderable()
        return renderable if self.room is None else _AtBottom(renderable, self)

    def process_renderables(self, renderables):
        if self._replaying:
            return renderables  # the session printed again: no frame between its lines
        printed = [r for r in renderables if not isinstance(r, Control)]
        if printed and self.room is not None:
            # Text printed above the frame moves its top row down.
            options = self.console.options
            rows = sum(len(self.console.render_lines(r, options, pad=False)) for r in printed)
            self.room = max(0, self.room - rows)
        out = super().process_renderables(renderables)
        if not self.console.is_terminal or not self.console.is_interactive:
            return out
        return [_RawCode(_FRAME_START), *out, _RawCode(_FRAME_END)]


class _Busy:
    """The spinner while MinniCode works: a blank line, the star with SpinnerLine's head beside
    it, and its rows (tasks, input, status) at the left edge. A Spinner holding all of it would
    indent every row by the star's width and cut the status line short."""

    def __init__(self, spin: "SpinnerLine", name: Optional[str] = None):
        self.spin = spin
        self.star = Spinner(name or SPINNER, style=accent())

    def __rich_console__(self, console, options):
        self.star.text = self.spin.head()
        yield Text("")
        yield self.star
        yield from self.spin.rows()


def busy_status(console: Console, spin: "SpinnerLine", name: Optional[str] = None) -> Live:
    """A self-erasing spinner over `spin` (start/stop, or a with block)."""
    return _SyncLive(
        _Busy(spin, name), console=console, refresh_per_second=LIVE_FPS, transient=True
    )


def _live_panel(console: Console) -> Live:
    """The self-erasing reply panel; its erase step survives a window resize."""
    live = _SyncLive(console=console, refresh_per_second=LIVE_FPS, transient=True)
    live._live_render = _ReflowLiveRender(
        live._live_render.renderable, console, vertical_overflow=live.vertical_overflow
    )
    return live


# The spinner while a reply is on its way, Claude Code style: a star that turns, a verb, and
# how long and how much so far. The frames are registered with Rich
# under SPINNER; a Rich without the private table keeps its dots.
SPINNER = "minni_star"
_STAR_FRAMES = [
    "\u00b7",
    "\u2722",
    "\u2733",
    "\u2736",
    "\u273b",
    "\u273d",
    "\u273b",
    "\u2736",
    "\u2733",
    "\u2722",
]
try:
    from rich._spinners import SPINNERS as _RICH_SPINNERS

    _RICH_SPINNERS.setdefault(SPINNER, {"interval": 110, "frames": _STAR_FRAMES})
except ImportError:  # pragma: no cover - a Rich that moved its table
    SPINNER = "dots"

# One word, always.
SPINNER_VERBS = ("Thinking",)
_TODO_MARKS = {"pending": "\u2610", "in_progress": "\u25d0", "done": "\u2612"}
_MAX_TODO_ROWS = 10
_SHELL_RESULT_LINES = 3  # a command's output under its call, before "... +N lines"
_MAX_QUEUED_ROWS = 3
WAITS_FOR_MODEL = "still waiting for the model"
WAITING_NOTE_S = 30  # seconds with nothing from the model before the spinner says so


def todo_rows(items: list, room: Optional[int] = None) -> list:
    """The task list as Claude Code shows it: a box per task, ticked when done (dim, struck
    through), the one in progress in bold. With `room`, each task is one row cut to that many
    columns (the live panel under the spinner, which counts one row per task: a long task
    would wrap to the left edge and push the input down)."""
    rows = []
    for item in items[:_MAX_TODO_ROWS]:
        status = item.get("status", "pending")
        mark = _TODO_MARKS.get(status, _TODO_MARKS["pending"])
        style = {"done": "dim strike", "in_progress": "bold"}.get(status, "")
        words = " ".join(sanitize(str(item.get("text", ""))).split())
        if room is not None:
            words = _fit(words, max(10, room - len(mark) - 1))
        row = Text(f"{mark} ", style="dim" if status == "done" else "") + Text(words, style=style)
        if room is not None:
            row.no_wrap, row.overflow = True, "ellipsis"
        rows.append(row)
    if len(items) > _MAX_TODO_ROWS:
        rows.append(Text(f"... +{len(items) - _MAX_TODO_ROWS} more", style="dim"))
    return rows


class SpinnerLine:
    """What the spinner shows, worked out on every frame so the seconds and the tokens move:
    '<Verb>... (12s . ↓ 1.2k tokens . esc to interrupt)', the current tasks under it."""

    def __init__(self, verb: Optional[str] = None, runs: str = ""):
        """`runs`: MinniCode's own step that the turn waits for ("the command"), not the model."""
        self.runs = runs
        self.started = time.monotonic()
        self.verb = SPINNER_VERBS[0]  # `verb` is kept for callers; the word is always this
        self.chars = 0
        self.thinking = False
        self._note: Optional[str] = None
        self._retry: Optional[tuple] = None  # (what the client said, when it asks again)

    @property
    def note(self) -> Optional[str]:
        """A retry's own line, shown instead: its seconds count down, and once it asks again the
        line is the usual one."""
        if self._retry is None:
            return self._note
        info, then = self._retry
        left = then - time.monotonic()
        return retry_text({**info, "delay": max(1.0, left)}) if left > 0 else None

    @note.setter
    def note(self, text: Optional[str]) -> None:
        self._note, self._retry = text, None

    def wait_to_retry(self, info: dict) -> None:
        self._retry = (info, time.monotonic() + float(info.get("delay") or 0))

    def head(self) -> Text:
        """The line beside the spinner's star."""
        note = self.note
        if note:
            return Text.from_markup(note)
        verb = "Thinking" if self.thinking else self.verb
        waited = int(time.monotonic() - self.started)
        parts = [f"{waited}s"]
        if self.chars:
            parts.append(f"\u2193 {short_count(max(1, self.chars // 4))} tokens")
        elif waited >= WAITING_NOTE_S:
            # A slow model: said, so a still screen does not read as stuck. A tool call's arguments
            # count as they arrive ("progress" events).
            parts.append(f"{self.runs} is still running" if self.runs else WAITS_FOR_MODEL)
        if interrupt.WATCHER.running:
            parts.append("esc to interrupt")
        sep = " \u00b7 "
        # assemble, not +: a Text's own style is the base of everything added to it, and the
        # whole line would come out in the accent.
        return Text.assemble((f"{verb}\u2026 ", accent()), ("(" + sep.join(parts) + ")", "dim"))

    def rows(self) -> list:
        """Under the spinner, at the left edge: the tasks, then the input and status lines as
        at the prompt, with a blank line between. Drawn inside the spinner they would be pushed
        two columns right and the status line cut short."""
        from minni_code.tools import todo

        body = []
        items = [] if self.note else todo.live_todos()
        if items:
            rows = todo_rows(items, room=_line_width() - len(RESULT))
            body = [Text.assemble((RESULT, "dim"), rows[0])]
            body += [Text(RESULT_MORE) + r for r in rows[1:]]
            for row in body:  # assemble and + make new Texts: keep each one row
                row.no_wrap, row.overflow = True, "ellipsis"
        # The input's rule right under the spinner, no blank row between.
        return body + steering_rows() + status_rows()

    def __rich__(self):
        rows = self.rows()
        return Group(self.head(), *rows) if rows else self.head()


def steering_rows() -> list:
    """Under the spinner, while a turn runs: the messages waiting for the next step, in the
    terminal's own text colour, then the input line, there even while empty (interrupt.py,
    Enter sends). One row each, cut to the window: the live panel counts them."""
    if not interrupt.WATCHER.running:
        return []
    rows = []
    queued = interrupt.WATCHER.queued()
    room = max(10, _line_width() - 24)
    if queued:
        noun = "message" if len(queued) == 1 else "messages"
        rows.append(
            Text(f"{len(queued)} {noun} queued, sent at MinniCode's next step:", style="bold")
        )
        for text in queued[-_MAX_QUEUED_ROWS:]:
            shown = _fit(" ".join(sanitize(text).split()), room)
            rows.append(Text(f"  \u2022 {shown}", no_wrap=True, overflow="ellipsis"))
    draft = interrupt.WATCHER.draft()
    if draft:
        shown = sanitize(draft)
        while cell_len(shown) > room:
            shown = shown[max(1, (cell_len(shown) - room) // 2) :]
        hint = ("  (Enter to queue)", INPUT_COLOURS["hint"])
        line = ((PROMPT_MARK, f"bold {accent()}"), shown, "\u258f", hint)
    else:
        # As at the prompt: the mark, then "Enter Prompt".
        line = ((PROMPT_MARK, f"bold {accent()}"), (PLACEHOLDER, INPUT_COLOURS["hint"]))
    # The rule above the input and its marker, as at the prompt (prompt_text), also while a turn
    # runs.
    rows.append(
        Text(RULE * _line_width(), style=INPUT_COLOURS["rule"], no_wrap=True, overflow="crop")
    )
    rows.append(Text.assemble(*line, no_wrap=True, overflow="ellipsis"))
    return rows


# The status lines under the input (model, folder, requests, mode), set by the session. The
# prompt's toolbar shows them only at the prompt, so this keeps them while a turn runs.
LIVE_STATUS: Optional[Callable[[], list]] = None
# The input area's colours, the same at the prompt (input.prompt_style) and while a turn runs
# (Rich's "dim" for the rules can draw as blank rows in some terminals).
INPUT_COLOURS = {
    "rule": "#4a4766",
    "hint": "#808080",
    "status": "#a8a4c4",
    "mode-auto": "bold #e5c07b",
}


def _status_style(style: str) -> str:
    """A prompt_toolkit status class as the Rich style the prompt shows it in."""
    name = style.removeprefix("class:")
    if name in ("model", "mode-edits", "prompt"):
        return f"bold {accent()}"
    return INPUT_COLOURS.get(name, "")


def status_rows() -> list:
    """The status bar's lines as Rich rows, under the input line while a turn runs."""
    if LIVE_STATUS is None or not interrupt.WATCHER.running:
        return []
    try:
        fragments = LIVE_STATUS()
    except Exception:  # a status line never breaks the turn
        return []
    rows, line = [], Text(no_wrap=True, overflow="ellipsis")
    for style, text in fragments:
        style = _status_style(style)
        parts = str(text).split("\n")
        for n, part in enumerate(parts):
            if n:
                rows.append(line)
                line = Text(no_wrap=True, overflow="ellipsis")
            if part:
                line.append(part, style=style)
    if line.plain:
        rows.append(line)
    return rows


@contextmanager
def live_redraw(refresh):
    """While this display is up, a key typed during a turn draws at once (not at the next
    frame, up to 80 ms later)."""
    before, interrupt.WATCHER.on_typed = interrupt.WATCHER.on_typed, refresh
    try:
        yield
    finally:
        interrupt.WATCHER.on_typed = before


@contextmanager
def working(console, runs: str = "the tool"):
    """The spinner, the tasks and the input line while a tool runs, so the input line stays
    until the tool ends. Only in a turn
    on a live terminal; what the tool prints goes above it. After a while it says that `runs` is
    still running: the model is not what the person waits for."""
    if _events(console) or not _can_animate(console) or not interrupt.WATCHER.running:
        yield
        return
    with _spinning(console, SpinnerLine(runs=runs)):
        yield


@contextmanager
def _spinning(console, spin):
    status = busy_status(console, spin)
    with live_redraw(_refresher(status)), status:
        yield


def note_status(console, text: str):
    """A spinner with its own line (a summary being made) over the input line."""
    spin = SpinnerLine()
    spin.note = text
    status = busy_status(console, spin, "dots")
    status.minni_spin = spin
    return status


def set_note(status, text: str) -> None:
    """A note_status's line changed in place (the next frame draws it)."""
    spin = getattr(status, "minni_spin", None)
    if spin is not None:
        spin.note = text


def _refresher(status):
    """What draws a console.status or a Live now; None when it has no such call."""
    return getattr(getattr(status, "_live", status), "refresh", None)


_FENCE_HEAD = re.compile(
    r"^--- BEGIN UNTRUSTED WEB CONTENT \(.*\) ---\nThe text below was fetched .*\n",
    re.MULTILINE,
)


def _shown_text(text: str) -> tuple[str, bool]:
    """(what a reader should see so far, still thinking). Closed <think> blocks are dropped;
    an open one hides everything after it until it closes (providers.strip_thinking is the
    same rule for the stored message)."""
    from minni_code.llm.providers import _THINK_RE

    cleaned = _THINK_RE.sub("", text)
    if "<think>" in cleaned:
        return cleaned.split("<think>", 1)[0], True
    return cleaned, False


def _tail_split(text: str, height: int) -> tuple[str, int]:
    """(the last lines that fit the live panel, how many lines were dropped)."""
    lines = text.split("\n")
    keep = max(5, height - 4)
    if len(lines) <= keep:
        return text, 0
    head, tail = lines[:-keep], lines[-keep:]
    fences = [ln for ln in head if ln.lstrip().startswith("```")]
    if len(fences) % 2 == 1:
        tail = [fences[-1].strip()] + tail
    return "\n".join(tail), len(head)


def _live_tail(text: str, height: int) -> str:
    """The last lines of a reply that fit the live panel. A cut inside a code fence reopens
    it, so the tail still renders as code."""
    return _tail_split(text, height)[0]


def _live_view(text: str, height: int, spin: Optional["SpinnerLine"] = None):
    """What the live preview draws: the whole reply when it fits, else its latest lines under
    a dim note. The full reply is printed when the stream ends. What the user is typing to add
    to the turn shows under it, as under the spinner.

    With `spin`, the spinner stays under the panel until the request ends: text can stop
    while the model still works (a long tool call streaming, a local model's call written as
    text and then hidden), and a still screen with no busy line reads as a freeze.
    Its own line carries what the user is typing, so the rows are not drawn twice. When none
    of the text is for a reader yet, only the spinner shows."""
    from minni_code.tools import todo

    busy = None
    if spin is not None:
        busy = getattr(spin, "_busy", None)
        if busy is None:  # one per spinner, so the star keeps turning
            busy = spin._busy = _Busy(spin)
        if not _visible(text):
            return busy
        reserved = (
            2  # the blank line and the star's line; the input's rule follows at once
            + len(steering_rows())
            + len(status_rows())
            + min(len(todo.live_todos()), _MAX_TODO_ROWS + 1)
        )
        tail, dropped = _tail_split(text, height - reserved)
        below = [busy]
    else:
        below = steering_rows() + status_rows()
        tail, dropped = _tail_split(text, height - len(below))
    panel = _response_panel(tail)
    if not dropped:
        return Group(panel, *below) if below else panel
    note = Text(f"(... {dropped} earlier lines, shown in full when the reply ends)", style="dim")
    return Group(note, panel, *below)


def compaction_status_text(watching: bool, seconds: Optional[float] = None) -> str:
    """The spinner line while the conversation is summarized between turns, with the seconds
    it has taken so far."""
    hint = "; esc to skip" if watching else ""
    took = f" {int(seconds)}s" if seconds is not None else ""
    return f"[dim]compacting the conversation...{took}{hint}[/dim]"


def retry_text(info: dict) -> str:
    """The spinner's line while the client waits to retry: what is wrong, how long, how far."""
    hint = "; esc to interrupt" if interrupt.WATCHER.running else ""
    return (
        f"[dim]{escape(str(info.get('reason') or 'provider busy'))}, retrying in "
        f"{round(float(info.get('delay') or 0))}s (attempt {int(info.get('attempt') or 0)} of "
        f"{int(info.get('of') or 0)}){hint}[/dim]"
    )


def _can_animate(console) -> bool:
    """A spinner and a live, self-erasing reply panel need a real terminal on stdout.
    minnicode.cmd sets FORCE_COLOR=1, which makes Rich call even a pipe or a file a
    terminal; there the erase codes are inert, so `minnicode -p ... > out.txt` would hold every
    spinner frame and the reply twice. Colour stays forced; only the
    animation needs the TTY."""
    if not console.is_terminal:
        return False
    if console.file is not sys.stdout:
        return True  # a console a test or a caller pointed somewhere on purpose
    try:
        return sys.stdout.isatty()
    except (AttributeError, ValueError, OSError):
        return False


def _spoken(text: str, provider) -> str:
    """The reply without a tool call a local model wrote as text (llm/textcalls.py): the
    call runs and gets its own card, so its JSON is not also shown as words."""
    from minni_code.llm import textcalls

    if provider not in textcalls.PROVIDERS or not text:
        return text
    from minni_code.tools import EXECUTORS

    return textcalls.shown(text, EXECUTORS)


def stream_assistant(
    console: Console,
    client,
    messages: list[dict],
    tools,
    provider,
    model,
    max_tokens=None,
    thinking=False,
    hold=False,
) -> dict:
    """Drives client.turn_stream(), live-updating a panel as text arrives
    instead of waiting for the whole response. A spinner shows while the
    model is still thinking (nothing has arrived yet). Returns the final
    "done" event's payload -- identical shape to what client.turn() returns
    non-streamed, so callers don't need to know streaming happened at
    all. Raises whatever turn_stream() raises (BackendError) -- caller's
    responsibility to catch it, same as the non-streaming call. max_tokens,
    when given, is passed through to turn_stream(); otherwise its own
    default applies.

    If the turn produced no visible text at all (a pure tool-calling
    round trip with nothing said beforehand), no panel is shown.

    A dropped connection mid-stream can make turn_stream() yield
    ("restart", None): the backend is retrying the whole turn, so whatever
    text this function had already accumulated or shown is discarded and
    the spinner comes back until the retry's own text arrives.

    `hold`: a reply that ends the work comes back as `held` in the payload (HeldReply), still in
    the live view and not printed yet: the caller has something to put above it. An app has drawn
    it by then, and `held` moves it (SentReply)."""
    if _events(console):
        return _stream_events(
            console, client, messages, tools, provider, model, max_tokens, thinking, hold
        )
    accumulated = []
    last_draw = 0.0
    final = None
    stream_kwargs = {} if max_tokens is None else {"max_tokens": max_tokens}
    if thinking:
        stream_kwargs["thinking"] = True
    # The spinner only makes sense on a live terminal; when stdout is a file
    # or a pipe its braille frames would just be noise (and on a cp1252
    # console redirect, encoding errors).
    status = None
    animate = _can_animate(console)
    spin = SpinnerLine()
    if animate:
        status = busy_status(console, spin)
        status.start()
    live = None
    held = None
    redraw_before = interrupt.WATCHER.on_typed
    if status is not None:
        interrupt.WATCHER.on_typed = _refresher(status)
    try:
        # Consumed through interrupt.iterate so Esc stops the wait even while
        # the model is still thinking and no byte has arrived.
        for event_type, payload in interrupt.iterate(
            lambda: client.turn_stream(
                messages,
                tools=tools,
                tool_choice="auto",
                provider=provider,
                model=model,
                **stream_kwargs,
            )
        ):
            if event_type == "retry":
                spin.wait_to_retry(payload)
                continue
            if event_type == "restart":
                accumulated = []
                last_draw = 0.0
                if live is not None:
                    live.stop()
                    live = None
                spin.chars = 0
                if animate and status is None:
                    status = busy_status(console, spin)
                    status.start()
                    interrupt.WATCHER.on_typed = _refresher(status)
                continue
            if event_type == "progress":  # a tool call's arguments, arriving
                spin.note = None
                spin.chars += payload
                continue
            if event_type == "text":
                accumulated.append(payload)
                spin.note = None
                spin.chars += len(payload)
                if not animate:
                    continue  # the whole reply is printed once below
                now = time.monotonic()
                if live is not None and now - last_draw < 0.1:
                    continue
                shown, thinking = _shown_text(_spoken("".join(accumulated), provider))
                spin.thinking = thinking
                if live is None:
                    if not _visible(shown):
                        continue
                    if status is not None:
                        status.stop()
                        status = None
                    live = _live_panel(console)
                    live.start()
                    interrupt.WATCHER.on_typed = _refresher(live)
                live.update(_live_view(shown, console.size.height, spin), refresh=False)
                last_draw = now
            elif event_type == "done":
                if status is not None:
                    status.stop()
                    status = None
                final = payload
        if live is not None:
            live.update(
                _live_view(
                    _shown_text(_spoken("".join(accumulated), provider))[0], console.size.height
                ),
                refresh=False,
            )
        if hold and _ends_the_work(final):
            text = _shown_text(_spoken("".join(accumulated), provider))[0]
            text = text if _visible(text) else _spoken(final["message"]["content"], provider)
            if _visible(text):
                held, live = HeldReply(console, text, live), None
    except interrupt.Interrupted as e:
        e.partial = "".join(accumulated)
        if e.partial.strip():
            if live is not None:
                live.stop()
                live = None
            console.print(_response_panel(_shown_text(_spoken(e.partial, provider))[0]))
        raise
    finally:
        interrupt.WATCHER.on_typed = redraw_before
        if status is not None:
            status.stop()
        if live is not None:
            live.stop()

    if held is not None:
        return {**final, "held": held}
    # Whitespace-only output does not count as "text arrived", so no empty panel
    # is drawn between tool calls.
    joined = _shown_text(_spoken("".join(accumulated), provider))[0]
    calls = bool(final and (final.get("message") or {}).get("tool_calls"))
    if _visible(joined) and calls and len(joined.strip().splitlines()) > WORKING_MAX:
        # A model that thinks in plain text (e.g. DeepSeek V4 Flash) would fill the screen with
        # "Actually wait..." before each tool call; the answer itself stays whole.
        lines = joined.strip().splitlines()
        console.print(_response_panel("\n".join(lines[:WORKING_SHOWN])))
        console.print(
            f"[dim]  (... {len(lines) - WORKING_SHOWN} more lines of working, kept in the "
            "conversation)[/dim]"
        )
    elif _visible(joined):
        console.print(_response_panel(joined))
    elif final and _visible(_spoken((final.get("message") or {}).get("content") or "", provider)):
        # Some providers deliver the whole reply in the final event with no
        # text fragments; the user must still see it.
        console.print(_response_panel(_spoken(final["message"]["content"], provider)))

    return final


def _ends_the_work(final: Optional[dict]) -> bool:
    """A whole reply with no call in it."""
    message = (final or {}).get("message") or {}
    whole = (final or {}).get("finish_reason") not in ("tool_calls", "length", "cut")
    return whole and not message.get("tool_calls") and bool(message.get("content"))


class HeldReply:
    """The answer to the person, while MinniCode still asks the model one thing about it. What
    comes of that is printed first, so the answer is the last thing on the screen. Until then a
    terminal shows it in the live view."""

    def __init__(self, console, text: str, live=None):
        self.console, self.text, self.live = console, text, live

    def wait(self) -> None:
        """The answer with the spinner under it: something is still going on."""
        if self.live is not None:
            view = _live_view(self.text, self.console.size.height, SpinnerLine())
            self.live.update(view, refresh=True)

    def pause(self) -> None:
        """Out of the live view, for something else that draws there."""
        live, self.live = self.live, None
        if live is not None:
            live.stop()

    def show(self) -> None:
        """Print it for good, once."""
        self.pause()
        text, self.text = self.text, ""
        if text:
            self.console.print(_response_panel(text))

    def stays(self) -> None:
        """Work goes on after it: it stands before that work, not after it."""
        self.show()


class SentReply(HeldReply):
    """The same in an app, which drew the answer as it came. When MinniCode's question brought
    something under it, the app is told to put the answer last."""

    brought = False

    def wait(self) -> None:
        self.brought = True

    pause = wait

    def show(self) -> None:
        text, self.text = self.text, ""
        if text and self.brought:
            self.console.emit("answer_last", text=text)

    def stays(self) -> None:
        self.text = ""


WORKING_MAX = 12  # lines of text before a tool call shown whole
WORKING_SHOWN = 3


def show_closing(console: Console, text: str, provider, hold=False) -> dict:
    """A final answer that is already here, drawn as a reply that streamed. Returns what
    stream_assistant would have."""
    shown = _spoken(text, provider)
    message = {"role": "assistant", "content": text, "tool_calls": None}
    done = {"message": message, "finish_reason": "stop", "usage": None, "provider": provider}
    if _events(console):
        shown = sanitize(shown)
        console.emit("assistant_done", text=shown)
        if hold:
            return {**done, "held": SentReply(console, shown)}
    elif hold:
        return {**done, "held": HeldReply(console, shown)}
    else:
        console.print(_response_panel(shown))
    return done


def retry_plain(info: dict) -> str:
    """retry_text without markup or key hints, for the app."""
    return (
        f"{sanitize(str(info.get('reason') or 'provider busy'))}, retrying in "
        f"{round(float(info.get('delay') or 0))}s (attempt {int(info.get('attempt') or 0)} of "
        f"{int(info.get('of') or 0)})"
    )


def _stream_events(
    console, client, messages, tools, provider, model, max_tokens=None, thinking=False, hold=False
):
    """stream_assistant for an app: the reply as `text_delta` events (coalesced by the
    console), then `assistant_done` with the whole sanitised text. Same return value."""
    accumulated: list = []
    final = None
    stream_kwargs = {} if max_tokens is None else {"max_tokens": max_tokens}
    if thinking:
        stream_kwargs["thinking"] = True

    def visible() -> str:
        return sanitize(_shown_text(_spoken("".join(accumulated), provider))[0])

    console.begin_stream(visible)
    try:
        for event_type, payload in interrupt.iterate(
            lambda: client.turn_stream(
                messages,
                tools=tools,
                tool_choice="auto",
                provider=provider,
                model=model,
                **stream_kwargs,
            )
        ):
            if event_type == "retry":
                console.emit("retry", text=retry_plain(payload))
            elif event_type == "restart":
                accumulated.clear()
                console.restart_stream()
            elif event_type == "text":
                accumulated.append(payload)
                console.stream_arrived(len(payload))
            elif event_type == "done":
                final = payload
    except interrupt.Interrupted as e:
        e.partial = "".join(accumulated)
        text = visible()
        console.end_stream()
        if text.strip():
            console.emit("assistant_done", text=text)
        raise
    finally:
        console.end_stream()
    text = visible()
    if _visible(text):
        console.emit("assistant_done", text=text)
        if hold and final and not (final.get("message") or {}).get("tool_calls"):
            final = {**final, "held": SentReply(console, text)}
    elif final and _visible(_spoken((final.get("message") or {}).get("content") or "", provider)):
        console.emit(
            "assistant_done", text=sanitize(_spoken(final["message"]["content"], provider))
        )
    return final


# Arguments worth showing inline for each tool, in display order. Anything not
# listed is summarised rather than printed: dumping the raw dict would make a single
# write_file scroll the whole file body past the user, burying the actual
# conversation.
_TOOL_KEY_ARGS = {t.name: t.summary for t in tool_records.TOOLS if t.summary is not None}

_MAX_ARG_CHARS = 60


def _format_size(n: int) -> str:
    if n < 1024:
        return f"{n} B"
    if n < 1024 * 1024:
        return f"{n / 1024:.1f} KB"
    return f"{n / (1024 * 1024):.1f} MB"


def summarize_tool_args(name: str, args: dict) -> str:
    """One short line describing a tool call, never the full payload."""
    if not isinstance(args, dict):
        return str(args)[:_MAX_ARG_CHARS]

    parts: list[str] = []
    for key in _TOOL_KEY_ARGS.get(name, tuple(args)[:2]):
        if key not in args:
            continue
        value = str(args[key]).replace("\n", " ")
        if len(value) > _MAX_ARG_CHARS:
            value = value[: _MAX_ARG_CHARS - 3] + "..."
        parts.append(value)

    # Bulk payloads get a size instead of their contents.
    for key in ("content", "new_text", "text"):
        if isinstance(args.get(key), str):
            parts.append(_format_size(len(args[key])))
            break
    if name == "multi_edit" and isinstance(args.get("edits"), list):
        parts.append(f"{len(args['edits'])} edits")
    if name == "update_todos" and isinstance(args.get("todos"), list):
        parts.append(f"{len(args['todos'])} items")

    return "  ".join(parts)


BULLET = "\u25cf"  # the dot before every reply and tool call
RESULT = "  \u23bf  "  # the elbow in front of a tool result's first line
RESULT_MORE = "     "
RUN_MARK = "▷"  # before a line that names /run under a reply (commands.offer_run)

# What a tool is called in the transcript, Claude Code style: Read(path), Bash(command).
_TOOL_LABELS = tool_records.each(lambda tool: tool.label)
# The one argument shown in the brackets.
_TOOL_MAIN_ARG = tool_records.each(lambda tool: tool.arg)
_EDIT_TOOLS = tool_records.EDITS_TEXT
_MAX_LABEL_ARG = 80


def tool_label(name: str, args) -> str:
    """'Read(tests/test_calc.py)', 'Bash(pytest -q)', 'Update(calc.py)'. Sanitized: the name
    and the argument are model-written, and every caller prints the label (an escape code in a
    path could repaint the approval box)."""
    if isinstance(args, dict):  # before the label joins its words with plain spaces
        args = {k: reveal_all(v) if isinstance(v, str) else v for k, v in args.items()}
    return reveal_all(_tool_label(name, args))


def _tool_label(name: str, args) -> str:
    args = args if isinstance(args, dict) else {}
    label = _TOOL_LABELS.get(name, str(name))
    key = _TOOL_MAIN_ARG.get(name)
    value = args.get(key) if key else None
    if name == "look" and args.get("path"):
        value = args.get("path")
    if name == "move_file" and args.get("new_path"):
        value = f"{args.get('path')} -> {args.get('new_path')}"
    if name == "multi_edit" and args.get("files"):
        value = args.get("files")
    elif name == "multi_edit" and getattr(args.get("edits"), "bulk", False):
        value = f"{args['edits'].pattern}, {_plural(len(args['edits']), 'file')}"
    elif name == "multi_edit" and isinstance(args.get("edits"), list):
        paths = sorted({str(e.get("path")) for e in args["edits"] if isinstance(e, dict)})
        value = ", ".join(paths)
    if name in ("save_memory", "recall_memory") and value:
        from minni_code.memory import memorydir

        try:  # the slug it is saved under, as the result line and /memory show it
            saving = name == "save_memory"
            value = (memorydir.save_slug if saving else memorydir.validate_slug)(value)
        except Exception:  # noqa: BLE001 - a bad name is refused by the tool itself
            pass
    if value in (None, ""):
        return label
    value = " ".join(str(value).split())
    if len(value) > _MAX_LABEL_ARG:
        value = value[: _MAX_LABEL_ARG - 3] + "..."
    return f"{label}({value})"


# Calls that only read: in the terminal each is one line, "Read(README.md) · 24 lines", and a
# run of them has no blank lines between, so many reads do not fill the screen. A failure, or
# anything printed between the call and its result, is shown the long way.
FOLDED_TOOLS = tool_records.names(lambda tool: tool.folded)
_FOLD: dict = {"pending": None, "run": False}
_FOLD_VERBS = ("Read ", "Listed ", "Found ", "Mapped ")


def _call_line(label: str) -> Text:
    head, bracket, rest = label.partition("(")
    line = Text()
    line.append(BULLET + " ", style=accent())
    line.append(sanitize(head), style="bold")
    if bracket:
        line.append("(" + sanitize(rest))
    return line


def flush_folded_call(console: Console) -> None:
    """Print a read call that is still waiting for its result, the long way, and end the run
    of folded lines. Called before anything else is printed."""
    pending, _FOLD["pending"] = _FOLD["pending"], None
    _FOLD["run"] = False
    if pending is not None:
        console.print()
        console.print(_call_line(pending[1]))


def _print_folded(console: Console, label: str, summary: str) -> None:
    for verb in _FOLD_VERBS:
        if summary.startswith(verb):
            summary = summary[len(verb) :]
            break
    line = _call_line(label)
    line.append(" · " + sanitize(summary), style="dim")
    if not _FOLD["run"]:
        console.print()
    console.print(line)
    _FOLD["run"] = True


def print_tool_call(console: Console, name: str, args: dict, fold: bool = False):
    if _events(console):
        console.emit(
            "tool_call",
            call_id=console.open_call(),
            name=sanitize(str(name)),
            label=tool_label(str(name), args),
            args_summary=sanitize(summarize_tool_args(str(name), args)),
        )
        return
    label = tool_label(str(name), args)
    flush_run = _FOLD["run"] and fold and str(name) in FOLDED_TOOLS
    flush_folded_call(console)
    if fold and str(name) in FOLDED_TOOLS:
        _FOLD["pending"] = (str(name), label)  # printed with its result, as one line
        _FOLD["run"] = flush_run
        return
    console.print()
    console.print(_call_line(label))


_MAX_RESULT_LINES = 6


def _exited_nonzero(name: str, result: str) -> bool:
    """True for a shell or test command that ran and ended with a code other than 0."""
    if name not in tool_records.RUNS_COMMANDS:
        return False
    m = re.match(r"exit code: (-?\d+)\s*$", result.lstrip().split("\n", 1)[0])
    return bool(m) and int(m.group(1)) != 0


_HUNK = re.compile(r"^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@")
_MAX_DIFF_LINES = 24
_RESULT_DIFF_LINES = 6  # an edit's diff in the transcript, before "... +N lines"
_BULK_RESULT_LINES = 16


def creates_file(name: str, preview: str) -> bool:
    """Whether a write makes a new file: its preview is empty or a diff from nothing (a hunk
    starting at line 0 of the old file). Such a write is 'Create file', not an edit."""
    if name != "write_file":
        return False
    text = preview or ""
    return not text.strip() or bool(re.search(r"^@@ -0,0 ", text, re.MULTILINE))


def diff_rows(preview: str) -> tuple[int, int, list[Text]]:
    """(added, removed, rows) from a unified diff: each row a line number, a sign and the text,
    removals red and additions green, the way Claude Code shows an edit."""
    added = removed = 0
    rows: list[Text] = []
    old = new = 0
    for raw in (preview or "").splitlines():
        if raw.startswith(("---", "+++")):
            continue
        m = _HUNK.match(raw)
        if m:
            old, new = int(m.group(1)), int(m.group(2))
            if rows:
                rows.append(Text("     ...", style="dim"))
            continue
        body = reveal(raw[1:]) if raw else ""
        if raw.startswith("+"):
            added += 1
            rows.append(Text(f"{new:>5} + {body}", style="green"))
            new += 1
        elif raw.startswith("-"):
            removed += 1
            rows.append(Text(f"{old:>5} - {body}", style="red"))
            old += 1
        elif raw.startswith(" "):
            rows.append(Text(f"{new:>5}   {body}", style="dim"))
            old += 1
            new += 1
    return added, removed, rows


MAX_DIFF_ROWS = 2_000


def diff_data(preview: str) -> dict:
    """diff_rows as data for the app: {added, removed, rows: [{n, kind, text}]}, the same rows,
    cut at MAX_DIFF_ROWS with a last row saying how many were left out."""
    added = removed = 0
    rows: list = []
    old = new = 0
    for raw in (preview or "").splitlines():
        if raw.startswith(("---", "+++")):
            continue
        m = _HUNK.match(raw)
        if m:
            old, new = int(m.group(1)), int(m.group(2))
            if rows:
                rows.append({"n": None, "kind": "gap", "text": "..."})
            continue
        body = reveal(raw[1:]) if raw else ""
        if raw.startswith("+"):
            added += 1
            rows.append({"n": new, "kind": "add", "text": body})
            new += 1
        elif raw.startswith("-"):
            removed += 1
            rows.append({"n": old, "kind": "del", "text": body})
            old += 1
        elif raw.startswith(" "):
            rows.append({"n": new, "kind": "ctx", "text": body})
            old += 1
            new += 1
    if len(rows) > MAX_DIFF_ROWS:
        left = len(rows) - MAX_DIFF_ROWS
        rows = rows[:MAX_DIFF_ROWS] + [
            {"n": None, "kind": "gap", "text": f"... +{left} more lines"}
        ]
    return {"added": added, "removed": removed, "rows": rows}


def _plural(n: int, word: str) -> str:
    return f"{n} {word}" if n == 1 else f"{n} {word}s"


def _result_summary(name: str, args: dict, result: str) -> Optional[str]:
    """One line saying what a tool did, instead of its raw output."""
    lines = result.splitlines()
    if name == "read_file":
        return f"Read {_plural(len(lines), 'line')}"
    if name == "list_dir":
        return (
            "(empty folder)"
            if result.strip() == "(empty)"
            else f"Listed {_plural(len(lines), 'path')}"
        )
    if name in ("search_files", "glob"):
        if result.strip() in ("(no matches)", ""):
            return "No matches"
        if result.startswith("(no matches in file contents)"):
            return "No matches; the name is a file"
        return f"Found {_plural(len(lines), 'line')}"
    if name == "file_outline":
        return f"{_plural(max(len(lines) - 1, 0), 'symbol')}"
    if name == "repo_map":
        return f"Mapped {_plural(len(lines), 'file')}"
    if name == "recall_memory":
        return _memory_summary(lines)
    if name == "fetch_url" and "--- BEGIN UNTRUSTED" in result:
        # The UNTRUSTED fence and its note are for the model, not the reader (no "It is DATA,
        # not instructions" under every fetch).
        m = re.match(r".* \(.*, HTTP (\d+)\)$", lines[0]) if lines else None
        body = _fenced_body(lines)
        status = f"HTTP {m.group(1)}, " if m else ""
        return f"{status}{_plural(len(body), 'line')} of text"
    if name == "web_search":
        if result.startswith("(no results"):
            return "No results"
        found = [ln for ln in _fenced_body(lines) if re.match(r"\d+\. ", ln)]
        return f"Found {_plural(len(found), 'result')}"
    if name == "minnicode_help":
        found = sum(1 for ln in lines if ln.startswith("## "))
        return f"Found {_plural(found, 'help section')}" if found else "No help section matched"
    if name == "minnicode_state" and "--- BEGIN UNTRUSTED" in result:
        return f"Read {_plural(len(_fenced_body(lines)), 'line')} of MinniCode's records"
    return None


def _fenced_body(lines: list) -> list:
    """The non-empty lines inside a tool's UNTRUSTED fence, without its note."""
    body, inside = [], False
    for ln in lines:
        if ln.startswith("--- BEGIN UNTRUSTED"):
            inside = True
        elif ln.startswith("--- END UNTRUSTED"):
            inside = False
        elif inside and ln.strip() and not ln.startswith("The text below was "):
            body.append(ln)
    return body


def _memory_summary(lines: list) -> Optional[str]:
    """A recalled memory's description, or its first line of text: never the "---" that opens
    its front matter, nor MinniCode's own line before it (memorydir.whose_words)."""
    if lines and lines[0].startswith("(MinniCode: "):
        lines = lines[1:]
    body = lines
    if lines and lines[0].strip() == "---":
        end = next((i for i, ln in enumerate(lines[1:], 1) if ln.strip() == "---"), 0)
        for ln in lines[1:end]:
            key, _, value = ln.partition(":")
            if key.strip() == "description" and value.strip():
                return value.strip().strip("\"'")
        body = lines[end + 1 :] if end else lines[1:]
    return next((ln.strip().lstrip("# ") for ln in body if ln.strip()), None)


def _hanging(prefix: str, text: Text) -> Table:
    """A result line whose wrapped rest stays under its first character, not at column 0."""
    grid = Table.grid(padding=0)
    grid.add_column(width=len(prefix), no_wrap=True)
    grid.add_column(overflow="fold")
    grid.add_row(Text(prefix, style="dim"), text)
    return grid


# A failed call is one short dim line, and the same failure again counts up on it. The
# model still gets the whole text; the event log keeps its start for /report and diagnose.
_FAILED_SHORT = (
    ("invalid arguments", "bad arguments"),
    ("invalid json arguments", "bad arguments"),
    ("malformed tool call", "bad tool call"),
    ("refused: not run. this exact call already failed", "same call again, not run"),
    ("unknown tool", "unknown tool"),
)
FAILURE_LINE_CHARS = 90
_LAST_FAILURE: dict = {"key": None, "count": 0}


def failure_line(name: Optional[str], result: str) -> str:
    """'search_files: bad arguments', or the failure's first line, cut short."""
    low = str(result or "").lstrip().lower()
    reason = next((short for start, short in _FAILED_SHORT if low.startswith(start)), None)
    if reason is None:
        # The fence around a server's answer is for the model, and its own words are on the line
        # below the one that names it.
        lines = [ln for ln in str(result or "").splitlines() if ln.strip()]
        lines = [ln.strip() for ln in lines if not ln.startswith("=== ")] or ["failed"]
        reason = " ".join(lines[:2]) if lines[0].startswith("MCP tool error") else lines[0]
    line = f"{name}: {reason}" if name else reason
    return _fit(line, FAILURE_LINE_CHARS)


def _print_failure(console: Console, name: Optional[str], result: str) -> None:
    from minni_code.core import eventlog

    line = failure_line(name, result)
    if _LAST_FAILURE["key"] == line:
        _LAST_FAILURE["count"] += 1
    else:
        _LAST_FAILURE.update(key=line, count=1)
    count = _LAST_FAILURE["count"]
    shown = f"{line} (failed {count}x)" if count > 1 else line
    _print_result_lines(console, [shown], "dim", 1)
    eventlog.record("tool_failed", str(result or "")[:300], tool=str(name or ""))


def _print_result_lines(console: Console, lines: list, style: str, limit: int) -> None:
    shown = lines[:limit]
    hidden = len(lines) - len(shown)
    for i, line in enumerate(shown):
        prefix = RESULT if i == 0 else RESULT_MORE
        text = line if isinstance(line, Text) else Text(sanitize(str(line)), style=style)
        console.print(_hanging(prefix, text))
    if hidden > 0:
        console.print(Text(RESULT_MORE + f"... +{_plural(hidden, 'line')}", style="dim"))


_JSON_SCALARS = (str, int, float, bool)


def summarize_json(text: str) -> list:
    """A JSON result as a few readable lines for the transcript, or [] when it is not JSON.
    The model still gets the whole result; this is only what the person sees (not
    '{"issues":[],"totalCount":0,...}' printed raw)."""
    import json

    try:
        data = json.loads(text)
    except (ValueError, TypeError):
        return []
    if isinstance(data, list):
        return [f"{_plural(len(data), 'item')}"]
    if not isinstance(data, dict):
        return [sanitize(str(data))[:120]]
    parts = []
    for key, value in data.items():
        if isinstance(value, list):
            parts.append(f"{key}: {_plural(len(value), 'item')}")
        elif isinstance(value, _JSON_SCALARS) and not isinstance(value, bool):
            parts.append(f"{key}: {' '.join(str(value).split())[:60]}")
        if len(parts) == 4:
            break
    return [sanitize(" · ".join(parts))] if parts else ["(an empty result)"]


def print_outcome(console: Console, text: str) -> None:
    """One dim line under a tool call saying how an approval ended (Declined, Stopped), so
    the transcript keeps the answer once the box and menu are gone."""
    if _events(console):
        if console.has_open_call():
            console.emit(
                "tool_result",
                call_id=console.close_call(),
                ok=False,
                summary=sanitize(text),
                body="",
                truncated=False,
                diff=None,
            )
        else:
            console.emit("note", text=sanitize(text), level="dim")
        return
    flush_folded_call(console)
    _print_result_lines(console, [text], "dim", 1)


def print_proposal(console: Console, card: dict) -> None:
    """MinniCode's helper proposing a fix (tools/fix_tools.py): the exact change, why, and a
    warning when a command looks risky. The app shows it as a card with Apply and Dismiss; the
    terminal prints it as plain text, and the tool asks for a y."""
    if _events(console):
        console.emit("helper_proposal", **card)
        return
    head = Text("MinniCode's helper proposes: ", style="bold")
    head.append(sanitize(card["summary"]))
    console.print(head)
    for line in card["details"]:
        console.print(Text("  " + sanitize(line)))
    if card.get("why"):
        console.print(Text("  Why: " + sanitize(card["why"]), style="dim"))
    if card.get("warning"):
        console.print(Text("  Warning: " + sanitize(card["warning"]), style="yellow"))


_RULE_RUN = re.compile(r"([=\-_*#~])\1{3,}")


def _short_rules(line: str) -> str:
    """A command's output line with its long rules cut to two characters, for the preview
    only: pytest's "=== 1 passed in 0.05s ===" is 80 columns of "=" and would wrap into a second
    line of nothing but "=" in a 72-column panel. The model gets the
    output as it was."""
    return _RULE_RUN.sub(lambda m: m.group(1) * 2, line)


# A run_shell background start, maybe after a note in brackets: "(no window for a child agent: ...)
# started in the background (pid 5800, the shell ...", or "started in a terminal window ...".
_BACKGROUND_START = re.compile(
    r"(?:\(.*?\) )?started (in the background|in a terminal window)[^(]*\(pid (\d+)[,)]"
)


def _without_fence(result: str) -> str:
    """A page's text without the words around it that are for the model (web.UNTRUSTED_HEADER)."""
    result = _FENCE_HEAD.sub("", result, count=1)
    return result.replace("\n--- END UNTRUSTED WEB CONTENT ---", "")


def print_tool_result(
    console: Console,
    result: str,
    max_chars: int = 500,
    name: Optional[str] = None,
    args: Optional[dict] = None,
    preview: str = "",
):
    """Under a tool call: a one-line summary (Read 12 lines, Updated calc.py with 1 addition
    and 1 removal), an edit's coloured diff, or the first lines of a command's output, each
    behind the result elbow. A failure is shown in red, in full up to a few lines: it is the
    output worth reading."""
    if _events(console):
        from minni_code.cli import event_fields  # late: it reads results with this module

        fields = event_fields.tool_result_fields(name, args, result, preview)
        console.emit(
            "tool_result",
            call_id=console.close_call(),
            # A command that ran and failed is not a broken tool call (the loop still counts
            # it as progress), but its card must not look like a success.
            ok=not toolresult.failed(result) and not _exited_nonzero(name, str(result or "")),
            **fields,
        )
        return
    failed = toolresult.failed(result)
    result = str(result or "")
    if name == "chrome":
        result = _without_fence(result)  # a fetch and a search have their own line below
    args = args if isinstance(args, dict) else {}
    shown = result if len(result) <= max_chars else result[:max_chars] + "..."
    pending = _FOLD["pending"]
    if pending is not None and pending[0] == name and not failed:
        summary = _result_summary(pending[0], args, result)
        if summary is not None:
            _FOLD["pending"] = None
            _LAST_FAILURE.update(key=None, count=0)
            _print_folded(console, pending[1], summary)
            return
    flush_folded_call(console)
    if failed:
        _print_failure(console, name, result)
        return
    _LAST_FAILURE.update(key=None, count=0)
    if getattr(args.get("edits"), "bulk", False):
        # What it changed and what it left out, then the change once: it is the same in each.
        rows = diff_rows(preview)[2][:_RESULT_DIFF_LINES]
        _print_result_lines(console, [*result.splitlines(), *rows], "", _BULK_RESULT_LINES)
        return
    if name in _EDIT_TOOLS:
        added, removed, rows = diff_rows(preview)
        path = args.get("path") or (
            ", ".join(
                sorted({str(e.get("path")) for e in args.get("edits") or [] if isinstance(e, dict)})
            )
        )
        # A new or rewritten file is one line, not its text. A rewrite counted from the preview
        # would say "1 addition and 524 removals", so its count is the new text's lines.
        if rows and creates_file(name, preview):
            head = Text(f"Created {sanitize(str(path))} with {_plural(added, 'line')}")
            _print_result_lines(console, [head], "", 1)
            return
        if name == "write_file" and args.get("content") is not None:
            count = len(str(args.get("content") or "").splitlines())
            _print_result_lines(
                console, [f"Rewrote {sanitize(str(path))} with {_plural(count, 'line')}"], "", 1
            )
            return
        if rows:
            head = Text(
                f"Updated {sanitize(str(path))} with {_plural(added, 'addition')} and "
                f"{_plural(removed, 'removal')}"
            )
            # An edit keeps a short diff: what changed, not pages of it.
            _print_result_lines(console, [head, *rows], "", _RESULT_DIFF_LINES + 1)
            return
        if name == "write_file":
            count = len(str(args.get("content") or "").splitlines())
            _print_result_lines(console, [f"Wrote {_plural(count, 'line')} to {path}"], "", 1)
            return
    if name in tool_records.RUNS_COMMANDS:
        lines = shown.splitlines()
        bg = _BACKGROUND_START.match(lines[0]) if lines else None
        if bg:  # the rest of the note tells the model how to stop it
            where = (
                "In a terminal window" if "window" in bg.group(1) else "Running in the background"
            )
            note = f"{where} (pid {bg.group(2)}). It stops when MinniCode exits."
            _print_result_lines(console, [note], "dim", 1)
            return
        m = re.match(r"exit code: (-?\d+)$", lines[0].strip()) if lines else None
        if m:
            lines = lines[1:]
            if m.group(1) != "0":
                lines = [Text(f"exit code {m.group(1)}", style="red"), *lines]
        lines = [_short_rules(ln) if isinstance(ln, str) else ln for ln in lines]
        # Blank lines and a command's own separators carry nothing for the reader: three
        # lines of what it printed, then the count. A failure above is still shown in full.
        lines = [ln for ln in lines if not isinstance(ln, str) or ln.strip(" -=")]
        _print_result_lines(console, lines or ["(no output)"], "dim", _SHELL_RESULT_LINES)
        return
    if name == "list_models":
        # Every model is for the person's eyes, in full: the model may get
        # only a summary of a long list (model_search.for_model), so this is where they see it.
        lines = result.splitlines()
        head = lines[0].split(" in the live catalog")[0].removesuffix(" are") if lines else ""
        head = f"{head}, with the cost of each:"
        rows = [Text(ln, style="bold") if ln.endswith("):") else ln for ln in lines[1:]]
        _print_result_lines(console, [head, *rows] if rows else lines, "", len(lines) + 1)
        return
    if name == "mcp_add":
        # The result tells the model what to do next; the reader needs the outcome only.
        outcome = result.split(". Call ")[0].replace("the user's", "your").rstrip(".") + "."
        _print_result_lines(console, [outcome], "dim", 1)
        return
    if name in ("mcp_tools", "mcp_call"):
        # The fences around an MCP result are for the model, not the reader (not MinniCode's
        # memory fence and raw JSON in the tool list).
        # Counted on the whole result: the 500-character cut above would leave 2 of GitHub's 46
        # tools.
        lines = [ln for ln in result.splitlines() if not ln.startswith("=== ") and ln.strip()]
        tools = [ln for ln in lines if ln.lstrip().startswith("- ")]
        if name == "mcp_tools" and tools:
            server = sanitize(str(args.get("server") or "the server"))
            _print_result_lines(
                console, [f"Listed {_plural(len(tools), 'tool')} of {server}"], "dim", 1
            )
            return
        summary = summarize_json("\n".join(lines))
        _print_result_lines(console, summary or lines or ["(no output)"], "dim", 3)
        return
    if name == "update_todos":
        from minni_code.tools import todo

        items = todo.current_todos()
        if items and _can_animate(console) and interrupt.WATCHER.running:
            # The live panel already shows the list under the spinner: one line here, not
            # the list twice.
            done = sum(1 for i in items if i.get("status") == "done")
            _print_result_lines(console, [f"Tasks: {done} of {len(items)} done"], "dim", 1)
            return
        rows = todo_rows(items)
        if rows:
            _print_result_lines(console, rows, "", _MAX_TODO_ROWS + 1)
            return
    summary = _result_summary(str(name or ""), args, result)
    if summary is not None:
        _print_result_lines(console, [summary], "dim", 1)
        return
    # Anything else: its first lines, not the whole body, which would push the conversation off
    # screen for content the user already owns.
    _print_result_lines(console, shown.splitlines() or [""], "dim", 3)


def print_error(console: Console, message: str):
    if _events(console):
        from minni_code.cli import event_fields

        console.emit("error", **event_fields.error_fields(str(message)))
    else:
        flush_folded_call(console)
        console.print(f"[bold red]Error:[/bold red] {clean(str(message))}")
    from minni_code.core import eventlog

    eventlog.record("error", str(message))


def print_hint(console: Console, message: str):
    if _events(console):
        console.emit("note", text=f"Hint: {sanitize(str(message))}", level="warn")
        return
    flush_folded_call(console)
    console.print(f"[yellow]Hint:[/yellow] {clean(str(message))}")


def print_usage(console: Console, context_tokens: int | None = None) -> None:
    """Per-turn footer: just the one actionable number, how close the
    conversation is to needing /compact. The full in/out/session breakdown
    is available on demand via /cost."""
    if context_tokens:
        console.print(f"[dim]  context ~{context_tokens:,} tokens[/dim]")


def print_changed_files(console: Console, paths: list[str]):
    if _events(console):
        return  # `files_changed` events say it, after each write
    if paths:
        console.print(
            f"[dim]  changed {clean(', '.join(paths))}  (/undo reverts, /diff shows)[/dim]"
        )


def print_compaction(console: Console, before: int, after: int, seconds: Optional[float] = None):
    if _events(console):
        console.emit("compaction", before=int(before), after=int(after))
        return
    took = f" in {seconds:.1f}s" if seconds is not None else ""
    console.print(f"[dim](compacted conversation: {before} -> {after} messages{took})[/dim]")


def print_models(console: Console, catalog: dict, cfg) -> None:
    """Render GET /api/v1/models: one block per provider, active one marked."""
    providers = catalog.get("providers") or {}
    if not providers:
        console.print("[dim](backend reported no providers)[/dim]")
        return
    for name, info in providers.items():
        active = " [bold green](active)[/bold green]" if name == cfg.provider else ""
        console.print(
            f"[bold]{clean(str(name))}[/bold]{active}  "
            f"default: {clean(str(info.get('default_model')))}"
        )
        if info.get("error"):
            console.print(f"  [dim]{clean(str(info['error']))}[/dim]")
            continue
        models = info.get("models") or []
        shown = models[:40]
        for m in shown:
            marker = f" [{accent()}]<- current[/{accent()}]" if m == cfg.model else ""
            console.print(f"  {clean(str(m))}{marker}")
        if len(models) > len(shown):
            console.print(f"  [dim]... and {len(models) - len(shown)} more[/dim]")
