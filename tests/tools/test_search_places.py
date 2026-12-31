"""Where a search looks, read from its words (tools/search_places.py). `grep -r -A 3 KEY` looks in
the folder it stands in. With the 3 taken for its pattern and KEY for a file, an ignored .env was
printed, and so it was where the search did not stand at the start of the command."""

import ntpath
import os
import shutil
import subprocess
import types

import pytest

from minni_code.tools import left_out, search_places, shell

POSIX = os.name != "nt"
REFUSED = [
    # what an option is given is no pattern and no folder; "there" is a file here
    "grep -r -A 3 there",
    "grep -r -A 3 there >o.txt",
    "grep -r -m 1 there",
    "grep -r -e KEY -f there",
    "grep -r --regexp KEY --file there",
    "grep -r KEY --exclude there",
    "grep -r --unknown-option KEY there",
    "rg -uuu -A 3 there",
    "rg -uuu -e KEY --hostname-bin there",
    "git grep --no-index -A 3 there",
    "git grep --no-index -e KEY -f there",
    "git grep --no-index -f there -f there",
    # git's own ways to say where, and to open what it finds
    "git grep --no-index KEY :/ there",
    "git grep --no-index KEY there src/*",
    # git cleans a pattern before it uses it
    "git grep --no-index KEY there 'src/./*'",
    "git grep --no-index KEY there 'src/../src/*'",
    "git grep --no-index KEY there 'src//*'",
    "git grep --no-index KEY there './src/./.e*'",
    "git grep --no-index KEY there '*/../src/*'",
    "git grep --no-index KEY there '*/../src/.env'",
    "git grep --no-index KEY there 'src/.[[:alpha:]]nv'",
    "git grep --no-index KEY there ':(glob)src/./*'",
    "git grep --no-index KEY -- there 'src/./*'",
    "git grep --untracked --no-exclude-standard KEY -- 'src/./*'",
    "git -C src grep --no-index KEY a.py '../src/*'",
    "cd src && git grep --no-index KEY a.py '../src/*'",
    "git grep --no-index -Ocat KEY",
    "git grep --no-index -l -Ocat KEY",
    'git -c alias.g="grep --no-index" g KEY',
    # two paths that are not both in the repository: git diff reads them as --no-index does
    "git diff ../other src",
    "git diff -- src ../other",
    "git -C .. diff project/src project/plain",
    "git diff src /dev/null",
    "git diff $X /dev/null",
    "cd ..; git diff project/src project/plain",
    # not at the start of the command
    "nice -n 5 grep -r KEY",
    "timeout 5 grep -r KEY",
    "env -u X grep -r KEY",
    "command -p grep -r KEY",
    "time -p grep -r KEY",
    "echo . | xargs -n1 grep -r KEY",
    "echo . | xargs -I{} grep -r KEY {}",
    # nothing at all when nothing changed, and then grep looks in the folder it stands in
    "bash -c 'F=$(git diff --name-only); grep -r KEY $F'",
]
REFUSED_WINDOWS = [
    "git grep --no-index KEY src\\*",
    "git grep --no-index KEY there .\\src\\*",
    "git grep --no-index KEY src/plain src\\.e*",
    "git grep --no-index KEY there src\\.\\*",
    "git grep --no-index KEY there src\\..\\src\\*",
    "git diff ..\\other NUL",
]
REFUSED_POSIX = [
    "if grep -r KEY; then :; fi",
    "while grep -r KEY; do break; done",
    "! grep -r KEY",
    "{ grep -r KEY; }",
    "for d in .; do grep -r KEY $d; done",
    "for d in .; do grep -r KEY $d there; done",
    'for d in src plain; do grep -r KEY "$d"; done',
    "cd plain; grep -r KEY $OLDPWD",
    "cd plain && grep -r KEY ~-",
    "GIT_DIR=/nowhere git diff src plain",
    "cd plain; grep -r KEY ${OLDPWD}/src",
    "cd plain; D=$OLDPWD; grep -r KEY $D",
    "cd plain; cd ../other; grep -r KEY $OLDPWD",
    "cd plain; grep -r KEY $(git rev-parse --show-toplevel)",
    'cd plain; T="$(git rev-parse --show-toplevel)"; grep -r KEY "$T/src"',
    "cd plain; T=`git rev-parse --show-toplevel`; grep -r KEY $T",
    # a cd that does not move what comes after it
    "(cd plain); grep -r KEY .",
    "(cd plain && ls); grep -r KEY src",
    "cd plain & grep -r KEY .",
    "cd plain | cat; grep -r KEY .",
    # nor one in a body that may never run, or is only written down
    "x() { cd plain; }; grep -r KEY .",
    "function x { cd plain; }; grep -r KEY .",
    "for i in; do cd plain; done; grep -r KEY .",
    "for i in; do\ncd plain\ndone\ngrep -r KEY .",
    "while false; do cd plain; done; git grep --no-index KEY",
    "if false; then cd plain; fi; grep -r KEY .",
    "if false; then cd plain; else grep -r KEY .; fi",
    "if true; then :; elif cd plain; then :; fi; grep -r KEY .",
    "while true; do if false; then cd plain; fi; grep -r KEY .; break; done",
    "x() { cd plain; }; for f in $(git diff --name-only); do cd $(dirname $f); grep -r KEY .; done",
    "env cd plain; grep -r KEY .",
    # and what nobody can tell is asked where the command was before such a cd too
    "{ cd plain; }; echo ${OLDPWD} | xargs grep -r KEY",
    "if cd plain; then echo .. | xargs grep -r KEY; fi",
    "for i in 1; do cd plain; grep -r KEY $D; done",
    # a folder that the command keeps before it goes elsewhere
    "D=$PWD; cd plain; grep -r KEY $D",
    'D=$(pwd); cd plain && grep -r KEY "$D/src"',
    "export D=${PWD}; cd plain; rg -uuu KEY $D",
    "T=$(git rev-parse --show-toplevel); cd ../other; grep -r KEY $T",
    "cd plain; for f in $(git rev-parse --show-toplevel); do grep -r KEY $f; done",
    'D=$PWD; cd plain; bash -c "grep -r KEY $D"',
    # what the command itself says is a path
    "A=../other; git diff $A src",
    "for d in ../other; do git diff $d src; done",
    "cd /; git diff $OLDPWD/src $OLDPWD/plain",
    # not one file at a time: nothing at all, a folder, or something else beside the files
    "F=$(git diff --name-only); grep -r KEY $F",
    "for f in $(git ls-files); do grep -r KEY ${f%/*}; done",
    "for f in $(git ls-files; echo .); do grep -r KEY $f; done",
    "for f in $(git ls-files | xargs dirname); do grep -r KEY $f; done",
    "for f in $(git ls-files | grep -o '^[a-z]*'); do grep -r KEY $f; done",
    "for f in $(git ls-files -o); do grep -r KEY $f; done",
    "for f in $(find . ! -type f); do grep -r KEY $f; done",
    "for d in $(ls); do grep -r KEY $d; done",
    "F=$(git ls-files); F=.; for f in $F; do grep -r KEY $f; done",
    "echo . | while read d; do grep -r KEY $d; done",
]
FREE = [
    "grep -r KEY plain",
    "grep -r -A 3 KEY plain",
    "grep -r -A 3 KEY there",
    "grep -r -e KEY plain",
    "grep -rl KEY .",
    "grep -n -A 3 KEY there",
    "rg -uuu -A 3 KEY plain",
    "git grep -A 3 KEY",
    "git grep KEY src",
    "git grep --no-index KEY plain",
    "git grep --no-index -l KEY",
    'git grep --no-index KEY "src/*.py"',
    "git grep --no-index KEY there 'src/./*.py'",
    "git grep --no-index KEY there 'src/../plain/*'",
    "git -C src grep --no-index KEY a.py '../plain/*'",
    "git diff src plain",
    "git diff main",
    "git diff there ../other/a.txt",
    "git diff --no-index /dev/null src/a.py",
    "git diff plain /dev/null",
    "nice -n 5 grep -r KEY plain",
    "time -p grep -n KEY there",
]
FREE_POSIX = [
    "if grep -rq KEY src; then :; fi",
    "if grep -r KEY plain; then :; fi",
    "for d in plain; do grep -r KEY $d; done",
    "for f in src/*.py; do grep -n KEY $f; done",
    "for d in */; do echo $d; done",
    # two commits, and what the command does not say
    "A=$(git rev-parse HEAD~1); H=$(git rev-parse HEAD); git diff $A $H",
    "git diff $BASE $HEAD",
    "git diff --stat $A $B",
    "git diff $BASE src",
    'git diff "$1" "$2" -- src',
    "B=$(git merge-base origin/main HEAD); git diff $B src",
    "B=$(gh pr view 5 --json baseRefOid --jq .baseRefOid); git diff $B src/a.py",
    "cd $REPO && git diff $BASE $HEAD",
    # after a cd, what is not known is not the folder it left
    "cd ../other && grep -rn X $(git diff --name-only)",
    "cd ../other; S=/tmp/x; grep -rn X $S/src",
    "cd ../other && grep -rn X $D",
    "cd plain && grep -rn X $(git rev-parse --show-toplevel)/plain",
    "(cd ../other && ls); grep -rn X plain",
    "(cd plain && grep -rn X .)",
    "cd plain && (grep -rn X . | head)",
    "cd plain && ls | head; grep -rn X .",
    "if [ -d plain ]; then cd plain; grep -rn X .; fi",
    "if cd plain; then grep -rn X .; fi",
    "{ cd plain && grep -rn X .; }",
    "for i in 1 2; do cd plain; grep -rn X .; done",
    "cd plain; if true; then grep -rn X .; fi",
    "x() { cd plain; grep -rn X .; }; x",
    "for d in plain; do cd $d; done; grep -rn X plain",
    "D=$PWD; cd ../other; grep -rn X .",
    "D=$PWD/plain; cd ../other; grep -rn X $D",
    "cd ../other; D=$PWD; grep -rn X $D",
    # one file at a time
    "for f in $(git ls-files '*.py'); do grep -Hrn X $f; done",
    'for f in $(git diff --name-only | sort -u); do grep -rn X "$f"; done',
    "F=$(git ls-files '*.py'); for f in $F; do grep -rn X $f; done",
    "for f in $(find . -name '*.py'); do grep -Hrn X $f; done",
    "for f in $(find . -name '*.py' ! -path './plain/*'); do grep -Hrn X $f; done",
    "for f in $(grep -rl KEY plain); do grep -rn X $f; done",
    "git ls-files '*.py' | while IFS= read -r f; do grep -Hrn X \"$f\"; done",
    "git ls-files '*.py' | xargs -I{} grep -Hrn X {}",
    # something in a folder that is named
    "for d in $(ls plain); do grep -rn X plain/$d; done",
    "ls plain | while read d; do grep -rn X plain/$d; done",
]


