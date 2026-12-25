"""What OpenRouter says about the person's own key (llm/key_facts.py): a funded key, a company's
among them, is not held to a free key's limits; an unknown one still is; the key itself is never
kept. OpenRouter's reply is stood in for: no test reaches openrouter.ai."""

import json

import httpx

from minni_code.core.config import user_home_dir
from minni_code.llm import key_facts, plan, providers
from tests.cases import each_case

KEY = "sk-or-v1-" + "a" * 64
OTHER_KEY = "sk-or-v1-" + "b" * 64
URL = "https://openrouter.ai/api/v1/auth/key"


def _reply(free_tier, limit):
    return {
        "data": {
            "label": "sk-or-v1-aaa...aaa",
            "is_free_tier": free_tier,
            "free_model_daily_requests": {"limit": limit, "used": 3, "remaining": limit - 3},
        }
    }


def _stand_in(monkeypatch, status=200, body=None, seen=None):
    def get(url, headers=None, timeout=None):
        if seen is not None:
            seen.append((url, headers))
        return httpx.Response(status, json=body if body is not None else {})

    monkeypatch.setattr(httpx, "get", get)


def test_parse_reads_the_tier_and_the_free_day():
    assert key_facts.parse(_reply(False, 1000)) == key_facts.Facts(False, 1000)
    assert key_facts.parse(_reply(True, 50)) == key_facts.Facts(True, 50)


def _case_test_parse_gives_nothing_for_a_reply_without_them(body):
    assert key_facts.parse(body) is None


def test_parse_gives_nothing_for_a_reply_without_them():
    each_case(
        _case_test_parse_gives_nothing_for_a_reply_without_them,
        "body",
        [
            None,
            [],
            {},
            {"data": "x"},
            {"data": {"label": "x"}},
            {"data": {"is_free_tier": "no", "free_model_daily_requests": {"limit": True}}},
            {"data": {"free_model_daily_requests": {"limit": -1}}},
        ],
    )


def test_the_saved_facts_hold_a_fingerprint_never_the_key():
    home = user_home_dir()
    key_facts.save(home, KEY, key_facts.Facts(False, 1000))

    text = (home / key_facts.FILE_NAME).read_text(encoding="utf-8")
    assert KEY not in text and "a" * 20 not in text
    assert key_facts.load(home, KEY) == key_facts.Facts(False, 1000)
    assert key_facts.load(home, OTHER_KEY) is None  # another key's facts say nothing of this one


def _case_test_which_keys_are_paid(facts, model, paid):
    home = user_home_dir()
    if facts is not None:
        key_facts.save(home, KEY, facts)
    assert key_facts.paid(home, KEY, model) is paid


def test_which_keys_are_paid():
    funded = key_facts.Facts(False, 1000)
    each_case(
        _case_test_which_keys_are_paid,
        "facts, model, paid",
        [
            (None, "moonshotai/kimi-k3.1-pro", False),  # unknown: a free key, as before
            (None, "", False),
            (key_facts.Facts(True, 50), "moonshotai/kimi-k3.1-pro", False),
            (key_facts.Facts(True, 50), "", False),
            (funded, "moonshotai/kimi-k3.1-pro", True),  # a company's key on a paid model
            (funded, "nvidia/nemotron-3.5-lightning:free", True),  # 1,000 free requests a day
            (funded, "", True),
            (key_facts.Facts(False, 50), "nvidia/nemotron-3.5-lightning:free", False),
            (key_facts.Facts(False, 50), "deepseek/deepseek-v4-pro", True),
            (key_facts.Facts(False, None), "", False),
        ],
    )


def test_the_day_is_openrouters_own_number_when_known():
    home = user_home_dir()
    assert key_facts.day_limit(home, KEY, 50) == 50  # unknown: the setting
    key_facts.save(home, KEY, key_facts.Facts(False, 1000))
    assert key_facts.day_limit(home, KEY, 50) == 1000
    assert key_facts.day_limit(home, KEY, 0) == 0  # 0 turns the count off and keeps it off


def test_a_refresh_saves_what_openrouter_says(monkeypatch):
    seen = []
    _stand_in(monkeypatch, body=_reply(False, 1000), seen=seen)

    assert key_facts.refresh(user_home_dir(), KEY, URL) == key_facts.Facts(False, 1000)
    assert seen == [(URL, {"Authorization": f"Bearer {KEY}"})]
    assert key_facts.load(user_home_dir(), KEY) == key_facts.Facts(False, 1000)


