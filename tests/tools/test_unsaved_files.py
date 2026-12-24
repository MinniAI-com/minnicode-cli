# ruff: noqa: F811
"""The agent's file tools refuse a file with unsaved edits in the user's editor."""

import pytest

from minni_code.tools import fs
from minni_code.tools.fs import ToolError
from tests.cases import each_case


@pytest.fixture
def project(tmp_path):
    (tmp_path / "mine.txt").write_text("my words\n")
    (tmp_path / "other.txt").write_text("free\n")
    fs.set_unsaved(str(tmp_path), ["mine.txt"])
    yield tmp_path
    fs.set_unsaved(str(tmp_path), [])


def _case_test_every_file_tool_refuses_a_file_with_unsaved_edits(project, call):
    with pytest.raises(ToolError, match="unsaved changes to"):
        call(str(project))
    assert (project / "mine.txt").read_text() == "my words\n"


def test_every_file_tool_refuses_a_file_with_unsaved_edits(project):
    each_case(
        _case_test_every_file_tool_refuses_a_file_with_unsaved_edits,
        "call",
        [
            lambda r: fs.write_file(r, "mine.txt", "x"),
            lambda r: fs.edit_file(r, "mine.txt", "my", "your"),
            lambda r: fs.delete_file(r, "mine.txt"),
            lambda r: fs.move_file(r, "mine.txt", "moved.txt"),
            lambda r: fs.move_file(r, "other.txt", "mine.txt"),
            lambda r: fs.multi_edit(r, [{"path": "mine.txt", "old_text": "my", "new_text": "x"}]),
            lambda r: fs.replace_lines(r, "mine.txt", 1, 1, "x"),
        ],
        project=project,
    )


def test_other_files_and_an_empty_list_are_not_affected(project):
    fs.write_file(str(project), "other.txt", "changed\n")
    assert (project / "other.txt").read_text() == "changed\n"
    fs.set_unsaved(str(project), [])
    fs.write_file(str(project), "mine.txt", "now allowed\n")


def test_the_check_is_on_the_real_path_and_ignores_letter_case_where_the_os_does(project):
    import os

    if os.name != "nt":
        pytest.skip("case folding is Windows")
    with pytest.raises(ToolError):
        fs.write_file(str(project), "MINE.TXT", "x")
