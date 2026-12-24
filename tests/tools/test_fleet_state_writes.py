"""A fleet's record, `.minnicode/fleets/<id>/` (plan.json, state.json, events.log, the room), is
written only by the fleet's own code: no file tool, no Desktop editor save and no
shell command by name writes, moves onto, edits or deletes anything in it, through any spelling
of the path. Reading stays allowed, as for .minnicode.json. A fleet child's worktree, under
.minnicode/worktrees/, is an ordinary folder."""

import os
import subprocess
import sys

import pytest

from minni_code.tools import fs, shell
from minni_code.tools.fs import ToolError
from tests.cases import each_case

PLAN = ".minnicode/fleets/f-1/plan.json"


@pytest.fixture
def project(tmp_path):
    record = tmp_path / ".minnicode" / "fleets" / "f-1"
    record.mkdir(parents=True)
    (record / "plan.json").write_bytes(b'{"tasks": []}\n')
    (record / "events.log").write_bytes(b"{}\n")
    (record / "room.jsonl").write_bytes(b"{}\n")
    (tmp_path / ".minnicode" / "worktrees" / "fleet-f-1-a").mkdir(parents=True)
    (tmp_path / "notes.txt").write_text("x\n", encoding="utf-8")
    return tmp_path


def untouched(project) -> bool:
    return (project / PLAN).read_bytes() == b'{"tasks": []}\n'


SPELLINGS = [
    PLAN,
    "./" + PLAN,
    ".minnicode\\fleets\\f-1\\plan.json",
    ".MinniCode/Fleets/f-1/plan.json",
    "src/../.minnicode/fleets/f-1/plan.json",
    ".minnicode/fleets/f-1/events.log",
    ".minnicode/fleets/f-1/room.jsonl",
    ".minnicode/fleets/f-1/new.json",
    ".minnicode/fleets/state.json",
]


def _case_test_no_file_tool_writes_a_fleets_record(project, path):
    root = str(project)
    calls = [
        lambda: fs.write_file(root, path, "{}"),
        lambda: fs.edit_file(root, path, "tasks", "x"),
        lambda: fs.multi_edit(root, [{"path": path, "old_text": "tasks", "new_text": "x"}]),
        lambda: fs.replace_lines(root, path, 1, 1, "{}"),
        lambda: fs.delete_file(root, path),
        lambda: fs.move_file(root, path, "moved.json"),
        lambda: fs.move_file(root, "notes.txt", path),
    ]
    for call in calls:
        with pytest.raises(ToolError, match="fleet's record"):
            call()
    assert untouched(project) and (project / "notes.txt").exists()


def test_no_file_tool_writes_a_fleets_record(project):
    each_case(_case_test_no_file_tool_writes_a_fleets_record, "path", SPELLINGS, project=project)


def test_an_absolute_path_to_the_record_is_refused(project):
    with pytest.raises(ToolError, match="fleet's record"):
        fs.write_file(str(project), str(project / PLAN), "{}")
    assert untouched(project)


def test_a_link_into_the_record_is_refused(project):
    link, target = project / "shortcut", project / ".minnicode" / "fleets"
    try:
        os.symlink(target, link, target_is_directory=True)
    except (OSError, NotImplementedError):
        if sys.platform != "win32":
            raise
        # Windows without the symlink right: a junction, which needs none.
        subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)], check=True)
    with pytest.raises(ToolError, match="fleet's record"):
        fs.write_file(str(project), "shortcut/f-1/plan.json", "{}")
    assert untouched(project)


def test_the_record_stays_readable(project):
    assert "tasks" in fs.read_file(str(project), PLAN)
    assert "plan.json" in fs.list_dir(str(project), ".minnicode/fleets/f-1")


def test_a_worktree_and_other_minnicode_folders_stay_writable(project):
    root = str(project)
    fs.write_file(root, ".minnicode/worktrees/fleet-f-1-a/src/app.py", "x = 1\n")
    fs.write_file(root, ".minnicode/OnDemandMemory/style.md", "# Style\n")
    fs.write_file(root, "fleets/plan.json", "{}")  # a project's own folder named fleets
    assert (project / ".minnicode/worktrees/fleet-f-1-a/src/app.py").is_file()


