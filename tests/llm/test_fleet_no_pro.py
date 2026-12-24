"""A fleet agent never runs on MinniCode Pro in v1 (Pro runs two requests at a time, which a
fleet's agents would spend at once): an agent that still finds itself on it refuses its first
call, sending nothing."""

import pytest

from minni_code.llm import direct, pro
from minni_code.llm import plan as plan_mod


def test_a_fleet_agent_on_pro_refuses_its_call_and_sends_nothing(monkeypatch):
    monkeypatch.setenv(pro.FLEET_CHILD_ENV, "1")
    asked = []
    monkeypatch.setattr(pro, "token", lambda *a, **k: asked.append(1) or "tok")
    client = direct.DirectClient.__new__(direct.DirectClient)
    with pytest.raises(plan_mod.Failed) as e:
        client._plan({"provider": "pro", "model": pro.DEFAULT_MODEL})
    assert str(e.value) == pro.NO_FLEET and e.value.cause == "pro_no_fleet"
    assert asked == []  # not even the sign-in was read


def test_the_words_never_say_free():
    assert "free" not in pro.NO_FLEET.lower()
