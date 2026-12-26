"""The terminal keeps each project's notes in MinniCode's home, never in the project:
load_config(notes_in_home=True),
the one-time copy of a repo's old notes, the file jail's one opening into the home, delivery,
recall and /remember."""

import argparse
import io
import json
import os

import pytest
from rich.console import Console

from minni_code import memory
from minni_code.cli.commands import SessionState, handle_command
from minni_code.core import config as config_module
from minni_code.engine import agent, session_life
from minni_code.memory import loader, project
from minni_code.safety import AutoApprove
from minni_code.tools import fs
from minni_code.tools.fs import ToolError
from minni_code.tools.memory_tools import recall_memory
from tests import child_env

SPLIT_STUB = (
    "<!-- minnimemory:stub v1 -->\n# Demo\n\n## Commands\n- test: pytest\n\n"
    '# OnDemandMemory (recall_memory("<name>") opens one)\n'
    "- gotchas: the release tag, gotchas\n"
)


def _load(root, monkeypatch):
    monkeypatch.chdir(root)
    return config_module.load_config(argparse.Namespace(), notes_in_home=True)


def _project(tmp_path, name="Demo"):
    root = tmp_path / name
    root.mkdir()
    return root


def _state(cfg):
    return SessionState(
        console=Console(file=io.StringIO(), force_terminal=False, width=200),
        cfg=cfg,
        client=None,
        auto=AutoApprove(),
        messages=[{"role": "system", "content": memory.load_system_prompt(cfg)}],
        session_usage={"input_tokens": 0, "output_tokens": 0},
    )


def test_the_terminal_keeps_the_notes_in_the_home(tmp_path, monkeypatch):
    root = _project(tmp_path)
    cfg = _load(root, monkeypatch)
    assert cfg.memory_root == str(config_module.notes_dir(os.path.realpath(root)))
    assert config_module.mem_root(cfg) == cfg.memory_root
    assert cfg.memory_file == "MINNI.md"
    assert os.path.realpath(config_module.user_home_dir()) in os.path.realpath(cfg.memory_root)


def test_serve_and_a_hand_built_config_keep_the_notes_in_the_project(tmp_path, monkeypatch):
    root = _project(tmp_path)
    monkeypatch.chdir(root)
    cfg = config_module.load_config(argparse.Namespace())
    assert cfg.memory_root == "" and config_module.mem_root(cfg) == cfg.root


def test_a_child_agent_or_run_child_keeps_its_parents_layout(monkeypatch):
    assert config_module.notes_in_home()
    monkeypatch.setenv(child_env.CHILD, "1")
    assert not config_module.notes_in_home()


def test_a_repo_minni_md_and_its_split_are_copied_home_once(tmp_path, monkeypatch):
    root = _project(tmp_path)
    (root / "MINNI.md").write_bytes(SPLIT_STUB.replace("\n", "\r\n").encode())
    mods = root / ".minnicode" / "OnDemandMemory"
    mods.mkdir(parents=True)
    (mods / "gotchas.md").write_text("## Gotchas\n- the tag needs a v\n", encoding="utf-8")
    (root / ".minnicode" / "manifest.json").write_text('{"source": "MINNI.md"}\n')
    before = {p: p.read_bytes() for p in root.rglob("*") if p.is_file()}

    cfg = _load(root, monkeypatch)
    notes = cfg.memory_root
    assert not os.path.exists(os.path.join(notes, "MINNI.md"))  # only after a yes
    project.copy_home(str(root), notes)
    assert open(os.path.join(notes, "MINNI.md"), "rb").read() == (root / "MINNI.md").read_bytes()
    assert os.path.isfile(os.path.join(notes, ".minnicode", "OnDemandMemory", "gotchas.md"))
    assert os.path.isfile(os.path.join(notes, project.COPIED_MARK))
    assert {p: p.read_bytes() for p in root.rglob("*") if p.is_file()} == before  # untouched

    # Once: a home copy the user deletes is not brought back, and the repo file stays unread.
    os.remove(os.path.join(notes, "MINNI.md"))
    (root / "MINNI.md").write_text("# Demo\n\n## Notes\n- REPO ONLY\n", encoding="utf-8")
    cfg = _load(root, monkeypatch)
    assert not os.path.exists(os.path.join(cfg.memory_root, "MINNI.md"))
    assert "REPO ONLY" not in memory.load_system_prompt(cfg)


