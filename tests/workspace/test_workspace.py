"""The workspace: one folder, projects inside it,
and `minnicode` typed anywhere leading back to it."""

import json
import os
import subprocess
import sys

import pytest

from minni_code import __main__ as entry
from minni_code import workspace
from minni_code.cli import workspace_cli
from minni_code.core import config
from minni_code.workspace import WorkspaceError
from tests.cases import each_case


@pytest.fixture
def ws(tmp_path, monkeypatch):
    top = tmp_path / "MinniCode"
    top.mkdir()
    monkeypatch.setenv(workspace.ENV, str(top))
    monkeypatch.delenv(workspace.ANY_ROOT_ENV, raising=False)
    monkeypatch.delenv("MINNI_FLEET_CHILD", raising=False)
    monkeypatch.delenv("MINNI_RUN_PARENT", raising=False)
    return top


@pytest.fixture
def ruled(ws, tmp_path, monkeypatch):
    """The rule on: no MINNI_CODE_HOME, and a profile with no old home."""
    monkeypatch.delenv("MINNI_CODE_HOME", raising=False)
    monkeypatch.setattr(workspace.Path, "home", lambda: tmp_path / "profile")
    (tmp_path / "profile").mkdir()
    return ws


def git(path, *args):
    return subprocess.run(
        ["git", "-c", "user.email=t@t", "-c", "user.name=t", *args],
        cwd=path,
        capture_output=True,
        text=True,
        check=True,
    )


def repo_at(path):
    path.mkdir()
    (path / "a.txt").write_text("a\n", encoding="utf-8")
    git(path, "init", "-q")
    git(path, "add", "a.txt")
    git(path, "commit", "-qm", "first")
    return path


# --- where it is


def test_the_default_workspace(monkeypatch, tmp_path):
    monkeypatch.delenv(workspace.ENV, raising=False)
    monkeypatch.delenv("MINNI_CODE_HOME", raising=False)  # a named home has its own workspace
    monkeypatch.setattr(workspace.Path, "home", lambda: tmp_path)
    assert workspace.path().name == "MinniCode"
    if os.name == "nt":
        assert str(workspace.path()).endswith(":\\MinniCode")


def test_the_pointer_names_the_workspace_because_config_lives_inside_it(monkeypatch, tmp_path):
    monkeypatch.delenv(workspace.ENV, raising=False)
    monkeypatch.delenv("MINNI_CODE_HOME", raising=False)  # a named home has its own workspace
    monkeypatch.setattr(workspace.Path, "home", lambda: tmp_path)
    chosen = workspace.set_path(str(tmp_path / "Elsewhere"))
    assert workspace.path() == chosen


def test_the_environment_beats_the_pointer(monkeypatch, tmp_path):
    monkeypatch.setattr(workspace.Path, "home", lambda: tmp_path)
    workspace.set_path(str(tmp_path / "Elsewhere"))
    monkeypatch.setenv(workspace.ENV, str(tmp_path / "Named"))
    assert workspace.path() == tmp_path / "Named"


def test_ensure_falls_back_to_the_profile_when_the_default_cannot_be_made(monkeypatch, tmp_path):
    monkeypatch.delenv(workspace.ENV, raising=False)
    monkeypatch.delenv("MINNI_CODE_HOME", raising=False)  # a named home has its own workspace
    monkeypatch.setattr(workspace.Path, "home", lambda: tmp_path)
    blocker = tmp_path / "file"
    blocker.write_text("x", encoding="utf-8")
    monkeypatch.setattr(workspace, "default_path", lambda: blocker / "MinniCode")
    target, fell_back = workspace.ensure()
    assert fell_back and target == tmp_path / "MinniCode" and target.is_dir()
    assert workspace.path() == target


def test_a_workspace_the_user_named_is_never_replaced(monkeypatch, tmp_path):
    blocker = tmp_path / "file"
    blocker.write_text("x", encoding="utf-8")
    monkeypatch.setenv(workspace.ENV, str(blocker / "MinniCode"))
    with pytest.raises(WorkspaceError):
        workspace.ensure()


def test_the_home_is_under_the_workspace(ruled):
    assert config.user_home_dir() == ruled / ".minni_code"


def test_the_old_home_stays_in_use_until_it_is_moved(ruled, tmp_path):
    (tmp_path / "profile" / ".minni_code").mkdir()
    assert config.user_home_dir() == tmp_path / "profile" / ".minni_code"
    assert workspace.move_legacy_home() == "moved"
    assert config.user_home_dir() == ruled / ".minni_code"


