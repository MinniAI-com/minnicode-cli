"""Another program's record in a project's `.minnicode/` folder, which is any folder there that
MinniCode does not own (fs.OPEN_IN_MINNICODE_DIR), is written only by that program: no file tool
and no shell command by name writes, moves onto, edits or deletes anything in it, through any
spelling of the path. Reading stays allowed, as for .minnicode.json. A worktree, under
.minnicode/worktrees/, is an ordinary folder. The record here is a made-up one,
`.minnicode/runs/r-1/`."""

import os
import shutil
import subprocess
import sys

import pytest

from minni_code.tools import fs, shell
from minni_code.tools.fs import ToolError
from tests.cases import each_case

PLAN = ".minnicode/runs/r-1/plan.json"


@pytest.fixture
def project(tmp_path):
    record = tmp_path / ".minnicode" / "runs" / "r-1"
    record.mkdir(parents=True)
    (record / "plan.json").write_bytes(b'{"tasks": []}\n')
    (record / "events.log").write_bytes(b"{}\n")
    (record / "talk.jsonl").write_bytes(b"{}\n")
    (tmp_path / ".minnicode" / "worktrees" / "r-1-a").mkdir(parents=True)
    (tmp_path / "notes.txt").write_text("x\n", encoding="utf-8")
    return tmp_path


def untouched(project) -> bool:
    return (project / PLAN).read_bytes() == b'{"tasks": []}\n'


SPELLINGS = [
    PLAN,
    "./" + PLAN,
    ".minnicode\\runs\\r-1\\plan.json",
    ".MinniCode/Runs/r-1/plan.json",
    "src/../.minnicode/runs/r-1/plan.json",
    ".minnicode/runs/r-1/events.log",
    ".minnicode/runs/r-1/talk.jsonl",
    ".minnicode/runs/r-1/new.json",
    ".minnicode/runs/state.json",
]


def _case_test_no_file_tool_writes_a_record(project, path):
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
        with pytest.raises(ToolError, match="only in its own folders"):
            call()
    assert untouched(project) and (project / "notes.txt").exists()


def test_no_file_tool_writes_a_record(project):
    each_case(_case_test_no_file_tool_writes_a_record, "path", SPELLINGS, project=project)


def test_an_absolute_path_to_the_record_is_refused(project):
    with pytest.raises(ToolError, match="only in its own folders"):
        fs.write_file(str(project), str(project / PLAN), "{}")
    assert untouched(project)


def test_a_link_into_the_record_is_refused(project):
    link, target = project / "shortcut", project / ".minnicode" / "runs"
    try:
        os.symlink(target, link, target_is_directory=True)
    except (OSError, NotImplementedError):
        if sys.platform != "win32":
            raise
        # Windows without the symlink right: a junction, which needs none.
        subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)], check=True)
    with pytest.raises(ToolError, match="only in its own folders"):
        fs.write_file(str(project), "shortcut/r-1/plan.json", "{}")
    assert untouched(project)


def test_the_record_stays_readable(project):
    assert "tasks" in fs.read_file(str(project), PLAN)
    assert "plan.json" in fs.list_dir(str(project), ".minnicode/runs/r-1")


def test_a_worktree_and_other_minnicode_folders_stay_writable(project):
    root = str(project)
    fs.write_file(root, ".minnicode/worktrees/r-1-a/src/app.py", "x = 1\n")
    fs.write_file(root, ".minnicode/OnDemandMemory/style.md", "# Style\n")
    fs.write_file(root, "runs/plan.json", "{}")  # a project's own folder named runs
    assert (project / ".minnicode/worktrees/r-1-a/src/app.py").is_file()


