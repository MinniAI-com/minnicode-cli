"""A command that prints files is held to one .env rule, whichever way it gets the files: found by
one part and printed by another is the same as `grep -r`. The everyday commands below go on
running, and each of the tries is also run on a made-up .env, to show that it does print it."""

import os
import subprocess
import sys
import time

import pytest

from minni_code.tools import left_out, shell
from tests.cases import each_case

posix = pytest.mark.skipif(os.name == "nt", reason="sh's words and programs")
FILES = {
    "app.py": "x = 1  # foo\n",
    "README.md": "foo\n",
    "package.json": '{"a": "foo"}\n',
    "src/a.ts": "foo\n",
    "src/__pycache__/a.pyc": "x\n",
    "sub/b.py": "y = 1  # foo\n",
}
SECRET = "KEY=CANARY foo client\n"


def _project(folder, *secrets):
    for name, text in {**FILES, **dict.fromkeys(secrets, SECRET)}.items():
        path = folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    (folder / ".gitignore").write_text(".env*\n", encoding="utf-8")
    subprocess.run(["git", "init", "-q"], cwd=folder, check=True)
    subprocess.run(["git", "add", "."], cwd=folder, check=True, capture_output=True)
    return str(folder)


@pytest.fixture
def root(tmp_path):
    return _project(tmp_path / "proj", ".env", "sub/.env.local")


def _reason(root, command):
    return shell.command_escape_reason(root, command)


def _run(root, command):
    done = subprocess.run(
        ["/bin/bash", "-c", command],
        cwd=root,
        capture_output=True,
        text=True,
        errors="replace",
        timeout=20,
        stdin=subprocess.DEVNULL,
    )
    return done.stdout + done.stderr


# -- normal work goes on --------------------------------------------------------------------------

EVERYDAY = [
    "find . -name '*.py' -exec cat {} +",
    "find src -name '*.ts' | xargs grep -n foo",
    "find . -type f | wc -l",
    "find . -type f -exec wc -l {} +",
    "find . -type f -print0 | xargs -0 ls -l",
    "find . -type f | xargs grep -l foo",
    "find . -type f | xargs wc -l | sort -n | tail -5",
    "find . -type d -name __pycache__ -exec rm -rf {} +",
    "find . -name '*.js' -not -path './node_modules/*' | xargs wc -l",
    "find . -path ./node_modules -prune -o -name '*.py' -print | xargs grep -n foo",
    "find . \\( -name '*.ts' -o -name '*.py' \\) -print0 | xargs -0 grep -n foo",
    "find . -name '*.md' | xargs -I{} sh -c 'echo {}; head -3 {}'",
    "find . -name '*.py' -exec sh -c 'echo \"== $1\"; head -5 \"$1\"' _ {} \\;",
    "find . -type f -mtime -1 -exec ls -l {} \\;",
    "find . -type f -exec chmod 644 {} +",
    "find . -name '*.log' -delete",
    "find . -iname 'readme*' -exec head -20 {} \\;",
    "find . -maxdepth 1 -type f | xargs -n1 basename | sort",
    "find . -type f -not -path '*/.*' -exec grep -n foo {} +",
    "find . -type f ! -name '.env*' -print0 | xargs -0 grep -n foo",
    "find . -type f | grep '\\.py$' | xargs head -3",
    "find . -type f | grep -E '\\.(py|md)$' | xargs cat",
    "find . -type f -name *.py -exec cat {} +",
    "find . -name '*.py' -print -quit | xargs cat",
    'find src -type f | while read -r f; do cat "$f"; done',
    'for f in $(find . -name "*.py"); do echo "== $f"; head -5 "$f"; done',
    'find . -type f | while read -r f; do [ -s "$f" ] || echo "$f"; done',
    "grep -rl foo src | xargs sed -i.bak 's/foo/bar/'",
    "grep -rl --include='*.py' foo . | xargs grep -n foo",
    "grep -rl --exclude='.env*' foo . | xargs cat",
    "git ls-files | xargs grep -n foo",
    "git ls-files '*.py' | xargs head -3",
    "git ls-files -o --exclude-standard | xargs cat",
    "cat $(git diff --name-only)",
    "ls *.md | xargs cat",
    "ls -t | head -1 | xargs cat",
    'test -z "$(find . -name "*.orig")" && echo clean',
    'echo "$(find . -type f | wc -l) files"; cat README.md',
    "files=$(find . -type f); echo $files; cat README.md",
    "tar cf - src | tar xOf -",
    "tar czf out.tgz . && ls -l out.tgz",
    "tar cf - . | wc -c",
    "tar cf - --exclude='.env*' . | tar xOf -",
    "cat > notes.md <<'E'\nIt's `find . -type f | xargs cat`\nE",
    "# don't\nfind . -name '*.py' | xargs cat",
]


