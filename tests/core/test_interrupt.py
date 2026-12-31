"""Esc to interrupt: the key watcher, the interruptible stream, a killed shell
command, and what history looks like after a turn is interrupted (work kept,
every tool call answered, nothing rolled back)."""

import io
import json
import sys
import threading
import time

import pytest
from rich.console import Console

from minni_code.core import interrupt
from minni_code.core.config import Config
from minni_code.engine import agent as agent_mod
from minni_code.safety import AutoApprove
from minni_code.tools import shell
from tests.waits import DONE_S


@pytest.fixture(autouse=True)
def _clean_watcher():
    yield
    interrupt.WATCHER.stop()
    interrupt.WATCHER.fired.clear()


def _keys(*keys):
    queue = list(keys)
    return lambda: queue.pop(0) if queue else None


def _wait_for(cond, seconds=DONE_S):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.01)
    return False


# --- the watcher ---


def test_esc_sets_the_flag_and_other_keys_do_not():
    interrupt.WATCHER.start(read_key=_keys("a", None, "b"))
    time.sleep(0.15)
    assert not interrupt.interrupted()
    interrupt.WATCHER.stop()

    interrupt.WATCHER.start(read_key=_keys("a", interrupt.ESC))
    assert _wait_for(interrupt.interrupted)
    with pytest.raises(interrupt.Interrupted):
        interrupt.check()


def test_paused_watcher_reads_no_keys():
    reads = []

    def read_key():
        reads.append(1)
        return None

    interrupt.WATCHER.start(read_key=read_key)
    with interrupt.paused():
        time.sleep(0.05)  # let a read already in flight finish
        before = len(reads)
        time.sleep(0.2)
        assert len(reads) == before  # the approval prompt gets every key
    assert _wait_for(lambda: len(reads) > before)


def test_watching_is_a_no_op_when_disabled():
    with interrupt.watching(enabled=False):
        assert not interrupt.WATCHER.running


# --- the stream ---


def test_iterate_is_plain_iteration_when_nothing_watches():
    assert list(interrupt.iterate(lambda: iter([1, 2, 3]))) == [1, 2, 3]


def test_iterate_raises_while_the_producer_is_blocked():
    release = threading.Event()

    def blocked():
        yield "first"
        release.wait(10)  # a model that is still thinking
        yield "never seen"

    interrupt.WATCHER.start(read_key=_keys())
    seen = []
    threading.Timer(0.2, interrupt.WATCHER.fired.set).start()
    start = time.monotonic()
    with pytest.raises(interrupt.Interrupted):
        for item in interrupt.iterate(blocked):
            seen.append(item)
    release.set()
    assert seen == ["first"]
    assert time.monotonic() - start < 2


def test_iterate_passes_producer_errors_through():
    def broken():
        yield 1
        raise ValueError("boom")

    interrupt.WATCHER.start(read_key=_keys())
    with pytest.raises(ValueError, match="boom"):
        list(interrupt.iterate(broken))


# --- shell commands ---


def test_esc_kills_a_running_shell_command(tmp_path):
    command = f'"{sys.executable}" -c "import time; print(\'started\', flush=True); time.sleep(30)"'
    interrupt.WATCHER.start(read_key=_keys())
    threading.Timer(1.0, interrupt.WATCHER.fired.set).start()
    start = time.monotonic()
    out = shell.run_shell(str(tmp_path), command)
    assert time.monotonic() - start < 15
    assert out.startswith(shell.INTERRUPTED_NOTE)
    assert "started" in out


def _esc_while_checked(monkeypatch):
    """Esc lands while the guard still reads the command."""
    real = shell.check_command

    def slow(root, command):
        real(root, command)
        interrupt.WATCHER.fired.set()

    monkeypatch.setattr(shell, "check_command", slow)
    interrupt.WATCHER.start(read_key=_keys())


def test_a_command_never_starts_after_esc(tmp_path, monkeypatch):
    _esc_while_checked(monkeypatch)
    out = shell.run_shell(str(tmp_path), "echo hello > ran.txt")
    assert out.startswith(shell.INTERRUPTED_NOTE)
    interrupt.WATCHER.fired.clear()
    out = shell.run_shell(str(tmp_path), "echo hello > ran.txt", background=True)
    assert out.startswith(shell.INTERRUPTED_NOTE)
    assert not (tmp_path / "ran.txt").exists() and not shell.background_processes()


# --- the turn ---


def _cfg(root) -> Config:
    return Config(provider="fake", model=None, root=str(root))


def _call(call_id, path):
    return {
        "id": call_id,
        "type": "function",
        "function": {"name": "read_file", "arguments": json.dumps({"path": path})},
    }


class _ThinkingClient:
    """Streams some text, then blocks the way a slow model does."""

    def __init__(self):
        self.release = threading.Event()

    def turn_stream(self, messages, **kwargs):
        yield ("text", "Looking at the")
        self.release.wait(10)
        yield ("done", {"message": {}, "finish_reason": "stop", "usage": None})


def _watch_with_fake_keys(monkeypatch):
    monkeypatch.setattr(agent_mod, "_can_watch_keys", lambda console: True)
    monkeypatch.setattr(interrupt, "_platform_reader", lambda: (_keys(), None, None))


