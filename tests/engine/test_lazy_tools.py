"""The core tool set and the load_tools catalogue: every tool stays reachable,
the request carries full schemas only for the core set, and on the claude provider the tool
list never changes mid-session (its resumed session and prompt cache depend on that)."""

import io
from types import SimpleNamespace

from rich.console import Console

from minni_code.engine import agent
from minni_code.tools.schemas import CORE_TOOLS, TOOL_SCHEMAS, catalogue, full_instructions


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
    assert "file_outline" not in _names(agent.session_tool_schemas(cfg))
    _execute(cfg, "load_tools", {"names": ["file_outline"]})
    assert "file_outline" in _names(agent.session_tool_schemas(cfg))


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
    out = _execute(cfg, "file_outline", {"path": "a.py"})
    assert "def f" in out and "Unknown tool" not in out
    assert "file_outline" in _names(agent.session_tool_schemas(cfg))
