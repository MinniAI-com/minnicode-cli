"""The summary MinniCode writes between turns when the conversation grows too big: it shows
a spinner, and Esc or Ctrl+C skips it without ending the session (a Ctrl+C here used to end
the whole session with a traceback)."""

import io
import threading
import time

import pytest
from rich.console import Console

from minni_code.cli import ui
from minni_code.cli.commands import SessionState
from minni_code.core import interrupt
from minni_code.core.config import Config
from minni_code.engine import agent as agent_mod
from minni_code.safety import AutoApprove


@pytest.fixture(autouse=True)
def _clean_watcher():
    yield
    interrupt.WATCHER.stop()
    interrupt.WATCHER.fired.clear()


def _messages(n):
    out = [{"role": "system", "content": "sys"}]
    for i in range(n):
        out.append({"role": "user", "content": f"q{i}"})
        out.append({"role": "assistant", "content": f"a{i}", "tool_calls": None})
    return out


class _Client:
    def __init__(self, behaviour):
        self.behaviour = behaviour

    def turn(self, messages, tools=None, provider=None, model=None):
        return self.behaviour()


def _state(tmp_path, client):
    console = Console(file=io.StringIO(), force_terminal=False, width=120)
    state = SessionState(
        console=console,
        cfg=Config(provider="fake", model=None, root=str(tmp_path), compact_at_tokens=500),
        client=client,
        auto=AutoApprove(),
        messages=_messages(10),
        session_usage={"input_tokens": 0, "output_tokens": 0},
    )
    state.stats["context_tokens"] = 1_000  # over compact_at_tokens: the summary runs
    return state


def test_ctrl_c_during_the_summary_skips_it_and_the_session_goes_on(tmp_path):
    def ctrl_c():
        raise KeyboardInterrupt

    state = _state(tmp_path, _Client(ctrl_c))
    before = [dict(m) for m in state.messages]
    agent_mod._maybe_compact(state)  # must not raise
    assert state.messages == before
    assert "compaction skipped" in state.console.file.getvalue()


def test_esc_during_a_summary_that_hangs_skips_it_at_once(tmp_path):
    release = threading.Event()

    def hang():
        release.wait(10)  # a provider that never answers
        return {"message": {"content": "late"}, "usage": None}

    state = _state(tmp_path, _Client(hang))
    before = [dict(m) for m in state.messages]
    presses = iter([None, None, interrupt.ESC])
    interrupt.WATCHER.start(read_key=lambda: next(presses, None))
    started = time.monotonic()
    try:
        agent_mod._maybe_compact(state)
    finally:
        release.set()
    assert time.monotonic() - started < 5
    assert state.messages == before
    assert "compaction skipped" in state.console.file.getvalue()


def test_a_finished_summary_still_compacts(tmp_path):
    state = _state(
        tmp_path,
        _Client(lambda: {"message": {"content": "summary"}, "usage": None}),
    )
    agent_mod._maybe_compact(state)
    assert len(state.messages) < len(_messages(10))
    assert "compacted conversation" in state.console.file.getvalue()


def test_the_spinner_says_what_it_is_doing_and_how_to_skip_it():
    assert "compacting the conversation" in ui.compaction_status_text(watching=True)
    assert "esc to skip" in ui.compaction_status_text(watching=True)
    assert "esc" not in ui.compaction_status_text(watching=False)
