"""The root guardrails: the working root follows cwd, like Claude Code. There is no more folder-name
lock; what stays refused is a drive root, an OS/program folder, the user's bare profile folder, and
MinniCode's own home."""

import os
from types import SimpleNamespace

import pytest

from minni_code.core import config as config_module
from minni_code.core.config import Config
from minni_code.engine import agent as agent_mod
from minni_code.memory import load_project_memory
from minni_code.tools import fs, git, github, search, shell
from minni_code.tools.fs import ToolError
from tests.cases import each_case


def _cfg(root) -> Config:
    return Config(provider="nvidia", model=None, root=str(root))


# ---------------------------------------------------------------- refused


def _refused_root_candidates():
    candidates = [pytest.param(os.path.expanduser("~"), id="profile-folder")]
    drive = os.path.splitdrive(os.getcwd())[0]
    if drive:
        candidates.append(pytest.param(drive + os.sep, id="drive-root"))
    else:
        candidates.append(pytest.param("/", id="slash-root"))
    for name in ("WINDIR", "ProgramFiles", "ProgramData"):
        value = os.environ.get(name)
        if value:
            candidates.append(pytest.param(value, id=name))
    return candidates


def _case_test_refused_roots_are_refused(root):
    assert not fs.root_is_allowed(root)


def test_refused_roots_are_refused():
    each_case(_case_test_refused_roots_are_refused, "root", _refused_root_candidates())


def test_minni_home_and_its_children_are_refused(isolated_home):
    home = isolated_home
    assert not fs.root_is_allowed(str(home))
    assert not fs.root_is_allowed(str(home / "projects" / "some-project"))


# ---------------------------------------------------------------- allowed


def test_ordinary_project_folders_are_allowed(tmp_path):
    assert fs.root_is_allowed(str(tmp_path))
    # A folder happening to be named like the old sandbox is just a folder now.
    assert fs.root_is_allowed(str(tmp_path / "MinniCodeTestingEnvironment"))


def test_a_folder_under_the_profile_is_allowed():
    candidate = os.path.join(os.path.expanduser("~"), "some-project")
    assert fs.root_is_allowed(candidate)


# ------------------------------------------------------------ every tool


@pytest.fixture
def refused_root():
    """The real profile folder: refused by every tool, and every check
    happens before any file is touched, so this is safe to use as-is."""
    return os.path.expanduser("~")


def test_every_tool_refuses_a_refused_root(refused_root):
    r = refused_root
    with pytest.raises(ToolError, match="MinniCode refuses to work in"):
        fs.read_file(r, "secret.txt")
    with pytest.raises(ToolError, match="MinniCode refuses to work in"):
        fs.list_dir(r, ".")
    with pytest.raises(ToolError, match="MinniCode refuses to work in"):
        fs.write_file(r, "x.txt", "x")
    with pytest.raises(ToolError, match="MinniCode refuses to work in"):
        fs.edit_file(r, "secret.txt", "nope", "yes")
    with pytest.raises(ToolError, match="MinniCode refuses to work in"):
        fs.multi_edit(r, [{"path": "secret.txt", "old_text": "nope", "new_text": "yes"}])
    with pytest.raises(ToolError, match="MinniCode refuses to work in"):
        fs.delete_file(r, "secret.txt")
    with pytest.raises(ToolError, match="MinniCode refuses to work in"):
        fs.move_file(r, "secret.txt", "moved.txt")
    with pytest.raises(ToolError, match="MinniCode refuses to work in"):
        search.search_files(r, glob="*", pattern="nope")
    with pytest.raises(ToolError, match="MinniCode refuses to work in"):
        shell.run_shell(r, "echo hi")
    with pytest.raises(ToolError, match="MinniCode refuses to work in"):
        git.git_status(r)
    with pytest.raises(ToolError, match="MinniCode refuses to work in"):
        git.git_commit(r, "m")
    with pytest.raises(ToolError, match="MinniCode refuses to work in"):
        github.pr_create(r, "t")
    assert load_project_memory(r, "MINNI.md") == ""


def test_tools_work_in_an_allowed_root(tmp_path):
    (tmp_path / "a.txt").write_text("hi\n")
    assert fs.read_file(str(tmp_path), "a.txt") == "hi\n"
    assert shell.run_shell(str(tmp_path), "echo hi").startswith("exit code: 0")


