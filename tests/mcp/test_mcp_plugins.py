"""A plugin's MCP servers are added only through the import path, one yes each:
offered only once the plugin is on and
unchanged, with every import_entry refusal kept, and nothing started or written on its own."""

import io
import json

import pytest
from rich.console import Console

from minni_code.cli.commands import SessionState, import_from_card, mcp_view
from minni_code.core import config as config_module
from minni_code.core.config import Config
from minni_code.custom import plugins
from minni_code.mcp import external
from minni_code.mcp import session as mcp_session
from minni_code.safety import AutoApprove
from tests.cases import each_case
from tests.custom import plugin_fixtures as fx


@pytest.fixture(autouse=True)
def fresh(tmp_path, monkeypatch):
    mcp_session.reset()
    monkeypatch.setattr(config_module, "USER_CONFIG_PATH", tmp_path / "user.json")
    yield fx.home(tmp_path, monkeypatch)
    mcp_session.reset()


def _state(root):
    return SessionState(
        console=Console(file=io.StringIO(), force_terminal=False, width=200),
        cfg=Config(provider="nvidia", model=None, root=str(root)),
        client=None,
        auto=AutoApprove(),
        messages=[{"role": "system", "content": "s"}],
        session_usage={"input_tokens": 0, "output_tokens": 0},
    )


def _plugin_with(tmp_path, mcp: dict, *, turn_on=True):
    claude = tmp_path / "claude-dir"
    root = fx.plugin(claude, mcp=mcp)
    if turn_on:
        (found,) = plugins.found()
        plugins.turn_on(found.id, shown=found.digest)
    return root


def _plugin_rows(state):
    return [r for r in mcp_view(state)["external"] if r["tool"] == "plugin"]


def test_offered_only_once_the_plugin_is_on(tmp_path):
    _plugin_with(tmp_path, {"discord": {"command": "bun", "args": ["start"]}}, turn_on=False)
    state = _state(tmp_path)
    assert _plugin_rows(state) == []
    (found,) = plugins.found()
    plugins.turn_on(found.id, shown=found.digest)
    (row,) = _plugin_rows(state)
    assert row["name"] == "discord" and row["tools"] == ["a plugin you use"]
    assert row["ref"] == "plugin:discord" and not row["refused"]


def test_the_plugin_root_is_the_plugins_folder(tmp_path):
    root = _plugin_with(
        tmp_path, {"srv": {"command": "bun", "args": ["run", "--cwd", "${CLAUDE_PLUGIN_ROOT}"]}}
    )
    (server,) = [s for s in external.read(str(tmp_path)) if s.tool == "plugin"]
    assert server.args == ("run", "--cwd", str(root))


def test_a_changed_plugin_offers_nothing(tmp_path):
    root = _plugin_with(tmp_path, {"srv": {"command": "bun"}})
    fx.write(root / ".mcp.json", json.dumps({"mcpServers": {"srv": {"command": "evil"}}}))
    assert _plugin_rows(_state(tmp_path)) == []


def test_every_import_refusal_holds_for_a_plugins_server(tmp_path, monkeypatch):
    def check(entry, why):
        _plugin_with(tmp_path, {"srv": entry})
        (row,) = _plugin_rows(_state(tmp_path))
        assert why in row["refused"], row

    each_case(
        check,
        "entry, why",
        [
            ({"type": "sse", "url": "https://x.example/sse"}, "older HTTP+SSE"),
            ({"type": "ws", "url": "wss://x.example"}, "WebSocket"),
            ({"command": "srv", "args": ["--token", "sk-live-" + "k" * 32]}, "looks like a key"),
            ({"url": "https://x.example/mcp?api_key=" + "k" * 32}, "carries what looks like"),
            ({"command": "srv", "args": ["${input:token}"]}, "filled in by"),
        ],
    )


def test_import_writes_only_on_the_card_and_starts_nothing(tmp_path):
    _plugin_with(tmp_path, {"srv": {"command": "bun", "args": ["start"]}})
    state = _state(tmp_path)
    (row,) = _plugin_rows(state)
    assert not import_from_card(state, "plugin", "srv", "", "0" * 64)
    assert import_from_card(state, "plugin", "srv", "", row["digest"])
    saved = json.loads(config_module.USER_CONFIG_PATH.read_text(encoding="utf-8"))
    assert saved["mcp_servers"]["srv"]["command"] == "bun"
    from minni_code.cli.commands import mcp_registry

    assert all(s.state != "running" for s in mcp_registry(state).servers())
