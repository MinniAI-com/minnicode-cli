"""A command that writes the project's own notes asks once the session read outside text, where the
notes are kept in the project (an app): every later session reads them."""

import os
import sys

import pytest

from minni_code import safety
from minni_code.core import config as config_module
from minni_code.memory import notes_trust
from minni_code.safety import AutoApprove
from minni_code.tools import fs, note_writes

WRITES = [
    "echo planted >> MINNI.md",
    "echo planted > ./MINNI.md",
    "printf x | tee -a MINNI.md",
    "cp /tmp/x MINNI.md",
    "mv notes.txt MINNI.md",
    'cat notes.txt >> "$PWD/MINNI.md"',
    "cd sub && echo x >> ../MINNI.md",
    "echo x >> .minnicode/OnDemandMemory/gotchas.md",
    "cp -r new .minnicode/OnDemandMemory",
    "cp list .minnicode/manifest.json",
    "python3 -c \"open('MINNI.md', 'a').write('x')\"",
    "ln -s MINNI.md other",
    "git checkout HEAD~1 -- MINNI.md",
    "git show HEAD:MINNI.md --output=MINNI.md",
    "cat $(echo x >> MINNI.md)",
    "for f in MINNI.md; do echo x >> $f; done",
    "Set-Content MINNI.md x",
    "cat MINNI.md > nul.txt",
    "cat notes.txt >&MINNI.md",
    "cat notes.txt &> MINNI.md",
]
SH_WRITES = [
    "sed -i '' s/mine/planted/ MINNI.md",
    "sed -n 'w MINNI.md' notes.txt",
    "echo x >> MIN\\NI.md",
    "echo x >> MINNI.*",
    "echo x >> M?NNI.md",
    "echo x >> {MINNI,other}.md",
    "sed -i s/a/b/ *.md",
    "sed -i s/a/b/ *",
    "echo x >> linked.md",
    "cat notes.txt 2>MINNI.md",
    "cat notes.txt <> MINNI.md",
    "grep -nE 'a|b' MINNI.md 2>err.txt",
    "find . -name MINNI.md -delete",
    "rg --pre ./run x MINNI.md",
]
READS = [
    "cat MINNI.md",
    "cat MINNI.md 2>/dev/null",
    "grep -n mine MINNI.md | head -3",
    "git diff MINNI.md",
    "git add MINNI.md",
    "echo x >> README.md",
    "cp MINNI.txt other",
    "pytest -q",
    "minnicode --help > help.txt",
    "make -C .minnicode/worktrees/a",
]
# Windows' shells read a command in another way, so there these two reads ask as well.
WINDOWS_ASKS = ["git diff MINNI.md", "git add MINNI.md"]
SH_READS = [
    "grep -nE 'mine|yours' MINNI.md",
    "grep -nE 'mine|yours' MINNI.md 2>&1",
    "grep -nE 'mine|yours' MINNI.md >&2",
    "grep -nE 'mine|yours' MINNI.md 2>/dev/null",
    "sed -n '1,5p' MINNI.md",
    "git add MINNI.md && git commit -m 'Notes: MINNI.md; and more'",
    "find . -name 'MINNI*' -maxdepth 1",
    "rm -f build/*",
]


@pytest.fixture
def app(tmp_path, monkeypatch):
    """A project whose notes are its own MINNI.md, as an app keeps them."""
    monkeypatch.setattr(notes_trust, "_GATE", None)
    cfg = config_module.Config(provider="nvidia", model="m", root=str(tmp_path), gate_notes=True)
    notes_trust.sync(cfg)
    (tmp_path / "sub").mkdir()
    (tmp_path / "build").mkdir()
    fs.write_file(str(tmp_path), "MINNI.md", "mine\n")
    if os.name != "nt":
        (tmp_path / "linked.md").symlink_to("MINNI.md")
    return cfg


def _asks(cfg, tool, args, outside=True):
    auto = AutoApprove(auto_mode=True)
    auto.root, auto.read_outside = cfg.root, outside
    return safety.outside_save(tool, auto, args)


def test_a_command_that_writes_the_notes_asks_after_an_outside_read(app):
    posix = os.name != "nt"

    def asking(commands, outside=True):
        return [c for c in commands if _asks(app, "run_shell", {"command": c}, outside)]

    writes = WRITES + (SH_WRITES if posix else [])
    assert asking(writes) == writes
    assert asking(writes, outside=False) == []
    assert asking(READS + (SH_READS if posix else [])) == ([] if posix else WINDOWS_ASKS)
    assert _asks(app, "run_shell", {"command": "echo x >> *", "cwd": "."})
    assert not _asks(app, "run_shell", {"command": "sed -i s/a/b/ *", "cwd": "sub"})


def test_the_terminal_keeps_its_notes_where_no_command_reaches(app, monkeypatch):
    monkeypatch.setattr(notes_trust, "_GATE", None)
    assert not note_writes.may_write("echo x >> MINNI.md", app.root)


def test_the_notes_in_other_letters_are_the_notes(app, tmp_path):
    """On a Mac and on Windows `minni.md` is MINNI.md: it was written with no question after a web
    page, with no look for a key, and without being recorded as the person's own."""
    names = ["minni.md", "Minni.MD", "MINNI.LOCAL.md", ".MINNICODE/ondemandmemory/Gotchas.md"]
    for name in names:
        args = {"path": name, "content": "nvapi-" + "a1B2" * 10}
        assert _asks(app, "write_file", args), name
        assert safety.notes_refusal("write_file", args, app.root), name
    for name in ("minni.txt", "sub/minnie.md", ".minnicode/other.json"):
        assert not _asks(app, "write_file", {"path": name, "content": "x"}), name
    os.link(tmp_path / "MINNI.md", tmp_path / "plain.md")
    assert _asks(app, "write_file", {"path": "plain.md", "content": "x"})


@pytest.mark.skipif(sys.platform == "linux", reason="a disk that takes other letters")
def test_the_project_in_other_letters_is_the_project(app, tmp_path):
    loud = os.path.join(str(tmp_path.parent), tmp_path.name.upper())
    if not os.path.samefile(loud, tmp_path):
        pytest.skip("this disk tells the letters apart")
    assert _asks(app, "write_file", {"path": os.path.join(loud, "minni.md"), "content": "x"})
    assert _asks(app, "run_shell", {"command": f"cp x {loud}/minni.md"})
    fs.write_file(str(tmp_path), "minni.md", "mine\nand more\n")  # recorded as it is written
    assert notes_trust.allows_own() and notes_trust.unanswered(app) == {}
    assert notes_trust._rel(os.path.realpath(tmp_path), os.path.join(loud, "sub")) == "sub"
