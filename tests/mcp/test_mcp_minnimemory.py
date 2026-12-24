"""MinniMemoryMCP as an optional add-on (mcp/minnimemory.py): one command adds it after the
licence words and a yes, one removes it, nothing needs Node.js until then, and where AGENTS.md
is MinniCode's own memory file the package's two writing tools are refused."""

import io
import json
import shutil
import sys
from pathlib import Path

import pytest
from rich.console import Console

from minni_code.cli.commands import SessionState, handle_command
from minni_code.core import config as config_module
from minni_code.core.config import Config
from minni_code.mcp import minnimemory, session
from minni_code.mcp import tools as mcp_tools
from minni_code.safety import AutoApprove
from tests.cases import each_case

FAKE = Path(__file__).parent.parent / "fixtures" / "mcp_fake_server.py"


@pytest.fixture(autouse=True)
def _fresh_session():
    session.reset()
    yield
    session.reset()


def _state(root, answers=()):
    buf, left = io.StringIO(), list(answers)
    console = Console(file=buf, force_terminal=False, width=400)
    state = SessionState(
        console=console,
        cfg=Config(provider="nvidia", model=None, root=str(root)),
        client=None,
        auto=AutoApprove(),
        messages=[{"role": "system", "content": "s"}],
        session_usage={"input_tokens": 0, "output_tokens": 0},
    )
    console.input = lambda *a, **k: left.pop(0)
    return state, buf


def _saved() -> dict:
    try:
        text = config_module.USER_CONFIG_PATH.read_text(encoding="utf-8")
    except OSError:
        return {}
    return json.loads(text).get("mcp_servers") or {}


def test_one_command_adds_it_after_the_licence_words_and_a_yes_and_one_removes_it(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(minnimemory, "node_problem", lambda: "")
    state, buf = _state(tmp_path, ["n", "y", "y"])
    handle_command("/mcp add minnimemory", state)
    said = buf.getvalue()
    for words in ("separate package from npm", "free for personal use", "Use at work needs"):
        assert words in said, words
    assert minnimemory.LICENSE_URL in said and "open source" not in said.lower()
    assert "Nothing changed" in said and _saved() == {}
    handle_command("/mcp add minnimemory", state)
    assert _saved()["minnimemory"] == minnimemory.ENTRY
    assert "minnimemory" in session.registry(str(tmp_path)).names()
    assert "MinniMemoryMCP" in state.messages[0]["content"]
    handle_command("/mcp remove minnimemory", state)
    assert _saved() == {} and "npx -y minnimemory undo" in buf.getvalue()


def test_without_node_it_says_what_to_install_and_writes_nothing(tmp_path, monkeypatch):
    def none(name):
        return None

    monkeypatch.setattr(minnimemory.shutil, "which", none)
    state, buf = _state(tmp_path)
    handle_command("/mcp add minnimemory", state)
    said = buf.getvalue().strip()
    assert "Node.js 18.3 or later" in said and minnimemory.NODE_URL in said
    assert len(said.splitlines()) == 1 and _saved() == {}


def test_an_old_node_is_named(monkeypatch):
    def case(monkeypatch, version, ok):
        class Out:
            stdout = version + "\n"

        monkeypatch.setattr(minnimemory.shutil, "which", lambda name: name)
        monkeypatch.setattr(minnimemory.subprocess, "run", lambda *a, **k: Out)
        problem = minnimemory.node_problem()
        assert (problem == "") is ok
        assert ok or version in problem

    rows = [("v18.2.0", False), ("v18.3.0", True), ("v24.1.0", True), ("", True)]
    each_case(case, "version, ok", rows, monkeypatch=monkeypatch)


def test_the_package_is_known_by_its_command():
    def case(words, mine):
        assert minnimemory.is_it(words[0], words[1:]) is mine

    rows = [
        (["npx", "-y", "minnimemory"], True),
        (["npx.cmd", "-y", "minnimemory@1.7.0"], True),
        (["node", "/usr/lib/node_modules/minnimemory/pkg/cli.js", "mcp"], True),
        (["node", "C:\\npm\\node_modules\\minnimemory\\pkg\\cli.js", "mcp"], True),
        (["npx", "-y", "not-minnimemory"], False),
        (["npx", "-y", "minnimemory-other"], False),
        ([""], False),
    ]
    each_case(case, "words, mine", rows)


def test_the_model_cannot_add_it_past_the_licence_words(tmp_path):
    state, _ = _state(tmp_path)
    args = {"name": "memory", "command": "npx", "args": ["-y", "minnimemory"]}
    with pytest.raises(mcp_tools.McpError, match="/mcp add minnimemory"):
        mcp_tools._add(state.console, state.cfg, state.auto, args)
    assert _saved() == {}


def test_minnicodes_own_memory_file_stays_its_own(tmp_path, monkeypatch):
    """A real server process from a folder named as the package is, so it is known by its path."""

    def case(tmp_path, monkeypatch, memory_file, refused):
        folder = tmp_path / "minnimemory"
        folder.mkdir()
        server = shutil.copy(FAKE, folder / "server.py")
        entry = {"command": sys.executable, "args": [str(server)]}
        config_module.USER_CONFIG_PATH.write_text(
            json.dumps({"mcp_servers": {"mm": entry}}), encoding="utf-8"
        )
        monkeypatch.setattr(minnimemory, "WRITERS", ("echo",))
        monkeypatch.setattr("minni_code.safety.ask", lambda console, prompt: "y")
        state, buf = _state(tmp_path)
        state.cfg.memory_file = memory_file
        call = {"server": "mm", "tool": "echo", "arguments": {"text": "hello"}}
        said = mcp_tools._call(state.console, state.cfg, state.auto, call)
        assert said.startswith("Refused") is refused
        assert ("MinniCode's memory stays in charge" in buf.getvalue()) is refused

    rows = [("AGENTS.md", True), ("CLAUDE.md", True), ("MINNI.md", False)]
    each_case(
        case,
        "memory_file, refused",
        rows,
        autouse=("_fresh_session",),
        tmp_path=tmp_path,
        monkeypatch=monkeypatch,
    )