def test_an_apps_agents_md_stub_is_copied_home_with_its_source_renamed(tmp_path, monkeypatch):
    from minni_code import workspace

    root = _project(tmp_path)
    (root / "AGENTS.md").write_text(SPLIT_STUB, encoding="utf-8")
    (root / ".minnimemory").mkdir()
    (root / ".minnimemory" / "manifest.json").write_text("{}\n")
    (root / ".minnicode").mkdir()
    (root / ".minnicode" / "manifest.json").write_text('{"source": "AGENTS.md", "x": 1}\n')
    monkeypatch.setattr(workspace, "project_for", lambda *a, **k: object())

    cfg = _load(root, monkeypatch)
    notes = cfg.memory_root
    project.copy_home(str(root), notes)
    assert open(os.path.join(notes, "MINNI.md"), encoding="utf-8").read() == SPLIT_STUB
    manifest = json.load(open(os.path.join(notes, ".minnicode", "manifest.json")))
    assert manifest == {"source": "MINNI.md", "x": 1}
    assert (root / "AGENTS.md").read_text(encoding="utf-8") == SPLIT_STUB
    prompt = memory.load_system_prompt(cfg)
    assert "the project's own agent notes" not in prompt  # the stub is not loaded twice


def test_a_projects_own_agents_md_is_never_copied(tmp_path, monkeypatch):
    root = _project(tmp_path)
    (root / "AGENTS.md").write_text("# Theirs\n- run make\n", encoding="utf-8")
    cfg = _load(root, monkeypatch)
    assert project.copy_due(str(root), cfg.memory_root) == ""  # so nobody is asked
    assert project.copy_home(str(root), cfg.memory_root) == ""
    assert not os.path.exists(os.path.join(cfg.memory_root, "MINNI.md"))
    assert "run make" in memory.load_system_prompt(cfg)  # still read, read only


def test_the_home_notes_are_what_loads(tmp_path, monkeypatch):
    root = _project(tmp_path)
    cfg = _load(root, monkeypatch)
    os.makedirs(cfg.memory_root, exist_ok=True)
    with open(os.path.join(cfg.memory_root, "MINNI.md"), "w", encoding="utf-8") as f:
        f.write("# Demo\n\n## Commands\n- test: HOME-NOTES\n")
    prompt = memory.load_system_prompt(cfg)
    assert "HOME-NOTES" in prompt and "kept in MinniCode's home" in prompt
    env = loader.environment_block(cfg)
    assert "MINNI.md present" in env and "notes folder:" in env


def test_the_file_tools_reach_this_projects_notes_and_nothing_else_in_the_home(
    tmp_path, monkeypatch
):
    root = _project(tmp_path)
    cfg = _load(root, monkeypatch)
    home = config_module.user_home_dir()
    fs.write_file(cfg.root, os.path.join(cfg.memory_root, "MINNI.md"), "# Demo\n")
    assert os.path.isfile(os.path.join(cfg.memory_root, "MINNI.md"))
    other = config_module.notes_dir(str(tmp_path / "Other"))
    for target in (home / "MINNI.md", home / "config.json", other / "MINNI.md"):
        with pytest.raises(ToolError):
            fs.write_file(cfg.root, str(target), "x")
    with pytest.raises(ToolError):
        fs.write_file(cfg.root, os.path.join(cfg.memory_root, ".minnicode", "manifest.json"), "{}")


def test_init_names_the_notes_folder_and_a_model_write_refreshes_it(tmp_path, monkeypatch):
    root = _project(tmp_path)
    cfg = _load(root, monkeypatch)
    text = session_life.init_instruction(cfg)
    assert os.path.join(cfg.memory_root, "MINNI.md") in text
    assert "Never write MINNI.md or .minnicode/ inside the project" in text
    full = os.path.join(cfg.memory_root, "MINNI.md")
    assert agent._memory_paths(cfg, "write_file", {"path": full}) == ["MINNI.md"]
    assert agent._memory_paths(cfg, "write_file", {"path": "src/a.py"}) == []
    hand_built = config_module.Config(provider="nvidia", model=None, root=str(root))
    assert session_life.init_instruction(hand_built) == session_life.INIT_INSTRUCTION.format(
        memory_file="MINNI.md"
    )


