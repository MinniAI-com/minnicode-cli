"""A session sat in a folder that holds the project, the repository was in the project, and
git_commit said "not a git repository". The git tools find the one repository directly below
the root."""

import subprocess

import pytest

from minni_code.tools import EXECUTORS, PREVIEWS, git
from minni_code.tools.fs import ToolError


def _repo(folder):
    folder.mkdir(parents=True, exist_ok=True)
    for args in (
        ["init", "-q", "-b", "main"],
        ["config", "user.email", "t@example.com"],
        ["config", "user.name", "t"],
    ):
        subprocess.run(["git", *args], cwd=folder, check=True, capture_output=True)
    return folder


def _log(folder):
    done = subprocess.run(
        ["git", "log", "--name-only", "--format=%s"], cwd=folder, capture_output=True, text=True
    )
    return done.stdout


def test_a_commit_from_the_folder_above_lands_in_the_project(tmp_path):
    game = _repo(tmp_path / "Game")
    (game / "kart.py").write_text("x = 1\n", encoding="utf-8")
    (game / "notes.txt").write_text("n\n", encoding="utf-8")
    root = str(tmp_path)
    assert EXECUTORS["git_status"](root).startswith("(in the git repository Game/;")
    assert "kart.py" in EXECUTORS["git_status"](root)
    shown = PREVIEWS["git_commit"](root, message="Add kart", paths=["Game/kart.py"])
    assert shown.startswith("(in the git repository Game/;") and "paths: kart.py" in shown
    out = EXECUTORS["git_commit"](root, message="Add kart", paths=["Game/kart.py"])
    assert out.startswith("(in the git repository Game/;")
    log = _log(game)
    assert "Add kart" in log and "kart.py" in log and "notes.txt" not in log
    assert "notes.txt" in EXECUTORS["git_status"](root)


def test_a_branch_and_a_diff_from_the_folder_above(tmp_path):
    game = _repo(tmp_path / "Game")
    (game / "kart.py").write_text("x = 1\n", encoding="utf-8")
    root = str(tmp_path)
    EXECUTORS["git_commit"](root, message="first")
    (game / "kart.py").write_text("x = 2\n", encoding="utf-8")
    assert "+x = 2" in EXECUTORS["git_diff"](root, path="Game/kart.py")
    assert "+x = 2" in EXECUTORS["git_diff"](root)
    EXECUTORS["git_checkout_branch"](root, branch="feature/x")
    assert git._current_branch(str(game)) == "feature/x"


def test_a_root_that_is_a_repository_is_untouched(tmp_path):
    _repo(tmp_path)
    _repo(tmp_path / "Inner")
    (tmp_path / "a.txt").write_text("a\n", encoding="utf-8")
    assert git.repo_below(str(tmp_path)) == (str(tmp_path), "")
    assert not EXECUTORS["git_status"](str(tmp_path)).startswith("(in the git repository")


def test_a_folder_inside_a_repository_is_untouched(tmp_path):
    _repo(tmp_path)
    sub = tmp_path / "src"
    _repo(sub / "vendored")
    assert git.repo_below(str(sub)) == (str(sub), "")


def test_no_repository_anywhere_reads_as_before(tmp_path):
    (tmp_path / "Game").mkdir()
    assert EXECUTORS["git_status"](str(tmp_path)).startswith("(not a git repository")


def test_two_repositories_below_need_a_path_that_picks_one(tmp_path):
    one = _repo(tmp_path / "One")
    _repo(tmp_path / "Two")
    (one / "a.txt").write_text("a\n", encoding="utf-8")
    root = str(tmp_path)
    with pytest.raises(ToolError) as e:
        EXECUTORS["git_status"](root)
    assert "One, Two" in str(e.value) and "change_folder" in str(e.value)
    out = EXECUTORS["git_commit"](root, message="Add a", paths=["One/a.txt"])
    assert out.startswith("(in the git repository One/;")
    assert "a.txt" in _log(one)


def test_the_session_facts_name_the_repository_one_folder_down(tmp_path):
    """Asked to commit, a model read "(not a git repo)" in the session's facts,
    called no git tool, told the person the folder was no repository and saved that as a
    memory. The project one folder down was one, and the git tools would have used it."""
    from minni_code.core.config import Config
    from minni_code.memory import loader

    game = _repo(tmp_path / "Game")
    (game / "kart.py").write_text("x = 1\n", encoding="utf-8")
    EXECUTORS["git_commit"](str(tmp_path), message="first")
    (game / "kart.py").write_text("x = 2\n", encoding="utf-8")

    block = loader.environment_block(Config(provider="fake", model=None, root=str(tmp_path)))

    assert "branch: main (the git repository is Game/, in this folder)" in block
    assert "git: 1 changed" in block and "not a git repo" not in block


def test_the_session_facts_for_none_and_for_several(tmp_path):
    from minni_code.core.config import Config
    from minni_code.memory import loader

    cfg = Config(provider="fake", model=None, root=str(tmp_path))
    assert "branch: (not a git repo)" in loader.environment_block(cfg)
    _repo(tmp_path / "One")
    _repo(tmp_path / "Two")
    assert "several git repositories in this folder" in loader.environment_block(cfg)
