"""What four app builds on macOS showed: a tool call with a slip in its JSON was
dropped, a reply cut while thinking was tried four times, the answer written after closing the
todo list was lost, a list sent as text was refused, closing the list took a call of its own,
and a one-shot run said a window was open that it had just closed."""

# ruff: noqa: F811 (fake_claude is the shared fixture, taken as each test's argument)

import io
import json
import sys

import pytest
from rich.console import Console

from minni_code.core.config import Config
from minni_code.engine import agent
from minni_code.engine.agent import _run_tool_loop
from minni_code.safety import AutoApprove
from minni_code.tools import shell, todo
from tests.cases import each_case

# A string that ends in a quote, the quote not escaped.
BAD = (
    '<tool_call>{"name": "edit_file", "arguments": '
    '{"path": "a.py", "old_text": "t = ""}}</tool_call>'
)
GOOD = '<tool_call>{"name": "run_shell", "arguments": {"command": "ls"}}</tool_call>'
ANSWER = "Saved at ~/Documents/App/app.py. Run it with python3 app.py in that folder. " * 2
USER = [{"role": "user", "content": "go"}]


@pytest.fixture(autouse=True)
def clean():
    todo.clear_todos()
    yield
    todo.clear_todos()


def test_the_model_hears_about_it_and_the_next_call_runs(tmp_path):
    (tmp_path / "a.py").write_text("t = 1\n")
    bad = {"id": "c1", "type": "function", "function": {"name": "edit_file", "arguments": "{bad"}}
    good = {"path": "a.py", "old_text": "1", "new_text": "2"}
    fixed = {**bad, "id": "c2", "function": {"name": "edit_file", "arguments": json.dumps(good)}}
    client = Model([bad], [fixed], "Done.")
    messages = list(USER)
    loop(tmp_path, client, messages)
    assert (tmp_path / "a.py").read_text() == "t = 2\n"
    assert any("Invalid JSON arguments" in str(m.get("content")) for m in messages)


# --- a reply cut by the cap ------------------------------------------------------------------


class Model:
    """Plays rounds: a list of calls, (calls, closing text), or the final reply."""

    def __init__(self, *script):
        self.script, self.calls = list(script), 0

    def turn_stream(self, messages, tools=None, **kw):
        self.calls += 1
        step = self.script.pop(0)
        usage = {"input_tokens": 1, "output_tokens": 1}
        if isinstance(step, str):
            message = {"role": "assistant", "content": step, "tool_calls": None}
            yield ("done", {"message": message, "finish_reason": "stop", "usage": usage})
            return
        calls, closing = step if isinstance(step, tuple) else (step, "")
        message = {"role": "assistant", "content": None, "tool_calls": calls}
        done = {"message": message, "finish_reason": "tool_calls", "usage": usage}
        yield ("done", {**done, "closing": closing})


def todos_call(i, *statuses, as_text=False):
    items = [{"text": f"s{n}", "status": s} for n, s in enumerate(statuses)]
    args = {"items": json.dumps(items) if as_text else items}
    call = {"name": "update_todos", "arguments": json.dumps(args)}
    return {"id": f"t{i}", "type": "function", "function": call}


def loop(root, client, messages, stats=None):
    buf = io.StringIO()
    console = Console(file=buf, force_terminal=False, width=200)
    cfg = Config(provider="fake", model=None, root=str(root))
    usage = {"input_tokens": 0, "output_tokens": 0}
    auto = AutoApprove(files=True)
    ok = _run_tool_loop(console, cfg, client, auto, messages, usage, stats=stats)
    return ok, buf.getvalue()


def test_the_answer_ends_the_turn_without_another_call(tmp_path):
    client = Model(([todos_call(1, "done", "done")], ANSWER))
    messages, stats = list(USER), {}
    ok, out = loop(tmp_path, client, messages, stats)
    assert ok and client.calls == 1 and stats["tool_turns"] == 1
    assert "python3 app.py" in out
    assert [m["role"] for m in messages] == ["user", "assistant", "tool", "assistant"]
    assert messages[-1]["content"] == ANSWER


def test_an_answer_does_not_end_a_list_that_is_still_open(tmp_path):
    client = Model(([todos_call(1, "done", "pending")], ANSWER), "Not yet.", "Not yet.")
    loop(tmp_path, client, list(USER))
    assert client.calls > 1


# --- todos ------------------------------------------------------------------------------------


def test_a_list_sent_as_json_text_is_taken(tmp_path):
    client = Model([todos_call(1, "done", "done", as_text=True)], "Done.")
    messages = list(USER)
    loop(tmp_path, client, messages)
    assert "Todos updated (2/2 done)" in messages[2]["content"]


def test_text_that_only_looks_like_a_list_stays_text():
    args = {"path": "a.json", "content": "[1, 2]"}
    assert agent._unquoted("write_file", args) == args
    assert agent._unquoted("update_todos", {"items": "[not json"}) == {"items": "[not json"}
    assert agent._unquoted("no_such_tool", {"items": "[]"}) == {"items": "[]"}


