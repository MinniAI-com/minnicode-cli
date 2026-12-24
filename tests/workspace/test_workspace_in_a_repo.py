"""A workspace in a git repo is a warning, not a refusal, and the workspaces left behind are listed
(a workspace chosen inside a repo used to half work). The folder that holds the repo is offered;
people may still make workspaces where they please, with a warning; MinniCode's own files in a
workspace that was left may be removed later, from Desktop. Scratch folders only: never the real
profile."""

import io
import json
import os
import sys
from pathlib import Path

import pytest

from minni_code import workspace
from minni_code.cli import workspace_cli
from minni_code.core import config
from minni_code.workspace import WorkspaceError
from tests.cases import each_case


def repo(path, file=False):
    path.mkdir(parents=True, exist_ok=True)
    if file:  # a submodule's or a worktree's .git is a file naming the real one
        (path / ".git").write_text("gitdir: ../.git/modules/sub\n", encoding="utf-8")
    else:
        (path / ".git").mkdir()
    return path


@pytest.fixture
def chooser(tmp_path, monkeypatch):
    """No MINNICODE_WORKSPACE, a profile of its own, a home in use with settings, and every
    permission change recorded instead of made."""
    monkeypatch.delenv(workspace.ENV, raising=False)
    profile = tmp_path / "profile"
    profile.mkdir()
    monkeypatch.setattr(workspace.Path, "home", lambda: profile)
    monkeypatch.setattr(workspace, "default_path", lambda: tmp_path / "Default")
    home = tmp_path / "oldws" / ".minni_code"
    home.mkdir(parents=True)
    (home / "config.json").write_text('{"provider": "claude"}', encoding="utf-8")
    monkeypatch.setattr(config, "USER_CONFIG_DIR", home)
    monkeypatch.setattr(config, "harden_acl", lambda p: True)
    return home


def _biggy(tmp_path):
    return repo(tmp_path / "Projects" / "BiggyTakesOnTheWorld")


def _nothing_written(tmp_path, chosen):
    assert not workspace._pointer().exists()
    assert not workspace._past_file().exists()
    assert not (chosen / workspace.HOME_NAME).exists()


# --- the warning -------------------------------------------------------------------------------


def _case_test_a_folder_in_a_repo_is_warned_about_with_the_folder_that_holds_it(
    chooser, tmp_path, where
):
    biggy = _biggy(tmp_path)
    projects = (tmp_path / "Projects").resolve()
    sprites = biggy / "assets" / "sprites"
    sprites.mkdir(parents=True)
    repo(biggy / "libs" / "engine", file=True)
    chosen, said = {
        "top": (biggy, "BiggyTakesOnTheWorld is a git repo"),
        "inside": (
            sprites,
            f"{Path('assets') / 'sprites'} is inside the git repo BiggyTakesOnTheWorld",
        ),
        # A submodule inside the repo goes above the outer repo, not to the outer repo's folders.
        "submodule": (
            biggy / "libs" / "engine" / "src",
            f"{Path('libs') / 'engine' / 'src'} is inside the git repo BiggyTakesOnTheWorld",
        ),
        # Not made yet: judged from the disk above it, and still not made.
        "missing": (
            biggy / "new" / "deeper",
            f"{Path('new') / 'deeper'} is inside the git repo BiggyTakesOnTheWorld",
        ),
    }[where]
    with pytest.raises(WorkspaceError) as warned:
        workspace.choose(str(chosen))
    assert str(warned.value) == (
        f"{said}, so it can't hold the workspace: its own folders would become projects and "
        f"MinniCode's files would sit inside it. Use {projects} instead, where it opens as a "
        "project."
    )
    assert warned.value.suggest == projects
    assert warned.value.confirm == chosen.resolve()
    _nothing_written(tmp_path, chosen)
    if where == "missing":
        assert not (biggy / "new").exists()


def test_a_folder_in_a_repo_is_warned_about_with_the_folder_that_holds_it(chooser, tmp_path):
    each_case(
        _case_test_a_folder_in_a_repo_is_warned_about_with_the_folder_that_holds_it,
        "where",
        ["top", "inside", "submodule", "missing"],
        chooser=chooser,
        tmp_path=tmp_path,
    )


def test_a_repo_at_a_drive_root_offers_the_usual_fallback_to_move_it_into(
    chooser, tmp_path, monkeypatch
):
    biggy = _biggy(tmp_path)
    sprites = biggy / "assets" / "sprites"
    sprites.mkdir(parents=True)
    fallback = (Path(biggy.anchor) / "MinniCode").resolve()
    # D:\BiggyTakesOnTheWorld: the folder holding it is a drive, which is never a workspace.
    monkeypatch.setattr(workspace, "could_be", lambda f: Path(f).resolve() == fallback)
    with pytest.raises(WorkspaceError) as warned:
        workspace.choose(str(sprites))
    text = str(warned.value)
    assert text.endswith(f"Use {fallback} instead, then move or import the repo into it.")
    assert warned.value.suggest == fallback and warned.value.confirm == sprites.resolve()
    # Nowhere that would work: the warning says so, and the folder may still be confirmed.
    monkeypatch.setattr(workspace, "could_be", lambda f: False)
    with pytest.raises(WorkspaceError) as bare:
        workspace.choose(str(sprites))
    assert str(bare.value).endswith("Pick a folder outside it.")
    assert bare.value.suggest is None and bare.value.confirm == sprites.resolve()
    _nothing_written(tmp_path, sprites)


