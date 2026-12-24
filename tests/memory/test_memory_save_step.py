"""The save step (memory/lifecycle.py): the
model's save whose named project files are all missing is refused with that reason, since the next
start would put it away at once ("files gone"). The person's own save, a user memory, and a save
naming a file that exists are never refused for it."""

import os

from minni_code.engine import agent as agent_mod  # noqa: F401 - the turn helper's module
from minni_code.memory import lifecycle, memorydir
from minni_code.safety import AutoApprove
from minni_code.tools import memory_tools
from minni_code.tools.fs import ToolError
from tests.cases import each_case
from tests.memory.test_memory_save_guards import _save_call, _turn


def saved_then_gone(root, text, save):
    """`save()` while the project files `text` names exist, then those files deleted: how a
    model's memory comes to name files that are gone, since the save step refuses one that
    names only missing files. For the tests of what upkeep does with it."""
    made = [p for p in lifecycle.project_paths(text, str(root)) if not os.path.exists(p)]
    for path in made:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        open(path, "w").close()
    try:
        return save()
    finally:
        for path in made:
            os.remove(path)


YOU = memorydir.Origin(by="you", session="s")
MODEL = memorydir.Origin(by="model", session="s")


def _save(root, text, origin, scope="project", level="trimmed", description="Where it lives"):
    return memorydir.write_memory(
        str(root), "where", description, "project", text, scope=scope, origin=origin, level=level
    )


def _case(tmp_path, text, origin, scope, level, refused):
    root = tmp_path / "proj"
    (root / "src").mkdir(parents=True)
    (root / "src" / "app.py").write_text("x", encoding="utf-8")
    if refused:
        try:
            _save(root, text, origin, scope, level)
        except ToolError as e:
            assert str(e).startswith("not saved: every project file it names is missing (")
            assert "src/old.py" in str(e)
        else:
            raise AssertionError("saved")
        assert not memorydir._memory_path(str(root), "where", scope).exists()
        assert memorydir.list_memories(str(root), scope) == []
    else:
        assert "saved where" in _save(root, text, origin, scope, level)


def test_which_saves_are_refused_for_missing_files(tmp_path):
    each_case(
        _case,
        "text,origin,scope,level,refused",
        [
            ("The parser is in src/old.py", MODEL, "project", "trimmed", True),
            ("See src/old.py and lib/gone.py", MODEL, "project", "trimmed", True),
            ("The parser moved from src/old.py to src/app.py", MODEL, "project", "trimmed", False),
            (
                "The parser is in src\\app.py",
                MODEL,
                "project",
                "trimmed",
                False,
            ),  # there, either slash
            ("The parser is in src/old.py", YOU, "project", "trimmed", False),  # the person's
            ("The parser is in src/old.py", MODEL, "user", "trimmed", False),  # never moved
            ("The parser is in src/old.py", MODEL, "project", "off", False),  # no `by`: never moved
            ("Run the tests with pytest -n 4", MODEL, "project", "trimmed", False),  # no path
            (
                "Config is in C:/Windows/old.ini",
                MODEL,
                "project",
                "trimmed",
                False,
            ),  # not the project's
        ],
        tmp_path=tmp_path,
    )


def test_the_refusal_is_answered_before_any_approval(tmp_path):
    """The turn loop asks memory_tools.save_refusal first, so the person is never asked to
    approve a save that would be refused, and the preview says so too."""
    root = tmp_path / "proj"
    root.mkdir()
    call = _save_call(1, "where", content="The parser is in src/old.py")
    out, results, asked = _turn(root, AutoApprove(), [[call]])
    assert asked == []
    assert results[0].startswith("Tool error: not saved: every project file it names is missing")
    assert memorydir.list_memories(str(root)) == []
    preview = memory_tools.preview_save_memory(
        str(root), "where", "the port", content="The parser is in src/old.py"
    )
    assert preview.startswith("save_memory refuses this. not saved: every project file")


def test_once_the_file_exists_the_same_save_goes_through(tmp_path):
    root = tmp_path / "proj"
    root.mkdir()
    try:
        _save(root, "The parser is in src/new.py", MODEL)
    except ToolError:
        pass
    (root / "src").mkdir()
    (root / "src" / "new.py").write_text("x", encoding="utf-8")
    assert "saved where" in _save(root, "The parser is in src/new.py", MODEL)
