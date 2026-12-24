"""The model's HTTP client is made on first use, or ahead by `warm`."""


def test_the_http_client_is_made_on_first_use_or_by_warm(monkeypatch):
    from minni_code.llm import direct

    made = []
    real = direct._http
    monkeypatch.setattr(direct, "_http", lambda: made.append(1) or real())
    client = direct.DirectClient(nvidia_api_key="x")
    assert made == []
    client.warm()
    client.warm()
    assert made == [1]
    assert client._http.timeout.read == direct.providers.UPSTREAM_TIMEOUT_S
    client._http.close()
