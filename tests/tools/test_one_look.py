"""One end for every look the command guard takes through folders (tools/one_look.py)."""

import glob
import itertools
import os
import pathlib
from types import SimpleNamespace

import pytest

from minni_code.memory import notes_trust
from minni_code.tools import fs, handed_on, note_writes, one_look, shell, wildcards
from tests.cases import each_case


@pytest.fixture
def tree(tmp_path):
    for n in range(40):
        (tmp_path / "deep" / f"d{n}" / "e").mkdir(parents=True)
        (tmp_path / "deep" / f"d{n}" / "e" / "a.py").write_text("x\n")
    (tmp_path / "conf" / "[x]").mkdir(parents=True)
    (tmp_path / "conf" / ".hidden").write_text("x\n")
    (tmp_path / "conf" / "b.json").write_text("{}\n")
    (tmp_path / "conf" / "[x]" / "c.json").write_text("{}\n")
    return tmp_path


def ticking(monkeypatch, step):
    """A clock that goes on by `step` each time it is read, so no test needs a big disk."""
    ticks = itertools.count(1, step)
    monkeypatch.setattr(one_look, "time", SimpleNamespace(monotonic=lambda: next(ticks)))
    return ticks


def test_a_wildcard_gives_what_the_shell_gives(tree):
    patterns = "* ** */ **/ **/*.py */*/*.json conf/.* conf/[[]x]/* d*/d1*/**/a.py none/* conf ''"
    for pattern in patterns.split():
        for recursive in (True, False):
            path = os.path.join(glob.escape(str(tree)), pattern.strip("'"))
            wanted = list(glob.iglob(path, recursive=recursive))
            assert list(one_look.fits(path, recursive)) == wanted, pattern


def test_a_wildcard_that_gives_nothing_ends(tree, monkeypatch):
    ticks = ticking(monkeypatch, 0.2)
    with pytest.raises(one_look.TooMany):
        list(one_look.fits(str(tree / "**" / "nothing"), recursive=True))
    assert next(ticks) < 5  # of 80 folders it went into a few
    with pytest.raises(one_look.TooMany):
        list(one_look.walk(str(tree)))


def test_all_looks_of_a_question_share_the_time(monkeypatch):
    now = [100.0]
    monkeypatch.setattr(one_look, "time", SimpleNamespace(monotonic=lambda: now[0]))
    with one_look.one_question():
        for _ in range(4):
            with one_look.one_question():
                end = one_look.until(0.5)
            assert now[0] + one_look._LEAST < end < 104  # and the next has some left
            now[0] = end
        now[0] = 200.0
        assert one_look.until(0.5) == 200 + one_look._LEAST
    assert one_look.until(0.5) == 202


def test_a_slow_wildcard_hides_no_secret(tree, monkeypatch):
    monkeypatch.chdir(tree)
    (tree / "conf" / "credentials.json").write_text("CANARY\n")
    slow = "cat deep/**/nothing; "
    assert shell.command_escape_reason(str(tree), slow) is None
    for command in ("cat conf/*", "cat conf/*.json", "grep -rh k --include='*.json' ."):
        ticking(monkeypatch, 0.016)
        assert shell.command_escape_reason(str(tree), slow + command), command


def test_a_look_that_is_cut_short_asks_after_a_web_page(tree, monkeypatch):
    for asked, said in (("is_name", False), ("is_own", False), ("names_here", ())):
        monkeypatch.setattr(notes_trust, asked, lambda *_, said=said: said)
    assert not note_writes._is_a_note("deep/*/*/*", str(tree))
    ticking(monkeypatch, 0.8)
    assert note_writes._is_a_note("deep/*/*/*", str(tree))


def _refused_when_slow(tree, monkeypatch, command):
    assert shell.command_escape_reason(str(tree), command) is None  # with time it runs
    with monkeypatch.context() as slow:
        ticking(slow, 0.4)
        assert shell.command_escape_reason(str(tree), command) == shell.TOO_MANY_FILES


