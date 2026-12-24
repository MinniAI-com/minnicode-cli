"""The Control Case switch:
MINNI_CONTROL_CASE=pre-interface runs this build with MinniCode's memory as in 0.5.0, so the
bench can compare it with the interface on the same build, model and tasks."""

import hashlib
import io
import os
import subprocess
import sys
from pathlib import Path

import pytest
from rich.console import Console

from minni_code import memory
from minni_code.cli.commands import SessionState, handle_command
from minni_code.core.config import Config
from minni_code.memory import control, loader
from minni_code.safety import AutoApprove
from minni_code.tools import memory_tools

ROOT = Path(__file__).resolve().parents[2]
COPY = ROOT / "src" / "minni_code" / "memory" / "control" / "AlwaysOnMemory-0.5.0.md"


def _cfg(root, **kw) -> Config:
    return Config(
        provider="nvidia",
        model=None,
        root=str(root),
        user_memory_path=str(root / "none.md"),
        **kw,
    )


@pytest.fixture
def pre(monkeypatch):
    monkeypatch.setenv(control.CONTROL_ENV, control.PRE_INTERFACE)


def _split_project(root):
    from minni_code.memory import compile as mc

    (root / "MINNI.md").write_bytes(
        b"# p\n\n## Overview\nA tool.\n\n## Gotchas\n- pdf tests need fonts.\n"
    )
    mc.write_plan(
        str(root), mc.plan_split(str(root), mc.layouts("MINNI.md")[0]), today="2026-10-13"
    )


def test_the_0_5_0_copy_matches_its_pin_and_the_tag():
    expected, name = (COPY.parent / (COPY.name + ".sha256")).read_text(encoding="utf-8").split()
    assert name == COPY.name
    actual = hashlib.sha256(COPY.read_bytes().replace(b"\r\n", b"\n")).hexdigest()
    assert actual == expected, "the 0.5.0 copy changed; it is a frozen measurement baseline"
    tagged = subprocess.run(
        ["git", "show", "minnicode-v0.5.0:minni_code/AlwaysOnMemory.md"],
        cwd=ROOT,
        capture_output=True,
    )
    if tagged.returncode == 0:  # a shallow CI checkout may not have the tag
        assert hashlib.sha256(tagged.stdout.replace(b"\r\n", b"\n")).hexdigest() == expected


def test_off_the_prompt_is_todays(tmp_path, monkeypatch):
    monkeypatch.delenv(control.CONTROL_ENV, raising=False)
    prompt = memory.load_system_prompt(_cfg(tmp_path))
    assert prompt.startswith(loader._always_on_prompt())
    assert "control case" not in prompt and "=== ENVIRONMENT" not in prompt


def test_on_the_prompt_opens_with_0_5_0_and_ends_with_the_facts(tmp_path, pre):
    cfg = _cfg(tmp_path)
    prompt = memory.load_system_prompt(cfg)
    assert prompt.startswith(control.always_on_0_5_0())
    assert loader._always_on_prompt() not in prompt
    assert prompt.rstrip().endswith(loader.ENV_END)
    assert "control case: pre-interface" in prompt


def test_on_there_is_no_environment_turn_and_the_prompt_tracks_the_facts(repo, pre):
    cfg = _cfg(repo)
    messages = [{"role": "system", "content": memory.load_system_prompt(cfg)}]
    assert memory.ensure_environment(messages, cfg) is False
    assert len(messages) == 1
    assert "git: clean" in messages[0]["content"]
    (repo / "new.txt").write_bytes(b"x\n")
    memory.ensure_environment(messages, cfg)
    assert len(messages) == 1 and "git: 1 changed" in messages[0]["content"]


def test_on_nothing_is_delivered(tmp_path, pre):
    _split_project(tmp_path)
    loaded = set()
    assert loader.for_message("commit this and push the branch", loaded) == ("", [])
    assert loader.for_tool("edit_file", False, "ok", loaded) == ("", [])
    assert loader.for_project_message(str(tmp_path), "MINNI.md", "pdf tests", loaded) == ("", [])
    assert loaded == set()
    with pytest.raises(memory_tools.ToolError):
        memory_tools.recall_memory(str(tmp_path), "gotchas")


def test_on_agents_md_is_not_read(tmp_path, pre):
    (tmp_path / "AGENTS.md").write_bytes(b"# p\n\nUse uv.\n")
    prompt = memory.load_system_prompt(_cfg(tmp_path))
    assert "Use uv." not in prompt and "AGENTS.md loaded" not in prompt


def test_off_delivery_and_agents_md_still_work(tmp_path, monkeypatch):
    monkeypatch.delenv(control.CONTROL_ENV, raising=False)
    _split_project(tmp_path)
    text, labels = loader.for_project_message(str(tmp_path), "MINNI.md", "pdf tests", set())
    assert labels == ["project/gotchas.md"]


def test_status_says_the_control_case_is_on(tmp_path, pre):
    cfg = _cfg(tmp_path)
    state = SessionState(
        console=Console(file=io.StringIO(), force_terminal=False, width=200),
        cfg=cfg,
        client=None,
        auto=AutoApprove(),
        messages=[{"role": "system", "content": memory.load_system_prompt(cfg)}],
        session_usage={"input_tokens": 0, "output_tokens": 0},
    )
    handle_command("/status", state)
    assert "control:  pre-interface" in state.console.file.getvalue()


def test_an_unknown_value_stops_startup(monkeypatch):
    monkeypatch.setenv(control.CONTROL_ENV, "pre-interfac")
    with pytest.raises(SystemExit, match="not a control case"):
        control.control_case()
    monkeypatch.setenv(control.CONTROL_ENV, "")
    assert control.control_case() == ""


def test_an_unknown_value_stops_the_cli_before_anything_runs(tmp_path):
    env = {"MINNI_CONTROL_CASE": "typo", "MINNI_CODE_HOME": str(tmp_path / "home")}
    r = subprocess.run(
        [sys.executable, "-m", "minni_code", "-p", "hi", "--json"],
        cwd=tmp_path,
        env={**os.environ, **env},
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert r.returncode != 0 and "not a control case" in r.stderr
    assert not (tmp_path / "home").exists()  # stopped before MinniCode's home was created