def test_the_answer_closes_the_last_step_in_progress(tmp_path):
    client = Model([todos_call(1, "done", "in_progress")], "All built.")
    ok, _ = loop(tmp_path, client, list(USER))
    assert ok and client.calls == 2
    assert all(i["status"] == "done" for i in todo.current_todos())


def _case_test_any_other_open_step_is_still_asked_about(tmp_path, statuses):
    client = Model([todos_call(1, *statuses)], "Done.", "Done.")
    loop(tmp_path, client, list(USER))
    assert client.calls == 3


def test_any_other_open_step_is_still_asked_about(tmp_path):
    each_case(
        _case_test_any_other_open_step_is_still_asked_about,
        "statuses",
        [("in_progress", "pending"), ("done", "pending")],
        tmp_path=tmp_path,
        autouse=("clean",),
    )


def test_a_question_to_the_user_closes_nothing(tmp_path):
    client = Model([todos_call(1, "done", "in_progress")], "Should I open the app?")
    loop(tmp_path, client, list(USER))
    assert todo.current_todos()[-1]["status"] == "in_progress"


# --- a background program in a one-shot run ------------------------------------------------------


def _case_test_a_one_shot_run_says_its_background_program_ends_with_it(
    tmp_path, monkeypatch, one_shot
):
    monkeypatch.setattr(shell, "ONE_SHOT", one_shot)
    command = f'"{sys.executable}" -c "import time; time.sleep(30)"'
    try:
        out = shell.run_shell(str(tmp_path), command, background=True)
    finally:
        shell.stop_all_background()
    assert out.startswith("started in the background (pid ")
    assert ("do not tell the user it is running" in out) is one_shot


def test_a_one_shot_run_says_its_background_program_ends_with_it(tmp_path, monkeypatch):
    each_case(
        _case_test_a_one_shot_run_says_its_background_program_ends_with_it,
        "one_shot",
        [True, False],
        tmp_path=tmp_path,
        monkeypatch=monkeypatch,
        autouse=("clean",),
    )


# --- a colon in a command, off Windows -----------------------------------------------------------


def _case_test_a_colon_is_not_a_data_stream_off_windows(tmp_path, command):
    assert shell.command_escape_reason(str(tmp_path), command) is None


@pytest.mark.skipif(sys.platform == "win32", reason="NTFS has data streams")
def test_a_colon_is_not_a_data_stream_off_windows(tmp_path):
    each_case(
        _case_test_a_colon_is_not_a_data_stream_off_windows,
        "command",
        [
            'python3 -c "import sys\\ntry:\\n    x=1\\nexcept ValueError:\\n    pass"',
            'git commit -m "Fix a/b: read it once"',
            "curl -s http://localhost:8000/a:b",
        ],
        tmp_path=tmp_path,
        autouse=("clean",),
    )


def _case_test_a_secret_beside_a_colon_is_still_refused(tmp_path, command):
    assert shell.command_escape_reason(str(tmp_path), command)


def test_a_secret_beside_a_colon_is_still_refused(tmp_path):
    each_case(
        _case_test_a_secret_beside_a_colon_is_still_refused,
        "command",
        ["cat .env", "cat ./.env:x/../.env", "cat .ssh/id_rsa"],
        tmp_path=tmp_path,
        autouse=("clean",),
    )


class TextFirstModel(Model):
    """A round whose answer comes before its calls: (text, calls)."""

    def turn_stream(self, messages, tools=None, **kw):
        step = self.script[0]
        if isinstance(step, tuple) and isinstance(step[0], str):
            self.script.pop(0)
            self.calls += 1
            text, calls = step
            message = {"role": "assistant", "content": text, "tool_calls": calls}
            usage = {"input_tokens": 1, "output_tokens": 1}
            yield ("done", {"message": message, "finish_reason": "tool_calls", "usage": usage})
            return
        yield from super().turn_stream(messages, tools, **kw)


def test_an_answer_given_before_closing_the_list_ends_the_turn(tmp_path):
    """The summary, then update_todos closing every item, then one more call that only said
    "All four steps are done"."""
    client = TextFirstModel((ANSWER, [todos_call(1, "done", "done")]), "All done again.")
    messages = list(USER)
    ok, _ = loop(tmp_path, client, messages)
    assert ok and client.calls == 1
    assert [m["role"] for m in messages] == ["user", "assistant", "tool"]


def test_a_short_line_before_closing_the_list_still_gets_its_answer(tmp_path):
    client = TextFirstModel(("Closing the list.", [todos_call(1, "done", "done")]), ANSWER)
    ok, _ = loop(tmp_path, client, list(USER))
    assert ok and client.calls == 2


def test_an_answer_before_a_list_left_open_goes_on(tmp_path):
    client = TextFirstModel((ANSWER, [todos_call(1, "done", "pending")]), "Next.", "Next.")
    loop(tmp_path, client, list(USER))
    assert client.calls >= 2
