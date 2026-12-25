"""Review memories (memory/review.py): `/memory review` starts a turn whose every
change is a manage_memory proposal, made only on the person's yes; it does not start after
outside text or where nobody is in the chat."""

from __future__ import annotations

from minni_code.engine import session_life
from minni_code.memory import memorydir, review
from minni_code.safety import AutoApprove
from minni_code.tools import help_tools
from tests.cases import each_case
from tests.engine.test_init_agents import _Client, _state


def _seed(root):
    for name, text in (("deploy-day", "We deploy on Fridays."), ("deploy-when", "Deploys: Fri.")):
        memorydir.write_memory(
            str(root), name, text, "project", text, origin=memorydir.Origin(by="model")
        )


def _names(root):
    return [m["name"] for m in memorydir.list_memories(str(root), "project")]


def _case_answer(answer, left, tmp_path, monkeypatch):
    root = tmp_path / "proj"
    root.mkdir(exist_ok=True)
    _seed(root)
    monkeypatch.setattr(help_tools, "ask_choice", lambda *a, **k: answer)
    client = _Client(
        "Merged nothing else.",
        calls=[
            ("manage_memory", {"action": "list"}),
            ("manage_memory", {"action": "forget", "name": "deploy-when"}),
        ],
    )
    state = _state(root, client)
    assert session_life.handle_input(state, review.COMMAND) == "turn"
    assert state.messages[1]["content"].startswith(review.INSTRUCTION[:40])
    assert _names(root) == left


def test_each_change_is_made_only_on_the_persons_yes(tmp_path, monkeypatch):
    each_case(
        _case_answer,
        "answer,left",
        [("no", ["deploy-day", "deploy-when"]), ("yes", ["deploy-day"])],
        tmp_path=tmp_path,
        monkeypatch=monkeypatch,
    )


def _case_refused(field, said, tmp_path):
    root = tmp_path / "proj"
    root.mkdir(exist_ok=True)
    auto = AutoApprove(root=str(root))
    setattr(auto, field, True)
    client = _Client("unused")
    state = _state(root, client, auto)
    assert session_life.handle_input(state, review.COMMAND) == "handled"
    assert client.n == 0
    assert said in " ".join(state.console.file.getvalue().split())


def test_not_after_outside_text_or_where_nobody_answers(tmp_path):
    each_case(
        _case_refused,
        "field,said",
        [
            ("read_outside", "waits for a session"),
            ("one_shot", "only in a chat you are in"),
            ("non_interactive", "only in a chat you are in"),
        ],
        tmp_path=tmp_path,
    )
