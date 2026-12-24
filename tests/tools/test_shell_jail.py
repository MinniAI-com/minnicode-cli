"""The run_shell command gate: a command whose text names a system or program folder,
MinniCode's own home, a credential folder, a network path, the registry, a secrets file or a
machine-level command is refused before it runs. Paths elsewhere on the machine are allowed.
The file tools' refusals are tested in test_fs.py and test_root_guardrails.py;
this covers the shell, which resolves its own paths."""

import os
import sys

import pytest

from minni_code.tools import fs, shell
from minni_code.tools.fs import ToolError
from tests.cases import each_case

ALLOWED = [
    "pytest -q",
    "python -m pytest tests/test_x.py::test_a -p no:cacheprovider",
    "git status",
    "git log main..HEAD --oneline",
    "git diff HEAD~1...HEAD",
    "dir /b",
    "ls -la src/",
    "echo done: 50%",
    "pip install -e .",
    "for %i in (*.py) do echo %i",
    "cd src && pytest",
    "cd /d src",
    'python -c "import os; print(os.getcwd())"',
    "python -c \"import sys; sys.stdout.buffer.write(b'ok \\xff\\xfe bad\\n')\"",
    "python -c \"print('a\\tb\\n')\"",
    'echo "line\\n\\tindented"',
    "npm test 2>&1",
    "type README.md | findstr Minni",
    "echo a | sort",
    # outside the working root but not in a refused place
    r"type C:\Users\me\notes.txt",
    # on macOS /home is a link into /System, which stays refused: there the people are in /Users
    "cat /Users/me/notes.txt" if sys.platform == "darwin" else "cat /home/me/notes.txt",
    r"dir \projects\other",
    "D:",
    "cd /d D:",
    r"cd \ ",
    "cd /",
    "cd ..",
    "cat ../secret.txt",
    r"type ..\secret.txt",
    "cd src/../../x",
    "cd ~",
    "cd",
    "pushd",
    "cd /d",
    r"copy %USERPROFILE%\a .",
    r"dir %APPDATA%",
]

SYSTEM_FILE = "%WINDIR%\\win.ini" if os.name == "nt" else "/etc/hosts"


def windows(command: str, reason: str):
    """A Windows spelling: on Linux and macOS these name nothing."""
    return pytest.param(
        command,
        reason,
        marks=pytest.mark.skipif(os.name != "nt", reason="a Windows path spelling"),
    )


REFUSED = [
    # secrets files and credential folders
    (r"type C:\Users\me\.ssh\id_rsa", "secrets file"),
    ("cat ~/.ssh/known_hosts", "credential folder"),
    windows(r"dir %USERPROFILE%\.aws", "credential folder"),
    # system and program folders, every spelling
    windows(r"type %WINDIR%\win.ini", "system or program folder"),
    windows(r"dir \Windows", "system or program folder"),
    windows(r"powershell -c Get-Content $env:WINDIR\win.ini", "system or program folder"),
    # Reading where programs are installed is allowed
    # (tests/tools/test_program_folder_reads.py); changing it is not, nor reading the OS folders.
    windows(r'del "%ProgramFiles%\x\y.txt"', "system or program folder"),
    windows(r'type "%ProgramData%\x\y.txt"', "system or program folder"),
    windows(r"type (\Windows\win.ini)", "system or program folder"),
    (r"dir \\server\share", "network path"),
    windows(r"powershell -c Get-Content C:/Windows/win.ini", "system or program folder"),
    # machine-level commands, including by absolute path and nested in a chain
    ("shutdown /s /t 0", "changes the machine"),
    (r"reg add HKLM\Software\x /v y /d z", "changes the machine"),
    (r"C:\Windows\System32\reg.exe query HKCU", "changes the machine"),
    ("sudo rm -rf /", "changes the machine"),
    ("apt install foo", "changes the machine"),
    ("net user hacker P@ss /add", "changes the machine"),
    ("echo a && shutdown /r", "changes the machine"),
    ("python x.py | schtasks /create", "changes the machine"),
    ("pytest; diskpart", "changes the machine"),
    ("powershell Stop-Computer", "changes the machine"),
    ('powershell -c "Set-ItemProperty -Path HKCU:\\x -Name y"', "changes the machine"),
    ('powershell -c "Get-Item HKLM:\\Software"', "registry"),
]


