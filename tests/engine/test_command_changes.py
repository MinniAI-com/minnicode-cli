"""What a command or an MCP tool changed is named on the screen, and /undo puts it back: the text
no commit holds, the files git has, and never at the price of something the person wrote. Real git
on real files, a scripted model."""

import os
import shutil
import stat
import subprocess
import sys
import time

import pytest

from minni_code.core import config as config_module
from minni_code.core import copies
from minni_code.engine import agent, command_changes, history
from minni_code.mcp import tools as mcp_tools
from minni_code.tools import git, ran, shell
from tests.cases import each_case
from tests.engine.test_undo_whole_turn import _edit, session  # noqa: F401 - a fixture

posix = pytest.mark.skipif(os.name == "nt", reason="sh and permission bits")
MINE = "a line only I have\n"


def _run_git(root, *args):
    done = subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args],
        cwd=root,
        capture_output=True,
        text=True,
    )
    assert done.returncode == 0, done.stderr
    return done.stdout


@pytest.fixture
def repo(session):  # noqa: F811
    """The session's project under git: app.py and notes.md are in a commit."""
    session.write("app.py", "one\n")
    session.write("notes.md", "first\n")
    session.write(".gitignore", "ignored/\n")
    _run_git(session.root, "init", "-q")
    _run_git(session.root, "add", "-A")
    _run_git(session.root, "commit", "-qm", "start")

    def script(code):
        """A program of the project's own: what it does is in no command's text."""
        (session.root / ".git" / "tidy.py").write_text(code, encoding="utf-8")
        runner = session.root.parent / "run.py"
        shutil.copy(session.root / ".git" / "tidy.py", runner)
        return ("run_shell", {"command": f'"{sys.executable}" "{runner}"'})

    def screen():
        return session.state.console.file.getvalue()

    session.script, session.screen = script, screen
    session.git = lambda *args: _run_git(session.root, *args)
    return session


def test_uncommitted_text_a_command_wrote_over_comes_back(repo):
    repo.write("notes.md", "first\n" + MINE)
    repo.write("draft.md", MINE)
    repo.do(
        [
            repo.script(
                "open('notes.md','w').write('gone')\n"
                "open('draft.md','w').write('gone')\n"
                "open('app.py','w').write('two')\n"
                "open('out.txt','w').write('made')\n"
            )
        ]
    )

    line = "While it ran, changed: notes.md, draft.md, app.py; new: out.txt. /undo puts them back."
    assert line in repo.screen()
    said = repo.undo()

    assert repo.text("notes.md") == "first\n" + MINE and repo.text("draft.md") == MINE
    assert repo.text("app.py") == "one\n" and not (repo.root / "out.txt").exists()
    assert "Undid the last changes to 4 files:" in said
    assert "in files git ignores, stays." in said
    assert repo.git("status", "--porcelain").split("\n")[0] == " M notes.md"


def _case_what_a_model_types(repo, command):
    repo.write("notes.md", "first\n" + MINE)
    repo.do([("run_shell", {"command": command})])
    assert "notes.md" in repo.screen()
    repo.undo()
    assert repo.text("notes.md") == "first\n" + MINE, command


@posix
def test_the_ten_ways_to_lose_a_file_by_command(repo):
    each_case(
        _case_what_a_model_types,
        "command",
        [
            "echo gone > notes.md",
            "sed -i.bak s/first/gone/ notes.md",
            "mv app.py notes.md",
            "cp app.py notes.md",
            "rm notes.md",
            "git checkout notes.md",
            "git checkout .",
            "git stash",
            "git reset --hard",
            "echo gone > notes.md; exit 3",
        ],
        repo=repo,
    )