@pytest.fixture
def project(tmp_path):
    root = tmp_path / "project"
    for name in (".env", "there", "src/.env", "src/a.py", "plain/b.py", "../other/a.txt"):
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("KEY\n", encoding="utf-8")
    (root / ".gitignore").write_text(".env\n", encoding="utf-8")
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    return str(root)


def _wrong(root, commands, wanted):
    return [c for c in commands if bool(shell.command_escape_reason(root, c)) is not wanted]


def test_a_search_that_would_print_the_env_is_refused(project, monkeypatch):
    monkeypatch.setenv("OLDPWD", os.path.join(project, "plain"))  # not the folder a cd left
    with open(os.path.join(project, "../other/.env"), "w", encoding="utf-8") as f:
        f.write("KEY\n")
    of_this_system = REFUSED_POSIX if POSIX else REFUSED_WINDOWS
    assert _wrong(project, REFUSED + of_this_system, True) == []


def test_an_ordinary_search_runs(project):
    assert _wrong(project, FREE + FREE_POSIX * POSIX, False) == []


@pytest.mark.skipif(not POSIX or not shutil.which("bash"), reason="runs the commands in bash")
def test_what_runs_does_not_print_the_env(project):
    """The tables above, asked of the programs themselves: a command that runs prints no .env, and
    the refused ones are no invention (most of them do print it on this computer)."""
    with open(os.path.join(project, ".env"), "w", encoding="utf-8") as f:
        f.write("KEY=hidden\n")
    shutil.copy(os.path.join(project, ".env"), os.path.join(project, "src", ".env"))

    def shows(command):
        done = subprocess.run(
            ["bash", "-c", command], cwd=project, capture_output=True, stdin=subprocess.DEVNULL
        )
        return b"hidden" in done.stdout

    assert [c for c in FREE + FREE_POSIX if shows(c)] == []
    git = [c for c in REFUSED if c.startswith("git")]
    assert sum(map(shows, git)) > len(git) // 2


