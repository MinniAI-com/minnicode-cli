"""Three token findings. MinniCode's end-of-turn questions are asked
with a short record of the turn, not the whole conversation; an unchanged file read again is a
pointer; a large file read whole returns its start; and a Claude model on OpenRouter is asked
to cache the prompt."""

import os
import types

from minni_code.engine import agent
from minni_code.llm import providers
from minni_code.tools import fs


def _cfg(tmp_path, provider="nvidia"):
    return types.SimpleNamespace(
        provider=provider, model="some/model", max_tokens=512, root=str(tmp_path)
    )


def _conversation():
    big = "x" * 40_000
    return [
        {"role": "system", "content": "SYSTEM PROMPT"},
        {"role": "user", "content": "an older request"},
        {"role": "assistant", "content": "an older answer", "tool_calls": None},
        {"role": "user", "content": "Fix the lap counter in game.py"},
        {
            "role": "assistant",
            "content": None,
            "tool_calls": [
                {
                    "id": "c1",
                    "function": {"name": "read_file", "arguments": '{"path": "game.py"}'},
                }
            ],
        },
        {"role": "tool", "tool_call_id": "c1", "content": big},
        {"role": "assistant", "content": "Done: the lap counter is fixed.", "tool_calls": None},
    ]


class _Client:
    def __init__(self, reply=None, fail=False):
        self.reply = reply or {"role": "assistant", "content": "Not verified: nothing"}
        self.fail, self.requests, self.tools = fail, [], []

    def turn(self, messages, tools=None, **more):
        if self.fail:
            raise RuntimeError("provider down")
        self.requests.append(messages)
        self.tools.append(tools)
        return {"message": self.reply, "usage": {"input_tokens": 900, "output_tokens": 20}}


def _usage():
    return {"input_tokens": 0, "output_tokens": 0, "reasoning_tokens": 0}


def test_the_record_of_a_turn_is_short_and_keeps_the_request_and_the_answer():
    messages = _conversation()
    record = agent._turn_digest(messages, 4)
    assert len(record) < 3_000
    assert "REQUEST: Fix the lap counter in game.py" in record
    assert "YOU CALLED read_file" in record
    assert "YOU SAID: Done: the lap counter is fixed." in record
    assert "an older request" not in record


def test_a_long_turn_keeps_its_request_and_its_end():
    messages = _conversation()
    for n in range(200):
        messages.insert(6, {"role": "tool", "tool_call_id": f"t{n}", "content": "y" * 400})
    record = agent._turn_digest(messages, 4)
    assert len(record) <= agent.FOLLOW_UP_DIGEST_CHARS + 60
    assert record.startswith("REQUEST: Fix the lap counter")
    assert record.rstrip().endswith("Done: the lap counter is fixed.")


def test_a_follow_up_question_is_asked_without_the_conversation(tmp_path):
    client, usage, messages = _Client(), _usage(), _conversation()
    reply = agent._asked_aside(_cfg(tmp_path), client, messages, 4, "What was not verified?", usage)
    assert reply["content"] == "Not verified: nothing"
    (request,) = client.requests
    assert [m["role"] for m in request] == ["system", "user"]
    assert request[0]["content"] == "SYSTEM PROMPT"
    assert request[1]["content"].endswith("What was not verified?")
    assert sum(len(str(m["content"])) for m in request) < 4_000
    assert usage["input_tokens"] == 900
    assert len(messages) == 7  # the caller adds the question and the answer


def test_on_the_claude_sign_in_the_question_stays_in_the_conversation(tmp_path):
    client = _Client()
    cfg = _cfg(tmp_path, provider="claude")
    assert agent._asked_aside(cfg, client, _conversation(), 4, "q", _usage()) is None
    assert client.requests == []


def test_a_failed_aside_call_falls_back_to_the_conversation(tmp_path):
    cfg = _cfg(tmp_path)
    assert agent._asked_aside(cfg, _Client(fail=True), _conversation(), 4, "q", _usage()) is None
    assert agent._asked_aside(cfg, object(), _conversation(), 4, "q", _usage()) is None


def test_the_facts_step_saves_from_the_record_and_ends_the_turn(tmp_path, monkeypatch):
    saved = []

    def execute(console, cfg, auto, name, args, **more):
        saved.append((name, args))
        return "saved kimi-run"

    monkeypatch.setattr(agent, "_execute_tool", execute)
    call = {
        "id": "s1",
        "function": {
            "name": "save_memory",
            "arguments": '{"name": "kimi-run", "content": "Run it with python main.py."}',
        },
    }
    other = {"id": "s2", "function": {"name": "run_shell", "arguments": '{"command": "dir"}'}}
    client = _Client({"role": "assistant", "content": None, "tool_calls": [call, other]})
    messages = _conversation()
    done = agent._facts_aside(None, _cfg(tmp_path), None, client, messages, 4, _usage())
    assert done
    assert saved == [
        ("save_memory", {"name": "kimi-run", "content": "Run it with python main.py."})
    ]
    assert [t["function"]["name"] for t in client.tools[0]] == ["save_memory"]
    tail = messages[7:]
    assert [m["role"] for m in tail] == ["user", "assistant", "tool", "assistant"]
    assert tail[1]["tool_calls"] == [call]  # only the save runs, never another tool
    assert tail[2] == {"role": "tool", "tool_call_id": "s1", "content": "saved kimi-run"}


def test_the_facts_step_with_nothing_to_save_adds_two_short_lines(tmp_path):
    client = _Client({"role": "assistant", "content": "Nothing qualifies.", "tool_calls": None})
    messages = _conversation()
    assert agent._facts_aside(None, _cfg(tmp_path), None, client, messages, 4, _usage())
    assert [m["role"] for m in messages[7:]] == ["user", "assistant"]
    assert messages[-1]["content"] == "Nothing qualifies."


