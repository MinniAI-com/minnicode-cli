"""
/settings: an arrow-key menu for the things people change mid-session and want
to keep: the model, the keys, and the context/memory knobs. Changes
apply to the live session immediately and are written to the user config
(<root>/.minni_code/config.json), so they follow the user to every session. The
one exception is the test command, which belongs to the project and goes to
its .minnicode.json.

The menu is a small prompt_toolkit application (Up/Down, Enter, Esc, type to
filter) when the session has a real terminal, and a numbered list on the
plain console otherwise, so piped and scripted sessions still work. Both
paths share the same handlers: `choose` and `ask_text` are injected, which
is also how the tests drive the menu without a terminal.
"""

import contextlib
import json
import re
import threading
from pathlib import Path
from typing import Callable, Optional

from rich.console import Console

from minni_code import extensions
from minni_code.cli import ui
from minni_code.cli.input import active_reader
from minni_code.cli.ui import clean
from minni_code.core import atomic, filelock
from minni_code.core import config as config_module
from minni_code.core.config import MIN_COMPACT_TOKENS, USER_CONFIG_PATH, read_user_config_for_update
from minni_code.llm.client import BackendError

Option = tuple[object, str]
Chooser = Callable[[str, str, list, object], object]
Texter = Callable[[str, str, str], Optional[str]]

COMPACT_PRESETS: list[Option] = [
    (30_000, "30,000 tokens   small context models"),
    (60_000, "60,000 tokens"),
    (100_000, "100,000 tokens"),
    (150_000, "150,000 tokens  large context models"),
    (600_000, "600,000 tokens  default (the model's window lowers it)"),
    ("custom", "Custom..."),
]
REMINDER_PRESETS: list[Option] = [
    (0, "off"),
    (6, "every 6 tool turns"),
    (12, "every 12 tool turns   default"),
    (24, "every 24 tool turns"),
    ("custom", "Custom..."),
]

THINKING_OPTIONS: list[Option] = [
    ("off", "off   default: fastest"),
    ("auto", "auto: when it plans a message and after its tools failed"),
    ("on", "on: every step, slower"),
]


# --- persistence -------------------------------------------------------------


def save_user_settings(changes: dict, path: Optional[Path] = None) -> None:
    """Merge `changes` into the user config file. A None value removes the
    key, so the config falls back to its default instead of storing null."""
    path = Path(path or USER_CONFIG_PATH)  # looked up at call time: tests redirect it
    with filelock.locked(path):  # another MinniCode process may be saving a different key
        data = read_user_config_for_update(path)
        for key, value in changes.items():
            if value is None:
                data.pop(key, None)
            else:
                data[key] = value
        path.parent.mkdir(parents=True, exist_ok=True)
        atomic.write_text(path, json.dumps(data, indent=2) + "\n", private=True)


def one_line(text) -> str:
    """A menu label as one line of plain text: control, bidi and zero-width characters dropped
    (ui.sanitize), line breaks turned into spaces. Model names come from a provider's catalog
    and a project's config, so they are never trusted to draw the full-screen menu."""
    from minni_code.memory.loader import one_line as _one_line

    return _one_line(text).replace("\t", " ")


# --- dialogs (real terminal) ---------------------------------------------------


def _dialog_style():
    from prompt_toolkit.styles import Style

    accent = ui.theme_hex()
    return Style.from_dict(
        {
            # The terminal's own background, so nothing shows between the lines of the side
            # borders; prompt_toolkit's defaults are a blue screen and a white box.
            "dialog": "bg:default",
            "dialog.body": "bg:default #d0d0d0",
            "dialog frame.label": f"bg:default bold {accent}",
            "dialog frame.border": accent,
            "selected": f"bold {accent} reverse",
            "hint": "#808080",
        }
    )


# The boxes' look, matching the banner's rounded box: rounded corners, a column of space inside
# each side, and no wider than this, so a row does not stretch across a wide window.
DIALOG_MAX_W = 96


def _box_width() -> int:
    import shutil

    return min(shutil.get_terminal_size((100, 30)).columns - 4, DIALOG_MAX_W)


class _Boxed:
    """The banner's box for a full-screen question: rounded corners, the title in the top
    border at the left ("╭─ Models ───╮"), a column of space inside each side, centred on the
    terminal's own background. prompt_toolkit's Dialog draws square corners, "| Models |" in
    the middle, a black shadow and its own background, which shows between the lines of the
    side borders."""

    def __init__(self, title: str, body):
        from prompt_toolkit.layout import Dimension, HSplit, VSplit, Window
        from prompt_toolkit.widgets import Box, Label

        def line(char, **kw):
            return Window(char=char, style="class:frame.border", **kw)

        top = VSplit(
            [
                line("\u256d", width=1, height=1),
                line("\u2500", width=1, height=1),
                Label(f" {title} ", style="class:frame.label", dont_extend_width=True),
                line("\u2500", height=1),
                line("\u256e", width=1, height=1),
            ],
            height=1,
        )
        middle = VSplit(
            [
                line("\u2502", width=1),
                Box(body, padding_left=1, padding_right=1, padding_top=0, padding_bottom=0),
                line("\u2502", width=1),
            ]
        )
        bottom = VSplit(
            [
                line("\u2570", width=1, height=1),
                line("\u2500", height=1),
                line("\u256f", width=1, height=1),
            ],
            height=1,
        )
        frame = HSplit([top, middle, bottom], style="class:dialog.body")
        width = Dimension(max=_box_width(), preferred=_box_width())
        self.container = Box(body=frame, style="class:dialog", width=width)

    def __pt_container__(self):
        return self.container


def _dialog(title: str, body):
    """A full-screen question in MinniCode's look around `body`."""
    return _Boxed(title, body)


def _wrapped(text: str) -> str:
    """A box's words broken at spaces to fit the terminal: prompt_toolkit's Label breaks a long
    line anywhere ("an|d"). Paragraphs and short lines stay as they are."""
    import textwrap

    width = max(20, _box_width() - 6)
    return "\n".join(
        textwrap.fill(line, width, break_long_words=False, break_on_hyphens=False) if line else ""
        for line in (text or "").split("\n")
    )


def _fit_row(label: str) -> str:
    """A list row cut to the box with an ellipsis, so a row wider than the box does not lose its
    end with no sign of it. The box's border, padding and the "> " marker take 9 columns."""
    room = max(12, _box_width() - 9)
    return label if len(label) <= room else label[: room - 1].rstrip() + "\u2026"


def dialog_choose(title: str, text: str, options: list, default=None, search=None):
    """Full-screen list: Up/Down move, Enter picks, Esc/Ctrl+C backs out
    (returns None), typing filters the list by substring. `search`: more rows that only a
    filter shows (the first /settings screen finds any setting by its name)."""
    from prompt_toolkit.application import Application
    from prompt_toolkit.data_structures import Point
    from prompt_toolkit.key_binding import KeyBindings
    from prompt_toolkit.keys import Keys
    from prompt_toolkit.layout import Dimension, FormattedTextControl, HSplit, Layout, Window
    from prompt_toolkit.widgets import Label

    options = [(v, one_line(label)) for v, label in options]
    values = [v for v, _ in options]
    state = {"index": values.index(default) if default in values else 0, "query": ""}

    extra = [(v, one_line(label)) for v, label in (search or [])]

    def visible() -> list:
        q = state["query"].lower()
        if not q:
            return list(options)
        return [
            (v, label)
            for v, label in [*options, *extra]
            if q in label.lower() or q in str(v).lower()
        ]

    def fragments():
        rows = visible()
        if not rows:
            return [("class:hint", "   (nothing matches)")]
        out = []
        for i, (_, label) in enumerate(rows):
            if i == state["index"]:
                out.append(("class:selected", f" > {_fit_row(label)} \n"))
            else:
                out.append(("", f"   {_fit_row(label)} \n"))
        return out

    def hint():
        if state["query"]:
            return [("class:hint", f" filter: {state['query']}   (Backspace clears)")]
        rows = visible()
        selected = rows[state["index"]][0] if rows and state["index"] < len(rows) else None
        about = _hint(selected) if isinstance(selected, str) else None
        keys = " Up/Down move   Enter picks   Esc back   type to filter"
        # The row's hint broken at spaces like the box's text: cut at the edge it loses its end.
        about = " " + _wrapped(about).replace("\n", "\n ") + "\n" if about else ""
        return [("class:hint", about), ("class:hint", keys)]

    kb = KeyBindings()

    def _move(delta: int):
        n = len(visible())
        if n:
            state["index"] = max(0, min(n - 1, state["index"] + delta))

    @kb.add("up")
    def _up(event):
        _move(-1)

    @kb.add("down")
    def _down(event):
        _move(1)

    @kb.add("pageup")
    def _pgup(event):
        _move(-10)

    @kb.add("pagedown")
    def _pgdn(event):
        _move(10)

    @kb.add("home")
    def _home(event):
        state["index"] = 0

    @kb.add("end")
    def _end(event):
        state["index"] = max(0, len(visible()) - 1)

    @kb.add("enter")
    def _pick(event):
        rows = visible()
        event.app.exit(result=rows[state["index"]][0] if rows else None)

    @kb.add("escape", eager=True)
    @kb.add("c-c")
    @kb.add("c-d")
    def _back(event):
        event.app.exit(result=None)

    @kb.add("backspace")
    def _erase(event):
        state["query"] = state["query"][:-1]
        state["index"] = 0

    @kb.add(Keys.Any)
    def _type(event):
        ch = event.data
        if ch and ch.isprintable():
            state["query"] += ch
            state["index"] = 0

    control = FormattedTextControl(
        fragments,
        focusable=True,
        show_cursor=False,
        key_bindings=kb,
        get_cursor_position=lambda: Point(0, state["index"]),
    )
    body = HSplit(
        [
            Label(text=_wrapped(text)),
            Window(
                control,
                # As tall as the rows shown (so a 3-row group list has no empty rows under it); a
                # filter that finds more grows it, up to 14.
                height=lambda: Dimension.exact(min(max(len(visible()), 1), 14)),
                wrap_lines=False,
            ),
            Window(FormattedTextControl(hint), height=Dimension(min=1, max=4)),
        ]
    )
    app = Application(
        layout=Layout(_dialog(title, body)),
        style=_dialog_style(),
        full_screen=True,
    )
    app.layout.focus(control)
    try:
        return app.run()
    except (EOFError, KeyboardInterrupt):
        return None