def test_a_file_changed_again_since_the_command_is_left_alone(repo):
    repo.write("draft.md", MINE)
    repo.do([repo.script("open('draft.md','w').write('gone')\nopen('app.py','w').write('2')")])
    repo.write("draft.md", "typed after\n")

    said = repo.undo()

    assert repo.text("draft.md") == "typed after\n" and repo.text("app.py") == "one\n"
    assert "draft.md stays as it is: it changed after MinniCode's last edit." in said
    assert "What draft.md said until now is kept in" in repo.undo("force")
    assert repo.text("draft.md") == MINE


def test_what_undo_takes_away_is_kept_for_a_while(repo, tmp_path):
    """A file moved in from outside is new here, and the only copy there is. So is a line the
    person typed while the command ran."""
    (tmp_path / "letter.txt").write_text(MINE, encoding="utf-8")
    repo.do([repo.script(f"import shutil; shutil.move({str(tmp_path / 'letter.txt')!r}, 'l.txt')")])
    assert "new: l.txt" in repo.screen()

    said = repo.undo()

    assert not (repo.root / "l.txt").exists()
    kept = next(line for line in said.splitlines() if "is kept for 30 days in " in line)
    folder = kept.split(" is kept for 30 days in ")[1]
    assert open(os.path.join(folder, "l.txt"), encoding="utf-8").read() == MINE
    assert folder.startswith(str(config_module.user_home_dir()))
    if os.name == "posix":
        assert stat.S_IMODE(os.stat(folder).st_mode) == 0o700
        assert stat.S_IMODE(os.stat(os.path.join(folder, "l.txt")).st_mode) == 0o600


def test_those_copies_go_after_a_month_and_the_forced_ones_never(repo):
    old = copies.new_folder(copies.FOR_A_WHILE)
    old = old.rename(old.with_name("2026-01-02_03-04-05"))
    forced = copies.new_folder()
    strange = old.parent / "mine"
    strange.mkdir()
    for folder in (old, forced, strange):
        copies.keep(folder, "a.txt", b"x")
        then = time.time() - (copies.DAYS + 1) * 86_400
        os.utime(folder, (then, then))

    fresh = copies.new_folder(copies.FOR_A_WHILE)

    assert fresh.is_dir() and not old.exists()
    assert forced.is_dir() and strange.is_dir()


def test_an_edit_and_a_command_on_one_file_go_back_together(repo):
    repo.do([_edit("app.py"), repo.script("open('app.py','a').write('more')")])
    assert repo.text("app.py") == "two\nmore"
    repo.undo()
    assert repo.text("app.py") == "one\n"


def test_an_earlier_turns_edit_is_not_taken_for_the_command(repo):
    repo.do([_edit("app.py")])
    repo.do([repo.script("open('notes.md','w').write('gone')")])
    assert "notes.md" in repo.undo()
    assert repo.text("app.py") == "two\n" and repo.text("notes.md") == "first\n"
    repo.undo()
    assert repo.text("app.py") == "one\n"


def test_many_commands_keep_the_first_text_once(repo):
    repo.write("data.txt", "x" * 1000)
    rounds = [[repo.script("open('data.txt','a').write('y' * 1000)")] for _ in range(5)]
    repo.do(*rounds)
    assert repo.state.history._bytes() == 1000
    repo.undo()
    assert repo.text("data.txt") == "x" * 1000


def test_old_turns_go_when_what_they_hold_is_too_much(repo, monkeypatch):
    monkeypatch.setattr(history, "MAX_BYTES", 1500)
    for name in ("a.txt", "b.txt"):
        repo.write(name, "x" * 1000)
        repo.do([repo.script(f"open({name!r},'w').write('gone')")])
    assert repo.state.history._bytes() == 1000
    assert "b.txt" in repo.undo() and "Nothing to undo" in repo.undo()


