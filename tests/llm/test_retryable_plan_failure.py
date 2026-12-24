"""A free model's failure the plan calls retryable reaches the client as retryable (on free
Nemotron, one HTTP 500 after the stream began ended a whole task)."""

from minni_code.llm import direct
from minni_code.llm import plan as plan_mod
from minni_code.llm.client import MinniClient


def test_a_retryable_plan_failure_stays_retryable_for_the_client():
    e = direct._error(
        plan_mod.Failed(
            "openrouter provider error (HTTP 500) on nvidia/nemotron:free", retryable=True
        )
    )
    assert e.retryable and MinniClient._transient(e)


def test_a_permanent_plan_failure_is_not_retried():
    e = direct._error(plan_mod.Failed("OpenRouter rejected your key (HTTP 401).", retryable=False))
    assert not MinniClient._transient(e)


def test_a_model_that_is_gone_is_left_to_the_loop_s_model_switch():
    e = direct._error(
        plan_mod.Failed("openrouter provider error (HTTP 404) on some/model", retryable=True)
    )
    assert not e.retryable and not MinniClient._transient(e)
