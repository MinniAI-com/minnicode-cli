"""What the turn loop asks an extension (minni_code/extensions.py), and what it does with none: a
terminal session gets no fleet, room or app browser from any environment variable."""

import io
import json
import time
from types import SimpleNamespace

import pytest
from rich.console import Console

from minni_code import extensions, safety
from minni_code.core import config as config_module
from minni_code.engine import agent
from minni_code.mcp import servers
from minni_code.mcp import tools as mcp_tools
from minni_code.memory import loader
from minni_code.safety import AutoApprove
from minni_code.safety import child_rules as rules

# What an orchestrator sets for its child agents, all of it at once.
CHILD = {
    "MINNI_FLEET_CHILD": "f1",
    "MINNI_FLEET_ROOM": "1",
    "MINNI_FLEET_HANDOFF": "1",
    "MINNI_FLEET_OUTSIDE": "1",
    "MINNI_FLEET_TASK_LIST": "pytest",
    "MINNI_FLEET_ALLOWED": json.dumps(["npm run deploy"]),
    "MINNICODE_DESKTOP": "1",
    "MINNICODE_BROWSER_MCP": "http://127.0.0.1:5555/mcp",
    "MINNICODE_BROWSER_TOKEN": "t",
}
APP_TOOLS = ("room_", "step_output", "safe_room_", "browser_")


def _names(cfg):
    return [t["function"]["name"] for t in agent.session_tool_schemas(cfg)]


def _console():
    return Console(file=io.StringIO(), force_terminal=False, width=200)


@pytest.fixture
def cfg(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)  # load_config takes the folder it is started in
    return config_module.load_config(SimpleNamespace())


@pytest.fixture
def every_switch(monkeypatch):
    for name, value in CHILD.items():
        monkeypatch.setenv(name, value)


def test_a_terminal_started_with_a_childs_environment_is_only_narrower(every_switch, cfg):
    """A child agent's command can start a second terminal, which inherits its environment."""
    names = _names(cfg)
    assert not [n for n in names if n.startswith(APP_TOOLS)]
    auto = AutoApprove(files=True, shell=True, full_auto=True, auto_mode=True, root=cfg.root)
    # Whatever its own flags say, nothing is approved for it: no edit in its folder, no plain
    # command, no ticked one.
    for tool, args in (
        ("write_file", {"path": "a.txt", "content": "x"}),
        ("run_shell", {"command": "git status"}),
        ("run_shell", {"command": "npm run deploy"}),
        ("mcp_start", {"server": "x"}),
        ("save_memory", {"name": "a", "content": "x"}),
    ):
        assert safety.confirm_action(_console(), tool, args, "", auto) is False, tool
    # The engine's own refusals for a child hold with nothing plugged in.
    for tool in ("git_push", "pr_create", "mcp_add", "customize", "browser_navigate", "chrome"):
        assert rules.refused(tool, {}), tool
    assert rules.refused("run_shell", {"command": "git push"})
    # It was handed data, so what it saves is marked as from outside.
    assert agent._memory_origin(cfg, auto, None).outside
    assert rules.tool_env({"GH_TOKEN": "x"})["GH_TOKEN"] == ""


def test_no_setting_gives_the_terminal_the_apps_tools_or_browser(every_switch, monkeypatch, cfg):
    monkeypatch.delenv("MINNI_FLEET_CHILD")
    assert not [n for n in _names(cfg) if n.startswith(APP_TOOLS)]
    assert "browser" not in servers.Registry(cfg.root).names()
    block = loader.environment_block(cfg, time.gmtime(0))
    assert "MinniBrowser" not in block and "safe room:" not in block
    said = agent._execute_tool(_console(), cfg, AutoApprove(), "room_post", {"text": "x"})
    assert said == "Unknown tool: room_post"


def _tool(name):
    return {"type": "function", "function": {"name": name, "description": "", "parameters": {}}}


class App(extensions.Extension):
    def __init__(self):
        self.ran = []

    def hidden_tools(self):
        return frozenset({"chrome"})

    def extra_tools(self, cfg):
        return [_tool("first")], [_tool("last")]

    def run_tool(self, console, cfg, auto, name, args):
        self.ran.append(name)
        return "mine" if name == "first" else None

    def refuse(self, tool_name, args):
        return "not now" if tool_name == "first" else None

    def environment_lines(self, cfg):
        return "before", "at the end"

    def more_knowledge(self, name):
        return "MORE" if name == "minnicode.md" else ""


def test_an_extensions_tools_go_around_the_mcp_tools_and_run_in_it(monkeypatch, cfg):
    app = App()
    extensions.plug_in(app)
    monkeypatch.setattr(mcp_tools, "offered", lambda cfg: True)
    assert _names(cfg)[-4:] == ["first", "mcp_tools", "mcp_call", "last"]
    auto = AutoApprove()
    assert agent._execute_tool(_console(), cfg, auto, "first", {}) == "mine"
    assert agent._execute_tool(_console(), cfg, auto, "nope", {}) == "Unknown tool: nope"
    assert app.ran == ["first", "nope"]


def test_an_extensions_refusal_holds_before_its_tool_runs(monkeypatch, cfg):
    app = App()
    extensions.plug_in(app)
    monkeypatch.setenv(rules.ENV, "f1")
    said = agent._execute_tool(_console(), cfg, AutoApprove(), "first", {})
    assert said == "Tool error: not now" and app.ran == []


def test_an_extensions_lines_go_around_the_memory_note(monkeypatch, cfg):
    from minni_code.memory import compile as compile_mod

    monkeypatch.setattr(compile_mod, "suggestion", lambda *a, **k: "split it")
    plain = loader.environment_block(cfg, time.gmtime(0))
    extensions.plug_in(App())
    block = loader.environment_block(cfg, time.gmtime(0))
    note = loader.NOTE_PREFIX + "split it\n"
    assert note in plain
    assert block == plain.replace(note, f"before\n{note}at the end\n")


def test_more_knowledge_goes_after_the_files_own_text():
    plain = loader.on_demand_text("minnicode.md")
    extensions.plug_in(App())
    assert loader.on_demand_text("minnicode.md") == f"{plain.rstrip()}\n\nMORE"
    assert "MORE" not in loader.on_demand_text("running.md")
