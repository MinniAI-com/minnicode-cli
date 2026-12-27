"""The pattern of a search is not a path (tools/search_patterns.py)."""

import os
import subprocess

import pytest

from minni_code.tools import search_patterns, shell
from tests.cases import each_case

pytestmark = pytest.mark.skipif(os.name == "nt", reason="cmd reads quotes another way")


@pytest.fixture
def project(tmp_path, monkeypatch):
    for name in ("GREP_OPTIONS", "RIPGREP_CONFIG_PATH", "POSIXLY_CORRECT"):
        monkeypatch.delenv(name, raising=False)
    for name in ("src/app.ts", "src/b.ts", "conf/.env", "notes.txt", "a.json"):
        (tmp_path / name).parent.mkdir(exist_ok=True)
        (tmp_path / name).write_text("/* k */\n")
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    monkeypatch.chdir(tmp_path)
    return tmp_path


FOR_A_COMMENT = r"""
grep -rn '/\*\*' src
grep -rn "/\*\*" src
grep -rn "/**" src
grep -n '/*' src/app.ts
grep -rn '/* eslint' src
grep -rn --include=*.ts '/\*' src
grep -n '/\*' src/*.ts
grep -n '/\*' *.json
grep -e '/*' -e '*/' -r src
grep -rn -- '/*' src
grep -rnP '/\*' src
grep -rn --context=3 '/*' src
grep -rn -A 3 '/\*\*' src | head -20
grep -rn '/\*' src | grep -v '\*/' | sort | uniq -c
grep -q '/*' src/app.ts 2>/dev/null && echo yes
cd src && grep -n '/\*' app.ts
rg '/\*' src
rg -n '/\*' -g '*.ts' src
rg -e '/\*' -e '//' src
git log --grep '/\*'
git log --oneline --grep='/api/*'
git log -S '/*' -p -- src/app.ts
git --no-pager log -G'/\*' -n 5
git grep -n '/\*' -- src
grep -rn '/etc/hosts' src
""".strip().split("\n")

# Here the word opens a file, or may, or its text can be a file's name for what comes next.
MAY_BE_A_FILE = r"""
grep k '/etc/passwd'
grep -e k '/etc/passwd'
grep -nek '/etc/passwd'
grep '/etc/passwd' -e k
grep k -- '/etc/passwd'
grep -f notes.txt '/etc/passwd'
grep --context k '/etc/passwd'
grep -C k '/etc/passwd'
grep --colour k '/etc/passwd'
grep --rege k '/etc/passwd'
grep --unknown '/etc/passwd'
grep $X '/etc/passwd'
grep "$X" '/etc/passwd'
grep {-e,k} '/etc/passwd'
grep -e * '/etc/passwd'
zgrep '/etc/passwd' notes.txt
rg --files '/etc'
rg --pre cat k '/etc/passwd'
rg --type-list '/etc/passwd'
git grep k '/etc/passwd'
git grep -Ocat '/etc/passwd'
git log -- --grep '/etc/passwd'
git log --author --grep '/etc/passwd'
git show --grep '/etc/passwd'
GREP_OPTIONS='-e k' grep '/etc/passwd'
export RIPGREP_CONFIG_PATH=c; rg '/etc/passwd'
grep() { cat "$@"; }; grep '/etc/passwd'
PATH=.:$PATH grep '/etc/passwd' notes.txt
grep -o '/etc/passwd' notes.txt | xargs cat
grep -o '/etc/passwd' notes.txt | sort --files0-from=-
grep -o '/etc/passwd' notes.txt | sort -o l; xargs -a l cat
grep -o '/etc/passwd' notes.txt | uniq - l; xargs -a l cat
grep -o '/etc/passwd' notes.txt > l; xargs cat < l
cat $(grep -o '/etc/passwd' notes.txt)
cat "$(grep -o '/etc/passwd' notes.txt)"
(grep -o '/etc/passwd' notes.txt) | xargs cat
grep -c k notes.txt -e '/etc/passwd'; cat $_
""".strip().split("\n")

THE_FILE_DECIDES = r"""
grep -h '/*' conf/.env
grep -r '/*' conf
grep -r '/*' .
rg --hidden '/*' conf
git grep --no-index '/*' conf/.env
git log -p --grep '/*' -- conf/.env
grep -rn '/*' src | cat - conf/.env
grep -rn '/*' src && cat conf/.env
""".strip().split("\n")


def _runs(command, project):
    assert shell.command_escape_reason(str(project), command) is None, command


def _is_refused(command, project):
    assert shell.command_escape_reason(str(project), command), command


def test_a_search_for_a_comment_runs(project):
    each_case(_runs, "command", FOR_A_COMMENT, project=project)


def _is_left_in(command, project):
    left = search_patterns.taken_out(command, str(project))
    assert left.count("/etc") == command.count("/etc"), left
    _is_refused(command, project)


def test_a_word_that_may_be_a_file_is_judged_as_one(project):
    each_case(_is_left_in, "command", MAY_BE_A_FILE, project=project)


def test_the_files_of_the_search_are_judged_as_before(project):
    each_case(_is_refused, "command", THE_FILE_DECIDES, project=project)


def test_a_file_whose_name_is_an_option_keeps_the_pattern_in(project):
    _runs("grep -n '/*' *.json", project)
    (project / "-ek.json").write_text("x\n")
    _is_refused("grep -n '/*' *.json", project)


def test_what_the_environment_gives_a_search_keeps_the_pattern_in(project, monkeypatch):
    monkeypatch.setenv("GREP_OPTIONS", "-e k")
    _is_refused("grep '/etc/passwd' notes.txt", project)


def test_only_the_pattern_is_taken_out(project):
    told = {
        "grep -rne'/x' src": "grep -rnea-pattern src",
        "rg --regexp='/x' src": "rg --regexp=a-pattern src",
        "git log -S '/x' /y": "git log -S a-pattern /y",
        "grep '' src": "grep '' src",
        "ls /x": "ls /x",
    }
    assert {c: search_patterns.taken_out(c, str(project)) for c in told} == told
