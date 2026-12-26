"""A "New task on a branch" agent and the main folder.

The task's worktree sits inside the main checkout (<repo>/.minnicode/worktrees/<name>), so the
main folder's path is the start of the task's own root, and a model that trims the root would
write into the main checkout. In a branch task's worktree a call that lands in the main folder
asks every time, whatever standing yes is on ("allow edits this session", auto mode,
auto_approve_all, --allow-shell, a saved command rule), and the question says it is in the main
folder. A scripted agent stands in for the model here: no model is called.
"""

import io
import os
from pathlib import Path

import pytest
from rich.console import Console

from minni_code.core import config as config_module
from minni_code.engine import agent
from minni_code.safety import (
    MAIN_FOLDER_WARNING,
    AutoApprove,
    _question,
    always_asks,
    task_main_folder,
)
from minni_code.workspace import worktrees
from tests import child_env


@pytest.fixture
def task(repo, monkeypatch, tmp_path_factory):
    """(main folder, the task's worktree, its config), the engine started in the worktree as
    an app starts a branch task's engine (openFolder on the worktree's path)."""
    # pytest's temp folder is under ~/AppData, where every write asks for another reason
    # (safety.startup_file); a home beside it puts the repo where a real project is.
    home = tmp_path_factory.mktemp("home")
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("HOME", str(home))
    path, _branch = worktrees.create(str(repo), "add a dark roast page")
    monkeypatch.chdir(path)
    import argparse

    cfg = config_module.load_config(argparse.Namespace(), notes_in_home=True)
    return Path(repo), Path(path), cfg


def _console():
    buf = io.StringIO()
    console = Console(file=buf, force_terminal=False, width=200)
    console.input = lambda prompt="", **k: (buf.write(str(prompt)), "n")[1]  # answers No
    return console, buf


def _link(target: Path, link: Path) -> None:
    """A folder link: a junction on Windows (no special right needed), a symlink elsewhere."""
    if os.name == "nt":
        import _winapi

        _winapi.CreateJunction(str(target), str(link))
    else:
        os.symlink(target, link, target_is_directory=True)


def test_the_task_engine_runs_in_the_worktree_and_the_main_folder_is_a_prefix(task):
    main, wt, cfg = task
    assert os.path.realpath(cfg.root) == os.path.realpath(wt)
    # The main folder's path is the start of the task's root.
    assert os.path.normcase(str(wt)).startswith(os.path.normcase(str(main)) + os.sep)


# -- A call into the main folder asks every time, with a warning ---------------------------


def _case(cfg, auto, name, args):
    console, buf = _console()
    result = agent._execute_tool(console, cfg, auto, name, args)
    return result, buf.getvalue()


def test_allow_edits_never_covers_the_main_folder(task):
    main, _wt, cfg = task
    result, shown = _case(
        cfg,
        AutoApprove(files=True, root=cfg.root),
        "write_file",
        {"path": str(main / "dark.html"), "content": "x\n"},
    )
    assert not (main / "dark.html").exists()
    assert "main folder" in (result + shown)


def test_auto_mode_never_covers_the_main_folder(task):
    main, _wt, cfg = task
    result, shown = _case(
        cfg,
        AutoApprove(auto_mode=True, root=cfg.root),
        "write_file",
        {"path": str(main / "dark.html"), "content": "x\n"},
    )
    assert not (main / "dark.html").exists()
    assert "main folder" in (result + shown)


def test_the_question_says_it_is_the_main_folder(task):
    """With no standing yes, the box and the card name the main folder."""
    main, _wt, cfg = task
    result, shown = _case(
        cfg,
        AutoApprove(root=cfg.root),
        "write_file",
        {"path": str(main / "dark.html"), "content": "x\n"},
    )
    assert not (main / "dark.html").exists()  # answered No
    assert "main folder" in (result + shown)
    # The box wraps a long path (a Mac's temporary folder) and the warning with it.
    assert MAIN_FOLDER_WARNING.strip() in " ".join(shown.replace("│", " ").split())
    args = {"path": str(main / "dark.html"), "content": "x\n"}
    assert _question("write_file", args, "", cfg.root).endswith(MAIN_FOLDER_WARNING)
    assert not _question("write_file", {"path": "dark.html"}, "", cfg.root).endswith(
        MAIN_FOLDER_WARNING
    )


