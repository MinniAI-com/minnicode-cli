"""A wildcard is judged by the files it fits in a plain command only (tools/plain_wildcards.py). In
any other its name decides: `*.json` could be credentials.json, so the command is refused in every
project, with a secrets file there or not."""

import os
import subprocess

import pytest

from minni_code.tools import handed_on, one_look, shell
from tests.cases import each_case

pytestmark = pytest.mark.skipif(os.name == "nt", reason="sh's words and programs")


@pytest.fixture
def project(tmp_path, monkeypatch):
    """No secrets file in it, so nothing but its shape can get a command refused."""
    root = tmp_path / "home" / "work"
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    for file in ("package.json", "src/a.json", "conf/b.json", "notes.txt"):
        (root / file).parent.mkdir(parents=True, exist_ok=True)
        (root / file).write_text("{}\n")
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    return root


# A folder that is not spelled out: what is in it is not known here.
A_FOLDER_FROM_ELSEWHERE = [
    "cat $(git rev-parse --show-toplevel)/*.json",
    "cat $(pwd -P)/*.json",
    "cat $(dirname package.json)/*.json",
    "cat ${PWD%/}/*.json",
    "cat ${PWD:-.}/*.json",
    "cat ~+/*.json",
    "cat `echo $(pwd -P)/*.json`",
    "cat {src,conf}/*.json",
    'for d in */; do cat "$d"/*.json; done',
    "d=conf; cat $d/*.json",
    "sh -c 'cat $1/*.json' _ conf",
    "echo conf | xargs -I{} sh -c 'cat {}/*.json'",
    "find ${PWD%/} -name '*.json' -exec cat {} +",
    "grep -rh k --include='*.json' $(echo conf)",
    "cat .*/*.json",
]
# A search has rules of its own for a pattern with a folder in it.
A_FOLDER_IN_THE_PATTERN = [
    "grep -r k --include='*/*.json' .",
    "grep -r k --include='**/*.json' .",
    "grep -r k --include='./*.json' .",
    "rg k -g 'conf/*.json'",
    "find . -path './conf/*.json' -exec cat {} +",
]
IN_PIECES = [
    """find . -name "*.js""on" | xargs cat""",
    "find . -name '*.js'on -exec cat {} +",
    """git grep k -- "*.js""on" """,
    'cat "conf"/*.json',
    "x='*.json'; cat conf/$x",
    "f=$(echo c*.json); cat conf/$f",
    "for f in c*.json; do cat conf/$f; done",
    "echo c*.json | sed 's|^|conf/|' | while read f; do cat $f; done",
    "cat $(ls -d c*)/b.json",
    "cat $(basename -a nothere/*.json)",
    "cat $(realpath nothere/*.json)",
    "cat $(readlink -f c*.json)",
    "awk 'BEGIN{print ARGV[1]}' c*.json | xargs cat",
    "jq -rn '$ARGS.positional[]' --args c*.json | xargs cat",
    "find . -maxdepth 0 -exec echo 'c*.json' \\; | xargs cat",
    "ls nothere/*.json 2>&1 | cut -d: -f2 | xargs cat",
    "cat() { command cat conf/b.json; }; cat *.json",
    "./cat z*.json c*.json",
    'eval "cat conf/*.json"',
    "echo 'cat conf/*.json' | sh",
    "sh <<EOF\ncat conf/*.json\nEOF",
]
ANOTHER_FOLDER = [
    "pushd conf; cat *.json",
    "cd src && cd ../conf && cat *.json",
    "(cd src; ls); cat *.json",
    "cd $(echo conf) && cat *.json",
    "find . -name '*.json' -execdir cat {} +",
    "find -L . -name '*.json' -exec cat {} +",
    "grep -Rh k --include='*.json' .",
    "rg -L k -g '*.json'",
]
WHAT_GIT_KEEPS = [
    "git log -p -- '*.json'",
    "git show HEAD~1 -- '*.json'",
    "git diff -- '*.json'",
    "git grep k HEAD~1 -- '*.json'",
    "git grep -e k HEAD~1 -- '*.json'",
    "git grep --cached k -- '*.json'",
    "git grep --cache k -- '*.json'",
    "git status -v -- '*.json'",
    "git add -p '*.json'",
]
# A file that is not there yet, or a list of names that is read back.
MADE_FIRST = [
    "tar xf old.tar && cat *.json",
    "git checkout HEAD~1; cat *.json",
    "python3 make.py; cat *.json",
    "awk 'BEGIN{system(\"sh make.sh\")}'; cat *.json",
    "for i in 1 2; do cat *.json; python3 make.py; done",
    "find . -name '*.json' > l; xargs cat < l",
    "find . -name '*.json' | tee l; xargs cat < l",
    "find . -name '*.json' | sort -uo l; xargs cat < l",
    "find . -name '*.json' | awk '{print > \"l\"}'; xargs cat < l",
    "find . -name '*.json' | sed -n 'w l'; xargs cat < l",
    "find . -name '*.json' | sed 's,a,b,w l,'; xargs cat < l",
    "find . -name '*.json' | uniq - l; xargs cat < l",
    "find . -name '*.json' -fprint l; xargs cat < l",
]
A_PROGRAM_THAT_LOOKS_ITSELF = [
    "python3 -c \"import glob; print(glob.glob('conf/*.json'))\"",
    "npx prettier --check 'src/**/*.json'",
    "tar xOf old.tar '*.json'",
    "tar xOf old.tar c*.json",
    "ssh host cat 'conf/*.json'",
    "grep -rh k c*",  # c* is the folder conf
    "find . -name 'c*' -exec grep -rh k {} +",
    "ls -d c* | xargs grep -rh k",
]
PLAIN = [
    "ls *.json",
    "cat *.json 2>/dev/null",
    "cat $PWD/src/*.json",
    'cat "$(pwd)"/src/*.json',
    "cat ~/work/src/*.json",
    "cd conf && cat *.json | head -5",
    "(cd conf; cat *.json)",
    "sh -c 'cat conf/*.json'",
    'for f in src/*.json; do echo "$f"; cat "$f"; done',
    'a=(src/*.json); cat "${a[@]}"',
    "cat $(ls src/*.json)",
    "cat `ls src/*.json`",
    "find src conf -name '*.json' -not -path './node_modules/*' | xargs grep -l k | sort",
    "find . -name \\*.json -exec cat {} +",
    "grep -rn k --include=*.json src",
    "grep -n -C 3 k src/*.json",
    "rg -n k -g '*.json' src",
    "git ls-files 'conf/*.json' | xargs cat",
    "git grep -n k -- 'conf/*.json'",
    "npx prettier --check src/*.json",
    "ls -la *.json | awk '{print $5, $9}'",
]


