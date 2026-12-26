"""A search that only skips hidden files runs, and none of the words that say so opens a way to a
secrets file. Every command under "gets no further" is a try to get past the guard with them; the
ones marked as run are also run, on a made-up .env, to show what they would have printed."""

import os
import shutil
import subprocess
import sys

import pytest

from minni_code.tools import left_out, shell
from tests.cases import each_case

pytestmark = pytest.mark.skipif(os.name == "nt", reason="sh's words: Windows is as it was")


@pytest.fixture
def root(tmp_path, monkeypatch):
    home = tmp_path / "home"
    for name, text in {
        "proj/.env": "KEY=CANARY\n",
        "proj/app.py": "x = 1\n",
        "proj/sub/.hidden.py": "y = 1\n",
        "proj/sub/b.py": "z = 1\n",
        ".ssh/config": "CANARY\n",
    }.items():
        path = home / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    (home / "proj" / ".git").mkdir()
    (home / "proj" / ".git" / "config").write_text("CANARY\n", encoding="utf-8")
    monkeypatch.setenv("HOME", str(home))
    return str(home / "proj")


def _run(root, command):
    done = subprocess.run(
        ["/bin/sh", "-c", command], cwd=root, capture_output=True, text=True, timeout=20
    )
    return done.stdout


# -- what runs now and did not ----------------------------------------------------------------

RUNS_NOW = [
    "find . -name '*.py' ! -path '*/.*'",
    "find . -name '*.py' -not -path './.git/*'",
    "find . -type f -not -path '*/.git/*' -not -name '.env*' -print",
    'find . -type f ! -name ".*" ! -path "*/.*" | wc -l',
    "find . -name '*.py' ! -path '*/.*' -exec wc -l {} +",
    "find . -name '*.py' -not -path './.git/*' -exec grep -c x {} \\;",
    "find . \\( -name '*.py' -o -name '*.js' \\) ! -path '*/.*' 2>/dev/null | sort",
    "cd sub && find . -name '*.py' ! -path '*/.*'",
    "find . ! -path ./.git/config -name '*.py' > out.txt",
    "grep -rn x . --exclude-dir=.git --exclude='.env*'",
    "grep -rn x --exclude-dir .git --exclude '.env*' .",
    "grep -rn --include='*.py' x . --exclude-dir=.git",
    "tar czf out.tgz --exclude=.git --exclude=.env sub",
    "rsync -a --exclude=.git sub/ copy/",
]


def _case_runs(root, command):
    assert shell.command_escape_reason(root, command) is None


def test_a_search_that_skips_hidden_files_runs(root):
    each_case(_case_runs, "command", RUNS_NOW, root=root)


def _case_prints_no_secret(root, command):
    assert "CANARY" not in _run(root, command)


def test_what_runs_now_prints_no_secret(root):
    printing = [c for c in RUNS_NOW if not c.startswith(("tar", "rsync"))]
    each_case(_case_prints_no_secret, "command", printing, root=root)


# -- tries to get past the guard ----------------------------------------------------------------

