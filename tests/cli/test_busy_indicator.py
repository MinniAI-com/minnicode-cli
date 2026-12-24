"""A busy line is on screen from the moment a model request starts until it ends,
including the request after tool results, a retry wait, and the stretch after some text has
shown while the model is still working. It is gone after an error or a cancel, and a console
that is not a terminal gets no animation at all.

Seen live (ConPTY on a local 7b model): a tool call written as text began with
`{"`, which opened the reply panel and stopped the spinner; the call was then hidden, and
the screen showed an empty bullet with no busy line until the turn ended."""

import io

import pytest
from rich.console import Console
from rich.spinner import Spinner

from minni_code.cli import ui
from minni_code.core import interrupt
from minni_code.llm.client import BackendError
from tests.cases import each_case

AFTER_TOOLS = [
    {"role": "user", "content": "read a.py"},
    {
        "role": "assistant",
        "content": "",
        "tool_calls": [{"id": "1", "function": {"name": "read_file", "arguments": "{}"}}],
    },
    {"role": "tool", "tool_call_id": "1", "content": "print('a')"},
]


def _has_spinner(renderable) -> bool:
    if isinstance(renderable, (Spinner, ui._Busy)):
        return True
    return any(_has_spinner(r) for r in getattr(renderable, "renderables", ()))


class Screen:
    """What is drawn: the stand-alone spinner (console.status) and the live reply panel."""

    def __init__(self, monkeypatch, animate=True):
        self.status_on = False
        self.status_text = None
        self.live_on = False
        self.live_view = None
        self.console = Console(file=io.StringIO(), force_terminal=True, width=100, height=30)
        monkeypatch.setattr(ui, "_can_animate", lambda console: animate)
        screen = self

        class Status:
            def __init__(self, console, text, name=None):
                screen.status_text = text

            def start(self):
                screen.status_on = True

            def stop(self):
                screen.status_on = False

        class Live:
            def start(self):
                screen.live_on = True

            def stop(self):
                screen.live_on = False

            def update(self, view, refresh=False):
                screen.live_view = view

        monkeypatch.setattr(ui, "busy_status", Status)
        monkeypatch.setattr(ui, "_live_panel", lambda console: Live())

    def busy(self) -> bool:
        return self.status_on or (self.live_on and _has_spinner(self.live_view))

    def quiet(self) -> bool:
        return not self.status_on and not self.live_on


class Client:
    """Yields the scripted events; ("look", name) records whether a busy line is up then."""

    def __init__(self, screen, script):
        self.screen, self.script, self.seen = screen, script, {}

    def turn_stream(self, messages, tools=None, **kwargs):
        for event in self.script:
            if event[0] == "look":
                self.seen[event[1]] = self.screen.busy()
                continue
            if event[0] == "raise":
                raise event[1]
            yield event


def _done(text):
    return ("done", {"message": {"role": "assistant", "content": text}, "usage": None})


def _run(screen, client, provider=None, messages=AFTER_TOOLS):
    return ui.stream_assistant(screen.console, client, messages, None, provider, None)


def test_the_request_after_tool_results_is_busy_until_it_ends(monkeypatch):
    screen = Screen(monkeypatch)
    client = Client(
        screen,
        [
            ("look", "before any byte"),
            ("text", "Here is a.py:"),
            ("look", "after text, still working"),
            ("text", " it prints a."),
            ("look", "more text"),
            _done("Here is a.py: it prints a."),
        ],
    )
    result = _run(screen, client)
    assert client.seen == {
        "before any byte": True,
        "after text, still working": True,
        "more text": True,
    }
    assert screen.quiet()  # nothing left on the line once the request ends
    assert result["message"]["content"].endswith("it prints a.")
    assert "it prints a." in screen.console.file.getvalue()  # the reply is printed after


def test_a_local_call_written_as_text_keeps_the_spinner_while_it_is_hidden(monkeypatch):
    screen = Screen(monkeypatch)
    call = '{"name": "read_file", "arguments": {"path": "a.py"}}'
    client = Client(
        screen,
        [
            ("text", '{"'),
            ("look", "call starting"),
            ("text", call[2:]),
            ("look", "call hidden"),
            _done(call),
        ],
    )
    _run(screen, client, provider="local")
    assert client.seen == {"call starting": True, "call hidden": True}
    # Nothing of the call is drawn as a reply: the live view, if any, is the spinner alone.
    assert screen.live_view is None or isinstance(screen.live_view, ui._Busy) or not screen.live_on


def test_a_retry_wait_says_so_on_the_busy_line(monkeypatch):
    screen = Screen(monkeypatch)
    info = {"reason": "provider busy (HTTP 503)", "delay": 4, "attempt": 1, "of": 3}
    client = Client(screen, [("retry", info), ("look", "waiting"), _done("ok")])
    _run(screen, client)
    assert client.seen == {"waiting": True}
    assert "retrying in 4s" in screen.status_text.note


def test_a_retry_after_text_shows_under_the_reply_too(monkeypatch):
    screen = Screen(monkeypatch)
    info = {"reason": "connection dropped", "delay": 2, "attempt": 1, "of": 3}
    client = Client(
        screen,
        [("text", "Partly "), ("retry", info), ("look", "waiting"), _done("Partly done")],
    )
    _run(screen, client)
    assert client.seen == {"waiting": True}
    assert "retrying in 2s" in screen.status_text.note  # the one SpinnerLine, in both places


def _case_test_an_error_or_a_cancel_clears_the_busy_line(monkeypatch, error, after_text):
    screen = Screen(monkeypatch)
    script = ([("text", "Some text")] if after_text else []) + [("raise", error)]
    with pytest.raises(type(error)):
        _run(screen, Client(screen, script))
    assert screen.quiet()


def test_an_error_or_a_cancel_clears_the_busy_line(monkeypatch):
    each_case(
        _case_test_an_error_or_a_cancel_clears_the_busy_line,
        "error",
        [BackendError("provider error (HTTP 500)"), interrupt.Interrupted()],
        "after_text",
        [False, True],
        monkeypatch=monkeypatch,
    )


def test_a_console_that_is_not_a_terminal_gets_no_animation(monkeypatch):
    screen = Screen(monkeypatch, animate=False)
    client = Client(
        screen,
        [("look", "start"), ("text", "Hello"), ("look", "text"), _done("Hello")],
    )
    _run(screen, client)
    assert client.seen == {"start": False, "text": False}
    out = screen.console.file.getvalue()
    assert out.count("Hello") == 1 and "esc to interrupt" not in out
    assert not any(frame in out for frame in ui._STAR_FRAMES[1:])


def test_the_live_view_puts_the_spinner_under_the_panel_and_alone_when_empty():
    spin = ui.SpinnerLine("Working")
    assert isinstance(ui._live_view("", 30, spin), ui._Busy)
    assert isinstance(ui._live_view("   \n", 30, spin), ui._Busy)
    view = ui._live_view("Hello", 30, spin)
    assert _has_spinner(view) and not isinstance(view, ui._Busy)
    assert not _has_spinner(ui._live_view("Hello", 30))  # the final frame: no busy line
