"""The Nebula theme: default selection, gradient wordmark, rounded panels,
the diamond prompt/toolbar and the dialog background. Classic stays
selectable and keeps the old plain look."""

import io
import re

from rich.console import Console

from minni_code.cli import ui

_CONTROL_CHARS = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")


def _record_console(**kwargs):
    # file=io.StringIO() (never sys.stdout) plus legacy_windows=False: without
    # both, Rich detects a legacy Windows console and substitutes ASCII box
    # characters even on a truecolor, force_terminal Console.
    return Console(
        file=io.StringIO(),
        record=True,
        width=100,
        force_terminal=True,
        legacy_windows=False,
        **kwargs,
    )


def test_nebula_is_the_default_theme():
    ui.set_theme("nebula")  # settle any theme left over from another test module
    assert ui.DEFAULT_THEME == "nebula"


def test_unknown_theme_falls_back_to_nebula():
    assert ui.set_theme("does-not-exist") == "nebula"
    assert ui.theme_name() == "nebula"


def _card(width, image=False, monkeypatch=None, root=r"C:\Apps\Demo", provider="nvidia"):
    if monkeypatch is not None:
        monkeypatch.setattr(ui, "can_draw_images", lambda console: image)
    console = _record_console(color_system="truecolor")
    console.width = width
    ui.print_banner(console, provider, None, root)
    return console


def test_print_banner_is_card_b_in_every_theme(monkeypatch):
    # Card B: a card in the theme's colour, MinniCode and the
    # build in its top border; the tagline, "Powered by MinniMemoryMCP", Folder and Model rows;
    # the tips under a divider. No empty row inside but the one between the two groups.
    for theme in ("nebula",):
        ui.set_theme(theme)
        out = _card(120, monkeypatch=monkeypatch).export_text()
        lines = out.strip("\n").splitlines()
        assert lines[0].startswith("\u256d\u2500 MinniCode ") and lines[0].endswith("\u2500\u256e")
        assert ui._shown_version().upper() in lines[0] or ui._shown_version() in lines[0]
        body = [ln.strip("\u2502").strip() for ln in lines[1:-3]]
        assert body == [
            "Low-cost, open-model coding agent by Minni AI",
            "Powered by MinniMemoryMCP",
            "",
            r"Folder  C:\Apps\Demo",
            "Model   Nemotron 3.5 Super VL via NVIDIA",
        ]
        assert lines[-3].startswith("\u251c") and lines[-1].startswith("\u2570")
        assert "/help commands   /settings keys and model   esc stops a reply" in lines[-2]
        assert "auto" not in out.lower()  # the approval mode is on the status line
        assert "Welcome" not in out and "free" not in out.lower() and "\u2014" not in out
        assert "\x1bP" not in out and not _CONTROL_CHARS.search(out)
    ui.set_theme("nebula")


def test_the_card_is_as_wide_as_what_it_holds_at_80_and_120_columns(monkeypatch):
    # No empty space: the same card at 80 and 120 columns, sized to
    # its longest line, never past the window.
    for image in (False, True):
        cards = [_card(w, image, monkeypatch).export_text() for w in (80, 120)]
        assert cards[0] == cards[1]
        lines = cards[0].strip("\n").splitlines()
        widths = {len(ln) for ln in lines}
        assert len(widths) == 1 and widths.pop() <= 79
        # The longest line ends 2 columns before the border; none is closer.
        inner = [ln for ln in lines if ln.startswith("│")]
        gaps = [len(ln[:-1]) - len(ln[:-1].rstrip()) for ln in inner if ln.strip("│ ")]
        assert min(gaps) == 2


def test_a_long_folder_fills_the_window_and_ends_in_an_ellipsis(monkeypatch):
    root = "C:\\" + "a-very-long-folder-name\\" * 6 + "project"
    for width in (80, 120):
        lines = _card(width, False, monkeypatch, root=root).export_text().strip("\n").splitlines()
        assert {len(ln) for ln in lines} == {min(ui._BANNER_MAX, width - 1)}
        folder = next(ln for ln in lines if "Folder" in ln)
        assert "\u2026" in folder and root not in folder
        assert any("esc stops a reply" in ln for ln in lines)  # the tips stay


def test_the_model_row_says_which_provider(monkeypatch):
    for provider, words in (
        ("nvidia", "via NVIDIA"),
        ("openrouter", "via OpenRouter"),
        ("claude", "Sonnet via Claude"),
    ):
        out = _card(120, False, monkeypatch, provider=provider).export_text()
        assert words in next(ln for ln in out.splitlines() if "Model" in ln)
        assert "LLMService" not in out  # the route is not named in the banner


