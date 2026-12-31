"""
Line editing for the interactive prompt: persistent history (Up/Down),
the slash menu (typing / lists the commands and skills), and multi-line input (Alt+Enter inserts a
newline; a line ending in a backslash continues on the next line).

Built on prompt_toolkit when stdin is a real terminal; otherwise (piped
input, tests, some IDE consoles) it falls back to Rich's plain
console.input() so scripted sessions keep working unchanged.

The active reader is registered here so approval prompts (safety.py) go
through the same input system as the main prompt: one terminal mode, one
set of key handlers, no mixing prompt_toolkit with the builtin input().
"""

import math
import sys
import time
from pathlib import Path
from typing import Callable, Iterable, Optional, Union

from minni_code import extensions
from minni_code.cli import ui, whole_words
from minni_code.core.config import USER_CONFIG_DIR


def _quiet_cpr() -> None:
    """prompt_toolkit prints "WARNING: your terminal doesn't support cursor position requests
    (CPR)" in a terminal that does not answer one (the Claude app's Terminal panel: under the
    banner on every launch). It manages without the answer; only the line goes."""
    try:
        from prompt_toolkit.application import Application
    except ImportError:
        return
    Application.cpr_not_supported_callback = lambda self: None


def _known_rows() -> None:
    """Where the terminal does not answer a cursor position request, the rows below the cursor
    come from MinniCode's own count (cursor_rows.py), so the input sits at the bottom and the
    status lines show (e.g. the Claude app's panel). A terminal that answers is asked, even
    when MinniCode counts there too (cursor_rows.answered)."""
    try:
        from prompt_toolkit.renderer import Renderer
    except ImportError:
        return
    ask = Renderer.request_absolute_cursor_position

    def request(self) -> None:
        from minni_code.cli import cursor_rows

        tracker = cursor_rows.active()
        if tracker is not None and not self.full_screen and not cursor_rows.answered():
            self._min_available_height = tracker.rows_below()
            return
        ask(self)

    Renderer.request_absolute_cursor_position = request


_PATCHED: list = []  # set once _quiet_cpr and _known_rows have run


def _patch_prompt_toolkit() -> None:
    if not _PATCHED:
        _PATCHED.append(True)
        _quiet_cpr()
        _known_rows()


class _ThenPatch:
    """prompt_toolkit's own loader, with the two patches above run as soon as the package has
    loaded. Its attributes are the real loader's; the module keeps the real loader after."""

    def __init__(self, loader) -> None:
        self._loader = loader

    def __getattr__(self, name):
        return getattr(self._loader, name)

    def create_module(self, spec):
        return self._loader.create_module(spec)

    def exec_module(self, module) -> None:
        self._loader.exec_module(module)
        module.__loader__ = self._loader
        if getattr(module, "__spec__", None) is not None:
            module.__spec__.loader = self._loader
        _patch_prompt_toolkit()


class _PatchOnImport:
    """The patches go on when prompt_toolkit first loads, not when this module does: importing
    prompt_toolkit costs about 0.25 s of every app engine start, which never shows a terminal
    prompt. Asks the other finders for the spec, so a frozen exe's own finder
    still loads it; anything else passes by."""

    def find_spec(self, name, path=None, target=None):
        if name != "prompt_toolkit" or _PATCHED:
            return None
        for finder in list(sys.meta_path):
            if finder is self or not hasattr(finder, "find_spec"):
                continue
            spec = finder.find_spec(name, path, target)
            if spec is not None:
                if spec.loader is not None and hasattr(spec.loader, "exec_module"):
                    spec.loader = _ThenPatch(spec.loader)
                return spec
        return None


if "prompt_toolkit" in sys.modules:
    _patch_prompt_toolkit()
elif not any(isinstance(f, _PatchOnImport) for f in sys.meta_path):
    sys.meta_path.insert(0, _PatchOnImport())

PromptText = Union[str, list]

HISTORY_PATH = USER_CONFIG_DIR / "history"
# How long a lone Esc waits for the rest of a key (Alt+Enter, an arrow) before it counts.
ESC_WAIT_S = 0.1
# How long the window must keep one size before the session is printed again at it.
RESIZE_SETTLE_S = 0.15
# Rows of the open slash menu; the rest scroll.
MENU_ROWS = 8
# An approval menu takes no answer for this long after it is first drawn: a key that soon was
# typed before anyone could read it (choose(guard=True)).
KEY_GUARD_S = 0.5