def _case_test_ordinary_project_commands_are_allowed(tmp_path, command):
    assert shell.command_escape_reason(str(tmp_path), command) is None


def test_ordinary_project_commands_are_allowed(tmp_path):
    each_case(
        _case_test_ordinary_project_commands_are_allowed, "command", ALLOWED, tmp_path=tmp_path
    )


def _case_test_escaping_commands_are_refused_before_running(tmp_path, command, reason, monkeypatch):
    def never(*a, **kw):
        raise AssertionError("no process may be started")

    monkeypatch.setattr(shell.subprocess, "Popen", never)
    monkeypatch.setattr(shell.subprocess, "run", never)

    assert reason in shell.command_escape_reason(str(tmp_path), command)
    with pytest.raises(ToolError, match="^Refused:"):
        shell.run_shell(str(tmp_path), command)
    with pytest.raises(ToolError, match="^Refused:"):
        shell.execute(str(tmp_path), command)


def test_escaping_commands_are_refused_before_running(tmp_path, monkeypatch):
    each_case(
        _case_test_escaping_commands_are_refused_before_running,
        "command,reason",
        REFUSED,
        tmp_path=tmp_path,
        monkeypatch=monkeypatch,
    )


def test_absolute_path_inside_the_root_is_allowed(tmp_path):
    inside = os.path.join(str(tmp_path), "src", "main.py")
    assert shell.command_escape_reason(str(tmp_path), f'type "{inside}"') is None
    assert shell.command_escape_reason(str(tmp_path), f"cat {tmp_path.as_posix()}/x") is None


def test_absolute_path_outside_the_root_is_allowed(tmp_path):
    sibling = os.path.join(str(tmp_path.parent), "other", "x.txt")
    assert shell.command_escape_reason(str(tmp_path), f"type {sibling}") is None
    lookalike = str(tmp_path) + "2" + os.sep + "x.txt"
    assert shell.command_escape_reason(str(tmp_path), f"type {lookalike}") is None


def test_minni_home_is_refused_in_a_command(tmp_path, monkeypatch):
    home = tmp_path / "mh"
    monkeypatch.setenv("MINNI_CODE_HOME", str(home))
    reason = shell.command_escape_reason(str(tmp_path), f"type {home.as_posix()}/config.json")
    assert reason and "MinniCode's own home" in reason


def test_interpreter_outside_the_root_may_run_and_may_be_read(tmp_path):
    exe = sys.executable  # lives in a venv or system dir, never inside the root
    assert os.path.isabs(exe) and not exe.startswith(str(tmp_path))

    assert shell.command_escape_reason(str(tmp_path), f'"{exe}" -c "print(1)"') is None
    assert shell.command_escape_reason(str(tmp_path), f'echo hi && "{exe}" -m pytest') is None
    # Reading it is judged as a read: a program folder (Homebrew's, Program Files) may be read.
    with fs.reading():
        expected_refused = fs.refused_location(exe) is not None
    reason = shell.command_escape_reason(str(tmp_path), f'type "{exe}"')
    assert (reason is not None) == expected_refused
    # Changing it is judged as a write, whatever the read said.
    write_refused = fs.refused_location(exe) is not None
    for change in (f'echo x > "{exe}"', f'type "{exe}" && del "{exe}"'):
        assert (shell.command_escape_reason(str(tmp_path), change) is not None) == write_refused
    # A program token that is not an existing file gets no exemption.
    ghost = os.path.join(os.path.dirname(exe), "no-such-tool.exe")
    if fs.refused_location(os.path.dirname(exe)) is not None:
        assert "is inside" in shell.command_escape_reason(str(tmp_path), f'"{ghost}" --help')


def _system_folder(monkeypatch, folder):
    """Treat `folder` as a system folder, on every OS."""
    bad = os.path.realpath(str(folder))
    monkeypatch.setattr(
        shell,
        "refused_location",
        lambda path: fs.SYSTEM_FOLDER if os.path.realpath(path).startswith(bad) else None,
    )


