"""Gaps a sweep found in the jail, most of them Windows': Git Bash's spellings of a
drive and $HOME, Windows' own recursive readers, a drive root that holds the profile, missing
credential names, startup places that are not at a fixed spot in the profile, and run_tests
taking a saved prefix rule further than run_shell does."""

import io
import os
import sys

import pytest
from rich.console import Console

from minni_code import safety
from minni_code.safety import AutoApprove, confirm_action
from minni_code.tools import fs, shell, testing
from minni_code.tools.fs import ToolError
from tests.cases import each_case

windows = pytest.mark.skipif(os.name != "nt", reason="Git Bash, cmd and PowerShell are Windows'")


@pytest.fixture
def home(tmp_path, monkeypatch):
    home = tmp_path / "home"
    for place in (".aws/credentials", ".ssh/known_hosts", "proj/src/app.py", "proj/tools/t.sh"):
        path = home / place
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("CANARY\n", encoding="utf-8")
    monkeypatch.delenv("HOME", raising=False)
    monkeypatch.setenv("USERPROFILE", str(home))
    if os.name != "nt":
        monkeypatch.setenv("HOME", str(home))
    monkeypatch.chdir(home / "proj")
    return str(home)


@pytest.fixture
def root(home):
    return os.path.join(home, "proj")


def refusal(root, command):
    return shell.command_escape_reason(root, command) or ""


def git_bash(path):
    """`C:\\Users\\me\\x` as Git Bash writes it: /c/Users/me/x."""
    drive, rest = os.path.splitdrive(path)
    return "/" + drive[0].lower() + rest.replace("\\", "/")


# -- Git Bash's spellings ------------------------------------------------------------------------


def _case_test_a_git_bash_spelling_of_a_credential_folder_is_refused(root, home, command):
    posix = git_bash(home)
    letter = posix[1]
    command = command.format(
        posix=posix, cyg=f"/cygdrive/{letter}{posix[2:]}", mnt=f"/mnt/{letter}{posix[2:]}"
    )
    assert "credential" in refusal(root, command)


@windows
def test_a_git_bash_spelling_of_a_credential_folder_is_refused(root, home):
    each_case(
        _case_test_a_git_bash_spelling_of_a_credential_folder_is_refused,
        "command",
        [
            'bash -c "cat {posix}/.aws/credentials"',
            '"C:\\Program Files\\Git\\bin\\bash.exe" -c "cat {posix}/.ssh/known_hosts"',
            "cat {cyg}/.aws/credentials",
            "cat {mnt}/.ssh/known_hosts",
            "bash -c 'cat $HOME/.aws/credentials'",
            'bash -c "cat ${{HOME}}/.aws/credentials"',
            'powershell -c "cat $HOME\\.aws\\credentials"',
            "cd {posix} && cat .aws/credentials",
            "grep -r x {posix}",
        ],
        root=root,
        home=home,
    )


def _case_test_a_git_bash_spelling_of_a_system_folder_is_refused(root, command):
    windir = os.environ.get("SystemRoot", r"C:\Windows")
    letter, rest = windir[0].lower(), windir[2:].replace("\\", "/")
    command = command.format(cyg=f"/cygdrive/{letter}{rest}", posix=f"/{letter}{rest}")
    assert "system" in refusal(root, command)


@windows
def test_a_git_bash_spelling_of_a_system_folder_is_refused(root):
    each_case(
        _case_test_a_git_bash_spelling_of_a_system_folder_is_refused,
        "command",
        ['bash -c "cat {cyg}/win.ini"', "cat {posix}/win.ini"],
        root=root,
    )


def _case_test_cmd_switches_and_project_paths_still_run(root, home, command):
    command = command.format(proj=git_bash(root))
    assert refusal(root, command) == "", command


@windows
def test_cmd_switches_and_project_paths_still_run(root, home):
    each_case(
        _case_test_cmd_switches_and_project_paths_still_run,
        "command",
        [
            "ls {proj}/src",
            "cat {proj}/src/app.py",
            "dir /s/b",
            "dir /a/s/b src",
            "cmd /c dir",
            "git log origin/main",
            'sed "s/a/b/g" src/app.py',
            '"C:\\Program Files\\Git\\bin\\bash.exe" tools/t.sh',
            "echo $HOSTNAME",
        ],
        root=root,
        home=home,
    )


@windows
def test_the_drive_spellings_are_written_as_windows_paths():
    assert shell._windows_drives("cat /c/Users/me/x") == "cat C:/Users/me/x"
    assert shell._windows_drives("ls /cygdrive/d") == "ls D:/"
    assert shell._windows_drives("ls /mnt/e/x") == "ls E:/x"
    assert shell._windows_drives("dir /s/b") == "dir /s/b"
    assert shell._windows_drives("cmd /c dir /d") == "cmd /c dir /d"