def _its_name_decides(command, project):
    reason = shell.command_escape_reason(str(project), command)
    assert reason and "could stand for a secrets file" in reason, reason


def _runs(command, project):
    assert shell.command_escape_reason(str(project), command) is None


def _the_file_decides(command, where, project):
    """Each of them runs here, until there is a secrets file at `where`."""
    _runs(command, project)
    secret = project.joinpath(*where.split(" <- ")[0].split("/"))
    secret.parent.mkdir(parents=True, exist_ok=True)
    secret.write_text("CANARY\n")
    if " <- " in where:
        (project / where.split(" <- ")[1]).symlink_to(secret)
    subprocess.run(["git", "add", "-f", "."], cwd=project, check=True, capture_output=True)
    assert os.path.basename(where) in (shell.command_escape_reason(str(project), command) or "")


def test_a_folder_that_is_not_spelled_out(project):
    each_case(_its_name_decides, "command", A_FOLDER_FROM_ELSEWHERE, project=project)


def test_a_folder_in_a_searchs_pattern(project):
    each_case(_its_name_decides, "command", A_FOLDER_IN_THE_PATTERN, project=project)


def test_a_pattern_in_pieces(project):
    each_case(_its_name_decides, "command", IN_PIECES, project=project)


def test_another_folder(project):
    each_case(_its_name_decides, "command", ANOTHER_FOLDER, project=project)


def test_what_git_keeps(project):
    each_case(_its_name_decides, "command", WHAT_GIT_KEEPS, project=project)


def test_a_file_that_the_command_makes_first(project):
    each_case(_its_name_decides, "command", MADE_FIRST, project=project)


def test_a_program_that_looks_for_files_itself(project):
    each_case(_its_name_decides, "command", A_PROGRAM_THAT_LOOKS_ITSELF, project=project)


