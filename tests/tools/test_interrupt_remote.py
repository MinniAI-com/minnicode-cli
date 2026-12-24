"""Remote mode for `minnicode serve`: messages stand in for keys (interrupt.py, tools/todo.py)."""

import threading

import pytest

from minni_code.core import interrupt
from minni_code.tools import todo


@pytest.fixture(autouse=True)
def remote_off():
    yield
    interrupt.use_remote(False)
    interrupt.WATCHER.fired.clear()


def test_remote_makes_iterate_threaded_and_fire_stops_it():
    assert not interrupt.WATCHER.running
    interrupt.use_remote(True)
    assert interrupt.remote() and interrupt.WATCHER.running
    gate = threading.Event()

    def slow():
        yield 1
        gate.wait(5)  # blocked on the "network"
        yield 2

    seen = []
    threading.Timer(0.2, interrupt.fire).start()
    with interrupt.watching(True):
        with pytest.raises(interrupt.Interrupted):
            for item in interrupt.iterate(slow):
                seen.append(item)
    gate.set()
    assert seen == [1]


def test_terminal_iterate_is_plain_when_not_remote():
    assert list(interrupt.iterate(lambda: [1, 2, 3])) == [1, 2, 3]
    assert not interrupt.WATCHER.running


def test_queue_message_comes_out_of_take_steering():
    assert interrupt.queue_message("first") == 1
    assert interrupt.queue_message("  second ") == 2
    assert interrupt.take_steering() == ["first", "second"]
    assert interrupt.take_steering() == []


def test_leftover_includes_queued_messages():
    interrupt.queue_message("late")
    assert interrupt.take_leftover() == "late"


def test_a_remote_stop_before_the_watch_counts_and_reset_clears_a_stale_one():
    # A stop sent the moment a message went used to be cleared when the watch began.
    # serve now calls reset() when it takes the message; the watch itself keeps the stop.
    interrupt.use_remote(True)
    interrupt.request_cancel()
    with interrupt.watching(True):
        assert interrupt.interrupted() and interrupt.cancel_requested()
    # fired is cleared on exit; the cancel flag stays so run_turn can read it
    assert not interrupt.interrupted()
    assert interrupt.cancel_requested()
    interrupt.reset()  # the next message
    assert not interrupt.interrupted() and not interrupt.cancel_requested()
    with interrupt.watching(True):
        assert not interrupt.cancel_requested()


def test_use_remote_off_clears_cancel():
    interrupt.use_remote(True)
    interrupt.request_cancel()
    interrupt.use_remote(False)
    assert not interrupt.cancel_requested()
    interrupt.WATCHER.fired.clear()


def test_check_raises_after_fire():
    interrupt.fire()
    with pytest.raises(interrupt.Interrupted):
        interrupt.check()


def test_todo_listeners_hear_updates_and_clears():
    calls = []
    off = todo.on_change(lambda: calls.append(len(todo.current_todos())))
    todo.update_todos(".", [{"text": "a", "status": "pending"}])
    todo.clear_todos()
    assert calls == [1, 0]
    off()
    todo.update_todos(".", [{"text": "b", "status": "done"}])
    assert calls == [1, 0]
    todo.clear_todos()


def test_a_broken_todo_listener_never_breaks_the_tool():
    def boom():
        raise RuntimeError("x")

    off = todo.on_change(boom)
    try:
        assert "Todos updated" in todo.update_todos(".", [{"text": "a", "status": "pending"}])
    finally:
        off()
        todo.clear_todos()
