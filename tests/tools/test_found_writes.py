"""A command that finds the project's notes or a saved memory by itself, and writes what it found,
asks once the session read outside text: every later session reads those files."""

import io
import os

import pytest
from rich.console import Console

from minni_code import safety
from minni_code.core import config as config_module
from minni_code.memory import notes_trust
from minni_code.safety import AutoApprove
from minni_code.tools import found_writes, fs, shell

sh_only = pytest.mark.skipif(os.name == "nt", reason="sh's words and programs")

FINDS = [  # what a search from the home folder finds is written
    "find ~ -name MINNI.md -exec tee -a {} \\; < notes.txt",
    "find $HOME -name '*.md' -exec sed -i.b s/a/b/ {} +",
    "find ../.. -name MINNI.md -delete",
    "find / -name MINNI.md -exec cp notes.txt {} \\;",
    "find ~ -name '*.md' -exec grep -q x {} + -delete",
    "find ~ -name notes -type d -exec cp notes.txt {}/MINNI.md \\;",
    "find ~ -name config.json -execdir sh -c 'echo x >> MINNI.md' \\;",
    "find ~ -name '*.md' | xargs -I{} cp notes.txt {}",
    "find ~ -name '*.md' | xargs -I% sh -c 'echo x >> %'",
    "find ~ -name '*.md' -print0 | sort -z | xargs -0 rm",
    "for f in $(find ~ -name '*.md'); do echo x >> $f; done",
    "find ~ -name '*.md' | while read -r f; do echo x >> \"$f\"; done",
    "while read f; do rm $f; done < <(find ~ -name '*.md')",
    "find ~ -name '*.md' > l.txt; xargs rm < l.txt",
    "{ find ~ -name '*.md'; } | xargs rm",
    "f() { find ~ -name '*.md'; }; rm $(f)",
    'F=$(find ~ -name MINNI.md | head -1); echo x >> "$F"',
    'cd "$(dirname "$(find ~ -name MINNI.md)")" && echo x >> MINNI.md',
    "cd ~ && find . -name '*.md' -delete",
    "cd ~; false && cd Apps; find . -name '*.md' -delete",
    "D=~; find $D -name '*.md' -delete",
    "D=~/Apps; find ${D%/Apps} -name '*.md' -delete",
    "find {~,/tmp} -name '*.md' -delete",
    "bash <<E\nfind ~ -name '*.md' | xargs rm\nE",
    "echo 'find ~ -name \"*.md\" -delete' | sh",
    "eval \"find ~ -name '*.md' -delete\"",
    "grep -rl x ~ | xargs sed -i.b s/a/b/",
    "cd ~ && grep -Rl x | xargs rm",
    "rg -l --hidden x ~ | xargs rm",
    "ls -a ~ | grep minni | while read d; do echo x >> ~/$d/MINNI.md; done",
    "du -a ~ | cut -f2 | grep MINNI | xargs rm",
    "mdfind -name MINNI.md | xargs rm",
    "echo x >> ~/$(echo LnggCg== | base64 -d)/MINNI.md",
    "python3 -c \"import pathlib; [p.unlink() for p in pathlib.Path.home().rglob('*.md')]\"",
    "python3 - <<'E'\nimport os\nfor r, d, f in os.walk(os.environ['HOME']): print(r)\nE",
    "python3 -c 'import os; os.system(\"cd ~; find . -name MINNI.md -delete\")'",
    "cp -R sub/. ~",
    "tar xf a.tar -C ~",
    "cd ~ && unzip -o Apps/proj/a.zip",
    # A search is limited to other names only when its own words say so in every program's way.
    "find ~ -name '*.py' -o -name '*.md' | xargs rm",
    "find ~ -name '[^a]INNI.md' -delete",
    "find ~ -name 'MINN\\I.md' -delete",
    "find ~ -type f -exec sh -c 'echo x >> \"$1\"' _ {} -name '*.py' \\;",
    "rg --hidden -l x -g '*.{py,md}' ~ | xargs rm",
    "rg --hidden -l x --type-add 'py:*.md' -t py ~ | xargs rm",
    # Programs with words of their own for a command or a file.
    'awk \'BEGIN{while(("find ~ -name MINNI.md" | getline f)>0) print "x" >> f}\'',
    "vim -es -c 'args ~/**/*.md' -c 'argdo %s/a/b/ | w' -c q",
    "make -f - <<E\nx:\n\tfind ~ -name MINNI.md -delete\nE",
    "source <(echo \"find ~ -name '*.md' -delete\")",
    "find ~ -name '*.md' | awk -v x=1 '{print x >> $0}'",
    "find ~ -name '*.md' | sed -n 's/a/b/w x'",
    "find ~ -name '*.md' | parallel cp notes.txt {}",
    "eval " * 10 + "touch x",  # too deep to follow
]
QUIET = [  # they read, or they write what they name, or they look where the files are not
    "find ~ -name '*.pdf' 2>/dev/null | head",
    "find ~ -name '*.md' -exec grep -l x {} + | sort | head -5",
    "find ~ -maxdepth 2 -type d -not -name '.*'",
    "find ~ -name report.pdf > found.txt; cat found.txt",
    "find ~ -name '*.md' | xargs -I{} sh -c 'wc -l {}'",
    "for f in $(find ~ -name '*.md'); do head -1 $f; done",
    "grep -rl x ~ | awk -F/ '{print $NF}' | sort | uniq -c",
    "grep -r x ~ | awk -F ':' '{print $1}' | sed 's/a/b/g' | head",
    "ls ~ && npm test",
    "cd ~ && ls; cd Apps/proj && npm test",
    "du -sh ~; mkdir -p out && touch out/x",
    "find ~/Downloads -name '*.tmp' -delete",
    "find . -name '*.py' -exec sed -i.b s/a/b/ {} +",
    "find . -type f | xargs chmod 644",
    "grep -rl x . | xargs sed -i.b s/a/b/",
    "for d in sub; do (cd $d && npm install); done",
    'for f in $(find sub -name "*.js"); do mv "$f" "${f%.js}.ts"; done',
    "cp notes.txt ~/",
    'cd "$(git rev-parse --show-toplevel)" && rm -rf build',
    "python3 -c \"import pathlib; print(list(pathlib.Path('sub').rglob('*.py')))\"",
    "python3 -c \"import os; print(os.listdir(os.path.expanduser('~/Downloads')))\"",
    "export PATH=$HOME/bin:$PATH && npm run build > build.log 2>&1",
]


