"""After the work MinniCode asks the model one thing at most, and the answer to the person stays the
last thing on the screen. A two-step job was four requests, and its last line on the screen was the
model's answer to a question nobody had seen."""

import io

import pytest
from rich.console import Console

from minni_code.engine import agent
from minni_code.memory import project_facts
from minni_code.safety import AutoApprove
from tests.cases import each_case
from tests.engine.test_turn_rollback import Scripted, _cfg, _usage

WRITE = [("write_file", {"path": "new.txt", "content": "x\n"})]
REPORT = "I wrote new.txt with one line in it."


class Talks(Scripted):
    """Streams its replies word by word, and answers what it is asked aside."""

    aside = "Not verified: that a program can read the file."

    def __init__(self, script, **kw):
        super().__init__(script, **kw)
        self.asked = []

    def turn_stream(self, messages, **kw):
        for kind, payload in super().turn_stream(messages, **kw):
            for word in str((payload.get("message") or {}).get("content") or "").split(" "):
                if word:
                    yield ("text", word + " ")
            yield (kind, payload)

    def turn(self, messages, **kw):
        self.asked.append(messages[-1]["content"])
        if isinstance(self.aside, BaseException):
            raise self.aside
        return {"message": {"role": "assistant", "content": self.aside}, "usage": {}}


@pytest.fixture
def send(tmp_path, monkeypatch):
    """send(client): one message in one session; what it left on the screen as lines."""
    monkeypatch.setattr(agent, "_can_watch_keys", lambda console: False)
    auto, stats = AutoApprove(), {}
    auto.full_auto = True

    def one(client, terminal=False):
        messages = [{"role": "user", "content": "write new.txt"}]
        screen = io.StringIO()
        console = Console(file=screen, force_terminal=terminal, width=100, height=30, _environ={})
        for key in ("files_changed_this_turn", "changed_paths", "runs_since_edit"):
            stats.pop(key, None)
        try:
            agent._run_tool_loop(
                console, _cfg(tmp_path), client, auto, messages, _usage(), stats=stats
            )
        finally:
            one.screen = screen.getvalue()
        return [line for line in one.screen.split("\n") if line.strip()], messages

    return one


def test_the_answer_is_last_and_what_was_not_verified_above_it(send):
    client = Talks([WRITE, REPORT])
    said, messages = send(client)
    assert len(client.asked) == 1 and client.calls == 2
    assert "Not verified: that a program" in "\n".join(said[:-1])
    assert REPORT in said[-1] and "\n".join(said).count(REPORT) == 1
    # The conversation keeps the order in which it was said.
    assert [m["content"] for m in messages[-3::2]] == [REPORT, client.aside]


def test_nothing_is_asked_when_something_was_run_after_the_change(send):
    """The question is one more request, and a free key has 50 a day."""

    def asked(*steps):
        client = Talks([WRITE, *([step] for step in steps), REPORT])
        said, _ = send(client)
        assert REPORT in said[-1]
        return len(client.asked)

    def shell(command):
        return ("run_shell", {"command": command})

    assert asked(shell("cd . && python3 --version")) == 0
    # These show the file and run nothing of it.
    assert asked(shell("cat new.txt")) == 1
    assert asked(shell("git status --short; sed -n 1,5p new.txt")) == 1
    # What ran before the change says nothing about it.
    assert asked(shell("python3 --version"), WRITE[0]) == 1


def test_on_a_terminal_the_answer_is_shown_while_it_asks_and_printed_last(send):
    client = Talks([WRITE, REPORT])
    during = []
    turn = client.turn
    client.turn = lambda *a, **k: (during.append(1), turn(*a, **k))[1]
    send(client, terminal=True)
    text = send.screen
    assert during and text.rindex("Not verified:") < text.rindex("with one line in it")


