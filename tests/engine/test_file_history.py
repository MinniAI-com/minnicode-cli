"""The undo stack's checkpoints (engine/history.FileHistory)."""

import pytest

from minni_code.engine.history import MAX_ENTRIES, FileHistory
from minni_code.tools.fs import ToolError

OLD = "".join(f"line {n}\n" for n in range(1, 41))


@pytest.fixture
def project(tmp_path):
    (tmp_path / "a.txt").write_text(OLD, encoding="utf-8", newline="")
    return tmp_path


def change(history, project, path, text):
    """What the agent does: snapshot (which tells the review), then write."""
    history.snapshot(str(project), path)
    (project / path).write_text(text, encoding="utf-8", newline="")


def test_restore_to_a_mark_puts_back_later_changes_only(project):
    history = FileHistory()
    change(history, project, "a.txt", "one\n")
    mark = history.position()
    change(history, project, "a.txt", "two\n")
    change(history, project, "b.txt", "new\n")
    paths = history.restore_to(str(project), mark)
    assert sorted(paths) == ["a.txt", "b.txt"]
    assert (project / "a.txt").read_text() == "one\n"
    assert not (project / "b.txt").exists()
    assert history.position() == mark


def test_an_expired_mark_is_refused(project):
    history = FileHistory()
    mark = history.position()
    for n in range(MAX_ENTRIES + 5):
        change(history, project, "a.txt", f"v{n}\n")
    assert history.trimmed == 5 and not history.mark_available(mark)
    with pytest.raises(ToolError, match="too old"):
        history.restore_to(str(project), mark)
    late = history.position() - 3
    assert history.mark_available(late)
    history.restore_to(str(project), late)
    assert (project / "a.txt").read_text() == f"v{MAX_ENTRIES + 5 - 4}\n"


def test_undo_path_goes_to_the_first_snapshot_and_keeps_positions(project):
    history = FileHistory()
    change(history, project, "a.txt", "one\n")
    change(history, project, "b.txt", "x\n")
    change(history, project, "a.txt", "two\n")
    position = history.position()
    history.undo_path(str(project), "./a.txt")
    assert (project / "a.txt").read_bytes().decode() == OLD
    assert history.position() == position
    assert (project / "b.txt").read_text() == "x\n"
    with pytest.raises(ToolError):
        history.undo_path(str(project), "never.txt")


def test_paths_since_a_position_survive_trimming(project):
    history = FileHistory()
    for n in range(MAX_ENTRIES + 3):
        change(history, project, f"f{n}.txt", "x\n")
    start = history.position()
    change(history, project, "last.txt", "y\n")
    assert history.paths_since_position(start) == ["last.txt"]
