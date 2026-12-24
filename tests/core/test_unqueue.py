"""Taking back a queued message: the app's Edit and remove on the queue."""

from minni_code.core import interrupt


def test_unqueue_takes_one_message_back_and_none_once_it_is_gone():
    interrupt.take_leftover()
    interrupt.queue_message("first")
    interrupt.queue_message("second")
    assert interrupt.unqueue(0) == "first"
    assert interrupt.unqueue(5) is None
    assert interrupt.take_steering() == ["second"]
    assert interrupt.unqueue(0) is None  # delivered at the step boundary