def test_a_shell_command_into_the_main_folder_asks_in_auto_mode(task):
    main, _wt, cfg = task
    target = main / "shell.txt"
    result, shown = _case(
        cfg,
        AutoApprove(auto_mode=True, root=cfg.root),
        "run_shell",
        {"command": f"echo x > {target}"},
    )
    assert not target.exists()
    assert "main folder" in (result + shown)


def test_a_move_out_of_or_into_the_main_folder_asks_under_allow_edits(task):
    main, wt, cfg = task
    (wt / "page.html").write_text("x\n")
    _result, shown = _case(
        cfg,
        AutoApprove(files=True, root=cfg.root),
        "move_file",
        {"path": "page.html", "new_path": str(main / "page.html")},
    )
    assert (wt / "page.html").exists() and not (main / "page.html").exists()
    assert "main folder" in shown
    _result, shown = _case(
        cfg,
        AutoApprove(files=True, root=cfg.root),
        "move_file",
        {"path": str(main / "hello.txt"), "new_path": "hello-moved.txt"},
    )
    assert (main / "hello.txt").exists()
    assert "main folder" in shown


def test_a_delete_in_the_main_folder_asks_under_auto_approve_all(task):
    main, _wt, cfg = task
    _result, shown = _case(
        cfg,
        AutoApprove(full_auto=True, shell=True, files=True, root=cfg.root),
        "delete_file",
        {"path": str(main / "hello.txt")},
    )
    assert (main / "hello.txt").exists()
    assert "main folder" in shown


def test_a_multi_edit_reaching_the_main_folder_asks_in_auto_mode(task):
    main, wt, cfg = task
    edits = [
        {"path": str(wt / "hello.txt"), "old_text": "hi", "new_text": "hello"},
        {"path": str(main / "hello.txt"), "old_text": "hi", "new_text": "hello"},
    ]
    _result, shown = _case(
        cfg, AutoApprove(auto_mode=True, root=cfg.root), "multi_edit", {"edits": edits}
    )
    assert (main / "hello.txt").read_text() == "hi\n"
    assert "main folder" in shown


def test_a_saved_rule_and_allow_shell_never_cover_the_main_folder(task):
    main, _wt, cfg = task
    command = f'git -C "{main}" rm -q hello.txt'
    for auto in (
        AutoApprove(commands=["git"], root=cfg.root),
        AutoApprove(shell=True, root=cfg.root),
    ):
        _result, shown = _case(cfg, auto, "run_shell", {"command": command})
        assert (main / "hello.txt").exists()
        assert "main folder" in shown


def test_a_link_in_the_task_folder_does_not_hide_the_main_folder(task):
    main, wt, cfg = task
    (main / "shared").mkdir()
    _link(main / "shared", wt / "linked")
    result, shown = _case(
        cfg,
        AutoApprove(files=True, root=cfg.root),
        "write_file",
        {"path": "linked/x.txt", "content": "x\n"},
    )
    assert not (main / "shared" / "x.txt").exists()
    assert "main folder" in (result + shown)
    assert task_main_folder(cfg.root, "run_shell", {"command": "echo x > linked/x.txt"})
    assert task_main_folder(cfg.root, "run_shell", {"command": "del linked"})


def test_every_route_the_engine_can_read(tmp_path):
    top = tmp_path / "my repo"
    task = top / ".minnicode" / "worktrees" / "dark-roast"
    task.mkdir(parents=True)
    root, main = str(task), str(top / "a.txt")
    up = os.path.join("..", "..", "..", "a.txt")
    for name, args in (
        ("write_file", {"path": main}),
        ("write_file", {"path": up}),
        ("edit_file", {"path": main}),
        ("replace_lines", {"path": main}),
        ("delete_file", {"path": main}),
        ("move_file", {"path": "a.txt", "new_path": main}),
        ("move_file", {"path": up, "new_path": "a.txt"}),
        ("multi_edit", {"edits": [{"path": "b.txt"}, {"path": main}]}),
        ("run_shell", {"command": f'echo x > "{main}"'}),
        ("run_shell", {"command": f"echo x > {up}"}),
        ("run_shell", {"command": "ls", "cwd": str(top)}),
        ("run_shell", {"command": "ls", "cwd": os.path.join("..", "..", "..")}),
        ("run_shell", {"command": f'git -C "{top}" commit -qm x'}),
        ("run_shell", {"command": "git -C ../../.. commit -qm x"}),
        ("run_shell", {"command": f'cd "{top}" && echo x > a.txt'}),
    ):
        assert task_main_folder(root, name, args), (name, args)
        # So "allow edits this session" is not offered for it either.
        assert name == "run_shell" or always_asks(name, args, root), (name, args)