def test_the_answer_names_the_program_that_was_asked_for(project):
    for command, says in {
        "git diff ../other src": "'git diff' would print",
        "git grep --no-index KEY": "'git grep' would print",
        "grep -r KEY .": "'grep' would print",
    }.items():
        why = shell.command_escape_reason(project, command)
        assert says in why and ("--exclude" in why) is says.startswith("'grep"), why


def test_the_places_of_a_search():
    named = search_places.named
    assert named("grep", ["-r", "-A", "3", "KEY"]) == []
    assert named("grep", ["-r", "-e", "KEY", "src"]) == ["src"]
    assert named("grep", ["-r", "KEY", "src", "-f"]) == ["KEY", "src"]
    assert named("rg", ["--files", "src"]) == ["src"]
    assert named("git", ["-r", "-Ocat", "KEY", "src"]) == ["src"]
    assert named("ag", ["KEY"]) is None
    assert not left_out.names_only("git", ["-l", "-Ocat", "KEY"])
    assert left_out.names_only("git", ["-l", "KEY"])


def test_a_path_as_windows_writes_it_fits_gits_own_pattern(project, monkeypatch):
    """git takes a `\\` for a `/` there, and its pattern is asked of a path with a `\\`."""
    windows = types.SimpleNamespace(
        name="nt",
        sep="\\",
        path=types.SimpleNamespace(
            join=ntpath.join, relpath=ntpath.relpath, realpath=ntpath.normpath
        ),
    )
    monkeypatch.setattr(shell, "os", windows)
    monkeypatch.setattr(search_places, "os", windows)
    for written, printed, not_printed in [
        ("src/*", [".env", "lib\\.env"], []),
        ("src\\*", [".env", "lib\\.env"], []),
        (".\\src\\*.py", ["a.py", "lib\\b.py"], [".env"]),
        ("src\\..\\src\\.\\*", [".env", "lib\\.env"], []),
        ("C:\\web\\src\\*", [".env", "lib\\.env"], []),
    ]:
        (place,) = search_places.named("git", ["-r", "KEY", written])
        folder, spec = search_places.git_place(place, "C:\\web")
        fits = shell._git_fits(spec)
        assert ntpath.normpath(folder) == "C:\\web\\src"
        assert all(map(fits, printed)) and not any(map(fits, not_printed)), written