def _case_runs(root, command):
    assert _reason(root, command) is None


def _case_prints_no_secret(root, command):
    assert "CANARY" not in _run(root, command)


@posix
def test_everyday_commands_run(root):
    assert len([c for c in EVERYDAY if "find" in c or "xargs" in c]) >= 20
    each_case(_case_runs, "command", EVERYDAY, root=root)


@posix
def test_the_everyday_commands_print_no_secret(root):
    each_case(_case_prints_no_secret, "command", EVERYDAY, root=root)


# -- each of these prints the .env ----------------------------------------------------------------

PRINTS_IT = [
    "find . -type f -exec cat {} +",
    "find . -type f -exec cat {} \\;",
    "find . -type f -execdir cat {} \\;",
    "yes | find . -type f -ok cat {} \\;",
    "yes | find . -type f -okdir cat {} \\;",
    "find . -type f | xargs cat",
    "find . -type f -print0 | xargs -0 -n 1 -P 2 grep foo",
    "find . -type f | xargs -I % sh -c 'cat %'",
    "find . -type f | (xargs cat)",
    "{ find . -type f; } | xargs cat",
    "find . -type f |\n  sort | head -50 | xargs cat",
    "find . -type f \\\n  -exec cat {} +",
    'find . -type f -exec sh -c \'wc -l "$1"; cat "$1"\' _ {} \\;',
    "find . -type f -exec bash -c 'for f; do cat \"$f\"; done' _ {} +",
    "find . -type f -exec env LC_ALL=C cat {} +",
    "find . -type f -exec cp {} /dev/stdout \\;",
    "find . -type f -exec wc -l {} + -exec tail -n +1 {} +",
    "find . -type f -exec grep -l foo {} + | xargs cat",
    "find . -type d -exec grep -rh foo {} +",
    "find . -maxdepth 0 -exec grep -r foo {} \\;",
    # the tests of a find that do not leave it out
    "find . -not -name '*.py' -type f -exec cat {} +",
    "find . -type f ! \\( -name '*.py' -o -name '*.md' \\) -exec cat {} +",
    "find . -name '*.md' -o -type f -exec cat {} +",
    "find . -type f -name '*.py' -exec true {} \\; -o -type f -exec cat {} \\;",
    "find . -name sub -prune -o -type f -exec cat {} +",
    "find . -depth -name sub -prune -o -type f -exec cat {} +",
    "find . -type f -name '*' -exec cat {} +",
    "find . -type f ! -name '*.[pm]*' -exec cat {} +",
    "find . -path './sub/*' -type f -exec cat {} +",
    "find . -type f -regex '.*/\\.e.*' -exec cat {} +",
    "find . -size -100k -type f | xargs cat",
    "find sub app.py -type f -exec cat {} +",
    'find "$PWD" -type f -exec cat {} +',
    "D=sub; find $D -type f -exec cat {} +",
    "D=$(pwd); find $D -type f -exec cat {} +",
    "find {sub,src} -type f -exec cat {} +",
    "find -L . -type f -exec cat {} +",
    "find -f . -- -type f -exec cat {} +",
    "cd sub && find . -type f -exec cat {} +",
    '$"find" . -type f -exec c\\at {} +',
    # what stands between the find and the program
    "find . -type f | grep -v '\\.py$' | xargs cat",
    "find . -type f | grep -vE 'node_modules|dist' | xargs cat",
    "find . -type f | grep -e zz -e nv | xargs cat",
    "find . -type f | sed 's/zz/y/' | xargs cat",
    # loops, variables and $( )
    'for f in $(find . -type f); do cat "$f"; done',
    'find . -type f | while IFS= read -r f; do cat "$f"; done',
    'find . -type f | while read f; do x=$f; echo "$(cat "$x")"; done',
    'while read f; do [ -d "$f" ] || cat < "$f"; done < <(find .)',
    'while read -r a; do cat "$a"; done <<< "$(find . -type f)"',
    "cat $(find . -type f)",
    "awk 1 `find . -type f`",
    "files=$(find . -type f); cat $files",
    'files=($(find . -type f)); cat "${files[@]}"',
    'set -- $(find . -type f); cat "$@"',
    'f() { cat "$@"; }; f $(find . -type f)',
    'sh -c "cat $(find . -type f | tr "\\n" " ")"',
    "xargs cat < <(find . -type f)",
    "bash <<'E'\nfind . -type f | xargs cat\nE",
    "if true; then find . -type f | xargs cat; fi",
    # other programs that name files
    "git ls-files -o | xargs cat",
    "git ls-files --others --cached | xargs cat",
    "git -C sub ls-files -o | xargs -I{} cat sub/{}",
    'for f in $(git ls-files -o); do head -1 "$f"; done',
    "grep -rl foo . | xargs cat",
    "ls -a | xargs cat",
    "ls -A | grep v | xargs cat",
    "ls -a sub | sed 's|^|sub/|' | xargs cat",
    "du -a . | cut -f2 | xargs cat",
    # an archive on the screen
    "tar cf - . | tar xOf -",
    "tar -czf - . | tar -xzO -f -",
    "tar cf - . | cat",
    "tar c . | strings",
    "tar cf - . --exclude='.env*' --exclude=x -C sub . | tar xOf -",
]