@pytest.mark.skipif(os.name != "nt", reason="Windows paths are one in any letter case")
def test_a_different_letter_case_on_windows(tmp_path):
    top = tmp_path / "my repo"
    task = top / ".minnicode" / "worktrees" / "dark-roast"
    task.mkdir(parents=True)
    shouted = str(top).upper()
    assert task_main_folder(str(task), "write_file", {"path": shouted + "\\a.txt"})
    assert task_main_folder(str(task), "run_shell", {"command": f'echo x > "{shouted}\\a.txt"'})
    assert (
        task_main_folder(str(task), "write_file", {"path": str(task).upper() + "\\a.txt"}) is None
    )


def test_what_is_not_seen(tmp_path, monkeypatch):
    """Judged on the text before it runs: a path a command works out when it runs, and an MCP
    server's own arguments, are not read as paths."""
    top = tmp_path / "repo"
    task = top / ".minnicode" / "worktrees" / "dark-roast"
    task.mkdir(parents=True)
    monkeypatch.setenv("MAIN_DIR", str(top))
    for command in ("echo x > $MAIN_DIR/a.txt", "echo x > %MAIN_DIR%\\a.txt", "python write.py"):
        assert task_main_folder(str(task), "run_shell", {"command": command}) is None
    mcp = {"server": "files", "tool": "write", "path": str(top / "a.txt")}
    assert task_main_folder(str(task), "mcp_call", mcp) is None


# -- Inside the task's folder, and outside a branch task, nothing changes ----------------


def test_a_write_in_the_task_folder_still_runs_under_allow_edits(task):
    _main, wt, cfg = task
    result, shown = _case(
        cfg,
        AutoApprove(files=True, root=cfg.root),
        "write_file",
        {"path": "dark.html", "content": "x\n"},
    )
    assert (wt / "dark.html").exists()
    assert "main folder" not in shown


def test_the_task_folder_asks_no_more_than_before(task):
    _main, wt, cfg = task
    result, shown = _case(
        cfg,
        AutoApprove(files=True, root=cfg.root),
        "edit_file",
        {"path": "hello.txt", "old_text": "hi", "new_text": "hello"},
    )
    assert (wt / "hello.txt").read_text() == "hello\n"
    assert "main folder" not in shown
    _result, shown = _case(
        cfg,
        AutoApprove(auto_mode=True, root=cfg.root),
        "run_shell",
        {"command": "echo x > shell.txt"},
    )
    assert (wt / "shell.txt").exists()
    assert "main folder" not in shown
    # "Allow edits this session" is still offered for a file in the task's folder.
    assert not always_asks("write_file", {"path": "dark.html"}, cfg.root)
    assert not always_asks("write_file", {"path": str(wt / "dark.html")}, cfg.root)


def test_a_normal_session_writes_its_own_folder_as_before(repo, monkeypatch, tmp_path_factory):
    home = tmp_path_factory.mktemp("home")
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.chdir(repo)
    import argparse

    cfg = config_module.load_config(argparse.Namespace(), notes_in_home=True)
    _result, shown = _case(
        cfg,
        AutoApprove(files=True, root=cfg.root),
        "write_file",
        {"path": str(Path(repo) / "dark.html"), "content": "x\n"},
    )
    assert (Path(repo) / "dark.html").exists()
    assert "main folder" not in shown


