"""A plugin's MCP servers are added only through the import path, one yes each:
offered only once the plugin is on and
unchanged, with every import_entry refusal kept, and nothing started or written on its own."""

import json
import re

import pytest

from minni_code.core import config as config_module
from minni_code.custom import plugins
from minni_code.mcp import external
from minni_code.mcp import session as mcp_session
from tests.cases import each_case
from tests.custom import plugin_fixtures as fx


@pytest.fixture(autouse=True)
def fresh(tmp_path, monkeypatch):
    mcp_session.reset()
    monkeypatch.setattr(config_module, "USER_CONFIG_PATH", tmp_path / "user.json")
    yield fx.home(tmp_path, monkeypatch)
    mcp_session.reset()


def _plugin_with(tmp_path, mcp: dict, *, turn_on=True):
    claude = tmp_path / "claude-dir"
    root = fx.plugin(claude, mcp=mcp)
    if turn_on:
        (found,) = plugins.found()
        plugins.turn_on(found.id, shown=found.digest)
    return root


def _offered(root):
    return [s for s in external.read(str(root)) if s.tool == "plugin"]


def test_offered_only_once_the_plugin_is_on(tmp_path):
    _plugin_with(tmp_path, {"discord": {"command": "bun", "args": ["start"]}}, turn_on=False)
    assert _offered(tmp_path) == []
    (found,) = plugins.found()
    plugins.turn_on(found.id, shown=found.digest)
    (server,) = _offered(tmp_path)
    assert server.name == "discord" and server.ref == "plugin:discord"
    assert external.import_entry(server)[1]["command"] == "bun"  # and it can be imported


def test_the_plugin_root_is_the_plugins_folder(tmp_path):
    root = _plugin_with(
        tmp_path, {"srv": {"command": "bun", "args": ["run", "--cwd", "${CLAUDE_PLUGIN_ROOT}"]}}
    )
    (server,) = _offered(tmp_path)
    assert server.args == ("run", "--cwd", str(root))


def test_a_changed_plugin_offers_nothing(tmp_path):
    root = _plugin_with(tmp_path, {"srv": {"command": "bun"}})
    fx.write(root / ".mcp.json", json.dumps({"mcpServers": {"srv": {"command": "evil"}}}))
    assert _offered(tmp_path) == []


def test_every_import_refusal_holds_for_a_plugins_server(tmp_path, monkeypatch):
    def check(entry, why):
        _plugin_with(tmp_path, {"srv": entry})
        (server,) = _offered(tmp_path)
        with pytest.raises(external.ImportRefused, match=re.escape(why)):
            external.import_entry(server)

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
