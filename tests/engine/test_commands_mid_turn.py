"""A slash command typed while a turn runs is never a message to the model (in 0.21.0,
"/exit" typed mid-turn went to the model, which answered "Session ended", and the session went
on). /exit and /quit stop the turn as Esc does and end the session; any other
command stays on the line and runs at the prompt after the turn (interrupt.is_command)."""

from minni_code.core import interrupt
from minni_code.core.config import Config
from minni_code.engine import session_life
from tests.cases import each_case


def _type(watcher, text):
    for ch in text:
        watcher._typed(ch)
    watcher._typed("\r")


def test_exit_typed_mid_turn_stops_the_turn_and_is_never_queued():
    def case(word):
        w = interrupt._Watcher()
        _type(w, word)
        assert w.take_steering() == [] and w.draft() == ""
        assert w.fired.is_set() and w.exit_asked.is_set()

    each_case(case, "word", ["/exit", "/quit", "/EXIT", "  /exit  "])


def test_another_command_stays_on_the_line_for_the_prompt():
    w = interrupt._Watcher()
    _type(w, "/help")
    assert w.take_steering() == [] and not w.fired.is_set() and not w.exit_asked.is_set()
    assert w.take_leftover() == "/help"


def test_a_message_that_starts_with_a_slash_is_still_a_message():
    w = interrupt._Watcher()
    _type(w, "/src/app.py is broken, look at it")
    assert w.take_steering() == ["/src/app.py is broken, look at it"]
    assert not w.fired.is_set()


class _Reader:
    def __init__(self, lines):
        self.lines, self.mode = list(lines), "plain"

    def read(self, prompt="", default=""):
        if not self.lines:
            raise EOFError
        return self.lines.pop(0)


class _TypesExit:
    """Replies, and while it works the person types /exit and Enter."""

    def __init__(self):
        self.prompts = []

    def turn_stream(self, messages, tools=None, **kwargs):
        self.prompts.append(messages[-1]["content"])
        _type(interrupt.WATCHER, "/exit")
        msg = {"role": "assistant", "content": "ok", "tool_calls": None}
        yield ("done", {"message": msg, "finish_reason": "stop", "usage": None})


def test_the_session_ends_after_a_turn_where_exit_was_typed(monkeypatch, tmp_path, capsys):
    client = _TypesExit()
    monkeypatch.setattr(session_life, "DirectClient", lambda *a, **k: client)
    monkeypatch.setattr(
        session_life, "InputReader", lambda console, **kw: _Reader(["first", "second"])
    )
    try:
        code = session_life.run_session(
            Config(provider="nvidia", model=None, root=str(tmp_path)), save_sessions=False
        )
    finally:
        interrupt.take_exit()
        interrupt.WATCHER.fired.clear()
    assert code == 0
    assert len(client.prompts) == 1 and "/exit" not in client.prompts[0]  # "second" never ran