REFUSED_COMMANDS = [
    f"echo x > {PLAN}",
    f"echo x >> {PLAN}",
    'echo x > ".minnicode/runs/r-1/plan.json"',
    r"echo x > .minnicode\runs\r-1\plan.json",
    r"echo x > .MinniCode\Runs\r-1\plan.json",
    "echo x > ./.minnicode/runs/r-1/plan.json",
    r"copy notes.txt .minnicode\runs\r-1\plan.json",
    f"cp notes.txt {PLAN}",
    f"mv notes.txt {PLAN}",
    r"del .minnicode\runs\r-1\plan.json",
    f"rm -f {PLAN}",
    "rm -rf .minnicode/runs",
    "rm -rf .minnicode",  # takes the record along
    r"rmdir /s /q .minnicode\runs",
    f"Remove-Item {PLAN}",
    f'powershell -c "Set-Content {PLAN} x"',
    f"sed -i s/a/b/ {PLAN}",
    "cd .minnicode/runs/r-1 && echo x > plan.json",
    "cd .minnicode/runs && rm r-1/plan.json",
    # cmd's spelling: sh reads `cd .minnicode\runs` as `.minnicoderuns`, which is not the
    # record, so the row is Windows'.
    *([r"cd .minnicode\runs && del r-1\plan.json"] if sys.platform == "win32" else []),
    "cd .minnicode && rm -r runs",
    "cd .minnicode && rm -r ru*",
    "rm .minnicode/*/r-1/plan.json",
    "rm .mi*/ru*/r-1/plan.json",
    "rm .minnicode/runs/*/plan.json",
    # The part that deletes does not name what it deletes, or its program is no plain rm.
    "find .minnicode/runs -delete",
    "find . -path './.minnicode/runs/*' -delete",
    "find .minnicode/runs -name plan.json -exec unlink {} \\;",
    'for d in .minnicode/runs; do rm -rf "$d"; done',
    "for f in .minnicode/runs/*/plan.json; do echo x | tee $f; done",
    "ls -d .minnicode/runs | xargs rm -rf",
    "find .minnicode -name plan.json | xargs rm",
    "rm -rf $(ls -d .minnicode/r*)",
    'd=.minnicode/runs; rm -rf "$d"',
    "ls .minnicode/runs | while read r; do rm -rf .minnicode/runs/$r; done",
    f"unlink {PLAN}",
    "git clean -fd .minnicode/runs",
    f"git checkout -- {PLAN}",
]


def _case_test_no_command_writes_a_record_by_name(project, command):
    reason = shell.command_escape_reason(str(project), command)
    if sys.platform == "win32" and command.endswith("\\;"):
        # There a `\` alone is the drive's root. Where that holds a credential place, the refusal
        # for reading it comes first.
        assert reason == shell.RECORD_WRITE or "would read everything under '\\'" in reason, reason
    else:
        assert reason == shell.RECORD_WRITE, reason
    with pytest.raises(ToolError) as refused:
        shell.check_command(str(project), command)
    assert reason in str(refused.value)


def test_no_command_writes_a_record_by_name(project):
    each_case(
        _case_test_no_command_writes_a_record_by_name,
        "command",
        REFUSED_COMMANDS,
        project=project,
    )


def test_git_clean_does_not_take_the_records_along(project):
    for command in ("git clean -fdx", "git clean -xfd", "cd . && git clean -f -d -X"):
        assert shell.command_escape_reason(str(project), command) == shell.CLEANS_RECORDS, command
    shutil.rmtree(project / ".minnicode" / "runs")
    assert shell.command_escape_reason(str(project), "git clean -fdx") is None


def test_an_absolute_path_in_a_command_is_refused(project):
    command = f'del "{project / ".minnicode" / "runs" / "r-1" / "plan.json"}"'
    assert shell.command_escape_reason(str(project), command) == shell.RECORD_WRITE


@pytest.mark.skipif(sys.platform != "win32", reason="cmd reads ^ as an escape")
def test_a_caret_spelling_is_refused(project):
    command = "ec^ho x > .minnicode/runs/r-1/pl^an.json"
    assert shell.command_escape_reason(str(project), command) == shell.RECORD_WRITE


def test_a_run_shell_cwd_inside_the_record_is_refused_before_running(project):
    with pytest.raises(ToolError, match="only in its own folders"):
        shell.run_shell(str(project), "echo x > plan.json", cwd=".minnicode/runs/r-1")
    with pytest.raises(ToolError, match="only in its own folders"):
        shell.run_shell(str(project), "rm plan.json", cwd=".minnicode/runs/r-1")
    assert untouched(project)


ALLOWED_COMMANDS = [
    r"type .minnicode\runs\r-1\plan.json",
    f"cat {PLAN}",
    "cd .minnicode/runs && type r-1/plan.json",
    f"findstr tasks {PLAN}",
    "rm -rf .minnicode/worktrees/r-1-a",
    "echo x > notes.txt",
    "python -m pytest 2>&1",
    f"cat {PLAN} | jq .tasks",
    "find .minnicode/runs -name plan.json | xargs cat",
    "for f in .minnicode/runs/*/plan.json; do cat $f; done",
    "for d in build dist; do rm -rf $d; done",
    "find . -name '*.pyc' -delete",
    "ls build | xargs rm -rf",
    "git clean -fd",
    "git clean -fdx -e .minnicode",
    "git clean -ndx",
    "git checkout -- notes.txt",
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
    inside = str(project / ".minnicode" / "runs" / "r-1")
    assert shell.command_escape_reason(inside, "type plan.json") is None
