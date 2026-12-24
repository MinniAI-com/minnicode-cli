"""A long file can be read whole from the approval box before the answer."""

import io

import pytest
from rich.console import Console

from minni_code.cli.input import set_active_reader
from minni_code.safety import AutoApprove, confirm_action

LINES = [f"line {i}" for i in range(1, 121)]
ARGS = {"path": "a.txt", "content": "\n".join(LINES)}


class _Menu:
    def __init__(self, *picks):
        self.picks, self.offered = list(picks), []

    def can_choose(self):
        return True

    def choose(self, options, default=None, letters=None, header="", guard=False):
        self.offered.append([v for v, _ in options])
        assert "line 120" not in header and "more lines" in header
        return self.picks.pop(0)


@pytest.fixture(autouse=True)
def _clean():
    yield
    set_active_reader(None)


def _console(answers=()):
    out, left = io.StringIO(), list(answers)
    console = Console(file=out, width=100, height=40, force_terminal=False)
    console.input = lambda *a, **k: left.pop(0)
    return console, out


def test_the_menu_shows_it_all_and_asks_again(tmp_path):
    menu = _Menu("show_all", "no")
    set_active_reader(menu)
    console, out = _console()
    assert confirm_action(console, "write_file", ARGS, "", AutoApprove(root=str(tmp_path))) is False
    assert "show_all" in menu.offered[0] and len(menu.offered) == 2
    assert all(line in out.getvalue() for line in LINES)


def test_v_shows_it_all_at_the_typed_prompt(tmp_path):
    set_active_reader(None)
    console, out = _console(["v", "n"])
    assert confirm_action(console, "write_file", ARGS, "", AutoApprove(root=str(tmp_path))) is False
    said = out.getvalue()
    assert "Type v to see it all." in said and "line 120" in said


def test_a_short_file_gets_no_such_choice(tmp_path):
    class Short(_Menu):
        def choose(self, options, *a, **k):
            self.offered.append([v for v, _ in options])
            return "no"

    menu = Short()
    set_active_reader(menu)
    console, _ = _console()
    args = {"path": "a.txt", "content": "one\n"}
    assert confirm_action(console, "write_file", args, "", AutoApprove(root=str(tmp_path))) is False
    assert menu.offered == [["yes", "all_edits", "no", "stop"]]
