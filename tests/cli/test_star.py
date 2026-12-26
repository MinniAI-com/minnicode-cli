"""'Star it on GitHub?' and /star: when it is asked, when it never is, and that MinniCode only
opens the page (cli/star.py)."""

import io
import json
import re
import sys
from types import SimpleNamespace

from rich.console import Console

from minni_code import account
from minni_code.cli import settings, star
from minni_code.cli.commands import HELP, SessionState, handle_command
from minni_code.cli.input import COMMAND_HINTS, SLASH_COMMANDS
from minni_code.core import interrupt, notices
from minni_code.core.config import Config
from minni_code.safety import AutoApprove
from minni_code.tools import todo
from tests.cases import each_case

REMOTE = ("BROWSER", "SSH_CONNECTION", "SSH_CLIENT", "SSH_TTY")


class _Reader:
    """A person at the terminal: messages typed one by one, and an answer to each question."""

    mode = "editor"

    def __init__(self, lines=(), answers=()):
        self.lines, self.answers, self.asked = list(lines), list(answers), []

    def read(self, prompt="", default=""):
        if not self.lines:
            raise EOFError
        return self.lines.pop(0)

    def choose(self, options, default=None, letters=None, header=None, guard=False):
        words = re.sub(r"\x1b\[[0-9;]*m", "", header).strip()
        self.asked.append((words, [label for _, label in options], default))
        assert guard  # a key typed for the next message is not an answer
        return self.answers.pop(0) if self.answers else None


def _person(monkeypatch, tmp_path, browser=True):
    """A real terminal with a browser; the pages opened, in a home of its own."""
    opened = []
    monkeypatch.delenv(notices.NO_NOTICES_ENV, raising=False)
    for name in REMOTE:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("DISPLAY", ":0")
    monkeypatch.setattr(star, "_path", lambda: tmp_path / "home" / "star.json")
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True, raising=False)
    monkeypatch.setattr(sys.stdout, "isatty", lambda: True, raising=False)
    monkeypatch.setattr(account, "_open_browser", lambda url: opened.append(url) or browser)
    (tmp_path / "home").mkdir(exist_ok=True)
    todo.clear_todos()
    return opened


def _state(tmp_path, reply="Done.", finished=True):
    state = SessionState(
        console=Console(file=io.StringIO(), force_terminal=False, width=200),
        cfg=Config(provider="openrouter", model=None, root=str(tmp_path)),
        client=None,
        auto=AutoApprove(),
        messages=[{"role": "user", "content": "go"}, {"role": "assistant", "content": reply}],
        session_usage={"input_tokens": 0, "output_tokens": 0},
    )
    state.finished = finished
    return state


def _kept(tmp_path) -> dict:
    return json.loads((tmp_path / "home" / "star.json").read_text(encoding="utf-8"))


def _out(state) -> str:
    return " ".join(state.console.file.getvalue().split())


# --- the first start ----------------------------------------------------------------------------


def _first_start(answer, asked):
    def choose(title, text, options, default=None):
        asked.append((title, text, [label for _, label in options], default))
        return answer

    out = Console(file=io.StringIO(), width=200)
    star.ask_at_first_start(out, choose)
    return " ".join(out.file.getvalue().split())


def _case_first(answer, pages, words, monkeypatch, tmp_path):
    opened, asked = _person(monkeypatch, tmp_path), []
    star.mark_new()
    assert _first_start(answer, asked) == words
    assert asked == [(star.ASK, "", ["Star on GitHub", "Skip"], star.STAR)]
    assert opened == pages
    _first_start(answer, asked)
    assert len(asked) == 1  # once


def test_a_new_person_gets_the_card_once_with_star_selected(monkeypatch, tmp_path):
    each_case(
        _case_first,
        "answer, pages, words",
        [
            (star.STAR, [star.REPO_URL], star.OPENED.format(url=star.REPO_URL)),
            (star.SKIP, [], ""),
            (None, [], ""),
        ],
        monkeypatch=monkeypatch,
        tmp_path=tmp_path,
    )


def test_someone_who_already_uses_minnicode_gets_no_card(monkeypatch, tmp_path):
    _person(monkeypatch, tmp_path)
    asked = []
    _first_start(star.SKIP, asked)
    assert asked == []


