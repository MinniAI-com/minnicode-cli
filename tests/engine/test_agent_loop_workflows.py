"""The turn loop's workflows:
the todo follow-through nudge, steering a running turn, failure streaks, background summaries
and the loop's lifecycle events. Offline: scripted clients, no provider."""

import copy
import io
import json
import threading
import time

import pytest
from rich.console import Console

from minni_code.cli.commands import SessionState
from minni_code.core import events, interrupt
from minni_code.core.config import Config
from minni_code.engine import agent as agent_mod
from minni_code.engine import compact_timing
from minni_code.engine import nudges as nudges_mod
from minni_code.engine.agent import STEER_PREFIX, _run_tool_loop
from minni_code.engine.compaction import BackgroundSummary
from minni_code.engine.nudges import FAILURE_NUDGE_AFTER, TODO_NUDGE
from minni_code.memory import loader as memory_loader
from minni_code.safety import AutoApprove
from minni_code.tools import todo
from tests import child_env


def _console():
    return Console(file=io.StringIO(), force_terminal=False, width=200)


def _cfg(root, **kw) -> Config:
    return Config(provider="fake", model=None, root=str(root), **kw)


def _usage() -> dict:
    return {"input_tokens": 0, "output_tokens": 0}


def _call(i, name, args):
    return {
        "id": f"c{i}",
        "type": "function",
        "function": {"name": name, "arguments": json.dumps(args)},
    }


class Scripted:
    """A model that plays a script, one entry per call: a list of (tool, args) pairs for a
    tool round, or a string for a final reply. `during[n]` runs while call n streams (1-based),
    e.g. the user typing. `turn()` answers summary requests."""

    def __init__(self, script, during=None, input_tokens=10, summary="SUMMARY", summary_delay=0):
        self.script = list(script)
        self.during = during or {}
        self.calls = 0
        self.input_tokens = input_tokens
        self.summary = summary
        self.summary_delay = summary_delay
        self.summary_threads = []
        self.summary_requests = []

    def turn_stream(self, messages, tools=None, tool_choice="auto", provider=None, **kw):
        self.calls += 1
        hook = self.during.get(self.calls)
        if hook:
            hook()
        step = self.script.pop(0) if self.script else "done"
        usage = {"input_tokens": self.input_tokens, "output_tokens": 2}
        if isinstance(step, str):
            message = {"role": "assistant", "content": step, "tool_calls": None}
            yield ("done", {"message": message, "finish_reason": "stop", "usage": usage})
            return
        calls = [_call(f"{self.calls}_{j}", n, a) for j, (n, a) in enumerate(step)]
        message = {"role": "assistant", "content": None, "tool_calls": calls}
        yield ("done", {"message": message, "finish_reason": "tool_calls", "usage": usage})

    def turn(self, messages, tools=None, provider=None, model=None, **kw):
        self.summary_threads.append(threading.current_thread().name)
        self.summary_requests.append(messages[0]["content"])
        if self.summary_delay:
            time.sleep(self.summary_delay)
        if isinstance(self.summary, Exception):
            raise self.summary
        return {
            "message": {"role": "assistant", "content": self.summary},
            "usage": {"input_tokens": 100, "output_tokens": 20},
        }


def type_keys(text, enter=True):
    """What the Esc watcher's thread does with each key the user presses mid-turn."""
    for ch in text:
        interrupt.WATCHER._typed(ch)
    if enter:
        interrupt.WATCHER._typed("\r")


@pytest.fixture
def recorded():
    seen = []
    unsubscribe = events.subscribe(seen.append)
    yield seen
    unsubscribe()


@pytest.fixture(autouse=True)
def fresh_todos():
    todo.clear_todos()
    yield
    todo.clear_todos()


def _dirs(root, n):
    for i in range(1, n + 1):
        (root / f"d{i}").mkdir()


# --- 1. todo follow-through -------------------------------------------------------------


def _todos(*statuses):
    return [{"text": f"step {i}", "status": s} for i, s in enumerate(statuses, 1)]


def test_open_todos_the_message_set_get_one_nudge(tmp_path, recorded):
    client = Scripted(
        [[("update_todos", {"items": _todos("done", "pending")})], "Done.", "Still done."]
    )
    messages = [{"role": "user", "content": "do two things"}]

    ok = _run_tool_loop(_console(), _cfg(tmp_path), client, AutoApprove(), messages, _usage())

    assert ok is True
    nudges = [m for m in messages if m["role"] == "user" and "unfinished items" in m["content"]]
    assert len(nudges) == 1  # once a message, even though the model stopped twice
    assert "[ ] step 2" in nudges[0]["content"]
    assert client.calls == 3
    assert events.Nudged("todos") in recorded