def test_an_unchanged_file_read_again_is_a_pointer(tmp_path):
    path = tmp_path / "game.py"
    path.write_text("lap = 1\n", encoding="utf-8")
    cfg, stats, args = _cfg(tmp_path), {}, {"path": "game.py"}
    signature = ("read_file", '{"path": "game.py"}')
    messages = [{"role": "tool", "tool_call_id": "c1", "content": "lap = 1\n"}]
    assert not agent._unchanged_read(cfg, stats, messages, signature, args)
    agent._keep_read(cfg, stats, "read_file", signature, "c1", args, "lap = 1\n", False)
    assert agent._unchanged_read(cfg, stats, messages, signature, args)
    # Another range is another call.
    assert not agent._unchanged_read(cfg, stats, messages, ("read_file", "other"), args)


def test_a_changed_file_is_read_again(tmp_path):
    path = tmp_path / "game.py"
    path.write_text("lap = 1\n", encoding="utf-8")
    cfg, stats, args = _cfg(tmp_path), {}, {"path": "game.py"}
    signature = ("read_file", '{"path": "game.py"}')
    messages = [{"role": "tool", "tool_call_id": "c1", "content": "lap = 1\n"}]
    agent._keep_read(cfg, stats, "read_file", signature, "c1", args, "lap = 1\n", False)
    path.write_text("lap = 2 and more\n", encoding="utf-8")
    assert not agent._unchanged_read(cfg, stats, messages, signature, args)


def test_a_change_in_the_same_tick_to_the_same_length_is_read_again(tmp_path):
    """Windows' clock can give two writes the same time."""
    path = tmp_path / "game.py"
    path.write_text("old", encoding="utf-8")
    cfg, stats, args = _cfg(tmp_path), {}, {"path": "game.py"}
    signature = ("read_file", '{"path": "game.py"}')
    messages = [{"role": "tool", "tool_call_id": "c1", "content": "old"}]
    agent._keep_read(cfg, stats, "read_file", signature, "c1", args, "old", False)
    before = path.stat().st_mtime_ns
    path.write_text("new", encoding="utf-8")
    os.utime(path, ns=(before, before))
    assert not agent._unchanged_read(cfg, stats, messages, signature, args)


def test_a_read_whose_result_was_cleared_is_read_again(tmp_path):
    path = tmp_path / "game.py"
    path.write_text("lap = 1\n", encoding="utf-8")
    cfg, stats, args = _cfg(tmp_path), {}, {"path": "game.py"}
    signature = ("read_file", '{"path": "game.py"}')
    agent._keep_read(cfg, stats, "read_file", signature, "c1", args, "lap = 1\n", False)
    stubbed = [{"role": "tool", "tool_call_id": "c1", "content": "[elided to save context: x]"}]
    assert not agent._unchanged_read(cfg, stats, stubbed, signature, args)
    assert not agent._unchanged_read(cfg, stats, [], signature, args)


def test_a_failed_read_or_a_pointer_is_never_kept(tmp_path):
    cfg, stats, args = _cfg(tmp_path), {}, {"path": "game.py"}
    agent._keep_read(cfg, stats, "read_file", "s", "c1", args, "Error: no", True)
    agent._keep_read(cfg, stats, "read_file", "s", "c1", args, agent.UNCHANGED_READ, False)
    agent._keep_read(cfg, stats, "list_dir", "s", "c1", args, "a\nb", False)
    assert not stats.get("reads_kept")


def test_a_large_file_read_whole_returns_its_start_and_says_how_to_get_the_rest(tmp_path):
    lines = [f"line {n} " + "x" * 60 + "\n" for n in range(1, 1001)]
    (tmp_path / "big.py").write_text("".join(lines), encoding="utf-8")
    out = fs.read_file(str(tmp_path), "big.py")
    assert len(out) < fs.WHOLE_READ_CHARS + 400
    assert out.startswith("line 1 ")
    assert "of 1000: a large file" in out and "start_line and end_line" in out
    shown = int(out.split("(lines 1-")[1].split(" of ")[0])
    assert out.split("\n(lines 1-")[0] == "".join(lines[:shown])  # cut at a line, never inside one


def test_a_range_and_a_small_file_are_read_as_asked(tmp_path):
    lines = [f"line {n} " + "x" * 60 + "\n" for n in range(1, 1001)]
    (tmp_path / "big.py").write_text("".join(lines), encoding="utf-8")
    ranged = fs.read_file(str(tmp_path), "big.py", start_line=1, end_line=600)
    assert "line 600 " in ranged and "a large file" not in ranged
    (tmp_path / "small.py").write_text("a = 1\nb = 2\n", encoding="utf-8")
    assert fs.read_file(str(tmp_path), "small.py") == "a = 1\nb = 2\n"


def test_clearing_starts_earlier():
    assert agent.TURN_EVICT_OVER == 40_000
    assert agent.IN_TURN_EVICT_OVER == 80_000


def test_a_claude_model_on_openrouter_is_asked_to_cache(monkeypatch):
    call = {"messages": [{"role": "user", "content": "hi"}], "max_tokens": 10}
    _, _, body = providers._request(
        providers.OPENROUTER, "key", "anthropic/claude-haiku-5.5", call, False
    )
    assert body["cache_control"] == {"type": "ephemeral"}
    _, _, body = providers._request(
        providers.OPENROUTER, "key", "moonshotai/kimi-k3.1-pro", call, False
    )
    assert "cache_control" not in body
    _, _, body = providers._request(providers.NVIDIA, "key", "anthropic/claude-x", call, False)
    assert "cache_control" not in body
    assert os.environ is not None
