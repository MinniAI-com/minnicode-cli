"""A turn MinniCode ends early says why, on screen and in the --json output, and a run nobody
watches never tells the model that the person declined. Offline: a scripted client."""

import io
import json

from rich.console import Console

from minni_code.core.config import Config
from minni_code.engine import agent as agent_mod
from minni_code.engine import nudges, session_life
from minni_code.llm.client import BackendError
from minni_code.memory import loader
from minni_code.safety import (
    USER_DECLINED,
    AutoApprove,
    declined_text,
    one_shot_flag,
    was_declined,
    was_not_asked,
)
from tests.cases import each_case
from tests.memory.test_project_facts import Scripted

RUN = ("run_shell", {"command": "node test/run.js"})


def _json_run(
    monkeypatch, capsys, tmp_path, script, client=Scripted, reminder_every=0, allowed=(), **flags
):
    client = client(script)
    monkeypatch.setattr(session_life, "DirectClient", lambda *a, **k: client)
    cfg = Config(provider="nvidia", model=None, root=str(tmp_path))
    cfg.reminder_every = reminder_every
    cfg.auto_approve_commands = list(allowed)
    code = session_life.run_session(
        cfg,
        one_shot="Fix the failing test.",
        json_output=True,
        save_sessions=False,
        auto_edits=True,
        **flags,
    )
    return code, json.loads(capsys.readouterr().out), client


def _no_checkpoint_calls(messages):
    return [m["content"] for m in messages if m.get("role") == "tool"]


class Watching(Scripted):
    """Keeps what each call was sent: the messages and the names of the tools offered."""

    def __init__(self, script):
        super().__init__(script)
        self.seen, self.offered = [], []

    def turn_stream(self, messages, tools=None, *a, **k):
        self.seen.append(list(messages))
        self.offered.append({t["function"]["name"] for t in tools or []})
        yield from super().turn_stream(messages, tools, *a, **k)


def test_a_step_nobody_can_allow_is_taken_away_and_the_run_finishes(monkeypatch, capsys, tmp_path):
    """The run as it happened: the test command is not allowed in this run, and the model sends it
    again, in the same words or in others. The tool goes, and the model finishes without it."""
    reworded = [[("run_shell", {"command": f"node -e {i}"})] for i in range(3)]
    each_case(
        _case_a_step_nobody_can_allow_is_taken_away,
        "script",
        [[[RUN]] * 3, reworded],
        monkeypatch=monkeypatch,
        capsys=capsys,
        tmp_path=tmp_path,
    )


def _case_a_step_nobody_can_allow_is_taken_away(monkeypatch, capsys, tmp_path, script):
    code, data, client = _json_run(
        monkeypatch, capsys, tmp_path, [*script, "Fixed, not tested."], client=Watching
    )

    assert code == 0 and data["ok"] is True and data["stopped"] is None
    assert data["result"] == "Fixed, not tested."
    assert all("run_shell" in names for names in client.offered[:3])
    assert "run_shell" not in client.offered[3] and "edit_file" in client.offered[3]
    asked = client.seen[3][-1]
    assert asked["role"] == "user" and "Nobody is here to say yes to run_shell" in asked["content"]
    assert nudges.is_nudge(asked["content"])  # never shown as the person's words


def test_a_step_that_ran_in_between_keeps_the_tool(monkeypatch, capsys, tmp_path):
    allowed = [("run_shell", {"command": "echo ok"})]
    script = [[RUN], [RUN], allowed, [RUN], [RUN], "Done."]
    _code, data, client = _json_run(
        monkeypatch, capsys, tmp_path, script, client=Watching, allowed=["echo ok"]
    )

    results = _no_checkpoint_calls(client.seen[-1])
    assert not was_declined(results[2])  # allowed in the settings
    assert data["ok"] is True and all("run_shell" in names for names in client.offered)


def test_the_reminder_to_run_the_tests_waits_when_they_were_refused(monkeypatch, capsys, tmp_path):
    """It told the model to run the tests with run_shell right after run_shell was refused."""
    edit = ("write_file", {"path": "a.py", "content": "x = 1\n"})
    script = [[edit], [RUN], [RUN], "Done."]
    _code, data, client = _json_run(
        monkeypatch, capsys, tmp_path, script, client=Watching, reminder_every=1
    )
    # One after the edit, none after a refused command.
    sent = [m["content"] for m in client.seen[-1] if m["content"] in loader.ALL_REMINDERS]
    assert len(sent) == 1 and data["result"] == "Done."