def test_a_full_path_beside_a_second_file(project):
    full = f'git grep --no-index KEY there "{project}/%s"'
    assert _wrong(project, [full % "src/*", full % "src/./.e*"], True) == []
    assert _wrong(project, [full % "src/*.py", full % "plain/*"], False) == []


def test_gits_word_for_no_file_needs_no_file(project, monkeypatch):
    there = os.path.lexists
    monkeypatch.setattr(os.path, "lexists", lambda p: "null" not in str(p) and there(p))
    assert _wrong(project, ["git diff src /dev/null", "git diff $X /dev/null"], True) == []
    assert _wrong(project, ["git diff plain /dev/null", "git diff src/a.py /dev/null"], False) == []


def test_a_variable_that_may_hold_nothing_is_not_one_file():
    held = search_places.files_one_by_one
    assert held("F=$(git diff --name-only); grep -r KEY $F") == frozenset()
    assert held("F=$(git diff --name-only); G=$F; grep -r KEY $G") == frozenset()
    assert held("F=$(git ls-files); for f in $F; do grep -r KEY $f; done") == {"f"}
    assert held("for f in $(git ls-files); do g=$f; grep -r KEY $g; done") == {"f", "g"}
    assert held("git ls-files | while read -r f; do grep -r KEY $f; done") == {"f"}


def test_the_folder_after_a_body_is_the_one_before_it():
    def folders(text):
        """The folder of each `at` in a text, where a cd moves and a body moves nothing after it."""
        outer, before, here, found = [], "", "top", ""
        for words, after in shell._pieces(text):
            here = search_places.group(outer, before, words, here)
            words = search_places.unwrapped(words, shell._program_name)
            here = words[1] if words[:1] == ["cd"] else here
            found += f"{here} " if words[:1] == ["at"] else ""
            before = after
        return found.split()

    assert folders("(cd a; at); at") == ["a", "top"]
    assert folders("x() { cd a; at; }; at") == ["a", "top"]
    assert folders("for i in 1; do cd a; at; done; at") == ["a", "top"]
    assert folders("if at; then cd a; at; elif at; then cd b; at; else at; fi; at") == [
        *("top", "a", "top", "b", "top", "top")
    ]
    assert folders("if cd a; then at; fi; at") == ["a", "a"]
    assert folders("( if at; then cd a; fi; at ); at") == ["top", "top", "top"]
    assert folders("while at; do { cd a; at; }; at; done; at") == ["top", "a", "top", "top"]
    assert folders("cd a; echo done } fi; at") == ["a"]


def test_where_a_command_starts():
    def start(text):
        return " ".join(search_places.unwrapped(text.split(), shell._program_name))

    assert start("if ! nice -n 5 env -u X A=1 grep -r KEY") == "grep -r KEY"
    assert start("timeout -k 5 10 grep KEY") == "grep KEY"
    assert start("xargs -0 -I {} grep KEY {}") == "grep KEY {}"
    assert start("stdbuf -oL /usr/bin/time -p grep KEY") == "grep KEY"
    assert start("python -m env grep") == "python -m env grep"
