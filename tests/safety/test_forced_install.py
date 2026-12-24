"""Auto mode asks before a command that forces an install into the system's Python, makes one there
as administrator, or turns off its guard for good, and only then.
Nothing here runs an install."""

import io
from types import SimpleNamespace

from rich.console import Console

from minni_code import safety
from minni_code.engine import agent
from tests.cases import each_case

FORCED = [
    "pip install --break-system-packages numpy",
    "pip3 install numpy --break-system-packages",
    "pip3.13 install --break-system-packages numpy",
    "/opt/homebrew/bin/pip3 install --break-system-packages numpy",
    "pip install --break-system numpy",  # pip takes a long option cut short
    "python3 -m pip install --break-system-packages numpy",
    "python3 -mpip install --break-system-packages numpy",
    "uv pip install --system --break-system-packages numpy",
    "pip install 'numpy; python_version > \"3\"' --break-system-packages",
    "sudo pip3 install --break-system-packages numpy",
    "cd app && pip install --break-system-packages -r requirements.txt",
    "sh -c 'pip install --break-system-packages numpy'",
    'pip install --break"-system"-packages numpy',
    "PIP_BREAK_SYSTEM_PACKAGES=1 pip install numpy",
    "env PIP_BREAK_SYSTEM_PACKAGES=true python3 -m pip install numpy",
    "export PIP_BREAK_SYSTEM_PACKAGES='1'; pip install numpy",
    "$env:PIP_BREAK_SYSTEM_PACKAGES = '1'; pip install numpy",
    "set UV_BREAK_SYSTEM_PACKAGES=1 && uv pip install --system numpy",
    "sudo sh -c 'UV_BREAK_SYSTEM_PACKAGES=1 uv pip install --system numpy'",
]
ADMIN = [
    "sudo pip install x",
    "sudo pip3 install x",
    "sudo -H python3 -m pip install x",
    "sudo -u root pip install x",
    "sudo --user root pip install x",
    "sudo PIP_NO_INPUT=1 pip install x",
    "sudo env A=1 pip install x",
    "sudo /usr/bin/pip3 install x",
    "/usr/bin/sudo /usr/bin/env python3 -m pip install x",
    "doas pip install x",
    "doas -u root python3 -m pip install x",
    "sudo uv pip install --system x",
    "sudo UV_SYSTEM_PYTHON=1 uv pip install x",
    "UV_SYSTEM_PYTHON=1 sudo -E uv pip install x",
    "export UV_PIP_SYSTEM_PYTHON=true; sudo -E uv pip install x",
    "sudo sh -c 'pip install x'",
    "sh -c 'cd app && sudo pip install x'",
    "cd app && sudo pip install -r requirements.txt",
    "echo hi; sudo pip install x",
    "if true; then sudo pip install x; fi",
]
GUARD_OFF = [
    "pip config set global.break-system-packages true",
    "pip config set install.break-system-packages true",
    "pip config set user.break-system-packages 1",
    "pip3 config set global.break_system_packages yes",
    "python3 -m pip config set global.break-system-packages true",
    "pip config --global set global.break-system-packages true",
    "pip config --user set global.break-system-packages true",
    "pip config --site set global.break-system-packages 'true'",
    "sudo pip config set global.break-system-packages true",
    "sh -c 'pip config set global.break-system-packages true'",
    "cd app && pip config set global.break-system-packages true",
    "pip list; pip config set global.break-system-packages true",
    "printf '[pip]\\nbreak-system-packages = true\\n' >> ~/.config/uv/uv.toml",
    "echo 'break-system-packages = true' | tee -a uv.toml",
]
PLAIN = [
    "pip install numpy",
    "python3 -m venv .venv && .venv/bin/pip install -r requirements.txt",
    ".venv/bin/python -m pip install numpy",
    "uv pip install numpy",
    "uv add numpy",
    "npm install",
    "git clone --branch dev x && .venv/bin/pip install -e x",
    "PIP_BREAK_SYSTEM_PACKAGES=0 pip install numpy",
    "grep -rn -- --break-system-packages docs",
    "pip install --user x",
    ".venv/bin/pip install x",
    "sudo .venv/bin/pip install x",
    "sudo .venv/bin/python -m pip install x",
    "sudo /srv/app/venv/bin/pip install x",
    "sudo uv pip install x",
    "sudo apt install x",
    "sudo apt install python3-pip",
    "sudo pip list",
    "sudo python3 setup.py pip install",
    "sudo -v && pip install x",
    "pip config set global.break-system-packages false",
    "pip config unset global.break-system-packages",
    "pip config set global.index-url https://pypi.org/simple",
    "pip config list",
    "grep -rn 'sudo pip install' docs",
    "echo 'sudo pip install x' >> NOTES.md",
    "echo 'pip config set global.break-system-packages true' >> NOTES.md",
    "grep 'break-system-packages = true' uv.toml && npm install",
    "echo 'break-system-packages = true goes in uv.toml' >> NOTES.md",
]
SETTING = "[pip]\nbreak-system-packages = true\n"
FILES = [
    ("write_file", {"path": "uv.toml", "content": SETTING}),
    ("edit_file", {"path": "pyproject.toml", "old_text": "a", "new_text": SETTING}),
    ("multi_edit", {"edits": [{"path": "uv.toml", "old_text": "a", "new_text": SETTING}]}),
]
OTHER_FILES = [
    ("write_file", {"path": "NOTES.md", "content": SETTING}),
    ("write_file", {"path": "uv.toml", "content": SETTING.replace("true", "false")}),
]