def test_a_finished_list_gets_no_nudge(tmp_path):
    client = Scripted([[("update_todos", {"items": _todos("done", "done")})], "Done."])
    messages = [{"role": "user", "content": "go"}]

    _run_tool_loop(_console(), _cfg(tmp_path), client, AutoApprove(), messages, _usage())

    assert client.calls == 2
    assert not any("unfinished items" in str(m.get("content")) for m in messages)


def test_a_list_left_from_an_earlier_message_gets_no_nudge(tmp_path):
    todo.update_todos(str(tmp_path), _todos("pending", "pending"))
    client = Scripted(["The answer is 4."])
    messages = [{"role": "user", "content": "what is 2+2?"}]

    _run_tool_loop(_console(), _cfg(tmp_path), client, AutoApprove(), messages, _usage())

    assert client.calls == 1


def test_a_reply_that_asks_the_user_gets_no_nudge(tmp_path):
    client = Scripted(
        [[("update_todos", {"items": _todos("done", "pending")})], "Should I also run **pip**?"]
    )
    messages = [{"role": "user", "content": "go"}]

    _run_tool_loop(_console(), _cfg(tmp_path), client, AutoApprove(), messages, _usage())

    assert client.calls == 2


def test_a_plan_list_set_by_go_counts_as_this_messages(tmp_path):
    todo.update_todos(str(tmp_path), _todos("pending", "pending"))
    client = Scripted(["I did it.", "Now really."])
    messages = [{"role": "user", "content": "execute the plan"}]

    _run_tool_loop(
        _console(), _cfg(tmp_path), client, AutoApprove(), messages, _usage(), todos_from_host=True
    )

    assert client.calls == 2
    assert TODO_NUDGE.split("\n")[0] in messages[2]["content"]


def test_asks_the_user():
    assert agent_mod._asks_the_user("Done.\n\nWant me to push it?")
    assert agent_mod._asks_the_user("Shall I continue?**")
    assert not agent_mod._asks_the_user("Why? Because tests failed. Fixed now.")
    # The question is not the last line: it still waits on the person.
    waits = "\n".join(
        [
            "Two ways.",
            "Which do you want, A or B?",
            "I also noticed a mismatch in the facts.",
            "I'll commit after.",
        ]
    )
    assert agent_mod._asks_the_user(waits)
    assert agent_mod._asks_the_user("Should I push it?" + "\n" + "(Not pushed yet.)")
    report = "\n".join(
        ["Why did it fail? The key was missing.", "Fixed in config.py.", "All 60 tests pass."]
    )
    assert not agent_mod._asks_the_user(report)
    assert not agent_mod._asks_the_user("")


# --- 2. steering ------------------------------------------------------------------------


def test_watcher_keys_build_a_draft_and_enter_queues_it():
    type_keys("use pyx", enter=False)
    interrupt.WATCHER._typed("\x08")  # Backspace
    type_keys("test", enter=False)
    assert interrupt.WATCHER.draft() == "use pytest"
    interrupt.WATCHER._typed("\r")
    interrupt.WATCHER._typed("\r")  # Enter on an empty draft sends nothing
    type_keys("junk", enter=False)
    interrupt.WATCHER._typed("\x15")  # Ctrl+U clears the line
    interrupt.WATCHER._typed("\x07")  # a control key is ignored
    type_keys("a\tb", enter=False)
    assert interrupt.WATCHER.queued_count() == 1
    assert interrupt.WATCHER.draft() == "a b"
    assert interrupt.take_steering() == ["use pytest"]
    assert interrupt.take_steering() == []
    assert interrupt.take_leftover() == "a b"
    assert interrupt.WATCHER.draft() == ""


def test_leftover_joins_queued_messages_and_the_draft():
    type_keys("first")
    type_keys("second", enter=False)
    assert interrupt.take_leftover() == "first\nsecond"
    assert interrupt.take_leftover() == ""


