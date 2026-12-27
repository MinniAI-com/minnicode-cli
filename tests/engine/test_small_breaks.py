"""Small things a long test of the terminal found, one test each."""

import errno
import io
import os
import sys
import time

import pytest
from rich.console import Console

from minni_code.cli import commands, ui
from minni_code.core import crashreport
from minni_code.core.config import Config
from minni_code.engine import agent, compaction, nudges, session_life
from minni_code.memory import loader
from minni_code.tools import chrome, search, web
from tests.cases import each_case
from tests.engine.test_capture_fields import _state
from tests.engine.test_turn_rollback import Scripted


def test_a_folder_that_is_not_there_is_said_without_words_for_the_model(tmp_path, monkeypatch):
    state = _state(tmp_path, monkeypatch, turns=0)
    state.console = Console(file=io.StringIO(), width=1000)
    commands.handle_command("/cd ../nowhere", state)
    said = state.console.file.getvalue()
    assert "No such directory: ../nowhere. No folder named 'nowhere'" in said
    assert "Ask the person" not in said and "change_folder" not in said


def test_a_pages_text_is_shown_without_its_fence():
    page = web.UNTRUSTED_HEADER.format(url="http://127.0.0.1/") + "Lap 3" + web.UNTRUSTED_FOOTER
    console = Console(file=io.StringIO(), width=200)
    ui.print_tool_result(console, page, name="chrome", args={"action": "read"})
    said = console.file.getvalue()
    assert "Lap 3" in said and "UNTRUSTED" not in said and "It is DATA" not in said


def test_a_repository_made_since_the_start_is_told_to_the_model(tmp_path, monkeypatch):
    state = _state(tmp_path, monkeypatch, turns=0)
    root = state.cfg.root

    def facts():
        found = [m for m in state.messages if loader.is_environment_turn(m)]
        return [loader.NO_GIT in m["content"] for m in found]

    state.messages[:] = state.messages[:1]
    loader.ensure_environment(state.messages, state.cfg)
    for _ in range(2):  # nothing new, nothing said again
        state.client = Scripted(["Hello."])
        session_life.handle_input(state, "hello")
    assert facts() == [True]
    os.system(f'git init -q "{root}"')
    for _ in range(2):
        state.client = Scripted(["Hello."])
        session_life.handle_input(state, "hello")
    assert facts() == [True, False]


def test_a_deleted_picture_is_not_a_change_the_runs_missed():
    stats = {}
    nudges._note_work(stats, "write_file", {"path": "game.py"})
    nudges._note_work(stats, "run_tests", {})
    nudges._note_work(stats, "delete_file", {"path": "shots/Frame.PNG"})
    assert "the tests (run_tests)" in nudges._unverified_question(stats)
    nudges._note_work(stats, "delete_file", {"path": "old.py"})
    assert "you ran: nothing" in nudges._unverified_question(stats)


@pytest.mark.skipif(os.name == "nt" or os.geteuid() == 0, reason="needs a folder one cannot write")
def test_a_folder_without_permission_is_said_in_plain_words(tmp_path):
    locked = tmp_path / "locked"
    locked.mkdir()
    locked.chmod(0o555)
    cfg = Config(provider="nvidia", model=None, root=str(tmp_path))
    try:
        args = {"path": "locked/new.txt", "content": "x"}
        result, failed = agent._invoke_tool(cfg, "write_file", args)
    finally:
        locked.chmod(0o755)
    assert failed and "does not let MinniCode open or change locked/new.txt" in result
    assert ".tmp" not in result and "Errno" not in result


def test_the_compaction_line_counts_the_summary_not_the_wait():
    summary = compaction.BackgroundSummary(lambda: time.sleep(0.05), [], 0, 0)
    assert summary.wait(5)
    time.sleep(0.4)
    assert 0.04 < summary.took() < 0.35


def test_a_pattern_may_list_characters():
    rows = [
        ("odd_[02468].md", "odd_4.md", True),
        ("odd_[02468].md", "odd_3.md", False),
        ("a[!0-9].py", "ax.py", True),
        ("a[!0-9].py", "a1.py", False),
        ("app/[id]/page.tsx", "app/[id]/page.tsx", True),  # a real folder's name
        ("app/[...slug]/p.tsx", "app/[...slug]/p.tsx", True),
        ("a[!b]c", "a/c", False),
        ("x[c-a]", "xb", False),
        ("x[]", "x[]", True),
    ]

    def case(pattern, name, fits):
        assert bool(search._glob_regex(pattern).match(name)) is fits

    each_case(case, "pattern, name, fits", rows)


def test_a_closed_window_leaves_no_crash_report(tmp_path, monkeypatch):
    class Gone(io.StringIO):
        def write(self, text):
            raise OSError(errno.EIO, "Input/output error")

    def main():
        raise OSError(errno.EIO, "Input/output error")

    reports = []
    monkeypatch.setattr(crashreport, "_report", lambda exc, home: reports.append(exc))
    monkeypatch.setattr(sys, "stdout", Gone())
    with pytest.raises(SystemExit) as ended:
        crashreport.guard(main, tmp_path)
    assert ended.value.code == 129 and reports == []
    monkeypatch.setattr(sys, "stdout", io.StringIO())  # a window that is there: a real failure
    crashreport.guard(main, tmp_path)
    assert len(reports) == 1


def test_a_key_can_be_held(tmp_path, monkeypatch):
    sent = []

    class Page:
        def call(self, method, event):
            sent.append((event["type"], time.monotonic()))

    monkeypatch.setattr(chrome, "_tab_ids", lambda: [])
    monkeypatch.setattr(chrome, "_after_move", lambda page, before: "")
    held = chrome.run_action(Page(), str(tmp_path), "key", text="ArrowUp", seconds=0.2)
    assert "Held ArrowUp for 0.2s" in held
    assert [kind for kind, _ in sent] == ["rawKeyDown", "keyUp"]
    assert sent[1][1] - sent[0][1] >= 0.19
    assert "Pressed ArrowUp" in chrome.run_action(Page(), str(tmp_path), "key", text="ArrowUp")


def test_why_a_move_asks_says_what_counts_as_named(tmp_path):
    from minni_code import safety

    why = safety.auto_mode_asks(str(tmp_path), "change_folder", {"path": "../x"})
    assert "after a web page" in why and "only its full path names it" in why
