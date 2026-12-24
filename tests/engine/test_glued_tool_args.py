"""Kimi K3.1 Pro on OpenRouter joined an argument's name and value into one key. MinniCode
repairs a sure case and names the expected shape otherwise."""

import json

from minni_code.core.config import Config
from minni_code.engine import agent
from minni_code.engine.agent import EXECUTORS, TOOL_SCHEMAS, _invoke_tool, _parse_call


def _call(name: str, args: dict) -> dict:
    return {"id": "c1", "function": {"name": name, "arguments": json.dumps(args)}}


def test_a_joined_path_is_split_back_into_its_argument():
    # The exact arguments from a real session.
    name, _, args, error = _parse_call(
        _call("repo_map", {"max_chars": 20000, "pathC:\\Work\\demo": ""})
    )
    assert error is None
    assert args == {"max_chars": 20000, "path": "C:\\Work\\demo"}


def test_a_repaired_call_runs(tmp_path):
    (tmp_path / "a.py").write_text("x = 1\n", encoding="utf-8")
    cfg = Config(provider="nvidia", model=None, root=str(tmp_path))
    _, _, args, _ = _parse_call(_call("repo_map", {"max_chars": 2000, f"path{tmp_path}": ""}))
    out, failed = _invoke_tool(cfg, "repo_map", args)
    assert not failed, out
    assert "Invalid arguments" not in out


def test_a_lost_value_is_never_guessed_and_the_shape_is_named(tmp_path):
    # The pattern's name was joined to the path's value: the real pattern is gone.
    broken = {
        "path": "C:\\Work\\demo\\agent.py",
        "patternC:\\Work\\demo\\agent.py": "",
    }
    _, _, args, error = _parse_call(_call("search_files", broken))
    assert error is None
    assert args == broken
    out, failed = _invoke_tool(
        Config(provider="nvidia", model=None, root=str(tmp_path)), "search_files", args
    )
    assert failed
    assert out.startswith("Invalid arguments for search_files")
    assert "joined into one key" in out
    assert '"pattern": "..."' in out and '"path": "..."' in out
    assert "unexpected keyword argument" not in out


def test_an_unknown_argument_names_the_shape_not_pythons_words(tmp_path):
    out, failed = _invoke_tool(
        Config(provider="nvidia", model=None, root=str(tmp_path)), "read_file", {"pth": "a.py"}
    )
    assert failed
    assert out.startswith("Invalid arguments for read_file")
    assert "unexpected keyword argument" not in out
    assert '"path": "..."' in out and "required: path" in out


def test_a_known_key_or_a_real_value_is_left_alone():
    args = {"path": "src", "pattern": "def main"}
    assert (
        agent.tool_args.unglued(TOOL_SCHEMAS, "search_files", args, EXECUTORS["search_files"])
        == args
    )
    odd = {"pathX": "not empty"}
    assert agent.tool_args.unglued(TOOL_SCHEMAS, "read_file", odd, EXECUTORS["read_file"]) == odd


def test_a_repair_that_would_not_bind_is_not_made():
    # read_file has a path already: a second joined path is not a sure repair.
    args = {"path": "a.py", "pathb.py": ""}
    assert agent.tool_args.unglued(TOOL_SCHEMAS, "read_file", args, EXECUTORS["read_file"]) == args


def test_a_parameter_name_with_an_arg_tail_is_that_parameter():
    # On Haiku, save_memory came three times in a row with "name_arg".
    sent = {"name_arg": "kimiracers-run-tests", "description": "How to run the tests"}
    _, _, args, error = _parse_call(_call("save_memory", sent))
    assert error is None
    assert args == {"name": "kimiracers-run-tests", "description": "How to run the tests"}


def test_a_tail_is_never_taken_over_the_real_parameter():
    sent = {"name": "real", "name_arg": "other", "description": "d"}
    _, _, args, _ = _parse_call(_call("save_memory", sent))
    assert args == sent


def test_a_call_named_after_one_of_its_own_values_is_the_tool_its_arguments_fit():
    """On Haiku, save_memory was sent as a tool called kimiracers_ghost, three in a row."""
    memory = {"name": "kimiracers_ghost", "description": "d", "type": "project", "content": "c"}

    def call(name, args):
        return _parse_call({"function": {"name": name, "arguments": json.dumps(args)}})[0]

    assert call("kimiracers_ghost", memory) == "save_memory"
    assert call("kimiracers-ghost", memory) == "save_memory"
    # Not one of its values, an argument the tool does not have, or one it needs missing.
    assert call("remember_this", memory) == "remember_this"
    assert call("kimiracers_ghost", {**memory, "extra": 1}) == "kimiracers_ghost"
    assert call("kimiracers_ghost", {"name": "kimiracers_ghost"}) == "kimiracers_ghost"
    # A path as the name fits several tools that take only a path: nothing is guessed.
    assert call("game.py", {"path": "game.py"}) == "game.py"
    # A real tool is never renamed.
    assert call("read_file", {"path": "read_file"}) == "read_file"