def dialog_text(title: str, text: str, default: str = "", secret: bool = False) -> Optional[str]:
    """Full-screen single-line input: Enter accepts, Esc/Ctrl+C cancels (None). `secret` hides
    what is typed (a pasted key)."""
    from prompt_toolkit.application import Application
    from prompt_toolkit.key_binding import KeyBindings
    from prompt_toolkit.layout import FormattedTextControl, HSplit, Layout, Window
    from prompt_toolkit.widgets import Label, TextArea

    kb = KeyBindings()

    @kb.add("escape", eager=True)
    @kb.add("c-c")
    @kb.add("c-d")
    def _cancel(event):
        event.app.exit(result=None)

    area = TextArea(text=default or "", multiline=False, password=secret)
    area.buffer.cursor_position = len(area.text)  # append by default, not prepend

    def _accept(buffer):
        area_app.exit(result=buffer.text)
        return True

    area.accept_handler = _accept
    body = HSplit(
        [
            Label(text=_wrapped(text)),
            area,
            Window(
                FormattedTextControl([("class:hint", " Enter accepts   Esc cancels")]), height=1
            ),
        ]
    )
    area_app = Application(
        layout=Layout(_dialog(title, body)),
        key_bindings=kb,
        style=_dialog_style(),
        full_screen=True,
    )
    area_app.layout.focus(area)
    try:
        return area_app.run()
    except (EOFError, KeyboardInterrupt):
        return None


# --- plain console fallback (pipes, tests, dumb terminals) -------------------


_asking = threading.local()


@contextlib.contextmanager
def _a_question():
    """While a plain menu or text box draws its question: _heard keeps results, not questions
    (so the Models screen does not open with the paste box's own steps)."""
    _asking.on = getattr(_asking, "on", 0) + 1
    try:
        yield
    finally:
        _asking.on -= 1


MAX_WRONG = 5  # wrong entries before a plain menu gives up, as if q was typed
# A row only the first launch's card has: there is nothing before it, so q quits.
FIRST_MENU_ROWS = ("Quit", "Start MinniCode")
SKIP_ROW = "Skip"  # a card with this row goes on without an answer: there q skips


SETUP_FIRST = "Setup comes first:"


def looks_like_a_message(typed: str) -> bool:
    """Words with a space between them, as a chat message would be, not a mistyped number."""
    return " " in typed.strip() and any(c.isalpha() for c in typed)


def plain_choose(console: Console):
    """The menu before a session starts (and in pipes and tests): the question in the setup
    box, each choice a number in the theme's colour, the one Enter picks marked."""

    def choose(title: str, text: str, options: list, default=None):
        from rich.text import Text

        rows, pick = Text(), None
        for i, (value, label) in enumerate(options, 1):
            rows.append(("\n" if i > 1 else "") + "  ")
            rows.append(str(i), style=f"bold {ui.accent()}")
            rows.append("  " + str(label))
            if value == default and default is not None:
                pick = i
                rows.append("   (Enter)", style=ui.SETUP_GREY)
        foot = "Type a number and press Enter."
        foot += f" Enter alone picks {pick}." if pick else ""
        # The first menu has no step to go back to: there q quits.
        quits = any(str(label) in FIRST_MENU_ROWS for _, label in options)
        skips = any(str(label) == SKIP_ROW for _, label in options)
        foot += " q quits." if quits else " q skips." if skips else " q goes back."

        def draw() -> int:
            with _a_question():
                ui.setup_card(console, title, text, rows, foot)
            return ui.card_width(console)

        def redraw() -> int:
            width = draw()
            console.print("[bold]> [/bold]", end="")
            return width

        drawn = draw()
        # A wrong entry asks again, rather than quitting MinniCode. Only q, or MAX_WRONG wrong
        # tries, leave.
        for _ in range(MAX_WRONG):
            try:
                if active_reader() is None:
                    with ui.redraw_when_narrower(console, drawn, redraw) as watch:
                        typed = _ask(console, "> ")
                    drawn = watch.drawn
                else:
                    typed = _ask(console, "> ")
            except (EOFError, KeyboardInterrupt):
                return None
            typed = (typed or "").strip()
            raw = typed.lower()
            if raw in ("", "q", "quit", "back"):
                return default if raw == "" else None
            if raw.isdigit() and 1 <= int(raw) <= len(options):
                return options[int(raw) - 1][0]
            way_out = "q quits" if quits else "q skips" if skips else "q goes back"
            enter = f" (Enter alone picks {pick})" if pick else ""
            if looks_like_a_message(typed):
                # A message typed at the first-run question gets a hint that this is setup, not
                # the same "not a number" line again. A plain line, not an error: nothing went
                # wrong.
                console.print(
                    f"{SETUP_FIRST} that looks like a message, and it was not sent. Type a "
                    f"number from 1 to {len(options)} and press Enter{enter}, or {way_out}.",
                    style=ui.SETUP_GREY,
                    markup=False,
                    highlight=False,
                )
                continue
            shown = typed if len(typed) <= 40 else typed[:37] + "..."
            ui.print_error(
                console,
                f"'{shown}' is not a number between 1 and {len(options)}. Type a number, or "
                f"{way_out}.",
            )
        return None

    return choose


ESC = "\x1b"


def plain_text(console: Console):
    def ask_text(title: str, text: str, default: str = "", secret: bool = False) -> Optional[str]:
        from rich.text import Text

        with _a_question():
            console.print()
            console.print(Text(title, style="bold"))
            if text:
                console.print(Text(text, style=ui.SETUP_GREY))
            if default:
                console.print(Text(f"Enter keeps {default}; - clears it.", style=ui.SETUP_GREY))
        try:
            raw = _ask_secret(console, "> ") if secret else _ask(console, "> ")
        except (EOFError, KeyboardInterrupt):
            return None
        if ESC in (raw or ""):
            # Esc goes back. Before a session's line editor runs, a hidden answer is read key by
            # key (getpass), so Esc arrives as text and would be checked as a 1-character key.
            return None
        raw = (raw or "").strip()
        if raw == "":
            return default
        if raw == "-":
            return ""
        return raw

    ask_text.inline = True  # asks on the next line, under what was just printed (onboarding)
    return ask_text


def _ask(console: Console, prompt: str) -> str:
    reader = active_reader()
    if reader is not None:
        return reader.ask(prompt)
    with _a_question():  # rich prints the prompt through console.print
        return console.input(f"[bold]{clean(prompt)}[/bold]")


def _ask_secret(console: Console, prompt: str) -> str:
    """Like _ask, not shown while typed and kept out of the history."""
    reader = active_reader()
    if reader is not None and hasattr(reader, "ask_secret"):
        return reader.ask_secret(prompt)
    with _a_question():
        return console.input(f"[bold]{clean(prompt)}[/bold]", password=True)


def takes_secret(ask_text) -> bool:
    """Whether a text driver can hide what is typed (the Desktop app's and the tests' may not)."""
    import inspect

    try:
        return "secret" in inspect.signature(ask_text).parameters
    except (TypeError, ValueError):
        return False