# Reserved for a run tracker (extensions.RunTracker.commands): shown only while one offers them,
# since for anyone else they do nothing.
RUN_COMMANDS = ("/spawn", "/approve")


def shown_commands() -> list:
    """The slash menu's commands, a run tracker's before /mcp."""
    extra = list(extensions.tracker().commands())
    at = SLASH_COMMANDS.index("/mcp")
    return SLASH_COMMANDS[:at] + extra + SLASH_COMMANDS[at:]


def command_hint(command: str) -> str:
    return COMMAND_HINTS.get(command) or extensions.tracker().commands().get(command, "")


SLASH_COMMANDS = [
    "/help",
    "/status",
    "/diff",
    "/run",
    "/undo",
    "/test",
    "/plan",
    "/go",
    "/init",
    "/review",
    "/memory",
    "/remember",
    "/forget",
    "/reflect",
    "/clear",
    "/compact",
    "/cost",
    "/usage",
    "/topup",
    "/star",
    "/context",
    "/worktree",
    "/cd",
    "/models",
    "/model",
    "/provider",
    "/sessions",
    "/settings",
    "/mcp",
    "/skills",
    "/plugins",
    "/instructions",
    "/agent",
    "/trust",
    "/auto",
    "/attach",
    "/paste",
    "/update",
    "/report",
    "/exit",
]

# One line each for the slash menu, short enough for an 80-column terminal; /help has the rest.
COMMAND_HINTS = {
    "/help": "every command and key",
    "/status": "root, branch, git status, model, usage",
    "/diff": "the unstaged git diff",
    "/run": "run the last reply's one-line command",
    "/undo": "put back the last turn's file changes",
    "/test": "run the project's test command",
    "/plan": "a numbered plan only; /go runs it",
    "/go": "run the last plan",
    "/init": "write MINNI.md; /init agents: AGENTS.md",
    "/review": "review the uncommitted diff, no edits",
    "/memory": "the project memory and saved memories",
    "/remember": "save a memory or a project rule",
    "/forget": "delete a saved memory",
    "/reflect": "one reusable note about the last task",
    "/clear": "forget the conversation, keep the session",
    "/compact": "summarize older turns now",
    "/cost": "token usage this session",
    "/usage": "tokens this session and plan or key limits",
    "/topup": "buy MinniCode Pro top-up credit online",
    "/star": "open MinniCode's GitHub page to star it",
    "/context": "what the next call carries, in tokens",
    "/worktree": "a branch in its own folder, for a 2nd agent",
    "/cd": "work in another folder, same conversation",
    "/models": "set up models and keys, or list them",
    "/model": "switch model for the next turn",
    "/provider": "switch provider for this session",
    "/sessions": "recent saved sessions",
    "/settings": "models and keys, session, this project",
    "/mcp": "your MCP servers and their state",
    "/skills": "your skills and this project's",
    "/plugins": "plugins you use or add, after a yes",
    "/instructions": "what shapes MinniCode, and from where",
    "/agent": "work as one of your agents (a role)",
    "/trust": "enable what .minnicode.json asks for",
    "/auto": "auto mode for this folder (PRs, merges ask)",
    "/attach": "attach a file or image to your next message",
    "/paste": "attach the clipboard image (a screenshot)",
    "/update": "install the latest MinniCode",
    "/report": "send Minni a report; you read it first",
    "/exit": "quit (the session is saved)",
}
HINT_WIDTH = 45

_ACTIVE: Optional["InputReader"] = None


def set_active_reader(reader: Optional["InputReader"]) -> None:
    global _ACTIVE
    _ACTIVE = reader


def active_reader() -> Optional["InputReader"]:
    return _ACTIVE