def test_minni_code_home_still_wins(ws, monkeypatch, tmp_path):
    monkeypatch.setenv("MINNI_CODE_HOME", str(tmp_path / "mine"))
    assert config.user_home_dir() == tmp_path / "mine"


# --- which folder is a project


def test_project_for(ws, tmp_path):
    (ws / "App" / "src").mkdir(parents=True)
    (ws / ".minni_code").mkdir()
    assert workspace.project_for(str(ws / "App" / "src"), ws) == ws / "App"
    assert workspace.project_for(str(ws / "App"), ws) == ws / "App"
    assert workspace.project_for(str(ws), ws) is None
    assert workspace.project_for(str(ws / ".minni_code"), ws) is None
    assert workspace.project_for(str(tmp_path), ws) is None


with open(
    os.path.join(os.path.dirname(os.path.dirname(__file__)), "fixtures", "workspace_folders.json"),
    encoding="utf-8",
) as f:
    FOLDERS = json.load(f)


def _lay_folders(ws):
    for rel in FOLDERS["repos"]:
        (ws / rel / ".git").mkdir(parents=True)
    for rel in FOLDERS["folders"]:
        (ws / rel).mkdir(parents=True, exist_ok=True)


def _case_test_any_folder_in_the_workspace_opens_in_a_project(ws, case):
    _lay_folders(ws)
    opened = ws / case["opened"] if case["opened"] else ws
    found = workspace.project_for(str(opened), ws)
    want = None if case["project"] is None else ws / case["project"]
    assert found == want, f"{case['opened']!r} -> {found}, wanted {want}"


def test_any_folder_in_the_workspace_opens_in_a_project(ws):
    """A plain folder beside repos could not be opened;
    shared/workspace.ts inWorkspace said yes and serve said "Import it first"."""
    each_case(
        _case_test_any_folder_in_the_workspace_opens_in_a_project,
        "case",
        FOLDERS["cases"],
        ws=ws,
    )


def test_the_list_still_shows_only_the_repos_of_a_folder_that_groups_them(ws):
    _lay_folders(ws)
    names = {p.name for p in workspace.projects(ws)}
    assert {"Learning", "Solo", "Work/app", "video/app"} <= names
    assert not names & {"Work", "video", "Work/plain", "video/assets"}


def test_a_folder_that_groups_repos_keeps_its_agents_md_read_only(ws):
    _lay_folders(ws)
    (ws / "Work" / "AGENTS.md").write_text("# notes about these repos\n", encoding="utf-8")
    (ws / "Learning" / "AGENTS.md").write_text("# learning\n", encoding="utf-8")
    assert workspace.holds_repos(ws / "Work")
    assert config._memory_file_for(str(ws / "Work"), None) == "MINNI.md"
    assert config._memory_file_for(str(ws / "Learning"), None) == "AGENTS.md"  # as before


def test_a_folder_with_a_longer_name_is_not_inside_the_workspace(ws, tmp_path):
    sibling = tmp_path / "MinniCodeOther"
    sibling.mkdir()
    assert workspace.project_for(str(sibling), ws) is None


def test_projects_lists_folders_made_by_hand_and_skips_dot_folders(ws):
    (ws / "Hand").mkdir()
    (ws / ".minni_code").mkdir()
    assert [p.name for p in workspace.projects(ws)] == ["Hand"]
    assert workspace.projects(ws)[0].origin == "found"


# --- new


def test_new_makes_a_repo_with_the_memory_structure(ws):
    root = workspace.new("App")
    assert (root / ".git").is_dir()
    assert (root / "AGENTS.md").is_file()
    assert (root / ".minnimemory" / "manifest.json").is_file()
    registry = json.loads((ws / "projects.json").read_text(encoding="utf-8"))
    assert registry["projects"]["App"]["origin"] == "new"


def _case_test_new_refuses_a_bad_name(ws, name):
    with pytest.raises(WorkspaceError):
        workspace.new(name)


def test_new_refuses_a_bad_name(ws):
    each_case(
        _case_test_new_refuses_a_bad_name,
        "name",
        ["", "../x", "a/b", ".hidden", "con", "NUL.txt", "x" * 65, "a."],
        ws=ws,
    )


def test_new_refuses_a_name_that_exists_in_any_case(ws):
    workspace.new("App")
    with pytest.raises(WorkspaceError):
        workspace.new("app")