def _auto(tmp_path, **more):
    auto = safety.AutoApprove(root=str(tmp_path), **more)
    auto.auto_mode = True
    return auto


def _case_asks(tmp_path, command):
    for tool in ("run_shell", "run_tests"):
        assert safety.auto_mode_asks(str(tmp_path), tool, {"command": command}), tool


def test_auto_mode_asks_before_a_forced_install(tmp_path):
    each_case(_case_asks, "command", FORCED + ADMIN + GUARD_OFF, tmp_path=tmp_path)


def _case_file_asks(tmp_path, call):
    assert safety.auto_mode_asks(str(tmp_path), *call)
    assert safety.always_asks(*call, str(tmp_path))  # not covered by "a" either
    assert safety._question(*call, "") == safety.FORCED_INSTALL_QUESTION


def test_a_file_that_turns_the_guard_off_asks_too(tmp_path):
    each_case(_case_file_asks, "call", FILES, tmp_path=tmp_path)


def _case_file_runs(tmp_path, call):
    assert safety.auto_mode_asks(str(tmp_path), *call) is None


def test_other_files_are_written_unasked(tmp_path):
    each_case(_case_file_runs, "call", OTHER_FILES, tmp_path=tmp_path)


def _case_runs(tmp_path, command):
    quiet = Console(file=io.StringIO())
    args = {"command": command}
    assert safety.confirm_action(quiet, "run_shell", args, "", _auto(tmp_path)) is True


def test_other_installs_run_unasked(tmp_path):
    each_case(_case_runs, "command", PLAIN, tmp_path=tmp_path)


def test_the_question_says_what_it_does_and_the_safe_way():
    for command in (FORCED[0], ADMIN[0], GUARD_OFF[0]):
        question = safety._question("run_shell", {"command": command}, "")
        assert "system's Python" in question and "guard" in question
        assert "virtual environment" in question
    assert "guard" not in safety._question("run_shell", {"command": PLAIN[0]}, "")


def test_a_one_shot_run_declines_and_names_no_flag(tmp_path):
    out = io.StringIO()
    auto = _auto(tmp_path, non_interactive=True)
    args = {"command": FORCED[0]}
    assert safety.confirm_action(Console(file=out, width=200), "run_shell", args, "", auto) is False
    assert "auto mode asks: this installs into the system's Python" in out.getvalue()
    assert safety.one_shot_flag("run_shell", args, str(tmp_path)) == ""


def test_a_no_sends_the_model_to_a_virtual_environment(tmp_path):
    auto = _auto(tmp_path, non_interactive=True)
    cfg = SimpleNamespace(root=str(tmp_path))
    quiet = Console(file=io.StringIO())
    args = {"command": FORCED[0]}
    said = agent._execute_tool(quiet, cfg, auto, "run_shell", args, None, set())
    assert said == safety.FORCED_INSTALL_DECLINED
    assert said.startswith("User declined") and ".venv" in said


def test_a_saved_rule_for_pip_does_not_cover_a_forced_install(tmp_path):
    auto = _auto(tmp_path, commands=["pip install"])
    assert not auto.command_allowed(FORCED[0])
    auto = _auto(tmp_path, commands=["pip config"])
    assert not auto.command_allowed(GUARD_OFF[0])
