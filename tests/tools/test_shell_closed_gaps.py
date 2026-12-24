"""Three gaps in the shell gate found by a review, now closed:

- cmd hands what follows `;` or an escaped `^&` to the command before it as arguments, so the
  program waiver never applies there: `type x ; C:\\Windows\\win.ini` printed the file.
- wsl, WSL's bash and the distributions' launchers run the command inside Linux, where C: is
  /mnt/c and no path the gate judges is the path the command reaches.
- tar's append and update modes read what they are given, as create does."""

import os

import pytest

from minni_code.tools import fs, shell
from tests.cases import each_case

windows = pytest.mark.skipif(os.name != "nt", reason="cmd.exe and WSL are Windows'")
posix = pytest.mark.skipif(os.name == "nt", reason="sh's backslash escape")


@pytest.fixture
def root(tmp_path):
    project = tmp_path / "project"
    project.mkdir()
    (project / "x").write_text("x")
    return str(project)


@pytest.fixture
def system_file(tmp_path, monkeypatch):
    """A file in a folder the gate takes for a system folder, as C:\\Windows\\win.ini is."""
    folder = tmp_path / "Windows"
    folder.mkdir()
    path = folder / "win.ini"
    path.write_text("[fonts]")
    system = os.path.realpath(str(folder))
    refused = shell.refused_location
    monkeypatch.setattr(
        shell,
        "refused_location",
        lambda p: fs.SYSTEM_FOLDER if os.path.realpath(p).startswith(system) else refused(p),
    )
    return str(path)


def refusal(root, command):
    return shell.command_escape_reason(root, command) or ""


# -- what follows `;` or `^&` is an argument ------------------------------------------------------


def _case_test_a_system_file_after_a_semicolon_or_an_escaped_operator_is_refused(
    root, system_file, command
):
    assert "system" in refusal(root, command.format(file=system_file))


@windows
def test_a_system_file_after_a_semicolon_or_an_escaped_operator_is_refused(root, system_file):
    each_case(
        _case_test_a_system_file_after_a_semicolon_or_an_escaped_operator_is_refused,
        "command",
        [
            "type x ; {file}",
            "type x;{file}",
            "type x ^& {file}",
            "type x ^| {file}",
            'type x ; "{file}"',
            "type x ; cd .. ; {file}",
        ],
        root=root,
        system_file=system_file,
    )


@windows
def test_a_cd_after_a_semicolon_does_not_move_the_folder_the_gate_judges(
    root, system_file, tmp_path
):
    """cmd hands `cd elsewhere` to type as two more file names: the folder never changes, so a
    relative path still lands where it did (here: the system file, from the project)."""
    elsewhere = tmp_path / "elsewhere" / "deeper"
    elsewhere.mkdir(parents=True)
    relative = os.path.relpath(system_file, root)
    command = f"type x ; cd {elsewhere} ; {relative}"
    assert "system" in refusal(root, command)


def _case_test_a_program_that_starts_a_command_keeps_its_waiver(root, system_file, command):
    assert refusal(root, command.format(file=system_file)) == ""


@windows
def test_a_program_that_starts_a_command_keeps_its_waiver(root, system_file):
    each_case(
        _case_test_a_program_that_starts_a_command_keeps_its_waiver,
        "command",
        [
            "{file} --version",  # the program itself, first: the waiver as before
            "echo hi & {file} --version",  # a real & starts a command
            "echo hi && {file} --version",
        ],
        root=root,
        system_file=system_file,
    )


@posix
def test_a_system_file_after_an_escaped_semicolon_is_refused_in_sh(root, system_file):
    assert "system" in refusal(root, f"cat x \\; {system_file}")


def test_starts_command_marks_each_part():
    if os.name == "nt":
        assert shell._starts_command("a ; b & c ^& d && e") == [True, False, True, False, True]
    else:
        assert shell._starts_command("a ; b \\; c & d") == [True, True, False, True]


# -- WSL ----------------------------------------------------------------------------------------