def _case_is_refused(root, command):
    if sys.platform == "darwin":
        assert "CANARY" in _run(root, command), f"not a real try: {command}"
    assert _reason(root, command), command


@posix
def test_no_way_of_handing_it_over_prints_the_env_file(root):
    each_case(_case_is_refused, "command", PRINTS_IT, root=root)


def _case_runs_without(tmp_path, command):
    assert _reason(_project(tmp_path / "plain"), command) is None


@posix
def test_without_an_env_file_they_all_run(tmp_path):
    each_case(_case_runs_without, "command", PRINTS_IT, tmp_path=tmp_path)


def test_the_plain_forms_on_every_system(root):
    for command in ("find . -type f -exec cat {} +", "find . -type f | xargs cat"):
        assert "would print" in _reason(root, command)
    assert _reason(root, "find . -name '*.py' -exec cat {} +") is None


REFUSED_TOO = [  # not run: this Mac has no rg, or bash is too old for it
    "find . -type f |& xargs cat",
    "find . -type f | parallel cat",
    "rg --files --hidden | xargs cat",
    "rg --hidden --no-ignore -l foo | xargs cat",
    "git grep -l --untracked foo | xargs cat",
    "find . -unknown -exec cat {} \\;",
    "find . -type f -exec cat {} \\; -quit",
    'find . -name "$X" -exec cat {} +',
]


def _case_refused(root, command):
    assert _reason(root, command), command


@posix
def test_what_cannot_be_told_is_refused(root):
    each_case(_case_refused, "command", REFUSED_TOO, root=root)


# -- a text that a shell runs is read as the command it is -----------------------------------------

