"""The core tool set and the load_tools catalogue: every tool stays reachable,
the request carries full schemas only for the core set, and on the claude provider the tool
list never changes mid-session (its resumed session and prompt cache depend on that)."""

import io
from types import SimpleNamespace

from rich.console import Console

from minni_code.core import tool_args
from minni_code.custom import changes as custom_changes
from minni_code.engine import agent
from minni_code.tools.schemas import (
    CATALOGUE_LINES,
    CORE_TOOLS,
    EVERY_TOOL,
    MCP_TOOL_SCHEMAS,
    TOOL_SCHEMAS,
    catalogue,
    full_instructions,
)
from tests.cases import each_case


def _cfg(tmp_path, provider="claude", test_command="python -m pytest"):
    return SimpleNamespace(provider=provider, test_command=test_command, root=str(tmp_path))


def _names(schemas):
    return [t["function"]["name"] for t in schemas]


def _execute(cfg, name, args):
    console = Console(file=io.StringIO(), width=120)
    return agent._execute_tool(console, cfg, agent.AutoApprove(), name, args)


def test_every_tool_is_in_the_core_set_or_the_catalogue(tmp_path):
    offered = agent.session_tool_schemas(_cfg(tmp_path))
    full = set(_names(offered)) - {"load_tools"}
    listed = {line.split("(", 1)[0] for line in catalogue(TOOL_SCHEMAS).splitlines()}
    assert full == CORE_TOOLS & set(_names(TOOL_SCHEMAS))
    assert full | listed == set(_names(TOOL_SCHEMAS))
    assert "load_tools" in _names(offered)


def test_elsewhere_a_loaded_tool_gets_its_full_schema(tmp_path):
    cfg = _cfg(tmp_path, provider="nvidia")
    assert "repo_map" not in _names(agent.session_tool_schemas(cfg))
    _execute(cfg, "load_tools", {"names": ["repo_map"]})
    assert "repo_map" in _names(agent.session_tool_schemas(cfg))


def _case_the_list_stays(name, tmp_path):
    cfg = _cfg(tmp_path, provider="nvidia")
    before = agent.session_tool_schemas(cfg)
    _execute(cfg, "load_tools", {"names": [name]})  # as a call by its name does
    assert name in _names(before) and agent.session_tool_schemas(cfg) == before


def test_the_end_of_a_task_does_not_change_the_tool_list(tmp_path):
    # Each of these joined the list on its first use, late in a task, and the provider then read
    # the whole conversation again as new: 70,000 tokens for a branch and a commit after 20 calls.
    ends = ["git_checkout_branch", "git_commit", "git_push", "pr_create", "file_outline"]
    each_case(_case_the_list_stays, "name", ends, tmp_path=tmp_path)


def test_each_one_line_tool_says_when_to_use_it_in_whole_sentences():
    # Cut at 90 characters, 11 of the 30 lines stopped in the middle of a sentence.
    assert set(CATALOGUE_LINES) == set(_names(TOOL_SCHEMAS)) - CORE_TOOLS
    for name, line in CATALOGUE_LINES.items():
        assert line.endswith(".") and len(line) <= 130 and "\u2014" not in line, name


def test_a_one_line_tool_shows_the_words_an_argument_takes():
    # Six took fixed words the line did not give, so a guess cost a round. They come from the
    # schema, so they cannot drift.
    lines = {line.split("(", 1)[0]: line for line in catalogue(TOOL_SCHEMAS).splitlines()}
    for tool in TOOL_SCHEMAS:
        fn = tool["function"]
        for arg, prop in fn["parameters"].get("properties", {}).items():
            if fn["name"] in lines and prop.get("enum"):
                assert f"={'|'.join(prop['enum'])}" in lines[fn["name"]], (fn["name"], arg)
    assert "github_token(action=status|remove|add, which?=saved|gh|both):" in lines["github_token"]


def _case_another_agents_name(name, ours, tmp_path):
    out = _execute(_cfg(tmp_path), name, {"command": "ls", "file_path": "a.py"})
    assert out.startswith(f"Unknown tool: {name}. Use {ours}(") and agent.toolresult.failed(out)
    assert f"{ours}: " in full_instructions(TOOL_SCHEMAS, [name])


def test_another_agents_name_for_a_tool_is_answered_with_ours(tmp_path):
    # "Unknown tool: grep" was all a model read, with no way on from it.
    each_case(
        _case_another_agents_name,
        "name, ours",
        [
            ("grep", "search_files"),
            ("bash", "run_shell"),
            ("Read", "read_file"),
            ("str_replace", "edit_file"),
            ("Read_File", "read_file"),
            ("functions.read_file", "read_file"),
            ("TodoWrite", "update_todos"),
        ],
        tmp_path=tmp_path,
    )


def test_a_name_nobody_uses_gets_no_guess(tmp_path):
    assert _execute(_cfg(tmp_path), "nope", {}) == "Unknown tool: nope"
    assert _execute(_cfg(tmp_path), "mcp__jira__search", {}) == "Unknown tool: mcp__jira__search"
    assert tool_args.ours("mcp__jira__search", EVERY_TOOL) == "mcp_call"  # with a server


def test_a_tool_this_session_does_not_have_is_never_named(tmp_path, monkeypatch):
    monkeypatch.setattr(custom_changes, "tools_off", lambda cfg: {"run_shell"})
    assert _execute(_cfg(tmp_path), "bash", {"command": "ls"}) == "Unknown tool: bash"
    assert "Use search_files(" in _execute(_cfg(tmp_path), "grep", {})


def test_none_of_the_other_names_is_one_of_ours():
    own = {tool_args._plain(name) for name in _names(TOOL_SCHEMAS + MCP_TOOL_SCHEMAS)}
    assert not own & set(tool_args._OURS)
    assert set(tool_args._OURS.values()) <= EVERY_TOOL


def test_load_tools_draws_nothing(tmp_path):
    # MinniCode's own plumbing (a raw "load_tools" line used to show between real steps).
    console = Console(file=io.StringIO(), width=120)
    agent._execute_tool(
        console, _cfg(tmp_path), agent.AutoApprove(), "load_tools", {"names": ["x"]}
    )
    assert console.file.getvalue() == ""


def test_load_tools_answers_with_the_full_instructions(tmp_path):
    out = _execute(_cfg(tmp_path), "load_tools", {"names": ["git_commit", "nope"]})
    assert "git_commit:" in out and '"message"' in out
    assert "Not a MinniCode tool: nope" in out
    assert "Name one or more" in full_instructions(TOOL_SCHEMAS, [])


def test_a_catalogued_tool_called_by_name_runs_and_counts_as_loaded(tmp_path):
    (tmp_path / "a.py").write_text("def f():\n    return 1\n", encoding="utf-8")
    cfg = _cfg(tmp_path, provider="openrouter")
    out = _execute(cfg, "repo_map", {})
    assert "a.py" in out and "Unknown tool" not in out
    assert "repo_map" in _names(agent.session_tool_schemas(cfg))