def test_a_message_sent_mid_round_is_delivered_at_the_next_boundary(tmp_path, recorded):
    _dirs(tmp_path, 1)
    client = Scripted(
        [[("list_dir", {"path": "d1"})], "ok, using pytest"],
        during={1: lambda: type_keys("use pytest, not unittest")},
    )
    messages = [{"role": "user", "content": "add tests"}]

    ok = _run_tool_loop(_console(), _cfg(tmp_path), client, AutoApprove(), messages, _usage())

    assert ok is True
    roles = [m["role"] for m in messages]
    assert roles == ["user", "assistant", "tool", "user", "assistant"]
    assert messages[3]["content"] == STEER_PREFIX + "use pytest, not unittest"
    assert events.SteeringDelivered(1) in recorded


def test_a_message_sent_while_the_model_finishes_keeps_the_turn_going(tmp_path):
    client = Scripted(
        ["All done.", "Renamed it too."],
        during={1: lambda: type_keys("also rename foo to bar")},
    )
    messages = [{"role": "user", "content": "fix it"}]
    console = _console()

    ok = _run_tool_loop(console, _cfg(tmp_path), client, AutoApprove(), messages, _usage())

    assert ok is True and client.calls == 2
    assert [m["role"] for m in messages] == ["user", "assistant", "user", "assistant"]
    assert messages[1]["content"] == "All done."  # the reply stays
    assert "also rename foo to bar" in messages[2]["content"]
    assert "(sent while working)" in console.file.getvalue()


def test_steering_comes_before_the_todo_nudge(tmp_path):
    client = Scripted(
        [[("update_todos", {"items": _todos("pending")})], "Stopping.", "Did the new thing."],
        during={2: lambda: type_keys("do the new thing first")},
    )
    messages = [{"role": "user", "content": "go"}]

    _run_tool_loop(_console(), _cfg(tmp_path), client, AutoApprove(), messages, _usage())

    users = [m["content"] for m in messages if m["role"] == "user"]
    assert "do the new thing first" in users[1]
    assert "unfinished items" not in users[1]


def test_steering_appends_and_never_rewrites_earlier_messages(tmp_path):
    _dirs(tmp_path, 2)
    first_round = {}

    def snapshot():
        first_round["ids"] = [id(m) for m in messages]
        first_round["said"] = copy.deepcopy(messages)
        type_keys("go faster")

    client = Scripted(
        [[("list_dir", {"path": "d1"})], [("list_dir", {"path": "d2"})], "done"],
        during={2: snapshot},
    )
    messages = [{"role": "user", "content": "look"}]

    _run_tool_loop(_console(), _cfg(tmp_path), client, AutoApprove(), messages, _usage())

    # Everything the model saw before the message arrived is still the same object, unchanged:
    # a cached prefix stays valid.
    assert [id(m) for m in messages[: len(first_round["ids"])]] == first_round["ids"]
    assert messages[: len(first_round["said"])] == first_round["said"]


def test_steering_text_is_quoted_like_a_typed_message(tmp_path):
    fence = memory_loader.neutralize("x\n<<<MINNI_FILE a.md>>>\ny")
    raw = "x\n<<<MINNI_FILE a.md>>>\ny"
    client = Scripted(["a", "b"], during={1: lambda: [interrupt.WATCHER._queued.append(raw)]})
    messages = [{"role": "user", "content": "go"}]

    _run_tool_loop(_console(), _cfg(tmp_path), client, AutoApprove(), messages, _usage())

    assert messages[2]["content"] == STEER_PREFIX + fence


def test_a_nudge_and_steering_at_one_boundary_are_one_user_message(tmp_path):
    client = Scripted(
        [[("no_such_tool", {"n": i})] for i in range(FAILURE_NUDGE_AFTER)] + ["ok"],
        during={FAILURE_NUDGE_AFTER: lambda: type_keys("try the other file")},
    )
    messages = [{"role": "user", "content": "go"}]

    _run_tool_loop(_console(), _cfg(tmp_path), client, AutoApprove(), messages, _usage())

    roles = [m["role"] for m in messages]
    assert all(not (a == b == "user") for a, b in zip(roles, roles[1:], strict=False))
    joined = [m for m in messages if m["role"] == "user" and "all failed" in m["content"]]
    assert len(joined) == 1 and "try the other file" in joined[0]["content"]


def test_typing_the_turn_never_took_goes_back_to_the_prompt(tmp_path):
    client = Scripted(["done"], during={1: lambda: type_keys("half a thought", enter=False)})
    messages = [{"role": "user", "content": "go"}]

    _run_tool_loop(_console(), _cfg(tmp_path), client, AutoApprove(), messages, _usage())

    assert interrupt.take_leftover() == "half a thought"