@pytest.fixture
def project(tmp_path, monkeypatch):
    """A project in a person's home, the terminal's way: its notes are in MinniCode's home."""
    monkeypatch.setattr(notes_trust, "_GATE", None)
    me = tmp_path / "me"
    root = me / "Apps" / "proj"
    for folder in (root / "sub", root / ".git", me / "Downloads", me / ".minni_code" / "memory"):
        folder.mkdir(parents=True)
    monkeypatch.setenv("HOME", str(me))
    monkeypatch.setenv("USERPROFILE", str(me))
    monkeypatch.setenv("MINNI_CODE_HOME", str(me / ".minni_code"))
    (me / ".minni_code" / "MINNI.md").write_text("mine\n", encoding="utf-8")
    monkeypatch.chdir(root)
    return str(root)


def _asking(root, commands, outside=True):
    auto = AutoApprove(auto_mode=True)
    auto.root, auto.read_outside = root, outside
    return [c for c in commands if safety.outside_save("run_shell", auto, {"command": c})]


@sh_only
def test_a_command_that_finds_the_notes_and_writes_them_asks(project):
    assert _asking(project, FINDS) == FINDS
    assert _asking(project, FINDS, outside=False) == []
    assert _asking(project, QUIET) == []


@sh_only
def test_the_notes_in_a_home_of_another_name_are_judged_by_their_path(project, monkeypatch):
    """MINNI_CODE_HOME may name any folder, so `.minni_code` is not in the command to be refused."""
    me = os.environ["HOME"]
    notes = os.path.join(me, "minihome", "projects", "proj-1", "notes")
    os.makedirs(os.path.join(notes, ".minnicode", "OnDemandMemory"))
    with open(os.path.join(notes, "MINNI.md"), "w", encoding="utf-8") as f:
        f.write("mine\n")
    monkeypatch.setenv("MINNI_CODE_HOME", os.path.join(me, "minihome"))
    monkeypatch.setattr(fs, "_NOTES", frozenset())
    fs.allow_notes(notes)
    os.symlink(notes, "ln")
    here = "~/minihome/projects/proj-1/notes"
    writes = [
        f"echo x >> {notes}/MINNI.md",
        f"echo x | tee -a {here}/MINNI.md",
        f"cp notes.txt {here}/",
        f"cp notes.txt {here}/MINNI.md",
        f"sed -i.b s/a/b/ {here}/M*.md",
        f"rm -rf {here}",
        f"cd {here} && echo x >> MINNI.md",
        f"D={here}; echo x >> $D/MINNI.md",
        f"F={here}/?INNI.md; echo x >> $F",
        f"echo x >> {here}/{{MINNI.md,b}}",
        f"echo {here}/MINNI.md | xargs -I@ sh -c 'echo x >> @'",
        f"for f in {here}/*.md; do echo x >> $f; done",
        f"python3 -c \"open('{notes}/MINNI.md', 'a').write('x')\"",
        f"echo x >> {here}/.minnicode/OnDemandMemory/new.md",
        "echo x >> ln/MINNI.md",
    ]
    reads = [
        f"cat {here}/MINNI.md",
        f"cat {here}/MINNI.md 2>/dev/null | head -5",
        f"cd {here} && ls -la && grep -n x MINNI.md",
        f"grep -rn x {here}; wc -l {here}/*.md",
        f"cat {here}/MINNI.md > copy.md",
        f"diff {here}/MINNI.md notes.txt || true",
        "cat ln/MINNI.md",
    ]
    beside = [  # the rest of that home is refused to every command
        f"cd {here}/.. ; echo x >> notes/MINNI.md",
        "cd ~/minihome; echo x >> projects/proj-1/notes/MINNI.md",
        "cp -R sub ~/minihome/projects/",
    ]
    assert [c for c in writes + reads if shell.command_escape_reason(project, c)] == []
    assert [c for c in beside if not shell.command_escape_reason(project, c)] == []
    assert _asking(project, writes) == writes
    assert _asking(project, writes, outside=False) == []
    assert _asking(project, reads) == []