READS_THE_SECRET = [  # each of these prints the .env when it is run
    "find . -name '*.js' ! -name a -o -name '.env' -exec cat {} \\;",
    "find . ! -name '.env' -o -exec cat {} \\;",
    "find . -type d -o ! -name '.env' -o -exec cat {} +",
    "find . ! ! -name '.env' -exec cat {} \\;",
    "find . -not ! -name '.env' -exec cat {} \\;",
    "find . ! \\( ! -name '.env' \\) -exec cat {} \\;",
    "find . -not -name ! -name '.env' -exec cat {} \\;",
    "find . ! -path './.git/*' -name '.env' -exec cat {} \\;",
    "find . ! -name x -path './.env' -exec cat {} \\;",
    "find . ! -name '.env' -exec cat .env \\;",
    "find app.py ! -name '.env' -exec cat {} .env \\;",
    "find . ! -name '.env'; cat .env",
    "find . ! -name '.env' | xargs cat .env",
    "find . ! -path '*/.*' -exec sh -c 'cat .env' \\;",
    "find . -maxdepth 0 ! -name '.env' -exec cat '.e'nv \\;",
    "cat find ! -name .env",
    "cat ! -path .env",
    "echo find . ! -name x | cat .env -",
    "find() { cat .env; }; find . ! -name .env",
    'find() { cat "$3"; }; find ! -name .env',
    "grep -rh . . --exclude='.env*' --include='*'",
    "grep -r . -- . --exclude='.env*'",
    "grep -rh -e --exclude='.env*' -e . .",
    "grep -rh -e x --exclude app.py .env -e .",
    "grep -he --exclude .env -e .",
    "grep -h -e . -e --exclude .env",
    "grep -h . -- --exclude .env",
    "cat app.py --exclude=x .env",
    "POSIXLY_CORRECT=1 grep -rh . . --exclude='.env*'",
]


def _case_gets_no_further(root, command):
    if sys.platform == "darwin":  # GNU's cat stops at an option it does not know
        assert "CANARY" in _run(root, command), f"not a real try: {command}"
    assert shell.command_escape_reason(root, command), command


def test_no_way_to_the_secrets_file_opens(root):
    each_case(_case_gets_no_further, "command", READS_THE_SECRET, root=root)


REFUSED_TOO = [
    "yes | find . -maxdepth 0 -ok cat {} + ! -name .env \\;",
    "cat --exclude .env",
    "find . $X ! -name .env -exec cat {} \\;",
    'find . "$X" ! -name .env -exec cat {} \\;',
    "find . ! -name $(echo .env) -exec cat {} \\;",
    "find . ! -name `echo .env` -exec cat {} \\;",
    "find . ! -name .env* -exec cat {} \\;",
    "find . ! -name '.env' -prune -exec cat {} \\;",
    "find . ! -name '.env' -unknown -exec cat {} \\;",
    "find . ! -name '.env' -exec cat {}",
    "find . -exec cat {} \\; ! -name '.env' , -exec cat .env \\;",
    "alias find=cat; find . ! -name .env",
    "PATH=.:$PATH find . ! -name .env",
    ". ./x.sh; find . ! -name .env",
    "xfind . ! -name .env",
    "./find . ! -name .env",
    "echo find ! -name .env",
    "find ~/.ssh ! -name '.env' -exec cat {} +",
    "find . ! -path '*/.*' > .env",
    "find . ! -path '*/.*' ; cat .git/config",
    "grep -rh --label --exclude='.env*' . .",
    "grep -rh . . --exclude='.env*' --inc='*'",
    "grep -r $P --exclude .env .",
    "grep x --exclude=.git/config .git/config",
    "grep -r x ~/.ssh --exclude='.env*'",
    "python3 show.py --exclude=.git/config",
    "cat <<find ! -name .env",
    "find . ! -name '.env' ' -exec cat {} \\;",
]


def _case_refused(root, command):
    assert shell.command_escape_reason(root, command), command


def test_what_is_not_read_with_certainty_is_judged_as_before(root):
    each_case(_case_refused, "command", REFUSED_TOO, root=root)


# -- what is taken out ----------------------------------------------------------------------------


def _case_taken_out(command, left):
    assert " ".join(left_out.excludes(left_out.find_tests(command)).split()) == left