def test_esc_during_the_stream_keeps_the_turn_and_the_partial_text(tmp_path, monkeypatch):
    _watch_with_fake_keys(monkeypatch)
    client = _ThinkingClient()
    threading.Timer(0.3, lambda: interrupt.WATCHER.fired.set()).start()
    messages = [{"role": "system", "content": "s"}]
    usage = {"input_tokens": 0, "output_tokens": 0}
    console = Console(file=io.StringIO(), force_terminal=False)

    ok = agent_mod.run_turn(console, _cfg(tmp_path), client, AutoApprove(), messages, usage, "go")
    client.release.set()

    assert ok is False
    assert messages[1] == {"role": "user", "content": "go"}  # not rolled back
    assert messages[-1]["role"] == "assistant"
    assert "Looking at the" in messages[-1]["content"]
    assert agent_mod.INTERRUPTED_NOTE in messages[-1]["content"]
    assert "interrupted" in console.file.getvalue()
    assert not interrupt.interrupted()  # the next turn starts clean


class _TwoCallsClient:
    def turn_stream(self, messages, **kwargs):
        msg = {
            "role": "assistant",
            "content": None,
            "tool_calls": [_call("c1", "a.py"), _call("c2", "b.py")],
        }
        yield ("done", {"message": msg, "finish_reason": "tool_calls", "usage": None})


def test_esc_between_tool_calls_answers_every_call(tmp_path, monkeypatch):
    _watch_with_fake_keys(monkeypatch)
    ran = []

    def fake_execute(console, cfg, auto, name, args, *rest):
        ran.append(args["path"])
        interrupt.WATCHER.fired.set()  # Esc pressed while the first call ran
        return "contents of a.py"

    monkeypatch.setattr(agent_mod, "_execute_tool", fake_execute)
    messages = [{"role": "system", "content": "s"}]
    usage = {"input_tokens": 0, "output_tokens": 0}
    console = Console(file=io.StringIO(), force_terminal=False)

    ok = agent_mod.run_turn(
        console, _cfg(tmp_path), _TwoCallsClient(), AutoApprove(), messages, usage, "go"
    )

    assert ok is False
    assert ran == ["a.py"]  # the second call never ran
    results = {m["tool_call_id"]: m["content"] for m in messages if m.get("role") == "tool"}
    assert results["c1"] == "contents of a.py"  # finished work is kept
    assert "Interrupted by the user" in results["c2"]
    assert messages[-1] == {
        "role": "assistant",
        "content": agent_mod.INTERRUPTED_NOTE,
        "tool_calls": None,
    }


def test_esc_while_a_change_is_looked_at_asks_nothing_and_changes_nothing(tmp_path, monkeypatch):
    _watch_with_fake_keys(monkeypatch)
    asked = []

    def preview(root, **args):
        interrupt.WATCHER.fired.set()
        return "+ x"

    class Client:
        def turn_stream(self, messages, **kwargs):
            call = _call("c1", "new.txt")
            call["function"] = {
                "name": "write_file",
                "arguments": json.dumps({"path": "new.txt", "content": "x"}),
            }
            msg = {"role": "assistant", "content": None, "tool_calls": [call]}
            yield ("done", {"message": msg, "finish_reason": "tool_calls", "usage": None})

    monkeypatch.setitem(agent_mod.PREVIEWS, "write_file", preview)
    monkeypatch.setattr(agent_mod, "confirm_action", lambda *a, **k: asked.append(a) or True)
    messages = [{"role": "system", "content": "s"}]
    console = Console(file=io.StringIO(), force_terminal=False)
    ok = agent_mod.run_turn(console, _cfg(tmp_path), Client(), AutoApprove(), messages, {}, "go")
    assert ok is False and asked == [] and not (tmp_path / "new.txt").exists()
    assert "Interrupted by the user" in messages[-2]["content"]


# --- Alt+V while a turn runs ---


def test_alt_v_mid_turn_puts_the_image_in_the_line_being_typed(monkeypatch):
    monkeypatch.setattr(interrupt.WATCHER, "on_paste", lambda: "[Image #1]")
    interrupt.WATCHER.take_leftover()
    interrupt.WATCHER.start(read_key=_keys("l", "o", "o", "k", interrupt.PASTE))
    assert _wait_for(lambda: "[Image #1]" in interrupt.WATCHER.draft())
    assert interrupt.WATCHER.draft() == "look [Image #1] "
    assert not interrupt.interrupted()
    interrupt.WATCHER.stop()
    assert interrupt.WATCHER.take_leftover() == "look [Image #1]"


def test_a_paste_with_no_image_types_nothing(monkeypatch):
    def fails():
        raise RuntimeError("no image on the clipboard")

    for paste in (lambda: "", fails, None):
        monkeypatch.setattr(interrupt.WATCHER, "on_paste", paste)
        interrupt.WATCHER.take_leftover()
        interrupt.WATCHER.start(read_key=_keys(interrupt.PASTE, "x"))
        assert _wait_for(lambda: interrupt.WATCHER.draft() == "x")
        interrupt.WATCHER.stop()
    interrupt.WATCHER.take_leftover()


def test_a_message_queued_while_working_takes_its_pasted_image(tmp_path, monkeypatch):
    from minni_code.engine import attachments

    pending = [str(tmp_path / "pasted.png")]
    (tmp_path / "pasted.png").write_bytes(b"\x89PNG\r\n\x1a\n" + b"0" * 32)

    def attach(text):
        out, _ = attachments.with_attachments(text, list(pending))
        pending.clear()
        return out

    monkeypatch.setattr(agent_mod, "STEER_ATTACH", attach)
    interrupt.WATCHER.take_leftover()
    interrupt.WATCHER._queued.append("[Image #1] what is this?")
    messages = [{"role": "user", "content": "go"}]
    cfg = Config(provider="fake", model=None, root=str(tmp_path))
    console = Console(file=io.StringIO(), width=120)
    agent_mod._deliver_steering(console, cfg, messages, set(), since=len(messages))
    assert attachments.IMAGE_MARKER.search(messages[-1]["content"])
    assert not pending