def prompt_style():
    """The input area's look in every theme: the rules and the status line on the terminal's
    own background (prompt_toolkit's toolbar is reverse video by default), '> ' and the mode
    in the theme's colours."""
    from prompt_toolkit.styles import Style

    accent = ui.theme_hex()
    return Style.from_dict(
        {
            "bottom-toolbar": "noreverse",
            "bottom-toolbar.text": "noreverse",
            "rule": f"fg:{ui.INPUT_COLOURS['rule']}",
            "prompt": f"bold {accent}",
            "hint": f"fg:{ui.INPUT_COLOURS['hint']}",
            "status": f"fg:{ui.INPUT_COLOURS['status']}",
            "model": f"bold {accent}",
            "mode-auto": f"bold fg:{ui.INPUT_COLOURS['mode-auto'].split()[-1]}",
            "mode-edits": f"bold {accent}",
            # The slash menu on the theme's dark ground, the picked row in its colour
            # (prompt_toolkit's own is a light grey block with no row marked).
            "completion-menu": f"bg:{ui.dialog_bg()} fg:#d0d0d0",
            "completion-menu.completion": f"bg:{ui.dialog_bg()} fg:#d0d0d0",
            "completion-menu.completion.current": f"bg:{accent} fg:#ffffff bold",
            "completion-menu.meta.completion": f"bg:{ui.dialog_bg()} fg:#8a8a8a",
            "completion-menu.meta.completion.current": f"bg:{accent} fg:#ffffff",
            "completion-menu.multi-column-meta": f"bg:{ui.dialog_bg()} fg:#8a8a8a",
            "scrollbar.background": f"bg:{ui.dialog_bg()}",
            "scrollbar.button": f"bg:{accent}",
        }
    )


def _cut(text: str, width: int) -> str:
    text = " ".join(text.split())
    return text if len(text) <= width else text[: width - 3].rstrip() + "..."


MODEL_COMMAND = "/model "
MODEL_ROWS = 40  # a word as wide as "nvidia" matches dozens; the menu shows the best first


def slash_completer(
    skills: Optional[Callable[[], Iterable]] = None,
    models: Optional[Callable[[], list]] = None,
):
    """The slash menu: the built-ins, then the active skills by name, each with a one-line
    description. Skills are read once per prompt (refresh() runs as each prompt opens), never
    per keystroke; if reading them fails the menu shows the built-ins."""
    from prompt_toolkit.completion import Completer, Completion

    class SlashCompleter(Completer):
        def __init__(self):
            self._skills = None

        def refresh(self):
            self._skills = None

        def _skill_rows(self) -> list:
            if self._skills is None:
                self._skills = []
                try:
                    found = sorted(skills(), key=lambda s: s.name) if skills else []
                    self._skills = [
                        (
                            "/" + s.name,
                            _cut(s.description or "(no description)", HINT_WIDTH - 11)
                            + ("  (yours)" if s.source == "user" else "  (project)"),
                        )
                        for s in found
                    ]
                except Exception:  # a bad skills folder never breaks typing
                    self._skills = []
            return self._skills

        def entries(self) -> list:
            rows = [(c, command_hint(c)) for c in shown_commands()]
            return rows + self._skill_rows()

        def get_completions(self, document, complete_event):
            text = document.text_before_cursor
            if models is not None and text.startswith(MODEL_COMMAND):
                # `/model deepseek`: the provider's models holding the words (model_search),
                # from the session's catalog; the first time, it is read in the background.
                from minni_code.cli import model_search

                query = text[len(MODEL_COMMAND) :]
                try:
                    ids = models() or []
                except Exception:  # a catalog problem never breaks typing
                    ids = []
                for row in model_search.matches(query, ids)[:MODEL_ROWS]:
                    yield Completion(
                        row[1], start_position=-len(query), display_meta=model_search.describe(row)
                    )
                return
            if not text.startswith("/") or any(ch.isspace() for ch in text):
                return
            for name, hint in self.entries():
                if name.startswith(text):
                    yield Completion(name, start_position=-len(text), display_meta=hint)

    return SlashCompleter()


