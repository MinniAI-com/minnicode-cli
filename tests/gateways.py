"""A route of a plugged-in key source (extensions.KeySource.route) for the plan's tests: one server
for several providers, the model named with its provider, the reply sent whole. It stands in for
no real service, and every call in these tests goes to httpx.MockTransport."""

from dataclasses import replace

from minni_code.llm import claudecli, plan, providers

URL = "https://gateway.example/v1"


def via_gateway(spec):
    return replace(
        spec,
        label=f"{spec.label} through the gateway",
        base_url=URL,
        model_prefix=f"{spec.name}:",
        read_timeout=90.0,
        first_data=None,
        alive_on_any_line=True,
        route="gateway",
    )


CLAUDE = providers.ProviderSpec(
    name="claude",
    label="Claude through the gateway",
    base_url=URL,
    keys_page="",
    rpm=40,
    read_timeout=600.0,
    first_data=None,
    alive_on_any_line=True,
    route="gateway",
)


def claude_plan(model, key):
    return [plan.Candidate(CLAUDE, claudecli.full_id(model), key)]
