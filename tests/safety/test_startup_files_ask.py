"""A file that runs code later asks, whatever else is auto-approved (only startup files, auto mode's
file tools too). `--yes` wrote ~/.zshrc and ~/Library/LaunchAgents unasked, which is running a
command with one step in between."""

import io
import os

import pytest
from rich.console import Console

from minni_code import safety
from minni_code.safety import AutoApprove, confirm_action
from tests.cases import each_case

posix = pytest.mark.skipif(os.name == "nt", reason="symlinks and ~ as sh has them")
STARTUP = [
    "~/.zshrc",
    "~/.zshenv",
    "~/.bash_profile",
    "~/.profile",
    "~/.config/fish/conf.d/x.fish",
    "~/.gitconfig",
    "~/Library/LaunchAgents/com.x.plist",
    "~/.config/autostart/x.desktop",
    "~/.config/systemd/user/x.service",
    "~/.claude/settings.json",
    "~/.codex/config.toml",
    "~/.cursor/mcp.json",
    "~/.local/bin/git",
    "~/bin/ls",
    "~/Library/Application Support/Code/User/settings.json",
    "~/AppData/Roaming/Microsoft/Windows/Start Menu/Programs/Startup/x.bat",
    "~/Documents/PowerShell/profile.ps1",
    # By the rule, not the list: a hidden place in the home, or ~/Library.
    "~/.cargo/bin/ls",
    "~/go/bin/ls",
    "~/tools/ls",  # on PATH, below
    "~/.nvm/nvm.sh",
    "~/.bash_aliases",
    "~/.config/zsh/.zshrc",
    "~/.pyenv/shims/python",
    "~/.config/myapp/settings.json",
    "~/Library/Application Support/Claude/claude_desktop_config.json",
]
ORDINARY = [
    "src/app.py",
    ".vscode/tasks.json",
    ".envrc",
    "bin/run",
    ".claude/settings.json",
    ".zshrc",  # in the project: a dotfiles repo
    "~/Documents/a.txt",
    "~/Documents/My Notes/bin/x",
    "~/Documents/notes.md",
    "~/Downloads/x.csv",
    "~/other-project/.zshrc",
]


@pytest.fixture
def root(tmp_path, monkeypatch):
    home = tmp_path / "home"
    proj = home / "proj"
    proj.mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    (home / "tools").mkdir()
    monkeypatch.setenv("PATH", str(home / "tools") + os.pathsep + os.environ.get("PATH", ""))
    monkeypatch.chdir(proj)
    return str(proj)


def ask(auto, tool, args, answer="n"):
    from minni_code.cli.input import set_active_reader

    set_active_reader(None)
    buf = io.StringIO()
    console = Console(file=buf, force_terminal=False, width=200)
    console.input = lambda *a, **k: answer
    return confirm_action(console, tool, args, "preview", auto), buf.getvalue()


def modes(root):
    return AutoApprove(files=True, root=root), AutoApprove(auto_mode=True, root=root)


def _case_test_a_startup_file_asks_under_yes_and_auto_mode(root, path):
    for auto in modes(root):
        ok, out = ask(auto, "write_file", {"path": path, "content": "x"})
        assert ok is False and "Do you want to" in out, path
        ok, _ = ask(auto, "write_file", {"path": path, "content": "x"}, "y")
        assert ok is True


def test_a_startup_file_asks_under_yes_and_auto_mode(root):
    each_case(_case_test_a_startup_file_asks_under_yes_and_auto_mode, "path", STARTUP, root=root)


def _case_test_everything_else_is_still_unasked(root, path):
    for auto in modes(root):
        ok, out = ask(auto, "write_file", {"path": path, "content": "x"})
        assert ok is True and "Do you want to" not in out, path


def test_everything_else_is_still_unasked(root):
    each_case(_case_test_everything_else_is_still_unasked, "path", ORDINARY, root=root)


def _case_test_every_way_of_naming_it(root, tool, args):
    if args.get("path") == "~/.ZSHRC" and os.path.normcase("A") == "A":
        import sys

        if sys.platform == "linux":
            pytest.skip("Linux is case-sensitive")
    for auto in modes(root):
        assert ask(auto, tool, args)[0] is False


def test_every_way_of_naming_it(root):
    each_case(
        _case_test_every_way_of_naming_it,
        "tool,args",
        [
            ("edit_file", {"path": "~/.zshrc"}),
            ("replace_lines", {"path": "~/.zshrc"}),
            ("multi_edit", {"edits": [{"path": "a.py"}, {"path": "~/.zshrc"}]}),
            ("move_file", {"path": "a.txt", "new_path": "~/.zshrc"}),
            ("write_file", {"path": "../.zshrc"}),
            ("write_file", {"path": "~/proj/../.zshrc"}),
            ("write_file", {"path": "~/.ZSHRC"}),
        ],
        root=root,
    )


@posix
def test_a_link_to_one_asks_by_where_it_points(root):
    os.symlink(os.path.expanduser("~/.zshrc"), "notes.txt")
    for auto in modes(root):
        assert ask(auto, "write_file", {"path": "notes.txt"})[0] is False


def test_working_inside_such_a_folder_is_working_in_the_project(root):
    inside = os.path.join(os.path.expanduser("~"), ".claude")
    os.makedirs(inside)
    for auto in modes(inside):
        assert ask(auto, "write_file", {"path": os.path.join(inside, "settings.json")})[0] is True


def test_a_never_answers_for_one(root):
    auto = AutoApprove(root=root)
    ok, _ = ask(auto, "write_file", {"path": "~/.zshrc"}, "a")
    assert ok is False and auto.files is False


def test_a_bare_enter_declines(root):
    assert ask(AutoApprove(root=root), "write_file", {"path": "~/.zshrc"}, "")[0] is False


def test_a_json_run_declines_without_asking(root):
    auto = AutoApprove(files=True, root=root, non_interactive=True)
    assert ask(auto, "write_file", {"path": "~/.zshrc"}, "y")[0] is False
    assert safety.one_shot_flag("write_file", {"path": "~/.zshrc"}, root) == ""


def test_shell_commands_and_approve_all_are_unchanged(root):
    auto = AutoApprove(auto_mode=True, root=root)
    assert ask(auto, "run_shell", {"command": "echo x >> ~/.zshrc"})[0] is True
    assert ask(AutoApprove(full_auto=True, root=root), "write_file", {"path": "~/.zshrc"})[0]
