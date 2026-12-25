"""`!cmd` can be stopped. Esc did nothing while one ran, and Ctrl+C ended MinniCode, not the
command."""

import io
import sys
import time

import pytest
from rich.console import Console

from minni_code.cli.commands import SessionState
from minni_code.core import interrupt
from minni_code.core.config import Config
from minni_code.engine import agent as agent_mod
from minni_code.engine import session_life
from minni_code.safety import AutoApprove

SLEEP = f'"{sys.executable}" -c "import time; time.sleep(30)"'


@pytest.fixture(autouse=True)
def _clean_watcher():
    yield
    interrupt.WATCHER.stop()
    interrupt.WATCHER.fired.clear()


@pytest.fixture
def state(tmp_path):
    buf = io.StringIO()
    cfg = Config(provider="p", model=None, root=str(tmp_path))
    console = Console(file=buf, force_terminal=False, width=100)
    usage = {"input_tokens": 0, "output_tokens": 0}
    state = SessionState(console, cfg, None, AutoApprove(), [], usage)
    state.buf = buf
    return state


def test_esc_stops_the_command_and_the_session_goes_on(state, monkeypatch):
    monkeypatch.setattr(session_life, "_can_watch_keys", lambda console: True)
    began = time.monotonic()
    keys = iter([None] * 10 + [interrupt.ESC])
    real = interrupt.WATCHER.start
    monkeypatch.setattr(interrupt.WATCHER, "start", lambda: real(read_key=lambda: next(keys, None)))
    session_life._shell_escape(state, SLEEP)
    assert time.monotonic() - began < 15
    assert "stopped" in state.buf.getvalue()
    assert not interrupt.interrupted()  # the next turn does not start already stopped


def test_ctrl_c_stops_the_command_and_the_session_goes_on(state, monkeypatch):
    def pressed(*a, **k):
        raise KeyboardInterrupt

    monkeypatch.setattr(agent_mod.shell, "run_shell", pressed)
    before = list(state.messages)
    session_life._shell_escape(state, "sleep 30")  # does not raise
    assert "Ctrl+C" in state.buf.getvalue()
    assert state.messages == before


def test_a_pipe_is_not_watched(state, monkeypatch):
    monkeypatch.setattr(interrupt.WATCHER, "start", lambda: pytest.fail("no keyboard here"))
    session_life._shell_escape(state, f'"{sys.executable}" -c "print(42)"')
    assert "42" in state.buf.getvalue()
