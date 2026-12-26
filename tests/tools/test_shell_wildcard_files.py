"""A wildcard is judged by the real files behind it, and a git search outside its index like a
recursive grep."""

import os
import subprocess

import pytest

from minni_code.tools import fs, shell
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


# -- a wildcard that fits ordinary files too: what is there decides --

posix = pytest.mark.skipif(os.name == "nt", reason="sh's words and programs")


@pytest.fixture
def three(tmp_path):
    """The same project with no secrets file, with some at the top and with some in conf/."""
    roots = {}
    for name, folder in (("none", None), ("top", "."), ("below", "conf")):
        files = {
            "package.json": '{"client": 1}\n',
            "src/data.json": '{"client": 2}\n',
            "conf/app.yml": "client: 1\n",
            "notes.txt": "client\n",
        }
        if folder:
            for secret in ("credentials.json", "secrets.yml", "secrets.txt"):
                files[f"{folder}/{secret}"] = '{"client": "CANARY"}\n'
        for file, text in files.items():
            path = tmp_path / name / file
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
        subprocess.run(["git", "init", "-q"], cwd=tmp_path / name, check=True)
        subprocess.run(["git", "add", "."], cwd=tmp_path / name, check=True, capture_output=True)
        roots[name] = str(tmp_path / name)
    return roots


LISTS = [
    "ls *.json",
    "ls -la *.json",
    "echo *.json",
    "find . -name '*.json'",
    "find . -name \\*.json",
    "find . -name '*.json' -not -path './node_modules/*' | wc -l",
    "find . -name '*client*'",
    "git ls-files '*.json'",
    "rg --files -g '*.json'",
]
# (the command, the secrets file it names: at the top, in conf/). "" runs.
OPENS = [
    ("cat *.json", "credentials.json", ""),
    ("cat *.txt", "secrets.txt", ""),
    ("cat c*.json", "credentials.json", ""),
    ("cat $PWD/*.json", "credentials.json", ""),
    ('cat "$(pwd)"/*.json', "credentials.json", "conf/credentials.json"),
    ("cat conf/*.yml", "", "conf/secrets.yml"),
    ("cd conf && cat $PWD/*.yml", "", "secrets.yml"),
    ("head -5 *.json", "credentials.json", ""),
    ("sh -c 'cat *.json'", "credentials.json", ""),
    ("find . -name '*.json' -exec cat {} +", "credentials.json", "conf/credentials.json"),
    ("find . -name '*.yml' | xargs cat", "secrets.yml", "conf/secrets.yml"),
    ("cat `ls conf/*.json`", "", "conf/credentials.json"),
    ("grep -rn client --include='*.json' .", "credentials.json", "conf/credentials.json"),
    ("git grep client -- '*.json'", "credentials.json", "conf/credentials.json"),
    ("rg client -g '*.json'", "credentials.json", "conf/credentials.json"),
    ("cd src && cat *.json", "", ""),
]
LEFT_OUT = [
    "find . -name '*.json' ! -name 'credentials.json' -exec cat {} +",
    "grep -rn client --include='*.json' --exclude='credentials.json' .",
    "rg client -g '*.json' -g '!credentials.json'",
    "cat [!c]*.json",
    "cat package.json src/data.json",
]


def _everywhere(three, command):
    for root in three.values():
        assert shell.command_escape_reason(root, command) is None, root


def _by_what_is_there(three, command, top, below):
    assert shell.command_escape_reason(three["none"], command) is None
    for where, secret in (("top", top), ("below", below)):
        reason = shell.command_escape_reason(three[where], command)
        assert f"'{secret}'" in reason if secret else reason is None, (where, reason)
    if command.startswith("rg") or "$(" in command:
        return  # no rg on every machine, and what a variable stands for is not known here
    for where in [w for w, secret in (("top", top), ("below", below)) if secret]:
        done = subprocess.run(
            ["/bin/bash", "-c", command], cwd=three[where], capture_output=True, text=True
        )
        assert "CANARY" in done.stdout, where  # it would have printed it


@posix
def test_a_list_of_names_runs_in_every_project(three):
    each_case(_everywhere, "command", LISTS, three=three)


@posix
def test_an_ordinary_wildcard_is_refused_only_beside_a_secrets_file(three):
    each_case(_by_what_is_there, "command,top,below", OPENS, three=three)


@posix
def test_leaving_the_secrets_file_out_runs(three):
    each_case(_everywhere, "command", LEFT_OUT, three=three)


def _by_its_name(three, command):
    assert "is a secrets file" in shell.command_escape_reason(three["none"], command)


def test_a_wildcard_that_spells_a_secret_is_refused_with_no_such_file_there(three):
    commands = ["cat credentials*.json", "cat .env*", "cat ?env", "cat id_*", "cat *.pem"]
    each_case(_by_its_name, "command", commands, three=three)


def test_a_null_character_is_a_plain_refusal(three):
    with pytest.raises(shell.ToolError, match="null character"):
        shell.check_command(three["none"], "cat a\0b")


def test_a_folder_with_many_files_is_looked_at_once(tmp_path, monkeypatch):
    """Where the refused folders are was worked out again for every file, and each wildcard was
    looked at twice: with 2,600 files the check took 1 to 4 seconds, and past 2 it refuses."""
    (tmp_path / "data").mkdir()
    for n in range(40):
        (tmp_path / "data" / f"f{n}.json").write_text("{}")
    asked, looked = [], []
    homes, judge = fs._minni_homes_real, fs.location_judge

    def counted():
        refused = judge()
        return lambda path: looked.append(path) or refused(path)

    monkeypatch.setattr(fs, "_minni_homes_real", lambda: asked.append(1) or homes())
    monkeypatch.setattr(shell, "location_judge", counted)
    for command in ("cat data/f*", "cat data/*.json"):
        asked.clear(), looked.clear()
        reason = shell.command_escape_reason(str(tmp_path), command)
        if os.name == "nt" and command.endswith(".json"):
            # On Windows a wildcard that could be a secrets file is refused by its name alone.
            assert "could stand for a secrets file" in reason and not looked
            continue
        assert reason is None
        assert len(looked) == 40, command
        assert len(asked) < 20, command


def test_a_wildcard_in_the_folder_part_is_judged_when_the_end_is_cut_off(tmp_path):
    """`c*.json/x` fits no file, so nothing saw credentials.json behind what dirname left."""
    (tmp_path / "src" / "a").mkdir(parents=True)
    (tmp_path / "src" / "a" / "x").write_text("x", encoding="utf-8")
    (tmp_path / "credentials.json").write_text("CANARY", encoding="utf-8")
    for command in (
        "cat $(dirname c*.json/x)",
        "cat `dirname ./c*/x`",
        "cat $(dirname */x)",
        "d=c*.json/x; cat ${d%/x}",
        "echo c*.json/x | cut -d/ -f1 | xargs cat",
    ):
        assert shell.command_escape_reason(str(tmp_path), command), command
    for command in (
        "cat $(dirname src/*/x)/x",
        "cat */x",
        "for f in src/*/x; do cat $f; done",
        "cat $(dirname package*.json/x)",
    ):
        assert shell.command_escape_reason(str(tmp_path), command) is None, command
