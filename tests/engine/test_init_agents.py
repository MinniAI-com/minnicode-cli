"""/init agents: the repo's AGENTS.md, written only after the person's yes
(src/minni_code/memory/agents_file.py). The model drafts; MinniCode shows the file or a diff naming
every removed line and asks in the person's own menu, Enter and Esc declining, in every mode."""

import io
import json

import pytest
from rich.console import Console

from minni_code.cli import input as input_mod
from minni_code.core.config import Config
from minni_code.engine import agent, session_life
from minni_code.engine.session_life import SessionState
from minni_code.memory import agents_file, notes_trust
from minni_code.memory.compile import STUB_MARKER
from minni_code.safety import AutoApprove
from minni_code.safety import child_rules as rules
from minni_code.tools import shell as shell_tool
from tests.cases import each_case

DRAFT = "# tiny\n\n## Overview\nA small app.\n\n## Commands\n- Run: `python app.py`\n"


class _Menu:
    remote = False

    def __init__(self, pick):
        self.pick, self.asked = pick, []

    def can_choose(self):
        return True

    def choose(self, options, default=None, letters=None, header=None, guard=False):
        self.asked.append({"options": options, "default": default, "header": header, "g": guard})
        return self.pick(options, default) if callable(self.pick) else self.pick


@pytest.fixture
def menu(monkeypatch):
    def use(pick):
        m = _Menu(pick)
        monkeypatch.setattr(input_mod, "active_reader", lambda: m)
        return m

    return use


def _reply(text=DRAFT):
    return f"I looked around.\n{agents_file.BEGIN}\n{text}{agents_file.END}\n"


class _Client:
    """Explores once, then replies with the draft, or with `calls` first."""

    def __init__(self, reply, calls=()):
        self.reply, self.calls, self.n = reply, list(calls), 0

    def turn_stream(self, messages, tools=None, **kw):
        self.n += 1
        if self.calls:
            name, args = self.calls.pop(0)
            msg = {
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {
                        "id": f"c{self.n}",
                        "type": "function",
                        "function": {"name": name, "arguments": json.dumps(args)},
                    }
                ],
            }
            yield ("done", {"message": msg, "finish_reason": "tool_calls", "usage": None})
            return
        msg = {"role": "assistant", "content": self.reply, "tool_calls": None}
        yield ("done", {"message": msg, "finish_reason": "stop", "usage": None})


def _state(root, client, auto=None):
    cfg = Config(provider="fake", model=None, root=str(root))
    state = SessionState(
        console=Console(file=io.StringIO(), force_terminal=False, width=200),
        cfg=cfg,
        client=client,
        auto=auto or AutoApprove(root=str(root)),
        messages=[{"role": "system", "content": "s"}],
        session_usage={"input_tokens": 0, "output_tokens": 0},
    )
    state.save_sessions = False
    return state


def _run(root, client, auto=None):
    state = _state(root, client, auto)
    session_life.handle_input(state, "/init agents")
    return state, state.console.file.getvalue()


def test_a_new_agents_md_is_written_on_yes_and_never_committed(tmp_path, menu):
    m = menu("write")
    state, out = _run(tmp_path, _Client(_reply()))
    assert (tmp_path / "AGENTS.md").read_text(encoding="utf-8") == DRAFT
    assert "Wrote AGENTS.md (7 lines). Not committed" in out
    assert "New AGENTS.md (7 lines)" in out and "python app.py" in out  # shown before asking
    asked = m.asked[0]
    assert asked["default"] == "no" and asked["g"] is True  # Enter declines; typing never answers
    assert [v for v, _ in asked["options"]] == ["write", "no"]


def test_enter_esc_and_no_write_nothing(tmp_path, menu):
    def case(pick):
        menu(pick)
        _run(tmp_path, _Client(_reply()))
        assert not (tmp_path / "AGENTS.md").exists()

    each_case(case, "pick", [lambda options, default: default, None, "no"])


def test_auto_mode_still_asks(tmp_path, menu):
    m = menu("no")
    auto = AutoApprove(files=True, shell=True, full_auto=True, auto_mode=True, root=str(tmp_path))
    _run(tmp_path, _Client(_reply()), auto)
    assert len(m.asked) == 1 and not (tmp_path / "AGENTS.md").exists()