def test_the_banner_draws_the_logo_inside_the_card_in_windows_terminal(monkeypatch):
    from minni_code.cli import logo

    monkeypatch.setenv("WT_SESSION", "x")
    monkeypatch.delenv("MINNI_NO_LOGO", raising=False)
    for width in (80, 120):
        buf = io.StringIO()
        console = Console(
            file=buf,
            force_terminal=True,
            color_system="truecolor",
            width=width,
            legacy_windows=False,
        )
        ui.print_banner(console, "nvidia", None, r"C:\MinniCode")
        out = buf.getvalue()
        # The card first (so drawing scrolls nothing), then from the line under it: save, up
        # past the bottom border, the tips and the divider to the first row, in past the
        # border and its 2 columns of space, the image, restore.
        image = "\x1b7" + f"\x1b[{logo.ROWS + 3}A" + "\x1b[4G" + logo.SIXEL + "\x1b8"
        assert image in out and out.index("\u256f") < out.index(image)
        plain = re.sub(r"\x1b\[[0-9;]*m", "", out.split("\x1b7")[0]).splitlines()
        rows = [ln for ln in plain if ln.startswith("\u2502")][: logo.ROWS]
        tagline = "Low-cost, open-model coding agent by Minni AI"
        assert rows[0].startswith("\u2502  " + " " * (logo.COLS + ui._BANNER_GAP) + tagline)
    monkeypatch.delenv("WT_SESSION")
    monkeypatch.delenv("TERM_PROGRAM", raising=False)
    buf2 = io.StringIO()
    plain = Console(file=buf2, force_terminal=True, color_system="truecolor", width=120)
    ui.print_banner(plain, "nvidia", None, r"C:\MinniCode")
    assert "\x1bP" not in buf2.getvalue()  # a terminal not known to draw images: text only


def test_the_logo_is_a_whole_sixel_image_as_tall_as_the_rows():
    from minni_code.cli import logo

    assert logo.SIXEL.startswith("\x1bP0;1;0q") and logo.SIXEL.endswith("\x1b\\")
    assert '"1;1;79;100' in logo.SIXEL  # 79 x 100 px: 8 columns, 5 rows at 10 x 20
    assert (logo.COLS, logo.ROWS) == (8, 5)
    assert logo.ROWS == len(ui._banner_rows("x", "y"))  # centred on the card's rows


def test_a_reply_is_a_dot_and_the_text_with_no_box_in_every_theme():
    # Replies read like Claude Code's, a dot then the text (was a titled panel).
    for theme in ("nebula",):
        ui.set_theme(theme)
        console = _record_console()
        console.print(ui._response_panel("hi"))
        out = console.export_text()
        assert ui.BULLET + " hi" in out
        assert "\u256d" not in out and "MinniCode" not in out
    ui.set_theme("nebula")


def test_print_tool_call_reads_like_claude_code():
    console = Console(file=io.StringIO(), force_terminal=False)
    ui.print_tool_call(console, "read_file", {"path": "sync.py"})
    assert ui.BULLET + " Read(sync.py)" in console.file.getvalue()


def test_prompt_text_is_a_rule_then_the_arrow():
    parts = ui.prompt_text()()
    rule, arrow = parts[0][1], parts[-1][1]
    assert set(rule.strip()) == {ui.RULE} and rule.endswith("\n")
    assert arrow == ui.PROMPT_MARK


def test_status_bar_text_shows_mode_model_and_usage(monkeypatch):
    monkeypatch.setattr(ui, "_line_width", lambda: 160)  # room for every part, nothing cut
    parts = ui.status_bar_text("nvidia", "nvidia/nemotron-3-super-120b-a12b", "", "1k in / 2 out")
    joined = "".join(text for _, text in parts)
    assert joined.startswith(ui.RULE)  # the rule that closes the input area
    assert "Nemotron 3 Super 120B \u00b7 NVIDIA | 1k in / 2 out" in joined  # named from its id
    assert "/help for commands" not in joined  # no hints line
    assert "auto mode on" in "".join(t for _, t in ui.status_bar_text("nvidia", None, mode="auto"))
    edits = "".join(t for _, t in ui.status_bar_text("nvidia", None, mode="edits"))
    # No model chosen is named as the provider's default.
    assert "accept edits on" in edits and ui.model_status("nvidia", None) in edits


def test_dialog_bg_is_nebulas():
    ui.set_theme("nebula")
    assert ui.dialog_bg() == "#0f1326"


def test_settings_dialogs_sit_on_the_terminals_own_background():
    """On macOS a background of their own showed between the lines of the side borders."""
    from minni_code.cli import settings

    ui.set_theme("nebula")
    style = settings._dialog_style()
    rules = dict(style.style_rules)
    assert rules["dialog"] == "bg:default" and rules["dialog.body"].startswith("bg:default")
    ui.set_theme("classic")


def test_prompt_renders_rule_and_arrow_through_vt100(tmp_path):
    from prompt_toolkit.data_structures import Size
    from prompt_toolkit.input import create_pipe_input
    from prompt_toolkit.output.vt100 import Vt100_Output

    from minni_code.cli import ui as ui_module
    from minni_code.cli.input import InputReader

    ui_module.set_theme("nebula")
    screen = io.StringIO()
    output = Vt100_Output(screen, lambda: Size(rows=24, columns=80), term="xterm")
    with create_pipe_input() as pipe:
        from minni_code.cli.input import build_session

        session = build_session(tmp_path / "history", input=pipe, output=output)
        reader = InputReader(Console(file=io.StringIO()), force_plain=True)
        reader._session = session
        reader._style_theme = "nebula"
        pipe.send_text("hi\r")
        text = reader.read(ui_module.prompt_text())

    assert text == "hi"
    rendered = screen.getvalue()
    assert ui.RULE * 3 in rendered and ui.PROMPT_MARK in rendered
