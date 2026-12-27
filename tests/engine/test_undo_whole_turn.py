"""/undo takes back the whole of the last turn, or names what it cannot, and never puts old
bytes over what somebody else wrote since. Offline: a scripted model on real files."""

import io
import os
import stat
import sys

import pytest
from rich.console import Console

from minni_code.cli.commands import handle_command
from minni_code.core import config as config_module
from minni_code.core import copies, interrupt
from minni_code.custom import hooks as custom_hooks
from minni_code.engine import agent, history, session_life
from minni_code.mcp import tools as mcp_tools
from minni_code.safety import AutoApprove
from minni_code.tools import ran, shell, todo
from tests.cases import each_case
from tests.engine.test_capture_fields import _state
from tests.engine.test_turn_rollback import Scripted

TYPED = "a line I typed\n"


@pytest.fixture
def session(tmp_path, monkeypatch):
    """`do(rounds)` runs one message of the person's; `undo()` types /undo and returns what it
    said."""
    monkeypatch.setattr(shell, "ONE_SHOT", False)
    monkeypatch.setattr(agent, "_unverified_due", lambda stats, reply: False)
    todo.clear_todos()
    state = _state(tmp_path, monkeypatch, turns=0)
    root = tmp_path / "proj"
    state.auto = AutoApprove(root=str(root), auto_mode=True)
    state.console = Console(file=io.StringIO(), force_terminal=False, width=400)

    class Session:
        def __init__(self):
            self.root, self.state = root, state

        def do(self, *rounds):
            state.client = Scripted([*rounds, "Done."])
            assert session_life.handle_input(state, "go on") == "turn"

        def undo(self, how=""):
            state.console.file.seek(0)
            state.console.file.truncate()
            assert handle_command(f"/undo {how}".strip(), state)
            return state.console.file.getvalue().strip()

        def text(self, name):
            return (root / name).read_text(encoding="utf-8")

        def write(self, name, text):
            (root / name).write_text(text, encoding="utf-8")

    return Session()


def _new(name, text="one\n"):
    return ("write_file", {"path": name, "content": text})


def _edit(name, old="one", new="two"):
    return ("edit_file", {"path": name, "old_text": old, "new_text": new})


def _python(code):
    return ("run_shell", {"command": f'"{sys.executable}" -c "{code}"'})


def test_a_file_typed_in_since_stays_and_the_others_go_back(session):
    session.write("a.py", "one\n")
    session.write("b.py", "one\n")
    session.do([_edit("a.py"), _edit("b.py"), _new("new.py")])
    session.write("a.py", "two\n" + TYPED)

    said = session.undo()

    assert session.text("a.py") == "two\n" + TYPED
    assert session.text("b.py") == "one\n" and not (session.root / "new.py").exists()
    assert said == (
        "Undid the last changes to 2 files: b.py, new.py.\n"
        "a.py stays as it is: it changed after MinniCode's last edit. /undo force puts the old "
        "version back and keeps a copy of this one."
    )


def test_undo_force_puts_the_old_version_back_and_keeps_a_copy(session):
    session.write("a.py", "one\n")
    session.do([_edit("a.py")])
    session.write("a.py", "two\n" + TYPED)
    session.undo()

    said = session.undo("force")

    first, second = said.splitlines()
    assert first == "Undid the last change to a.py." and session.text("a.py") == "one\n"
    assert second.startswith("What a.py said until now is kept in ")
    copy = second.split(" is kept in ")[1]
    assert open(copy, encoding="utf-8").read() == "two\n" + TYPED
    assert copy.startswith(str(config_module.user_home_dir()))
    if os.name == "posix":
        assert stat.S_IMODE(os.stat(copy).st_mode) == 0o600
        assert stat.S_IMODE(os.stat(os.path.dirname(copy)).st_mode) == 0o700
    assert "Nothing to undo" in session.undo("force")


def test_a_file_that_was_left_waits_while_undo_goes_further_back(session):
    session.write("a.py", "one\n")
    session.write("b.py", "one\n")
    session.do([_edit("b.py")])
    session.do([_edit("a.py")])
    session.write("a.py", TYPED)

    assert "a.py stays as it is" in session.undo()
    assert session.undo() == "Undid the last change to b.py."
    assert session.text("a.py") == TYPED
    session.undo("force")
    assert session.text("a.py") == "one\n"


def test_force_takes_the_newest_turn_first(session):
    session.write("a.py", "one\n")
    session.do([_edit("a.py")])
    session.write("a.py", TYPED)
    session.undo()
    session.do([_new("b.py")])
    session.write("b.py", TYPED)

    said = session.undo("force")
    assert "change to b.py" in said and not (session.root / "b.py").exists()
    assert session.text("a.py") == TYPED
    assert "change to a.py" in session.undo("force") and session.text("a.py") == "one\n"