def test_what_is_seen_and_not_kept_is_named_with_the_reason(repo, monkeypatch):
    monkeypatch.setattr(command_changes, "MAX_FILE_BYTES", 100)
    repo.write("big.txt", "x" * 200)
    repo.write(".env.local", "KEY=1\n")
    repo.do(
        [
            repo.script(
                "open('big.txt','w').write('gone')\nopen('.env.local','w').write('gone')\n"
                "open('app.py','w').write('two')"
            )
        ]
    )
    said = " ".join(repo.screen().split())
    assert "also changed: big.txt, and /undo cannot put that back: larger than" in said
    assert "also changed: .env.local, and /undo cannot put that back: a secrets file" in said

    said = repo.undo()
    assert repo.text("app.py") == "one\n"
    assert "big.txt stays as it is, changed by a command: larger than 5 MB." in said
    assert ".env.local stays as it is" in said
    assert repo.text(".env.local") == "gone"


def test_a_secrets_file_is_never_read(repo, monkeypatch):
    repo.write(".env", "KEY=hunter2\n")
    look = command_changes.Watch().before(str(repo.root))
    assert look.held[".env"].data is None and look.held[".env"].why == command_changes.SECRET


def test_too_many_new_files_are_left_and_said(repo, monkeypatch):
    monkeypatch.setattr(command_changes, "MAX_FILES", 5)
    repo.do([repo.script("for i in range(9): open(f'n{i}.txt','w').write('x')")])
    assert "n0.txt, n1.txt" in repo.screen() and "and 1 more" in repo.screen()
    assert command_changes.TOO_MANY in repo.screen()
    said = repo.undo()
    assert "n7.txt and 1 more stay as they are, changed by a command" in said
    assert (repo.root / "n8.txt").exists()


def test_files_past_the_limit_are_not_kept_and_a_change_in_one_is_said(repo, monkeypatch):
    monkeypatch.setattr(command_changes, "MAX_FILES", 3)
    for i in range(6):
        repo.write(f"n{i}.txt", MINE)
    repo.do([repo.script("open('n0.txt','w').write('x')\nopen('n5.txt','w').write('x')")])
    said = " ".join(repo.screen().split())
    assert "While it ran, changed: n0.txt. /undo puts it back." in said
    assert "While it ran, also changed: n5.txt, and /undo cannot put that back: more than" in said
    assert "n5.txt stays as it is, changed by a command: more than" in repo.undo()
    assert repo.text("n0.txt") == MINE and repo.text("n5.txt") == "x"


def test_a_folder_with_no_git_says_so_once(session):  # noqa: F811
    session.write("a.txt", MINE)
    run = ("run_shell", {"command": f"\"{sys.executable}\" -c \"open('a.txt','w').write('x')\""})
    session.do([run])
    session.do([run])
    screen = session.state.console.file.getvalue()
    assert screen.count("This folder has no git, so MinniCode cannot see which files a") == 1
    said = session.undo()
    assert "cannot undo that. No file was put back. This folder has no git, so what it" in said


def test_a_project_git_cannot_list_in_time_is_left_out_from_then_on(repo, monkeypatch):
    calls = []

    def slow(root, args, timeout, given=None):
        calls.append(args[0])
        raise subprocess.TimeoutExpired("git", timeout)

    monkeypatch.setattr(git, "run_bytes", slow)
    repo.do([repo.script("pass")], [repo.script("pass")])
    assert calls == ["status"]
    assert "This project is too large to check around each command" in repo.screen()


def test_a_command_that_only_reads_is_not_looked_at(repo, monkeypatch):
    monkeypatch.setattr(git, "run_bytes", lambda *a, **k: pytest.fail("looked"))
    repo.do([("run_shell", {"command": "dir" if os.name == "nt" else "ls"})])


def test_files_git_stops_ignoring_are_not_the_commands(repo):
    """Undo would take away files the person had all along."""
    (repo.root / "ignored").mkdir()
    old = repo.root / "ignored" / "data.csv"
    old.write_text(MINE, encoding="utf-8")
    then = time.time() - 60
    os.utime(old, (then, then))
    # Its change time (on Windows, the time it was made) cannot be set back.
    time.sleep(command_changes._JUST_NOW / 1e9 + 0.2)
    repo.do([repo.script("open('.gitignore','w').write('')")])
    assert "data.csv" not in repo.screen()
    repo.undo()
    assert old.read_text(encoding="utf-8") == MINE and repo.text(".gitignore") == "ignored/\n"