# --- import


def test_import_moves_a_folder_and_keeps_its_history(ws, tmp_path):
    source = repo_at(tmp_path / "Old")
    root, how, _note = workspace.import_folder(str(source))
    assert how == "moved" and not source.exists()
    assert root == ws / "Old"
    assert "first" in git(root, "log", "--oneline").stdout
    assert (root / ".minnimemory" / "manifest.json").is_file()


def test_import_copies_when_the_folder_cannot_be_moved(ws, tmp_path, monkeypatch):
    source = repo_at(tmp_path / "Old")
    real_rename = os.rename

    def refuse(a, b, **kwargs):
        if os.path.realpath(a) == os.path.realpath(source):
            raise PermissionError("in use")
        return real_rename(a, b, **kwargs)

    monkeypatch.setattr(workspace.os, "rename", refuse)
    root, how, _note = workspace.import_folder(str(source))
    assert how == "copied" and source.is_dir() and (root / "a.txt").is_file()


def test_import_gives_a_plain_folder_a_repo(ws, tmp_path):
    source = tmp_path / "Plain"
    source.mkdir()
    root, _how, _note = workspace.import_folder(str(source))
    assert (root / ".git").is_dir()


def test_import_turns_minni_md_into_the_host_file(ws, tmp_path):
    source = repo_at(tmp_path / "Old")
    (source / "MINNI.md").write_text("# Old\n\n## Overview\nA thing.\n", encoding="utf-8")
    root, _how, note = workspace.import_folder(str(source))
    assert not (root / "MINNI.md").exists()
    assert "A thing." in (root / "AGENTS.md").read_text(encoding="utf-8")
    assert "MINNI.md is now AGENTS.md" in note


def test_an_engine_compiled_project_is_left_alone(ws, tmp_path):
    source = repo_at(tmp_path / "Old")
    (source / "AGENTS.md").write_text("mine\n", encoding="utf-8")
    (source / ".minnimemory").mkdir()
    (source / ".minnimemory" / "manifest.json").write_text("{}", encoding="utf-8")
    root, _how, note = workspace.import_folder(str(source))
    assert (root / "AGENTS.md").read_text(encoding="utf-8") == "mine\n"
    assert note == "memory structure already in place"


def test_import_refuses_what_is_already_inside_and_what_holds_the_workspace(ws, tmp_path):
    (ws / "App").mkdir()
    with pytest.raises(WorkspaceError):
        workspace.import_folder(str(ws / "App"), name="Other")
    with pytest.raises(WorkspaceError):
        workspace.import_folder(str(ws))
    with pytest.raises(WorkspaceError):
        workspace.import_folder(str(tmp_path))  # the folder that holds the workspace


def test_import_refuses_the_profile_folder(ws):
    with pytest.raises(WorkspaceError):
        workspace.import_folder(os.path.expanduser("~"), name="Me")


def test_import_a_url_clones(ws, tmp_path):
    source = repo_at(tmp_path / "Remote")
    bare = tmp_path / "remote.git"
    subprocess.run(["git", "clone", "-q", "--bare", str(source), str(bare)], check=True)
    url = "file:///" + str(bare).replace("\\", "/").lstrip("/")
    root, _note = workspace.import_url(url)
    assert root == ws / "remote" and (root / "a.txt").is_file()
    assert (root / ".minnimemory" / "manifest.json").is_file()


def _case_test_import_url_refuses_other_forms(ws, url):
    with pytest.raises(WorkspaceError):
        workspace.import_url(url)


def test_import_url_refuses_other_forms(ws):
    each_case(
        _case_test_import_url_refuses_other_forms,
        "url",
        ["ext::sh -c id", "--upload-pack=x", "http://x/y", "/a/b"],
        ws=ws,
    )


def test_remove_keeps_the_files(ws):
    root = workspace.new("App")
    assert workspace.remove("App") == root
    assert root.is_dir()


def test_a_broken_registry_loses_no_project(ws):
    workspace.new("App")
    (ws / "projects.json").write_text("{broken", encoding="utf-8")
    assert [p.name for p in workspace.projects(ws)] == ["App"]


# --- typed anywhere