def pick_drivers(console: Console) -> tuple[Chooser, Texter]:
    reader = active_reader()
    if getattr(reader, "remote", False) is True:
        return reader.drivers()  # the Desktop app answers (frontend.EventReader)
    if reader is not None and reader.mode == "editor" and console.is_terminal:
        return dialog_choose, dialog_text
    return plain_choose(console), plain_text(console)


# --- the menu -----------------------------------------------------------------


def _saved(console: Console, what: str, where: str = "") -> None:
    where = where or str(USER_CONFIG_PATH)
    console.print(f"[dim]{clean(what)}  (saved to {clean(where)})[/dim]")


def _set_model(state, choose: Chooser, ask_text: Texter) -> None:
    cfg = state.cfg
    console = state.console
    from minni_code.cli import model_search

    value = None
    # Every model: NVIDIA and OpenRouter with each one's price and context, Claude and the local
    # model when set up; free and cheap first; a paid pick asks first, and a pick of another
    # provider switches to it (model_search).
    rows = model_search.catalog(state.client)
    if rows:
        picked = model_search.choose_row(
            state,
            "Model",
            model_search.intro(state, len(rows)),
            rows,
            extra=[("", f"provider default ({cfg.provider})")],
            choose=choose,
        )
        if picked is None:
            return
        provider, model = picked if picked else (cfg.provider, None)
        if not model_search.apply(state, provider, model, choose):
            return
        _mark_switch(state, cfg.provider, cfg.model)
    else:
        try:
            catalog = state.client.list_models()
        except BackendError as e:
            ui.print_error(console, str(e))
            catalog = {}
        info = (catalog.get("providers") or {}).get(cfg.provider) or {}
        if info.get("error"):
            ui.print_error(console, f"{cfg.provider}: {info['error']}")
        models = [str(m) for m in (info.get("models") or [])]
        options = []
        if models:
            options = [("", f"provider default   {info.get('default_model') or ''}".rstrip())]
            options += [(m, m) for m in models]
        if options:
            value = _pick_value(
                choose,
                f"Model  ({cfg.provider})",
                "Type to filter the catalog.",
                options,
                cfg.model or "",
            )
        else:
            value = ask_text(
                "Model id",
                "No catalog available; type a model id, empty = default.",
                cfg.model or "",
            )
        if value is None:
            return
        cfg.model = str(value).strip() or None
        _mark_switch(state, cfg.provider, cfg.model)
    # Session-only, not saved to config.json: every fresh launch starts on
    # config.DEFAULT_PROVIDER/DEFAULT_MODEL_ID regardless of whatever was picked here last time.
    console.print(
        f"[dim]model set to {clean(cfg.model or 'provider default')} ({clean(cfg.provider)}), "
        "for this session[/dim]"
    )


def _set_compact(state, choose: Chooser, ask_text: Texter) -> None:
    cfg = state.cfg
    current = (
        cfg.compact_at_tokens
        if cfg.compact_at_tokens in [v for v, _ in COMPACT_PRESETS]
        else "custom"
    )
    value = _pick_value(
        choose,
        "Compact at",
        "Context size (tokens) that triggers automatic compaction.",
        COMPACT_PRESETS,
        current,
    )
    if value is None:
        return
    if value == "custom":
        raw = ask_text(
            "Compact at (tokens)",
            f"A number, at least {MIN_COMPACT_TOKENS:,}.",
            str(cfg.compact_at_tokens),
        )
        if raw is None:
            return
        try:
            value = int(str(raw).replace(",", "").replace("_", "").strip())
        except ValueError:
            ui.print_error(state.console, f"'{raw}' is not a number")
            return
        if value < MIN_COMPACT_TOKENS:
            ui.print_error(
                state.console, f"compact_at_tokens must be at least {MIN_COMPACT_TOKENS:,}"
            )
            return
    cfg.compact_at_tokens = int(value)
    save_user_settings({"compact_at_tokens": cfg.compact_at_tokens})
    _saved(state.console, f"compaction at ~{cfg.compact_at_tokens:,} tokens")


def _set_reminder(state, choose: Chooser, ask_text: Texter) -> None:
    cfg = state.cfg
    current = (
        cfg.reminder_every if cfg.reminder_every in [v for v, _ in REMINDER_PRESETS] else "custom"
    )
    value = _pick_value(
        choose,
        "Reminders",
        "Tool turns between standing-rule reminders to the model.",
        REMINDER_PRESETS,
        current,
    )
    if value is None:
        return
    if value == "custom":
        raw = ask_text(
            "Reminder interval (tool turns)",
            "A whole number; 0 turns reminders off.",
            str(cfg.reminder_every),
        )
        if raw is None:
            return
        try:
            value = int(str(raw).strip())
        except ValueError:
            ui.print_error(state.console, f"'{raw}' is not a whole number")
            return
        if value < 0:
            ui.print_error(state.console, "the interval cannot be negative")
            return
    cfg.reminder_every = int(value)
    save_user_settings({"reminder_every": cfg.reminder_every})
    every = f"every {cfg.reminder_every} tool turns" if cfg.reminder_every else "off"
    _saved(state.console, f"reminders {every}")


def _set_thinking(state, choose: Chooser, ask_text: Texter) -> None:
    cfg = state.cfg
    value = _pick_value(
        choose,
        "Thinking",
        "Whether an NVIDIA or OpenRouter model thinks before it answers; Claude decides itself.",
        THINKING_OPTIONS,
        cfg.thinking,
    )
    if value is None:
        return
    cfg.thinking = str(value)
    save_user_settings({"thinking": cfg.thinking})
    _saved(state.console, f"thinking {cfg.thinking}")


def _set_test_command(state, choose: Chooser, ask_text: Texter) -> None:
    from minni_code.cli.commands import _save_project_config
    from minni_code.core.config import PROJECT_CONFIG_NAME
    from minni_code.memory import load_system_prompt
    from minni_code.tools import testing

    cfg = state.cfg
    raw = ask_text(
        "Test command",
        "Runs on /test and through run_tests. Belongs to the project, so it is saved there.",
        cfg.test_command or "",
    )
    if raw is None:
        return
    cfg.test_command = str(raw).strip() or None
    testing.configure(cfg.test_command, config_module.approved_commands(cfg))
    from minni_code.tools.fs import ToolError

    try:
        notice = _save_project_config(cfg, {"test_command": cfg.test_command})
    except ToolError as e:
        ui.print_error(state.console, f"test command not saved: {e}")
        return
    state.messages[0] = {"role": "system", "content": load_system_prompt(cfg)}
    _saved(state.console, f"test command: {cfg.test_command or '(not set)'}", PROJECT_CONFIG_NAME)
    if notice:
        state.console.print(f"[yellow]{clean(notice)}[/yellow]")


SAVE_SESSIONS_OFF_WARNING = (
    "MinniCode Desktop lists and reopens only saved sessions. With this off, new sessions are "
    "not written to disk: they do not appear in Recent sessions and cannot be reopened once "
    "they close. This also turns it off for the terminal."
)


def _sessions_dir() -> str:
    from minni_code.core.config import user_home_dir

    return str(user_home_dir() / "sessions")


def _set_save_sessions(state, choose: Chooser, ask_text: Texter) -> None:
    rows = [
        (True, f"on    every turn is saved to {_sessions_dir()} (resume with --continue)"),
        (False, "off   nothing is written to disk"),
    ]
    value = _pick_value(
        choose,
        "Save sessions",
        "Whether this and future sessions are written to disk.",
        rows,
        state.save_sessions,
    )
    if value is None:
        return
    if not value and in_app(state):
        sure = choose(
            "Turn off saving sessions?",
            SAVE_SESSIONS_OFF_WARNING,
            [("off", "Turn off anyway"), ("keep", "Keep saving sessions")],
            "keep",
        )
        if sure != "off":
            return
    state.save_sessions = bool(value)
    state.cfg.save_sessions = bool(value)
    save_user_settings({"save_sessions": bool(value)})
    _saved(state.console, f"save sessions {'on' if value else 'off'}")


def allowed_label(cfg) -> str:
    count = len(cfg.allowed_commands)
    return f"{count} for this folder" if count else "(none for this folder)"


def _set_allowed(state, choose: Chooser, ask_text: Texter) -> None:
    """The commands saved with 's' at a shell prompt for this folder: pick one to remove."""
    from minni_code.tools import testing

    cfg = state.cfg
    if not cfg.allowed_commands:
        state.console.print(
            "[dim]No saved commands for this folder. Answer s at a shell command's prompt "
            "to always allow it here.[/dim]"
        )
        return
    rows = [(rule, rule) for rule in cfg.allowed_commands] + [(None, "Back")]
    rule = choose(
        "Allowed commands",
        "Commands starting with these run without asking in this folder. Enter removes one.",
        rows,
        cfg.allowed_commands[0],
    )
    if rule is None:
        return
    confirm = choose(
        "Remove rule",
        f"{rule} will ask again before it runs.",
        [("remove", "Remove"), ("keep", "Keep")],
        "keep",
    )
    if confirm != "remove":
        return
    config_module.remove_allowed_command(cfg.root, rule)
    cfg.allowed_commands = [c for c in cfg.allowed_commands if c != rule]
    if state.auto is not None:
        state.auto.commands = config_module.approved_commands(cfg)
    testing.configure(cfg.test_command, config_module.approved_commands(cfg))
    _saved(state.console, f"{rule} asks again")


