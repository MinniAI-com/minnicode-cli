"""The status bar shows the OpenRouter day count only where an OpenRouter request can be
spent (a claude session used to show "OpenRouter 0/50 today")."""

from types import SimpleNamespace

from minni_code.engine import agent, session_life
from minni_code.llm import claudecli
from tests.cases import each_case


class Counter:
    def __init__(self, used=3):
        self.used = used

    def snapshot(self):
        return {"day_used": self.used, "day_limit": 50}

    def label(self) -> str:
        return f"OpenRouter {self.used}/50 today"


def test_no_openrouter_count_off_the_cloud(monkeypatch):
    # Claude says whose plan pays instead ("Claude Subscription"); local says nothing.
    monkeypatch.setattr(claudecli, "LAST_LIMIT", None)
    claude = session_life._requests_label(SimpleNamespace(provider="claude"), Counter())
    assert claude == "Claude Subscription"
    assert session_life._requests_label(SimpleNamespace(provider="local"), Counter()) == ""


def _case_test_count_on_a_cloud_session(provider):
    # An NVIDIA session can still fall back to the user's OpenRouter key.
    label = session_life._requests_label(SimpleNamespace(provider=provider), Counter())
    assert label == "OpenRouter 3/50 today"


def test_count_on_a_cloud_session():
    each_case(_case_test_count_on_a_cloud_session, "provider", ["openrouter", "nvidia"])


def test_no_daily_count_on_a_paid_openrouter_model():
    # OpenRouter caps only ":free" models by the day (DeepSeek V4.1 Flash used to show
    # "OpenRouter 6/50 today").
    cfg = SimpleNamespace(provider="openrouter", model="deepseek/deepseek-v4.1-flash")
    assert session_life._requests_label(cfg, Counter()) == ""
    cfg.model = "nvidia/nemotron-3-ultra-550b-a55b:free"
    assert session_life._requests_label(cfg, Counter()) == "OpenRouter 3/50 today"


def test_a_paid_model_neither_counts_a_request_nor_stops_the_turn():
    from minni_code.llm.client import MinniClient

    counted = []
    client = MinniClient.__new__(MinniClient)
    client.counter = SimpleNamespace(record=lambda: counted.append(1))
    client.calls = []
    client._count({"provider": "openrouter", "model": "deepseek/deepseek-v4.1-flash"}, {})
    assert counted == []
    client._count({"provider": "openrouter", "model": "recursive/flint-v1.0:free"}, {})
    assert counted == [1]
    client.counter = SimpleNamespace(snapshot=lambda: {"day_used": 49, "day_limit": 50})
    client._count({"provider": "openrouter", "model": "deepseek/deepseek-v4.1-flash"}, {})
    assert agent._daily_budget({}, client) is None
    client.answered = {"asked": ("openrouter", "recursive/flint-v1.0:free"), "model": ""}
    assert agent._daily_budget({}, client) == {"day_used": 49, "day_limit": 50}


def test_no_count_on_nvidia_until_openrouter_is_used():
    # On NVIDIA the bar said "OpenRouter 0/50 today" with nothing
    # sent there. It shows once a fallback spent a request, and always on OpenRouter itself.
    nvidia = SimpleNamespace(provider="nvidia", model="moonshotai/kimi-k3.1-pro")
    assert session_life._requests_label(nvidia, Counter(used=0)) == ""
    assert session_life._requests_label(nvidia, Counter(used=1)) == "OpenRouter 1/50 today"
    openrouter = SimpleNamespace(provider="openrouter", model="x/y:free")
    assert session_life._requests_label(openrouter, Counter(used=0)) == "OpenRouter 0/50 today"
