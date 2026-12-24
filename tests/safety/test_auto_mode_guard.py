"""auto_mode_guard (opt-in): auto mode also asks before a command that destroys work. Off by
default, so auto mode keeps asking only for pull requests and merges."""

import argparse
import json

from minni_code.core import config as config_module
from minni_code.safety import DESTRUCTIVE, auto_mode_asks
from tests.cases import each_case

ASKS = [
    "rm -rf build",
    "rm -r dist",
    "rmdir /s /q out",
    "del /s /q *.tmp",
    "Remove-Item -Path x -Recurse -Force",
    "git reset --hard HEAD~1",
    "git -C repo reset --hard",
    "git clean -fdx",
    "git push --force origin feat",
    "git push -f",
    "git push origin +feat",
    "git checkout -- .",
    "git restore .",
    "git branch -D old",
    "format d:",
    "diskpart",
    "psql -c 'DROP TABLE users'",
    "cd app && rm -rf node_modules",
]
RUNS = [
    "rm file.txt",
    "rm -f a.log",
    "git push origin feat",
    "git checkout -b new",
    "git restore src/app.py",
    "git branch -d done",
    "git clean -n",
    "git reset HEAD~1",
    "python -m pytest",
    "npm run format",
    "Remove-Item a.txt",
]


def _case_test_with_the_guard_a_destructive_command_asks(command):
    assert DESTRUCTIVE.search(command)
    why = auto_mode_asks("C:/p", "run_shell", {"command": command}, guard=True)
    assert why and "destroy work" in why


def test_with_the_guard_a_destructive_command_asks():
    each_case(_case_test_with_the_guard_a_destructive_command_asks, "command", ASKS)


def _case_test_with_the_guard_an_ordinary_command_still_runs(command):
    assert auto_mode_asks("C:/p", "run_shell", {"command": command}, guard=True) is None


def test_with_the_guard_an_ordinary_command_still_runs():
    each_case(_case_test_with_the_guard_an_ordinary_command_still_runs, "command", RUNS)


def _case_test_without_the_guard_auto_mode_asks_only_for_prs_and_merges(command):
    assert auto_mode_asks("C:/p", "run_shell", {"command": command}) is None
    assert auto_mode_asks("C:/p", "run_shell", {"command": "gh pr merge 3"})


def test_without_the_guard_auto_mode_asks_only_for_prs_and_merges():
    each_case(_case_test_without_the_guard_auto_mode_asks_only_for_prs_and_merges, "command", ASKS)


def test_the_guard_is_the_users_own_setting_never_a_projects(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / config_module.PROJECT_CONFIG_NAME).write_text(
        json.dumps({"auto_mode_guard": True}), encoding="utf-8"
    )
    cfg = config_module.load_config(argparse.Namespace())
    assert cfg.auto_mode_guard is False
    config_module.USER_CONFIG_PATH.write_text(
        json.dumps({"auto_mode_guard": True}), encoding="utf-8"
    )
    assert config_module.load_config(argparse.Namespace()).auto_mode_guard is True