def _set_auto_mode(state, choose: Chooser, ask_text: Texter) -> None:
    rows = [
        (True, "on    edits, deletes, shell commands and pushes run without asking"),
        (False, "off   every risky tool asks"),
    ]
    value = _pick_value(
        choose, "Auto mode", "Remembered for this folder.", rows, bool(state.cfg.auto_mode)
    )
    if value is None:
        return
    state.cfg.auto_mode = bool(value)
    if state.auto is not None:
        state.auto.auto_mode = bool(value)
    config_module.save_auto_mode(state.cfg.root, bool(value))
    _saved(state.console, f"auto mode {'on' if value else 'off'}", "MinniCode's home, config.json")


def _set_admin_mode(state, choose: Chooser, ask_text: Texter) -> None:
    """Admin mode (admin.py): off by default, turned on only after its warning."""
    from minni_code.safety import admin

    rows = [
        (True, "on    system folders, machine commands, admin runs after Windows' prompt"),
        (False, "off   system folders and machine commands stay refused"),
    ]
    value = _pick_value(
        choose, "Admin mode", "For this computer, every session and folder.", rows, admin.on()
    )
    if value is None:
        return
    if value and not admin.on():
        sure = choose(
            "Turn on admin mode?",
            admin.WARNING,
            [("on", "Turn on admin mode"), ("keep", "Keep it off")],
            "keep",
        )
        if sure != "on":
            return
    admin.set_on(bool(value))
    _saved(state.console, f"admin mode {'on' if value else 'off'}")


def _set_helper_errors(state, choose: Chooser, ask_text: Texter) -> None:
    """Read my errors (in-chat help): whether minnicode_state may read MinniCode's
    event log and the project's fleet records, and feedback is kept. Off until the chat first
    asks; read from the file each time, so an open session follows a change at once."""
    from minni_code.tools import help_tools

    rows = [
        (True, "on    the helper reads MinniCode's errors here and keeps your feedback"),
        (False, "off   it asks the first time it needs them"),
    ]
    value = _pick_value(
        choose,
        "Read my errors",
        "MinniCode's helper in the chat. Nothing leaves this computer either way.",
        rows,
        help_tools.errors_allowed(),
    )
    if value is None:
        return
    help_tools.set_errors_allowed(bool(value))
    where = "MinniCode's home, config.json"
    _saved(state.console, f"read my errors {'on' if value else 'off'}", where)


def _set_memory_sources(state, choose: Chooser, ask_text: Texter) -> None:
    """Memory sources (memory_sources.py): how much is recorded about where each
    saved memory came from. Read live, so the next save follows a change at once."""
    from minni_code.memory import memory_sources

    rows = [
        ("trimmed", "trimmed  when, who, which session, outside mark (about 30 tokens a recall)"),
        ("full", "full     also the model, the first save and fleet agents (about 55)"),
        ("off", "off      only the mark for a memory saved after outside reading"),
    ]
    value = _pick_value(
        choose,
        "Memory sources",
        "Lines MinniCode adds to each saved memory, never the model. Nothing is added to "
        "every turn; only a recalled memory carries them. Later saves follow a change.",
        rows,
        memory_sources.level(),
    )
    if value is None:
        return
    saved = memory_sources.set_level(value)
    _saved(state.console, f"memory sources {memory_sources.WORDS[saved]}", "MinniCode's home")


def _set_memory_upkeep(state, choose: Chooser, ask_text: Texter) -> None:
    """Memory upkeep (memory/upkeep.py): whether a new session puts away project
    memories the model saved that name only deleted files or were not used for a long time.
    Read at each session start; the use log is written either way."""
    rows = [
        (True, "on    put away memories this project no longer uses; /memory keep undoes it"),
        (False, "off   every saved memory stays in the index until you /forget it"),
    ]
    value = _pick_value(
        choose,
        "Memory upkeep",
        "At the start of a new session, a memory the model saved that names only deleted "
        "files, or that was not used in 30 days and 30 sessions, moves out of the index. "
        "Nothing is deleted; memories you saved yourself never move.",
        rows,
        config_module.memory_upkeep(),
    )
    if value is None:
        return
    config_module.set_memory_upkeep(bool(value))
    _saved(state.console, f"memory upkeep {'on' if value else 'off'}", "MinniCode's home")


def _set_memory_delivery(state, choose: Chooser, ask_text: Texter) -> None:
    """Memory delivery (memory/delivery.py): whether a memory you saved is attached
    to your message when its trigger words appear. Read live, so the next message follows a
    change. "mine" is the default and the top: a memory the model saved is never delivered."""
    from minni_code.memory import delivery

    rows = [
        ("mine", "mine  a memory you saved comes up when your message mentions its triggers"),
        ("off", "off   nothing is attached; the model can still recall a memory by name"),
    ]
    value = _pick_value(
        choose,
        "Memory delivery",
        "When your message holds a saved memory's trigger words, MinniCode attaches that "
        "memory to the message: no model call, at most 2 a message and 5 a session, each once. "
        "Only memories you saved yourself. /memory shows each memory's triggers.",
        rows,
        delivery.mode(),
    )
    if value is None:
        return
    saved = delivery.set_mode(value)
    _saved(state.console, f"memory delivery {delivery.WORDS[saved]}", "MinniCode's home")


def _set_memory_capture(state, choose: Chooser, ask_text: Texter) -> None:
    """Memory capture, in trial (memory/proposals.py): whether a new session
    proposes memories from earlier sessions of the project. Nothing is saved until you accept."""
    from minni_code.memory import capture_setting

    rows = [
        ("propose", "propose  memories from earlier sessions, saved only when you accept (trial)"),
        ("off", "off      nothing is proposed"),
    ]
    value = _pick_value(
        choose,
        "Memory capture (trial)",
        "At a session's start, up to 3 memories each from 2 earlier sessions of the project: a "
        "test, lint or build command that passed in two pieces of work, a file you edited, or a "
        "sentence you wrote. No model call. /memory proposed accepts or drops them.",
        rows,
        capture_setting.mode(),
    )
    if value is None:
        return
    saved = capture_setting.set_mode(value)
    _saved(state.console, f"memory capture {capture_setting.WORDS[saved]}", "MinniCode's home")


def _set_helper_fixes(state, choose: Chooser, ask_text: Texter) -> None:
    """Fix things for me: whether the chat's helper may propose fixes as
    cards. Each is applied only by the user's Apply; off until the chat first asks."""
    from minni_code.tools import fix_tools

    rows = [
        (True, "on    the helper may propose fixes; each changes only when you apply it"),
        (False, "off   it asks the first time it has a fix to propose"),
    ]
    value = _pick_value(
        choose,
        "Fix things for me",
        "MinniCode's helper in the chat. It never applies a fix itself.",
        rows,
        fix_tools.fixes_allowed(),
    )
    if value is None:
        return
    fix_tools.set_fixes_allowed(bool(value))
    where = "MinniCode's home, config.json"
    _saved(state.console, f"fix things for me {'on' if value else 'off'}", where)


def _set_helper_reports(state, choose: Chooser, ask_text: Texter) -> None:
    """Send reports to Minni: whether /report and Settings may send a
    report to minniai.com, each one shown in full and sent only on the person's Send. Off until
    they say yes."""
    from minni_code.support import reports

    rows = [
        (True, "on    you may send a report; each is shown in full and sent only on your Send"),
        (False, "off   asked the first time you ask to send one"),
    ]
    value = _pick_value(
        choose,
        "Send reports to Minni",
        "Reports go to minniai.com only when you press Send. No report is ever sent on its own.",
        rows,
        reports.allowed(),
    )
    if value is None:
        return
    reports.set_allowed(bool(value))
    where = "MinniCode's home, config.json"
    _saved(state.console, f"send reports to Minni {'on' if value else 'off'}", where)


def _set_reports_ai(state, choose: Chooser, ask_text: Texter) -> None:
    """AI reading of reports: whether Minni's AI coding tools may read grouped counts that
    include a report sent from here. Ask each time (the default), always or never; a report
    sent keeps its answer."""
    from minni_code.support import reports

    rows = [
        ("ask", "ask each time   the report preview asks before you send"),
        ("always", "always          yes for every report"),
        ("never", "never           no for every report"),
    ]
    value = _pick_value(choose, "AI reading of reports", reports.AI_WHY, rows, reports.ai_reading())
    if value is None:
        return
    reports.set_ai_reading(value)
    _saved(state.console, f"AI reading of reports {value}", "MinniCode's home, config.json")


