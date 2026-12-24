"""The user chooses the workspace: any folder of theirs, such as C:\\Apps, with every git repo in it
a project where it is, nested ones included, and nothing moved."""

import json
import os

import pytest

from minni_code import workspace
from minni_code.cli import workspace_cli
from minni_code.core import config
from minni_code.tools.fs import root_is_allowed
from minni_code.workspace import WorkspaceError
from tests.cases import each_case


def repo(path):
    path.mkdir(parents=True)
    (path / ".git").mkdir()
    return path


@pytest.fixture
def apps(tmp_path, monkeypatch):
    """A folder like C:\\Apps: repos at the top, grouped in folders, and plain folders."""
    top = tmp_path / "Apps"
    repo(top / "Jarvis")
    repo(top / "Org" / "MinniCode")
    repo(top / "Company" / "docs-site")
    repo(top / "Python&ShellApps" / "PythonApps")
    repo(top / "Games" / "deep" / "Shooter")
    repo(top / "Games" / "deep" / "too" / "Hidden")  # 4 down: past MAX_DEPTH
    repo(top / "Jarvis" / "vendor" / "lib")  # a repo inside a repo is that repo's
    (top / "Notes").mkdir()
    (top / "Notes" / "todo.txt").write_text("x", encoding="utf-8")
    (top / ".claude").mkdir()
    repo(top / "Org" / "node_modules" / "pkg")
    monkeypatch.setenv(workspace.ENV, str(top))
    return top


def test_nested_repos_are_projects_named_by_their_path(apps):
    names = sorted(p.name for p in workspace.projects())
    assert names == [
        "Company/docs-site",
        "Games/deep/Shooter",
        "Jarvis",
        "Notes",
        "Org/MinniCode",
        "Python&ShellApps/PythonApps",
    ]
    found = workspace.find("Org/MinniCode")
    assert found is not None and found.path == apps / "Org" / "MinniCode"


def test_a_folder_name_finds_its_project_when_only_one_has_it(apps):
    assert workspace.find("minnicode").path == apps / "Org" / "MinniCode"
    assert workspace.find("Company\\docs-site").path == apps / "Company" / "docs-site"
    repo(apps / "Games" / "MinniCode")
    assert workspace.find("MinniCode") is None  # two of them: the path is needed


def test_project_for_is_the_repo_holding_the_folder(apps):
    inner = apps / "Org" / "MinniCode" / "src" / "deep"
    inner.mkdir(parents=True)
    assert workspace.project_for(str(inner)) == apps / "Org" / "MinniCode"
    assert workspace.project_for(str(apps / "Jarvis" / "vendor" / "lib")) == apps / "Jarvis"
    assert workspace.project_for(str(apps / "Notes")) == apps / "Notes"


def test_a_folder_that_groups_repos_opens_as_itself_but_is_not_listed(apps):
    # It used to be impossible to open; the list still shows only its repos.
    assert workspace.project_for(str(apps / "Org")) == apps / "Org"
    assert workspace.project_for(str(apps / "Games" / "deep")) == apps / "Games" / "deep"
    assert "Org" not in [p.name for p in workspace.projects()]
    assert workspace.project_for(str(apps / ".claude")) is None
    assert workspace.project_for(str(apps)) is None


def test_a_repo_with_no_git_folder_yet_is_its_top_folder_as_before(apps):
    (apps / "Fresh" / "src").mkdir(parents=True)
    assert workspace.project_for(str(apps / "Fresh" / "src")) == apps / "Fresh"


@pytest.fixture
def chooser(tmp_path, monkeypatch):
    """No MINNICODE_WORKSPACE (it would win), a profile of its own, a home in use, and every
    permission change recorded instead of made."""
    monkeypatch.delenv(workspace.ENV, raising=False)
    profile = tmp_path / "profile"
    profile.mkdir()
    monkeypatch.setattr(workspace.Path, "home", lambda: profile)
    home = tmp_path / "oldws" / ".minni_code"
    home.mkdir(parents=True)
    (home / "config.json").write_text('{"provider": "claude"}', encoding="utf-8")
    (home / "sessions").mkdir()
    (home / "sessions" / "s1.json").write_text("{}", encoding="utf-8")
    monkeypatch.setattr(config, "USER_CONFIG_DIR", home)
    hardened = []
    monkeypatch.setattr(config, "harden_acl", lambda p: hardened.append(str(p)) or True)
    return home, hardened


