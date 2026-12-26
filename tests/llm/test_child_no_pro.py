"""A child agent never runs on MinniCode Pro (Pro runs two requests at a time, which several
agents would spend at once): one that still finds itself on it refuses its first call, sending
nothing."""

import pytest

from minni_code.llm import direct, pro
from minni_code.llm import plan as plan_mod
from tests import child_env


def test_a_child_agent_on_pro_refuses_its_call_and_sends_nothing(monkeypatch):
    monkeypatch.setenv(child_env.CHILD, "1")
    asked = []
    monkeypatch.setattr(pro, "token", lambda *a, **k: asked.append(1) or "tok")
    client = direct.DirectClient.__new__(direct.DirectClient)
    with pytest.raises(plan_mod.Failed) as e:
        client._plan({"provider": "pro", "model": pro.DEFAULT_MODEL})
    assert str(e.value) == pro.ONE_SESSION and e.value.cause == "pro_one_session"
    assert asked == []  # not even the sign-in was read