def _report_rows(found) -> list:
    rows = []
    for item in found.reports:
        when = item["received_at"][:10] or "?"
        until = item["delete_after"][:10] or "?"
        rows.append((item["report_id"], f"{item['report_id']}  sent {when}, kept until {until}"))
    return rows + [(None, "Back")]


def _say(console, text: str, ok: bool = True) -> None:
    console.print(text, style="dim" if ok else "yellow", markup=False)


def _my_reports(state, choose: Chooser) -> None:
    """The reports minniai.com holds from this computer or account: pick one to delete it."""
    from minni_code.support import reports

    console = state.console
    found = reports.list_sent()
    _say(console, found.text, found.ok)
    if not found.ok or not found.reports:
        return
    intro = f"{found.text} {reports.LIST_NOTE}"
    picked = choose("Your reports at Minni", intro, _report_rows(found), None)
    if not picked:
        return
    sure = choose(
        f"Report {picked[:8]}",
        "Delete it from Minni? This computer's copy goes too.",
        [("delete", "Delete it from Minni"), (None, "Back")],
        None,
    )
    if sure == "delete":
        done = reports.delete_sent(picked)
        _say(console, done.text, done.ok)


def _set_reports(state, choose: Chooser, ask_text: Texter) -> None:
    """Reports to Minni: send one now, see or delete the ones minniai.com holds, or
    delete this computer's copies of what was sent."""
    from minni_code.support import reports

    console = state.console
    copies = reports.copies()
    rows = [
        ("send", "Send a report now      shown in full first; nothing goes without Send"),
        ("list", "See my reports at Minni   and delete one"),
        ("delete_all", "Delete all my reports at Minni"),
        ("copies", f"Delete this computer's copies   {len(copies)} kept in MinniCode's home"),
    ]
    action = choose("Reports to Minni", "What minniai.com holds is yours to delete.", rows, "send")
    if action == "send":

        def ask() -> str:
            yes = choose(reports.ASK, reports.ASK_WHY, [(True, "Yes"), (False, "Not now")], False)
            return "yes" if yes else "no"

        def feedback(prompt: str):
            return ask_text("Feedback for Minni", prompt, "")

        reports.offer(
            console,
            state.cfg,
            state.auto,
            ask_text=feedback,
            roots=[r for r in (getattr(state, "project_root", None), state.cfg.root) if r],
            ask=ask,
        )
    elif action == "list":
        _my_reports(state, choose)
    elif action == "delete_all":
        sure = choose(
            "Delete all my reports at Minni",
            "Every report minniai.com holds from this computer (or your account) is deleted, "
            "and this computer's copies.",
            [("delete", "Delete them all"), (None, "Back")],
            None,
        )
        if sure == "delete":
            done = reports.delete_sent(None)
            _say(console, done.text, done.ok)
    elif action == "copies":
        gone = reports.delete_copies()
        _say(console, reports.COPIES_DELETED.format(n=gone) if gone else reports.NO_COPIES)


def _use_now(state, provider: str) -> None:
    """Switch the running session to a provider's default model, the way /provider does.
    A switch made in /settings applies to this session, not only from the next launch. The
    ENVIRONMENT turn is refreshed when /settings returns."""
    cfg = state.cfg
    if provider in config_module.KEY_PROVIDERS:
        if not config_module.ready_key(cfg, getattr(state, "client", None), provider):
            ui.print_error(state.console, f"No {provider} key could be read, so nothing changed.")
            return
    model = cfg.local_model if provider == "local" else config_module.DEFAULT_MODELS[provider]
    _mark_switch(state, provider, model)
    if cfg.provider == provider and cfg.model == model:
        return
    cfg.provider, cfg.model = provider, model
    state.console.print(f"[dim]provider set to {clean(provider)}, model {clean(model)}[/dim]")


def in_app(state) -> bool:
    """True when this Settings runs in Desktop's control agent (serve sets `in_app` on its
    scratch state), where "this session" is not the session on screen: the app switches that
    one from `switched_to` once Settings closes."""
    return getattr(state, "in_app", False) is True


def _mark_switch(state, provider: str, model) -> None:
    """Record the provider the user asked to use now, even when the state is already on it:
    in Desktop the state is the control agent's, and the session on screen may not be."""
    try:
        state.switched_to = (provider, model)
    except AttributeError:  # a state that takes no new attributes has no app to tell
        pass


def _offer_start(state, provider: str, choose: Chooser) -> None:
    """After a provider is set up here: should every session start on it? Saving either
    answer means the launch never asks again. Yes also switches this session to it."""
    from minni_code.cli import onboarding

    cfg = state.cfg
    current = config_module.route_of(cfg)[0]
    if current == provider and cfg.start_provider == provider:
        return
    label = onboarding.start_label(cfg, provider)
    answer = choose(
        "Start on this from now on?",
        f"Every new session would start on {label}, and this session switches to it now.",
        [("yes", f"Yes, start on {label}"), ("no", f"No, keep starting on {current}")],
        "no",
    )
    # A no keeps what sessions started on before this was set up, which `current` may not be now.
    before = [p for p in config_module.available_of(cfg) if p != provider]
    kept = cfg.start_provider or (before[0] if before else provider)
    cfg.start_provider = provider if answer == "yes" else kept
    if cfg.start_provider not in config_module.available_of(cfg):
        cfg.start_provider = provider
    save_user_settings({"start_provider": cfg.start_provider})
    _saved(state.console, f"sessions start on {onboarding.start_label(cfg, cfg.start_provider)}")
    if answer == "yes":
        _use_now(state, provider)


def _set_start(state, choose: Chooser, ask_text: Texter) -> None:
    from minni_code.cli import onboarding

    cfg = state.cfg
    ready = config_module.available_of(cfg)
    if not ready:
        ui.print_error(state.console, "Set up a key or a local model first.")
        return
    current = config_module.route_of(cfg)[0]
    picked = _pick_value(
        choose,
        "Start on",
        "What every new session starts on. This session switches to it right away too.",
        [(p, onboarding.start_label(cfg, p)) for p in ready],
        current,
    )
    if picked is None or picked not in ready:
        return
    cfg.start_provider = picked
    save_user_settings({"start_provider": picked})
    _saved(state.console, f"sessions start on {onboarding.start_label(cfg, picked)}")
    _use_now(state, picked)


def _use_or_replace(state, provider: str, label: str, choose: Chooser) -> bool:
    """With a key already saved, a provider's row offers to switch to it before anything
    else, so switching providers never asks for a key already given. True when the person wants to
    paste a new key."""
    choice = choose(
        f"{label} key",
        f"Your {label} key is saved ({_masked(getattr(state.cfg, f'{provider}_api_key'))}), only "
        "on this computer.",
        [
            ("use", f"Use {label} for this session"),
            ("replace", "Replace the key"),
            ("back", "Back"),
        ],
        "use",
    )
    if choice == "use":
        _use_now(state, provider)
    return choice == "replace"


# What a key row says in /settings: the person is already here, so nothing about being asked
# once or about /settings, and no "backup" for a key they may not have.
KEY_INTROS = {
    "nvidia": (
        "Free: MinniCode then runs on Nemotron 3.5 Super VL. Make a key at "
        "build.nvidia.com/settings/api-keys and paste it here. It is saved only on this computer."
    ),
    "openrouter": (
        "Free, 50 requests a day. Make a key at openrouter.ai/settings/keys and paste it here. "
        "It is saved only on this computer."
    ),
}


def _set_openrouter_key(state, choose: Chooser, ask_text: Texter) -> None:
    from minni_code.cli import onboarding

    if config_module._has(state.cfg, "openrouter") and not _use_or_replace(
        state, "openrouter", "OpenRouter", choose
    ):
        return
    key = onboarding.ask_for_openrouter_key(
        state.console,
        choose,
        ask_text,
        title="OpenRouter key",
        intro=KEY_INTROS["openrouter"],
        leave="Back",
    )
    if not key:
        return
    state.cfg.openrouter_api_key = key
    state.client.set_openrouter_api_key(key)
    _offer_start(state, "openrouter", choose)


def _set_nvidia_key(state, choose: Chooser, ask_text: Texter) -> None:
    from minni_code.cli import onboarding

    if config_module._has(state.cfg, "nvidia") and not _use_or_replace(
        state, "nvidia", "NVIDIA", choose
    ):
        return
    key = onboarding.ask_for_nvidia_key(
        state.console,
        choose,
        ask_text,
        title="NVIDIA key",
        intro=KEY_INTROS["nvidia"],
        leave="Back",
    )
    if not key:
        return
    state.cfg.nvidia_api_key = key
    state.client.set_nvidia_api_key(key)
    _offer_start(state, "nvidia", choose)