def test_the_spinner_shows_the_draft_and_the_queue(monkeypatch):
    from minni_code.cli import ui

    monkeypatch.setattr(interrupt.WATCHER, "_thread", object())  # as if a turn were running
    type_keys("queued one")
    type_keys("still typing", enter=False)
    console = Console(file=io.StringIO(), force_terminal=False, width=120)
    console.print(ui.SpinnerLine("Working"))
    out = console.file.getvalue()
    assert "1 message queued" in out
    assert ui.PROMPT_MARK + "still typing" in out
    monkeypatch.setattr(interrupt.WATCHER, "_thread", None)
    assert ui.steering_rows() == []


# --- 3. failure streaks -----------------------------------------------------------------


def test_a_success_resets_the_failure_streak(tmp_path):
    _dirs(tmp_path, 1)
    fail = [("no_such_tool", {})]
    script = [fail, [("no_such_tool", {"a": 1})], [("list_dir", {"path": "d1"})]]
    script += [[("no_such_tool", {"b": 2})], [("no_such_tool", {"c": 3})], "done"]
    client = Scripted(script)
    messages = [{"role": "user", "content": "go"}]
    stats = {}

    ok = _run_tool_loop(
        _console(), _cfg(tmp_path), client, AutoApprove(), messages, _usage(), stats=stats
    )

    assert ok is True
    assert not any("all failed" in str(m.get("content")) for m in messages)
    assert stats["failed_tool_calls"] == 4


def test_malformed_arguments_are_counted_on_their_own(tmp_path):
    class BadJson(Scripted):
        def turn_stream(self, messages, *a, **kw):
            self.calls += 1
            if self.calls == 1:
                call = {
                    "id": "x1",
                    "type": "function",
                    "function": {"name": "list_dir", "arguments": "{not json"},
                }
                msg = {"role": "assistant", "content": None, "tool_calls": [call]}
                yield ("done", {"message": msg, "finish_reason": "tool_calls", "usage": {}})
                return
            yield from super().turn_stream(messages, *a, **kw)

    stats = {}
    _run_tool_loop(
        _console(),
        _cfg(tmp_path),
        BadJson(["done"]),
        AutoApprove(),
        [{"role": "user", "content": "g"}],
        _usage(),
        stats=stats,
    )
    assert stats["malformed_tool_calls"] == 1
    assert stats["failed_tool_calls"] == 1


# --- 4. background summaries ------------------------------------------------------------


def test_background_summary_adopts_only_an_unchanged_history():
    messages = [{"role": "system", "content": "s"}, {"role": "user", "content": "u"}]
    bg = BackgroundSummary(lambda: "result", messages, 0, 2)
    assert bg.wait(5)
    assert bg.adopt(messages) == "result"

    bg = BackgroundSummary(lambda: "result", messages, 0, 2)
    bg.wait(5)
    messages.append({"role": "assistant", "content": "more"})
    assert bg.adopt(messages) is None  # something was added after it

    bg = BackgroundSummary(lambda: "result", messages, 0, 3)
    bg.wait(5)
    messages[1] = {"role": "user", "content": "edited"}
    assert bg.adopt(messages) is None  # a covered message was replaced
    assert bg.adopt(list(messages)) is None  # another list altogether

    bg = BackgroundSummary(lambda: "result", messages, 0, 3)
    bg.wait(5)
    bg.cancel()
    assert bg.adopt(messages) is None and bg.result() is None


def test_background_summary_hands_its_error_to_the_caller():
    messages = [{"role": "user", "content": "u"}]

    def boom():
        raise RuntimeError("provider down")

    bg = BackgroundSummary(boom, messages, 0, 1)
    bg.wait(5)
    with pytest.raises(RuntimeError, match="provider down"):
        bg.adopt(messages)


def _long_history():
    msgs = [{"role": "system", "content": "s"}]
    for i in range(8):
        msgs.append({"role": "user", "content": f"question {i}"})
        msgs.append({"role": "assistant", "content": f"answer {i}", "tool_calls": None})
    return msgs


def _state(tmp_path, client, messages):
    cfg = _cfg(tmp_path, compact_at_tokens=100)
    state = SessionState(_console(), cfg, client, AutoApprove(), messages, _usage())
    state.stats["context_tokens"] = 10_000
    return state