REFUSED_COMMANDS = [
    f"echo x > {PLAN}",
    f"echo x >> {PLAN}",
    'echo x > ".minnicode/fleets/f-1/plan.json"',
    r"echo x > .minnicode\fleets\f-1\plan.json",
    r"echo x > .MinniCode\Fleets\f-1\plan.json",
    "echo x > ./.minnicode/fleets/f-1/plan.json",
    r"copy notes.txt .minnicode\fleets\f-1\plan.json",
    f"cp notes.txt {PLAN}",
    f"mv notes.txt {PLAN}",
    r"del .minnicode\fleets\f-1\plan.json",
    f"rm -f {PLAN}",
    "rm -rf .minnicode/fleets",
    "rm -rf .minnicode",  # takes the record along
    r"rmdir /s /q .minnicode\fleets",
    f"Remove-Item {PLAN}",
    f'powershell -c "Set-Content {PLAN} x"',
    f"sed -i s/a/b/ {PLAN}",
    "cd .minnicode/fleets/f-1 && echo x > plan.json",
    "cd .minnicode/fleets && rm f-1/plan.json",
    # cmd's spelling: sh reads `cd .minnicode\fleets` as `.minnicodefleets`, which is not the
    # record, so the row is Windows'.
    *([r"cd .minnicode\fleets && del f-1\plan.json"] if sys.platform == "win32" else []),
    "cd .minnicode && rm -r fleets",
    "cd .minnicode && rm -r f*",
    "rm .minnicode/*/f-1/plan.json",
    "rm .mi*/fl*/f-1/plan.json",
    "rm .minnicode/fleets/*/plan.json",
]


def _case_test_no_command_writes_a_fleets_record_by_name(project, command):
    reason = shell.command_escape_reason(str(project), command)
    assert reason == shell.FLEET_STATE_WRITE, reason
    with pytest.raises(ToolError, match="fleet's record"):
        shell.check_command(str(project), command)


def test_no_command_writes_a_fleets_record_by_name(project):
    each_case(
        _case_test_no_command_writes_a_fleets_record_by_name,
        "command",
        REFUSED_COMMANDS,
        project=project,
    )


def test_an_absolute_path_in_a_command_is_refused(project):
    command = f'del "{project / ".minnicode" / "fleets" / "f-1" / "plan.json"}"'
    assert shell.command_escape_reason(str(project), command) == shell.FLEET_STATE_WRITE


@pytest.mark.skipif(sys.platform != "win32", reason="cmd reads ^ as an escape")
def test_a_caret_spelling_is_refused(project):
    command = "ec^ho x > .minnicode/fleets/f-1/pl^an.json"
    assert shell.command_escape_reason(str(project), command) == shell.FLEET_STATE_WRITE


def test_a_run_shell_cwd_inside_the_record_is_refused_before_running(project):
    with pytest.raises(ToolError, match="fleet's record"):
        shell.run_shell(str(project), "echo x > plan.json", cwd=".minnicode/fleets/f-1")
    with pytest.raises(ToolError, match="fleet's record"):
        shell.run_shell(str(project), "rm plan.json", cwd=".minnicode/fleets/f-1")
    assert untouched(project)


ALLOWED_COMMANDS = [
    r"type .minnicode\fleets\f-1\plan.json",
    f"cat {PLAN}",
    "cd .minnicode/fleets && type f-1/plan.json",
    f"findstr tasks {PLAN}",
    "rm -rf .minnicode/worktrees/fleet-f-1-a",
    "echo x > notes.txt",
    "python -m pytest 2>&1",
]


def _case_test_reading_the_record_and_everything_else_still_passes(project, command):
    assert shell.command_escape_reason(str(project), command) is None


def test_reading_the_record_and_everything_else_still_passes(project):
    each_case(
        _case_test_reading_the_record_and_everything_else_still_passes,
        "command",
        ALLOWED_COMMANDS,
        project=project,
    )


def test_reading_from_inside_the_record_still_passes(project):
    inside = str(project / ".minnicode" / "fleets" / "f-1")
    assert shell.command_escape_reason(inside, "type plan.json") is None