def test_enter_on_the_drawn_card_is_star_and_q_skips(monkeypatch, tmp_path):
    def case(typed, picked, monkeypatch):
        out = Console(file=io.StringIO(), width=80)
        monkeypatch.setattr(settings, "_ask", lambda console, prompt: typed)
        assert settings.plain_choose(out)(star.ASK, "", star.FIRST_ROWS, star.STAR) == picked
        shown = out.file.getvalue()
        assert star.ASK in shown and "Enter alone picks 1. q skips." in shown

    each_case(
        case,
        "typed, picked",
        [("", star.STAR), ("2", star.SKIP), ("q", None)],
        monkeypatch=monkeypatch,
    )


# --- inside a session ---------------------------------------------------------------------------


class _Client:
    def __init__(self, reply):
        self.reply = reply

    def turn_stream(self, messages, tools=None, tool_choice="auto", **kwargs):
        yield (
            "done",
            {
                "message": {"role": "assistant", "content": self.reply, "tool_calls": None},
                "finish_reason": "stop",
                "usage": {"input_tokens": 10, "output_tokens": 5},
            },
        )


def _session(monkeypatch, tmp_path, lines, answers=(), one_shot=None, resume=None):
    """The real loop with this person at it; the star questions asked."""
    from minni_code.engine import agent, compact_timing, session_life
    from minni_code.memory import memory_sources

    reader = _Reader(lines, answers)
    monkeypatch.setattr(session_life, "DirectClient", lambda *a, **k: _Client("Done."))
    monkeypatch.setattr(session_life, "InputReader", lambda console, **kw: reader)
    for module in (agent, compact_timing, session_life):  # each reads its own
        monkeypatch.setattr(module, "_can_watch_keys", lambda console: False)
    for name in ("offer_github", "offer_auto_mode", "offer_copy_home", "offer_memory_capture"):
        monkeypatch.setattr(session_life.commands_mod, name, lambda *a, **k: None)
    monkeypatch.setattr(session_life.commands_mod, "start_github", lambda state: None)
    monkeypatch.setattr(memory_sources, "offer", lambda *a, **k: None)
    root = tmp_path / "project"
    root.mkdir(exist_ok=True)
    cfg = Config(provider="nvidia", model=None, root=str(root))
    session_life.run_session(cfg, one_shot=one_shot, resume=resume, save_sessions=False)
    return reader.asked


THREE = ["Star on GitHub", "Skip", "Don't ask again"]


def test_the_first_finished_task_asks_once_then_every_tenth_session(monkeypatch, tmp_path):
    opened = _person(monkeypatch, tmp_path)
    asked = _session(monkeypatch, tmp_path, ["one", "two"], [star.SKIP])
    assert asked == [(star.ASK, THREE, star.STAR)]
    numbers = [n for n in range(2, 31) if _session(monkeypatch, tmp_path, [])]
    assert numbers == [10, 20, 30]
    assert opened == []


def test_an_answer_that_ends_it_ends_it_for_good(monkeypatch, tmp_path):
    def case(answer, pages, monkeypatch, tmp_path):
        opened = _person(monkeypatch, tmp_path)
        assert len(_session(monkeypatch, tmp_path, ["one"], [answer])) == 1
        assert not any(_session(monkeypatch, tmp_path, ["more"]) for _ in range(20))
        assert opened == pages

    each_case(
        case,
        "answer, pages",
        [(star.STAR, [star.REPO_URL]), (star.NEVER, [])],
        monkeypatch=monkeypatch,
        tmp_path=tmp_path,
    )


def test_a_p_run_asks_nothing_and_counts_nothing(monkeypatch, tmp_path):
    _person(monkeypatch, tmp_path)
    assert _session(monkeypatch, tmp_path, [], one_shot="one") == []
    assert not (tmp_path / "home" / "star.json").exists()


def test_a_session_moved_to_another_folder_is_not_a_new_one(monkeypatch, tmp_path):
    _person(monkeypatch, tmp_path)
    star._save(sessions=9, task_asked=True)
    moved = {"id": "x", "messages": [{"role": "system", "content": "s"}], "moved": True}
    assert _session(monkeypatch, tmp_path, [], resume=moved) == []
    assert _kept(tmp_path)["sessions"] == 9