def test_choosing_a_folder_of_repos_moves_nothing_and_copies_the_home(chooser, tmp_path):
    home, hardened = chooser
    apps = tmp_path / "Apps"
    repo(apps / "Org" / "MinniCode")
    chosen, note = workspace.choose(str(apps))
    assert chosen == apps.resolve()
    assert workspace.path() == apps.resolve()
    assert (apps / "Org" / "MinniCode" / ".git").is_dir()  # still where it was
    copied = apps / ".minni_code"
    assert json.loads((copied / "config.json").read_text(encoding="utf-8")) == {
        "provider": "claude"
    }
    assert (copied / "sessions" / "s1.json").is_file()
    assert (home / "config.json").is_file()  # the old one stays
    assert str(home) in note
    # The user's own folder keeps its permissions; only the copied home is made owner-only.
    assert hardened == [str(copied)]


def test_a_new_empty_folder_is_made_owner_only(chooser, tmp_path):
    _, hardened = chooser
    fresh = tmp_path / "Brand" / "New"
    workspace.choose(str(fresh))
    assert fresh.is_dir()
    assert hardened[0] == str(fresh.resolve())


def test_a_home_already_there_is_kept(chooser, tmp_path):
    _, _ = chooser
    apps = tmp_path / "Apps"
    (apps / ".minni_code").mkdir(parents=True)
    (apps / ".minni_code" / "config.json").write_text("{}", encoding="utf-8")
    _, note = workspace.choose(str(apps))
    assert note == ""
    assert (apps / ".minni_code" / "config.json").read_text(encoding="utf-8") == "{}"


def _browser_profile(home):
    """Desktop's Chromium profile in the home, as the running app leaves it."""
    profile = home.joinpath(*workspace.BROWSER_PROFILE)
    (profile / "Network").mkdir(parents=True)
    (profile / "Network" / "Cookies").write_text("c", encoding="utf-8")
    (profile / "Local Storage" / "leveldb").mkdir(parents=True)
    (profile / "Local Storage" / "leveldb" / "000003.log").write_text("prefs", encoding="utf-8")
    (profile / "Local Storage" / "leveldb" / "LOCK").write_text("", encoding="utf-8")
    (profile / "Cache" / "Cache_Data").mkdir(parents=True)
    (profile / "Cache" / "Cache_Data" / "data_0").write_text("big", encoding="utf-8")
    (profile / "lockfile").write_text("", encoding="utf-8")
    return profile


def _busy(*names):
    """A copy function that fails, as Windows does, on a file another program holds open."""
    real = workspace._copy_file

    def copy(src, dst):
        if os.path.basename(src) in names:
            raise PermissionError(32, "[WinError 32] The process cannot access the file")
        return real(src, dst)

    return copy


def test_a_browser_file_the_running_app_holds_stays_behind_with_a_note(
    chooser, tmp_path, monkeypatch
):
    # Desktop holds Network\Cookies open, so choosing a workspace from Desktop
    # failed every time with WinError 32 and changed nothing.
    home, _ = chooser
    _browser_profile(home)
    monkeypatch.setattr(workspace, "_copy_file", _busy("Cookies"))
    target = tmp_path / "NewWs"
    chosen, note = workspace.choose(str(target))
    assert workspace.path() == chosen
    copied = target / ".minni_code"
    assert (copied / "config.json").is_file()
    assert (copied / "sessions" / "s1.json").is_file()
    profile = copied.joinpath(*workspace.BROWSER_PROFILE)
    assert (profile / "Local Storage" / "leveldb" / "000003.log").is_file()  # Desktop's prefs
    assert not (profile / "Network" / "Cookies").exists()
    assert workspace.LEFT_BEHIND.format(n=1) in note


def test_the_browser_caches_and_lock_files_are_not_copied(chooser, tmp_path):
    home, _ = chooser
    _browser_profile(home)
    (home / "config.json.lock").write_text("", encoding="utf-8")
    target = tmp_path / "NewWs"
    _, note = workspace.choose(str(target))
    copied = target / ".minni_code"
    profile = copied.joinpath(*workspace.BROWSER_PROFILE)
    assert not (profile / "Cache").exists()
    assert not (profile / "lockfile").exists()
    assert not (profile / "Local Storage" / "leveldb" / "LOCK").exists()
    assert not (copied / "config.json.lock").exists()
    assert (profile / "Network" / "Cookies").is_file()
    assert "stay behind" not in note


