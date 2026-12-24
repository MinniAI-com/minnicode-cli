"""Saved command rules: 's' at a run_shell prompt saves a private rule for this folder."""

import io
import json
import os
from types import SimpleNamespace

import pytest
from rich.console import Console

from minni_code.cli import settings
from minni_code.cli.input import set_active_reader
from minni_code.core import config as config_module
from minni_code.core.config import load_config, remove_allowed_command, save_allowed_command
from minni_code.safety import AutoApprove, confirm_action, suggest_rule
from minni_code.tools import testing
from tests.cases import each_case


@pytest.fixture(autouse=True)
def _no_active_reader():
    set_active_reader(None)
    yield
    set_active_reader(None)


def _console(answers):
    buf = io.StringIO()
    console = Console(file=buf, force_terminal=False, width=120)
    it = iter(answers)
    console.input = lambda prompt="", **k: (buf.write(str(prompt)), next(it))[1]
    return console, buf

    # A program that runs whatever it is given: the exact command only.
    # A path as the first word, or quoting in the words that would make the rule.
    # Extra spacing is kept, so the rule is a prefix of what actually ran.


def _case_test_suggest_rule(command, rule):
    assert suggest_rule(command) == rule


def test_suggest_rule():
    each_case(
        _case_test_suggest_rule,
        "command, rule",
        [
            ("pytest -q tests/test_x.py", "pytest"),
            ("pytest", "pytest"),
            ("npm test -- --watch=false", "npm test -- --watch=false"),
            ("npm run lint", "npm run lint"),
            ("uv run pytest -x", "uv run pytest"),
            ("poetry run mypy .", "poetry run mypy"),
            ("python -m pytest -x", "python -m pytest"),
            ("python3 -m pytest", "python3 -m pytest"),
            ("cargo build --release", "cargo build"),
            ("make test", "make test"),
            ("ruff check minni_code", "ruff check"),
            # A program that runs whatever it is given: the exact command only.
            ("python script.py", "python script.py"),
            ("python -c print(1)", "python -c print(1)"),
            ("node build.js", "node build.js"),
            ("bash x.sh", "bash x.sh"),
            ("npx eslint .", "npx eslint ."),
            ("uv run python x.py", "uv run python x.py"),
            ("npm exec foo", "npm exec foo"),
            ("pwsh -File x.ps1", "pwsh -File x.ps1"),
            ("Python.exe x.py", "Python.exe x.py"),
            # A path as the first word, or quoting in the words that would make the rule.
            ("./run.sh fast", "./run.sh fast"),
            ("scripts\\build.cmd", "scripts\\build.cmd"),
            ('make "test"', 'make "test"'),
            # Extra spacing is kept, so the rule is a prefix of what actually ran.
            ("npm  test", "npm  test"),
        ],
        autouse=("_no_active_reader",),
    )


def test_suggested_rule_matches_the_command_it_came_from():
    for command in ("pytest -q x", "npm run lint", "python -m pytest -x", "npm  test"):
        assert AutoApprove(commands=[suggest_rule(command)]).command_allowed(command)


def test_s_saves_the_rule_and_approves():
    saved = []
    auto = AutoApprove(save_rule=saved.append)
    console, buf = _console(["s", "y"])
    assert confirm_action(console, "run_shell", {"command": "pytest -q"}, "", auto) is True
    assert saved == ["pytest"]
    assert auto.command_allowed("pytest tests/x.py")
    out = buf.getvalue()
    assert "s=always allow" in out and 'Always allow "pytest" in this folder?' in out


def test_declined_save_asks_again():
    saved = []
    auto = AutoApprove(save_rule=saved.append)
    console, _ = _console(["s", "n", "n"])
    assert confirm_action(console, "run_shell", {"command": "pytest -q"}, "", auto) is False
    assert saved == [] and not auto.command_allowed("pytest -q")


def test_declined_save_then_yes_runs_once():
    saved = []
    auto = AutoApprove(save_rule=saved.append)
    console, _ = _console(["s", "", "y"])
    assert confirm_action(console, "run_shell", {"command": "pytest -q"}, "", auto) is True
    assert saved == []


def _case_test_s_is_not_offered_for_other_tools(tool):
    saved = []
    auto = AutoApprove(save_rule=saved.append)
    console, buf = _console(["s", "s", "s"])
    assert confirm_action(console, tool, {"path": "x"}, "x", auto) is False
    assert saved == [] and "always allow" not in buf.getvalue()


def test_s_is_not_offered_for_other_tools():
    each_case(
        _case_test_s_is_not_offered_for_other_tools,
        "tool",
        ["delete_file", "git_push", "pr_create", "fetch_url", "mcp_call"],
        autouse=("_no_active_reader",),
    )