def test_a_random_folder_is_where_the_terminal_works_and_nothing_moves(
    ruled, tmp_path, monkeypatch, capsys
):
    # The terminal works where it is typed: no list, no import, no move to the workspace.
    outside = repo_at(tmp_path / "Random")
    monkeypatch.chdir(outside)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False, raising=False)
    workspace_cli.enter("", one_shot=False)
    assert os.path.realpath(os.getcwd()) == os.path.realpath(outside)
    assert "MinniCode workspace" not in capsys.readouterr().out
    assert sorted(p.name for p in outside.iterdir()) == [".git", "a.txt"]


def test_one_shot_works_outside_the_workspace_too(ruled, tmp_path, monkeypatch):
    folder = tmp_path / "Scratch"
    folder.mkdir()
    monkeypatch.chdir(folder)
    workspace_cli.enter("", one_shot=True)
    assert os.path.realpath(os.getcwd()) == os.path.realpath(folder)


def test_in_a_repos_subfolder_the_typed_folder_is_where_it_works(ruled, tmp_path, monkeypatch):
    # The typed folder: files land where it was typed; the repo's memory is
    # shared through fs.project_top (tests/memory/test_cli_notes_home.py).
    outside = repo_at(tmp_path / "Random")
    (outside / "src" / "deep").mkdir(parents=True)
    monkeypatch.chdir(outside / "src" / "deep")
    workspace_cli.enter("", one_shot=True)
    assert os.path.realpath(os.getcwd()) == os.path.realpath(outside / "src" / "deep")
    assert workspace_cli.repo_top(os.getcwd()) == os.path.realpath(outside)


def test_inside_a_project_the_terminal_stays_in_the_typed_folder(ruled, monkeypatch):
    # The typed folder is the root; the project still counts as opened (Recent).
    root = workspace.new("App")
    (root / "src").mkdir()
    monkeypatch.chdir(root / "src")
    workspace_cli.enter("", one_shot=True)
    assert os.path.realpath(os.getcwd()) == os.path.realpath(root / "src")


def test_a_name_opens_that_project_from_anywhere(ruled, tmp_path, monkeypatch):
    root = workspace.new("App")
    monkeypatch.chdir(tmp_path)
    workspace_cli.enter("app", one_shot=True)
    assert os.path.realpath(os.getcwd()) == os.path.realpath(root)


def test_an_unknown_name_stops(ruled, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    with pytest.raises(SystemExit) as e:
        workspace_cli.enter("Nope", one_shot=True)
    assert "No project named" in str(e.value.code)


def _case_test_a_child_or_a_rig_is_left_where_it_started(ruled, tmp_path, monkeypatch, name):
    monkeypatch.setenv(name, "1")
    monkeypatch.chdir(tmp_path)
    workspace_cli.enter("", one_shot=True)
    assert os.path.realpath(os.getcwd()) == os.path.realpath(tmp_path)


def test_a_child_or_a_rig_is_left_where_it_started(ruled, tmp_path, monkeypatch):
    each_case(
        _case_test_a_child_or_a_rig_is_left_where_it_started,
        "name",
        ["MINNICODE_ANY_ROOT", "MINNI_FLEET_CHILD", "MINNI_RUN_PARENT"],
        ruled=ruled,
        tmp_path=tmp_path,
        monkeypatch=monkeypatch,
    )


def test_the_old_home_moves_once_and_ends_the_run(ruled, tmp_path, monkeypatch, capsys):
    (tmp_path / "profile" / ".minni_code").mkdir()
    monkeypatch.chdir(ruled)  # the workspace folder itself, where the Setup's icons open
    monkeypatch.setattr("builtins.input", lambda _prompt: "y")
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True, raising=False)
    with pytest.raises(SystemExit) as e:
        workspace_cli.enter("", one_shot=False)
    assert e.value.code == 0
    assert (ruled / ".minni_code").is_dir()
    assert "Run minnicode again" in capsys.readouterr().out


def test_the_terminal_never_offers_the_move_where_it_pops_in(ruled, tmp_path, monkeypatch):
    # `minnicode` in an empty folder used to ask first to move
    # ~/.minni_code into C:\MinniCode, with Y as the default.
    legacy = tmp_path / "profile" / ".minni_code"
    legacy.mkdir()
    here = tmp_path / "minnicode-live"
    here.mkdir()
    monkeypatch.chdir(here)

    def no_question(prompt=""):
        raise AssertionError(f"asked: {prompt}")

    monkeypatch.setattr("builtins.input", no_question)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True, raising=False)
    workspace_cli.enter("", one_shot=False)
    assert legacy.is_dir() and not (ruled / ".minni_code").exists()


