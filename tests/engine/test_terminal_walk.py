"""A walk of the dev terminal: what the screen showed that it should not. Each test names its
item."""

# The terminal walk's tests are split by what each one protects; the rest:
#  tests/cli/test_terminal_walk.py, tests/llm/test_terminal_walk.py,
#  tests/memory/test_terminal_walk.py, tests/tools/test_terminal_walk.py

from minni_code.engine import agent
from minni_code.engine.agent import _run_tool_loop
from minni_code.safety import AutoApprove
from tests.engine.test_turn_rollback import Scripted, _cfg, _console, _usage

# --- 25: a turn that ends silent gets one closing line ---------------------------------------


def test_a_turn_that_ends_silent_is_asked_once_for_a_closing_line(tmp_path):
    (tmp_path / "d1").mkdir()
    client = Scripted([[("list_dir", {"path": "d1"})], "", ""])
    messages = [{"role": "user", "content": "look"}]
    _run_tool_loop(_console(), _cfg(tmp_path), client, AutoApprove(), messages, _usage(), stats={})
    asked = [m for m in messages if m["role"] == "user" and m["content"] == agent.CLOSING_NUDGE]
    assert len(asked) == 1 and client.calls == 3
