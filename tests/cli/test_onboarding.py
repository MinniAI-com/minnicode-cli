"""OpenRouter key onboarding: every user needs their own key. The paste /
validate / save loop runs through injected drivers; __main__'s gate is tested in
test_require_key.py."""

import io
import json

import httpx
import pytest
from rich.console import Console

from minni_code.cli import onboarding, settings
from minni_code.llm.plan import NVIDIA_CHAIN
from tests import fake_keys as fk
from tests.cases import each_case


def scripted(answers):
    """A chooser/texter that returns the scripted answers in order, same
    shape as tests/cli/test_settings.py's helper."""
    queue = list(answers)

    def driver(title, text, *rest):
        return queue.pop(0) if queue else None

    return driver


@pytest.fixture
def console():
    return Console(file=io.StringIO(), force_terminal=False, width=100)


@pytest.fixture
def user_cfg(tmp_path, monkeypatch):
    path = tmp_path / "config.json"
    monkeypatch.setattr(settings, "USER_CONFIG_PATH", path)
    return path


def _ok(key):
    return None


def _bad(key):
    raise onboarding.KeyValidationError("OpenRouter rejected that key (401 Unauthorized).")


def saved(path):
    return json.loads(path.read_text()) if path.exists() else {}


def test_there_is_no_skip_option(console, user_cfg):
    seen = []

    def choose(title, text, rows, default):
        seen.extend(value for value, _ in rows)
        return onboarding._QUIT

    assert onboarding.ask_for_openrouter_key(console, choose, scripted([]), _ok) is None
    assert seen == [onboarding._PASTE, onboarding._QUIT]
    assert not user_cfg.exists()


def test_valid_key_is_saved_and_returned(console, user_cfg):
    choose = scripted([onboarding._PASTE])
    key = onboarding.ask_for_openrouter_key(
        console, choose, scripted([f"  {fk.openrouter('900d')}  "]), _ok
    )
    assert key == fk.openrouter("900d")
    # provider is never read from the user config, so it is not saved with the key
    assert saved(user_cfg) == {"openrouter_api_key": fk.openrouter("900d")}


def test_a_bad_key_asks_again_and_a_good_one_then_saves(console, user_cfg):
    keys = iter([fk.openrouter("bad0"), fk.openrouter("900d")])

    def validate(key):
        if key == fk.openrouter("bad0"):
            _bad(key)

    choose = scripted([onboarding._PASTE, onboarding._PASTE])
    key = onboarding.ask_for_openrouter_key(console, choose, lambda *a: next(keys), validate)
    assert key == fk.openrouter("900d")
    assert saved(user_cfg)["openrouter_api_key"] == fk.openrouter("900d")


def test_gives_up_after_max_attempts_and_saves_nothing(console, user_cfg):
    choose = scripted([onboarding._PASTE] * onboarding.MAX_ATTEMPTS)
    ask = scripted([fk.openrouter("bad0")] * onboarding.MAX_ATTEMPTS)
    assert onboarding.ask_for_openrouter_key(console, choose, ask, _bad) is None
    assert not user_cfg.exists()
    assert "openrouter.ai/settings/keys" in console.file.getvalue()


def test_an_empty_paste_is_not_saved(console, user_cfg):
    choose = scripted([onboarding._PASTE, onboarding._QUIT])
    assert onboarding.ask_for_openrouter_key(console, choose, scripted([""]), _ok) is None
    assert not user_cfg.exists()


def test_validate_openrouter_key_rejects_401(monkeypatch):
    def fake_get(url, headers=None, timeout=None):
        return httpx.Response(401, request=httpx.Request("GET", url))

    monkeypatch.setattr(httpx, "get", fake_get)
    with pytest.raises(onboarding.KeyValidationError):
        onboarding.validate_openrouter_key("bad-key")


def test_validate_openrouter_key_accepts_200(monkeypatch):
    def fake_get(url, headers=None, timeout=None):
        return httpx.Response(200, request=httpx.Request("GET", url), json={"data": {}})

    monkeypatch.setattr(httpx, "get", fake_get)
    onboarding.validate_openrouter_key(fk.openrouter())  # does not raise


def test_validate_openrouter_key_wraps_connection_errors(monkeypatch):
    def fake_get(url, headers=None, timeout=None):
        raise httpx.ConnectError("no route", request=httpx.Request("GET", url))

    monkeypatch.setattr(httpx, "get", fake_get)
    with pytest.raises(onboarding.KeyValidationError):
        onboarding.validate_openrouter_key("some-key")