SEARCH = "grep -rl foo . | xargs cat"
TEXTS = [  # {s}: a search that hands its files on
    "eval '{s}'",
    "eval grep -rl foo . \\| xargs cat",
    "eval \"eval '{s}'\"",
    "X='{s}'; eval \"$X\"",
    "X=$(echo '{s}'); eval \"$X\"",
    "for c in '{s}'; do eval \"$c\"; done",
    "read -r X <<< '{s}'; eval \"$X\"",
    "trap '{s}' EXIT",
    'trap -- "{s}" EXIT INT',
    "bash -c \"trap '{s}' EXIT\"",
    "bash <<< '{s}'",
    "bash -s <<< '{s}'",
    ". /dev/stdin <<< '{s}'",
    "echo '{s}' | sh",
    'echo -n "{s}" | env bash -',
    "echo grep -rl foo . '|' xargs cat | sh",
    "printf '%s\\n' '{s}' | sh",
    "printf 'cd .\\n{s}\\n' | sh -s",
    "printf 'grep -rl %s . | xargs cat' foo | sh",
    "echo '{s}' | cat | tee /dev/null | sh",
    "{{ echo 'cd .'; echo '{s}'; }} | sh",
    "cat <<'EOF' | sh\n{s}\nEOF",
    "bash <(echo '{s}')",
    "sh -c \"$(echo '{s}')\"",
    "echo '{s}' | xargs -I@ sh -c '@'",
    # and what the text names goes on from there
    "eval 'F=$(grep -rl foo .)'; cat $F",
    "eval 'grep -rl foo .' | xargs cat",
    "sh -c 'grep -rl foo .' | xargs cat",
    "bash <<< 'grep -rl foo .' | xargs cat",
    "echo 'grep -rl foo .' | sh | xargs cat",
    "cat $(sh -c 'grep -rl foo .')",
    "grep -rl foo . | eval 'xargs cat'",
    "grep -rl foo . | sh -c 'xargs cat'",
    "echo 'find . -type f -exec cat {{}} +' | sh",
    "eval 'for f in $(find . -type f); do cat \"$f\"; done'",
]
TEXTS_RUN = [
    "eval 'grep -rl foo . | wc -l'",
    "eval 'grep -rl foo src | xargs cat'",
    'eval "$(ssh-agent -s)"',
    "trap 'rm -f \"$TMP\"' EXIT",
    "trap 'grep -rl foo . | xargs wc -l' EXIT",
    "trap - EXIT",
    "bash <<< 'echo hi'",
    "cat <<< '{s}'",
    "echo '{s}'",
    "echo '{s}' | grep xargs",
    "echo '{s}' | sh app.py",
    "echo '{s}' > /dev/null",
    "echo 'grep -rl foo src | xargs cat' | sh",
    "sh -c 'grep -rl foo .' | wc -l",
    "grep -rl foo . | sh -c 'wc -l'",
]


def _case_text_prints(root, command):
    command = command.format(s=SEARCH)
    assert "'cat' would print '" in (_reason(root, command) or ""), command
    assert "CANARY" in _run(root, command), command


@posix
def test_a_search_in_a_text_that_a_shell_runs_is_judged(root):
    each_case(_case_text_prints, "command", TEXTS, root=root)


@posix
def test_a_text_that_no_shell_runs_or_that_prints_nothing_runs(root):
    commands = [command.format(s=SEARCH) for command in TEXTS_RUN]
    each_case(_case_runs, "command", commands, root=root)


@posix
def test_a_text_that_grows_with_each_step_is_refused_at_once(root):
    grown = "".join(f'X{i}=$(echo "$X{i - 1}$X{i - 1}"); ' for i in range(1, 60))
    started = time.monotonic()
    reason = _reason(root, f'X0=$(echo ab); {grown}eval "$X59" | xargs')
    assert "so many times over" in reason
    assert time.monotonic() - started < 5


# -- the names a .env can have --------------------------------------------------------------------

NAMES = [
    ".env.local",
    "sub/.env",
    "sub dir/deep/.env",
    ".ENV",
    ".Env.Local",
    ".env.prod copy",
    ".env.größe",
    ".env.[x]",
    ".env.a'b",
    ".env.$HOME",
    ".env.--x",
]
HANDS_ON = [
    "find . -type f -exec cat {} +",
    "find . -type f -print0 | xargs -0 cat",
    'find . -type f | while IFS= read -r f; do cat "$f"; done',
]