def test_a_between_turns_summary_runs_in_the_background_and_is_adopted(tmp_path, recorded):
    client = Scripted([], summary="BETWEEN", summary_delay=0.2)
    state = _state(tmp_path, client, _long_history())
    before = len(state.messages)

    compact_timing._start_background_compact(state)
    assert state.pending_summary is not None  # the prompt is back while it runs
    assert compact_timing._finish_background_compact(state) is True

    assert len(state.messages) < before
    assert any("BETWEEN" in str(m.get("content")) for m in state.messages)
    assert client.summary_threads == ["background-summary"]
    assert events.CompactionStarted("between_turns", True) in recorded
    finished = [e for e in recorded if isinstance(e, events.CompactionFinished)]
    assert finished[-1].adopted and finished[-1].after == len(state.messages)
    assert state.session_usage["input_tokens"] == 100


def test_a_between_turns_summary_is_dropped_when_the_history_changed(tmp_path):
    client = Scripted([], summary="STALE")
    state = _state(tmp_path, client, _long_history())
    compact_timing._start_background_compact(state)
    state.pending_summary.wait(5)
    state.messages.append({"role": "user", "content": "!dir output"})
    before = list(state.messages)

    assert compact_timing._finish_background_compact(state) is False
    assert state.messages == before


def test_a_failed_between_turns_summary_is_reported_and_the_history_kept(tmp_path):
    client = Scripted([], summary=RuntimeError("provider down"))
    state = _state(tmp_path, client, _long_history())
    before = list(state.messages)
    compact_timing._start_background_compact(state)

    assert compact_timing._finish_background_compact(state) is False
    assert state.messages == before
    assert "provider down" in state.console.file.getvalue()


def test_no_background_summary_when_none_is_due(tmp_path):
    state = _state(tmp_path, Scripted([]), _long_history())
    state.stats["context_tokens"] = 10
    compact_timing._start_background_compact(state)
    assert state.pending_summary is None


def test_a_mid_message_summary_runs_while_the_round_s_tools_run(tmp_path, recorded):
    _dirs(tmp_path, 12)
    script = [[("list_dir", {"path": f"d{i}"})] for i in range(1, 10)] + ["done"]
    client = Scripted(script, input_tokens=5_000, summary="MIDTURN")
    cfg = _cfg(tmp_path, compact_at_tokens=100)
    messages = [{"role": "system", "content": "s"}, {"role": "user", "content": "explore"}]

    ok = _run_tool_loop(_console(), cfg, client, AutoApprove(), messages, _usage(), stats={})

    assert ok is True
    assert client.summary_threads and set(client.summary_threads) == {"background-summary"}
    started = recorded.index(events.CompactionStarted("mid_turn", True))
    # It started before the tools of the round it overlaps.
    assert isinstance(recorded[started + 1], events.ToolCallStarted)
    finished = [e for e in recorded if isinstance(e, events.CompactionFinished)]
    assert finished and all(e.adopted for e in finished)
    summaries = [m for m in messages if "summarized mid-task" in str(m.get("content"))]
    assert len(summaries) == 1 and "explore" in summaries[0]["content"]
    # Whole call/result pairs after the summary: every tool result has its call.
    call_ids = {tc["id"] for m in messages for tc in (m.get("tool_calls") or [])}
    assert all(m["tool_call_id"] in call_ids for m in messages if m["role"] == "tool")


def test_a_mid_message_summary_keeps_what_the_user_added_while_working(tmp_path):
    _dirs(tmp_path, 12)
    script = [[("list_dir", {"path": f"d{i}"})] for i in range(1, 10)] + ["done"]
    client = Scripted(script, input_tokens=5_000, during={1: lambda: type_keys("only look at d3")})
    cfg = _cfg(tmp_path, compact_at_tokens=100)
    messages = [{"role": "system", "content": "s"}, {"role": "user", "content": "explore"}]

    _run_tool_loop(_console(), cfg, client, AutoApprove(), messages, _usage(), stats={})

    summary = next(m for m in messages if "summarized mid-task" in str(m.get("content")))
    assert "Added by the user while working:\nonly look at d3" in summary["content"]