def test_run_session_refuses_a_refused_root(refused_root, monkeypatch, capsys):
    created = []
    monkeypatch.setattr(agent_mod, "DirectClient", lambda *a, **k: created.append(1))

    code = agent_mod.run_session(_cfg(refused_root), one_shot="hi", save_sessions=False)

    assert code == 2 and created == []
    assert "MinniCode refuses to work in" in capsys.readouterr().out


def test_load_config_refuses_a_refused_root(monkeypatch, refused_root):
    monkeypatch.chdir(refused_root)
    args = SimpleNamespace(backend_url=None, api_key=None, provider=None, model=None)
    with pytest.raises(SystemExit, match="MinniCode refuses to work in"):
        config_module.load_config(args)


# ------------------------------------------------------------- junctions


def _make_junction(link: str, target: str) -> bool:
    """Windows directory junction; POSIX symlink. False when unavailable."""
    import subprocess

    if os.name == "nt":
        subprocess.run(
            ["cmd", "/c", "mklink", "/J", link, target],
            capture_output=True,
            check=False,
        )
    else:
        try:
            os.symlink(target, link, target_is_directory=True)
        except OSError:
            return False
    return os.path.isdir(link)


def test_junction_inside_root_into_a_refused_folder_is_refused(tmp_path, isolated_home):
    """A directory junction planted inside an allowed root must not become a
    door into a refused folder. os.path.abspath only collapses ".." -- it does
    not resolve links -- so the REAL path is what gets judged."""
    root = tmp_path
    (isolated_home / "settings.json").write_text("HOME-CANARY")

    if not _make_junction(str(root / "escape"), str(isolated_home)):
        pytest.skip("cannot create junctions/symlinks in this environment")

    with pytest.raises(fs.ToolError, match="MinniCode's own home"):
        fs._resolve(str(root), "escape/settings.json")


def test_junction_inside_root_to_an_ordinary_folder_is_allowed(tmp_path):
    root = tmp_path
    outside = root.parent / "OUTSIDE"
    outside.mkdir(exist_ok=True)
    (outside / "secret.txt").write_text("data outside the root")

    if not _make_junction(str(root / "escape"), str(outside)):
        pytest.skip("cannot create junctions/symlinks in this environment")

    assert fs._resolve(str(root), "escape/secret.txt") == os.path.realpath(
        str(outside / "secret.txt")
    )


def test_root_that_is_a_junction_pointing_at_a_refused_folder_is_refused(tmp_path, isolated_home):
    """An ordinary-looking folder name must not bypass the guardrails when
    it is really a junction into a refused location (here: MinniCode's own
    home)."""
    fake_root = tmp_path.parent / "fake" / "project"
    fake_root.parent.mkdir(parents=True, exist_ok=True)

    if not _make_junction(str(fake_root), str(isolated_home)):
        pytest.skip("cannot create junctions/symlinks in this environment")

    assert not fs.root_is_allowed(str(fake_root))
    with pytest.raises(fs.ToolError, match="MinniCode refuses to work in"):
        fs._resolve(str(fake_root), "secret.txt")


def test_resolve_still_allows_normal_paths_inside_root(tmp_path):
    (tmp_path / "ok.txt").write_text("fine")
    resolved = fs._resolve(str(tmp_path), "ok.txt")
    assert resolved.endswith("ok.txt")


def test_the_install_folder_is_never_a_working_root(tmp_path, monkeypatch):
    # %LOCALAPPDATA%\MinniCode used to be accepted, so a session started there could edit
    # or delete MinniCode itself.
    local = tmp_path / "Local"
    (local / "MinniCode" / "sub").mkdir(parents=True)
    monkeypatch.setenv("LOCALAPPDATA", str(local))
    assert not fs.root_is_allowed(str(local / "MinniCode"))
    assert not fs.root_is_allowed(str(local / "MinniCode" / "sub"))
    assert fs.root_is_allowed(str(local / "MinniCodeProjects"))  # a sibling is fine


def test_the_running_exe_folder_is_never_a_working_root(tmp_path, monkeypatch):
    elsewhere = tmp_path / "tools" / "minni"
    elsewhere.mkdir(parents=True)
    monkeypatch.setattr(fs.sys, "frozen", True, raising=False)
    monkeypatch.setattr(fs.sys, "executable", str(elsewhere / "MinniCode.exe"))
    assert not fs.root_is_allowed(str(elsewhere))
    assert fs.root_is_allowed(str(tmp_path / "tools"))