def test_a_repo_whose_folder_is_the_workspace_already_says_so(chooser, tmp_path):
    biggy = _biggy(tmp_path)
    workspace.set_path(str(tmp_path / "Projects"))
    with pytest.raises(WorkspaceError) as warned:
        workspace.choose(str(biggy / "assets"))
    assert f"{(tmp_path / 'Projects').resolve()} is your workspace already" in str(warned.value)
    assert warned.value.suggest is None and warned.value.confirm is not None


def test_a_folder_in_no_repo_is_not_warned_about(chooser, tmp_path):
    plain = tmp_path / "Projects" / "Plain"
    plain.mkdir(parents=True)
    chosen, _ = workspace.choose(str(plain))
    assert chosen == plain.resolve()


# --- going ahead anyway ---------------------------------------------------------------------


def test_the_confirm_chooses_it_as_any_folder(chooser, tmp_path):
    sprites = _biggy(tmp_path) / "assets" / "sprites"
    sprites.mkdir(parents=True)
    chosen, note = workspace.choose(str(sprites), anyway=True)
    assert chosen == sprites.resolve() and workspace.path() == sprites.resolve()
    assert (sprites / workspace.HOME_NAME / "config.json").is_file()  # the home copy
    assert str(chooser) in note
    remembered = json.loads(workspace._past_file().read_text(encoding="utf-8"))["workspaces"]
    assert str(sprites.resolve()) in remembered


def _case_test_the_confirm_never_goes_past_a_refusal(chooser, tmp_path, monkeypatch, where):
    from minni_code.tools import fs

    biggy = _biggy(tmp_path)
    inside = biggy / "picked"
    inside.mkdir()
    target = str(inside)
    if where == "drive":
        target = tmp_path.anchor
    elif where == "profile":
        target = os.path.expanduser("~")  # the real profile: refused before anything is made
        assert not fs.root_is_allowed(target)
    elif where == "dot":
        target = str(biggy / ".hidden")
    elif where == "network":
        target = "\\\\server\\share\\Biggy" if os.name == "nt" else target
        if os.name != "nt":
            monkeypatch.setattr(fs, "refused_location", lambda p: "a device or network path")
    elif where == "system":
        monkeypatch.setattr(fs, "refused_location", lambda p: fs.SYSTEM_FOLDER)
    elif where == "credentials":
        monkeypatch.setattr(fs, "refused_location", lambda p: "your .ssh credential folder")
    elif where == "minnicode":
        monkeypatch.setattr(
            fs, "refused_location", lambda p: "the folder MinniCode is installed in"
        )
    elif where == "theirs":
        monkeypatch.setattr(workspace, "owned", lambda p: False)
    elif where == "variable":
        monkeypatch.setenv(workspace.ENV, str(tmp_path / "rig"))
    with pytest.raises(WorkspaceError) as refused:
        workspace.choose(target, anyway=True)
    assert refused.value.confirm is None, f"{where} was offered as a warning"
    assert "so it can't hold the workspace" not in str(refused.value)
    assert not workspace._pointer().exists()
    assert not (inside / workspace.HOME_NAME).exists()


def test_the_confirm_never_goes_past_a_refusal(chooser, tmp_path, monkeypatch):
    each_case(
        _case_test_the_confirm_never_goes_past_a_refusal,
        "where",
        [
            "drive",
            "profile",
            "dot",
            "network",
            "system",
            "credentials",
            "minnicode",
            "theirs",
            "variable",
        ],
        chooser=chooser,
        tmp_path=tmp_path,
        monkeypatch=monkeypatch,
    )


def test_another_account_s_folder_in_a_repo_is_refused_before_any_warning(
    chooser, tmp_path, monkeypatch
):
    sprites = _biggy(tmp_path) / "assets"
    sprites.mkdir()
    monkeypatch.setattr(workspace, "owned", lambda p: False)
    with pytest.raises(WorkspaceError, match="another account") as refused:
        workspace.choose(str(sprites))
    assert refused.value.confirm is None


# --- the protocol ---------------------------------------------------------------------------


# --- the workspaces this computer has used ---------------------------------------------------


def test_each_chosen_workspace_is_remembered_and_listed_once_left(chooser, tmp_path):
    first = tmp_path / "First"
    second = tmp_path / "Second"
    first.mkdir()
    second.mkdir()
    workspace.choose(str(first))
    assert [p.path for p in workspace.past()] == []  # the current one is never listed
    workspace.choose(str(second))
    listed = workspace.past()
    assert [p.path for p in listed] == [first.resolve()]
    assert listed[0].home == first.resolve() / workspace.HOME_NAME and listed[0].owned is True


