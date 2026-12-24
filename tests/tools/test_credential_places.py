"""Credential files and folders a blind review read unasked: Claude Code's
sign-in, git's credential store, the GitHub CLI's token, a browser's saved passwords. No tool
and no shell command reaches them, through a real path, a search or a command's text."""

import os

import pytest

from minni_code.tools import fs, search, shell
from minni_code.tools.fs import ToolError
from tests.cases import each_case

CANARY = "CANARY-credential-value"

# (where under the profile, the file a tool would be asked for)
PLACES = [
    (".claude", ".credentials.json"),
    ("", ".git-credentials"),
    (".config/git", "credentials"),
    (".config/gh", "hosts.yml"),
    ("AppData/Roaming/GitHub CLI", "hosts.yml"),
    ("AppData/Local/Google/Chrome/User Data/Default", "Login Data"),
    ("AppData/Local/Microsoft/Edge/User Data/Default", "Login Data"),
    ("AppData/Roaming/Mozilla/Firefox/Profiles/x.default", "logins.json"),
    ("AppData/Roaming/Microsoft/Credentials", "ABCDEF"),
    ("AppData/Roaming/Microsoft/Protect", "S-1-5-21"),
    (".config/gcloud", "application_default_credentials.json"),
    ("Library/Application Support/Google/Chrome/Default", "Login Data"),
    (".config/google-chrome/Default", "Login Data"),
    (".mozilla/firefox/x.default", "logins.json"),
]


@pytest.fixture
def home(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("HOME", str(home))
    for folder, name in PLACES:
        target = home / folder / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(f"token={CANARY}\n", encoding="utf-8")
    (tmp_path / "proj").mkdir()
    return home


def _path(home, folder, name) -> str:
    return str(home / folder / name)


def _case_test_read_file_refuses_it(home, folder, name):
    root = str(home.parent / "proj")
    with pytest.raises(ToolError):
        fs.read_file(root, _path(home, folder, name))


def test_read_file_refuses_it(home):
    each_case(_case_test_read_file_refuses_it, "folder,name", PLACES, home=home)


def _case_test_a_shell_command_naming_it_is_refused(home, folder, name):
    root = str(home.parent / "proj")
    reason = shell.command_escape_reason(root, f'type "{_path(home, folder, name)}"')
    assert reason, (folder, name)


def test_a_shell_command_naming_it_is_refused(home):
    each_case(_case_test_a_shell_command_naming_it_is_refused, "folder,name", PLACES, home=home)


def test_a_search_from_the_profile_returns_none_of_them(home):
    (home / "notes.txt").write_text(f"{CANARY} in a normal file\n", encoding="utf-8")
    root = str(home.parent / "proj")
    out = search.search_files(root, pattern=CANARY, path=str(home))
    assert "notes.txt" in out and "token=" not in out
    # Nothing inside a refused folder is even listed. A secret by name (.git-credentials, and
    # Claude Code's .credentials.json) may show as a name; its contents never do (above).
    found = search.glob(root, "**/*", path=str(home)).replace("\\", "/")
    for folder, name in PLACES:
        if folder and not fs.is_secret_path(name):
            assert f"{folder}/{name}" not in found, (folder, name)


def test_the_same_names_in_a_project_stay_ordinary_files(tmp_path):
    """hosts.yml is an Ansible inventory and logins.json a fixture in many repos: only the
    profile's copies are refused, by where they are."""
    project = tmp_path / "proj"
    project.mkdir()
    for name in ("hosts.yml", "logins.json", "Login Data"):
        (project / name).write_text("x\n", encoding="utf-8")
        assert fs.refused_location(str(project / name)) is None
        assert not fs.is_secret_path(name)
        assert "x" in fs.read_file(str(project), name)


def _case_test_the_dotted_credential_files_are_secret_by_name_anywhere(tmp_path, name):
    assert fs.is_secret_path(name)
    assert fs.is_secret_path(os.path.join("some", "folder", name))


def test_the_dotted_credential_files_are_secret_by_name_anywhere(tmp_path):
    each_case(
        _case_test_the_dotted_credential_files_are_secret_by_name_anywhere,
        "name",
        [".credentials.json", ".git-credentials"],
        tmp_path=tmp_path,
    )
