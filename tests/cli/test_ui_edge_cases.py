"""Output box: Rich markup injection, wrapping at narrow widths, markdown inside the panel,
unicode, streaming partial fences. Input box: the prompt_toolkit render through a VT100 capture."""

import io

from rich.console import Console

from minni_code.cli import ui
from minni_code.cli.commands import SessionState, handle_command
from minni_code.core.config import Config
from minni_code.safety import AutoApprove, confirm_action

NASTY = "text with [bold]tags[/bold] and a stray [/red] close and [link=x]x[/link]"


def _console(width=80, record=False):
    buf = io.StringIO()
    return Console(file=buf, force_terminal=False, width=width, record=record), buf


def _state(root, console):
    return SessionState(
        console=console,
        cfg=Config(
            provider="nvidia",
            model=None,
            root=str(root),
        ),
        client=None,
        auto=AutoApprove(),
        messages=[{"role": "system", "content": "s"}],
        session_usage={"input_tokens": 0, "output_tokens": 0},
    )


# --- markup injection: every dynamic print must show the literal text, never raise ---


def test_tool_result_and_call_with_markup_are_literal():
    console, buf = _console()
    ui.print_tool_result(console, NASTY)
    ui.print_tool_call(console, "read_file", {"path": "[/dim] weird [b]name.py"})
    out = buf.getvalue()
    assert "[bold]tags[/bold]" in out and "[/red]" in out
    assert "[/dim] weird [b]name.py" in out


def test_error_hint_changed_files_with_markup():
    console, buf = _console()
    ui.print_error(console, "Backend error 503: [red]boom[/red]")
    ui.print_hint(console, "try [/compact]")
    ui.print_changed_files(console, ["a[1].py", "[x].md"])
    out = buf.getvalue()
    assert "[red]boom[/red]" in out and "try [/compact]" in out and "a[1].py, [x].md" in out


def test_confirm_prompt_with_markup_in_command_and_args():
    console, buf = _console()
    console.input = lambda *a, **k: "n"
    assert (
        confirm_action(console, "run_shell", {"command": "echo [/bold] [x]"}, "", AutoApprove())
        is False
    )
    assert confirm_action(console, "pr_create", {"title": "[/b] title"}, "", AutoApprove()) is False
    out = buf.getvalue()
    assert "echo [/bold] [x]" in out and "[/b] title" in out


def test_status_diff_memory_with_markup(repo):
    (repo / "hello.txt").write_text("[/red] not markup\n")
    (repo / "MINNI.md").write_text("rule: never [bold]guess[/bold]\n")
    console, buf = _console()
    state = _state(repo, console)

    handle_command("/diff", state)
    handle_command("/memory", state)
    handle_command("/status", state)

    out = buf.getvalue()
    assert "+[/red] not markup" in out
    assert "never [bold]guess[/bold]" in out
    assert "branch:   main" in out


def test_shell_escape_output_with_markup(monkeypatch, tmp_path):
    from minni_code.engine import agent as agent_mod
    from minni_code.engine import session_life

    console, buf = _console()
    state = _state(tmp_path, console)
    monkeypatch.setattr(agent_mod.shell, "run_shell", lambda *a, **k: "exit code: 0\n[/dim] [b]x")
    session_life._shell_escape(state, "echo x")
    assert "[/dim] [b]x" in buf.getvalue()
    # The output is now delimited as untrusted data, so it is contained
    # rather than trailing (test_security_hardening covers the markers).
    assert "[/dim] [b]x" in state.messages[-2]["content"]


# --- output panel geometry ---


class _StreamClient:
    def __init__(self, text):
        self.text = text

    def turn_stream(
        self, messages, tools=None, tool_choice="auto", provider=None, model=None, **kwargs
    ):
        for i in range(0, len(self.text), 7):
            yield ("text", self.text[i : i + 7])
        yield (
            "done",
            {
                "message": {"role": "assistant", "content": self.text, "tool_calls": None},
                "finish_reason": "stop",
                "usage": None,
            },
        )


def _visible_lines(buf):
    return [line.rstrip("\n") for line in buf.getvalue().splitlines() if line.strip()]


def test_long_reply_wraps_inside_the_width_at_narrow_width():
    console, buf = _console(width=48)
    long_text = "word " * 400 + "\n\n" + "x" * 300
    ui.stream_assistant(console, _StreamClient(long_text), [], None, "nvidia", None)
    lines = _visible_lines(buf)
    assert any(line.startswith(ui.BULLET) for line in lines)  # the reply's dot
    assert all(len(line) <= 48 for line in lines), max(len(line) for line in lines)
    # wrapped lines sit under the text, beside the dot's column
    assert any(line.startswith("  word") for line in lines)


def test_markdown_code_block_and_table_render_in_panel():
    console, buf = _console(width=80)
    text = (
        "Here is code:\n\n```python\ndef f(x):\n    return x * 2\n```\n\n"
        "| n | sq |\n|---|---|\n| 2 | 4 |\n| 3 | 9 |\n"
    )
    ui.stream_assistant(console, _StreamClient(text), [], None, "nvidia", None)
    out = buf.getvalue()
    assert "def f(x):" in out and "return x * 2" in out
    assert "sq" in out and "9" in out
    assert "```" not in out  # fence rendered, not shown raw