def test_lines_typed_between_two_edits_stay_too(session):
    """The file is as MinniCode left it, but the old bytes are from before the person's lines."""
    session.write("a.py", "one\n")
    typed = {2: lambda: session.write("a.py", "two\n" + TYPED)}
    session.state.client = Scripted([[_edit("a.py")], [_edit("a.py", "two", "three")]], typed)
    session_life.handle_input(session.state, "go on")
    assert session.text("a.py") == "three\n" + TYPED

    assert "a.py stays as it is" in session.undo()
    assert session.text("a.py") == "three\n" + TYPED


def test_a_file_put_back_by_hand_is_not_named(session):
    session.write("a.py", "one\n")
    session.do([_edit("a.py")])
    session.write("a.py", "one\n")
    assert session.undo() == "Undid the last change to a.py."


def test_what_a_hook_or_a_formatter_made_of_the_file_is_minnicodes(session, monkeypatch):
    def hooked(root, event, *a):
        if event == "after_edit":
            session.write(a[1], session.text(a[1]).upper())
        return []

    monkeypatch.setattr(custom_hooks, "run_event", hooked)
    session.write("a.py", "one\n")
    session.do([_edit("a.py")])
    assert session.text("a.py") == "TWO\n"
    assert session.undo() == "Undid the last change to a.py."
    monkeypatch.setattr(custom_hooks, "run_event", lambda *a: [])

    rewrite = f"\"{sys.executable}\" -c \"open('a.py', 'a').write('#')\""
    for command, left in ((f"{rewrite} --fix", False), (rewrite, True)):
        session.write("a.py", "one\n")
        session.do([_edit("a.py")], [("run_shell", {"command": command})])
        assert session.text("a.py") == "two\n#"
        assert ("a.py stays as it is" in session.undo()) is left, command


def test_a_tool_stopped_part_way_leaves_what_undo_needs(session, monkeypatch):
    session.write("a.py", "one\n")
    for written in ("half\n", None):

        def stopped(root, path, content, written=written):
            if written:
                session.write(path, written)
            raise KeyboardInterrupt()

        with monkeypatch.context() as m:
            m.setitem(agent.EXECUTORS, "write_file", stopped)
            session.state.client = Scripted([[("read_file", {"path": "a.py"})], [_new("a.py")]])
            session_life.handle_input(session.state, "go on")
        if written:
            assert session.undo() == "Undid the last change to a.py."
            assert session.text("a.py") == "one\n"
        else:
            assert "Nothing to undo" in session.undo()


def test_a_download_over_a_file_it_read_can_be_undone(session, monkeypatch):
    """Chrome wrote over it and /undo had never heard of it. No tests are asked for either: a
    download is no change of the code."""

    def chrome(root, action, path=None, url=None):
        session.write(path, "downloaded\n")
        return f"Downloaded 11 bytes to {path}."

    monkeypatch.setitem(agent.EXECUTORS, "chrome", chrome)
    session.state.cfg.test_command = "pytest -q"
    session.write("data.csv", "my,own,rows\n")
    get = {"action": "download", "url": "https://example.com/d", "path": "data.csv"}
    session.do([("read_file", {"path": "data.csv"})], [("chrome", get)])

    assert session.text("data.csv") == "downloaded\n"
    assert not any(m["content"] == agent.TEST_NUDGE for m in session.state.messages)
    assert session.undo() == "Undid the last change to data.csv."
    assert session.text("data.csv") == "my,own,rows\n"


def test_which_commands_are_formatters():
    def check(command, formats):
        assert bool(agent._FORMATTER.search(command)) is formats, command

    each_case(
        check,
        "command, formats",
        [
            ("black src", True),
            ("ruff format .", True),
            ("ruff check --fix src", True),
            ("npx prettier --write .", True),
            ("npm run lint:fix", True),
            ("cargo fmt", True),
            ("npm run lint", False),
            ("ruff check src", False),
            ("pytest -q", False),
            ("sed -i s/a/b/ a.py", False),
        ],
    )


def test_a_turn_of_many_files_goes_back_whole(session):
    names = [f"f{i}.py" for i in range(history.MAX_ENTRIES + 10)]
    session.do([_new("before.py")])
    session.do([_new(n) for n in names[:40]], [_new(n) for n in names[40:]])

    said = session.undo()

    assert said.startswith(f"Undid the last changes to {len(names)} files: f0.py, ")
    assert not any((session.root / n).exists() for n in names)
    # The turn before made room for it, whole: never half of it, as if that were all.
    assert "Nothing to undo" in session.undo() and (session.root / "before.py").exists()


def test_a_file_that_cannot_come_back_is_named(session, monkeypatch):
    session.do([_new("a.py"), _new("b.py")])
    real = history.FileHistory._restore

    def locked(change):
        if change.path == "a.py":
            raise PermissionError(13, "Permission denied")
        real(change)

    monkeypatch.setattr(history.FileHistory, "_restore", staticmethod(locked))
    said = session.undo()
    assert "a.py could not be put back: Permission denied." in said
    assert "Undid the last change to b.py." in said
    monkeypatch.setattr(history.FileHistory, "_restore", staticmethod(real))
    session.undo("force")
    assert not (session.root / "a.py").exists()