def test_a_busy_settings_file_undoes_the_copy_and_says_which_in_plain_words(
    chooser, tmp_path, monkeypatch
):
    home, _ = chooser
    monkeypatch.setattr(workspace, "_copy_file", _busy("s1.json"))
    before = workspace.path()
    target = tmp_path / "NewWs"
    with pytest.raises(WorkspaceError) as refused:
        workspace.choose(str(target))
    text = str(refused.value)
    assert os.path.join("sessions", "s1.json") in text
    assert "open in another program" in text and "Nothing changed." in text
    assert "WinError" not in text and "[(" not in text
    assert not (target / ".minni_code").exists()
    assert workspace.path() == before


def test_ensure_leaves_an_existing_folder_s_permissions_alone(chooser, tmp_path):
    _, hardened = chooser
    apps = tmp_path / "Apps"
    repo(apps / "Jarvis")
    workspace.set_path(str(apps))
    workspace.ensure()
    assert hardened == []


def _case_test_choose_refuses_what_cannot_be_a_workspace(chooser, tmp_path, where):
    target = {
        "drive": tmp_path.anchor,
        "profile": os.path.expanduser("~"),  # the real profile: refused before anything is made
        "dot": str(tmp_path / ".hidden"),
    }[where]
    if where == "profile":
        assert not root_is_allowed(target)  # else choose would act on the real profile
    with pytest.raises(WorkspaceError, match="cannot be the workspace") as refused:
        workspace.choose(target)
    assert not (tmp_path / "profile" / workspace.POINTER_NAME).exists()
    why = {
        "drive": "a whole drive, and MinniCode needs a folder on it",
        "profile": "your profile folder, which holds your app data and keys",
        "dot": "hidden settings folders",
    }[where]
    assert why in str(refused.value)


def test_choose_refuses_what_cannot_be_a_workspace(chooser, tmp_path):
    each_case(
        _case_test_choose_refuses_what_cannot_be_a_workspace,
        "where",
        ["drive", "profile", "dot"],
        chooser=chooser,
        tmp_path=tmp_path,
    )


def test_the_environment_variable_wins_so_choosing_says_so(chooser, tmp_path, monkeypatch):
    monkeypatch.setenv(workspace.ENV, str(tmp_path / "rig"))
    with pytest.raises(WorkspaceError, match=workspace.ENV):
        workspace.choose(str(tmp_path / "Apps"))


def test_the_cli_shows_and_chooses(chooser, tmp_path, capsys):
    assert workspace_cli.run(["workspace"]) == 0
    assert "minnicode workspace <folder>" in capsys.readouterr().out
    apps = tmp_path / "Apps"
    repo(apps / "Jarvis")
    assert workspace_cli.run(["workspace", str(apps)]) == 0
    out = capsys.readouterr().out
    assert f"The workspace is now {apps.resolve()}" in out and "Run minnicode again." in out
    assert workspace_cli.run(["workspace", tmp_path.anchor]) == 2


# --- each refusal its own reason, and a folder offered instead -------------------


def test_a_dot_folder_offers_its_parent(chooser, tmp_path):
    with pytest.raises(WorkspaceError) as refused:
        workspace.choose(str(tmp_path / "Apps" / ".config"))
    assert refused.value.suggest == (tmp_path / "Apps").resolve()
    assert not (tmp_path / "Apps").exists()  # judged, never made


def test_the_profile_offers_minnicode_in_it(chooser, tmp_path, monkeypatch):
    profile = tmp_path / "profile"
    monkeypatch.setattr(os.path, "expanduser", lambda p: str(profile) if p == "~" else p)
    with pytest.raises(WorkspaceError, match="your profile folder") as refused:
        workspace.choose(str(profile))
    assert refused.value.suggest == (profile / "MinniCode").resolve()
    assert not (profile / "MinniCode").exists()


