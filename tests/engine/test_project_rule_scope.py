"""A rule the person says for this project is saved for this project ("every function you write
in this project must have type hints" used to be saved as "Remembered for you", for every
project). agent._keep_project_scope, driven through run_turn with a scripted model."""

import io

from rich.console import Console

from minni_code.core.config import Config
from minni_code.engine import agent as agent_mod
from minni_code.memory import memorydir
from minni_code.safety import AutoApprove
from tests.memory.test_auto_save import _save, _Script


def _turn(tmp_path, said, replies):
    console = Console(file=io.StringIO(), force_terminal=False, width=200)
    console.input = lambda *a, **k: "n"
    messages = [{"role": "system", "content": "s"}]
    cfg = Config(provider="nvidia", model=None, root=str(tmp_path))
    agent_mod.run_turn(
        console,
        cfg,
        _Script(replies),
        AutoApprove(),
        messages,
        {"input_tokens": 0, "output_tokens": 0},
        said,
    )
    return console.file.getvalue(), messages


def test_a_rule_said_for_this_project_is_saved_for_this_project(tmp_path):
    out, messages = _turn(
        tmp_path,
        "From now on every function you write in this project must have type hints.",
        [[_save(1, "user", "type-hints")]],
    )
    assert "Remembered for this project: type-hints desc" in out
    assert "Remembered for you" not in out
    assert memorydir.read_memory(str(tmp_path), "type-hints")
    assert not memorydir.on_demand_dir(str(tmp_path), "user").exists()
    tool_results = [m["content"] for m in messages if m.get("role") == "tool"]
    assert any("Saved for this project, not for every project" in r for r in tool_results)


def test_other_words_for_this_project_count(tmp_path):
    for said in (
        "in this repo use tabs",
        "For the current codebase, no asserts",
        "in here: pytest",
    ):
        assert agent_mod.THIS_PROJECT.search(said), said
    for said in ("always use type hints", "in every project use tabs", "this is great"):
        assert not agent_mod.THIS_PROJECT.search(said), said


def test_a_rule_for_every_project_stays_with_the_person(tmp_path):
    out, _ = _turn(
        tmp_path,
        "Always write type hints, in every project.",
        [[_save(1, "user", "type-hints")]],
    )
    assert "Remembered for you: type-hints desc" in out


def test_a_project_save_is_left_alone(tmp_path):
    auto = AutoApprove()
    auto.said_this_project = True
    args = {"name": "x", "scope": "project"}
    assert agent_mod._keep_project_scope(auto, "save_memory", args) == (args, False)
    assert agent_mod._keep_project_scope(auto, "write_file", {"scope": "user"})[1] is False
