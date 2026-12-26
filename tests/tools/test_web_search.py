"""web_search: the DuckDuckGo HTML parser, the failure modes it reports, and its
approval class. No live network here; a real search was checked by hand."""

import pytest

from minni_code import safety
from minni_code.tools import EXECUTORS, PREVIEWS, web
from minni_code.tools.fs import ToolError
from minni_code.tools.schemas import DANGER_CLASS

HREF = "//duckduckgo.com/l/?uddg=https%3A%2F%2Fwww.python%2Dhttpx.org%2Fadvanced%2Ftimeouts%2F"
PAGE = f"""
<div class="result results_links web-result">
  <h2 class="result__title">
    <a rel="nofollow" class="result__a"
       href="{HREF}&amp;rut=abc">Timeouts - <b>HTTPX</b></a>
  </h2>
  <a class="result__snippet" href="//duckduckgo.com/l/?uddg=x">The write <b>timeout</b>
    &amp; the pool timeout.</a>
</div>
<div class="result results_links web-result result--ad">
  <a class="result__a" href="//duckduckgo.com/y.js?ad_provider=x&amp;u3=y">Buy things</a>
  <a class="result__snippet" href="#">An ad.</a>
</div>
<div class="result results_links web-result">
  <a class="result__a" href="https://stackoverflow.com/q/1">Httpx timing out</a>
</div>
"""


class _Resp:
    def __init__(self, status, body):
        self.status_code = status
        self.encoding = "utf-8"
        self._body = body.encode()

    def read(self):
        return self._body

    def iter_bytes(self):  # web._read_capped reads a streamed body
        yield self._body

    def close(self):
        pass


def _serve(monkeypatch, status, body, seen=None):
    def fake_get(client, url):
        if seen is not None:
            seen.append(url)
        return _Resp(status, body)

    monkeypatch.setattr(web, "_get", fake_get)


def test_parser_decodes_links_strips_markup_and_drops_ads():
    results = web.parse_search_results(PAGE)
    assert results == [
        {
            "title": "Timeouts - HTTPX",
            "url": "https://www.python-httpx.org/advanced/timeouts/",
            "snippet": "The write timeout & the pool timeout.",
        },
        {"title": "Httpx timing out", "url": "https://stackoverflow.com/q/1", "snippet": ""},
    ]


def test_results_are_numbered_and_marked_untrusted(monkeypatch):
    seen = []
    _serve(monkeypatch, 200, PAGE, seen)
    out = web.web_search(".", "  httpx   timeout ", max_results=1)
    assert seen == ["https://html.duckduckgo.com/html/?q=httpx+timeout"]
    assert out.startswith("--- BEGIN UNTRUSTED WEB CONTENT (DuckDuckGo search: httpx timeout)")
    assert "1. Timeouts - HTTPX\n   https://www.python-httpx.org/advanced/timeouts/" in out
    assert "2." not in out
    assert out.endswith(web.UNTRUSTED_FOOTER)


def test_a_real_no_results_page_says_so(monkeypatch):
    _serve(monkeypatch, 200, '<div class="no-results">No results.</div>')
    assert web.web_search(".", "zzqqxx") == '(no results for "zzqqxx")'


def test_a_challenge_page_is_an_error_not_an_empty_answer(monkeypatch):
    _serve(monkeypatch, 200, "<html><form id='challenge-form'></form></html>")
    with pytest.raises(ToolError, match="without results"):
        web.web_search(".", "anything")


def test_a_refusal_status_is_a_clear_error(monkeypatch):
    _serve(monkeypatch, 202, "")
    with pytest.raises(ToolError, match="HTTP 202"):
        web.web_search(".", "anything")


def test_query_is_required_and_bounded():
    with pytest.raises(ToolError, match="required"):
        web.web_search(".", "   ")
    with pytest.raises(ToolError, match="too long"):
        web.web_search(".", "x" * (web.MAX_QUERY_CHARS + 1))


def test_web_search_asks_first_but_enter_approves():
    # The query leaves the machine, so it is shown first; it fetches no page,
    # so it is not in the typed-y set like fetch_url.
    assert DANGER_CLASS["web_search"] == "risky"
    assert "web_search" in EXECUTORS and "web_search" in PREVIEWS
    assert "web_search" not in safety.EXPLICIT_YES_TOOLS
    assert "web_search" not in safety._AUTO_APPROVABLE
    assert web.preview_web_search(".", "a  b") == 'Search the web (DuckDuckGo) for: "a b"'


def test_a_result_on_a_host_that_only_ends_like_duckduckgos_keeps_its_own_address():
    link = "https://notduckduckgo.com/l/?uddg=https%3A%2F%2Felsewhere.example"
    assert web._real_url(link) == link
    assert web._real_url("https://HTML.duckduckgo.com/l/?uddg=https%3A%2F%2Fa.example") == (
        "https://a.example"
    )
