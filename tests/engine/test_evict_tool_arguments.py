"""The file text the model wrote (write_file,
edit_file, multi_edit, replace_lines arguments) is stubbed out of rounds that are over, the
same way large tool results are, so later calls stop resending it."""

import io
import json

from rich.console import Console

from minni_code.core import toolresult
from minni_code.core.config import Config
from minni_code.engine import agent as agent_mod
from minni_code.engine import compaction
from minni_code.llm import providers
from minni_code.safety import AutoApprove

BIG = "value = 1  # line of code\n" * 30  # 780 chars, valid Python


def _call(call_id, name, args):
    return {
        "id": call_id,
        "type": "function",
        "function": {"name": name, "arguments": json.dumps(args)},
    }


def _assistant(*calls):
    return {"role": "assistant", "content": None, "tool_calls": list(calls)}


def _tool(call_id, content):
    return {"role": "tool", "tool_call_id": call_id, "content": content}


def _args(messages, index, call=0):
    return json.loads(messages[index]["tool_calls"][call]["function"]["arguments"])


def _history():
    return [
        {"role": "system", "content": "s"},
        {"role": "user", "content": "build it"},
        _assistant(_call("c1", "write_file", {"path": "expenses/cli.py", "content": BIG})),
        _tool("c1", "Wrote expenses/cli.py (780 bytes)"),
        _assistant(
            _call("c2", "edit_file", {"path": "a.py", "old_text": BIG, "new_text": BIG + "x"}),
            _call("c3", "read_file", {"path": "a.py"}),
        ),
        _tool("c2", "Edited a.py"),
        _tool("c3", BIG),
        _assistant(_call("c4", "write_file", {"path": "b.py", "content": BIG})),
        _tool("c4", "Wrote b.py"),
    ]


def test_old_write_arguments_become_stubs_and_recent_ones_stay():
    messages = _history()
    rewritten = compaction.evict_tool_arguments(messages, before_index=7, min_chars=100)

    assert rewritten == 2
    first = _args(messages, 2)
    assert first["path"] == "expenses/cli.py"
    assert first["content"] == (
        "[elided to save context: 780 chars written in expenses/cli.py; read_file it if needed]"
    )
    edit = _args(messages, 4)
    assert edit["old_text"] == "[elided to save context: 780 chars replaced in a.py]"
    assert (
        edit["new_text"].startswith(compaction.EVICTED_MARKER) and "781 chars" in edit["new_text"]
    )
    assert _args(messages, 4, call=1) == {"path": "a.py"}  # a read keeps its arguments
    assert _args(messages, 7)["content"] == BIG  # at or after before_index: untouched
    # ids, names and the paired results are exactly as they were
    assert [tc["id"] for m in messages if m.get("tool_calls") for tc in m["tool_calls"]] == [
        "c1",
        "c2",
        "c3",
        "c4",
    ]
    assert messages[3]["content"] == "Wrote expenses/cli.py (780 bytes)"
    assert messages[6]["content"] == BIG  # results are evict_tool_results' job


def test_multi_edit_is_stubbed_per_edit_and_keeps_its_shape():
    messages = [
        _assistant(
            _call(
                "c1",
                "multi_edit",
                {
                    "edits": [
                        {"path": "a.py", "old_text": BIG, "new_text": BIG},
                        {"path": "b.py", "old_text": "tiny", "new_text": "tinier"},
                    ]
                },
            )
        ),
        _tool("c1", "Applied 2 edits"),
    ]
    assert compaction.evict_tool_arguments(messages, 1, 100) == 1
    edits = _args(messages, 0)["edits"]
    assert len(edits) == 2 and edits[0]["path"] == "a.py"
    assert edits[0]["old_text"] == "[elided to save context: 780 chars replaced in a.py]"
    assert "written in a.py" in edits[0]["new_text"]
    assert edits[1] == {
        "path": "b.py",
        "old_text": "tiny",
        "new_text": "tinier",
    }  # shorter than a stub


def test_a_failed_declined_or_unanswered_write_keeps_its_arguments():
    messages = [
        _assistant(_call("c1", "write_file", {"path": "a.py", "content": BIG})),
        toolresult.message("c1", toolresult.Failure("Tool error: 'a.py' is refused: protected.")),
        _assistant(_call("c2", "edit_file", {"path": "b.py", "old_text": BIG, "new_text": BIG})),
        _tool("c2", "User declined to run this action. Do not repeat the identical tool call."),
        _assistant(_call("c3", "write_file", {"path": "c.py", "content": BIG})),
        _tool("c3", "Interrupted by the user before this finished."),
        _assistant(_call("c4", "write_file", {"path": "d.py", "content": BIG})),
        # no result at all for c4
    ]
    assert compaction.evict_tool_arguments(messages, len(messages), 100) == 0
    kept = [
        json.loads(m["tool_calls"][0]["function"]["arguments"])
        for m in messages
        if m.get("tool_calls")
    ]
    assert all(BIG in a.values() for a in kept)


def test_idempotent_small_arguments_untouched_and_zero_disables():
    messages = _history()
    small = _assistant(_call("c9", "write_file", {"path": "s.py", "content": "x = 1\n"}))
    messages[2:2] = [small, _tool("c9", "Wrote s.py")]

    assert compaction.evict_tool_arguments(messages, len(messages), 0) == 0
    assert _args(messages, 4)["content"] == BIG

    first = compaction.evict_tool_arguments(messages, len(messages), 100)
    after_first = json.dumps(messages)
    second = compaction.evict_tool_arguments(messages, len(messages), 100)
    assert (first, second) == (3, 0)
    assert json.dumps(messages) == after_first
    assert _args(messages, 2) == {"path": "s.py", "content": "x = 1\n"}