def test_the_list_seeds_the_old_profile_home_and_the_default_workspace(
    chooser, tmp_path, monkeypatch
):
    monkeypatch.delenv("MINNI_CODE_HOME")  # a named home seeds nothing
    profile = tmp_path / "profile"
    (profile / workspace.HOME_NAME).mkdir()
    (tmp_path / "Default" / workspace.HOME_NAME).mkdir(parents=True)
    current = tmp_path / "Current"
    (current / workspace.HOME_NAME).mkdir(parents=True)
    workspace.set_path(str(current))
    monkeypatch.setattr(config, "USER_CONFIG_DIR", current / workspace.HOME_NAME)
    assert sorted(str(p.path) for p in workspace.past()) == sorted(
        [str(tmp_path / "Default"), str(profile)]
    )


def test_the_home_in_use_a_link_and_a_folder_without_a_home_are_not_listed(
    chooser, tmp_path, monkeypatch
):
    used = tmp_path / "Used"
    (used / workspace.HOME_NAME).mkdir(parents=True)
    empty = tmp_path / "Empty"
    empty.mkdir()
    linked = tmp_path / "Linked"
    linked.mkdir()
    target = tmp_path / "elsewhere"
    target.mkdir()
    try:
        os.symlink(target, linked / workspace.HOME_NAME, target_is_directory=True)
    except OSError:
        linked = None  # no symlinks without Developer Mode on Windows
    workspace._write_past([str(used), str(empty)] + ([str(linked)] if linked else []))
    monkeypatch.setattr(config, "USER_CONFIG_DIR", used / workspace.HOME_NAME)
    assert workspace.past() == []
    monkeypatch.setattr(workspace, "owned", lambda p: False)
    monkeypatch.setattr(config, "USER_CONFIG_DIR", chooser)
    assert [(p.path, p.owned) for p in workspace.past()] == [(used, False)]


def test_forget_drops_a_folder_only_once_its_home_is_gone(chooser, tmp_path):
    left = tmp_path / "Left"
    (left / workspace.HOME_NAME).mkdir(parents=True)
    other = tmp_path / "Other"
    workspace._write_past([str(left), str(other)])
    assert workspace.forget(str(left)) is False  # its home is still there: kept
    assert workspace._read_past() == [str(left), str(other)]
    (left / workspace.HOME_NAME).rmdir()
    assert workspace.forget(str(left)) is True
    assert workspace._read_past() == [str(other)]
    assert left.is_dir()  # the list never deletes anything


# --- the terminal ---------------------------------------------------------------------------


class _Tty(io.StringIO):
    def isatty(self):
        return True


def test_the_cli_warns_and_takes_anyway_when_not_interactive(chooser, tmp_path, capsys):
    biggy = _biggy(tmp_path)
    assert workspace_cli.run(["workspace", str(biggy)]) == 2
    err = capsys.readouterr().err
    assert "BiggyTakesOnTheWorld is a git repo" in err
    assert f'Try: minnicode workspace "{(tmp_path / "Projects").resolve()}"' in err
    assert f'minnicode workspace "{biggy.resolve()}" --anyway' in err
    assert not workspace._pointer().exists()
    assert workspace_cli.run(["workspace", str(biggy), "--anyway"]) == 0
    assert f"The workspace is now {biggy.resolve()}" in capsys.readouterr().out
    assert workspace.path() == biggy.resolve()


def _case_test_the_cli_asks_and_enter_is_no(chooser, tmp_path, monkeypatch, capsys, answer):
    biggy = _biggy(tmp_path)
    monkeypatch.setattr(sys, "stdin", _Tty())
    asked = []
    monkeypatch.setattr("builtins.input", lambda q: asked.append(q) or answer)
    code = workspace_cli.run(["workspace", str(biggy)])
    assert asked == ["Use it anyway? [y/N] "]
    if answer == "y":
        assert code == 0 and workspace.path() == biggy.resolve()
    else:
        assert code == 1 and not workspace._pointer().exists()
        assert "The workspace stays as it was." in capsys.readouterr().out


def test_the_cli_asks_and_enter_is_no(chooser, tmp_path, monkeypatch, capsys):
    each_case(
        _case_test_the_cli_asks_and_enter_is_no,
        "answer",
        ["y", "", "n"],
        chooser=chooser,
        tmp_path=tmp_path,
        monkeypatch=monkeypatch,
        capsys=capsys,
    )


def test_the_cli_lists_past_workspaces_and_removes_nothing(chooser, tmp_path, capsys):
    left = tmp_path / "Left"
    (left / workspace.HOME_NAME).mkdir(parents=True)
    workspace._write_past([str(left)])
    assert workspace_cli.run(["workspace"]) == 0
    out = capsys.readouterr().out
    assert workspace_cli.PAST_HEAD in out and str(left / ".minni_code") in out
    assert "Settings > Workspace" in out
    assert (left / workspace.HOME_NAME).is_dir()