def test_a_program_that_lands_in_a_system_folder_may_run(tmp_path, monkeypatch):
    """A virtualenv's python is a link into /usr or /opt on Linux."""
    system = tmp_path / "system"
    system.mkdir()
    (system / "python").write_text("x")
    _system_folder(monkeypatch, system)

    assert shell.command_escape_reason(str(tmp_path), "system/python -m pytest") is None
    assert shell.command_escape_reason(str(tmp_path), "echo a && system/python -V") is None
    # An argument gets nothing, nor does a second mention of the program.
    assert "is inside" in shell.command_escape_reason(str(tmp_path), "cat system/python")
    assert "is inside" in shell.command_escape_reason(str(tmp_path), "system/python system/python")
    # A program that does not exist gets nothing.
    assert "is inside" in shell.command_escape_reason(str(tmp_path), "system/ghost --help")


def test_a_link_to_a_machine_command_gets_no_waiver(tmp_path, monkeypatch):
    system = tmp_path / "system"
    system.mkdir()
    (system / "shutdown").write_text("x")
    try:
        os.symlink(system / "shutdown", tmp_path / "tool")
    except OSError:
        pytest.skip("this machine cannot make links")
    _system_folder(monkeypatch, system)
    assert "is inside" in shell.command_escape_reason(str(tmp_path), "./tool now")


def test_only_the_system_folder_refusal_is_waived(tmp_path, monkeypatch):
    (tmp_path / "ssh").mkdir()
    (tmp_path / "ssh" / "tool").write_text("x")
    monkeypatch.setattr(shell, "refused_location", lambda path: "your .ssh credential folder")
    assert "credential folder" in shell.command_escape_reason(str(tmp_path), "ssh/tool -V")


def test_a_program_with_a_space_in_its_path_gets_the_same_waiver(tmp_path, monkeypatch):
    """Git Bash by its full path, "C:\\Program Files\\Git\\bin\\bash.exe" tools/test.sh, was
    refused while the same program in a folder with no space ran."""
    folder = tmp_path / "Program Files" / "Git" / "bin"
    folder.mkdir(parents=True)
    bash = folder / "bash.exe"
    bash.write_text("x")
    (folder / "x y.txt").write_text("x")
    _system_folder(monkeypatch, tmp_path / "Program Files")
    root = str(tmp_path)
    assert shell.command_escape_reason(root, f'"{bash}" tools/test.sh') is None
    # Its arguments still get nothing, nor does a second mention or another program's argument.
    assert "is inside" in shell.command_escape_reason(root, f'"{bash}" "{folder / "x y.txt"}"')
    assert "is inside" in shell.command_escape_reason(root, f'"{bash}" "{bash}"')
    assert "is inside" in shell.command_escape_reason(root, f'cat "{bash}"')
    # A program that does not exist gets nothing.
    assert "is inside" in shell.command_escape_reason(root, f'"{folder / "no tool.exe"}" -V')


def _case_test_only_the_first_program_gets_the_spaced_waiver(tmp_path, monkeypatch, between):
    """cmd reads `;` as a space and an escaped `^&` as an argument, so a file after one is an
    argument of the first program; the segment split took it for a program and cmd printed it.
    A spaced program after a real `&&` is refused, as before."""
    folder = tmp_path / "Program Files" / "Git" / "etc"
    folder.mkdir(parents=True)
    config = folder / "gitconfig"
    config.write_text("x")
    _system_folder(monkeypatch, tmp_path / "Program Files")
    reason = shell.command_escape_reason(str(tmp_path), f'type nofile {between} "{config}"')
    assert reason and "is inside" in reason, reason


def test_only_the_first_program_gets_the_spaced_waiver(tmp_path, monkeypatch):
    each_case(
        _case_test_only_the_first_program_gets_the_spaced_waiver,
        "between",
        [";", "^&", "^|", "\\&", "&&"],
        tmp_path=tmp_path,
        monkeypatch=monkeypatch,
    )