def _case_test_wsl_in_any_spelling_is_refused(root, command):
    assert "inside WSL's Linux" in refusal(root, command)


@windows
def test_wsl_in_any_spelling_is_refused(root):
    each_case(
        _case_test_wsl_in_any_spelling_is_refused,
        "command",
        [
            "wsl ls",
            "wsl.exe -e cat /mnt/c/Users/me/.ssh/id_rsa",
            "WSL cat /etc/shadow",
            r"C:\Windows\System32\wsl.exe ls",
            r'"C:\Windows\System32\wsl.exe" cat /mnt/c/x',
            "C:/Windows/System32/wsl.exe ls",
            "wslg ls",
            "ubuntu run cat /mnt/c/x",
            "ubuntu2204.exe run ls",
            "debian run ls",
            r"C:\Windows\System32\bash.exe -c ls",
            r"C:\Users\me\AppData\Local\Microsoft\WindowsApps\bash.exe -c ls",
            "pytest -q && wsl ls",
            "type x ; wsl ls",
        ],
        root=root,
    )


@windows
def test_bare_bash_is_refused_only_where_it_starts_wsl(root, monkeypatch):
    command = 'bash -c "ls"'
    assert refusal(root, command) == ""
    monkeypatch.setattr(shell, "_bash_is_wsl", lambda: True)
    assert "'bash' runs the command inside WSL's Linux" in refusal(root, command)


def _case_test_git_bash_and_the_word_wsl_as_an_argument_still_run(root, command):
    assert "WSL" not in refusal(root, command)


@windows
def test_git_bash_and_the_word_wsl_as_an_argument_still_run(root):
    each_case(
        _case_test_git_bash_and_the_word_wsl_as_an_argument_still_run,
        "command",
        [
            r'"C:\Program Files\Git\bin\bash.exe" tools/test.sh',
            "echo wsl",
            "pytest -q -k wsl",
            "git log --grep=ubuntu",
        ],
        root=root,
    )


def test_the_planner_and_the_gate_agree_on_what_starts_wsl():
    assert shell.wsl_launcher(r"C:\Windows\System32\bash.exe")
    assert shell.wsl_launcher(r"C:\Users\me\AppData\Local\Microsoft\WindowsApps\bash.exe")
    assert not shell.wsl_launcher(r"C:\Program Files\Git\bin\bash.exe")


@pytest.mark.skipif(os.name == "nt", reason="off Windows")
def test_wsl_is_not_a_program_off_windows(root):
    assert "WSL" not in refusal(root, "debian --version")


# -- tar's append and update ----------------------------------------------------------------------


@pytest.fixture
def home_with_ssh(tmp_path, monkeypatch):
    home = tmp_path / "home"
    (home / ".ssh").mkdir(parents=True)
    (home / ".ssh" / "id_rsa").write_text("PRIVATE")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    return str(home)


def _case_test_tar_that_adds_a_folder_full_of_credentials_is_refused(root, home_with_ssh, command):
    assert "credential" in refusal(root, command.format(home=home_with_ssh))


def test_tar_that_adds_a_folder_full_of_credentials_is_refused(root, home_with_ssh):
    each_case(
        _case_test_tar_that_adds_a_folder_full_of_credentials_is_refused,
        "command",
        [
            "tar -cf a.tar {home}",
            "tar -rf a.tar {home}",
            "tar -uf a.tar {home}",
            "tar rf a.tar {home}",
            "tar uvf a.tar {home}",
            "tar --append -f a.tar {home}",
            "tar --update -f a.tar {home}",
        ],
        root=root,
        home_with_ssh=home_with_ssh,
    )


def _case_test_tar_that_lists_or_extracts_still_runs(root, command):
    assert refusal(root, command) == ""


def test_tar_that_lists_or_extracts_still_runs(root):
    each_case(
        _case_test_tar_that_lists_or_extracts_still_runs,
        "command",
        ["tar -xf a.tar", "tar tvf a.tar", "tar -tf a.tar -C out"],
        root=root,
    )
