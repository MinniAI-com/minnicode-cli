"""Where MinniCode's own memory files land, for the cache. Text delivered
mid-conversation is a cache write in every session; on the claude provider the files nearly
every coding session needs ride in the byte-stable system prompt instead, and running.md
arrives for a launch only, not for every command."""

from types import SimpleNamespace

from minni_code.engine import agent
from minni_code.memory import loader

TOOLS = [{"type": "function", "function": {"name": "read_file", "parameters": {}}}]


def _names(name, args=None, skip=(), failed=False, result="ok"):
    return loader.for_tool(name, failed, result, set(), args, skip)[1]


def test_a_plain_command_does_not_bring_running_md():
    assert _names("run_shell", {"command": "python -m pytest -q"}) == ["boundaries.md"]


def test_a_launch_brings_running_md():
    names = _names("run_shell", {"command": "python app.py", "background": True})
    assert names == ["boundaries.md", "running.md"]


def test_the_users_words_still_bring_running_md():
    assert loader.for_message("build a game and open it", set())[1] == ["running.md"]


def test_preloaded_files_are_never_delivered_again():
    skip = loader.PRELOADED_ON_CLAUDE
    assert _names("edit_file", {"path": "a.py"}, skip) == []
    assert _names("run_shell", {"command": "x"}, skip) == []
    assert _names("read_file", failed=True, result="refused: secret", skip=skip) == []
    assert loader.for_message("check my .env settings", set(), skip)[1] == []


def test_only_the_claude_provider_preloads():
    assert agent._preloaded(SimpleNamespace(provider="claude")) == loader.PRELOADED_ON_CLAUDE
    for other in ("openrouter", "nvidia", "local"):
        assert agent._preloaded(SimpleNamespace(provider=other)) == ()
