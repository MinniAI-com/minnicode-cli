import io

from rich.console import Console
from rich.segment import ControlType

from minni_code.cli.ui import (
    _live_panel,
    _ReflowLiveRender,
    looks_like_tool_failure,
    print_banner,
    stream_assistant,
)


def _console():
    return Console(file=io.StringIO(), force_terminal=False)


class _TextClient:
    def turn_stream(
        self, messages, tools=None, tool_choice="auto", provider=None, model=None, **kwargs
    ):
        yield ("text", "Hel")
        yield ("text", "lo")
        yield (
            "done",
            {
                "message": {"role": "assistant", "content": "Hello", "tool_calls": None},
                "finish_reason": "stop",
                "usage": {"input_tokens": 5, "output_tokens": 2},
            },
        )


class _ToolOnlyClient:
    """No text at all -- straight to a tool call, nothing said first."""

    def turn_stream(
        self, messages, tools=None, tool_choice="auto", provider=None, model=None, **kwargs
    ):
        yield (
            "done",
            {
                "message": {
                    "role": "assistant",
                    "content": None,
                    "tool_calls": [
                        {
                            "id": "call_1",
                            "type": "function",
                            "function": {"name": "list_dir", "arguments": "{}"},
                        }
                    ],
                },
                "finish_reason": "tool_calls",
                "usage": None,
            },
        )


def test_stream_assistant_returns_final_done_payload():
    console = _console()

    result = stream_assistant(
        console, _TextClient(), [{"role": "user", "content": "hi"}], None, None, None
    )

    assert result["message"]["content"] == "Hello"
    assert result["finish_reason"] == "stop"
    assert result["usage"] == {"input_tokens": 5, "output_tokens": 2}


def test_stream_assistant_renders_accumulated_text():
    console = _console()

    stream_assistant(console, _TextClient(), [{"role": "user", "content": "hi"}], None, None, None)

    assert "Hello" in console.file.getvalue()


def test_stream_assistant_no_panel_for_tool_only_turn():
    console = _console()

    result = stream_assistant(
        console, _ToolOnlyClient(), [{"role": "user", "content": "list files"}], None, None, None
    )

    assert result["message"]["tool_calls"][0]["function"]["name"] == "list_dir"
    # no visible text was ever streamed, so nothing should be printed
    assert console.file.getvalue().strip() == ""


def test_print_banner_shows_root():
    console = _console()

    print_banner(console, "nvidia", "nvidia/nemotron-3-super-120b-a12b", r"C:\a")

    assert r"C:\a" in console.file.getvalue()


def test_print_banner_leaves_the_model_to_the_status_line():
    # The banner's model line repeated the status line and went stale.
    console = _console()

    print_banner(console, "nvidia", None, r"C:\a")

    assert "nvidia/default" not in console.file.getvalue()


def test_looks_like_tool_failure_matches_every_bad_call_shape():
    # Every literal prefix _execute_tool and the pre-dispatch validation code
    # actually produce -- most real ToolError text (e.g. fs.py's "No such
    # file: ...") only reaches here wrapped as "Tool error: ...", which used
    # to slip past this check entirely (the auto-continue fix).
    assert looks_like_tool_failure("Malformed tool call from the model: missing function name.")
    assert looks_like_tool_failure("Invalid JSON arguments from model: Expecting value")
    assert looks_like_tool_failure("Invalid arguments for read_file: unexpected keyword")
    assert looks_like_tool_failure("Tool error: No such file: sync.py")
    assert looks_like_tool_failure("Tool error: 'x' is refused: looks like a secrets file.")
    assert looks_like_tool_failure("Unexpected error running read_file: boom")
    assert looks_like_tool_failure("Unknown tool: made_up_tool")
    assert looks_like_tool_failure("Refused: 'x' is inside a system or program folder")
    # A command killed at its timeout (Desktop's card showed it as passed).
    assert looks_like_tool_failure("[timed out after 10s -- pass a larger 'timeout' (max 600)]")
    assert not looks_like_tool_failure("")
    assert not looks_like_tool_failure("Wrote 42 bytes to sync.py")
    assert not looks_like_tool_failure("Cancelled by user (session quit).")
    assert not looks_like_tool_failure(
        "User declined to run this action. Do not repeat the identical tool call."
    )


def test_a_forced_terminal_on_a_pipe_prints_the_reply_once(monkeypatch):
    # minnicode.cmd sets FORCE_COLOR=1, so Rich calls a pipe or a file a terminal. The live
    # panel's erase codes are inert there: `minnicode -p ... > out.txt` held every spinner
    # frame and the reply twice. Only a real TTY on stdout animates.
    out = io.StringIO()
    monkeypatch.setattr("sys.stdout", out)
    console = Console(force_terminal=True, width=80)

    stream_assistant(console, _TextClient(), [{"role": "user", "content": "hi"}], None, None, None)

    assert out.getvalue().count("Hello") == 1
    assert "working" not in out.getvalue()


# --- live panel erase after a window resize ----------------------


def _ups(control) -> int:
    return sum(1 for code in control.segment.control or () if code[0] is ControlType.CURSOR_UP)


def _render_at(width: int, rows: int):
    console = Console(file=io.StringIO(), force_terminal=True, width=width, legacy_windows=False)
    render = _ReflowLiveRender("", console)
    render._shape = (width, rows)  # what Rich records after drawing a full-width panel
    return console, render


def test_live_render_erase_counts_rows_at_the_same_width():
    console, render = _render_at(100, 5)
    assert _ups(render.position_cursor()) == 4
    assert _ups(render.restore_cursor()) == 5