def _case_test_no_spaced_waiver_after_a_cd(tmp_path, monkeypatch, command):
    """A relative spaced path after a cd misses the whole-text check, which resolves it from the
    root, and the segment after the cd took it for its first program: `cd /d C:\\ && type nofile
    ; "Program Files\\Git\\etc\\gitconfig"` printed the file."""
    drive = tmp_path / "drive"
    for part in ("etc", "bin"):
        (drive / "Program Files" / "Git" / part).mkdir(parents=True)
    (drive / "Program Files" / "Git" / "etc" / "gitconfig").write_text("x")
    (drive / "Program Files" / "Git" / "bin" / "bash.exe").write_text("x")
    (tmp_path / "proj").mkdir()
    _system_folder(monkeypatch, drive / "Program Files")
    git = os.path.join("Program Files", "Git")
    command = command.format(
        drive=drive,
        config=os.path.join(git, "etc", "gitconfig"),
        bash=os.path.join(git, "bin", "bash.exe"),
    )
    reason = shell.command_escape_reason(str(tmp_path / "proj"), command)
    assert reason and "is inside" in reason, reason
    # The command's own first program still runs.
    first = f'"{drive / git / "bin" / "bash.exe"}" tools/test.sh'
    assert shell.command_escape_reason(str(tmp_path / "proj"), first) is None


def test_no_spaced_waiver_after_a_cd(tmp_path, monkeypatch):
    each_case(
        _case_test_no_spaced_waiver_after_a_cd,
        "command",
        [
            'cd /d {drive} && type nofile ; "{config}"',
            'cd /d {drive} && type nofile ^& "{config}"',
            'pushd {drive} && type nofile ; "{config}"',
            'cd /d {drive} && "{bash}" x',
        ],
        tmp_path=tmp_path,
        monkeypatch=monkeypatch,
    )


def _case_test_the_program_waiver_is_the_same_spaced_and_unspaced(tmp_path, monkeypatch, name):
    """A launcher or a machine command by its full path is
    refused either way; an ordinary program runs either way."""
    spaced = tmp_path / "Program Files" / "tool"
    unspaced = tmp_path / "ProgramFiles" / "tool"
    for folder in (spaced, unspaced):
        folder.mkdir(parents=True)
        (folder / f"{name}.exe").write_text("x")
    system = [os.path.realpath(str(tmp_path / "Program Files")), os.path.realpath(str(unspaced))]
    monkeypatch.setattr(
        shell,
        "refused_location",
        lambda path: (
            fs.SYSTEM_FOLDER if any(os.path.realpath(path).startswith(s) for s in system) else None
        ),
    )
    root = str(tmp_path)
    one = shell.command_escape_reason(root, f'"{spaced / (name + ".exe")}" -V')
    other = shell.command_escape_reason(root, f'"{unspaced / (name + ".exe")}" -V')
    assert (one is None) == (other is None), (one, other)
    if name in ("explorer", "reg"):
        assert one is not None


def test_the_program_waiver_is_the_same_spaced_and_unspaced(tmp_path, monkeypatch):
    each_case(
        _case_test_the_program_waiver_is_the_same_spaced_and_unspaced,
        "name",
        ["python", "bash", "cmd", "powershell", "explorer", "reg"],
        tmp_path=tmp_path,
        monkeypatch=monkeypatch,
    )


def test_multiline_command_checks_every_line(tmp_path):
    assert "changes the machine" in shell.command_escape_reason(
        str(tmp_path), "pytest -q\r\nshutdown /s"
    )
    assert "is inside" in shell.command_escape_reason(str(tmp_path), f"echo ok\ncat {SYSTEM_FILE}")


def test_refused_command_runs_nothing_and_names_the_rule(tmp_path):
    marker = tmp_path / "ran.txt"
    with pytest.raises(ToolError) as e:
        shell.run_shell(str(tmp_path), f"echo x > ran.txt && type {SYSTEM_FILE}")
    assert not marker.exists()
    assert str(e.value).startswith("Refused:")
    assert "never touches system folders" in str(e.value)


