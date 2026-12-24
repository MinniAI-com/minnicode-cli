"""A wrong entry at a plain menu asks again (anything but a number at the first model card quit
MinniCode with "No model picked yet. Run minnicode again")."""

from rich.console import Console

from minni_code.cli import settings

OPTIONS = [("nvidia", "NVIDIA key"), ("openrouter", "OpenRouter key"), ("claude", "Claude")]


def _menu(monkeypatch, answers, options=OPTIONS, default="nvidia"):
    typed = iter(answers)
    asked = []

    def ask(console, prompt):
        asked.append(prompt)
        return next(typed)

    monkeypatch.setattr(settings, "_ask", ask)
    console = Console(record=True, width=120)
    picked = settings.plain_choose(console)("Pick the model", "", options, default)
    return picked, asked, console.export_text()


def test_a_wrong_entry_asks_again_and_the_next_one_counts(monkeypatch):
    picked, asked, shown = _menu(monkeypatch, ["abc", "3"])
    assert picked == "claude" and len(asked) == 2
    assert "is not a number between 1 and 3. Type a number, or q goes back." in shown


def test_a_message_typed_at_setup_says_setup_comes_first_and_was_not_sent(monkeypatch):
    # A message at "What should MinniCode start on?" gave the same
    # "not a number" line each time, with no hint that it was setup.
    picked, asked, shown = _menu(monkeypatch, ["Build me a calculator", "3"])
    shown = " ".join(shown.split())  # the line wraps at the console's width
    assert picked == "claude" and len(asked) == 2
    assert "Setup comes first: that looks like a message, and it was not sent." in shown
    assert "number from 1 to 3 and press Enter" in shown
    assert "(Enter alone picks 1), or q goes back." in shown
    assert "is not a number" not in shown and "Build me" not in shown
    assert "Error" not in shown


def test_a_setup_message_is_the_users_slip_not_a_problem():
    from minni_code.support import diagnose

    message = f"{settings.SETUP_FIRST} that looks like a message, and it was not sent."
    assert diagnose.problem_message({"kind": "error", "message": message}) is None


def test_a_long_wrong_entry_is_cut_short_in_the_message(monkeypatch):
    text = "x" * 200
    _, _, shown = _menu(monkeypatch, [text, "1"])
    assert "x" * 37 + "..." in shown and "x" * 41 not in shown


def test_q_still_leaves_at_once(monkeypatch):
    picked, asked, _ = _menu(monkeypatch, ["oops", "q"])
    assert picked is None and len(asked) == 2


def test_enter_still_takes_the_default(monkeypatch):
    picked, _, _ = _menu(monkeypatch, ["nope", ""])
    assert picked == "nvidia"


def test_it_gives_up_after_max_wrong_tries(monkeypatch):
    picked, asked, _ = _menu(monkeypatch, ["no"] * settings.MAX_WRONG)
    assert picked is None and len(asked) == settings.MAX_WRONG


def test_the_first_menu_says_q_quits_in_its_message(monkeypatch):
    options = [*OPTIONS, (None, "Quit")]
    _, _, shown = _menu(monkeypatch, ["9", "q"], options)
    assert "Type a number, or q quits." in shown