def test_live_render_erase_counts_wrapped_rows_after_a_narrow():
    console, render = _render_at(100, 5)
    console.width = 60  # Windows Terminal re-wraps each 100-cell row into two rows
    assert render.rows_on_screen() == 10
    assert _ups(render.position_cursor()) == 9
    assert _ups(render.restore_cursor()) == 10
    console.width = 30
    assert render.rows_on_screen() == 20


def test_live_render_erase_unchanged_after_a_widen():
    console, render = _render_at(60, 5)
    console.width = 100
    assert _ups(render.position_cursor()) == 4


def test_live_render_nothing_to_erase_before_the_first_frame():
    console = Console(file=io.StringIO(), force_terminal=True, width=100)
    render = _ReflowLiveRender("", console)
    assert render.rows_on_screen() == 0
    assert not render.position_cursor().segment.control
    assert not render.restore_cursor().segment.control


def test_live_render_legacy_console_keeps_the_stock_count():
    console = Console(file=io.StringIO(), force_terminal=True, width=100, legacy_windows=True)
    render = _ReflowLiveRender("", console)
    render._shape = (100, 5)
    console.width = 60
    assert render.rows_on_screen() == 5


def test_live_panel_uses_the_resize_aware_render():
    console = Console(file=io.StringIO(), force_terminal=True, width=100)
    live = _live_panel(console)
    assert isinstance(live._live_render, _ReflowLiveRender)
    assert live.transient
    assert live._live_render.vertical_overflow == live.vertical_overflow


# --- thinking spinner and long replies ----------------------------------------------------


class _PiecesClient:
    def __init__(self, pieces):
        self.pieces = pieces

    def turn_stream(self, messages, tools=None, **kwargs):
        for piece in self.pieces:
            yield ("text", piece)
        yield (
            "done",
            {"message": {"role": "assistant", "content": "".join(self.pieces)}, "usage": None},
        )


def _animated(monkeypatch):
    from minni_code.cli import ui

    monkeypatch.setattr(ui, "_can_animate", lambda console: True)
    return Console(file=io.StringIO(), force_terminal=True, width=100, height=30)


def _stream(console, pieces):
    return stream_assistant(
        console, _PiecesClient(pieces), [{"role": "user", "content": "hi"}], None, None, None
    )


def test_a_think_block_is_not_printed_in_the_final_reply(monkeypatch):
    for animated in (False, True):
        console = _animated(monkeypatch) if animated else _console()
        _stream(console, ["<think>", "long reasoning", "</think>", "Answer"])
        out = console.file.getvalue()
        assert "Answer" in out and "reasoning" not in out


def test_shown_text_cases():
    from minni_code.cli.ui import _shown_text

    assert _shown_text("plain text") == ("plain text", False)
    assert _shown_text("<think>x</think>\nHi") == ("Hi", False)
    assert _shown_text("Before <think>still going") == ("Before ", True)
    assert _shown_text("<think>a</think>One <think>b") == ("One ", True)


def test_live_tail_keeps_the_last_lines_and_reopens_a_cut_fence():
    from minni_code.cli.ui import _live_tail

    short = "one\ntwo"
    assert _live_tail(short, 30) == short
    text = "\n".join(["```python"] + [f"line {i}" for i in range(100)] + ["```", "after"])
    tail = _live_tail(text, 20)
    lines = tail.split("\n")
    assert lines[0] == "```python" and lines[-1] == "after" and len(lines) == 17
    assert "line 0" not in tail
    plain = "\n".join(f"l{i}" for i in range(100))
    assert _live_tail(plain, 20).split("\n")[0] == "l84"


def test_a_3000_line_reply_streams_and_prints_whole(monkeypatch):
    console = _animated(monkeypatch)
    pieces = [f"row {i}\n\n" for i in range(3000)]
    _stream(console, pieces)
    out = console.file.getvalue()
    assert "row 0" in out and "row 2999" in out


def test_whitespace_first_piece_then_text_still_prints_the_text(monkeypatch):
    console = _animated(monkeypatch)
    _stream(console, ["\n", "  ", "Hello there"])
    assert "Hello there" in console.file.getvalue()


def test_a_model_id_with_free_in_it_never_turns_into_an_emoji():
    # "... on recursive/flint-v1.1:free: openrouter provider error" printed as "flint-v1.1"
    # and an emoji, Rich reading ":free:" as an emoji code.
    import io

    from minni_code.cli import ui as ui_module

    console = ui_module.ReplayConsole(file=io.StringIO(), width=200, highlight=False)
    ui_module.print_error(console, "openrouter error on recursive/flint-v1.1:free: try again")
    assert "flint-v1.1:free: try again" in console.file.getvalue()


class _SlowToolClient:
    """A tool call whose arguments stream in pieces before the done event."""

    def turn_stream(self, messages, tools=None, **kwargs):
        for _ in range(4):
            yield ("progress", 100)
        yield from _ToolOnlyClient().turn_stream(messages)


def test_a_tool_calls_arguments_count_on_the_spinner(monkeypatch):
    # A long write_file read "still waiting for the model".
    import minni_code.cli.ui as ui_mod

    made = []

    class Spy(ui_mod.SpinnerLine):
        def __init__(self, *a, **k):
            super().__init__(*a, **k)
            made.append(self)

    monkeypatch.setattr(ui_mod, "SpinnerLine", Spy)
    result = stream_assistant(
        _console(), _SlowToolClient(), [{"role": "user", "content": "x"}], None, None, None
    )
    assert result["message"]["tool_calls"][0]["function"]["name"] == "list_dir"
    assert made and made[0].chars == 400
    assert "tokens" in made[0].head().plain and "still waiting" not in made[0].head().plain