def _set_anthropic_key(state, choose: Chooser, ask_text: Texter) -> None:
    from minni_code.cli import onboarding

    if config_module.ready_key(state.cfg, state.client, "anthropic") and not _use_or_replace(
        state, "anthropic", "Anthropic", choose
    ):
        return
    key = onboarding.ask_for_anthropic_key(state.console, choose, ask_text, leave="Back")
    if not key:
        return
    state.cfg.anthropic_api_key = key
    state.client.set_anthropic_api_key(key)
    state.client.anthropic_saved = True
    _offer_start(state, "anthropic", choose)


def _switch_to_claude(state) -> None:
    state.cfg.provider, state.cfg.model = "claude", config_module.DEFAULT_MODELS["claude"]
    _mark_switch(state, state.cfg.provider, state.cfg.model)
    state.console.print(f"[dim]provider set to claude, model {state.cfg.model}[/dim]")


def _set_claude(state, choose: Chooser, ask_text: Texter) -> None:
    from minni_code.cli import onboarding

    cfg = state.cfg
    app = in_app(state)
    others = [p for p in config_module.available_of(cfg) if p != "claude"]
    if cfg.use_claude:
        rows = [("switch", "Start on Claude" if app else "Use Claude for this session")]
        if others:
            rows.append(("off", "Turn off (start on your NVIDIA/OpenRouter key again)"))
        rows.append(("back", "Back"))
    else:
        rows = [("on", "Turn on and use it now"), ("back", "Back")]
    choice = choose(
        "Claude subscription",
        "Runs the Claude Code you installed and signed in to (`claude login`). MinniCode never "
        "sees your Claude login; it counts against your Claude plan's usage limits.",
        rows,
        rows[0][0],
    )
    if choice in ("on", "switch"):
        if choice == "on":
            if not onboarding.enable_claude(state.console, choose):
                return
            cfg.use_claude = True
        elif not onboarding.claude_ready(state.console):
            return
        _switch_to_claude(state)
        if app:
            # In Desktop, switching only the control agent's state would change nothing on
            # screen and leave new sessions on their old start. Picking Claude here makes it the
            # start.
            cfg.start_provider = "claude"
            save_user_settings({"start_provider": "claude"})
            if choice == "switch":  # "on" reported it already (onboarding.enable_claude)
                onboarding._key_result(state.console, "claude", "saved", onboarding.CLAUDE_ON)
            state.console.print(
                "[green]Claude is on.[/green] New sessions start on Claude, and the open "
                "session switches when you close Settings."
            )
        elif choice == "on":
            _offer_start(state, "claude", choose)
    elif choice == "off":
        if not others:
            ui.print_error(
                state.console, "Add an NVIDIA or OpenRouter key first, then turn it off."
            )
            return
        cfg.use_claude = False
        changes = {"use_claude": None}
        if cfg.start_provider == "claude":
            cfg.start_provider = ""
            changes["start_provider"] = None
        save_user_settings(changes)
        if cfg.provider == "claude":
            cfg.provider, cfg.model = config_module.route_of(cfg)
        _saved(state.console, "Claude subscription off")


_LOCAL_CHANGE = "change"
_LOCAL_FALLBACK = "fallback"
_LOCAL_REMOVE = "remove"


def _set_local(state, choose: Chooser, ask_text: Texter) -> None:
    """Set up, change or remove the model server on this computer, or let a local session
    fall back to the cloud (off by default: then the code never leaves the machine)."""
    from minni_code.cli import onboarding
    from minni_code.core.config import local_of, route_of

    cfg = state.cfg
    if cfg.local_port and cfg.local_model:
        fallback = "on" if cfg.local_cloud_fallback else "off"
        action = choose(
            "Local model",
            f"{cfg.local_model} at 127.0.0.1:{cfg.local_port}.",
            [
                (_LOCAL_CHANGE, "Pick another model or server"),
                (_LOCAL_FALLBACK, f"Use my cloud keys when it fails: {fallback}"),
                (_LOCAL_REMOVE, "Stop using a local model"),
            ],
            _LOCAL_CHANGE,
        )
        if action is None:
            return
        if action == _LOCAL_FALLBACK:
            cfg.local_cloud_fallback = not cfg.local_cloud_fallback
            save_user_settings({"local_cloud_fallback": cfg.local_cloud_fallback})
            state.client.set_local(local_of(cfg))
            if cfg.local_cloud_fallback:
                _saved(state.console, "a failing local model now moves on to your cloud keys")
            else:
                _saved(state.console, "a local session stays on this computer")
            return
        if action == _LOCAL_REMOVE:
            cfg.local_port, cfg.local_model = 0, ""
            changes = {"local_port": None, "local_model": None}
            if cfg.start_provider == "local":
                cfg.start_provider = ""
                changes["start_provider"] = None
            save_user_settings(changes)
            state.client.set_local(None)
            if cfg.provider == "local":
                cfg.provider, cfg.model = route_of(cfg)
            _saved(state.console, "no local model")
            return
    picked = onboarding.setup_local(state.console, choose, ask_text)
    if not picked:
        return
    cfg.local_port, cfg.local_model = picked
    state.client.set_local(local_of(cfg))
    cfg.provider, cfg.model = "local", cfg.local_model
    _offer_start(state, "local", choose)


def _masked(key: str) -> str:
    """A key's end, or "saved" for one not read yet (reading it would make macOS ask)."""
    return f"...{key[-4:]}" if len(key) >= 8 else "saved"


# The start provider in words, for the rows (not "claude (sonnet)").
_PROVIDER_WORDS = {
    "claude": "Claude subscription",
    "pro": "MinniCode Pro",
    "nvidia": "NVIDIA",
    "openrouter": "OpenRouter",
    "anthropic": "Anthropic",
    "local": "model on this computer",
}


def _route_words(cfg) -> str:
    provider, model = config_module.route_of(cfg)
    return f"{_PROVIDER_WORDS.get(provider, provider)} ({model})"


HANDLERS = {
    "nvidia_key": _set_nvidia_key,
    "openrouter_key": _set_openrouter_key,
    "anthropic_key": _set_anthropic_key,
    "claude": _set_claude,
    "local": _set_local,
    "start": _set_start,
    "model": _set_model,
    "compact": _set_compact,
    "reminder": _set_reminder,
    "thinking": _set_thinking,
    "test_command": _set_test_command,
    "save_sessions": _set_save_sessions,
    "memory_sources": _set_memory_sources,
    "memory_upkeep": _set_memory_upkeep,
    "memory_delivery": _set_memory_delivery,
    "memory_capture": _set_memory_capture,
    "allowed": _set_allowed,
    "auto_mode": _set_auto_mode,
    "admin_mode": _set_admin_mode,
    "helper_reads_errors": _set_helper_errors,
    "helper_fixes": _set_helper_fixes,
    "helper_sends_reports": _set_helper_reports,
    "reports_ai_reading": _set_reports_ai,
    "reports": _set_reports,
}


# The menu has two levels: four groups on the first screen, the settings of one
# group on the second. Each row shows a short value; what a row means is the hint line under
# the list, shown for the selected row only (HINTS, read by dialog_choose).
GROUPS = (
    (
        "provider",
        "Provider",
        ("start", "model", "claude", "openrouter_key", "nvidia_key", "anthropic_key", "local"),
    ),
    (
        "session",
        "Session",
        (
            "compact",
            "reminder",
            "thinking",
            "save_sessions",
            "memory_sources",
            "memory_upkeep",
            "memory_delivery",
            "memory_capture",
            "admin_mode",
            "helper_reads_errors",
            "helper_fixes",
            "helper_sends_reports",
            "reports_ai_reading",
            "reports",
        ),
    ),
    ("project", "This project", ("test_command", "allowed", "auto_mode")),
)


def plugged_rows() -> dict:
    """{key: the extension's own row} (extensions.SettingRow)."""
    return {row.key: row for row in extensions.current().settings_rows()}


def groups() -> tuple:
    """GROUPS with the extension's rows, each after the row it names."""
    out = []
    for group, title, keys in GROUPS:
        keys = list(keys)
        for row in plugged_rows().values():
            if row.after in keys:
                keys.insert(keys.index(row.after) + 1, row.key)
        out.append((group, title, tuple(keys)))
    return tuple(out)


def _handler(key: str):
    row = plugged_rows().get(key)
    return row.change if row else HANDLERS.get(key)


def _hint(key: str) -> str:
    row = plugged_rows().get(key)
    return row.hint if row else HINTS.get(key, "")