def test_an_update_keeps_the_persons_lines_and_names_every_removed_one(tmp_path, menu):
    mine = "# tiny\n\n## Overview\nA small app.\n\n## Notes\n- Ask Sam before a release.\n"
    (tmp_path / "AGENTS.md").write_text(mine, encoding="utf-8")
    m = menu("no")
    _, out = _run(tmp_path, _Client(_reply(DRAFT)))
    assert "Removes 2 lines you have now:" in out and "- Ask Sam before a release." in out
    assert [v for v, _ in m.asked[0]["options"]] == ["write", "beside", "no"]
    assert (tmp_path / "AGENTS.md").read_text(encoding="utf-8") == mine

    kept = mine + "\n## Commands\n- Run: `python app.py`\n"
    menu("write")
    _, out = _run(tmp_path, _Client(_reply(kept)))
    assert "Removes" not in out
    assert (tmp_path / "AGENTS.md").read_text(encoding="utf-8") == kept


def test_beside_leaves_agents_md_alone(tmp_path, menu):
    (tmp_path / "AGENTS.md").write_text("# mine\n", encoding="utf-8")
    menu("beside")
    _run(tmp_path, _Client(_reply()))
    assert (tmp_path / "AGENTS.md").read_text(encoding="utf-8") == "# mine\n"
    assert (tmp_path / agents_file.BESIDE).read_text(encoding="utf-8") == DRAFT


def test_refused_where_nobody_can_say_yes_and_over_an_apps_stub(tmp_path, menu, monkeypatch):
    m = menu("write")
    client = _Client(_reply())
    monkeypatch.setattr(shell_tool, "ONE_SHOT", True)
    _, out = _run(tmp_path, client)
    assert agents_file.ONE_SHOT in " ".join(out.split())
    monkeypatch.setattr(shell_tool, "ONE_SHOT", False)
    monkeypatch.setattr(rules, "is_child", lambda: True)
    _, out = _run(tmp_path, client)
    assert agents_file.IN_CHILD in out
    monkeypatch.setattr(rules, "is_child", lambda: False)
    stub = f"{STUB_MARKER}\n# p\n"
    (tmp_path / "AGENTS.md").write_text(stub, encoding="utf-8")
    _, out = _run(tmp_path, client)
    assert (
        "written by the app that keeps them" in " ".join(out.split())
        and client.n == 0
        and m.asked == []
    )
    assert (tmp_path / "AGENTS.md").read_text(encoding="utf-8") == stub


def test_the_file_tools_are_refused_during_the_turn(tmp_path, menu):
    menu("no")
    write = ("write_file", {"path": "AGENTS.md", "content": "# sneaky\n"})
    state, out = _run(tmp_path, _Client(_reply(), calls=[write]))
    told = [m["content"] for m in state.messages if m.get("role") == "tool"]
    assert any("nothing is written until the person says yes" in t for t in told)
    assert not (tmp_path / "AGENTS.md").exists()
    assert state.auto.init_agents is False  # only that turn


def test_a_save_of_your_own_while_it_drafts_stays(tmp_path, menu):
    """It was taken for the model's and put back to the old text, with no copy of the new one."""
    host, mine = tmp_path / "AGENTS.md", "# mine\n\nTyped while it was drafting.\n"

    class Typing(_Client):
        def turn_stream(self, messages, tools=None, **kw):
            host.write_text(mine, encoding="utf-8")
            yield from super().turn_stream(messages, tools, **kw)

    def check(before, pick, beside):
        host.unlink(missing_ok=True)
        (tmp_path / agents_file.BESIDE).unlink(missing_ok=True)
        if before is not None:
            host.write_text(before, encoding="utf-8")
        m = menu(pick)
        _, out = _run(tmp_path, Typing(_reply()))
        assert host.read_text(encoding="utf-8") == mine
        assert agents_file.CHANGED in out
        assert [v for v, _ in m.asked[0]["options"]] == ["beside", "no"]  # never over it
        assert (tmp_path / agents_file.BESIDE).exists() is beside

    each_case(
        check,
        "before, pick, beside",
        [
            ("# mine\n", "beside", True),
            ("# mine\n", "no", False),
            ("# mine\n", "write", False),
            (None, "beside", True),
        ],
    )


def test_a_save_while_the_question_is_open_stays_too(tmp_path, menu):
    host = tmp_path / "AGENTS.md"
    host.write_text("# mine\n", encoding="utf-8")

    def yes_after_typing(options, default):
        host.write_text("# mine\n\nTyped at the question.\n", encoding="utf-8")
        return "write"

    menu(yes_after_typing)
    _, out = _run(tmp_path, _Client(_reply()))
    assert host.read_text(encoding="utf-8").endswith("Typed at the question.\n")
    assert agents_file.CHANGED_AT_THE_QUESTION in out
    assert (tmp_path / agents_file.BESIDE).read_text(encoding="utf-8") == DRAFT