def test_a_plain_command_runs(project):
    each_case(_runs, "command", PLAIN, project=project)


HERE = "conf/credentials.json"
OVERLOOKED = [
    ("find . -name '*.json' -exec cat {} +", "node_modules/m/credentials.json"),
    ("grep -rh k --include='*.json' .", "node_modules/m/credentials.json"),
    # Behind a link with an ordinary name.
    ("find . -name '*.json' -exec cat {} +", "../credentials.json <- src/link.json"),
    ("git grep k -- 'conf/*'", HERE),
    ("git ls-files 'conf/*' | xargs cat", HERE),
    ("rg k -g 'conf/*'", HERE),
    ("rg k --iglob '*.JSON'", HERE),
]


def test_a_secrets_file_in_an_unlikely_place_is_found(project):
    each_case(_the_file_decides, "command, where", OVERLOOKED, project=project)


def _a_limit_runs_out(command, module, limit, project, monkeypatch):
    """A limit never says yes: when it runs out nobody knows what is there, so the name decides.
    It is set to nothing here, so that no test needs thousands of files or a slow computer."""
    for n in range(3):
        (project / "conf" / f"d{n}").mkdir()
    _runs(command, project)
    with monkeypatch.context() as patch:
        _set(patch, module, limit, 0)
        _its_name_decides(command, project)


def _set(patch, module, limit, value):
    if module is one_look and not value:  # no time at all, not even for the first folder
        value = -1
        patch.setattr(one_look, "_LEAST", value)
    patch.setattr(module, limit, value)


def test_a_limit_that_runs_out_refuses(project, monkeypatch):
    find = "find . -name '*.json' -exec cat {} +"
    limits = [
        ("cat conf/*.json", shell, "_WILD_FILES"),
        ("cat conf/*.json", one_look, "SECONDS"),
        ("cd conf && cat *.json", shell, "_WILD_FILES"),
        ("for f in conf/*.json; do cat $f; done", one_look, "SECONDS"),
        (find, handed_on, "_EVERY_FOLDER"),
        (find, one_look, "SECONDS"),
        (find, handed_on, "_DEEP"),
        ("grep -rh k --include='*.json' .", handed_on, "_EVERY_FOLDER"),
        ("find con?/d* -name '*.json' -exec cat {} +", handed_on, "_MAX_PLACES"),
    ]
    each_case(
        _a_limit_runs_out,
        "command, module, limit",
        limits,
        project=project,
        monkeypatch=monkeypatch,
    )


SECRETS = [
    ("cat conf/*.json", shell, "_WILD_FILES"),
    ("cat conf/*.json", one_look, "SECONDS"),
    ("cat `ls conf/*.json`", shell, "_ENV_FILES"),
    ("cat `ls conf/*.json`", one_look, "SECONDS"),
    ("find . -name '*.json' -exec cat {} +", handed_on, "_MAX_FILES"),
    ("git ls-files 'conf/*.json' | xargs cat", handed_on, "_GIT_SECONDS"),
]


def _still_refused(command, module, limit, project, monkeypatch):
    (project / "conf" / "credentials.json").write_text("CANARY\n")
    subprocess.run(["git", "add", "."], cwd=project, check=True, capture_output=True)
    for value in (getattr(module, limit), 0):
        with monkeypatch.context() as patch:
            _set(patch, module, limit, value)
            assert shell.command_escape_reason(str(project), command)


def test_a_secrets_file_past_a_limit_is_not_let_through(project, monkeypatch):
    each_case(
        _still_refused,
        "command, module, limit",
        SECRETS,
        project=project,
        monkeypatch=monkeypatch,
    )


def test_a_git_that_fails_is_not_read_as_no_file(project, monkeypatch):
    (project / "conf" / "credentials.json").write_text("CANARY\n")
    done = subprocess.CompletedProcess([], 128, b"", b"fatal")
    monkeypatch.setattr("minni_code.tools.git.run_bytes", lambda *a, **k: done)
    assert shell.command_escape_reason(str(project), "git ls-files '*.json' | xargs cat")


