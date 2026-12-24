"""What a session cost, from the model list's prices (cli/model_search.py)."""

from minni_code.cli import model_search


def test_session_cost_prices_each_call_at_its_models_price():
    """Millionths of a dollar; free models and NVIDIA cost nothing; an unknown price is None."""
    rows = [
        model_search.Row("openrouter", "x/paid", price=(2.0, 10.0)),
        model_search.Row("openrouter", "x/unlisted-price", price=model_search.UNKNOWN_PRICE),
    ]
    free = [
        {"provider": "nvidia", "model": "n", "input_tokens": 5000, "output_tokens": 100},
        {"provider": "openrouter", "model": "y:free", "input_tokens": 9, "output_tokens": 9},
    ]
    assert model_search.session_cost(free, [], "nvidia") == 0
    assert not model_search.needs_prices(free, "nvidia")
    paid = [
        {"provider": "openrouter", "model": "x/paid", "input_tokens": 1000, "output_tokens": 500}
    ]
    assert model_search.needs_prices(paid, "openrouter")
    # 1000 * $2/1M + 500 * $10/1M = $0.007
    assert model_search.session_cost(free + paid, rows, "openrouter") == 7000
    unknown = [{"provider": "openrouter", "model": "x/unlisted-price", "input_tokens": 1}]
    assert model_search.session_cost(unknown, rows, "openrouter") is None
    assert (
        model_search.session_cost([{"model": "x/gone", "input_tokens": 1}], rows, "openrouter")
        is None
    )
    assert (
        model_search.session_cost([{"model": "sonnet", "input_tokens": 1}], rows, "claude") is None
    )
    assert model_search.session_cost([], [], "claude") == 0
