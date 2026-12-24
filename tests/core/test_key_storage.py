"""How model keys are kept and checked: on a Mac in the Keychain so that macOS asks before any
program reads them; never in a plain file when the store fails (refuse and say why); and only a
key of the provider's exact shape is saved or sent."""

import io

import pytest
from rich.console import Console

from minni_code.cli import onboarding, settings
from minni_code.core import keys
from minni_code.mcp import tokens
from tests import fake_keys as fk
from tests.cases import each_case


class Keychain:
    """Stands in for tokens._Keychain: what was saved how, and every read that would ask."""

    where = "the macOS Keychain"

    def __init__(self, fail=False, deny=False):
        self.items, self.asked, self.fail, self.deny = {}, 0, fail, deny

    def put_asking(self, key, value):
        if self.fail:
            raise tokens.StoreError("security exited 45")
        self.items[key] = value

    def exists(self, key):
        return key in self.items

    def get_asking(self, key):
        self.asked += 1
        if self.deny:
            raise tokens.StoreError("macOS did not allow reading it")
        return self.items.get(key)

    def put(self, key, value):
        raise AssertionError("a model key is never saved without asking on read")

    def get(self, key):
        raise AssertionError("a model key is never read without macOS asking")

    def delete(self, key):
        raise AssertionError("deleting reads the item first, which would ask")

    def _delete_one(self, key):
        self.items.pop(key, None)


@pytest.fixture
def chain(monkeypatch, tmp_path):
    store = Keychain()
    monkeypatch.setattr(keys, "_system", lambda: store)
    monkeypatch.setattr(settings, "USER_CONFIG_PATH", tmp_path / "config.json")
    return store


def test_a_key_is_saved_to_ask_on_read_and_read_once_a_run(chain):
    key = fk.nvidia("1234")
    assert keys.put("nvidia_api_key", key) == "the macOS Keychain"
    assert chain.items == {"provider-key/nvidia_api_key": key}
    keys._READ.clear()  # a new run
    assert keys.get("nvidia_api_key") == key and keys.get("nvidia_api_key") == key
    assert chain.asked == 1


def test_seeing_whether_a_key_is_saved_never_asks(chain):
    chain.items["provider-key/nvidia_api_key"] = fk.nvidia()
    assert keys.saved("nvidia_api_key") and not keys.saved("openrouter_api_key")
    assert chain.asked == 0


def test_a_denied_read_is_said_once_and_the_key_stays(chain, capsys):
    chain.items["provider-key/nvidia_api_key"] = fk.nvidia()
    chain.deny = True
    assert keys.get("nvidia_api_key") == "" and keys.get("nvidia_api_key") == ""
    err = capsys.readouterr().err
    assert err.count("could not read your saved NVIDIA key") == 1 and "still saved" in err
    assert "provider-key/nvidia_api_key" in chain.items


def test_a_store_that_fails_refuses_and_writes_no_file(chain, tmp_path):
    chain.fail = True
    with pytest.raises(keys.KeyStoreError, match="did not save it"):
        keys.put("nvidia_api_key", fk.nvidia())
    assert not (tmp_path / "config.json").exists()


def test_the_paste_says_so_in_the_box(chain, tmp_path):
    chain.fail = True
    shown = []

    def choose(title, text, options, default=None):
        shown.append(text)
        return options[0][0] if len(shown) < 3 else None

    def ask(title, text, default="", secret=False):
        shown.append(text)
        return fk.nvidia()

    console = Console(file=io.StringIO(), force_terminal=False, width=200)
    assert onboarding.ask_for_nvidia_key(console, choose, ask, lambda k: None) is None
    assert shown[2].startswith("Not saved: the macOS Keychain did not save it")
    assert not (tmp_path / "config.json").exists()


def _case_test_only_the_exact_format_is_a_key(name, key, ok):
    problem = keys.format_problem(name, key)
    assert (problem is None) is ok
    if problem:
        assert key not in problem and "Nothing was sent" in problem


def test_only_the_exact_format_is_a_key():
    each_case(
        _case_test_only_the_exact_format_is_a_key,
        "name,key,ok",
        [
            ("nvidia_api_key", fk.nvidia(), True),
            ("nvidia_api_key", "nvapi-" + "a" * 63, False),
            ("nvidia_api_key", "nvapi-" + "a" * 65, False),
            ("nvidia_api_key", "nvapi-" + "a" * 63 + "!", False),
            ("nvidia_api_key", fk.openrouter(), False),
            ("openrouter_api_key", fk.openrouter(), True),
            ("openrouter_api_key", "sk-or-v1-" + "A" * 64, False),
            ("openrouter_api_key", "sk-or-" + "a" * 64, False),
            ("openrouter_api_key", fk.nvidia(), False),
        ],
    )


def test_a_key_of_the_wrong_shape_is_never_sent(monkeypatch):
    import httpx

    monkeypatch.setattr(httpx, "post", lambda *a, **k: pytest.fail("sent"))
    monkeypatch.setattr(httpx, "get", lambda *a, **k: pytest.fail("sent"))
    for check, key in (
        (onboarding.validate_nvidia_key, "nvapi-short"),
        (onboarding.validate_openrouter_key, "sk-or-v1-short"),
    ):
        with pytest.raises(onboarding.KeyValidationError, match="Nothing was sent"):
            check(key)


def test_the_real_keychain_item_trusts_no_app(monkeypatch):
    """The command MinniCode gives `security`: -T "" leaves the item's list of trusted
    applications empty, so macOS asks before any read."""
    sent = []

    def run(argv, stdin="", timeout=20):
        sent.append(stdin)
        if "find-generic-password" in argv:
            return (0, "")
        return (0, "")

    monkeypatch.setattr(tokens, "_run", run)
    tokens._Keychain().put_asking("provider-key/nvidia_api_key", fk.nvidia())
    added = [s for s in sent if s.startswith("add-generic-password")]
    assert len(added) == 1 and ' -T "" ' in added[0]
    assert fk.nvidia() not in added[0]  # the value goes in hex


def test_replacing_or_removing_a_key_never_reads_it(chain):
    keys.put("nvidia_api_key", fk.nvidia("0001"))
    keys.put("nvidia_api_key", fk.nvidia("0002"))
    keys.delete("nvidia_api_key")
    assert chain.asked == 0 and chain.items == {}


def test_the_terminal_is_told_macos_is_asking_before_the_read(chain, capsys, monkeypatch):
    """The screen used to sit blank while the Keychain window waited."""
    chain.items["provider-key/nvidia_api_key"] = fk.nvidia()
    monkeypatch.setattr(keys.sys.stderr, "isatty", lambda: True, raising=False)
    keys.get("nvidia_api_key")
    keys.get("nvidia_api_key")  # read once a run: said once
    err = capsys.readouterr().err
    assert err.count("macOS is asking whether MinniCode may read your saved NVIDIA key") == 1


def test_a_saved_key_that_could_not_be_read_is_not_called_missing(chain):
    """When no one answered macOS, every message used to say "No NVIDIA key is saved" although it
    was."""
    from minni_code.llm import direct

    chain.items["provider-key/nvidia_api_key"] = fk.nvidia()
    chain.deny = True
    keys.get("nvidia_api_key")
    said = direct.no_key_text("nvidia")
    assert said.startswith("Your NVIDIA key is saved, but MinniCode could not read it")
    assert "macOS did not allow reading it" in said and "click Allow" in said
    assert direct.no_key_text("openrouter").startswith("No OpenRouter key is saved")