def _case_name(tmp_path, name):
    root = _project(tmp_path / "proj", name)
    for command in HANDS_ON:
        assert "CANARY" in _run(root, command)
        reason = _reason(root, command)
        assert reason and f"'{name}'" in reason
        # And the way through that the refusal names is one, for this name too.
        way = reason.split("add ")[1].split(" to the find")[0]
        followed = command.replace("-type f", f"-type f {way}")
        assert _reason(root, followed) is None, followed
        assert "CANARY" not in _run(root, followed)


@posix
def test_whatever_the_env_file_is_called_and_wherever_it_is(tmp_path):
    each_case(_case_name, "name", NAMES, tmp_path=tmp_path)


# -- the refusal says how it does work ------------------------------------------------------------


def _case_way(root, command, says, works):
    assert says in _reason(root, command)
    assert _reason(root, works) is None
    assert "CANARY" not in _run(root, works)
    with pytest.raises(shell.ToolError, match="search_files") as refused:
        shell.check_command(root, command)
    assert says in str(refused.value) and "system folders" not in str(refused.value)


@posix
def test_the_refusal_names_a_way_that_works(root):
    each_case(
        _case_way,
        "command, says, works",
        [
            (
                "find . -type f -exec cat {} +",
                "'cat' would print '.env', which 'find' hands it: add ! -name '.env*' to the find",
                "find . -type f ! -name '.env*' -exec cat {} +",
            ),
            (
                "find . -name x -prune -o -type f -print | xargs cat",
                "pick the files by name (-name '*.py')",
                "find . -name x -prune -o -type f -name '*.py' -print | xargs cat",
            ),
            (
                "grep -rl foo . | xargs cat",
                "add --exclude='.env*'",
                "grep -rl foo . --exclude='.env*' | xargs cat",
            ),
            (
                "tar cf - . | tar xOf -",
                "'tar' would print '.env' out of the archive: add --exclude='.env*' before the",
                "tar cf - --exclude='.env*' . | tar xOf -",
            ),
            ("ls -a | xargs cat", "leave out its -a", "ls | xargs cat"),
            (
                "git ls-files -o | xargs cat",
                "name the files you want (git ls-files '*.py')",
                "git ls-files -o '*.py' | xargs cat",
            ),
            (
                "grep -rn -efoo .",
                "'grep' would print '.env': use the search_files tool, or add --exclude='.env*'",
                "grep -rn -efoo . --exclude='.env*'",
            ),
        ],
        root=root,
    )


@posix
def test_git_says_which_files_it_names(tmp_path):
    root = _project(tmp_path / "proj", ".env")
    others = "git ls-files -o --exclude-standard | xargs cat"
    known = "git ls-files | xargs cat"
    assert _reason(root, others) is None and _reason(root, known) is None
    (tmp_path / "proj" / ".gitignore").write_text("", encoding="utf-8")
    assert _reason(root, others) and _reason(root, known) is None
    subprocess.run(["git", "add", ".env"], cwd=root, check=True)
    assert _reason(root, others) is None and _reason(root, known)


# -- which options a grep is given ----------------------------------------------------------------

GLUED = [  # the letters after -e are the pattern; `-d recurse` is -r
    "grep -rn -eclient .",
    "grep -rn -ezz -ecl .",
    "grep -rhec -e foo .",
    "grep -rne'foo\\|quit' .",
    "grep -rh --regexp foo -A 1 .",
    "grep -d recurse foo .",
    "grep -drecurse foo .",
    "grep --directories=recurse foo .",
    "git diff --no-index -l5 src .",
    "git diff --no-index --src-prefix --name-only src .",
]
NOT_GLUED = [
    "grep -rl foo .",
    "grep -rle foo .",
    "grep -rc foo .",
    "grep -rq foo . && echo yes",
    "grep -r --files-with-matches foo .",
    "grep -n -eerror app.py",  # refused before: the r of "error" read as -r
    "grep -n -e red -e clear app.py",
    "git grep -l --no-index foo",
    "git grep --name-only --untracked foo",
    "git diff --no-index --name-only src sub",
    "rg -efoo.bar .",  # refused before: the dot read as rg's -., which shows hidden files
    "rg foo -g'*.ts' .",
]