def _input_at_bottom(session) -> None:
    """Claude Code's layout: the whole input area, rule,
    input and status lines, at the bottom of the window, the free rows above it. prompt_toolkit
    draws from the cursor down to the bottom and gives spare rows by weight; an empty row first
    with a far larger share takes them. (A zero share on the input row is no good: the layout
    loop then has nothing to grow and never ends.)"""
    from prompt_toolkit.filters import has_completions, to_filter
    from prompt_toolkit.layout import ConditionalContainer, FloatContainer, HSplit, Window
    from prompt_toolkit.layout.dimension import Dimension
    from prompt_toolkit.layout.menus import CompletionsMenu, MultiColumnCompletionsMenu

    root = session.layout.container
    if not isinstance(root, HSplit):
        return
    # The weight is the window's own rows, no more: prompt_toolkit's layout counts up to the
    # largest weight on every redraw, and a fixed 10,000 makes each key take about 50 ms to
    # show.
    root.children.insert(0, Window(height=lambda: Dimension(weight=_window_rows())))
    # The slash menu opens under the input, as in Claude Code, with the status lines hidden
    # while it is open. Rows under the input are made while it is open.
    menus = []
    for c in _walk(root):
        if isinstance(c, FloatContainer):
            keep = []
            for f in c.floats:
                is_menu = isinstance(f.content, (CompletionsMenu, MultiColumnCompletionsMenu))
                (menus if is_menu else keep).append(f)
            c.floats = keep
    if not menus:
        return
    for c in root.children:
        content = getattr(c, "content", None)
        if isinstance(c, ConditionalContainer) and "bottom-toolbar" in str(
            getattr(content, "style", "")
        ):
            c.filter = c.filter & ~has_completions
    room = Window(height=lambda: Dimension.exact(_menu_rows()))
    root.children.append(ConditionalContainer(room, filter=has_completions))
    for f in menus:
        f.transparent = to_filter(False)  # nothing under the menu shows through it
        # Exactly the rows made for it, so it always fits under the input: asking for its
        # own 16 would put it above the input whenever more rows were free there.
        f.height = _menu_rows
    session.layout.container = FloatContainer(content=root, floats=menus)


def _window_rows() -> int:
    from prompt_toolkit.application import get_app

    return max(2, get_app().output.get_size().rows)


def _menu_rows() -> int:
    """The rows the open slash menu takes under the input, where the status lines were."""
    from prompt_toolkit.application import get_app

    state = get_app().current_buffer.complete_state
    return min(len(state.completions), MENU_ROWS) if state else 0


def _walk(container):
    yield container
    for child in container.get_children():
        yield from _walk(child)


