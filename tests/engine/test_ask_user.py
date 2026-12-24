"""ask_user: one multiple-choice question to the person instead of a guess
(src/minni_code/engine/ask_user.py). Esc stops the turn, as at an approval; a -p run answers
"nobody to ask" at once. A question is never an approval, so no
approval mode answers it."""

import io
import json
from types import SimpleNamespace

import pytest
from rich.console import Console

from minni_code import safety
from minni_code.cli import input as input_mod
from minni_code.core.config import Config
from minni_code.engine import agent, ask_user
from minni_code.safety import AutoApprove
from minni_code.safety import child_rules as rules
from minni_code.tools import EXECUTORS
from minni_code.tools import shell as shell_tool
from minni_code.tools.schemas import DANGER_CLASS, TOOL_SCHEMAS
from tests.cases import each_case

Q = {"question": "Which config format?", "options": ["TOML", "JSON"], "recommended": 1}


class _Menu:
    """The terminal's reader: records what it was asked and answers `pick`."""

    remote = False

    def __init__(self, pick):
        self.pick, self.asked = pick, []

    def can_choose(self):
        return True

    def choose(self, options, default=None, letters=None, header=None, guard=False):
        self.asked.append({"options": options, "default": default, "header": header, "g": guard})
        if isinstance(self.pick, BaseException):
            raise self.pick
        return self.pick


class _App:
    """An app's reader (frontend.EventReader): its drivers send input_request cards."""

    remote = True

    def __init__(self, pick, words=None):
        self.pick, self.words, self.cards = pick, words, []

    def drivers(self):
        def choose(title, intro, rows, current, **kw):
            self.cards.append(("choice", title, intro, rows, current))
            return self.pick

        def ask_text(title, text, default="", secret=False):
            self.cards.append(("text", title, text))
            return self.words

        return choose, ask_text


@pytest.fixture
def reader(monkeypatch):
    def use(r):
        monkeypatch.setattr(input_mod, "active_reader", lambda: r)
        return r

    return use


def _console():
    return Console(file=io.StringIO(), force_terminal=False, width=200)


def _run(args=Q, auto=None):
    auto = auto or AutoApprove()
    cfg = Config(provider="fake", model=None, root=".")
    return agent._execute_tool(_console(), cfg, auto, "ask_user", args), auto


def test_the_tool_is_offered_as_a_question_never_an_approval():
    names = [t["function"]["name"] for t in TOOL_SCHEMAS]
    assert "ask_user" in names and "ask_user" in EXECUTORS
    assert DANGER_CLASS["ask_user"] == "safe"  # no approval is asked on top of the question
    assert "ask_user" not in rules.REFUSED_TOOLS  # a fleet child asks its developer


def test_bad_questions_are_refused_with_what_to_fix():
    cases = [
        ({"question": "", "options": ["a", "b"]}, "Give the question"),
        ({"question": "x" * 301, "options": ["a", "b"]}, "over 300"),
        ({"question": "q", "options": "a, b"}, "options is a list"),
        ({"question": "q", "options": ["a"]}, "2 to 4"),
        ({"question": "q", "options": ["a", "b", "c", "d", "e"]}, "2 to 4"),
        ({"question": "q", "options": ["a", " "]}, "empty"),
        ({"question": "q", "options": ["a", "b" * 81]}, "over 80"),
        ({"question": "q", "options": ["Same", "same"]}, "the same"),
        ({"question": "q", "options": ["a", "b"], "recommended": 3}, "recommended"),
        ({"question": "q", "options": ["a", "b"], "recommended": True}, "recommended"),
        ({"question": "q", "options": ["a", "b"], "recommended": "c"}, "recommended"),
    ]

    def case(args, words):
        problem = ask_user.check(args)[0]
        assert problem and words in problem, (args, problem)

    each_case(case, "args, words", cases)


def test_recommended_may_be_its_number_as_text_or_the_options_words():
    # A live Haiku run sent the option's words first and was refused.
    for given in (2, "2", "JSON", "json"):
        assert ask_user.check({**Q, "recommended": given})[2] == 1, given
    assert ask_user.check({**Q, "recommended": None})[2] is None


def test_the_terminal_asks_in_the_guarded_menu_and_returns_the_choice(reader):
    menu = reader(_Menu("1"))
    result, _ = _run({**Q, "recommended": 2})
    assert result == 'The person chose: "JSON"'
    asked = menu.asked[0]
    assert asked["g"] is True  # typing never answers it, as at an approval
    assert "Which config format?" in asked["header"]
    assert "[bold]" not in asked["header"] and asked["header"].endswith("\n")  # drawn, own line
    assert asked["options"] == [
        ("0", "TOML"),
        ("1", "JSON (recommended)"),
        (ask_user.OTHER, ask_user.OTHER_LABEL),
    ]
    assert asked["default"] == "1"  # Enter takes the recommended one


