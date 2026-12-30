"""Where a redirect goes is no word of the program's. `grep -rn x 2>/dev/null` names no folder, so
it searches the one it stands in: counted as a folder, the /dev/null hid that, and an ignored .env
was printed. The guard's answer is the same with a redirect as without, wherever it stands."""

import os

import pytest

from minni_code import safety
from minni_code.custom import checks
from minni_code.safety import child_rules
from minni_code.tools import shell
from minni_code.tools.fs import ToolError

NOWHERE = "nul" if os.name == "nt" else "/dev/null"
REDIRECTS = [
    f"2>{NOWHERE}",
    f"2> {NOWHERE}",
    f"< {NOWHERE}",
    f">{NOWHERE} 2>&1",
    "2>&1",
    "1>&2",
    "2>there.txt",
    "2>>there.txt",
    "2> new.txt",
    '2>"a b.txt"',
    "<there.txt",
    "2>src",
    "<<< src",
    # Both words of it: bash reads one redirect, dash an `&` and then a second command.
    f"&>{NOWHERE}",
    "&> there.txt",
    "&>>there.txt",
]
REFUSED = [
    "grep -rn KEY",
    "grep -r KEY .",
    "rg -uuu KEY",
    "git grep --no-index KEY",
    "cp -r ~ copy",
    "tar czf all.tgz ~",
    "cat .env",
    "sudo ls",
    "rm -r .minnicode/runs",
]
FREE = [
    "grep -rn KEY src",
    "grep -n KEY there.txt",
    "rg KEY src",
    "cp -r src copy",
    "tar czf src.tgz src",
    "ls src",
    "cat there.txt",
    "npm test",
]


@pytest.fixture
def project(tmp_path):
    root = tmp_path / "project"
    (root / "src").mkdir(parents=True)
    (root / ".minnicode" / "runs").mkdir(parents=True)
    (root / ".env").write_text("KEY=1\n", encoding="utf-8")
    for name in ("there.txt", "src/a.py"):
        (root / name).write_text("KEY\n", encoding="utf-8")
    return str(root)


def _refused(root, command):
    try:
        shell.check_command(root, command)
    except ToolError:
        return True
    return False


def _everywhere(command, redirect):
    program, _, rest = command.partition(" ")
    yield f"{command} {redirect}"
    yield f"{redirect} {command}"
    yield f"{program} {redirect} {rest}"
    yield f"{command} {redirect} | head -5"
    yield f"{command} {redirect} || true"


def test_a_redirect_does_not_change_the_answer(project):
    wrong = [
        form
        for commands, wanted in ((REFUSED, True), (FREE, False))
        for command in commands
        for form in (command, *(f for r in REDIRECTS for f in _everywhere(command, r)))
        if _refused(project, form) is not wanted
    ]
    assert wrong == []


# A command that a rule about its words stops, and that rule.
RULES = {
    "gh pr merge 5": lambda c: safety.auto_mode_asks(".", "run_shell", {"command": c}),
    "gh api repos/a/b/pulls/3/merge": lambda c: safety.auto_mode_asks(
        ".", "run_shell", {"command": c}
    ),
    "git merge x": lambda c: safety.auto_mode_asks(".", "run_shell", {"command": c}),
    "git pull": lambda c: safety.auto_mode_asks(".", "run_shell", {"command": c}),
    "git push --force": lambda c: safety.auto_mode_asks(".", "run_shell", {"command": c}, True),
    "rm -rf src": lambda c: safety.auto_mode_asks(".", "run_shell", {"command": c}, True),
    "git push": lambda c: child_rules.refused("run_shell", {"command": c}),
    "git config a b": lambda c: child_rules.refused("run_shell", {"command": c}),
    "npm publish": lambda c: child_rules.refused("run_shell", {"command": c}),
    "pip install x": child_rules._shell_asks,
}


def test_a_rule_about_the_words_of_a_command_reads_past_a_redirect():
    passed = []
    for command, asks in RULES.items():
        words = command.split(" ")
        for redirect in REDIRECTS:
            for n in range(1, len(words) + 1):
                form = " ".join([*words[:n], redirect, *words[n:]])
                passed += [] if asks(form) else [form]
    assert passed == []


def test_a_rule_of_the_persons_own_reads_past_a_redirect(monkeypatch):
    own = checks.Rule("forbid_command", "git push", "no-push", "never push")
    monkeypatch.setattr(checks, "rules", lambda cfg: [own])
    for command in ("git push", "git 2>&1 push", "git &>/dev/null push origin x"):
        assert checks.before_tool(None, "run_shell", {"command": command}), command
    assert not checks.before_tool(None, "run_shell", {"command": "git log 2>&1 | grep push"})


def test_only_a_redirect_in_the_middle_makes_a_second_text():
    same = [
        "npm test",
        "npm test 2>&1 | tail -5",
        "npm test &> log.txt; tail log.txt",
        "npm run dev &>server.log &",
        "command -v node &>/dev/null && node -v",
        "echo 'a &> b c' \"d > e f\"",
        "cat <<E > a.txt\nx\nE",
        "sort < a.txt > b.txt",
    ]
    assert [c for c in same if shell.without_redirects(c) != c] == []
    assert shell.without_redirects("rm &>/dev/null -r x") == "rm -r x"
    assert shell.without_redirects("rm 2>&1 -r 'a >  b'") == "rm -r 'a >  b'"


def test_the_words_of_a_command_without_its_redirects():
    rows = {
        "2>/dev/null grep -rn x": [["grep", "-rn", "x"]],
        "grep '>' a > b; cat b": [["grep", ">", "a"], ["cat", "b"]],
        "a &>x b | c 2>&1": [["a", "b"], ["c"]],
        "a2>x": [["a2"]],
        "bash <<< 'grep -r x ~'": [["bash", "grep -r x ~"]],
        "cat <<< 'grep -r x ~'": [["cat"]],
        "cat <(grep -r x .)": [["cat"], ["grep", "-r", "x", "."]],
        'a > "b c"d e': [["a", "e"]],
    }
    assert {text: shell._commands(text) for text in rows} == rows


def test_every_redirect_into_a_file_writes(project):
    record = ".minnicode/runs/r.json"
    for to in (">", ">>", ">|", ">&", "&>", "2>"):
        assert not shell.only_reads(f"cat there.txt {to}{record}"), to
        assert _refused(project, f"echo x {to}{record}"), to
    for harmless in ("2>&1", ">&2", f">{NOWHERE}", f"&>{NOWHERE}", f"2>{NOWHERE}"):
        assert shell.only_reads(f"cat there.txt {harmless}"), harmless