def test_s_is_not_offered_for_a_chain():
    saved = []
    auto = AutoApprove(save_rule=saved.append)
    console, buf = _console(["s", "s", "s"])
    command = {"command": "pytest && echo done"}
    assert confirm_action(console, "run_shell", command, "", auto) is False
    assert saved == [] and "always allow" not in buf.getvalue()


def test_s_is_not_offered_without_a_saver():
    console, buf = _console(["s", "s", "s"])
    assert confirm_action(console, "run_shell", {"command": "pytest"}, "", AutoApprove()) is False
    assert "always allow" not in buf.getvalue()


def test_storage_is_per_folder_and_private(tmp_path):
    user = tmp_path.parent / "u" / "config.json"
    other = tmp_path.parent / "other"
    save_allowed_command(str(tmp_path), "pytest", user)
    save_allowed_command(str(tmp_path), "pytest", user)
    save_allowed_command(str(other), "npm test", user)
    data = json.loads(user.read_text(encoding="utf-8"))["allowed_commands"]
    assert data[config_module._root_key(str(tmp_path))] == ["pytest"]
    assert data[config_module._root_key(str(other))] == ["npm test"]
    remove_allowed_command(str(tmp_path), "pytest", user)
    data = json.loads(user.read_text(encoding="utf-8"))["allowed_commands"]
    assert config_module._root_key(str(tmp_path)) not in data
    assert data[config_module._root_key(str(other))] == ["npm test"]


def test_load_config_reads_this_folders_rules_only(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    user = tmp_path.parent / "u" / "config.json"
    save_allowed_command(str(tmp_path), "pytest", user)
    save_allowed_command(str(tmp_path.parent / "elsewhere"), "make test", user)
    cfg = load_config(SimpleNamespace(), user_config_path=user)
    assert cfg.allowed_commands == ["pytest"]
    assert cfg.auto_approve_commands == []
    assert config_module.approved_commands(cfg) == ["pytest"]


def test_a_project_file_cannot_set_rules(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    key = config_module._root_key(str(tmp_path))
    (tmp_path / ".minnicode.json").write_text(
        json.dumps({"allowed_commands": {key: ["curl"]}}), encoding="utf-8"
    )
    cfg = load_config(SimpleNamespace(), user_config_path=tmp_path.parent / "u" / "config.json")
    assert cfg.allowed_commands == []


def test_a_saved_rule_does_not_pass_the_shell_gate(tmp_path):
    from minni_code.tools.fs import ToolError
    from minni_code.tools.shell import check_command

    command = "type C:\\Windows\\win.ini" if os.name == "nt" else "type /etc/hosts"
    auto = AutoApprove(commands=[command])
    assert auto.command_allowed(command)
    with pytest.raises(ToolError):
        check_command(str(tmp_path), command)


def test_run_tests_honours_a_saved_rule():
    cfg = SimpleNamespace(auto_approve_commands=["ruff check"], allowed_commands=["pytest"])
    testing.configure(None, config_module.approved_commands(cfg))
    try:
        assert testing._command_permitted("pytest -q")
        assert testing._command_permitted("ruff check .")
        assert not testing._command_permitted("pytest -q; echo x")
    finally:
        testing.configure(None, [])


def test_settings_row_lists_and_removes(tmp_path, monkeypatch):
    user = tmp_path.parent / "u" / "config.json"
    monkeypatch.setattr(config_module, "USER_CONFIG_PATH", user)
    save_allowed_command(str(tmp_path), "pytest", user)
    save_allowed_command(str(tmp_path), "npm test", user)
    buf = io.StringIO()
    cfg = SimpleNamespace(
        root=str(tmp_path),
        allowed_commands=["pytest", "npm test"],
        auto_approve_commands=[],
        test_command=None,
    )
    auto = AutoApprove(commands=["pytest", "npm test"])
    state = SimpleNamespace(cfg=cfg, auto=auto, console=Console(file=buf, width=120))
    assert settings.allowed_label(cfg) == "2 for this folder"
    assert settings.allowed_label(SimpleNamespace(allowed_commands=[])) == "(none for this folder)"
    answers = iter(["pytest", "remove"])
    settings.HANDLERS["allowed"](state, lambda *a: next(answers), lambda *a: None)
    assert cfg.allowed_commands == ["npm test"]
    assert not auto.command_allowed("pytest") and auto.command_allowed("npm test")
    stored = json.loads(user.read_text(encoding="utf-8"))["allowed_commands"]
    assert stored[config_module._root_key(str(tmp_path))] == ["npm test"]