class App(Console):
    """An app's console: events, drawn as they come; `answer_last` puts one text last."""

    emits_events = True

    def __init__(self):
        super().__init__(file=io.StringIO())
        self.drawn, self.moved = [], 0

    def emit(self, kind, **fields):
        if kind == "answer_last":
            self.drawn.remove(fields["text"])
            self.moved += 1
        if kind in ("assistant_done", "answer_last"):
            self.drawn.append(fields["text"])

    def __getattr__(self, name):  # the rest of an app's console draws nothing here
        if name.startswith("_"):
            raise AttributeError(name)
        return lambda *a, **k: None

    def print(self, *a, **k):
        pass


def test_an_app_draws_the_answer_as_it_comes_and_is_told_to_put_it_last(tmp_path, monkeypatch):
    monkeypatch.setattr(agent, "_can_watch_keys", lambda console: False)
    aside = Talks.aside
    read = [("read_file", {"path": "new.txt"})]
    talk = "No frame can be drawn."

    def case(look, script, drawn, moved):
        monkeypatch.setattr(agent, "_look_at_a_frame_due", lambda *a: look)
        app, auto = App(), AutoApprove()
        auto.full_auto = True
        messages = [{"role": "user", "content": "write new.txt"}]
        agent._run_tool_loop(app, _cfg(tmp_path), Talks(script), auto, messages, _usage(), stats={})
        assert [text.strip() for text in app.drawn] == drawn and app.moved == moved

    rows = [
        (False, [WRITE, REPORT], [aside, REPORT], 1),
        (True, [WRITE, REPORT, talk], [talk, REPORT], 1),
        (True, [WRITE, REPORT, read, "It is wrong."], [REPORT, "It is wrong."], 0),
        (False, ["Nothing to do."], ["Nothing to do."], 0),
    ]
    each_case(case, "look, script, drawn, moved", rows)


def test_one_closing_question_a_message():
    assert agent._may_ask_after(agent._LoopState())
    assert not agent._may_ask_after(agent._LoopState(asked_after="look"))


def test_what_was_learned_waits_for_the_next_message_and_goes_first_there(send, monkeypatch):
    monkeypatch.setattr(project_facts, "due", lambda root, stats, *a: not stats.get("facts_nudged"))
    first, second, third = (Talks([WRITE, REPORT]) for _ in range(3))
    for client in (first, second, third):
        said, _ = send(client)
        assert len(client.asked) == 1 and REPORT in said[-1]
    assert project_facts.NUDGE not in first.asked[0]
    assert project_facts.NUDGE in second.asked[0]
    assert "headed Not verified" in third.asked[0]


def test_a_look_that_is_only_talked_about_does_not_end_the_message(send, monkeypatch):
    monkeypatch.setattr(agent, "_look_at_a_frame_due", lambda *a: True)
    client = Talks([WRITE, REPORT, "No frame can be drawn: it only prints text."])
    said, _ = send(client)
    assert client.asked == [] and client.calls == 3
    assert "No frame can be drawn" in said[-2] and REPORT in said[-1]


def test_a_look_that_is_done_comes_after_the_answer(send, monkeypatch):
    """The second reply may take the first one back, so it is the answer then."""
    monkeypatch.setattr(agent, "_look_at_a_frame_due", lambda *a: True)
    read = [("read_file", {"path": "new.txt"})]
    said, _ = send(Talks([WRITE, REPORT, read, "It is wrong: the line is not there."]))
    assert "It is wrong" in said[-1]
    assert sum(REPORT in line for line in said) == 1


def test_the_answer_is_printed_when_the_question_fails_or_is_stopped(send):
    client = Talks([WRITE, REPORT, "Not verified: all of it."])
    client.aside = RuntimeError("provider down")  # then it is asked in the conversation
    said, _ = send(client)
    assert "Not verified: all of it." in said[-2] and REPORT in said[-1]

    client = Talks([WRITE, REPORT])
    client.aside = KeyboardInterrupt()
    with pytest.raises(KeyboardInterrupt):
        send(client)
    assert send.screen.count(REPORT) == 1