def test_no_copy_no_force(session, monkeypatch):
    session.write("a.py", "one\n")
    session.do([_edit("a.py")])
    session.write("a.py", TYPED)

    def full(*a):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(copies, "keep", full)
    assert "a.py could not be put back: No space left on device." in session.undo("force")
    assert session.text("a.py") == TYPED


def test_a_turn_that_only_ran_something_is_not_taken_for_the_one_before(session, monkeypatch):
    def called(console, cfg, auto, name, args, loaded, on_send=None):
        ran.went_out()
        on_send()
        return "ok"

    monkeypatch.setattr(mcp_tools, "execute", called)
    call = ("mcp_call", {"server": "db", "tool": "query"})
    session.write("a.py", "one\n")
    session.do([_edit("a.py")])
    session.do([_python("print(1)"), call], [_python("print(2)")])

    said = session.undo()
    assert said == (
        "The last turn ran 2 commands and 1 MCP call, and MinniCode cannot undo those. No file "
        "was put back. This folder has no git, so what they changed is not known. /undo once more "
        "takes back the turn before."
    )
    assert session.text("a.py") == "two\n"
    assert session.undo() == "Undid the last change to a.py."


def test_a_turn_that_did_both_says_what_stays(session):
    session.do([_new("a.py")], [_python("open('made.txt', 'w').write('x')")])
    said = session.undo()
    assert said == (
        "Undid the last change to a.py.\n"
        "The last turn also ran 1 command. MinniCode cannot undo that. This folder has no git, so "
        "what it changed is not known."
    )
    assert (session.root / "made.txt").exists()
    assert "Nothing to undo" in session.undo()


def test_a_turn_that_only_talked_or_read_is_passed_over(session):
    session.do([_new("a.py")])
    session.do([("read_file", {"path": "a.py"})])
    session.do()
    assert session.undo() == "Undid the last change to a.py."


def test_what_undo_takes():
    def check(typed, shown):
        console = Console(file=io.StringIO(), width=200)
        state = type("S", (), {"console": console, "history": history.FileHistory()})()
        state.cfg = type("C", (), {"root": "."})()
        assert handle_command(typed, state)
        assert shown in console.file.getvalue()

    each_case(
        check,
        "typed, shown",
        [
            ("/undo", "Nothing to undo"),
            ("/undo force", "Nothing to undo"),
            ("/undo a.py", "usage: /undo, or /undo force"),
        ],
    )


# --- after a request that was stopped --------------------------------------------------------


@pytest.fixture
def asked(monkeypatch):
    """The question /undo asks, and the answer it gets."""
    from minni_code.tools import help_tools

    seen = []

    def choice(console, ask, why, yes_label="", no_label=""):
        seen.append(why)
        return choice.answer

    choice.answer, choice.seen = "no", seen
    monkeypatch.setattr(help_tools, "ask_choice", choice)
    return choice


def _stop(session, text, *rounds):
    """A request that Esc ends before its next step."""
    session.state.client = Scripted([*rounds, interrupt.Interrupted()])
    session_life.handle_input(session.state, text)


def test_undo_after_a_stopped_request_names_the_one_before_and_asks(session, asked):
    """It took back 30 files of the finished request before, without a word."""
    session.do([_new("a.py"), _new("b.py")])
    _stop(session, "write odd notes one by one")
    assert "Nothing was taken back" in session.undo()
    assert (session.root / "a.py").exists()
    [why] = asked.seen
    assert '("write odd notes one by one") changed no file' in why
    assert 'take back "go on": a.py, b.py.' in why

    asked.answer = "yes"
    assert "Undid the last changes to 2 files: a.py, b.py." in session.undo()
    assert not (session.root / "a.py").exists() and len(asked.seen) == 2


def test_undo_of_a_stopped_requests_own_files_asks_nothing(session, asked):
    session.do([_new("a.py")])
    _stop(session, "one more", [_new("b.py")])
    assert "b.py" in session.undo() and asked.seen == []
    asked.answer = "yes"  # once more goes past it, so it is named and asked
    assert "a.py" in session.undo() and 'take back "go on"' in asked.seen[0]


def test_undo_past_a_request_that_only_answered_asks_nothing(session, asked):
    session.do([_new("a.py")])
    session.state.client = Scripted(["Two and two is four."])
    session_life.handle_input(session.state, "what is 2 + 2?")
    assert "a.py" in session.undo() and asked.seen == []


def test_a_session_opened_again_says_that_undo_starts_empty(tmp_path, monkeypatch):
    monkeypatch.setenv("MINNI_NVIDIA_API_KEY", "test-key")
    cfg = config_module.Config(provider="nvidia", model="m", root=str(tmp_path))
    saved = {"id": "s1", "messages": [{"role": "user", "content": "hi"}]}
    screen = io.StringIO()
    state, _ = session_life.start_session(cfg, Console(file=screen, width=300), None, resume=saved)
    try:
        assert "/undo takes back only what changes from here on." in screen.getvalue()
        assert handle_command("/undo", state)
        assert "since this session was opened again" in screen.getvalue()
    finally:
        session_life.end_session(state)
