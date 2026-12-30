"""The commands inside a command (tools/inner_commands.py): what a `$(...)`, backticks, a trap or an
`echo ... | sh` runs is judged as a command of its own. "echo `cat .env`" printed the file."""

import os
import shutil
import subprocess

import pytest

from minni_code.safety import admin
from minni_code.tools import inner_commands, shell

pytestmark = pytest.mark.skipif(os.name == "nt", reason="sh's quotes; Windows is below")

SEARCH = "grep -r KEY ."
PRINTS = [
    "echo `cat .env`",
    'echo "x`cat .env`y"',
    "X=`cat .env`; echo $X",
    "cat <<E\n`cat .env`\nE",
    'echo "${X:-`cat .env`}"',
    "perl -e 'print `cat .env`'",
    f'echo "$({SEARCH})"',
    f'echo "${{X:-$({SEARCH})}}"',
    f"trap '{SEARCH}' EXIT",
    f"env -S '{SEARCH}'",
    f"function f {{ {SEARCH}; }}; f",
    f"echo '{SEARCH}' | sh",
    f"echo '{SEARCH}' | tee /dev/null | bash -s",
    f"echo '{SEARCH}' | nice sh",
    f"sh <(echo '{SEARCH}')",
    f". /dev/stdin <<< '{SEARCH}'",
    f"make -f - <<< 'all: ; @{SEARCH}'",
    f"make -f - <<E\nall:\n\t-@{SEARCH}\nE",
    f"echo 'all: ; {SEARCH}' | make -f -",
    f"ed -s there <<< '!{SEARCH}'",
    "echo '-r KEY .' | xargs grep",
    f"echo '{SEARCH}' | xargs -I{{}} sh -c '{{}}'",
]
MACHINE = [
    "env sudo ls",
    "nice -n 5 sudo ls",
    "if sudo ls; then :; fi",
    "{ sudo ls; }",
    "for i in 1; do sudo ls; done",
    "echo $(sudo ls)",
    'bash -c "sudo ls"',
    "echo 'sudo ls' | sh",
    "find . -exec sudo ls {} +",
    "xargs sudo ls",
    "make -f - <<E\nx:\n\tshutdown now\nE",
    "echo '!shutdown now' | ed",
    "command -v ls; sudo ls",
    "command -p sudo ls",
    "command sudo -v",
    "sh -c 'open there'",
]
FREE = [
    'cd "$(git rev-parse --show-toplevel)" && ls',
    "echo `date`",
    'echo "a `pwd` b"',
    "sh -c \"grep -rn KEY plain --include='*.py'\"",
    "bash -c 'npm test 2>&1 | tail -5'",
    "trap 'rm -f tmp.txt' EXIT; echo x > tmp.txt",
    "make -f - <<< 'all: ; @echo hi'",
    "echo 'print(1)' | python3",
    "printf 'a\\nb\\n' | xargs -n1 echo",
    "find plain -name '*.py' -exec wc -l {} +",
    # text, not a command
    "echo '- run `sudo ls` first' >> notes.md",
    "cat > notes.md <<'E'\nRun `sudo ls` and then `cat .env`\nE",
    "git commit -m 'Read `.env` at the start'",
    "node -e 'console.log(`a ${1 + 1} b`)'",
    'case "$1" in\n  format) echo f;;\n  mount) echo m;;\nesac',
    "npm run format",
    # a part that nobody can tell before it runs
    'bash -c "ls src/$X"',
    'sh -c "node scripts/$1.js"',
    'bash -c "npm run build --prefix packages/$PKG"',
    'for p in a b; do sh -c "ls packages/$p"; done',
    'eval "cat src/$X"',
    'eval "$(ssh-agent -s)"',
    'bash -c "$CMD"',
    'bash -lc "cd packages/$PKG && npm test"',
    'bash -c "cd $DIR && ls"',
    'bash -c "echo hi > dist/$X.txt"',
    'zsh -c "tail -n 5 logs/$(date +%F).log"',
    'trap "rm -f dist/$X" EXIT',
    'echo "cp a.txt $X" | sh',
    # these ask whether a program is there
    "command -v open",
    "command -v security",
    "command -V open",
    "command -pv open",
    "if command -v security; then echo yes; fi",
    "if command -v open >/dev/null 2>&1; then echo yes; fi",
    "! command -v security",
    "for t in open security; do command -v $t; done",
    "if type open; then echo yes; fi",
    "if which open >/dev/null; then echo yes; fi",
    "hash open",
]


