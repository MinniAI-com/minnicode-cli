"""A file the person marked read-only is not changed behind their back (core/read_only.py): the
system refuses `echo x > file`, and MinniCode, which puts a new file in its place, does too."""

import io
import os
import stat
import sys
import types

import pytest
from rich.console import Console

from minni_code.cli import commands
from minni_code.core import atomic, read_only
from minni_code.core.config import Config
from minni_code.engine import agent
from minni_code.engine import history as history_mod
from minni_code.engine.history import FileHistory
from minni_code.safety import AutoApprove
from minni_code.tools import fs
from tests.cases import each_case

pytestmark = pytest.mark.skipif(
    hasattr(os, "geteuid") and os.geteuid() == 0, reason="the system lets root write anything"
)

OLD = "one\ntwo\n"
ALLOW = "attrib -R" if sys.platform == "win32" else "chmod u+w"
CALLS = [
    ("write_file", {"path": "kept.py", "content": "x = 1\n"}),
    ("edit_file", {"path": "kept.py", "old_text": "one", "new_text": "1"}),
    ("replace_lines", {"path": "kept.py", "start_line": 1, "end_line": 1, "new_text": "1"}),
    (
        "multi_edit",
        {
            "edits": [
                {"path": "free.py", "old_text": "one", "new_text": "1"},
                {"path": "kept.py", "old_text": "one", "new_text": "1"},
            ]
        },
    ),
    ("delete_file", {"path": "kept.py"}),
]


@pytest.fixture
def project(tmp_path):
    root = tmp_path / "proj"
    root.mkdir()
    for name in ("kept.py", "free.py"):
        (root / name).write_text(OLD, encoding="utf-8")
    os.chmod(root / "kept.py", 0o444)
    yield root
    for path in tmp_path.rglob("*"):  # Windows deletes no read-only file
        if path.is_file() and not path.is_symlink():
            os.chmod(path, 0o644)


def _run(root, name, args, history=None, auto=None):
    screen = io.StringIO()
    cfg = Config(provider="fake", model=None, root=str(root))
    console = Console(file=screen, width=200)
    auto = auto or AutoApprove(root=str(root), auto_mode=True)
    return agent._execute_tool(console, cfg, auto, name, args, history), screen.getvalue()


def test_no_file_tool_changes_a_read_only_file(project, monkeypatch):
    asked = []
    monkeypatch.setattr(agent, "confirm_action", lambda *a, **k: asked.append(a) or True)

    def case(name, args):
        for auto in (AutoApprove(root=str(project)), None):
            out, screen = _run(project, name, args, auto=auto)
            assert agent.toolresult.failed(out) and not asked, out
            for text in (out, screen):
                assert "kept.py is read-only, so it was not changed." in text
                assert f"{ALLOW} " in text and "kept.py" in text
            assert "Ask the person first" in out
        assert (project / "kept.py").read_text() == OLD == (project / "free.py").read_text()
        assert not os.access(project / "kept.py", os.W_OK)
        with pytest.raises(fs.ToolError, match="read-only"):  # the tool itself, asked or not
            getattr(fs, name)(str(project), **args)

    each_case(case, "name, args", CALLS)


def test_what_leaves_the_file_as_it_is_goes_through(project):
    if os.name == "posix":
        os.symlink("kept.py", project / "latest.py")
        out, _ = _run(project, "delete_file", {"path": "latest.py"})
        assert out.startswith("Deleted the link") and (project / "kept.py").exists()
    out, _ = _run(project, "read_file", {"path": "kept.py"})
    assert "one" in out
    out, _ = _run(project, "move_file", {"path": "kept.py", "new_path": "moved.py"})
    assert out.startswith("Moved") and not os.access(project / "moved.py", os.W_OK)
    out, _ = _run(project, "write_file", {"path": "kept.py", "content": "new\n"})
    assert out.startswith("Wrote")  # the name is free now


def test_a_pattern_leaves_the_file_out_and_names_it(project):
    change = {"files": "*.py", "old_text": "one", "new_text": "1"}
    out, _ = _run(project, "multi_edit", change)
    assert "Left out, read-only: kept.py" in out
    assert (project / "kept.py").read_text() == OLD
    assert (project / "free.py").read_text().startswith("1\n")


def test_undo_puts_back_a_file_that_was_marked_since(project):
    history = FileHistory()
    change = {"path": "free.py", "old_text": "one", "new_text": "1"}
    assert _run(project, "edit_file", change, history)[0].startswith("Replaced")
    os.chmod(project / "free.py", 0o444)
    history.undo()
    assert (project / "free.py").read_text() == OLD


@pytest.fixture
def windows(monkeypatch):
    """Windows' rule on any system: a file with the mark is neither replaced nor deleted. The
    paths in `locked` are held by another program too."""
    locked = set()

    class Windows(types.ModuleType):
        name = "nt"

        def __getattr__(self, name):
            return getattr(os, name)

        def _ask(self, path):
            held = os.path.isfile(path) and not os.stat(path).st_mode & stat.S_IWRITE
            if held or os.path.basename(path) in locked:
                raise PermissionError(13, "Access is denied", str(path))

        def remove(self, path):
            self._ask(path)
            os.remove(path)

        def replace(self, source, target):
            self._ask(target)
            os.replace(source, target)

    for module in (atomic, read_only, history_mod):
        monkeypatch.setattr(module, "os", Windows("os"))
    monkeypatch.setattr(atomic, "REPLACE_DELAY_S", 0)
    return locked