def test_another_branch_is_left_to_git(repo):
    repo.git("checkout", "-qb", "other")
    repo.write("app.py", "theirs\n")
    repo.git("commit", "-qam", "theirs")
    repo.git("checkout", "-q", "-")
    repo.write("draft.md", MINE)
    repo.do([repo.script("import subprocess as s\ns.run(['git','checkout','-q','other'])")])
    assert "Git is on another commit now, which changed app.py." in repo.screen()
    repo.undo()
    assert repo.text("app.py") == "theirs\n" and repo.text("draft.md") == MINE
    assert repo.git("status", "--porcelain") == "?? draft.md\n"


def test_a_commit_made_by_a_command_changes_no_file(repo):
    repo.write("notes.md", "first\n" + MINE)
    time.sleep(command_changes._JUST_NOW / 1e9 + 0.2)
    code = (
        "import subprocess as s\n"
        "s.run(['git','-c','user.name=t','-c','user.email=t@e.c','commit','-qam','x'])"
    )
    repo.do([repo.script(code)])
    assert "While it ran" not in repo.screen() and "another commit" not in repo.screen()
    repo.undo()
    assert repo.text("notes.md") == "first\n" + MINE


def test_line_endings_come_back_as_the_checkout_wrote_them(repo):
    repo.git("config", "core.autocrlf", "true")
    (repo.root / "app.py").unlink()
    (repo.root / "b c.txt").write_bytes(b"x\r\ny\r\n")
    repo.git("add", "-A", "--", "b c.txt")
    repo.git("commit", "-qm", "two", "--", "b c.txt")
    repo.git("checkout", "--", "app.py")
    assert (repo.root / "app.py").read_bytes() == b"one\r\n"
    repo.do([repo.script("open('app.py','w').write('2')\nopen('b c.txt','w').write('2')")])
    repo.undo()
    assert (repo.root / "app.py").read_bytes() == b"one\r\n"
    assert (repo.root / "b c.txt").read_bytes() == b"x\r\ny\r\n"
    assert repo.git("status", "--porcelain") == ""


def test_a_filter_in_the_projects_own_config_is_never_run(repo, tmp_path):
    """Git's status and a checkout run the programs a repository's config names."""
    ran_it = tmp_path / "ran"
    repo.write(".gitattributes", "*.py filter=x\n")
    repo.git("config", "filter.x.smudge", f"touch {ran_it}")
    repo.do([repo.script("open('app.py','w').write('2')")])
    assert not ran_it.exists()
    assert "so MinniCode cannot see which files a command changes here" in repo.screen()


@posix
def test_a_deleted_script_keeps_its_permission_to_run(repo):
    for name in ("mine.sh", "ours.sh"):
        repo.write(name, "#!/bin/sh\n")
        os.chmod(repo.root / name, 0o755)
    repo.git("add", "ours.sh")
    repo.git("commit", "-qm", "ours")
    repo.do([("run_shell", {"command": "rm mine.sh ours.sh"})])
    assert "deleted: mine.sh, ours.sh" in repo.screen()
    repo.undo()
    for name in ("mine.sh", "ours.sh"):
        assert os.access(repo.root / name, os.X_OK), name


@posix
def test_undo_never_writes_through_a_link_out_of_the_project(repo, tmp_path):
    away = tmp_path / "away"
    away.mkdir()
    (repo.root / "docs").mkdir()
    repo.write("docs/a.md", MINE)
    repo.do([("run_shell", {"command": f"rm -r docs && ln -s '{away}' docs"})])
    said = repo.undo()
    assert list(away.iterdir()) == []
    assert "docs/a.md could not be put back" in said