def test_the_result_is_never_minnicodes_own_acknowledgement():
    messages = [
        {"role": "assistant", "content": "The fix is in."},
        {"role": "user", "content": loader.REMINDERS_NO_TESTS},
        {"role": "assistant", "content": "Noted."},
    ]
    assert session_life._last_assistant_text(messages) == "The fix is in."
    assert (
        session_life._last_assistant_text([{"role": "assistant", "content": "Noted."}]) == "Noted."
    )


def test_the_json_output_names_the_step_that_kept_being_asked_for(monkeypatch, capsys, tmp_path):
    """A model that sends the call once more after the tool is gone is stopped, with the reason."""
    code, data, client = _json_run(monkeypatch, capsys, tmp_path, [[RUN]] * 6)

    assert code == 1 and data["ok"] is False and client.calls == 4
    assert data["stopped"] == (
        "Stopped: the model asked 4 times in a row for the same step, Bash(node test/run.js). "
        "This run may not do that without your yes, and it cannot ask. Add --allow-shell to "
        "allow it."
    )


def test_a_finished_run_has_no_reason(monkeypatch, capsys, tmp_path):
    code, data, _client = _json_run(monkeypatch, capsys, tmp_path, [[RUN], "The fix is in."])

    assert code == 0 and data["ok"] is True and data["stopped"] is None


def test_nobody_declined_so_the_model_is_not_told_so(monkeypatch, capsys, tmp_path):
    script = [[RUN], "Done."]
    _code, _data, client = _json_run(monkeypatch, capsys, tmp_path, script, client=Watching)

    told = _no_checkpoint_calls(client.seen[-1])[-1]
    assert "User declined" not in told and "different approach" not in told
    assert told.startswith("Not run: nobody is here to say yes")
    assert "--allow-shell" not in told  # a model tried the flag in a command, then saved it
    assert was_declined(told) and was_not_asked(told)


def test_a_persons_no_is_still_theirs():
    auto = AutoApprove()
    said = declined_text(auto, *RUN)
    assert said == USER_DECLINED and was_declined(said) and not was_not_asked(said)


def test_a_provider_failure_is_named_too(monkeypatch, capsys, tmp_path):
    class Down(Scripted):
        def turn_stream(self, *a, **k):
            raise BackendError("NVIDIA did not answer in 120 s.")
            yield

    client = Down([])
    monkeypatch.setattr(session_life, "DirectClient", lambda *a, **k: client)
    cfg = Config(provider="nvidia", model=None, root=str(tmp_path))
    code = session_life.run_session(cfg, one_shot="hi", json_output=True, save_sessions=False)
    data = json.loads(capsys.readouterr().out)

    assert code == 1 and data["stopped"] == "NVIDIA did not answer in 120 s."


def _loop(tmp_path, script):
    console = Console(file=io.StringIO(), force_terminal=False, width=400)
    cfg = Config(provider="fake", model=None, root=str(tmp_path))
    messages, stats = [{"role": "user", "content": "go"}], {}
    usage = {"input_tokens": 0, "output_tokens": 0}
    client = Scripted(script)
    ok = agent_mod._run_tool_loop(console, cfg, client, AutoApprove(), messages, usage, stats=stats)
    assert ok is False
    return console.file.getvalue(), stats["stopped"]


def _case_the_screen_and_the_record_say_the_same_in_plain_words(tmp_path, script, starts, ends):
    out, stopped = _loop(tmp_path, script)

    assert stopped.startswith(starts) and stopped.endswith(ends)
    assert stopped in out and "nudge" not in stopped and ";" not in stopped


def test_the_flag_named_is_one_that_allows_the_step(tmp_path):
    assert one_shot_flag(*RUN, str(tmp_path)) == "--allow-shell"
    assert one_shot_flag("write_file", {"path": "a.py", "content": ""}, str(tmp_path)) == "--yes"


def test_the_screen_and_the_record_say_the_same_in_plain_words(tmp_path):
    each_case(
        _case_the_screen_and_the_record_say_the_same_in_plain_words,
        "script,starts,ends",
        [
            (
                [[("list_dir", {"path": "."})]] * 4,
                "Stopped: the model asked 4 times in a row for the same step, List(.).",
                "It got the same answer each time. Send another message to go on. The conversation "
                "is kept.",
            ),
            (
                [[("read_file", {"path": "gone.py"})]] * 4,
                "Stopped: the model asked 4 times in a row for the same step, Read(gone.py). "
                "It failed each time: No such file: ",
                "Send another message to go on. The conversation is kept.",
            ),
            (
                [[("read_file", {"path": f"gone{i}.py"})] for i in range(6)],
                "Stopped: the last 6 steps all failed. The last error: ",
                "Send another message to go on. The conversation is kept.",
            ),
        ],
        tmp_path=tmp_path,
    )