def test_no_background_summary_alongside_a_tool_that_calls_the_model(tmp_path):
    st = agent_mod._LoopState()
    messages = [{"role": "system", "content": "s"}, {"role": "user", "content": "go"}]
    anchor = messages[1]
    for i in range(8):
        messages.append({"role": "assistant", "content": None, "tool_calls": [_call(i, "x", {})]})
        messages.append({"role": "tool", "tool_call_id": f"c{i}", "content": "ok"})
    cfg = _cfg(tmp_path, compact_at_tokens=100)
    stats = {"context_tokens": 10_000}
    calls = [_call(9, "delegate_task", {"task": "t"})]

    agent_mod._start_background_summary(cfg, Scripted([]), messages, stats, anchor, "go", calls, st)
    assert st.background is None

    agent_mod._start_background_summary(
        cfg, Scripted([]), messages, stats, anchor, "go", [_call(9, "read_file", {})], st
    )
    assert st.background is not None
    st.background.wait(5)


def test_a_failed_mid_message_summary_is_reported_and_the_task_goes_on(tmp_path):
    _dirs(tmp_path, 12)
    script = [[("list_dir", {"path": f"d{i}"})] for i in range(1, 9)] + ["done"]
    client = Scripted(script, input_tokens=5_000, summary=RuntimeError("summary failed"))
    console = _console()
    messages = [{"role": "system", "content": "s"}, {"role": "user", "content": "explore"}]

    ok = _run_tool_loop(
        console,
        _cfg(tmp_path, compact_at_tokens=100),
        client,
        AutoApprove(),
        messages,
        _usage(),
        stats={},
    )

    assert ok is True
    assert "Compaction skipped: summary failed" in console.file.getvalue()


def test_a_background_summary_still_running_when_the_loop_ends_is_dropped(
    tmp_path, recorded, monkeypatch
):
    _dirs(tmp_path, 12)
    script = [[("list_dir", {"path": f"d{i}"})] for i in range(1, 9)]
    client = Scripted(script, input_tokens=5_000, summary_delay=0.3)
    messages = [{"role": "system", "content": "s"}, {"role": "user", "content": "explore"}]
    original = agent_mod._execute_tool

    def quitting(*a, **kw):
        # The user quits at an approval in the round whose tools the summary overlaps
        # (round 7, the first with enough rounds behind it): the message ends there.
        if client.calls == 7:
            raise agent_mod.SessionQuit()
        return original(*a, **kw)

    monkeypatch.setattr(agent_mod, "_execute_tool", quitting)
    ok = _run_tool_loop(
        _console(),
        _cfg(tmp_path, compact_at_tokens=100),
        client,
        AutoApprove(),
        messages,
        _usage(),
        stats={},
    )

    assert ok is False
    assert events.CompactionStarted("mid_turn", True) in recorded
    finished = [e for e in recorded if isinstance(e, events.CompactionFinished)]
    assert finished and finished[-1].adopted is False
    assert not any("summarized mid-task" in str(m.get("content")) for m in messages)


# --- 5. loop events ---------------------------------------------------------------------


def test_a_two_round_turn_emits_its_lifecycle_in_order(tmp_path, recorded):
    _dirs(tmp_path, 1)
    client = Scripted([[("list_dir", {"path": "d1"})], "done"])
    messages = [{"role": "system", "content": "s"}]

    ok = agent_mod.run_turn(
        _console(), _cfg(tmp_path), client, AutoApprove(), messages, _usage(), "look", None, {}
    )

    assert ok
    kinds = [type(e).__name__ for e in recorded]
    assert kinds == [
        "TurnStarted",
        "StepStarted",
        "StepFinished",
        "ReplyKept",
        "ToolCallStarted",
        "ToolCallFinished",
        "StepStarted",
        "StepFinished",
        "ReplyKept",
        "TurnEnded",
    ]
    assert recorded[0] == events.TurnStarted(4)
    assert recorded[2].finish_reason == "tool_calls" and recorded[2].tool_calls == 1
    assert recorded[5].name == "list_dir" and recorded[5].ok is True
    assert recorded[-1].outcome == "done" and recorded[-1].steps == 2
    assert recorded[-1].tool_calls == 1


def test_turn_outcomes(tmp_path, recorded):
    class Raises:
        def __init__(self, exc):
            self.exc = exc

        def turn_stream(self, *a, **kw):
            raise self.exc
            yield  # pragma: no cover

    for exc, outcome in (
        (interrupt.Interrupted(), "interrupted"),
        (RuntimeError("bug"), "error"),
        (KeyboardInterrupt(), "interrupted"),  # as Esc: "cancelled" is an app's own
    ):
        recorded.clear()
        agent_mod.run_turn(
            _console(), _cfg(tmp_path), Raises(exc), AutoApprove(), [], _usage(), "go", None, {}
        )
        assert recorded[-1].outcome == outcome

    recorded.clear()
    client = Scripted([[("no_such_tool", {"n": i})] for i in range(10)])
    agent_mod.run_turn(_console(), _cfg(tmp_path), client, AutoApprove(), [], _usage(), "go")
    assert recorded[-1].outcome == "stopped"