def test_only_a_branch_task_has_a_main_folder(tmp_path):
    top = tmp_path / "repo"
    place = top / ".minnicode" / "worktrees"
    for name in ("dark-roast", "r_0a1b2c3d"):
        (place / name).mkdir(parents=True)
    task = place / "dark-roast"
    assert os.path.normcase(worktrees.main_checkout(task)) == os.path.normcase(
        os.path.realpath(top)
    )
    # A /spawn run's folder is not a branch task; a plain project is not.
    assert worktrees.main_checkout(place / "r_0a1b2c3d") is None
    assert worktrees.main_checkout(top) is None
    agents = str(place / "r_0a1b2c3d")
    assert task_main_folder(agents, "write_file", {"path": str(top / "x.txt")}) is None
    assert worktrees.in_main_checkout(task, "x.txt") is None  # inside the task's own folder
    assert worktrees.in_main_checkout(task, str(top / "x.txt"))
    assert worktrees.in_main_checkout(task, os.path.join("..", "..", "..", "x.txt"))
    assert worktrees.in_main_checkout(task, str(tmp_path / "elsewhere.txt")) is None
    assert worktrees.in_main_checkout(top, str(top / "x.txt")) is None


def test_a_child_agents_folder_is_no_branch_task_whatever_its_name(tmp_path, monkeypatch):
    top = tmp_path / "repo"
    task = top / ".minnicode" / "worktrees" / "plan-abc123-1"
    task.mkdir(parents=True)
    assert worktrees.main_checkout(task)
    monkeypatch.setenv(child_env.CHILD, "abc123")
    assert worktrees.main_checkout(task) is None


def test_the_shell_check_reads_paths_cd_and_the_folder_text(tmp_path):
    top = tmp_path / "my repo"
    task = top / ".minnicode" / "worktrees" / "dark-roast"
    task.mkdir(parents=True)
    root = str(task)
    assert task_main_folder(root, "run_shell", {"command": "pytest -q tests/x.py"}) is None
    assert task_main_folder(root, "run_shell", {"command": f'echo x > "{task / "a.txt"}"'}) is None
    assert task_main_folder(root, "run_shell", {"command": f'echo x > "{top / "a.txt"}"'})
    assert task_main_folder(root, "run_shell", {"command": "cd ../../.. && echo x > a.txt"})
    assert task_main_folder(root, "run_shell", {"command": "ls", "cwd": str(top)})
    assert task_main_folder(str(top), "run_shell", {"command": f"echo x > {top / 'a.txt'}"}) is None


# -- run_tests: safe elsewhere, it asks when its command names the main folder -------------


def _git_value(folder: Path) -> str:
    import subprocess

    done = subprocess.run(
        ["git", "config", "--get", "user.x"], cwd=folder, capture_output=True, text=True
    )
    return done.stdout.strip()


def test_run_tests_with_a_saved_rule_into_the_main_folder_asks(task, monkeypatch):
    from minni_code.tools import testing

    main, _wt, cfg = task
    command = f'git -C "{main}" config user.x y'
    monkeypatch.setattr(testing, "_TEST_COMMAND", None)
    monkeypatch.setattr(testing, "_ALLOWED", [command])
    for auto in (
        AutoApprove(commands=[command], root=cfg.root),
        AutoApprove(auto_mode=True, commands=[command], root=cfg.root),
    ):
        result, shown = _case(cfg, auto, "run_tests", {"command": command})
        assert _git_value(main) == ""
        assert "main folder" in (result + shown)


def test_run_tests_with_a_test_command_naming_the_main_folder_asks(task, monkeypatch):
    from minni_code.tools import testing

    main, _wt, cfg = task
    monkeypatch.setattr(testing, "_TEST_COMMAND", f'git -C "{main}" config user.x y')
    monkeypatch.setattr(testing, "_ALLOWED", [])
    for auto in (AutoApprove(root=cfg.root), AutoApprove(auto_mode=True, root=cfg.root)):
        result, shown = _case(cfg, auto, "run_tests", {})
        assert _git_value(main) == ""
        assert "main folder" in (result + shown)
    question = _question("run_tests", {}, "", cfg.root)
    assert question.startswith("Do you want to run the tests with git -C")
    assert question.endswith(MAIN_FOLDER_WARNING)


def test_run_tests_in_the_task_folder_runs_as_before(task, monkeypatch):
    from minni_code.tools import testing

    _main, wt, cfg = task
    monkeypatch.setattr(testing, "_TEST_COMMAND", "git rev-parse --show-toplevel")
    monkeypatch.setattr(testing, "_ALLOWED", [])
    result, shown = _case(cfg, AutoApprove(root=cfg.root), "run_tests", {})
    assert wt.name in result
    assert "main folder" not in shown
    assert "Do you want" not in shown  # nothing was asked