def rows_added_by_reflow(
    screen, cursor_y: int, old_columns: int, new_columns: int, cursor_x: int = 0
) -> int:
    """How many rows the terminal added above the cursor by re-wrapping what was drawn there
    at `old_columns` into `new_columns`: a full-width rule becomes two rows or more."""
    if screen is None or new_columns <= 0 or new_columns >= old_columns:
        return 0
    extra = 0
    for y in range(cursor_y):
        row = screen.data_buffer.get(y) or {}
        used = max((x + 1 for x, ch in row.items() if ch.char not in (" ", "")), default=0)
        extra += max(0, -(-used // new_columns) - 1)
    # The cursor's own row: text before it that no longer fits moves the cursor down too.
    return extra + cursor_x // new_columns


def menu_rows(fragments, width: int) -> int:
    """How many rows a menu's text takes in a window `width` columns wide, wrapped lines
    counted."""
    text = "".join(part[1] for part in fragments)
    width = max(1, int(width or 1))
    return sum(max(1, -(-len(line) // width)) for line in text.splitlines() or [""])


def menu_scrolls(fragments, width: int) -> bool:
    """Whether drawing this menu under the last line scrolls the window: it is taller than
    the rows left under the cursor. False when MinniCode does not follow the cursor."""
    from minni_code.cli import cursor_rows

    below = cursor_rows.rows_below()
    return below is not None and menu_rows(fragments, width) > below


def _window_width() -> int:
    import shutil

    return shutil.get_terminal_size((100, 30)).columns


def reflow_safe_resize(app, replay: Optional[Callable[[], None]] = None) -> None:
    """With `replay` (ui.ReplayConsole.replay), Claude Code's way: clear the screen and the
    scrollback, print the session again at the new width, then draw the input at the bottom
    from there. Otherwise Windows Terminal pushes the blank rows that hold the input at the
    bottom into its scrollback each time the window gets shorter, and repeated resizes pile them
    up into blank space and a scrollbar.

    Without it: Windows Terminal and the console re-wrap lines when the window gets narrower,
    so the input area's rule, drawn across the old width, then takes two rows or more.
    prompt_toolkit erases from where it thinks it started, one row too low for each, and
    every resize would leave a stray piece of rule above the prompt. Move up past the added rows
    first, then let prompt_toolkit erase and redraw as usual."""
    redraw = app._on_resize
    waiting: dict = {"timer": None}

    def settle() -> None:
        waiting["timer"] = None
        # The old drawing goes with the clear: forget it, so nothing is erased twice.
        app.renderer.reset(leave_alternate_screen=False)
        replay()
        app._request_absolute_cursor_position()
        app._redraw()

    def on_resize() -> None:
        if replay is not None:
            # Once the window stops changing: dragging a pane's edge sends dozens of sizes a
            # second, and the whole session would be cleared and printed again for each one.
            import asyncio

            if waiting["timer"] is not None:
                waiting["timer"].cancel()
            try:
                loop = asyncio.get_running_loop()
            except RuntimeError:
                settle()
                return
            waiting["timer"] = loop.call_later(RESIZE_SETTLE_S, settle)
            return
        renderer = app.renderer
        last = renderer._last_size
        try:
            new = app.output.get_size()
        except Exception:  # no size to compare: prompt_toolkit's own path
            new = None
        if last is not None and new is not None:
            extra = rows_added_by_reflow(
                renderer._last_screen,
                renderer._cursor_pos.y,
                last.columns,
                new.columns,
                renderer._cursor_pos.x,
            )
            if extra:
                app.output.cursor_up(extra)
        redraw()

    app._on_resize = on_resize


def build_session(
    history_path: Path,
    bottom_toolbar=None,
    style=None,
    skills=None,
    on_mode=None,
    replay=None,
    models=None,
    paste_image=None,
    **session_kwargs,
):
    """A configured prompt_toolkit PromptSession. Extra kwargs (input=,
    output=) let tests drive it through a pipe instead of a terminal.
    bottom_toolbar, if given, is called on every render, so it always shows
    the live provider/model (Claude Code's own status line, bottom-left,
    is the model this mirrors). style, if not given, is nebula's dark violet
    toolbar when the theme is nebula at call time, else prompt_toolkit's own
    default. skills, if given, returns the active skills for the slash menu.
    replay, if given, prints the session again after a resize (reflow_safe_resize)."""
    from prompt_toolkit import PromptSession
    from prompt_toolkit.application.current import get_app
    from prompt_toolkit.filters import Condition, completion_is_selected, has_completions
    from prompt_toolkit.history import FileHistory
    from prompt_toolkit.key_binding import KeyBindings

    if style is None:
        style = prompt_style()

    kb = KeyBindings()

    # Shift+Tab cycles the approval mode (normal, accept edits, auto), as in Claude Code.
    if on_mode is not None:

        @kb.add("s-tab")
        def _mode(event):
            on_mode()
            event.app.invalidate()

    # A copied image goes in with Alt+V, as in Claude Code on Windows; Ctrl+V too when the
    # clipboard holds an image and no text (a terminal pastes text itself). paste_image saves
    # and attaches it and returns the "[Image #n]" it is called in the message.
    if paste_image is not None:

        def _paste(event):
            try:
                label = paste_image()
            except Exception as e:  # noqa: BLE001 - the reason is shown, the line is kept
                label = None
                event.app.output.bell()
                _NOTICE[:] = [str(e)]
            if label:
                event.current_buffer.insert_text(f"{label} ")

        kb.add("escape", "v")(_paste)
        kb.add("c-v", filter=Condition(_image_only_on_clipboard))(_paste)

    @kb.add("escape", "enter")  # Alt+Enter: newline without submitting
    def _newline(event):
        event.current_buffer.insert_text("\n")

    # Enter on a highlighted menu row fills it in and closes the menu; a second Enter sends.
    @kb.add("enter", filter=has_completions & completion_is_selected)
    def _take(event):
        event.current_buffer.complete_state = None

    # Esc closes the menu and keeps what was typed. Only while the menu is open, so Esc then
    # Enter (Alt+Enter) still inserts a newline.
    @kb.add("escape", filter=has_completions)
    def _close(event):
        event.current_buffer.cancel_completion()

    # prompt_toolkit turns completion-while-typing off whenever history search is on, so
    # history search is off on a / line (Up and Down move in the menu) and on everywhere else.
    history_search = Condition(lambda: not get_app().current_buffer.text.startswith("/"))

    history_path.parent.mkdir(parents=True, exist_ok=True)
    session = PromptSession(
        history=FileHistory(str(history_path)),
        completer=slash_completer(skills, models),
        complete_while_typing=True,
        key_bindings=kb,
        enable_history_search=history_search,
        bottom_toolbar=bottom_toolbar,
        style=style,
        # The input area sits at the bottom of the window with the free rows above it
        # (_input_at_bottom); the slash menu floats over them.
        reserve_space_for_menu=0,
        # The drawn input area goes when Enter is pressed; read() prints '> text' instead.
        erase_when_done=True,
        input_processors=[whole_words.processor()],
        **session_kwargs,
    )
    _input_at_bottom(session)
    # prompt_toolkit holds a lone Esc (1.6 s by default) in case it starts Alt+Enter or an
    # arrow key, which arrive whole in one read.
    session.app.timeoutlen = ESC_WAIT_S
    session.app.ttimeoutlen = ESC_WAIT_S
    reflow_safe_resize(session.app, replay)
    return session


_NOTICE: list = []  # why the last image paste failed, shown after the line is sent


def _image_only_on_clipboard() -> bool:
    from minni_code.engine import attachments

    try:
        return attachments.clipboard_has_image() and not attachments.clipboard_has_text()
    except Exception:  # noqa: BLE001 - Ctrl+V falls back to the terminal's own paste
        return False


def take_notice() -> str:
    """Why the last Alt+V found no image, once; ""."""
    text = _NOTICE[0] if _NOTICE else ""
    _NOTICE.clear()
    return text


class InputReader:
    def __init__(
        self,
        console,
        history_path: Path = HISTORY_PATH,
        force_plain: bool = False,
        io: Optional[dict] = None,
        status: Optional[Callable[[], str]] = None,
        skills: Optional[Callable[[], Iterable]] = None,
        on_mode: Optional[Callable[[], None]] = None,
        hint: Optional[Callable[[], str]] = None,
        models: Optional[Callable[[], list]] = None,
        paste_image: Optional[Callable[[], str]] = None,
    ):
        self._console = console
        self._hint = hint
        self._session = None
        self._io = io or {}
        self.mode = "plain"
        self._style_theme = None
        if force_plain or (not io and not sys.stdin.isatty()):
            return
        try:
            self._session = build_session(
                history_path,
                bottom_toolbar=status,
                skills=skills,
                on_mode=on_mode,
                replay=getattr(console, "replay", None),
                models=models,
                paste_image=paste_image,
                **self._io,
            )
            self._style_theme = ui.theme_name()
            self.mode = "editor"
        except Exception:  # prompt_toolkit missing or the terminal refused it
            self._session = None

    def redraw(self) -> None:
        """Draw the waiting input and its status line again, from any thread; nothing when no
        input is waiting."""
        if self._session is not None:
            self._session.app.invalidate()

    def read(self, prompt: PromptText = "you> ", default: str = "") -> str:
        """Returns the full (possibly multi-line) input, stripped. Raises
        EOFError / KeyboardInterrupt like input() does. `prompt` is either a
        plain string or prompt_toolkit formatted text (a list of
        (style, text) tuples, e.g. ui.prompt_text()). `default` is text the
        line editor starts with (what the user typed while a turn ran); the
        plain fallback has no editor and ignores it."""
        if self._session is not None and self._console is not None:
            ui.replay_if_resized(self._console)
        text = self._read_line(prompt, default)
        while text.rstrip().endswith("\\"):
            text = text.rstrip()[:-1] + "\n" + self._read_line("... ")
        text = text.strip()
        if self._session is not None and self._console is not None and text:
            self._echo(text)
        return text

    def _echo(self, text: str) -> None:
        """What was sent, in the transcript (the drawn input area was erased on Enter): the input's
        mark and the message on a shaded band the width of the window, so a prompt stands apart
        from a reply."""
        self._console.print()
        self._console.print(ui.sent_prompt(text, self._console.width))

    def ask(self, prompt: str) -> str:
        """A single-line answer (approval prompts). Uses the same terminal
        as the editor but a throwaway session, so answers like "y" never
        land in the command history."""
        if self._session is None:
            return self._console.input(f"[bold]{prompt}[/bold]")
        from prompt_toolkit import PromptSession

        words = [whole_words.processor()]
        return PromptSession(input_processors=words, **self._io).prompt(prompt)

    def ask_secret(self, prompt: str) -> str:
        """A single-line answer that is not shown while typed (a pasted token), and never
        lands in the command history."""
        if self._session is None:
            return self._console.input(prompt, password=True)
        from prompt_toolkit import PromptSession

        return PromptSession(**self._io).prompt(prompt, is_password=True)

    def can_choose(self) -> bool:
        """Whether an arrow-key menu can run here: the line editor is live (a real terminal),
        not the plain fallback."""
        return self._session is not None

    def choose(
        self,
        options: list,
        default=None,
        letters: Optional[dict] = None,
        header: Optional[str] = None,
        guard: bool = True,
    ):
        """An inline arrow-key menu under what is on screen: Up/Down move, Enter or a number
        picks, Esc returns None. Claude Code's approval menu. `letters` maps a
        key to a value (the typed prompt's y, n, a, s, q), so those answers still work.
        `header` (terminal text, e.g. the approval box) is drawn above the choices. Header and
        menu are erased when done; the caller prints what was chosen.

        `guard` is for a menu that opens on its own while the user may be typing: an approval
        mid-turn, and every question at a session's start, where a request typed too early must
        not turn auto mode on. So it is on unless a caller says otherwise. The line being typed
        carries on in the menu instead of answering it: a letter or number answers only when
        nothing is being typed and no key was typed for KEY_GUARD_S (one number pressed too
        early does not count as typing after that: pressed again, it picks), Enter keeps the
        typed line as a message (as Enter does while MinniCode works; at a start, take_leftover
        puts it in the first prompt) and whatever is left goes back to the line when the menu
        closes.
        Without it, "Remember for every project: ..." typed while /init asks would answer Yes
        with the "y" of "every", and the words before it would be lost."""
        from prompt_toolkit.application import Application
        from prompt_toolkit.formatted_text import ANSI, to_formatted_text
        from prompt_toolkit.key_binding import KeyBindings
        from prompt_toolkit.keys import Keys
        from prompt_toolkit.layout import FormattedTextControl, Layout, Window

        from minni_code.core import interrupt

        values = [v for v, _ in options]
        in_turn = interrupt.WATCHER.running  # else the message waits for the next prompt
        state = {
            "i": values.index(default) if default in values else 0,
            "typed": interrupt.take_draft() if guard else "",
            "sent": 0,
            "early": "",  # one number pressed before the menu could be read, and nothing since
        }
        # When the menu was first drawn, or a key of a message came. Until it is drawn nobody can
        # read it, however long a busy computer takes.
        state["last"] = math.inf
        kb = KeyBindings()
        top = list(to_formatted_text(ANSI(header))) if header else []

        def again() -> None:
            """The menu must be readable for KEY_GUARD_S from here."""
            if state["last"] != math.inf:
                state["last"] = time.monotonic()

        def typing() -> bool:
            """A key now is part of a message, not an answer."""
            if not guard:
                return False
            return bool(state["typed"]) or time.monotonic() - state["last"] < KEY_GUARD_S

        def add_typed(text: str) -> None:
            again()
            state["early"] = ""
            state["typed"] = (state["typed"] + text)[-interrupt.MAX_DRAFT_CHARS :]

        def fragments():
            out = list(top)
            for n, (_, label) in enumerate(options):
                mark = "\u276f " if n == state["i"] else "  "
                style = "bold" if n == state["i"] else ""
                out.append((style, f" {mark}{n + 1}. {label}\n"))
            if state["early"]:
                again = "pressed before this could be read: press it again to pick it"
                out.append(("fg:#808080", f"   {state['early']} was {again}\n"))
            elif state["typed"]:
                tail = state["typed"][-40:]
                shown = ("..." if len(state["typed"]) > 40 else "") + tail
                kept = "kept; Enter sends it" if in_turn else "kept; it does not answer this"
                out.append(("fg:#808080", f'   Typing: "{ui.sanitize(shown)}" ({kept})\n'))
            elif state["sent"]:
                sent = "sent; MinniCode reads it next" if in_turn else "kept for after this"
                out.append(("fg:#808080", f"   Your message is {sent}.\n"))
            out.append(("fg:#808080", "   Up/Down to move, Enter or a number to pick, Esc to stop"))
            return out

        @kb.add("up")
        def _up(event):
            state["i"] = (state["i"] - 1) % len(options)

        @kb.add("down")
        @kb.add("tab")
        def _down(event):
            state["i"] = (state["i"] + 1) % len(options)

        @kb.add("enter")
        def _pick(event):
            if state["early"]:
                state["typed"], state["early"] = "", ""  # no message, and no answer either
                again()
                return
            if guard and state["typed"].strip():
                interrupt.queue_message(state["typed"])
                state["typed"], state["sent"] = "", state["sent"] + 1
                again()  # a second Enter right after is no answer either
                return
            if typing():
                state["typed"] = ""
                return  # an Enter pressed before the menu could be read
            event.app.exit(result=values[state["i"]])

        for n in range(min(len(options), 9)):

            @kb.add(str(n + 1))
            def _number(event, n=n):
                if state["early"] and time.monotonic() - state["last"] >= KEY_GUARD_S:
                    state["typed"] = ""  # pressed too early, and now pressed again
                if typing():
                    first = not state["typed"]
                    add_typed(event.data)
                    state["early"] = event.data if first else ""
                    return
                event.app.exit(result=values[n])

        # Either case, as the typed prompt took "Y" and "yes".
        cased = {k: v for key, v in (letters or {}).items() for k in (key.lower(), key.upper())}
        for key, value in cased.items():

            @kb.add(key)
            def _letter(event, value=value):
                if typing():
                    add_typed(event.data)
                    return
                event.app.exit(result=value)

        if guard:

            @kb.add(Keys.Any)
            def _type(event):
                if event.data and event.data.isprintable():
                    add_typed(event.data)

            @kb.add(Keys.BracketedPaste)
            def _paste(event):
                add_typed(" ".join((event.data or "").split()))

            @kb.add("backspace")
            def _back(event):
                state["typed"], state["early"] = state["typed"][:-1], ""

        @kb.add("escape", eager=True)
        @kb.add("c-c")
        def _stop(event):
            event.app.exit(result=None)

        app = Application(
            # wrap_lines: a header longer than the window is otherwise cut off mid-sentence.
            layout=Layout(
                Window(FormattedTextControl(fragments, show_cursor=False), wrap_lines=True)
            ),
            key_bindings=kb,
            full_screen=False,
            erase_when_done=True,
            **self._io,
        )

        def drawn(_app) -> None:
            if state["last"] == math.inf:
                state["last"] = time.monotonic()

        app.after_render += drawn
        reflow_safe_resize(app, getattr(self._console, "replay", None))
        scrolled = menu_scrolls(fragments(), _window_width())
        try:
            return app.run()
        finally:
            if guard:
                interrupt.put_draft(state["typed"])
            if scrolled:
                ui.replay_soon()

    def _read_line(self, prompt: PromptText, default: str = "") -> str:
        if self._session is None:
            return self._console.input(f"[bold blue]{_plain_prompt(prompt)}[/bold blue]")
        # The session is built once in __init__; a theme switch mid-session
        # (via /settings) is picked up here, on the next prompt, by rebuilding
        # the toolbar style rather than the whole session.
        current_theme = ui.theme_name()
        if current_theme != self._style_theme:
            self._session.style = prompt_style()
            self._style_theme = current_theme
        refresh = getattr(self._session.completer, "refresh", None)
        if refresh is not None:
            refresh()  # a skill added since the last prompt shows up in this one
        hint = ui.PLACEHOLDER
        if self._hint is not None:
            try:
                hint = self._hint()
            except Exception:  # noqa: BLE001 - only the grey hint rides on it
                pass
        return self._session.prompt(prompt, placeholder=[("class:hint", hint)], default=default)


def _plain_prompt(prompt: PromptText) -> str:
    if callable(prompt):
        prompt = prompt()
    if isinstance(prompt, str):
        return prompt
    # The plain fallback has no drawn input area: only the last line (the '> ').
    last = "".join(text for _, text in prompt).rsplit("\n", 1)[-1]
    # A plain console may not have the arrow in its code page.
    return last.replace("❯", ">")