def _case_test_enter_or_no_keeps_the_old_home_and_is_not_asked_again(
    ruled, tmp_path, monkeypatch, capsys, answer
):
    # In the workspace folder the move is still offered, but Enter answers no and a no is kept.
    legacy = tmp_path / "profile" / ".minni_code"
    legacy.mkdir()
    monkeypatch.chdir(ruled)
    asked = []
    answers = iter([answer, "q", "q"])
    monkeypatch.setattr("builtins.input", lambda prompt: asked.append(prompt) or next(answers))
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True, raising=False)
    for _ in range(2):
        with pytest.raises(SystemExit):
            workspace_cli.enter("", one_shot=False)
    moves = [q for q in asked if "Move MinniCode's settings" in q]
    assert len(moves) == 1 and "[y/N]" in moves[0]
    assert legacy.is_dir() and not (ruled / ".minni_code").exists()
    assert "will not ask again" in capsys.readouterr().out


def test_enter_or_no_keeps_the_old_home_and_is_not_asked_again(
    ruled, tmp_path, monkeypatch, capsys
):
    each_case(
        _case_test_enter_or_no_keeps_the_old_home_and_is_not_asked_again,
        "answer",
        ["", "n", "no"],
        ruled=ruled,
        tmp_path=tmp_path,
        monkeypatch=monkeypatch,
        capsys=capsys,
    )


def test_import_still_defaults_to_yes(monkeypatch):
    monkeypatch.setattr("builtins.input", lambda prompt: "")
    assert workspace_cli._confirm("Move x into y?") is True


def test_the_picker_opens_a_new_project(ruled, tmp_path, monkeypatch):
    # Only typed in the workspace folder itself does the terminal offer the list.
    monkeypatch.chdir(ruled)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True, raising=False)
    answers = iter(["junk", "n App"])
    monkeypatch.setattr("builtins.input", lambda _prompt: next(answers))
    workspace_cli.enter("", one_shot=False)
    assert os.path.realpath(os.getcwd()) == os.path.realpath(ruled / "App")


def test_the_cli_commands(ruled, tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False, raising=False)
    assert workspace_cli.run(["new", "App"]) == 0
    assert workspace_cli.run(["list"]) == 0
    assert "1. App" in capsys.readouterr().out
    assert workspace_cli.run(["new", "App"]) == 2
    assert workspace_cli.run(["remove", "App"]) == 0
    assert (ruled / "App").is_dir()


def test_the_parser_takes_a_project(ws):
    assert entry.build_parser().parse_args(["--project", "App"]).project == "App"


def test_a_workspace_project_uses_agents_md_as_its_memory_file(ws):
    root = workspace.new("App")
    assert config._memory_file_for(str(root), None) == "AGENTS.md"
    assert config._memory_file_for(str(root), "OTHER.md") == "OTHER.md"


def test_outside_the_workspace_agents_md_stays_read_only(ws, tmp_path):
    (tmp_path / "AGENTS.md").write_text("x", encoding="utf-8")
    assert config._memory_file_for(str(tmp_path), None) == "MINNI.md"


def test_a_new_project_starts_with_a_commit_and_a_clean_tree(ws):
    root = workspace.new("App")
    assert git(root, "rev-parse", "HEAD").stdout.strip()
    assert git(root, "status", "--porcelain").stdout == ""


def test_new_rooms_number_themselves(ws):
    assert workspace.new_room().name == "Safe Room 1"
    assert workspace.new_room().name == "Safe Room 2"


def test_untitled_projects_number_themselves_and_skip_a_taken_name(ws):
    workspace.new("Project 1")
    assert workspace.new_untitled().name == "Project 2"
    assert workspace.new_untitled().name == "Project 3"


def test_the_workspace_itself_is_never_a_project(ws):
    assert workspace.is_workspace_itself(str(ws))
    assert workspace.is_workspace_itself(str(ws / ".minni_code"))
    app = workspace.new("App")
    assert not workspace.is_workspace_itself(str(app))
    assert not workspace.is_workspace_itself(str(ws.parent))


def _case_test_a_typo_or_a_task_gets_its_own_answer_not_the_project_list(
    ruled, tmp_path, monkeypatch, capsys, typed, says
):
    """Both used to say "No project named ..." under the workspace's list."""
    workspace.new("App")
    monkeypatch.chdir(tmp_path)
    with pytest.raises(SystemExit) as e:
        workspace_cli.enter(typed, one_shot=False)
    assert says in str(e.value.code)
    assert "No project named" not in str(e.value.code)
    assert "MinniCode workspace:" not in capsys.readouterr().out


