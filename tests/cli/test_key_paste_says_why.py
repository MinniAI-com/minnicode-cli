"""A key that is not saved says why where the person is looking. The reason was printed under the
full-screen box, which came straight back, so nothing seemed to happen. And what NVIDIA's page
copies is a whole sample with the key in it, which was refused for not starting with nvapi-."""

import io

import pytest
from rich.console import Console

from minni_code.cli import onboarding, settings
from minni_code.core import eventlog
from tests.cases import each_case

KEY = "nvapi-" + "Ab3_-x9Z" * 8  # the real shape: nvapi- and 64 more
SAMPLE = f"""import requests
invoke_url = "https://integrate.api.nvidia.com/v1/chat/completions"
headers = {{
    "Authorization": "Bearer {KEY}",
    "Accept": "text/event-stream",
}}
"""


@pytest.fixture(autouse=True)
def user_cfg(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "USER_CONFIG_PATH", tmp_path / "config.json")


@pytest.fixture
def logged(monkeypatch):
    seen = []
    monkeypatch.setattr(eventlog, "record", lambda kind, message="", **k: seen.append(message))
    return seen


class Boxes:
    """The full-screen drivers: what each box showed, and what the person did."""

    def __init__(self, *pastes, quit_after=99):
        self.pastes, self.shown, self.quit_after = list(pastes), [], quit_after

    def choose(self, title, text, options, default=None):
        self.shown.append(text)
        return None if len(self.shown) > self.quit_after * 2 else options[0][0]

    def ask(self, title, text, default="", secret=False):
        assert secret
        self.shown.append(text)
        return self.pastes.pop(0) if self.pastes else None


def add(boxes, validate=lambda key: None):
    console = Console(file=io.StringIO(), force_terminal=False, width=200)
    return onboarding.ask_for_nvidia_key(console, boxes.choose, boxes.ask, validate)


def refuse(key):
    raise onboarding.KeyValidationError("NVIDIA rejected that key (HTTP 403).")


def test_a_refused_key_says_why_in_the_next_box(logged):
    boxes = Boxes(KEY, KEY)
    assert add(boxes, refuse) is None
    assert "rejected" not in boxes.shown[0] and "rejected" not in boxes.shown[1]
    for text in boxes.shown[2:4]:  # the list and the paste box that come back
        assert text.startswith("Not saved: NVIDIA rejected that key (HTTP 403).")
    assert KEY not in "".join(boxes.shown) and KEY not in "".join(logged)
    assert logged and "rejected" in logged[0]


def test_text_without_a_key_says_so_in_the_box(logged):
    boxes = Boxes("Bearer $NVIDIA_API_KEY", None)
    add(boxes, onboarding.validate_nvidia_key)
    assert "nvapi-" in boxes.shown[2] and boxes.shown[2].startswith("Not saved: ")


def _case_test_the_key_is_found_in_what_was_pasted(pasted, logged):
    asked = []
    assert add(Boxes(pasted), asked.append) == KEY
    assert asked == [KEY]
    assert onboarding._saved_key("nvidia_api_key") == KEY


def test_the_key_is_found_in_what_was_pasted(logged):
    each_case(
        _case_test_the_key_is_found_in_what_was_pasted,
        "pasted",
        [
            KEY,
            f"  {KEY}\n",
            f"Bearer {KEY}",
            f'"{KEY}"',
            f'"Bearer {KEY}",',
            f"export NVIDIA_API_KEY={KEY}",
            f"NVIDIA_API_KEY='{KEY}'",
            SAMPLE,
            f"{KEY} {KEY}",
        ],
        logged=logged,
        autouse=("user_cfg",),
    )


def test_two_different_keys_are_not_guessed_between(logged):
    boxes = Boxes(f"{KEY} {KEY[:-1]}Q", None)
    assert add(boxes, onboarding.validate_nvidia_key) is None
    assert "two" in boxes.shown[2] or "more than one" in boxes.shown[2]


def test_openrouter_keys_too(logged):
    key = "sk-or-v1-" + "a1b2" * 16
    console = Console(file=io.StringIO(), force_terminal=False, width=200)
    boxes = Boxes(f"Authorization: Bearer {key}")
    assert (
        onboarding.ask_for_openrouter_key(console, boxes.choose, boxes.ask, lambda k: None) == key
    )


def test_going_back_says_nothing(logged):
    boxes = Boxes(None, None, None)
    assert add(boxes) is None
    assert not any("Not saved" in t for t in boxes.shown) and logged == []


def test_the_first_run_paste_shows_it_too(logged):
    """key_status, the terminal's Add or change a key: the paste box alone comes back."""
    console = Console(file=io.StringIO(), force_terminal=False, width=200)
    boxes = Boxes(KEY, None)
    onboarding.key_status(console, onboarding._NVIDIA, boxes.choose, boxes.ask, refuse)
    assert boxes.shown[1].startswith("Not saved: NVIDIA rejected that key")


def test_esc_at_the_hidden_paste_goes_back(monkeypatch):
    # Before the session's line editor runs, the hidden answer is read key by key, so Esc came
    # in as text and was checked as a key.
    console = Console(file=io.StringIO(), force_terminal=False, width=200)
    monkeypatch.setattr(settings, "_ask_secret", lambda console, prompt: "\x1b")
    assert settings.plain_text(console)("Paste your NVIDIA key", "", secret=True) is None


def test_a_one_character_paste_is_one_character():
    from minni_code.core import keys

    assert "this is 1 character long" in keys.format_problem("nvidia_api_key", "x")
    assert "this is 2 characters long" in keys.format_problem("nvidia_api_key", "xy")


def test_the_terminals_line_prompt_says_the_refusal_once(monkeypatch, logged):
    # The reason was printed, then the paste prompt right under it opened with "Not saved: "
    # and the same words. A box (full-screen or the app's) still opens with it.
    console = Console(file=io.StringIO(), force_terminal=False, width=200)
    pastes = iter([KEY, ""])
    monkeypatch.setattr(settings, "_ask_secret", lambda console, prompt: next(pastes))
    boxes = Boxes()
    onboarding.key_status(
        console, onboarding._NVIDIA, boxes.choose, settings.plain_text(console), refuse
    )
    assert console.file.getvalue().count("NVIDIA rejected that key") == 1