def _case_test_a_failed_read_keeps_nothing(how, monkeypatch):
    if how == "refused":
        _stand_in(monkeypatch, status=401, body={"error": "no"})
    elif how == "not json":

        def get(url, headers=None, timeout=None):
            return httpx.Response(200, content=b"<html>")

        monkeypatch.setattr(httpx, "get", get)
    else:

        def get(url, headers=None, timeout=None):
            raise httpx.ConnectError("offline")

        monkeypatch.setattr(httpx, "get", get)
    assert key_facts.refresh(user_home_dir(), KEY, URL) is None
    assert key_facts.load(user_home_dir(), KEY) is None


def test_a_failed_read_keeps_nothing(monkeypatch):
    each_case(
        _case_test_a_failed_read_keeps_nothing,
        "how",
        ["refused", "not json", "offline"],
        monkeypatch=monkeypatch,
    )


def test_a_launch_reads_again_only_when_the_facts_are_a_day_old(monkeypatch):
    _stand_in(monkeypatch, body=_reply(False, 1000))
    home = user_home_dir()

    thread = key_facts.refresh_soon(home, KEY, URL)
    assert thread is not None
    thread.join(5)
    assert key_facts.load(home, KEY) == key_facts.Facts(False, 1000)
    assert key_facts.refresh_soon(home, KEY, URL) is None  # fresh: no read

    data = json.loads((home / key_facts.FILE_NAME).read_text(encoding="utf-8"))
    data["at"] -= key_facts.STALE_S
    (home / key_facts.FILE_NAME).write_text(json.dumps(data), encoding="utf-8")
    thread = key_facts.refresh_soon(home, KEY, URL)
    assert thread is not None
    thread.join(5)
    assert key_facts.refresh_soon(home, "", URL) is None  # no key, no read


def test_a_session_reads_the_key_on_its_own_endpoint(monkeypatch):
    from types import SimpleNamespace

    from minni_code.cli import onboarding

    calls = []
    monkeypatch.setattr(key_facts, "refresh_soon", lambda *a: calls.append(a))

    onboarding.refresh_key_facts(SimpleNamespace(openrouter_api_key=KEY))
    onboarding.refresh_key_facts(SimpleNamespace(openrouter_api_key=""))

    assert len(calls) == 1
    home, key, url = calls[0]
    assert key == KEY and url == URL


def test_a_sessions_count_uses_openrouters_day():
    from types import SimpleNamespace

    from minni_code.engine import session_life

    cfg = SimpleNamespace(openrouter_api_key=KEY, daily_request_limit=50)
    assert session_life.openrouter_counter(cfg).limit == 50
    key_facts.save(user_home_dir(), KEY, key_facts.Facts(False, 1000))
    assert session_life.openrouter_counter(cfg).limit == 1000


def test_saving_a_key_keeps_its_facts(monkeypatch):
    from minni_code.cli import onboarding

    _stand_in(monkeypatch, body=_reply(False, 1000))
    onboarding.validate_openrouter_key(KEY)
    assert key_facts.load(user_home_dir(), KEY) == key_facts.Facts(False, 1000)


def test_saving_a_key_without_facts_still_passes(monkeypatch):
    from minni_code.cli import onboarding

    _stand_in(monkeypatch, body={"data": {"label": "x"}})
    onboarding.validate_openrouter_key(KEY)
    assert key_facts.load(user_home_dir(), KEY) is None


def test_only_free_models_are_held_to_twenty_a_minute():
    pace = plan.Pace(clock=lambda: 1_000_000.0)
    free = plan.Candidate(providers.OPENROUTER, "nvidia/nemotron-3.5-lightning:free", KEY)
    paid = plan.Candidate(providers.OPENROUTER, "moonshotai/kimi-k3.1-pro", KEY)
    for _ in range(providers.OPENROUTER.rpm * 3):
        pace.record(paid)
    assert pace.wait_needed(paid) == 0.0
    assert pace.wait_needed(free) == 0.0  # a paid request takes nothing from the free minute
    for _ in range(providers.OPENROUTER.rpm):
        pace.record(free)
    assert pace.wait_needed(free) > 0.0
    assert pace.wait_needed(paid) == 0.0
