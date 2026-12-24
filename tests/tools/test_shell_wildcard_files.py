"""A wildcard is judged by the real files behind it, and a git search outside its index like a
recursive grep."""

import os

import pytest

from minni_code.tools import shell
from tests.cases import each_case


@pytest.fixture
def project(tmp_path, monkeypatch):
    home = tmp_path / "home"
    root = home / "work" / "demo"
    (root / "src").mkdir(parents=True)
    (home / ".ssh").mkdir()
    (home / ".ssh" / "id_rsa").write_text("FAKE\n")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    (root / "src" / "a.py").write_text("x = 1\n")
    (root / "readme.md").write_text("hi\n")
    (root / "server.key").write_text("FAKE\n")
    (root / ".env").write_text("A=FAKE\n")
    try:
        os.symlink(home / ".ssh" / "id_rsa", root / "notes.txt")
        os.symlink(home / ".ssh", root / "src" / "docs")
    except OSError:
        pytest.skip("links need a right this account does not have")
    return str(root)


REFUSED = [
    "cat *.txt",
    "head ./*.t?t",
    "cat notes.[st]xt",
    "cat *",
    "cat server.*",
    "cd src && cat ../n*.txt",
    "ls *.txt | xargs cat",
    "sh -c 'cat *.txt'",
    "cat src/d*/i*",
    "grep -R x src/*",
    "for f in *; do cat $f; done",
    "git grep --no-index FAKE",
    "git grep FAKE --no-index",
    "git -C . grep --untracked --no-exclude-standard FAKE",
    "git diff --no-index src .",
]
RUNS = [
    "cat *.md",
    "cat src/*.py",
    "ls *",
    "ls -la * && echo done",
    "git add *.md",
    "git grep FAKE",
    "git grep -n 'x.*1' src",
    "git diff",
    "find . -name '*.py'",
    "grep -n 'h.*i' readme.md",
    "grep -rn x src/*.py",
    "python -m pytest -k 'a*'",
    "git grep -l --no-index FAKE",
]


def _refused(command, project):
    assert shell.command_escape_reason(project, command)


def _runs(command, project):
    assert shell.command_escape_reason(project, command) is None


def test_a_wildcard_for_a_closed_file_is_refused(project):
    each_case(_refused, "command", REFUSED, project=project)


def test_everyday_wildcards_still_run(project):
    each_case(_runs, "command", RUNS, project=project)
