"""The `thinking` setting: off by default, auto thinks where a message is planned and after a
round whose tools all failed, on thinks every step. It changes only the switches each provider
already sends off."""

import json

from minni_code.core.config import _as_thinking
from minni_code.engine import agent
from minni_code.llm import providers
from tests.cases import each_case
from tests.gateways import via_gateway

CALL = {"messages": [{"role": "user", "content": "hi"}]}


def _body(spec, thinking):
    return providers._request(spec, "k", "m", {**CALL, "thinking": thinking}, stream=False)[2]


def test_off_sends_each_providers_off_switches_unchanged():
    for spec in (providers.NVIDIA, providers.OPENROUTER):
        body = _body(spec, False)
        assert body["chat_template_kwargs"] == {"enable_thinking": False, "thinking": False}
        assert "thinking" not in body
    assert _body(providers.OPENROUTER, False)["reasoning"] == {"enabled": False}


def test_on_turns_the_same_switches_on():
    nvidia = _body(providers.NVIDIA, True)
    assert nvidia["chat_template_kwargs"] == {"enable_thinking": True, "thinking": True}
    assert "reasoning" not in nvidia and "thinking" not in nvidia
    openrouter = _body(providers.OPENROUTER, True)
    assert openrouter["reasoning"] == {"enabled": True}
    assert openrouter["chat_template_kwargs"]["enable_thinking"] is True


def test_on_never_changes_the_spec_shared_by_every_call():
    _body(providers.NVIDIA, True)
    assert providers.NVIDIA.extra_body["chat_template_kwargs"]["enable_thinking"] is False


def test_through_the_gateway_it_also_asks_by_name():
    body = _body(via_gateway(providers.NVIDIA), True)
    assert body["thinking"] is True and body["model"] == "nvidia:m"
    assert "thinking" not in _body(via_gateway(providers.NVIDIA), False)


def test_a_local_model_gets_nothing_new():
    spec = providers.local_spec(11434)
    assert _body(spec, True) == _body(spec, False)


class _Cfg:
    def __init__(self, thinking):
        self.thinking = thinking


def _thinks(choice, steps, failures):
    st = agent._LoopState()
    st.steps, st.failure_streak = steps, failures
    return agent.thinks(_Cfg(choice), st)


def test_when_a_step_thinks():
    def check(choice, steps, failures, expected):
        assert _thinks(choice, steps, failures) is expected

    each_case(
        check,
        "choice, steps, failures, expected",
        [
            ("off", 1, 0, False),
            ("off", 3, 2, False),
            ("on", 5, 0, True),
            ("auto", 1, 0, True),
            ("auto", 2, 0, False),
            ("auto", 4, 1, True),
        ],
    )


def test_a_config_value_is_read_or_dropped():
    assert _as_thinking("Auto") == "auto"
    assert _as_thinking(None) == "off"
    assert _as_thinking("always") == "off"


def test_the_flag_reaches_the_provider_call(monkeypatch):
    from minni_code.llm import direct

    payload = {"messages": [], "thinking": True, "provider": "nvidia", "model": "m"}
    assert direct.DirectClient()._call(payload)["thinking"] is True
    json.dumps(direct.DirectClient()._call(payload))


def test_the_screen_passes_thinking_to_the_client_only_when_asked():
    import io

    from rich.console import Console

    from minni_code.cli import ui

    seen = []

    class Client:
        def turn_stream(self, messages, tools=None, **kwargs):
            seen.append(kwargs.get("thinking"))
            yield ("done", {"content": "ok", "tool_calls": None, "usage": {}})

    console = Console(file=io.StringIO(), force_terminal=False, width=80)
    for thinking in (True, False):
        ui.stream_assistant(console, Client(), [], None, "nvidia", "m", 100, thinking)
    assert seen == [True, None]