def test_esc_stops_the_turn_as_at_an_approval(reader):
    def case(pick):
        reader(_Menu(pick))
        with pytest.raises(safety.SessionQuit):
            _run()

    each_case(case, "pick", [None, KeyboardInterrupt(), EOFError()])


def test_other_takes_the_persons_own_words(reader, monkeypatch):
    reader(_Menu(ask_user.OTHER))
    monkeypatch.setattr(ask_user, "_ask_other_terminal", lambda console: "YAML, please")
    result, _ = _run()
    assert result == 'The person answered in their own words: "YAML, please"'
    # An empty Other is no answer: Esc's rule, the turn stops.
    monkeypatch.setattr(ask_user, "_ask_other_terminal", lambda console: "  ")
    with pytest.raises(safety.SessionQuit):
        _run()


def test_a_one_shot_run_has_nobody_to_ask(reader, monkeypatch):
    menu = reader(_Menu("0"))
    monkeypatch.setattr(shell_tool, "ONE_SHOT", True)
    result, _ = _run()
    assert result == ask_user.NOBODY and menu.asked == []


def test_at_most_two_questions_a_turn_and_a_new_turn_asks_again(reader):
    menu = reader(_Menu("0"))
    auto = AutoApprove()
    for _ in range(2):
        assert _run(auto=auto)[0].startswith("The person chose")
    third, _ = _run(auto=auto)
    assert "already asked 2 questions" in third and len(menu.asked) == 2


def test_no_approval_mode_answers_a_question(reader):
    menu = reader(_Menu("0"))
    auto = AutoApprove(files=True, shell=True, full_auto=True, auto_mode=True)
    result, _ = _run(auto=auto)
    assert result.startswith("The person chose") and len(menu.asked) == 1


def test_a_fleet_child_with_no_answer_decides_instead_of_stopping(reader, monkeypatch):
    reader(_App(None))
    monkeypatch.setattr(rules, "is_child", lambda: True)
    result, _ = _run()
    assert result == ask_user.NO_ANSWER


def test_an_app_gets_a_choice_card_and_other_as_a_text_card(reader):
    app = reader(_App("0"))
    result, _ = _run()
    assert result == 'The person chose: "TOML"'
    kind, title, intro, rows, current = app.cards[0]
    assert (kind, title, intro, current) == ("choice", ask_user.TITLE, "Which config format?", "0")
    assert rows[0] == ("0", "TOML (recommended)")

    app = reader(_App(ask_user.OTHER, "INI"))
    result, _ = _run()
    assert result.endswith('"INI"') and [c[0] for c in app.cards] == ["choice", "text"]


def test_hidden_characters_never_reach_the_person():
    _, options, _, _ = ask_user.check({"question": "q", "options": ["a‮b", "c"]})
    assert options[0] == "ab"


def test_a_turn_resets_the_count(tmp_path, reader):
    menu = reader(_Menu("0"))
    call = {"question": "Which?", "options": ["A", "B"]}

    class _Client:
        def __init__(self):
            self.n = 0

        def turn_stream(self, messages, tools=None, **kw):
            self.n += 1
            if self.n % 4 in (1, 2, 3):  # three questions, then a reply
                msg = {
                    "role": "assistant",
                    "content": None,
                    "tool_calls": [
                        {
                            "id": f"c{self.n}",
                            "type": "function",
                            "function": {"name": "ask_user", "arguments": json.dumps(call)},
                        }
                    ],
                }
                yield ("done", {"message": msg, "finish_reason": "tool_calls", "usage": None})
            else:
                msg = {"role": "assistant", "content": "ok", "tool_calls": None}
                yield ("done", {"message": msg, "finish_reason": "stop", "usage": None})

    client, auto = _Client(), AutoApprove()
    cfg = Config(provider="fake", model=None, root=str(tmp_path))
    messages = [{"role": "system", "content": "s"}]
    for turn in (1, 2):
        agent.run_turn(_console(), cfg, client, auto, messages, {}, f"turn {turn}")
        assert len(menu.asked) == 2 * turn  # the third question each turn is told to decide
    told = [m["content"] for m in messages if m["role"] == "tool"]
    assert sum("already asked 2" in t for t in told) == 2


def test_the_tool_description_says_when_not_to_ask():
    fn = next(t["function"] for t in TOOL_SCHEMAS if t["function"]["name"] == "ask_user")
    assert "Never for what you can read" in fn["description"]
    assert fn["parameters"]["required"] == ["question", "options"]
    assert SimpleNamespace(**fn).name == "ask_user"