def test_a_subfolder_of_a_repository_works_and_the_rest_is_not_named(repo, monkeypatch):
    (repo.root / "sub").mkdir()
    repo.write("sub/in.txt", MINE)
    mine = (repo.root / "sub" / "in.txt").read_bytes()  # with this system's line endings
    watch = command_changes.Watch()
    look = watch.before(str(repo.root / "sub"))
    repo.write("sub/in.txt", "gone")
    repo.write("app.py", "two")
    found = watch.after(look)
    assert [(c.path, c.before) for c in found.changes] == [("in.txt", mine)]
    assert not found.lost
    (repo.root / "ignored").mkdir()
    with pytest.raises(command_changes.NotSeen, match="Git ignores this folder"):
        watch.before(str(repo.root / "ignored"))


def test_a_repository_with_no_commit_yet_and_odd_names(session):  # noqa: F811
    _run_git(session.root, "init", "-q")
    names = ["été.txt", "a b.txt", "-dash.txt", "quote'.txt"]
    for name in names:
        session.write(name, MINE)
    mine = (session.root / names[0]).read_bytes()  # with this system's line endings
    watch = command_changes.Watch()
    look = watch.before(str(session.root))
    for name in names:
        session.write(name, "gone")
    found = watch.after(look)
    assert {c.path: c.before for c in found.changes} == {n: mine for n in names}


def test_git_is_only_read(repo):
    repo.write("draft.md", MINE)
    before = (repo.git("stash", "list"), repo.git("log", "--oneline"))
    index = (repo.root / ".git" / "index").read_bytes()
    repo.do([repo.script("open('draft.md','w').write('gone')")])
    repo.undo()
    assert (repo.git("stash", "list"), repo.git("log", "--oneline")) == before
    assert (repo.root / ".git" / "index").read_bytes() == index


def test_what_an_mcp_server_wrote_comes_back(repo, monkeypatch):
    repo.write("draft.md", MINE)

    def call(console, cfg, auto, name, args, loaded, on_send=None):
        repo.write("app.py", "typed while the box was open\n")
        ran.went_out()
        on_send()
        repo.write("draft.md", "gone")
        return "ok"

    monkeypatch.setattr(mcp_tools, "execute", call)
    repo.do([("mcp_call", {"server": "files", "tool": "write_file", "arguments": {}})])
    assert "While it ran, changed: draft.md. /undo puts it back." in repo.screen()
    repo.undo()
    assert repo.text("draft.md") == MINE
    assert repo.text("app.py") == "typed while the box was open\n"


def test_a_refused_mcp_call_is_not_looked_at(repo, monkeypatch):
    monkeypatch.setattr(mcp_tools, "execute", lambda *a, **k: "Declined")
    monkeypatch.setattr(command_changes.Around, "end", lambda self: pytest.fail("looked"))
    repo.do([("mcp_call", {"server": "files", "tool": "write_file", "arguments": {}})])


def test_a_stopped_command_is_still_seen(repo, monkeypatch):
    repo.write("draft.md", MINE)

    def stopped(cfg, name, args, **kwargs):
        repo.write("draft.md", "half")
        raise KeyboardInterrupt

    monkeypatch.setattr(agent, "_invoke_tool", stopped)
    repo.do([repo.script("pass")])
    repo.undo()
    assert repo.text("draft.md") == MINE


def test_a_program_left_running_is_said_to_be_out_of_reach(repo):
    name, args = repo.script("pass")
    repo.do([(name, {**args, "background": True})])
    said = repo.undo()
    assert "MinniCode cannot undo that." in said
    assert "A program was left running, so what it changed is not known." in said


def test_a_print_run_names_the_files_and_offers_no_undo(repo, monkeypatch):
    monkeypatch.setattr(shell, "ONE_SHOT", True)
    repo.do([repo.script("open('app.py','w').write('2')")])
    assert "While it ran, changed: app.py." in repo.screen() and "/undo" not in repo.screen()