# ---- NVIDIA first


class _Nvidia:
    """NVIDIA's answers to the key check, in order: a status, or an error to raise. The last one
    repeats. Keeps the models asked and the seconds each was given."""

    def __init__(self, monkeypatch, *answers):
        self.answers, self.models, self.waits = list(answers), [], []
        monkeypatch.setattr(httpx, "post", self.post)

    def post(self, url, headers=None, json=None, timeout=None):
        assert json["max_tokens"] == 1  # one token, on a key with no daily cap
        self.models.append(json["model"])
        self.waits.append(timeout)
        answer = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        request = httpx.Request("POST", url)
        if isinstance(answer, int):
            return httpx.Response(answer, request=request)
        raise answer("no reply", request=request)


def test_validate_nvidia_key_rejects_a_refused_key_and_a_wrong_shape(monkeypatch):
    asked = _Nvidia(monkeypatch, 401)
    with pytest.raises(onboarding.KeyValidationError):
        onboarding.validate_nvidia_key(fk.nvidia("bad0"))
    with pytest.raises(onboarding.KeyValidationError):
        onboarding.validate_nvidia_key("sk-or-not-nvidia")
    assert len(asked.models) == 1


def test_validate_nvidia_key_accepts_a_busy_model(monkeypatch):
    for status in (200, 404, 410, 429, 503):  # 404: the model asked is down, not the key
        _Nvidia(monkeypatch, status)
        onboarding.validate_nvidia_key(fk.nvidia("900d"))  # does not raise


def _case_a_model_that_is_down_asks_the_next(down, monkeypatch):
    asked = _Nvidia(monkeypatch, down, 200)
    onboarding.validate_nvidia_key(fk.nvidia("900d"))
    assert asked.models == NVIDIA_CHAIN[:2]

    asked = _Nvidia(monkeypatch, down, 403)  # the next model is where a bad key shows
    with pytest.raises(onboarding.KeyValidationError, match="rejected that key"):
        onboarding.validate_nvidia_key(fk.nvidia("bad0"))
    assert asked.models == NVIDIA_CHAIN[:2]


def test_a_nvidia_model_that_is_down_or_slow_never_decides_about_the_key(monkeypatch):
    each_case(
        _case_a_model_that_is_down_asks_the_next,
        "down",
        [404, 410, 500, 503, httpx.ReadTimeout],
        monkeypatch=monkeypatch,
    )


def test_the_nvidia_check_waits_no_longer_for_every_model_than_it_did_for_one(monkeypatch):
    now = [0.0]
    monkeypatch.setattr(onboarding.time, "monotonic", lambda: now[0])
    asked = _Nvidia(monkeypatch, httpx.ReadTimeout)
    post = asked.post

    def silent(url, timeout=None, **kwargs):
        now[0] += timeout
        return post(url, timeout=timeout, **kwargs)

    monkeypatch.setattr(httpx, "post", silent)
    with pytest.raises(onboarding.KeyValidationError, match="Could not reach NVIDIA: no reply"):
        onboarding.validate_nvidia_key(fk.nvidia("900d"))
    assert asked.models == NVIDIA_CHAIN
    assert sum(asked.waits) == pytest.approx(onboarding.NVIDIA_VALIDATE_TIMEOUT)


def test_with_no_connection_the_nvidia_check_says_so_at_once(monkeypatch):
    asked = _Nvidia(monkeypatch, httpx.ConnectError)
    with pytest.raises(onboarding.KeyValidationError, match="Could not reach NVIDIA: no reply"):
        onboarding.validate_nvidia_key(fk.nvidia("900d"))
    assert len(asked.models) == 1


def test_first_launch_offers_nvidia_first_and_openrouter_as_optional(console, user_cfg):
    choose = scripted([onboarding._NVIDIA, onboarding._SKIP])
    keys = onboarding.ask_for_keys(
        console, choose, scripted([fk.nvidia("900d")]), {"nvidia": _ok, "openrouter": _ok}
    )
    assert keys == {"nvidia": fk.nvidia("900d")}
    assert saved(user_cfg) == {"nvidia_api_key": fk.nvidia("900d")}