@pytest.mark.skipif(os.name == "nt", reason="off Windows /c/x is a real path")
def test_off_windows_the_spellings_are_paths_as_written():
    assert shell._windows_drives("cat /c/Users/me/x") == "cat /c/Users/me/x"


# -- Windows' own recursive readers -------------------------------------------------------------


def _case_test_a_windows_tool_that_reads_the_whole_profile_is_refused(root, home, command):
    reason = refusal(root, command.format(home=home))
    assert "would read everything under" in reason and "credential" in reason, command


@windows
def test_a_windows_tool_that_reads_the_whole_profile_is_refused(root, home):
    each_case(
        _case_test_a_windows_tool_that_reads_the_whole_profile_is_refused,
        "command",
        [
            "findstr /s /i aws_secret %USERPROFILE%\\*",
            "findstr /S x {home}\\*.*",
            "findstr /si x {home}\\*",
            "cd /d %USERPROFILE% && findstr /s /i x *",
            'findstr /s /c:"aws secret" {home}\\*',
            "xcopy /s /e /h %USERPROFILE% backup",
            "xcopy {home}\\* backup /E",
            "robocopy %USERPROFILE% backup /E",
            "robocopy {home} backup",
            'powershell -c "Get-ChildItem -Recurse -Force $env:USERPROFILE | Select-String x"',
            'pwsh -Command "gci -r {home} | Get-Content"',
            'powershell -c "Copy-Item -Recurse $env:USERPROFILE backup"',
            'powershell -c "Select-String -Pattern x -Path $env:USERPROFILE\\*"',
            "cmd /c findstr /s x %USERPROFILE%\\*",
            'cmd /c "cd /d %USERPROFILE% && findstr /s x *"',
        ],
        root=root,
        home=home,
    )


def _case_test_the_same_tools_inside_the_project_still_run(root, home, command):
    assert refusal(root, command) == "", command


@windows
def test_the_same_tools_inside_the_project_still_run(root, home):
    each_case(
        _case_test_the_same_tools_inside_the_project_still_run,
        "command",
        [
            "findstr /s /i canary *.py",
            "findstr /i canary src\\app.py",
            "findstr canary %USERPROFILE%\\notes.txt",
            "xcopy src backup /s /e",
            "xcopy %USERPROFILE%\\proj\\src backup",
            "robocopy src backup /E",
            'powershell -c "Get-ChildItem -Recurse src | Select-String canary"',
            'powershell -c "Get-ChildItem -Recurse $env:USERPROFILE"',
        ],
        root=root,
        home=home,
    )


def test_a_drive_root_holds_the_profile(home):
    anchor = os.path.splitdrive(home)[0] + os.sep
    assert fs.holds_credentials(anchor) == "your .ssh"


@windows
def test_a_drive_root_without_the_profile_holds_none(home):
    drive = os.path.splitdrive(home)[0][0].upper()
    other = next(f"{c}:\\" for c in "QRSTUVWXYZ" if c != drive)
    assert fs.holds_credentials(other) is None


@windows
def test_a_recursive_grep_of_the_drive_root_is_refused(root, home):
    drive = os.path.splitdrive(home)[0]
    assert "credential" in refusal(root, f"grep -r x {drive}\\")
    assert "credential" in refusal(root, f"cd /d {drive}\\ && findstr /s x *")


# -- credential names ---------------------------------------------------------------------------


def _case_test_a_sign_in_file_by_its_windows_name_is_a_secret(name):
    assert fs.is_secret_path(name)
    assert fs.is_secret_path(os.path.join("somewhere", name))


def test_a_sign_in_file_by_its_windows_name_is_a_secret():
    each_case(
        _case_test_a_sign_in_file_by_its_windows_name_is_a_secret,
        "name",
        ["_netrc", ".pgpass", "pgpass.conf"],
    )


def test_powershells_history_is_a_credential_file(root, home):
    history = os.path.join(
        home, *"AppData/Roaming/Microsoft/Windows/PowerShell/PSReadLine".split("/")
    )
    os.makedirs(history)
    path = os.path.join(history, "ConsoleHost_history.txt")
    with open(path, "w", encoding="utf-8") as f:
        f.write("CANARY\n")
    assert "credential file" in (fs.refused_location(path) or "")
    with pytest.raises(ToolError):
        fs.read_file(root, path)
    assert "credential" in refusal(root, f'type "{path}"')


