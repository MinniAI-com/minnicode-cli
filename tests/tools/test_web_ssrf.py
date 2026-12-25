"""fetch_url SSRF hardening: numeric host spellings are decoded locally (never
handed to a resolver that may or may not understand them), and the address
that was checked is the address that is connected to (no DNS-rebinding
window between check and connect)."""

import http.server
import ipaddress
import threading

import httpx
import pytest

from minni_code.tools import web
from minni_code.tools.fs import ToolError
from tests.cases import each_case

PUBLIC = "93.184.216.34"
OTHER_PUBLIC = "23.192.228.80"


def _no_dns(monkeypatch):
    """Any DNS lookup during a literal-host check is a bug."""

    def boom(host, *_a, **_k):
        raise AssertionError(f"getaddrinfo called for literal host {host!r}")

    monkeypatch.setattr(web.socket, "getaddrinfo", boom)


def _resolver(monkeypatch, table):
    """Resolve names from `table` (name -> ip), counting calls."""
    calls = []

    def fake(host, _p):
        calls.append(host)
        return [(0, 0, 0, "", (table[host], 0))]

    monkeypatch.setattr(web.socket, "getaddrinfo", fake)
    return calls


# --- finding 1: numeric spellings never reach the resolver ------------------


def _case_test_literal_address_decodes_every_inet_aton_form(host, expect):
    assert web._literal_address(host) == ipaddress.ip_address(expect)


def test_literal_address_decodes_every_inet_aton_form():
    each_case(
        _case_test_literal_address_decodes_every_inet_aton_form,
        "host, expect",
        [
            ("2130706433", "127.0.0.1"),  # whole-number decimal
            ("0x7f000001", "127.0.0.1"),  # whole-number hex
            ("0177.0.0.1", "127.0.0.1"),  # octal first octet
            ("127.1", "127.0.0.1"),  # two-part short form
            ("127.0.1", "127.0.0.1"),  # three-part short form
            ("0", "0.0.0.0"),  # unspecified
            ("0xa9.0xfe.0xa9.0xfe", "169.254.169.254"),  # hex octets
            ("0xa9fea9fe", "169.254.169.254"),  # cloud metadata, hex
            ("2852039166", "169.254.169.254"),  # cloud metadata, decimal
            ("::ffff:127.0.0.1", "127.0.0.1"),  # IPv4-mapped IPv6
            ("[::ffff:7f00:1]", "127.0.0.1"),  # same, hex form, bracketed
            ("2002:7f00:1::", "127.0.0.1"),  # 6to4 embedding
            ("::1", "::1"),
            (PUBLIC, PUBLIC),
            ("0x5db8d822", PUBLIC),  # public address, hex spelling
        ],
    )


def _case_test_non_literals_are_left_to_dns(host):
    assert web._literal_address(host) is None


def test_non_literals_are_left_to_dns():
    each_case(
        _case_test_non_literals_are_left_to_dns,
        "host",
        ["example.test", "127.0.0.1.", "1.2.3.4.5", "0x", "08"],
    )


def _case_test_check_url_refuses_private_literals_without_dns(monkeypatch, url):
    _no_dns(monkeypatch)
    with pytest.raises(ToolError, match="private or loopback"):
        web._check_url(url)


def test_check_url_refuses_private_literals_without_dns(monkeypatch):
    each_case(
        _case_test_check_url_refuses_private_literals_without_dns,
        "url",
        [
            "http://2130706433/",
            "http://0x7f000001/",
            "http://0177.0.0.1/",
            "http://127.1/",
            "http://0/",
            "http://0xa9fea9fe/latest/meta-data",
            "http://[::ffff:127.0.0.1]/",
            "http://[::ffff:169.254.169.254]/",
            "http://[2002:7f00:1::]/",
            "http://[::1]/",
            "http://10.0.0.5/",
            "http://0x0a000005/",
        ],
        monkeypatch=monkeypatch,
    )


def test_check_url_passes_a_public_literal_and_returns_its_address(monkeypatch):
    _no_dns(monkeypatch)
    assert web._check_url(f"https://{PUBLIC}/x") == (PUBLIC, ipaddress.ip_address(PUBLIC))
    # A public address in an odd spelling is fine, and is pinned in canonical form.
    assert web._check_url("https://0x5db8d822/x") == ("0x5db8d822", ipaddress.ip_address(PUBLIC))


def test_check_url_reports_an_unresolvable_host(monkeypatch):
    def fail(host, _p):
        raise web.socket.gaierror("nope")

    monkeypatch.setattr(web.socket, "getaddrinfo", fail)
    with pytest.raises(ToolError, match="does not resolve"):
        web._check_url("https://nosuch.example/")


@pytest.fixture
def loopback_server():
    hits = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            hits.append(self.path)
            self.send_response(200)
            self.send_header("Content-Type", "text/plain")
            self.end_headers()
            self.wfile.write(b"secret")

        def log_message(self, *a):
            pass

    server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server.server_address[1], hits
    finally:
        server.shutdown()
        server.server_close()


def _case_test_fetch_url_never_touches_a_loopback_server(loopback_server, host):
    port, hits = loopback_server
    with pytest.raises(ToolError, match="private or loopback"):
        web.fetch_url(".", f"http://{host}:{port}/secret")
    assert hits == []


def test_fetch_url_never_touches_a_loopback_server(loopback_server):
    each_case(
        _case_test_fetch_url_never_touches_a_loopback_server,
        "host",
        ["127.0.0.1", "2130706433", "0x7f000001", "127.1", "0177.0.0.1"],
        loopback_server=loopback_server,
    )