def test_a_failing_subscriber_never_breaks_a_turn(tmp_path):
    def broken(event):
        raise ValueError("observer bug")

    unsubscribe = events.subscribe(broken)
    try:
        ok = agent_mod.run_turn(
            _console(), _cfg(tmp_path), Scripted(["hi"]), AutoApprove(), [], _usage(), "hello"
        )
    finally:
        unsubscribe()
    assert ok is True


def test_unsubscribe_stops_delivery():
    seen = []
    unsubscribe = events.subscribe(seen.append)
    events.emit(events.Nudged("tests"))
    unsubscribe()
    unsubscribe()  # twice is harmless
    events.emit(events.Nudged("tests"))
    assert seen == [events.Nudged("tests")]


def test_a_one_shot_run_gets_no_todo_nudge(tmp_path, monkeypatch):
    # `minnicode -p` has nobody to answer; the nudge was most of its extra calls.
    from minni_code.tools import shell

    monkeypatch.setattr(shell, "ONE_SHOT", True)
    monkeypatch.delenv(child_env.CHILD, raising=False)
    client = Scripted([[("update_todos", {"items": _todos("done", "pending")})], "I did it."])
    messages = [{"role": "user", "content": "go"}]

    _run_tool_loop(_console(), _cfg(tmp_path), client, AutoApprove(), messages, _usage())

    assert client.calls == 2
    assert not any(TODO_NUDGE.split("\n")[0] in (m.get("content") or "") for m in messages)


def test_a_child_agent_one_shot_keeps_the_todo_nudge(tmp_path, monkeypatch):
    from minni_code.tools import shell

    monkeypatch.setattr(shell, "ONE_SHOT", True)
    monkeypatch.setenv(child_env.CHILD, "1")
    client = Scripted(
        [[("update_todos", {"items": _todos("done", "pending")})], "I did it.", "Done now."]
    )
    messages = [{"role": "user", "content": "go"}]

    _run_tool_loop(_console(), _cfg(tmp_path), client, AutoApprove(), messages, _usage())

    assert any(TODO_NUDGE.split("\n")[0] in (m.get("content") or "") for m in messages)


def test_three_single_read_rounds_get_the_batch_hint_once(tmp_path):
    # A DeepSeek session made 33 of 33 rounds one read each, resending ~37k tokens
    # every round. The hint rides on the third round's result: no extra model call.
    for name in ("a", "b", "c", "d"):
        (tmp_path / name).mkdir()
    rounds = [[("list_dir", {"path": name})] for name in ("a", "b", "c", "d")]
    client = Scripted([*rounds, "done"])
    messages = [{"role": "user", "content": "look around"}]

    _run_tool_loop(_console(), _cfg(tmp_path), client, AutoApprove(), messages, _usage())

    hinted = [
        m for m in messages if m.get("role") == "tool" and "[MinniCode: your last" in m["content"]
    ]
    assert len(hinted) == 1 and "3 replies" in hinted[0]["content"]
    assert client.calls == 5  # the hint cost no model call


def test_a_reply_that_only_ticks_the_checklist_gets_the_hint_once(tmp_path):
    # On a free Nemotron run, 6 of 74 rounds were update_todos alone, each resending the whole
    # conversation. The hint rides on that round's result: no extra model call.
    (tmp_path / "a").mkdir()
    client = Scripted(
        [
            [("update_todos", {"items": _todos("in_progress", "pending")})],
            [("list_dir", {"path": "a"})],
            [("update_todos", {"items": _todos("done", "in_progress")})],
            "done",
        ]
    )
    messages = [{"role": "user", "content": "go"}]

    _run_tool_loop(_console(), _cfg(tmp_path), client, AutoApprove(), messages, _usage())

    hinted = [m for m in messages if m.get("role") == "tool" and "only updated the" in m["content"]]
    assert len(hinted) == 1 and "Todos updated (0/2" in hinted[0]["content"]
    assert client.calls == 4