@pytest.fixture
def project(tmp_path):
    root = tmp_path / "project"
    (root / "plain").mkdir(parents=True)
    for name in ("there", "plain/b.py"):
        (root / name).write_text("KEY\n", encoding="utf-8")
    (root / ".env").write_text("KEY=hidden\n", encoding="utf-8")
    return str(root)


def test_a_command_in_a_command_is_judged_as_one(project):
    ran = [c for c in PRINTS + MACHINE if not shell.command_escape_reason(project, c)]
    assert ran == []
    for command in MACHINE[:-1]:
        assert "changes the machine" in shell.command_escape_reason(project, command), command


def test_ordinary_commands_in_commands_run(project):
    assert [(c, w) for c in FREE if (w := shell.command_escape_reason(project, c))] == []


def test_admin_mode_lets_the_machine_commands_through_there_too(project, monkeypatch):
    monkeypatch.setattr(admin, "on", lambda: True)
    assert not shell.command_escape_reason(project, "env sudo ls")


@pytest.mark.skipif(not shutil.which("bash"), reason="runs the commands in bash")
def test_the_refused_ones_would_print_it(project):
    """The table is no invention: run anyway, in a throwaway folder, most of them print the file."""

    def shows(command):
        done = subprocess.run(
            ["bash", "-c", command],
            cwd=project,
            capture_output=True,
            stdin=subprocess.DEVNULL,
            timeout=20,
        )
        return b"hidden" in done.stdout + done.stderr

    assert sum(map(shows, PRINTS)) >= len(PRINTS) - 4


def test_a_command_too_deep_to_follow_is_refused(project):
    assert not shell.command_escape_reason(project, "echo $(" * 6 + "ls" + ")" * 6)
    command = "echo $(" * 10 + "ls" + ")" * 10
    assert "cannot follow" in shell.command_escape_reason(project, command)


def test_what_a_program_is_given_to_run():
    def texts(command):
        return [text for text, _cwds in inner_commands.read(command, os.getcwd())[0]]

    assert texts("echo 'a b' | xargs -n1 grep k") == ["grep k a b"]
    assert texts("echo a | xargs -I% cp % x/%") == ["cp a x/a"]
    assert texts("make -f - <<< 'all: ; @echo $$HOME'") == ["all: ;echo $HOME"]
    assert texts("sqlite3 my.db '.shell ls'") == ["ls"]
    assert texts("sqlite3 my.db 'select 1'") == []
    assert texts("cat <<'E'\n$(ls)\nE") == []


def test_certutil_only_prints_a_hash(project):
    for command, runs in {
        "certutil -hashfile dist/app.exe SHA256": True,
        "env certutil -hashfile dist/app.exe": True,
        "certutil -hashfile a -urlcache": False,
        "certutil -urlcache -f http://x a.exe": False,
        "certutil -hashfile a SHA256 & certutil -decode a b": False,
        "env certutil -decode a b": False,
    }.items():
        assert (shell.command_escape_reason(project, command) is None) is runs, command


def test_a_part_nobody_can_tell_does_not_hide_the_rest(project):
    for command in (
        'bash -c "ls $X; sudo ls"',
        'bash -c "cd $X && cat .env"',
        'eval "grep -r KEY . $X"',
        'bash -c "cat $X/.env"',
    ):
        assert shell.command_escape_reason(project, command), command


def test_a_check_that_fails_refuses_in_plain_words(project, monkeypatch):
    """`bash -c "ls src/$X"` ended in "lstat: embedded null character in path"."""

    faults = [AttributeError("x"), ValueError("lstat: embedded null character in path")]

    def fails(*_a, **_k):
        raise faults[0]

    monkeypatch.setattr(shell, "_judged_reason", fails)
    while len(faults) > 1:
        assert shell.command_escape_reason(project, "ls src") == shell.NOT_READ
        faults.pop(0)
    with pytest.raises(shell.ToolError, match="Refused: MinniCode could not work out") as raised:
        shell.check_command(project, "ls src")
    assert "null" not in str(raised.value) and "system folders" not in str(raised.value)