def _new_sessions_only(key: str) -> bool:
    row = plugged_rows().get(key)
    return row.new_sessions_only if row else key in NEW_SESSIONS_ONLY


# Where each setting here lives. Every row is offered by the terminal's /settings and by
# MinniCode Desktop's Settings ("Model, memory and other settings", run by the control agent).
# "shared": one setting for both. "project": shared, about one folder; Desktop offers it for
# the open session's project only. A row only one app may offer would be
# "terminal" and is left out of Desktop's (in_app); none is today. Desktop's own settings
# (theme, layout, sessions open at once, workspace, account, updates) live in its own code.
# tests/cli/test_settings_scope.py keeps every row here.
ROW_SCOPE = {
    "start": "shared",
    "model": "shared",
    "claude": "shared",
    "openrouter_key": "shared",
    "nvidia_key": "shared",
    "anthropic_key": "shared",
    "local": "shared",
    "compact": "shared",
    "reminder": "shared",
    "thinking": "shared",
    "save_sessions": "shared",
    "memory_sources": "shared",
    "memory_upkeep": "shared",
    "memory_delivery": "shared",
    "memory_capture": "shared",
    "admin_mode": "shared",
    "helper_reads_errors": "shared",
    "helper_fixes": "shared",
    "helper_sends_reports": "shared",
    "reports_ai_reading": "shared",
    "reports": "shared",
    "test_command": "project",
    "allowed": "project",
    "auto_mode": "project",
}
# In Desktop these change only sessions opened afterwards: an open session read them at its
# start. Said on the row there.
NEW_SESSIONS_ONLY = frozenset({"compact", "reminder", "save_sessions", "memory_upkeep"})
NEW_SESSIONS_MARK = "  (new sessions)"
NO_PROJECT_NOTE = "Open a session to change this project's settings: they belong to its folder."


def has_project(state) -> bool:
    """In Desktop, whether Settings was opened over a session's project (serve sets
    `project_root`); the terminal always has one, its working root."""
    return not in_app(state) or bool(getattr(state, "project_root", None))


def offered(state, key: str) -> bool:
    scope = ROW_SCOPE.get(key, "shared")
    if key == "claude" and not config_module.claude_offered():
        return False
    if not in_app(state):
        return True
    if scope == "terminal":
        return False
    return scope != "project" or has_project(state)


MENU_TITLE = "MinniCode settings"

HINTS = {
    "provider": "Your keys and local models, each with its status; where sessions start.",
    "session": "How a long session is kept small, whether it is saved, what the helper may do.",
    "project": "Settings saved for this folder only.",
    "start": "Which provider every new session starts on. This session switches to it too.",
    "model": "The model for this session only; the provider's default when empty.",
    "claude": "Run on your own Claude subscription through the installed claude command.",
    "openrouter_key": "Use OpenRouter now, or add or replace your key. 50 free requests a day.",
    "nvidia_key": "Use NVIDIA now, or add or replace your key. Free key.",
    "anthropic_key": "Claude on your own Anthropic API key, paid per use to Anthropic.",
    "local": "Ollama, LM Studio or another server on this computer. Nothing leaves it.",
    # The Models screen's rows (models_screen.py) and the start choices share these.
    "nvidia": "A free NVIDIA key. Runs Nemotron 3.5 Super VL.",
    "openrouter": "An OpenRouter key: free, 50 requests a day. The backup when NVIDIA is busy.",
    "anthropic": "Claude on your own Anthropic API key. Anthropic bills you for what you use.",
    "compact": "Older turns are summarized once the conversation passes this many tokens.",
    "reminder": "How often the working rules are repeated during a long run of tool calls.",
    "thinking": "Whether an NVIDIA or OpenRouter model thinks first: slower, sometimes smarter.",
    "save_sessions": "Keep each session on disk so --continue and --resume can reopen it.",
    "memory_sources": "What each saved memory records about where it came from.",
    "memory_upkeep": "Put away memories this project no longer uses when a session starts.",
    "memory_delivery": "Attach a memory you saved to your message when it mentions its triggers.",
    "memory_capture": "Trial: propose memories from earlier sessions, saved only when you accept.",
    "admin_mode": "System folders, machine commands and admin runs (Windows asks each time).",
    "helper_reads_errors": "Let the chat read MinniCode's errors and records; keep feedback.",
    "helper_fixes": "Let the chat propose fixes as cards; each changes only when you apply it.",
    "helper_sends_reports": "Let /report send Minni a scrubbed report, shown in full first.",
    "reports_ai_reading": "Whether Minni's AI tools may read counts that include your reports.",
    "reports": "Send a report now, or see and delete the reports Minni holds from you.",
    "test_command": "The command MinniCode runs when you ask it to test; saved for this folder.",
    "allowed": "Shell commands that run without asking, for this folder.",
    "auto_mode": (
        "Run everything without asking in this folder; pull requests, merges and a few "
        "risky steps still ask."
    ),
}


def row_values(state) -> dict:
    """Every setting's label and its value in words: {key: (label, value)}."""
    from minni_code.memory import capture_setting, delivery, memory_sources
    from minni_code.safety import admin
    from minni_code.support import reports
    from minni_code.tools import fix_tools, help_tools

    cfg = state.cfg
    errors_on = help_tools.errors_allowed()
    fixes_on = fix_tools.fixes_allowed()
    reports_on = reports.allowed()
    provider, model = config_module.route_of(cfg)
    reminders = f"every {cfg.reminder_every} tool turns" if cfg.reminder_every else "off"
    local = "off"
    if cfg.local_port and cfg.local_model:
        local = f"{cfg.local_model} on port {cfg.local_port}"
    pairs = {
        "start": ("Start on", f"{_route_words(cfg)}"),
        "model": ("Model", f"{cfg.model or 'provider default'} ({cfg.provider})"),
        "claude": ("Claude plan", f"{'on' if cfg.use_claude else 'off'}"),
        "openrouter_key": (
            "OpenRouter key",
            (_masked(cfg.openrouter_api_key) if cfg.openrouter_api_key else "not set"),
        ),
        "nvidia_key": (
            "NVIDIA key",
            (_masked(cfg.nvidia_api_key) if cfg.nvidia_api_key else "not set"),
        ),
        "anthropic_key": (
            "Anthropic key",
            (
                _masked(cfg.anthropic_api_key)
                if cfg.anthropic_api_key
                else "saved" if getattr(cfg, "anthropic_saved", False) else "not set"
            ),
        ),
        "local": ("Local model", f"{local}"),
        "compact": ("Compact at", f"{cfg.compact_at_tokens:,} tokens"),
        "reminder": ("Reminders", f"{reminders}"),
        "thinking": ("Thinking", cfg.thinking),
        "save_sessions": ("Save sessions", f"{'on' if state.save_sessions else 'off'}"),
        "memory_sources": ("Memory sources", memory_sources.WORDS[memory_sources.level()]),
        "memory_upkeep": ("Memory upkeep", f"{'on' if config_module.memory_upkeep() else 'off'}"),
        "memory_delivery": ("Memory delivery", delivery.WORDS[delivery.mode()]),
        "memory_capture": ("Memory capture", capture_setting.WORDS[capture_setting.mode()]),
        "admin_mode": ("Admin mode", f"{'on' if admin.on() else 'off'}"),
        "helper_reads_errors": ("Read my errors", f"{'on' if errors_on else 'off'}"),
        "helper_fixes": ("Fix things for me", f"{'on' if fixes_on else 'off'}"),
        "helper_sends_reports": ("Send reports to Minni", f"{'on' if reports_on else 'off'}"),
        "reports_ai_reading": ("AI reading of reports", reports.ai_reading()),
        "reports": ("Reports to Minni", "send one, or see and delete yours"),
        "test_command": ("Test command", f"{cfg.test_command or 'not set'}"),
        "allowed": ("Allowed commands", f"{allowed_label(cfg)}"),
        "auto_mode": ("Auto mode", f"{'on' if cfg.auto_mode else 'off'}"),
        **{row.key: (row.label, row.value(state)) for row in plugged_rows().values()},
    }
    return pairs


def menu_rows(state) -> list:
    """Every setting row, flat, in group order: (key, 'Label  value')."""
    pairs = row_values(state)
    # One label column, as wide as the longest label shown plus two, so no label runs into its
    # value ("Send reports to Minni off").
    width = max(len(label) for label, _ in pairs.values()) + 2
    rows = {key: f"{label:<{width}}{value}" for key, (label, value) in pairs.items()}
    app = in_app(state)
    return [
        (key, one_line(rows[key]) + (NEW_SESSIONS_MARK if app and _new_sessions_only(key) else ""))
        for _, _, keys in groups()
        for key in keys
        if offered(state, key)
    ]