def test_openrouter_first_then_nvidia_when_offered(console, user_cfg):
    choose = scripted([onboarding._OPENROUTER, onboarding._PASTE])
    keys = onboarding.ask_for_keys(
        console,
        choose,
        scripted([fk.openrouter("900d"), fk.nvidia("900d")]),
        {"nvidia": _ok, "openrouter": _ok},
    )
    assert keys == {"openrouter": fk.openrouter("900d"), "nvidia": fk.nvidia("900d")}


def test_a_refused_key_is_asked_again_without_the_menu(console, user_cfg):
    tries = iter([_bad, _ok])
    choose = scripted([onboarding._NVIDIA, onboarding._SKIP])
    keys = onboarding.ask_for_keys(
        console,
        choose,
        scripted([fk.nvidia("0bad"), fk.nvidia("900d")]),
        {"nvidia": lambda key: next(tries)(key), "openrouter": _ok},
    )
    assert keys == {"nvidia": fk.nvidia("900d")}
    assert "paste it again" in console.file.getvalue()


def test_the_steps_show_with_the_paste_prompt_not_before(console, user_cfg):
    asked = []

    def ask_text(title, text, default=""):
        asked.append((title, text))
        return fk.nvidia("900d")

    onboarding.ask_for_keys(
        console, scripted([onboarding._NVIDIA, onboarding._SKIP]), ask_text, {"nvidia": _ok}
    )
    steps = (
        onboarding.NVIDIA_STEPS + "\nEnter on its own goes back."
    )  # the terminal says the way out
    assert asked == [("Paste your NVIDIA key", steps)]
    assert "nvapi-" not in onboarding.INTRO and "sk-or-" not in onboarding.INTRO


def test_quitting_first_launch_saves_nothing(console, user_cfg):
    assert onboarding.ask_for_keys(console, scripted([onboarding._QUIT]), scripted([])) == {}
    assert saved(user_cfg) == {}


def test_the_nvidia_offer_is_made_once_whatever_the_answer(console, user_cfg):
    assert onboarding.offer_nvidia_once(console, scripted([onboarding._SKIP]), scripted([])) is None
    assert saved(user_cfg) == {"nvidia_offer_done": True}


def test_the_exact_key_pages_are_linked_and_opened_once(console, user_cfg):
    assert onboarding.NVIDIA_KEYS_PAGE == "https://build.nvidia.com/settings/api-keys"
    assert onboarding.KEYS_PAGE == "https://openrouter.ai/settings/keys"
    assert onboarding.NVIDIA_KEYS_PAGE in onboarding.NVIDIA_STEPS
    assert onboarding.KEYS_PAGE in onboarding.OPENROUTER_STEPS
    opened = []
    key = onboarding._paste_and_save(
        console,
        onboarding._NVIDIA,
        scripted([fk.nvidia("900d")]),
        _ok,
        lambda u: opened.append(u) or True,
    )
    assert key == fk.nvidia("900d")
    assert opened == ["https://build.nvidia.com/settings/api-keys"]
    assert "settings/api-keys" in console.file.getvalue()


def test_injected_drivers_never_open_a_browser(console):
    _, _, opener = onboarding._drivers(console, scripted([]), scripted([]))
    assert opener is None


def test_a_pasted_key_is_hidden_and_only_its_end_is_shown(console, user_cfg, monkeypatch):
    # The key stood in plain text on screen and in the scrollback.
    asked = []

    def texter(title, text, default="", secret=False):
        asked.append(secret)
        return fk.openrouter("1234")

    choose = scripted([onboarding._PASTE])
    assert onboarding.ask_for_openrouter_key(console, choose, texter, _ok) == fk.openrouter("1234")
    out = console.file.getvalue()
    assert asked == [True]
    assert "ending 1234" in out and fk.openrouter("1234")[:-4] not in out
    assert "It stays hidden" in onboarding.OPENROUTER_STEPS


def test_the_plain_prompt_hides_a_secret(monkeypatch):
    seen = {}
    monkeypatch.setattr(settings, "active_reader", lambda: None)
    con = Console(file=io.StringIO(), force_terminal=False)
    monkeypatch.setattr(
        con, "input", lambda prompt, password=False: seen.update(pw=password) or "k"
    )
    assert settings.plain_text(con)("Paste", "", "", secret=True) == "k"
    assert seen == {"pw": True}
    assert settings.takes_secret(settings.plain_text(con)) and settings.takes_secret(
        settings.dialog_text
    )
    assert not settings.takes_secret(scripted([]))