def _names(project):
    return sorted(p.name for p in project.iterdir())


def test_undo_reaches_a_marked_file_where_the_mark_stops_a_replace(project, windows):
    history, names = FileHistory(), _names(project)
    change = {"path": "free.py", "old_text": "one", "new_text": "1"}
    assert _run(project, "edit_file", change, history)[0].startswith("Replaced")
    _run(project, "write_file", {"path": "made.py", "content": "x\n"}, history)
    for name in ("free.py", "made.py"):
        os.chmod(project / name, 0o444)
    done = history.undo()
    assert done.failed == [] and sorted(done.back) == ["free.py", "made.py"]
    assert (project / "free.py").read_text() == OLD and _names(project) == names
    assert read_only.marked(str(project / "free.py"))  # the mark is the person's


def test_an_undo_that_cannot_reach_a_file_leaves_it_marked_and_nothing_beside_it(project, windows):
    history = FileHistory()
    _run(project, "write_file", {"path": "made.py", "content": "x\n"}, history)
    os.chmod(project / "made.py", 0o444)
    names = _names(project)
    windows.add("made.py")
    done = history.undo()
    assert [path for path, _ in done.failed] == ["made.py"]
    assert _names(project) == names and read_only.marked(str(project / "made.py"))


def test_a_link_to_a_read_only_file_is_judged_by_the_file(project, tmp_path):
    if os.name != "posix":
        pytest.skip("links need rights on Windows")
    outside = tmp_path / "far.py"
    outside.write_text(OLD)
    outside.chmod(0o444)
    os.symlink(outside, project / "near.py")
    out, _ = _run(project, "write_file", {"path": "near.py", "content": "x"})
    assert "near.py is read-only" in out and outside.read_text() == OLD


def test_every_other_writer_is_held_by_the_writer_below(project, tmp_path, monkeypatch):
    """atomic.write_bytes: a project's settings, notes and saved results go through it too."""
    kept = project / "kept.py"
    with pytest.raises(PermissionError, match="is read-only, so it was not changed"):
        atomic.write_text(kept, "x")
    assert kept.read_text() == OLD and [p.name for p in project.glob(".*")] == []
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setattr(atomic, "home", lambda: home)
    own = home / "usage.json"
    own.write_text("{}")
    own.chmod(0o444)
    if os.name == "posix":  # as before: its own files are MinniCode's to write
        atomic.write_text(own, "[]")
        assert own.read_text() == "[]"


def test_a_shared_setting_and_a_skill_say_it_in_plain_words(project, monkeypatch):
    settings = project / ".minnicode.json"
    settings.write_text('{"test_command": "pytest"}')
    skill = project / ".minnicode" / "skills" / "ship.md"
    skill.parent.mkdir(parents=True)
    skill.write_text(OLD)
    for path in (settings, skill):
        path.chmod(0o444)
    cfg = Config(provider="fake", model=None, root=str(project))
    with pytest.raises(PermissionError) as said:
        commands._save_project_config(cfg, {"test_command": "make test"})
    monkeypatch.setattr(agent, "confirm_action", lambda *a, **k: True)
    text = "---\nname: ship\ndescription: d\n---\nbody"
    asked = {"action": "set", "kind": "skill", "name": "ship", "value": text, "scope": "project"}
    out, _ = _run(project, "customize", asked, auto=AutoApprove(root=str(project)))
    for why in (str(said.value), out):
        assert "is read-only, so it was not changed. To allow it, run: " in why
        assert "Errno" not in why
    assert "pytest" in settings.read_text() and skill.read_text() == OLD


def test_the_way_to_allow_it_fits_the_mark(project, monkeypatch):
    kept = project / "kept.py"
    if sys.platform == "win32":
        assert read_only.allow(str(kept), "my kept.py") == 'attrib -R "my kept.py"'
        return
    assert read_only.allow(str(kept), "my kept.py") == "chmod u+w 'my kept.py'"
    assert read_only.allow(str(kept), "-f") == "chmod u+w ./-f"
    if hasattr(os, "chflags"):  # the lock in Finder's Get Info
        kept.chmod(0o644)
        os.chflags(kept, stat.UF_IMMUTABLE)
        try:
            assert read_only.marked(str(kept))
            assert read_only.allow(str(kept), "kept.py") == "chflags nouchg kept.py"
            assert "kept.py is read-only" in _run(project, *CALLS[0])[0]
        finally:
            os.chflags(kept, 0)
    monkeypatch.setattr(os, "geteuid", lambda: 4_000_000)  # another account's file
    assert read_only.why(str(kept), "kept.py").endswith("Its permissions keep this account out.")


def test_a_folder_that_answers_wrongly_is_asked_again(project, monkeypatch):
    """Some network and container folders say no to access() and take the write."""
    monkeypatch.setattr(os, "access", lambda *a, **k: False)
    assert read_only.marked(str(project / "free.py")) is (os.name == "nt")
    assert read_only.marked(str(project / "kept.py"))
    assert not read_only.marked(str(project / "gone.py")) and not read_only.marked(str(project))