def test_a_wildcard_that_runs_out_of_time_is_refused(tree, monkeypatch):
    """`cat $TMPDIR/*/*` ran because the look at 16,000 entries ended early."""
    monkeypatch.chdir(tree)
    commands = [
        "cat deep/*/*/*",
        "cat deep/**/nothing",
        "head -n 1 deep/d1*/e/*",
        "cd deep && cat */*/*",
        "sh -c 'cat deep/*/*/*'",
        "for f in deep/*/*/*; do cat $f; done",
        "grep -r k deep/*/*",
        "tar cf - deep/*/* | tar xOf -",
        "echo $(cat deep/*/*/*)",
    ]
    each_case(_refused_when_slow, "command", commands, tree=tree, monkeypatch=monkeypatch)
    with pytest.raises(fs.ToolError, match="Refused: .*name the files you want.*search_files"):
        ticking(monkeypatch, 0.4)
        shell.check_command(str(tree), "cat deep/*/*/*")


def test_a_wildcard_for_too_many_files_is_refused(tree, monkeypatch):
    monkeypatch.setattr(shell, "_WILD_FILES", 30)
    assert shell.command_escape_reason(str(tree), "cat deep/*/*/*") == shell.TOO_MANY_FILES
    assert shell.command_escape_reason(str(tree), "cat deep/d1*/*/*") is None
    monkeypatch.setattr(handed_on, "_MAX_PLACES", 5)
    packed = "tar cf - deep/d1*/e | tar xOf -"
    assert shell.command_escape_reason(str(tree), packed) == shell.TOO_MANY_FILES


def test_what_names_no_wildcard_or_only_lists_still_runs(tree, monkeypatch):
    """`grep -r` in a big project is looked through for as long as there is time, then it runs."""
    for command in ("grep -rn k deep", "rg k deep", "ls -d deep/**/nothing", "ls deep/*/*/*"):
        ticking(monkeypatch, 0.4)
        assert shell.command_escape_reason(str(tree), command) is None, command


def test_a_place_of_sign_ins_that_was_not_seen_whole_counts_as_one(tmp_path, monkeypatch):
    home = pathlib.Path(os.path.realpath(tmp_path)) / "home"
    for n in range(40):
        (home / ".tool" / f"d{n}").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    assert fs.holds_credentials(str(home / ".tool")) is None
    ticking(monkeypatch, 0.4)
    assert fs.holds_credentials(str(home / ".tool")) == "your .tool"


def test_windows_wildcards_that_run_out_of_time_are_refused(tree, monkeypatch):
    monkeypatch.setattr(wildcards, "ON", True)
    assert wildcards.taken_in(str(tree), "type deep\\d1\\e\\*") is None
    ticking(monkeypatch, 1.5)
    with pytest.raises(one_look.TooMany):
        wildcards.taken_in(str(tree), "type deep\\*\\e\\*")
    monkeypatch.setattr(wildcards, "_MAX_NAMES", 30)
    with pytest.raises(one_look.TooMany):
        wildcards.taken_in(str(tree), "type deep\\*\\e\\*")
    # Below a folder the limit is only an end, or every search of a big project would be refused.
    assert wildcards._found(str(tree), "deep\\d1\\*", [], True) is None


def test_what_is_kept_is_kept_for_one_question_only(monkeypatch, tmp_path):
    """The list of refused folders was worked out six times for one command. Between two commands
    a home or a setting may change, so nothing is kept for longer."""
    made = []

    def make():
        made.append(1)
        return len(made)

    assert (one_look.kept("a", make), one_look.kept("a", make)) == (1, 2)
    with one_look.one_question():
        assert one_look.kept("a", make) == 3
        with one_look.one_question():
            assert one_look.kept("a", make) == 3
        assert one_look.kept("a", make) == 3
    assert one_look.kept("a", make) == 4

    folder = tmp_path / "moved"
    folder.mkdir()
    command = f"cat {folder}/a.txt"
    assert shell.command_escape_reason(str(tmp_path), command) is None
    monkeypatch.setenv("MINNI_CODE_HOME", str(folder))
    assert "MinniCode's own home" in shell.command_escape_reason(str(tmp_path), command)
