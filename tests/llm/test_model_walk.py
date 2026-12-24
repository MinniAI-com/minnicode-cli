"""A switch to an OpenRouter "~" alias failed with a bare "HTTP 400", the next question failed
the same way, and "/model nvidia/nemotron-3-ultra-..." asked to pay for OpenRouter's copy of a
model NVIDIA serves free."""

# These tests are split by what each one protects; the rest:
#  tests/cli/test_model_walk.py, tests/engine/test_model_walk.py

from minni_code.llm import plan, providers
from tests.gateways import via_gateway

GATEWAY = via_gateway(providers.OPENROUTER)


REFUSED = (
    '{"detail": "model \'openrouter:~deepseek/deepseek-flash-latest\' is not allowed for this '
    'key; allowed: openrouter:..."}'
)


def test_a_refusal_says_the_providers_reason():
    cand = plan.Candidate(GATEWAY, "~deepseek/deepseek-flash-latest", "k")
    failed = plan.permanent(cand, providers.ProviderHTTPError(400, REFUSED))
    assert str(failed).startswith(
        "openrouter provider error (HTTP 400) on ~deepseek/deepseek-flash-latest: model "
    )
    assert "is not allowed for this key" in str(failed)


def test_an_openai_style_message_is_kept_too():
    cand = plan.Candidate(providers.OPENROUTER, "x/y", "k")
    body = '{"error": {"message": "x/y is not a valid model ID"}}'
    failed = plan.permanent(cand, providers.ProviderHTTPError(400, body))
    assert str(failed).endswith(": x/y is not a valid model ID")