def _case_test_each_refused_place_says_its_own_reason(chooser, tmp_path, monkeypatch, where):
    from minni_code.tools import fs

    target = tmp_path / "picked"
    target.mkdir()
    said, why = {
        "system": (fs.SYSTEM_FOLDER, "never works in Windows or program folders"),
        "home": ("MinniCode's own home (settings, sessions and keys)", "MinniCode's own folder"),
        "install": ("the folder MinniCode is installed in", "MinniCode's own folder"),
        "credentials": ("your .ssh credential folder", "your .ssh credential folder, which"),
        "network": ("a device or network path", "only in folders on this computer"),
    }[where]
    monkeypatch.setattr(fs, "refused_location", lambda p: said)
    with pytest.raises(WorkspaceError) as refused:
        workspace.choose(str(target))
    assert why in str(refused.value)
    if where == "network":
        assert refused.value.suggest is None
    else:
        assert refused.value.suggest is None or refused.value.suggest.name == "MinniCode"


def test_each_refused_place_says_its_own_reason(chooser, tmp_path, monkeypatch):
    each_case(
        _case_test_each_refused_place_says_its_own_reason,
        "where",
        ["system", "home", "install", "credentials", "network"],
        chooser=chooser,
        tmp_path=tmp_path,
        monkeypatch=monkeypatch,
    )


def test_a_suggestion_is_offered_only_when_it_would_work(chooser, tmp_path, monkeypatch):
    profile = tmp_path / "profile"
    monkeypatch.setattr(workspace, "default_path", lambda: tmp_path / "Default")
    # The suggestion is the workspace already: nothing to offer.
    workspace.set_path(str(tmp_path / "Default"))
    assert not workspace.could_be(tmp_path / "Default")
    # Another account's folder never is.
    (profile / "MinniCode").mkdir()
    monkeypatch.setattr(workspace, "owned", lambda p: False)
    assert not workspace.could_be(profile / "MinniCode")
    monkeypatch.setattr(workspace, "owned", lambda p: True)
    assert workspace.could_be(profile / "MinniCode")
    # A folder that can be made is offered and still not made.
    assert workspace.could_be(tmp_path / "New" / "Deeper")
    assert not (tmp_path / "New").exists()


def test_another_account_s_folder_says_so_and_offers_your_own(chooser, tmp_path, monkeypatch):
    theirs = tmp_path / "Theirs"
    theirs.mkdir()
    monkeypatch.setattr(workspace, "owned", lambda p: os.path.realpath(p) != str(theirs.resolve()))
    with pytest.raises(WorkspaceError, match="another account on this computer made it") as e:
        workspace.choose(str(theirs))
    assert e.value.suggest == (tmp_path / "profile" / "MinniCode").resolve()


def test_a_folder_that_cannot_be_made_gives_the_plain_cause(chooser, tmp_path, monkeypatch):
    def denied(self, *a, **k):
        raise PermissionError(13, "Access is denied", str(self))

    monkeypatch.setattr(workspace.Path, "mkdir", denied)
    with pytest.raises(WorkspaceError) as refused:
        workspace.choose(str(tmp_path / "Locked"))
    text = str(refused.value)
    assert "you do not have permission to make a folder there" in text
    assert "WinError" not in text and "Errno" not in text


def test_the_variable_set_names_it_and_offers_nothing(chooser, tmp_path, monkeypatch):
    monkeypatch.setenv(workspace.ENV, str(tmp_path / "rig"))
    with pytest.raises(WorkspaceError) as refused:
        workspace.choose(str(tmp_path / "Apps"))
    assert str(refused.value) == workspace.ENV_SET and refused.value.suggest is None


def test_the_cli_prints_the_reason_and_what_to_try(chooser, tmp_path, capsys):
    assert workspace_cli.run(["workspace", str(tmp_path / "Apps" / ".config")]) == 2
    err = capsys.readouterr().err
    assert "hidden settings folders" in err
    assert f'Try: minnicode workspace "{(tmp_path / "Apps").resolve()}"' in err


def test_the_cli_says_already_and_asks_for_no_restart(chooser, tmp_path, capsys):
    apps = tmp_path / "Apps"
    apps.mkdir()
    assert workspace_cli.run(["workspace", str(apps)]) == 0
    capsys.readouterr()
    assert workspace_cli.run(["workspace", str(apps)]) == 0
    out = capsys.readouterr().out
    assert workspace.ALREADY in out and "Run minnicode again" not in out