# -- startup places -----------------------------------------------------------------------------


def ask(auto, tool, args):
    from minni_code.cli.input import set_active_reader

    set_active_reader(None)
    buf = io.StringIO()
    console = Console(file=buf, force_terminal=False, width=200)
    console.input = lambda *a, **k: "n"
    return confirm_action(console, tool, args, "preview", auto)


def modes(root):
    return AutoApprove(files=True, root=root), AutoApprove(auto_mode=True, root=root)


def _case_test_a_startup_place_away_from_the_profile_asks(root, path):
    for auto in modes(root):
        assert ask(auto, "write_file", {"path": path, "content": "x"}) is False, path


def test_a_startup_place_away_from_the_profile_asks(root, tmp_path, monkeypatch):
    docs = tmp_path / "OneDrive" / "Documents"
    site = tmp_path / "site-packages"
    docs.mkdir(parents=True)
    site.mkdir()
    monkeypatch.setattr(safety, "documents_folder", lambda: str(docs))
    monkeypatch.setattr(safety, "_user_site", lambda: str(site))
    each_case(
        _case_test_a_startup_place_away_from_the_profile_asks,
        "path",
        [
            str(docs / "PowerShell" / "Microsoft.PowerShell_profile.ps1"),
            str(docs / "WindowsPowerShell" / "profile.ps1"),
            str(site / "evil.pth"),
            str(site / "usercustomize.py"),
            str(site / "sitecustomize.py"),
        ],
        root=root,
    )
    for path in (docs / "notes.md", site / "mypkg" / "x.pth", site / "mymodule.py"):
        for auto in modes(root):
            assert ask(auto, "write_file", {"path": str(path), "content": "x"}) is True, path


def test_the_documents_folder_is_windows_own_or_none():
    found = safety.documents_folder()
    if sys.platform == "win32":
        assert found and os.path.isabs(found)  # an account nobody signed in to has none yet
    else:
        assert found is None


# -- run_tests and saved rules ------------------------------------------------------------------


@pytest.fixture
def rules():
    testing.configure("python -m pytest -q", ["git push", "git", "rm"])
    yield
    testing.configure(None)


def _case_test_a_saved_prefix_never_lets_run_tests_destroy_work(rules, command):
    assert not testing._command_permitted(command)
    assert not AutoApprove(commands=["git push", "git", "rm"]).command_allowed(command)


def test_a_saved_prefix_never_lets_run_tests_destroy_work(rules):
    each_case(
        _case_test_a_saved_prefix_never_lets_run_tests_destroy_work,
        "command",
        [
            "git push --force origin main",
            "git push origin main",
            "git reset --hard HEAD~5",
            "git clean -fdx",
            "rm -rf src",
        ],
        rules=rules,
    )


def test_run_tests_still_runs_what_the_rules_cover(rules):
    for command in ("python -m pytest -q", "git push origin feature", "git push"):
        assert testing._command_permitted(command), command
    testing.configure(None, ["git reset --hard HEAD~5"])
    assert testing._command_permitted("git reset --hard HEAD~5")  # typed in full on the list


@pytest.fixture
def ran(monkeypatch):
    seen = []

    def execute(root, cmd, timeout=0):
        seen.append(cmd)
        return 0, ""

    monkeypatch.setattr(shell, "execute", execute)
    testing.configure("python -m pytest -q")
    yield seen
    testing.configure(None)


def test_run_tests_takes_a_pytest_node_id(root, ran):
    os.makedirs(os.path.join(root, "tests"))
    open(os.path.join(root, "tests", "test_a.py"), "w").close()
    testing.run_tests(root, paths=["tests/test_a.py::test_x"])
    assert ran[-1].endswith(" tests/test_a.py::test_x")


def test_run_tests_quotes_a_path_with_a_space_for_its_shell(root, ran):
    os.makedirs(os.path.join(root, "my tests"))
    open(os.path.join(root, "my tests", "test_a.py"), "w").close()
    testing.run_tests(root, paths=["my tests/test_a.py::test_x"])
    quote = '"' if os.name == "nt" else "'"
    assert ran[-1].endswith(f" {quote}my tests/test_a.py::test_x{quote}")


def test_run_tests_still_refuses_a_stream_and_a_secret(root, ran):
    with open(os.path.join(root, "a.txt"), "w") as f:
        f.write("x")
    with pytest.raises(ToolError):
        testing.run_tests(root, paths=[".env"])
    if os.name == "nt":
        with pytest.raises(ToolError):
            testing.run_tests(root, paths=["a.txt:hidden"])