def test_closing_the_checklist_or_ticking_it_beside_a_step_gets_no_todo_hint(tmp_path):
    (tmp_path / "a").mkdir()
    client = Scripted(
        [
            [("update_todos", {"items": _todos("in_progress")}), ("list_dir", {"path": "a"})],
            [("update_todos", {"items": _todos("done")})],
            "done",
        ]
    )
    messages = [{"role": "user", "content": "go"}]

    _run_tool_loop(_console(), _cfg(tmp_path), client, AutoApprove(), messages, _usage())

    assert not any("only updated the" in (m.get("content") or "") for m in messages)


def test_two_single_reads_or_a_batch_get_no_hint(tmp_path):
    for name in ("a", "b", "c"):
        (tmp_path / name).mkdir()
    two = [("list_dir", {"path": "c"}), ("glob", {"pattern": "*"})]
    client = Scripted(
        [
            [("list_dir", {"path": "a"})],
            [("list_dir", {"path": "b"})],
            two,
            [("glob", {"pattern": "a*"})],
            "done",
        ]
    )
    messages = [{"role": "user", "content": "look around"}]

    _run_tool_loop(_console(), _cfg(tmp_path), client, AutoApprove(), messages, _usage())

    assert not any("[MinniCode: your last" in str(m.get("content")) for m in messages)


# --- the todo list kept current while files change ------------------------------------------------


def _writes(start, n):
    return [
        [("write_file", {"path": f"f{i}.txt", "content": "x"})] for i in range(start, start + n)
    ]


def test_edits_with_no_todo_update_put_the_list_on_the_result(tmp_path, recorded):
    script = [[("update_todos", {"items": _todos("in_progress", "pending")})]]
    script += _writes(1, nudges_mod.TODO_STALE_EDITS) + ["All done."]
    client = Scripted(script)
    messages = [{"role": "user", "content": "build it"}]

    _run_tool_loop(
        _console(),
        _cfg(tmp_path),
        client,
        AutoApprove(full_auto=True),
        messages,
        _usage(),
        stats={},
    )

    tool_results = [m["content"] for m in messages if m["role"] == "tool"]
    hinted = [r for r in tool_results if "file changes since your todo list" in r]
    assert len(hinted) == 1
    assert hinted[0] is tool_results[nudges_mod.TODO_STALE_EDITS]  # on the last write's result
    assert "step 1" in hinted[0] and "step 2" in hinted[0]
    assert events.Nudged("todo_stale") in recorded


def test_an_update_between_edits_resets_the_count(tmp_path):
    script = [[("update_todos", {"items": _todos("in_progress", "pending")})]]
    script += _writes(1, nudges_mod.TODO_STALE_EDITS - 1)
    script += [[("update_todos", {"items": _todos("done", "in_progress")})]]
    script += _writes(10, nudges_mod.TODO_STALE_EDITS - 1) + ["All done."]
    client = Scripted(script)
    messages = [{"role": "user", "content": "build it"}]

    _run_tool_loop(
        _console(),
        _cfg(tmp_path),
        client,
        AutoApprove(full_auto=True),
        messages,
        _usage(),
        stats={},
    )

    assert not any("file changes since your todo list" in str(m.get("content")) for m in messages)


def test_no_list_or_a_finished_list_gets_no_stale_hint(tmp_path):
    for first in ([], [[("update_todos", {"items": _todos("done", "done")})]]):
        todo.clear_todos()
        client = Scripted(first + _writes(1, nudges_mod.TODO_STALE_EDITS + 1) + ["Done."])
        messages = [{"role": "user", "content": "build it"}]
        _run_tool_loop(
            _console(),
            _cfg(tmp_path),
            client,
            AutoApprove(full_auto=True),
            messages,
            _usage(),
            stats={},
        )
        assert not any(
            "file changes since your todo list" in str(m.get("content")) for m in messages
        )


def test_the_loop_answers_its_reminder_with_noted(tmp_path):
    script = [[("update_todos", {"items": _todos("in_progress")})]] + _writes(1, 2) + ["Done."]
    messages = [{"role": "user", "content": "build it"}]
    _run_tool_loop(
        _console(),
        _cfg(tmp_path, reminder_every=2),
        Scripted(script),
        AutoApprove(full_auto=True),
        messages,
        _usage(),
        stats={},
    )
    i = next(k for k, m in enumerate(messages) if m.get("content") in memory_loader.ALL_REMINDERS)
    assert messages[i + 1]["content"] == "Noted."  # what a resumed transcript hides, word for word
