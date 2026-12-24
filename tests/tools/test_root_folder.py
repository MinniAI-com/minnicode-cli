"""The working root and MinniCode's own home.

The working root is whatever folder MinniCode is launched from -- like
Claude Code, no more folder-name lock (root guardrails: test_root_guardrails.py).
Everything MinniCode remembers -- settings, sessions, prompt history, user
memory and the backend key's .env -- lives in the user's own profile
(user_home_dir(), MINNI_CODE_HOME in tests), under a per-project folder keyed
by a slug of the root, never inside the project itself. The agent's own
tools can never see into that folder from within a project (fs.RESERVED_DIRS
still seals any path literally named .minni_code, as a second line of
defence).
"""

import subprocess
import sys
from pathlib import Path

import pytest

from minni_code.core import config as config_module
from minni_code.engine import sessions
from minni_code.tools import fs, git, search, shell
from minni_code.tools.fs import MEMORY_DIR_NAME, ToolError
from tests.cases import each_case

WIN = sys.platform == "win32"


def _args(**overrides):
    class Args:
        backend_url = "http://127.0.0.1:9"
        api_key = ""
        provider = None
        model = None

    for k, v in overrides.items():
        setattr(Args, k, v)
    return Args()


# ------------------------------------------------------- root follows cwd


def test_load_config_root_is_the_launch_directory(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    cfg = config_module.load_config(_args())
    assert Path(cfg.root) == tmp_path.resolve()


def test_load_config_does_not_create_a_minni_code_folder_in_the_root(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    config_module.load_config(_args())
    assert not (tmp_path / ".minni_code").exists()


def test_first_launch_does_not_git_init_the_cwd(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    config_module.ensure_user_home()
    assert not (tmp_path / ".git").exists()


# -------------------------------------------------- memory lives in home


def test_memory_dir_is_inside_the_user_home_never_inside_the_project(isolated_home, tmp_path):
    home = config_module.memory_dir(str(tmp_path))
    assert home.parent.parent == isolated_home
    assert home.parent.name == "projects"
    assert str(tmp_path) not in str(home)


def test_memory_dir_slug_is_stable_and_distinct(tmp_path_factory):
    a = tmp_path_factory.mktemp("a")
    b = tmp_path_factory.mktemp("b")
    assert config_module.memory_dir(str(a)) == config_module.memory_dir(str(a))
    assert config_module.memory_dir(str(a)) != config_module.memory_dir(str(b))


def test_every_memory_path_is_inside_the_user_home(isolated_home):
    assert config_module.USER_CONFIG_DIR == isolated_home
    assert config_module.USER_ENV_PATH == isolated_home / ".env"
    assert config_module.USER_CONFIG_PATH == isolated_home / "config.json"
    assert config_module.USER_MEMORY_PATH == isolated_home / "MINNI.md"
    assert sessions.SESSIONS_DIR == isolated_home / "sessions"


# --------------------------------------------------------- ensure_user_home


def test_ensure_user_home_creates_once_and_hardens_acl(monkeypatch, tmp_path):
    home = tmp_path / "home"
    monkeypatch.setattr(config_module, "USER_CONFIG_DIR", home)
    calls = []
    monkeypatch.setattr(config_module, "harden_acl", lambda path: calls.append(path) or True)

    created = config_module.ensure_user_home()
    assert created is True
    assert home.is_dir()
    assert (home / ".gitignore").read_text(encoding="utf-8") == "*\n"
    assert calls == [home]

    assert config_module.ensure_user_home() is False
    assert calls == [home]  # not hardened a second time


# -------------------------------------------------- sealed from the agent


def test_file_tools_refuse_the_memory_dir(tmp_path):
    home = config_module.ensure_memory_dir(str(tmp_path))
    (home / ".env").write_text("MINNI_API_KEY=secret\n", encoding="utf-8")
    (home / "config.json").write_text("{}", encoding="utf-8")
    root = str(tmp_path)
    for rel in (".minni_code/config.json", ".MINNI_CODE/config.json", "src/../.minni_code/x.json"):
        with pytest.raises(ToolError, match="settings, sessions and keys"):
            fs.read_file(root, rel)
        with pytest.raises(ToolError, match="settings, sessions and keys"):
            fs.write_file(root, rel, "x")
    # the .env there is refused twice over: secret file AND memory dir
    with pytest.raises(ToolError):
        fs.read_file(root, ".minni_code/.env")
    with pytest.raises(ToolError, match="settings, sessions and keys"):
        fs.list_dir(root, ".minni_code")
    assert ".minni_code" not in fs.list_dir(root, ".")


def test_search_skips_the_memory_dir(tmp_path):
    home = config_module.ensure_memory_dir(str(tmp_path))
    (home / "config.json").write_text('{"api_key": "NEEDLE"}', encoding="utf-8")
    (tmp_path / "a.py").write_text("NEEDLE = 1\n", encoding="utf-8")
    out = search.search_files(str(tmp_path), glob="*", pattern="NEEDLE")
    assert "a.py" in out
    assert ".minni_code" not in out


def _case_test_shell_gate_refuses_the_memory_dir(tmp_path, command):
    reason = shell.command_escape_reason(str(tmp_path), command)
    assert reason and "hands off" in reason


def test_shell_gate_refuses_the_memory_dir(tmp_path):
    each_case(
        _case_test_shell_gate_refuses_the_memory_dir,
        "command",
        [
            "type .minni_code\\.env",
            "cat .minni_code/config.json",
            "dir .MINNI_CODE",
            "python -c \"open('.minni_code/.env')\"",
            "copy .minni_code\\sessions\\x.json out.json",
        ],
        tmp_path=tmp_path,
    )


def test_shell_gate_still_allows_similar_names(tmp_path):
    assert shell.command_escape_reason(str(tmp_path), "python -m minni_code") is None
    assert shell.command_escape_reason(str(tmp_path), "cat src/minni_code/core/config.py") is None


def test_git_never_stages_the_memory_dir():
    assert git.must_not_stage(".minni_code/config.json")
    assert git.must_not_stage(".minni_code\\sessions\\a.json")
    assert git.must_not_stage(".MINNI_CODE/.env")
    assert not git.must_not_stage("src/minni_code/core/config.py")


def test_git_commit_leaves_out_the_memory_dir_even_if_untracked(repo):
    home = repo / MEMORY_DIR_NAME
    home.mkdir()
    (home / "config.json").write_text("{}", encoding="utf-8")  # no .gitignore on purpose
    (repo / "work.txt").write_text("done\n", encoding="utf-8")
    git.git_commit(str(repo), "add work")
    tracked = subprocess.run(
        ["git", "ls-files"], cwd=repo, capture_output=True, text=True, check=True
    ).stdout
    assert "work.txt" in tracked
    assert ".minni_code" not in tracked
