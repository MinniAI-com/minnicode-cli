"""Bugs found driving the interactive session end to end."""

# These tests are split by what each one protects; the rest:
#  tests/cli/test_e2e_fixes.py, tests/engine/test_e2e_fixes.py, tests/tools/test_e2e_fixes.py

import httpx

from minni_code.llm import providers


# 6. The OpenRouter model picker listed the whole catalog, paid models included.
def test_openrouter_catalog_is_free_tool_models_only():
    data = [
        {"id": "a/paid", "supported_parameters": ["tools"]},
        {"id": "b/chat:free", "supported_parameters": ["tools"]},
        {"id": "c/classifier:free", "supported_parameters": ["max_tokens"]},
        {"id": "d/old:free"},
    ]
    http = httpx.Client(
        transport=httpx.MockTransport(lambda r: httpx.Response(200, json={"data": data}))
    )
    assert providers.list_models(http, providers.OPENROUTER) == ["b/chat:free", "d/old:free"]
    assert len(providers.list_models(http, providers.NVIDIA)) == 4