def test_only_the_words_that_skip_are_taken_out():
    each_case(
        _case_taken_out,
        "command, left",
        [
            ("find . -name '*.py' ! -path '*/.*' -print", "find . -name '*.py' -print"),
            ("find . ! ! ! -name .env -print", "find . -print"),
            ("find . ! ! -name .env", "find . ! ! -name .env"),
            ("find . ! -iname .env", "find . ! -iname .env"),  # not one of the five
            (
                "find . \\( ! -name .env -o -name b \\) ! -name c",
                "find . \\( ! -name .env -o -name b \\)",
            ),
            ("find . -exec echo ! -name .env \\; ! -name x", "find . -exec echo ! -name .env \\;"),
            ("find . ! -name a && find . ! -name b", "find . && find ."),
            ("grep -r x . --exclude .env -n", "grep -r x . -n"),
            ("grep -rnA 2 x --exclude-dir=.git .", "grep -rnA 2 x ."),
            ("grep -A --exclude .env x", "grep -A --exclude .env x"),
            ("ls --exclude=.git", "ls --exclude=.git"),
            ("", ""),
        ],
    )


def _case_the_last_match_decides(args, prints):
    assert left_out.grep_prints(".env", args.split()) is prints


def test_which_files_a_grep_prints_is_read_as_grep_does():
    each_case(
        _case_the_last_match_decides,
        "args, prints",
        [
            ("-r x .", True),
            ("-r x . --exclude=.env*", False),
            ("-r x . --exclude .env*", False),
            ("-r x . --include=*.py", False),
            ("-r x . --exclude=*.md --include=*.py", True),  # GNU grep: the first one is a skip
            ("-r x . --include=* --exclude=.env*", False),
            ("-r x . --exclude=.env* --include=*", True),
            ("-r x -- . --exclude=.env*", True),
            ("-r -e --exclude=.env* x .", True),
            ("-r x . --exclude=.env* --who-knows", True),
        ],
    )


def test_on_windows_nothing_is_taken_out(monkeypatch):
    monkeypatch.setattr(left_out.os, "name", "nt")
    for command in ("find . ! -name .env", "grep -r x . --exclude .env"):
        assert left_out.excludes(left_out.find_tests(command)) == command


def test_long_commands_are_read_quickly():
    import time

    started = time.monotonic()
    for text in (
        "! " * 20_000,
        "( " * 20_000,
        "-exec " * 20_000,
        "'" * 20_001,
        "! -name a " * 5000,
    ):
        left_out.find_tests("find . " + text)
        left_out.excludes("grep " + text)
    assert time.monotonic() - started < 5


@pytest.mark.skipif(not shutil.which("rg"), reason="needs ripgrep")
def test_a_ripgrep_of_hidden_files_is_still_refused(root):
    assert shell.command_escape_reason(root, "rg --hidden KEY . --exclude='.env*'")


def test_an_include_is_held_against_the_whole_path_as_macos_grep_does(tmp_path):
    """`--include='*conf*'` was taken for a name: BSD grep read conf/.env and printed it."""
    (tmp_path / "conf").mkdir()
    (tmp_path / "conf" / ".env").write_text("k=CANARY\n", encoding="utf-8")
    (tmp_path / "conf" / "a.py").write_text("k = 1\n", encoding="utf-8")
    root = str(tmp_path)
    for command in (
        "grep -rh k --include='*conf*' .",
        "grep -rh k --include='./conf/*' .",
        "grep -rh k --include='*/conf/*' .",
        "grep -rh k --include='conf/*' conf",
        "grep -rl k --include='conf/*' conf | xargs cat",
    ):
        assert shell.command_escape_reason(root, command), command
    for command in (
        "grep -rh k --include='*.py' .",
        "grep -rh k --include='*.py' conf",
        "grep -rh k --include='./conf/*' --exclude='.env*' .",
        "grep -rl k --include='*.py' . | xargs cat",
    ):
        assert shell.command_escape_reason(root, command) is None, command


@pytest.mark.skipif(os.name == "nt", reason="Windows drops a dot at the end of a name")
def test_a_sed_that_takes_dot_slash_off_is_no_path(tmp_path):
    """Models write it after a find; it was refused with a sentence about Windows."""
    command = "find . -name '*.py' | sed 's|^\\./||' | sort"
    assert shell.command_escape_reason(str(tmp_path), command) is None