def test_a_typo_or_a_task_gets_its_own_answer_not_the_project_list(
    ruled, tmp_path, monkeypatch, capsys
):
    each_case(
        _case_test_a_typo_or_a_task_gets_its_own_answer_not_the_project_list,
        "typed, says",
        [
            ("updte", "Did you mean: minnicode update"),
            ("diagnse", "Did you mean: minnicode diagnose"),
            ("fix the failing test", 'minnicode -p "fix the failing test"'),
            ("help", "minnicode --help"),
        ],
        ruled=ruled,
        tmp_path=tmp_path,
        monkeypatch=monkeypatch,
        capsys=capsys,
    )


def _case_test_a_word_is_not_ignored_when_the_home_is_set(tmp_path, monkeypatch, typed, says):
    """With MINNI_CODE_HOME set (a portable copy, a rig) there is no workspace to look a name up
    in, and the word was dropped: `minnicode updte` opened a session."""
    monkeypatch.setenv("MINNI_CODE_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("MINNI_FLEET_CHILD", raising=False)
    monkeypatch.delenv("MINNI_RUN_PARENT", raising=False)
    with pytest.raises(SystemExit) as e:
        workspace_cli.enter(typed, one_shot=False)
    assert says in str(e.value.code)


def test_a_word_is_not_ignored_when_the_home_is_set(tmp_path, monkeypatch):
    each_case(
        _case_test_a_word_is_not_ignored_when_the_home_is_set,
        "typed, says",
        [("updte", "Did you mean: minnicode update"), ("myproject", "No command 'myproject'")],
        tmp_path=tmp_path,
        monkeypatch=monkeypatch,
    )


def test_a_fleet_child_with_a_name_is_still_left_alone(tmp_path, monkeypatch):
    monkeypatch.setenv("MINNI_CODE_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("MINNI_FLEET_CHILD", "1")
    workspace_cli.enter("anything", one_shot=False)  # returns: the child's root is its worktree


def test_an_unknown_name_says_how_to_start_it(ruled, tmp_path, monkeypatch):
    """`minnicode --project brand-new-app` used to end on "No project named" with no next
    step."""
    monkeypatch.chdir(tmp_path)
    with pytest.raises(SystemExit) as e:
        workspace_cli.enter("brand-new-app", one_shot=True)
    assert "minnicode new brand-new-app" in str(e.value.code)


def test_importing_a_missing_folder_says_so_before_asking(ruled, tmp_path, monkeypatch):
    """`i C:\nope` used to ask "Move C:\nope into ...? [Y/n]" first."""

    def no_question(_prompt=""):
        raise AssertionError("asked to move a folder that does not exist")

    monkeypatch.setattr("builtins.input", no_question)
    with pytest.raises(workspace.WorkspaceError, match="is not a folder"):
        workspace_cli._import(str(tmp_path / "missing-folder"))


def test_a_named_home_keeps_its_own_workspace(tmp_path, monkeypatch):
    # A scratch MINNI_CODE_HOME with no MINNICODE_WORKSPACE used to make C:\MinniCode\demo
    # and write C:\MinniCode\projects.json. A named home now implies <home>/workspace.
    from minni_code import workspace as ws

    monkeypatch.delenv("MINNICODE_WORKSPACE", raising=False)
    monkeypatch.setenv("MINNI_CODE_HOME", str(tmp_path / "home"))
    assert ws.path() == tmp_path / "home" / "workspace"
    made = ws.new("demo")
    assert made.parent == tmp_path / "home" / "workspace"
    # Choosing a workspace from a named home writes the home's pointer, not the profile's.
    monkeypatch.setattr(ws.Path, "home", lambda: tmp_path / "profile")
    ws.set_path(str(tmp_path / "chosen"))
    assert (tmp_path / "home" / ws.POINTER_NAME).is_file()
    assert not (tmp_path / "profile" / ws.POINTER_NAME).exists()
    assert ws.path() == tmp_path / "chosen"


def test_an_explicit_workspace_still_wins_over_a_named_home(tmp_path, monkeypatch):
    from minni_code import workspace as ws

    monkeypatch.setenv("MINNI_CODE_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("MINNICODE_WORKSPACE", str(tmp_path / "ws"))
    assert ws.path() == tmp_path / "ws"