def group_summaries(state) -> tuple[dict, dict]:
    """Each group's title and a one-line summary of its settings."""
    cfg = state.cfg
    provider, model = config_module.route_of(cfg)
    reminders = f"reminders every {cfg.reminder_every}" if cfg.reminder_every else "reminders off"
    summaries = {
        "provider": _route_words(cfg),
        "session": f"compact at {cfg.compact_at_tokens // 1000}k, {reminders}",
        "project": (
            ("test command set" if cfg.test_command else "no test command")
            + (
                f", {len(cfg.allowed_commands)} allowed command"
                + ("s" if len(cfg.allowed_commands) != 1 else "")
                if cfg.allowed_commands
                else ", no allowed commands"
            )
            + (", auto mode on" if cfg.auto_mode else "")
        ),
    }
    if not has_project(state):
        summaries["project"] = "open a session to change these"
    titles = {key: title for key, title, _ in GROUPS}
    if not in_app(state):
        # The terminal's Provider group is the Models screen (models_screen.py).
        ready = config_module.available_of(cfg)
        titles["provider"] = "Models"
        summaries["provider"] = (
            f"start on {_route_words(cfg)}, {len(ready)} of 4 set up"
            if ready
            else "nothing set up yet"
        )
    return titles, summaries


def group_rows(state) -> list:
    """The first screen: one row per group with a one-line summary of its settings."""
    titles, summaries = group_summaries(state)
    return [(key, one_line(f"{titles[key]:<17} {summaries[key]}")) for key, _, _ in GROUPS]


# MinniCode Desktop draws a row as its name, its value and a line about it. The terminal's
# "Label   value" string would run together there, where runs of spaces collapse ("Admin mode
# off"), so the app gets these rows and the HINTS. The terminal's rows are unchanged.
APP_INTRO = "Choose a group to see and change its settings."
_APP_WORDS = {"on": "On", "off": "Off", "automatic": "Automatic", "not set": "Not set"}


def _app_value(key: str, value: str) -> tuple[str, str]:
    """A row's value for the app, and its state: "on", "off", "unset" or "none"."""
    value = one_line(value)
    if key == "anthropic_key" and value == "saved":
        return "Saved", "on"
    if key in ("openrouter_key", "nvidia_key", "anthropic_key"):
        return ("Not set", "unset") if value == "not set" else (f"Saved {value}", "on")
    if key == "local" and value != "off":
        return value, "on"
    if key == "allowed":
        return ("None", "unset") if value.startswith("(none") else (value, "none")
    if key == "reports":
        return "", "none"
    if key == "start":
        return _sentence(value), "none"
    state = {"on": "on", "off": "off", "not set": "unset"}.get(value, "none")
    if value.startswith("every "):
        value = "E" + value[1:]
    return _APP_WORDS.get(value, value), state


def app_rows(state, keys) -> list:
    """The app's rows for these settings: a name, a value, a state and the HINTS line."""
    pairs = row_values(state)
    rows = []
    for key in keys:
        label, value = pairs[key]
        shown, mark = _app_value(key, value)
        hint = _hint(key)
        if _new_sessions_only(key):
            hint = f"{hint} New sessions only."
        rows.append({"label": label, "detail": shown, "state": mark, "hint": hint})
    return rows


def _sentence(text: str) -> str:
    """A summary or a line as the app shows it, from a capital: "Compact at 60k, ..."."""
    text = one_line(text)
    return text[:1].upper() + text[1:] if " " in text else text


def app_groups(state) -> list:
    titles, summaries = group_summaries(state)
    return [
        {"label": titles[key], "detail": "", "state": "none", "hint": _sentence(summaries[key])}
        for key, _, _ in GROUPS
    ]


def app_choices(rows) -> list:
    """A setting's own values for the app: "on    every risky tool runs" is the name "On" and
    the line "Every risky tool runs"."""
    out = []
    for _, label in rows:
        name, rest = (re.split(r"\s{2,}", str(label).strip(), maxsplit=1) + [""])[:2]
        name = one_line(name)
        rest = _sentence(rest)
        out.append(
            {"label": _APP_WORDS.get(name, name), "detail": "", "state": "none", "hint": rest}
        )
    return out


def _in_app_choose(choose, title, intro, rows, current, info=None, current_value=False):
    """choose(), with the app's rows and marks when the app answers (frontend.drivers)."""
    if getattr(choose, "remote", False):
        return choose(title, intro, rows, current, info=info, current_value=current_value)
    return choose(title, intro, rows, current)


def _pick_value(choose, title, intro, rows, current):
    """One setting's own values; the app marks the one in effect now as Current."""
    info = app_choices(rows) if getattr(choose, "remote", False) else None
    return _in_app_choose(choose, title, intro, rows, current, info, current_value=True)


def rows_in(group: str, state) -> list:
    keys = dict((key, keys) for key, _, keys in groups())[group]
    return [row for row in menu_rows(state) if row[0] in keys]


def run_settings(state, choose: Optional[Chooser] = None, ask_text: Optional[Texter] = None):
    """The /settings loop. First screen: the groups; Enter opens one, Esc closes. Second
    screen: the group's settings; Enter changes one and comes back, Esc returns to the groups.
    A row key picked on the first screen (a scripted driver, a shortcut) opens that row
    directly and lands in its group afterwards. Every change is applied to the live session
    and persisted."""
    if choose is None or ask_text is None:
        default_choose, default_text = pick_drivers(state.console)
        choose = choose or default_choose
        ask_text = ask_text or default_text
    titles = {key: title for key, title, _ in GROUPS}
    group, last_group, last_row = None, "provider", None
    said: list = []  # what the last change printed: shown in the next box (_heard)
    app = getattr(choose, "remote", False)  # the app's words: no keys to press
    while True:
        if group is None:
            head = _with_said(
                said,
                APP_INTRO if app else "Enter opens a group, Esc closes. Type to find any setting.",
            )
            if choose is dialog_choose:
                choice = choose(
                    MENU_TITLE, head, group_rows(state), last_group, search=menu_rows(state)
                )
            else:
                choice = _in_app_choose(
                    choose, MENU_TITLE, head, group_rows(state), last_group, app_groups(state)
                )
            if choice in (None, "done"):
                return
            if choice == "project" and not has_project(state):
                with _heard(state, said):
                    state.console.print(f"[dim]{NO_PROJECT_NOTE}[/dim]")
                last_group = choice
                continue
            if choice == "provider" and not in_app(state):
                # The terminal's keys, Claude, local model and start live on one screen with
                # their status. Desktop keeps its rows.
                from minni_code.cli import models_screen

                last_group = choice
                said.clear()  # the screen shows its own results in its first line
                models_screen.run(state.console, state.cfg, choose, ask_text, state=state)
                continue
            if choice in titles:
                group, last_row = choice, None
                continue
        else:
            rows = rows_in(group, state)
            choice = _in_app_choose(
                choose,
                f"Settings > {titles[group]}",
                _with_said(
                    said, HINTS[group] if app else "Enter changes a setting, Esc goes back."
                ),
                rows,
                last_row,
                app_rows(state, [key for key, _ in rows]),
            )
            if choice is None:
                last_group, group = group, None
                continue
            if choice == "done":
                return
        handler = _handler(str(choice))
        if handler is None or not offered(state, str(choice)):
            return
        last_row = choice
        group = next((g for g, _, keys in groups() if str(choice) in keys), group)
        last_group = group or last_group
        with _heard(state, said):
            handler(state, choose, ask_text)


def _with_said(said: list, text: str) -> str:
    """A box's first line: what the last change said, so it is seen. The full-screen boxes cover
    the terminal, and a line printed under one is only found after leaving."""
    return "\n".join(said[-2:]) + f"\n\n{text}" if said else text


class _heard:
    """While a setting runs, keep the last two things it printed, as plain text, in `said`. The
    print still happens, so the transcript keeps it."""

    def __init__(self, state, said: list):
        self.console, self.said = state.console, said
        self.said.clear()

    def __enter__(self):
        console, said = self.console, self.said
        self.print = console.print
        self.had = "print" in getattr(console, "__dict__", {})  # an outer _heard's, kept

        def heard(*objects, **kwargs):
            from rich.text import Text

            words = [o for o in objects if isinstance(o, (str, Text))]
            text = " ".join(
                o.plain if isinstance(o, Text) else Text.from_markup(o).plain for o in words
            ).strip()
            line = one_line(text)
            if text and not getattr(_asking, "on", 0) and line not in said[-1:]:
                said[:] = [*said[-1:], line]  # the last two lines it printed, each once
            return self.print(*objects, **kwargs)

        try:
            console.print = heard
        except AttributeError:  # a console that takes no attribute keeps printing as it was
            pass
        return self

    def __exit__(self, *exc):
        try:
            if self.had:
                self.console.print = self.print
            else:
                del self.console.print
        except AttributeError:
            pass
        return False