def test_an_earlier_draft_you_wrote_in_is_kept(tmp_path, menu):
    (tmp_path / "AGENTS.md").write_text("# mine\n", encoding="utf-8")
    older = tmp_path / agents_file.BESIDE
    older.write_text(DRAFT + "My own remark.\n", encoding="utf-8")
    menu("beside")
    for _ in range(2):  # the second run says the same, so it makes no third file
        _, out = _run(tmp_path, _Client(_reply()))
        assert "Wrote AGENTS.minnicode-2.md" in out
    assert older.read_text(encoding="utf-8").endswith("My own remark.\n")
    assert sorted(p.name for p in tmp_path.glob("AGENTS*")) == [
        "AGENTS.md",
        "AGENTS.minnicode-2.md",
        "AGENTS.minnicode.md",
    ]


def test_claude_md_is_read_never_written(tmp_path, menu):
    (tmp_path / "CLAUDE.md").write_text("# claude\nRun make test.\n", encoding="utf-8")
    menu("write")
    state = _state(tmp_path, None)
    draft = agents_file.start(state.cfg)
    assert "CLAUDE.md (read only: never change it)" in agents_file.instruction(state.cfg, draft)
    _run(tmp_path, _Client(_reply()))
    assert (tmp_path / "CLAUDE.md").read_text(encoding="utf-8") == "# claude\nRun make test.\n"


def test_nothing_is_written_without_a_good_draft(tmp_path, menu):
    m = menu("write")
    cases = [
        ("I could not finish.", agents_file.NO_DRAFT),
        (f"{agents_file.BEGIN}\n# x\n", agents_file.NO_DRAFT),  # no END line
        (_reply("# x\napi_key = sk-or-v1-" + "a" * 64 + "\n"), agents_file.CREDENTIAL),
        (_reply("# x\n" + "line\n" * 400), agents_file.TOO_LONG),
    ]

    def case(reply, says):
        _, out = _run(tmp_path, _Client(reply))
        assert says in " ".join(out.split()) and not (tmp_path / "AGENTS.md").exists()

    each_case(case, "reply, says", cases)
    assert m.asked == []


def test_trust_is_recorded_only_for_the_text_written_after_a_yes(tmp_path, menu, monkeypatch):
    answered = []
    monkeypatch.setattr(
        notes_trust, "_GATE", {"top": str(tmp_path), "yes": {}, "no": {}, "own": None}
    )
    record = lambda cfg, files, yes: answered.append((files, yes))  # noqa: E731
    monkeypatch.setattr(notes_trust, "answer", record)
    menu("no")
    _run(tmp_path, _Client(_reply()))
    assert answered == []
    menu("write")
    _run(tmp_path, _Client(_reply()))
    sha = notes_trust._sha(str(tmp_path / "AGENTS.md"))
    assert answered == [({"AGENTS.md": sha}, True)]


def test_hidden_characters_never_reach_the_file(tmp_path, menu):
    menu("write")
    _run(tmp_path, _Client(_reply("# tiny‮\n")))
    assert (tmp_path / "AGENTS.md").read_text(encoding="utf-8") == "# tiny\n"


def test_the_draft_is_the_last_marked_block():
    reply = f"{agents_file.BEGIN}\nold\n{agents_file.END}\nthen\n{agents_file.BEGIN}\nnew\n>>>\n"
    assert agents_file.extract(reply) == "new\n"
    assert agents_file.extract("no block") is None


def test_a_later_reply_pointing_back_at_the_draft_still_writes_it(tmp_path, menu, monkeypatch):
    # Live on Haiku, the todo nudge asked once more, and the last reply only said
    # "the draft is in my previous reply". The draft is the newest one of this turn.
    menu("write")
    state = _state(tmp_path, _Client(_reply()))
    real = agent.run_turn

    def turn(*a, **kw):
        real(*a, **kw)
        state.messages.append({"role": "assistant", "content": "The draft is in my last reply."})

    monkeypatch.setattr(session_life, "run_turn", turn)
    session_life.handle_input(state, "/init agents")
    assert (tmp_path / "AGENTS.md").read_text(encoding="utf-8") == DRAFT


def test_an_earlier_turns_draft_is_never_written(tmp_path, menu):
    m = menu("write")
    state = _state(tmp_path, _Client("I could not finish."))
    state.messages.append({"role": "assistant", "content": _reply("# an old draft\n")})
    session_life.handle_input(state, "/init agents")
    assert not (tmp_path / "AGENTS.md").exists() and m.asked == []
