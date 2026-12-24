"""MinniCode could not look for Unity under Program Files and gave up. Where programs are
installed may be listed, searched and read. Changing anything there is still refused without
Admin mode, and the OS's own folders stay closed to reads too."""

import os

import pytest

from minni_code.tools import fs, search, shell
from minni_code.tools.fs import ToolError
from tests.cases import each_case


@pytest.fixture
def machine(tmp_path, monkeypatch):
    """A stand-in machine: a program folder with one program in it, an OS folder, a project."""
    programs = tmp_path / "Program Files"
    system = tmp_path / "ProgramData"
    project = tmp_path / "project"
    (programs / "Unity" / "Editor").mkdir(parents=True)
    (programs / "Unity" / "Editor" / "Unity.exe").write_text("program", encoding="utf-8")
    (programs / "Unity" / "notes.txt").write_text("installed here\n", encoding="utf-8")
    system.mkdir()
    (system / "state.txt").write_text("machine state\n", encoding="utf-8")
    project.mkdir()
    for name in ("WINDIR", "SystemRoot", "ProgramFiles(x86)", "ProgramW6432"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("ProgramFiles", str(programs))
    monkeypatch.setenv("ProgramData", str(system))
    fs._refused_roots.cache_clear()
    fs._program_roots.cache_clear()
    yield {"programs": str(programs), "system": str(system), "project": str(project)}
    fs._refused_roots.cache_clear()
    fs._program_roots.cache_clear()


def test_the_file_tools_read_in_a_program_folder(machine):
    root, unity = machine["project"], os.path.join(machine["programs"], "Unity")
    assert "Editor/" in fs.list_dir(root, unity)
    assert "installed here" in fs.read_file(root, os.path.join(unity, "notes.txt"))
    assert "Unity.exe" in search.glob(root, "**/*.exe", unity)
    assert "notes.txt" in search.search_files(root, glob="*.txt", pattern="installed", path=unity)


def test_the_file_tools_still_change_nothing_in_a_program_folder(machine):
    root, unity = machine["project"], os.path.join(machine["programs"], "Unity")
    with pytest.raises(ToolError, match="system or program folder"):
        fs.write_file(root, os.path.join(unity, "new.txt"), "x")
    with pytest.raises(ToolError, match="system or program folder"):
        fs.edit_file(root, os.path.join(unity, "notes.txt"), "installed", "changed")
    with pytest.raises(ToolError, match="system or program folder"):
        fs.delete_file(root, os.path.join(unity, "notes.txt"))
    assert os.path.exists(os.path.join(unity, "notes.txt"))


def test_the_os_folders_stay_closed_to_reads(machine):
    root = machine["project"]
    with pytest.raises(ToolError, match="system or program folder"):
        fs.list_dir(root, machine["system"])
    with pytest.raises(ToolError, match="system or program folder"):
        fs.read_file(root, os.path.join(machine["system"], "state.txt"))


def test_a_read_leaves_nothing_open_behind_it(machine):
    unity = os.path.join(machine["programs"], "Unity")
    fs.list_dir(machine["project"], unity)
    assert fs.refused_location(unity) == fs.SYSTEM_FOLDER


def _reads(command, machine):
    command = command.replace("PF", machine["programs"]).replace("PD", machine["system"])
    assert shell.command_escape_reason(machine["project"], command) is None, command


def _refused(command, machine):
    command = command.replace("PF", machine["programs"]).replace("PD", machine["system"])
    reason = shell.command_escape_reason(machine["project"], command)
    assert reason and "system or program folder" in reason, (command, reason)


def _held(command, machine):
    """Refused, for whatever reason the gate gives first."""
    command = command.replace("PF", machine["programs"])
    assert shell.command_escape_reason(machine["project"], command), command


def test_a_command_of_reading_programs_may_name_a_program_folder(machine):
    each_case(
        _reads,
        "command",
        [
            'dir "PF"',
            'dir "PF/Unity" /b',
            'dir "PF/Unity" /b 2>nul',
            'dir "PF/Unity" /b 2>nul || echo "not found"',
            'ls "PF/Unity" 2>/dev/null',
            'ls "PF/Unity" 2>&1',
            'dir "PF/Unity" | findstr Unity',
            'cd "PF/Unity" && dir',
            'Get-ChildItem "PF"',
            "Get-ChildItem -Path 'PF' -Filter 'Unity*'",
            'gci "PF/Unity" | Select-String Unity',
            'type "PF/Unity/notes.txt"',
            'find "PF/Unity" -name "*.exe"',
            'rg --files "PF/Unity"',
            'tree "PF/Unity"',
            'tree "PF/Unity" -L 2',
            'find "PF/Unity" -maxdepth 2 -type f -iname "*.exe"',
            'rg -l -i Unity "PF/Unity"',
            'file -b "PF/Unity/notes.txt"',
        ],
        machine=machine,
    )


def test_a_command_that_could_change_a_program_folder_is_refused(machine):
    each_case(
        _refused,
        "command",
        [
            'del "PF/Unity/notes.txt"',
            'rm "PF/Unity/notes.txt"',
            'copy a.txt "PF/Unity/a.txt"',
            'echo hi > "PF/Unity/a.txt"',
            'echo hi >> "PF/Unity/a.txt"',
            'dir "PF/Unity" > out.txt',
            "python -c \"open(r'PF/Unity/a.txt', 'w')\"",
            "node -e \"require('fs').writeFileSync('PF/Unity/a.txt', '')\"",
            "powershell -Command \"Remove-Item 'PF/Unity/notes.txt'\"",
            'dir "PF/Unity" && del "PF/Unity/notes.txt"',
            # The holes a list of writing programs left: each of these passed it. Only a
            # command made of reading programs opens the folder.
            "pwsh -c \"[IO.File]::WriteAllText('PF/Unity/a.txt', 'x')\"",
            "powershell -Command \"Get-ChildItem -Path 'PF'\"",
            "bash -c \"touchy 'PF/Unity/a.txt'\"",
            "sh -c \"writer 'PF/Unity/a.txt'\"",
            'cmd /c writer "PF/Unity/a.txt"',
            'git -C "PF/Unity" checkout .',
            'make -C "PF/Unity" install',
            'cmake --install build --prefix "PF/Unity"',
            'unknownprogram "PF/Unity/notes.txt"',
            # A reader with one of its own ways to change or run things is not a reader.
            'find "PF/Unity" -name "*.txt" -delete',
            'find "PF/Unity" -exec writer {} +',
            'find "PF/Unity" -exec writer ;',
            'find "PF/Unity" -execdir writer ;',
            'find "PF/Unity" -ok writer ;',
            'find "PF/Unity" -okdir writer ;',
            'find "PF/Unity" -fprint "PF/Unity/list.txt"',
            'find "PF/Unity" -fprintf "PF/Unity/list.txt" x',
            'find "PF/Unity" -fls "PF/Unity/list.txt"',
            'rg --pre writer Unity "PF/Unity"',
            'rg --pre=writer Unity "PF/Unity"',
            'tree "PF/Unity" -o "PF/Unity/tree.txt"',
            'tree -o tree.txt "PF/Unity"',
            'file -C -m "PF/Unity/magic"',
            # A quoted flag is the same flag.
            'find "PF/Unity" "-delete"',
            "find \"PF/Unity\" '-exec' writer ;",
            'rg "--pre" writer Unity "PF/Unity"',
            'tree "PF/Unity" "-o" tree.txt',
            # A flag spelled another way: a backslash, cut short, in a cluster of short
            # ones. For these four readers only the listed flags pass (security review).
            'find "PF/Unity" \\-delete',
            'find "PF/Unity" -del\\ete',
            'find "PF/Unity" -unknownflag',
            "find \"PF/Unity\" $'-delete'",
            'find "PF/Unity" $FLAG',
            'rg --pr writer Unity "PF/Unity"',
            'tree -do tree.txt "PF/Unity"',
            'tree --out=tree.txt "PF/Unity"',
            'file --comp -m "PF/Unity/magic"',
            'file -bC -m "PF/Unity/magic"',
            # sort is not a reader: sort -o writes a file.
            'sort "PF/Unity/notes.txt" -o "PF/Unity/notes.txt"',
            'dir "PF/Unity" | sort',
            'dir "PF/Unity" | xargs writer',
            'ls "PF/Unity/$(writer)"',
            'ls "PF/Unity/`writer`"',
        ],
        machine=machine,
    )


def test_the_other_holes_are_refused_too(machine):
    each_case(
        _held,
        "command",
        [
            "powershell -EncodedCommand ZABpAHIA",
            'msiexec /x "PF/Unity/setup.msi"',
        ],
        machine=machine,
    )


def test_a_command_never_reads_an_os_folder(machine):
    each_case(
        _refused,
        "command",
        ['dir "PD"', 'type "PD/state.txt"', 'cd "PD" && dir'],
        machine=machine,
    )


def test_only_reads_is_an_allowlist():
    assert shell.only_reads('dir "x" /b 2>nul || echo none')
    assert shell.only_reads("where unity 2>$null")
    assert shell.only_reads("Get-ChildItem x | Select-String y")
    assert not shell.only_reads("dir x > list.txt")
    assert not shell.only_reads("move a b")
    assert not shell.only_reads('python3 -c "print(1)"')
    assert not shell.only_reads("python script.py")
    assert not shell.only_reads("git -C x status")
    assert not shell.only_reads("dir x && unknownprogram")
    assert not shell.only_reads("")