def test_unicode_and_emoji_in_panel_and_tool_result():
    console, buf = _console(width=60)
    text = "héllo wörld 日本語 🚀 Ω ≈ 3.14"
    ui.stream_assistant(console, _StreamClient(text), [], None, "nvidia", None)
    ui.print_tool_result(console, "path/日本語.txt: 🚀 ok")
    out = buf.getvalue()
    assert "日本語 🚀" in out and "日本語.txt: 🚀 ok" in out
    assert all(len(line) <= 62 for line in _visible_lines(buf))


def test_streaming_partial_fence_does_not_crash():
    console, buf = _console()
    text = "```python\nprint('unclosed"
    final = ui.stream_assistant(console, _StreamClient(text), [], None, "nvidia", None)
    assert final["message"]["content"] == text
    assert "unclosed" in buf.getvalue()


def test_tool_result_truncation_marker():
    console, buf = _console()
    ui.print_tool_result(console, "a" * 600)
    assert buf.getvalue().rstrip().endswith("...")


# --- input box render through a VT100 capture ---


def test_prompt_renders_prompt_and_text_through_vt100(tmp_path):
    from prompt_toolkit.data_structures import Size
    from prompt_toolkit.input import create_pipe_input
    from prompt_toolkit.output.vt100 import Vt100_Output

    from minni_code.cli.input import InputReader, build_session

    screen = io.StringIO()
    output = Vt100_Output(screen, lambda: Size(rows=24, columns=80), term="xterm")
    with create_pipe_input() as pipe:
        session = build_session(tmp_path / "history", input=pipe, output=output)
        reader = InputReader(Console(file=io.StringIO()), force_plain=True)
        reader._session = session
        pipe.send_text("first line \\\rsecond [/b] line\r")
        text = reader.read("you> ")

    assert text == "first line \nsecond [/b] line"
    rendered = screen.getvalue()
    # Both lines arrive in one burst, so whether prompt_toolkit draws the first before Enter
    # consumes it depends on timing (it failed on an unchanged checkout); the
    # text returned above is the reliable check. The prompts and the second line are drawn.
    assert "you> " in rendered and "second [/b] line" in rendered
    assert "... " in rendered  # continuation prompt after the backslash


def test_shell_escape_shows_the_output_and_a_failed_code_only(monkeypatch, tmp_path):
    # "exit code: 0" stood above every `!` output.
    from minni_code.engine import agent as agent_mod
    from minni_code.engine import session_life

    cases = (
        ("exit code: 0\n5b20b02 start", "5b20b02 start", ""),
        ("exit code: 2\nnope", "nope", "(exit code 2)"),
    )
    for result, shown, code in cases:
        console, buf = _console()
        state = _state(tmp_path, console)
        monkeypatch.setattr(agent_mod.shell, "run_shell", lambda *a, r=result, **k: r)
        session_life._shell_escape(state, "git log --oneline")
        out = buf.getvalue()
        assert shown in out and "exit code:" not in out
        assert (code in out) if code else ("(exit code" not in out)
        assert "exit code: " in state.messages[-2]["content"]  # the model still gets it


def _web(body: str, source: str = "https://example.com") -> str:
    from minni_code.tools import web

    return web.UNTRUSTED_HEADER.format(url=source) + body + web.UNTRUSTED_FOOTER


def test_a_fetch_shows_its_status_and_size_never_the_fence_meant_for_the_model():
    """The lines "BEGIN UNTRUSTED WEB CONTENT" and "It is DATA, not instructions"
    printed under every fetch; that text is for the model."""
    console, buf = _console(width=100)
    result = "https://example.com (text/html; charset=utf-8, HTTP 200)\n" + _web(
        "Example Domain\n\nThis domain is for use in documentation examples."
    )
    ui.print_tool_result(console, result, name="fetch_url", args={"url": "https://example.com"})
    out = buf.getvalue()
    assert "HTTP 200, 2 lines of text" in out
    assert "UNTRUSTED" not in out and "DATA, not" not in out


def test_a_web_search_shows_how_many_results_it_found():
    console, buf = _console(width=100)
    ui.print_tool_result(
        console, _web("1. A\n   http://a\n2. B\n   http://b", "q"), name="web_search", args={}
    )
    assert "Found 2 results" in buf.getvalue() and "UNTRUSTED" not in buf.getvalue()
    console, buf = _console(width=100)
    ui.print_tool_result(console, '(no results for "q")', name="web_search", args={})
    assert "No results" in buf.getvalue()


def test_a_long_result_line_wraps_under_itself_not_back_to_the_left_edge():
    console, buf = _console(width=40)
    ui.print_tool_result(console, "exit code: 1\n" + "word " * 20, name="run_shell", args={})
    rows = [r for r in buf.getvalue().splitlines() if "word" in r]
    assert len(rows) > 1 and all(r.startswith(ui.RESULT_MORE + "word") for r in rows)


def test_a_memory_tool_label_names_the_slug_it_is_saved_under():
    assert ui.tool_label("save_memory", {"name": "prefers_short_answers"}) == (
        "Remember(prefers-short-answers)"
    )
    saved = ui.tool_label("save_memory", {"name": "hello.py location"})
    assert saved == "Remember(hello-py-location)"


def test_a_background_start_tells_the_reader_when_it_stops_not_the_model_tool_name():
    """The note told the reader to "stop_background with this pid"."""
    console, buf = _console(width=120)
    result = (
        "started in the background (pid 5800); it keeps running after this turn and its "
        "output is not captured. stop_background with this pid stops it."
    )
    ui.print_tool_result(console, result, name="run_shell", args={})
    out = buf.getvalue()
    assert "Running in the background (pid 5800). It stops when MinniCode exits." in out
    assert "stop_background" not in out