# --- finding 2: connect to the vetted address, not a second resolution ------


def _capture():
    seen = []

    def handler(request):
        seen.append(request)
        path = request.url.path
        if path == "/start":
            return httpx.Response(302, headers={"location": "/next"})
        if path == "/hop":
            return httpx.Response(302, headers={"location": "https://other.test/landed"})
        return httpx.Response(200, text=f"ok {path}", headers={"content-type": "text/plain"})

    return seen, handler


def _pinned_client(handler, factories):
    def factory():
        factories.append(1)
        return httpx.MockTransport(handler)

    transport = web._PinnedTransport(factory)
    client = httpx.Client(transport=transport, follow_redirects=False)
    return client, transport.pins


def test_request_goes_to_the_vetted_ip_with_host_and_sni_preserved(monkeypatch):
    calls = _resolver(monkeypatch, {"example.test": PUBLIC})
    seen, handler = _capture()
    client, pins = _pinned_client(handler, [])
    with client:
        resp = web._get(client, "https://example.test:8443/doc?x=1")

    assert resp.status_code == 200 and resp.text == "ok /doc"
    assert calls == ["example.test"]  # resolved exactly once
    assert pins == {"example.test": ipaddress.ip_address(PUBLIC)}
    (sent,) = seen
    assert str(sent.url) == f"https://{PUBLIC}:8443/doc?x=1"
    assert sent.headers["host"] == "example.test:8443"
    assert sent.extensions["sni_hostname"] == "example.test"
    # The response still reports the URL the caller asked for, not the IP.
    assert str(resp.url) == "https://example.test:8443/doc?x=1"


def test_plain_http_is_pinned_without_sni(monkeypatch):
    _resolver(monkeypatch, {"example.test": PUBLIC})
    seen, handler = _capture()
    client, pins = _pinned_client(handler, [])
    with client:
        web._get(client, "http://example.test/doc")
    (sent,) = seen
    assert str(sent.url) == f"http://{PUBLIC}/doc"
    assert sent.headers["host"] == "example.test"
    assert "sni_hostname" not in sent.extensions


def test_relative_redirect_resolves_against_the_original_host(monkeypatch):
    calls = _resolver(monkeypatch, {"example.test": PUBLIC})
    seen, handler = _capture()
    client, pins = _pinned_client(handler, [])
    with client:
        resp = web._get(client, "https://example.test/start")

    assert resp.text == "ok /next"
    assert [str(r.url) for r in seen] == [
        f"https://{PUBLIC}/start",
        f"https://{PUBLIC}/next",
    ]
    assert all(r.headers["host"] == "example.test" for r in seen)
    assert all(r.extensions["sni_hostname"] == "example.test" for r in seen)
    assert str(resp.url) == "https://example.test/next"
    assert calls == ["example.test", "example.test"]  # one resolution per hop, no more


def test_cross_host_redirect_is_re_vetted_and_gets_its_own_connection_pool(monkeypatch):
    _resolver(monkeypatch, {"example.test": PUBLIC, "other.test": OTHER_PUBLIC})
    seen, handler = _capture()
    factories = []
    client, pins = _pinned_client(handler, factories)
    with client:
        resp = web._get(client, "https://example.test/hop")

    assert resp.text == "ok /landed"
    assert str(seen[1].url) == f"https://{OTHER_PUBLIC}/landed"
    assert seen[1].headers["host"] == "other.test"
    assert seen[1].extensions["sni_hostname"] == "other.test"
    assert len(factories) == 2  # one inner transport per hostname
    assert set(pins) == {"example.test", "other.test"}


def test_rebinding_between_check_and_connect_cannot_change_the_target(monkeypatch):
    answers = iter([PUBLIC, "127.0.0.1", "127.0.0.1"])

    def rebinding(host, _p):
        return [(0, 0, 0, "", (next(answers), 0))]

    monkeypatch.setattr(web.socket, "getaddrinfo", rebinding)
    seen, handler = _capture()
    client, pins = _pinned_client(handler, [])
    with client:
        web._get(client, "https://example.test/doc")
    (sent,) = seen
    assert sent.url.host == PUBLIC  # the address that passed the check


def test_transport_refuses_a_host_that_was_not_vetted():
    transport = web._PinnedTransport(lambda: httpx.MockTransport(lambda r: httpx.Response(200)))
    with pytest.raises(ToolError, match="not vetted"):
        transport.handle_request(httpx.Request("GET", "https://example.test/"))


def test_fetch_url_end_to_end_uses_the_pinned_transport(monkeypatch):
    _resolver(monkeypatch, {"example.test": PUBLIC})
    seen, handler = _capture()
    monkeypatch.setattr(web.httpx, "HTTPTransport", lambda: httpx.MockTransport(handler))

    out = web.fetch_url(".", "https://example.test/start")

    assert "ok /next" in out
    assert out.startswith("https://example.test/start (text/plain, HTTP 200)")
    assert web.UNTRUSTED_HEADER.format(url="https://example.test/start") + "ok /next" in out
    assert out.endswith(web.UNTRUSTED_FOOTER)
    assert [str(r.url) for r in seen] == [f"https://{PUBLIC}/start", f"https://{PUBLIC}/next"]
    assert all(r.extensions["sni_hostname"] == "example.test" for r in seen)
    assert seen[0].headers["user-agent"].startswith("MinniCode/")
