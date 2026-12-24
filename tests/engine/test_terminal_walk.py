"""A walk of the dev terminal: what the screen showed that it should not. Each test names its
item."""

# The terminal walk's tests are split by what each one protects; the rest:
#  tests/cli/test_terminal_walk.py, tests/llm/test_terminal_walk.py,
#  tests/memory/test_terminal_walk.py, tests/tools/test_terminal_walk.py

# --- 25: a turn that ends silent gets one closing line ---------------------------------------


def test_the_closing_nudge_asks_for_what_changed():
    from minni_code.engine import agent

    assert "what changed" in agent.CLOSING_NUDGE and agent._LoopState().closing_nudged is False