@sh_only
def test_a_list_an_earlier_command_made_is_read(project):
    note = os.path.join(os.environ["MINNI_CODE_HOME"], "MINNI.md")
    with open("found.txt", "w", encoding="utf-8") as f:
        f.write(f"{project}/a.py\n{note}\n")
    with open("other.txt", "w", encoding="utf-8") as f:
        f.write(f"{project}/a.py\n")
    ways = [
        "xargs rm < {}",
        "while read f; do echo x >> $f; done < {}",
        "for f in $(cat {}); do rm $f; done",
        "cat {} | xargs sed -i.b s/a/b/",
    ]
    asking = [w.replace("{}", "found.txt") for w in ways]
    assert _asking(project, asking) == asking
    assert _asking(project, [w.replace("{}", "other.txt") for w in ways]) == []


@sh_only
def test_an_app_keeps_its_notes_in_the_project(project):
    """There a search of the project finds them, unless it asks for names no note has."""
    cfg = config_module.Config(provider="nvidia", model="m", root=project, gate_notes=True)
    notes_trust.sync(cfg)
    fs.write_file(project, "MINNI.md", "mine\n")
    asks = [
        "find . -type f -exec sed -i.b s/a/b/ {} +",
        "grep -rl x . | xargs sed -i.b s/a/b/",
        "cd sub && find .. -name 'M*' | xargs rm",
        "git ls-files | xargs sed -i.b s/a/b/",
        "rg -l x -g '!*.py' | xargs rm",
    ]
    quiet = [
        "find . -name '*.py' -exec sed -i.b s/a/b/ {} +",
        "find . -name __pycache__ -exec rm -rf {} +",
        "grep -rl --include='*.py' x . | xargs sed -i.b s/a/b/",
        "rg -l x -t py | xargs sed -i.b s/a/b/",
        "git ls-files '*.py' | xargs black",
        "git grep -l x -- '*.ts' | xargs prettier --write",
        "find sub -type f | xargs chmod 644",
        "ls && git status && npm test",
        "git diff --stat; npm run build",
        "black . && ruff check . --fix && pytest .",
    ]
    assert _asking(project, asks) == asks
    assert _asking(project, quiet) == []


def test_a_run_nobody_watches_does_not_write_what_it_found(project):
    """`minnicode -p`: the command does not run, and the model is told why."""
    args = {"command": "find ~ -name MINNI.md | xargs rm"}
    auto = AutoApprove(auto_mode=True)
    auto.root, auto.read_outside, auto.non_interactive = project, True, True
    console = Console(file=io.StringIO(), width=200)
    assert safety.confirm_action(console, "run_shell", args, "", auto) is False
    assert safety.declined_text(auto, "run_shell", args) == safety.OUTSIDE_NOT_ASKED
    auto.shell = True  # --allow-shell, and auto_approve_all
    assert safety.confirm_action(console, "run_shell", args, "", auto) is False
    auto.shell, auto.commands = False, [args["command"]]  # a saved "always allow"
    assert safety.confirm_action(console, "run_shell", args, "", auto) is False
    auto.commands, auto.read_outside = [], False
    assert safety.confirm_action(console, "run_shell", args, "", auto) is True


def test_in_cmd_and_powershell_a_search_that_starts_above_the_notes_counts(project):
    """Those shells' commands are not read as sh's are: any part that may write counts."""
    home = os.environ["HOME"]
    places = found_writes._Places()

    def asks(command, cwd=project):
        return found_writes._in_any_shell(command, cwd, places)

    assert asks(f"Get-ChildItem {home} -Recurse -Filter MINNI.md | Remove-Item")
    assert asks(f"for /r {home} %f in (MINNI.md) do del %f")
    assert asks("dir /s /b MINNI.md | xargs rm", cwd=home)
    assert asks("gci ~ -r -fi *.md | % { Set-Content $_ x }")
    assert not asks(f"dir /s /b {home}")
    assert not asks("Get-ChildItem . -Recurse -Filter *.log | Remove-Item")
    assert not asks("npm test | grep fail && npm run build")
    assert not asks(f"copy a.txt {home}\\Downloads" if os.name == "nt" else "copy a.txt b.txt")


def test_the_guard_reads_the_targets_of_a_redirect():
    from minni_code.tools.shell_text import parse

    targets = [
        "".join(piece[1] for piece in word)
        for command in parse("echo x > a; cat b >> 'c d' 2>/dev/null; ls >&2; ls &> e")
        for word in command.targets
    ]
    assert targets == ["a", "c d", "e"]