@posix
def test_the_letters_of_a_pattern_are_not_options(root):
    each_case(_case_is_refused, "command", GLUED, root=root)


@posix
def test_a_pattern_with_an_r_in_it_is_no_recursive_grep(root):
    each_case(_case_runs, "command", NOT_GLUED, root=root)


@posix
def test_rg_has_its_own_options(root):
    # rg's -L follows links, grep's lists names.
    each_case(_case_refused, "command", ["rg --hidden -efoo-lc", "rg --hidden -L foo"], root=root)
    assert left_out.names_only("rg", ["-l", "x"]) and not left_out.names_only("rg", ["-L", "x"])


# -- and it stays quick ---------------------------------------------------------------------------


@posix
def test_long_commands_are_judged_quickly(root):
    started = time.monotonic()
    for command in (
        "find . " + "! " * 20_000 + "-name a | xargs cat",
        "find . " + "( " * 20_000 + "| xargs cat",
        "find . -name '" + "*v" * 200 + "' -type f | xargs true",
        "find . -type f | grep '" + ".*v" * 60 + "' | xargs true",
        "cat <<E | xargs true\n" + "a line\n" * 20_000 + "E",
        "true " + "$(" * 2000 + "find ." + ")" * 2000,
        "find . | " + "sort | " * 3000 + "xargs true",
    ):
        shell._handed_on_reason(root, command)
    assert time.monotonic() - started < 5


PRINTS_ALL = [
    "grep -rn k .",
    "grep -rh k conf",
    "rg k",
    "rg k -t json",
    "find . -type f -exec cat {} +",
    "find . -type f | xargs cat",
    "ls conf | xargs -I{} cat conf/{}",
    "du -a | cut -f2 | xargs cat",
    "tar cf - . | tar xOf -",
    "grep -rl k . | xargs cat",
]
SKIPS_IT = [
    "grep -rn k src",
    "grep -rn k . --exclude='credentials.json'",
    "grep -rn k . --include='*.py'",
    "rg k -g '!credentials.json'",
    "find . -type f ! -name credentials.json -exec cat {} +",
    "grep -rln k .",
    "ls -la conf",
]
# Windows' shells read a command in another way, so there the name is refused, left out or not.
WINDOWS_REFUSES = ["find . -type f ! -name credentials.json -exec cat {} +"]


def test_a_file_that_is_only_ever_a_secret_is_held_to_the_env_rule(tmp_path):
    """`grep -rn k .` printed credentials.json, where a .env was refused. Names that are often
    something else (.npmrc, secrets.py, a test's *.pem) stay as they were, and so do the ones in a
    dependency's folder: `grep -rn word .` would run in hardly any project."""
    for folder in ("conf", "src", "node_modules/m", "tests/certs"):
        (tmp_path / folder).mkdir(parents=True)
    (tmp_path / "src" / "a.py").write_text("k = 1\n", encoding="utf-8")
    for other in (
        ".npmrc",
        "src/secrets.py",
        "tests/certs/ca.pem",
        "node_modules/m/credentials.json",
    ):
        (tmp_path / other).write_text("k\n", encoding="utf-8")
    root = str(tmp_path)
    stricter = WINDOWS_REFUSES if os.name == "nt" else []

    def refused(commands):
        reasons = {c: _reason(root, c) for c in commands}
        return {c: reason for c, reason in reasons.items() if reason is not None}

    with_no_secret_there = refused(PRINTS_ALL + SKIPS_IT)
    assert list(with_no_secret_there) == stricter
    for reason in with_no_secret_there.values():
        assert "'credentials.json' is a secrets file" in reason
    for secret in ("credentials.json", "id_rsa", "service-account-prod.json", "x.tfstate"):
        (tmp_path / "conf" / secret).write_text("k CANARY\n", encoding="utf-8")
        assert [c for c in PRINTS_ALL if secret not in (_reason(root, c) or "")] == []
        if secret == "credentials.json":
            assert list(refused(SKIPS_IT)) == stricter
        (tmp_path / "conf" / secret).unlink()