def test_stubbed_history_is_still_what_the_providers_send():
    messages = _history()
    compaction.evict_stale(messages, len(messages), 100)

    tools = [{"type": "function", "function": {"name": "write_file", "parameters": {}}}]
    _, _, body = providers._request(
        providers.NVIDIA, "key", "m", {"messages": messages, "tools": tools}, stream=False
    )
    encoded = json.dumps(body)  # what goes on the wire
    assert "# line of code" not in encoded
    for m in body["messages"]:
        for tc in m.get("tool_calls") or []:
            assert set(tc) == {"id", "type", "function"} and tc["type"] == "function"
            assert isinstance(tc["function"]["arguments"], str)
            json.loads(tc["function"]["arguments"])  # minniai.com's Claude path parses it
    pending = set()
    for m in body["messages"]:
        if m.get("role") == "assistant" and m.get("tool_calls"):
            assert not pending
            pending = {tc["id"] for tc in m["tool_calls"]}
        elif m.get("role") == "tool":
            pending.discard(m["tool_call_id"])
    assert not pending
    # evict_stale did both halves: the large read result is a stub too
    assert messages[6]["content"].startswith(compaction.EVICTED_MARKER)


# --- the loop's three call sites -------------------------------------------------------


def _cfg(root, **overrides) -> Config:
    return Config(provider="fake", model=None, root=str(root), **overrides)


def _console():
    return Console(file=io.StringIO(), force_terminal=False)


class _WritesClient:
    """Writes f1.py, f2.py, ... one write_file per backend call, then finishes."""

    def __init__(self, rounds, input_tokens=100):
        self.rounds = rounds
        self.input_tokens = input_tokens
        self.calls = 0

    def turn_stream(self, messages, tools=None, tool_choice="auto", **kwargs):
        self.calls += 1
        usage = {"input_tokens": self.input_tokens, "output_tokens": 1}
        if self.calls <= self.rounds:
            call = _call(
                f"c{self.calls}", "write_file", {"path": f"f{self.calls}.py", "content": BIG}
            )
            msg = {"role": "assistant", "content": None, "tool_calls": [call]}
            yield ("done", {"message": msg, "finish_reason": "tool_calls", "usage": usage})
        else:
            msg = {"role": "assistant", "content": "done", "tool_calls": None}
            yield ("done", {"message": msg, "finish_reason": "stop", "usage": usage})


def _content(tc):
    return json.loads(tc["function"]["arguments"])["content"]


def _write_calls(messages):
    return [
        tc
        for m in messages
        if m.get("role") == "assistant"
        for tc in m.get("tool_calls") or []
        if tc["function"]["name"] == "write_file"
    ]


def test_inside_one_message_old_write_arguments_are_stubbed_past_half_the_summary_point(
    tmp_path,
):
    # 7 rounds, keep 2, the context past half the summary point: every round but the newest
    # two is stubbed, like results.
    cfg = _cfg(
        tmp_path,
        reminder_every=0,
        evict_in_turn_after=2,
        evict_tool_results_over=100,
        compact_at_tokens=1_000,
    )
    messages = [{"role": "system", "content": "s"}]
    ok = agent_mod.run_turn(
        _console(),
        cfg,
        _WritesClient(7, input_tokens=600),
        AutoApprove(files=True),
        messages,
        {"input_tokens": 0, "output_tokens": 0},
        "write the files",
        stats={},
    )
    assert ok
    assert all((tmp_path / f"f{n}.py").read_text(encoding="utf-8") == BIG for n in range(1, 8))
    calls = _write_calls(messages)
    assert len(calls) == 7
    # run_turn's own end-of-turn pass stubs nothing from this turn: the oldest were stubbed
    # mid-message (when that saved a quarter of the conversation), f6 and f7 are the newest
    # two rounds and stay whole.
    stubbed = [compaction.EVICTED_MARKER in tc["function"]["arguments"] for tc in calls]
    assert stubbed[0] and stubbed[-2:] == [False, False]
    assert all(
        json.loads(tc["function"]["arguments"])["path"] == f"f{n}.py"
        for n, tc in enumerate(calls, 1)
    )


def test_a_finished_turn_leaves_the_next_turn_with_stubs_only(tmp_path):
    cfg = _cfg(tmp_path, reminder_every=0, evict_tool_results_over=100)
    messages = [{"role": "system", "content": "s"}]
    usage = {"input_tokens": 0, "output_tokens": 0}
    agent_mod.run_turn(
        _console(), cfg, _WritesClient(1), AutoApprove(files=True), messages, usage, "one"
    )
    assert _content(_write_calls(messages)[0]) == BIG  # its own turn: kept

    agent_mod.run_turn(
        _console(), cfg, _WritesClient(1), AutoApprove(files=True), messages, usage, "two"
    )
    calls = _write_calls(messages)
    assert compaction.EVICTED_MARKER in calls[0]["function"]["arguments"]  # the earlier turn
    assert _content(calls[1]) == BIG  # this turn, until the next one ends