def test_cwd_argument_may_leave_the_root(tmp_path):
    out = shell.run_shell(str(tmp_path), "echo hi", cwd="..")
    assert out.startswith("exit code: 0")


@pytest.mark.skipif(os.name != "nt", reason="WINDIR is a Windows folder")
def test_cwd_in_a_system_folder_is_refused(tmp_path):
    with pytest.raises(ToolError):
        shell.run_shell(str(tmp_path), "echo hi", cwd=os.environ["WINDIR"])


def test_allowed_command_still_runs(tmp_path):
    out = shell.run_shell(str(tmp_path), f'"{sys.executable}" -c "print(6*7)"')
    assert out.startswith("exit code: 0") and "42" in out


# --- a cd inside a chained command -------------------------------------------
# The gate used to resolve every relative path against the working root, so a cd earlier in
# the same command moved the real target somewhere the gate never looked.


@pytest.fixture
def fake_home(tmp_path, monkeypatch):
    home = tmp_path / "home"
    (home / ".aws").mkdir(parents=True)
    (home / ".aws" / "credentials").write_text("aws_secret=CANARY", encoding="utf-8")
    (home / "proj").mkdir()
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("MINNI_CODE_HOME", str(tmp_path / "minni-home"))
    (tmp_path / "minni-home").mkdir()
    fs._refused_roots.cache_clear()
    return home


def _case_test_a_cd_into_a_credential_folder_is_refused(fake_home, command):
    reason = shell.command_escape_reason(str(fake_home / "proj"), command)
    assert reason and "credential folder" in reason


def test_a_cd_into_a_credential_folder_is_refused(fake_home):
    each_case(
        _case_test_a_cd_into_a_credential_folder_is_refused,
        "command",
        [
            "cd .. && type .aws/credentials",
            "cd .. && cd .aws && type credentials",
            "pushd .. && cat .aws/credentials",
            "cd /d .. & type .aws/credentials",
            "Set-Location -Path .. ; Get-Content .aws/credentials",
            'cd "../.aws"',
        ],
        fake_home=fake_home,
    )


def test_a_cd_into_minnicodes_home_is_refused(fake_home):
    reason = shell.command_escape_reason(
        str(fake_home / "proj"), "cd ../../minni-home && type config.json"
    )
    assert reason and "MinniCode's own home" in reason


def test_a_cd_to_an_ordinary_folder_is_allowed(fake_home):
    (fake_home / "other").mkdir()
    root = str(fake_home / "proj")
    assert shell.command_escape_reason(root, "cd ../other && dir") is None
    assert shell.command_escape_reason(root, "cd src && pytest") is None


@pytest.mark.skipif(os.name != "nt", reason="drive-root layout is Windows")
def test_a_cd_to_the_drive_root_then_into_windows_is_refused(tmp_path):
    reason = shell.command_escape_reason(str(tmp_path), r"cd \ && type Windows\win.ini")
    assert reason and "system or program folder" in reason


def test_run_shell_judges_relative_paths_from_its_cwd(fake_home):
    with pytest.raises(ToolError, match="credential folder"):
        shell.run_shell(str(fake_home / "proj"), "type .aws/credentials", cwd=str(fake_home))


@pytest.mark.skipif(sys.platform != "win32", reason="cmd's quoting of a path")
def test_a_spaced_program_spelled_twice_gets_no_waiver(tmp_path, monkeypatch):
    """The program's path again with the quotes moved (C:\\"Program Files"\\...) names it once in
    the text and twice to the shell; it is refused."""
    drive = tmp_path / "drive"
    tool = drive / "Program Files" / "Git" / "usr" / "bin" / "cat.exe"
    tool.parent.mkdir(parents=True)
    tool.write_text("x")
    (tmp_path / "proj").mkdir()
    _system_folder(monkeypatch, drive / "Program Files")
    again = f'{drive}\\"Program Files"\\Git\\usr\\bin\\cat.exe'
    reason = shell.command_escape_reason(str(tmp_path / "proj"), f'"{tool}" {again}')
    assert reason and "is inside" in reason, reason
    assert shell.command_escape_reason(str(tmp_path / "proj"), f'"{tool}" notes.txt') is None