def test_remember_writes_the_home_notes_and_not_the_project(tmp_path, monkeypatch):
    root = _project(tmp_path)
    cfg = _load(root, monkeypatch)
    state = _state(cfg)
    handle_command("/remember gotcha the tag needs a v", state)
    notes = open(os.path.join(cfg.memory_root, "MINNI.md"), encoding="utf-8").read()
    assert "the tag needs a v" in notes and notes.startswith("# Demo")
    assert sorted(p.name for p in root.iterdir()) == []


def test_a_split_module_in_the_home_is_delivered_and_recalled(tmp_path, monkeypatch):
    root = _project(tmp_path)
    cfg = _load(root, monkeypatch)
    mods = os.path.join(cfg.memory_root, ".minnicode", "OnDemandMemory")
    os.makedirs(mods)
    with open(os.path.join(cfg.memory_root, "MINNI.md"), "w", encoding="utf-8") as f:
        f.write(SPLIT_STUB)
    with open(os.path.join(mods, "README.md"), "w", encoding="utf-8") as f:
        f.write("| `gotchas.md` | release tag |\n")
    with open(os.path.join(mods, "gotchas.md"), "w", encoding="utf-8") as f:
        f.write("## Gotchas\n- MODULE-TEXT\n")
    loaded = set()
    extra, labels = loader.for_project_message(
        cfg.memory_root, cfg.memory_file, "cut a release tag", loaded, host_root=cfg.root
    )
    assert labels and "MODULE-TEXT" in extra
    assert "MODULE-TEXT" in recall_memory(cfg.root, "gotchas")


def test_a_repos_subfolder_works_there_and_shares_the_repos_memory(tmp_path, monkeypatch):
    import subprocess

    from minni_code.memory import memorydir

    top = _project(tmp_path, "Repo")
    subprocess.run(["git", "init", "-q", str(top)], check=True)
    (top / "AGENTS.md").write_text("# Repo\n- run TOP-AGENTS\n", encoding="utf-8")
    (top / "src").mkdir()
    cfg_sub = _load(top / "src", monkeypatch)
    assert os.path.realpath(cfg_sub.root) == os.path.realpath(top / "src")  # works where typed
    assert "TOP-AGENTS" in memory.load_system_prompt(cfg_sub)  # the repo's notes, read only
    memorydir.write_memory(cfg_sub.root, "a-fact", "d", "project", "SHARED-FACT")
    cfg_top = _load(top, monkeypatch)
    assert cfg_top.memory_root == cfg_sub.memory_root  # one notes folder for the repo
    assert "SHARED-FACT" in memorydir.read_memory(cfg_top.root, "a-fact")


def test_a_repos_old_minni_md_at_the_top_is_copied_from_a_subfolder(tmp_path, monkeypatch):
    import subprocess

    top = _project(tmp_path, "Repo")
    subprocess.run(["git", "init", "-q", str(top)], check=True)
    (top / "MINNI.md").write_text("# Repo\n\n## Commands\n- test: TOP-NOTES\n", encoding="utf-8")
    (top / "src").mkdir()
    cfg = _load(top / "src", monkeypatch)
    project.copy_home(fs.project_top(cfg.root), cfg.memory_root)
    assert "TOP-NOTES" in memory.load_system_prompt(cfg)
    assert not (top / "src" / "MINNI.md").exists()


def test_a_launch_makes_no_notes_folder_until_something_is_saved(tmp_path, monkeypatch):
    """Made at every launch, 186 of 187 notes folders in a real home were empty, one for each
    place MinniCode had ever been started."""
    root = _project(tmp_path)
    cfg = _load(root, monkeypatch)
    assert not os.path.exists(cfg.memory_root)
    handle_command("/remember gotcha the tag needs a v", _state(cfg))
    assert os.path.isfile(os.path.join(cfg.memory_root, "MINNI.md"))