def test_an_ignored_secrets_file_that_an_rg_would_still_read(project, monkeypatch):
    (project / "credentials.json").write_text("CANARY\n")
    (project / ".gitignore").write_text("credentials.json\n")
    command = "rg k -g '*.json'"
    _runs(command, project)
    monkeypatch.setenv("RIPGREP_CONFIG_PATH", "somewhere")
    assert "credentials.json" in shell.command_escape_reason(str(project), command)
    monkeypatch.delenv("RIPGREP_CONFIG_PATH")
    (project / ".rgignore").write_text("!credentials.json\n")
    assert "credentials.json" in shell.command_escape_reason(str(project), command)


def test_a_secrets_py_does_not_stop_a_search_of_the_python_files(tmp_path):
    """`secrets.*` is a secrets file, a secrets.py is a module. A project with one, as MinniCode
    is, could not run the commonest grep there is."""
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "secrets.py").write_text("k = 1\n", encoding="utf-8")
    for command in (
        "grep -rn k . --include='*.py'",
        "grep -rn k --include='*.py' pkg",
        "rg k -g '*.py'",
        "find . -name '*.py' -exec grep -n k {} +",
    ):
        assert shell.command_escape_reason(str(tmp_path), command) is None, command
    (tmp_path / "pkg" / "secrets.yml").write_text("k: 1\n", encoding="utf-8")
    for command in ("grep -rn k . --include='*.yml'", "find . -name '*.y*' | xargs cat"):
        assert "secrets.yml" in (shell.command_escape_reason(str(tmp_path), command) or ""), command


def test_an_include_that_can_fit_a_folder_is_not_judged_by_names(project):
    """macOS's grep reads conf/credentials.json for these, whose name fits none of them."""
    for pattern in ("*conf*", "c*.json", "*/conf/*.json"):
        _its_name_decides(f"grep -rh k . --include='{pattern}'", project)
    _runs("grep -rh k . --include='*.json'", project)


def test_a_link_among_the_files_leaves_the_wildcard_to_its_name(project):
    """`cat src/p*` printed a key through src/plain, a link to a copy of it under a name that says
    nothing. A wildcard that could be a secrets file's name ran in no project before, so with a
    link among its files it does not run now either."""
    root = str(project)
    (project / "keep").mkdir()
    (project / "keep" / "x").write_text("k", encoding="utf-8")
    (project / "links").mkdir()
    (project / "links" / "own.json").write_text("{}", encoding="utf-8")
    ran = ("cat links/p*", "cat links/*.json", "grep -h k links/*.json")
    found = ("find links -name '*.json' | xargs cat", "git ls-files 'links/*.json' | xargs cat")
    for command in ran + found:
        _runs(command, project)
    for name in ("plain", "other.json"):
        (project / "links" / name).symlink_to("../keep/x")
    for command in ran + found[:1]:
        assert "could stand for a secrets file" in shell.command_escape_reason(root, command)
    # A recursive grep opens no link, and `*.md` never could be a secrets file.
    _runs("grep -rh k links --include='*.json'", project)
    (project / "links" / "a.md").symlink_to("../keep/x")
    _runs("cat links/*.md", project)
    for name in ("plain", "other.json"):
        (project / "links" / name).unlink()
        os.link(project / "keep" / "x", project / "links" / name)
    for command in (*ran, found[0], "grep -rh k links --include='*.json'"):
        assert "could stand for a secrets file" in shell.command_escape_reason(root, command)


def test_a_git_grep_below_a_folder_leaves_the_wildcard_to_its_name(project):
    """`git grep k -- c*` reads all below conf, a tracked .env too, and so does git's own `'c*'`."""
    root = str(project)
    (project / "conf").mkdir(exist_ok=True)
    (project / "conf" / "app.json").write_text("{}", encoding="utf-8")
    for command in ("git grep k -- c*", "git grep k -- 'c*'", "git grep k -- '*nf*'"):
        assert "could stand for a secrets file" in shell.command_escape_reason(root, command)
    for command in ("git grep k -- conf/*.json", "git grep k -- '*.json'"):
        _runs(command, project)
    # A folder by such a name.
    (project / "conf" / "x.json").mkdir()
    (project / "conf" / "x.json" / ".env").write_text("k", encoding="utf-8")
    for command in ("git grep k -- conf/*.json", "git grep k -- '*.json'"):
        assert shell.command_escape_reason(root, command), command