def test_never_in_the_middle_of_a_task(monkeypatch, tmp_path):
    def case(what, monkeypatch, tmp_path):
        _person(monkeypatch, tmp_path)
        state = _state(tmp_path, reply="Which file?" if what == "question" else "Done.")
        if what == "stopped":
            state.finished = False
        elif what == "plan":
            state.last_plan = "1. Read"
        elif what == "todo":
            monkeypatch.setattr(todo, "current_todos", lambda: [{"status": "pending"}])
        elif what == "typed":
            monkeypatch.setattr(interrupt.WATCHER, "_draft", "and then")
        reader = _Reader()
        star.offer(state, reader, "task")
        assert reader.asked == []
        assert not (tmp_path / "home" / "star.json").exists()  # still to be asked

    each_case(
        case,
        "what",
        ["stopped", "question", "plan", "todo", "typed"],
        monkeypatch=monkeypatch,
        tmp_path=tmp_path,
    )


def test_never_where_nobody_reads(monkeypatch, tmp_path):
    def case(what, monkeypatch, tmp_path):
        _person(monkeypatch, tmp_path)
        star.mark_new()
        if what == "input piped":
            monkeypatch.setattr(sys.stdin, "isatty", lambda: False, raising=False)
        elif what == "output piped":
            monkeypatch.setattr(sys.stdout, "isatty", lambda: False, raising=False)
        else:
            monkeypatch.setenv(what, "1")
        asked, reader = [], _Reader()
        _first_start(star.SKIP, asked)
        for when in ("start", "task"):
            star.offer(_state(tmp_path), reader, when)
        assert asked == reader.asked == []
        assert _kept(tmp_path) == {"new": True}

    each_case(
        case,
        "what",
        ["input piped", "output piped", notices.NO_NOTICES_ENV, "MINNI_RUN_PARENT"],
        monkeypatch=monkeypatch,
        tmp_path=tmp_path,
    )


def test_a_file_that_cannot_be_read_asks_nothing_and_is_left_alone(monkeypatch, tmp_path):
    _person(monkeypatch, tmp_path)
    kept = tmp_path / "home" / "star.json"
    kept.write_text("{", encoding="utf-8")
    reader = _Reader()
    star.offer(_state(tmp_path), reader, "task")
    assert reader.asked == [] and kept.read_text(encoding="utf-8") == "{"


# --- /star and the page -------------------------------------------------------------------------


def test_star_is_in_the_menu_and_help():
    assert "/star" in SLASH_COMMANDS and COMMAND_HINTS["/star"] and "\n  /star " in HELP


def test_star_opens_the_page_or_prints_its_address_and_counts_as_done(monkeypatch, tmp_path):
    def case(env, platform, browser, opens, words, monkeypatch, tmp_path):
        opened = _person(monkeypatch, tmp_path, browser)
        # star's own sys: the real one's platform is also the file lock's, which would then look
        # for fcntl on Windows.
        here = SimpleNamespace(platform=platform, stdin=sys.stdin, stdout=sys.stdout)
        monkeypatch.setattr(star, "sys", here)
        monkeypatch.delenv("DISPLAY", raising=False)
        monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
        for name in env:
            monkeypatch.setenv(name, "x")
        state = _state(tmp_path)
        assert handle_command("/star", state)
        assert opened == ([star.REPO_URL] if opens else [])
        assert _out(state) == " ".join(words.format(url=star.REPO_URL).split())
        reader = _Reader()
        star.offer(state, reader, "task")
        assert reader.asked == []

    each_case(
        case,
        "env, platform, browser, opens, words",
        [
            ((), "darwin", True, True, star.OPENED),
            ((), "darwin", False, True, star.ADDRESS),
            (("SSH_CONNECTION",), "darwin", True, False, star.ADDRESS),
            ((), "linux", True, False, star.ADDRESS),
            (("DISPLAY",), "linux", True, True, star.OPENED),
            (("SSH_CONNECTION", "BROWSER"), "linux", True, True, star.OPENED),
        ],
        monkeypatch=monkeypatch,
        tmp_path=tmp_path,
    )


def test_the_words_promise_nothing_minnicode_cannot_know():
    said = " ".join(
        [star.ASK, star.OPENED, star.ADDRESS, star.NOT_AGAIN, *dict(star.ROWS).values()]
    )
    assert not any(word in said.lower() for word in ("free", "thank", "starred", "reward"))
