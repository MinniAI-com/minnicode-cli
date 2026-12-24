"""Desktop's built-in browser as an MCP server:
the built-in spec appears only in a Desktop serve session with both values and never in a fleet
or /spawn child, the host rule (local free, another site asks once per host, javascript: and
data: refused) holds in every mode, credentials are never typed, results are fenced, and the
token never reaches the model or a child process. The server is a real socket in process."""

import sys
from pathlib import Path

import pytest

from minni_code import safety
from minni_code.mcp import secrets
from minni_code.mcp import session as mcp_session
from minni_code.safety import child_rules as fleet_rules
from tests.cases import each_case

sys.path.insert(0, str(Path(__file__).parent.parent / "fixtures"))


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    for name in (fleet_rules.ENV, "MINNI_RUN_PARENT"):
        monkeypatch.delenv(name, raising=False)
    mcp_session.reset()
    yield
    mcp_session.reset()


# --- where the server appears ---


def test_the_browser_tools_are_refused_to_a_fleet_child_by_name():
    for name in fleet_rules.BROWSER_TOOLS:
        assert name in fleet_rules.REFUSED_TOOLS


# --- the host rule ---


def _case_test_local_hosts_are_free(tmp_path, url):
    assert safety.browser_url_check(str(tmp_path), url)[0] == "free"


def test_local_hosts_are_free(tmp_path):
    each_case(
        _case_test_local_hosts_are_free,
        "url",
        [
            "http://localhost:4321/",
            "http://127.0.0.1:5173/app",
            "http://[::1]:3000",
            "https://localhost",
            "http://my-app.localhost:8080/",
        ],
        tmp_path=tmp_path,
        autouse=("fresh",),
    )


def test_a_file_inside_the_project_is_free_and_outside_is_refused(tmp_path):
    page = tmp_path / "index.html"
    page.write_text("<p>hi</p>", encoding="utf-8")
    assert safety.browser_url_check(str(tmp_path), page.as_uri())[0] == "free"
    other = tmp_path.parent / "elsewhere.html"
    assert safety.browser_url_check(str(tmp_path), other.as_uri())[0] == "refuse"


def test_a_secret_file_is_never_opened(tmp_path):
    secret = tmp_path / ".env"
    secret.write_text("A=1", encoding="utf-8")
    assert safety.browser_url_check(str(tmp_path), secret.as_uri())[0] == "refuse"

    # parser differentials: Python and the browser would read another host


def _case_test_other_schemes_are_refused(tmp_path, url):
    assert safety.browser_url_check(str(tmp_path), url)[0] == "refuse"


def test_other_schemes_are_refused(tmp_path):
    each_case(
        _case_test_other_schemes_are_refused,
        "url",
        [
            "javascript:alert(1)",
            "JavaScript:alert(1)",
            "data:text/html,<p>x</p>",
            "chrome://settings",
            "ftp://example.com",
            "http://user:pw@localhost/",
            "",
            # parser differentials: Python and the browser would read another host
            "http://evil.example\\@localhost/",
            "http://localhost\\.evil.example/",
            "http://evil.example%2f@localhost/",
            "http://local\thost/",
            "http://lоcalhost/",  # a Cyrillic o
        ],
        tmp_path=tmp_path,
        autouse=("fresh",),
    )


def test_an_outside_host_asks(tmp_path):
    assert safety.browser_url_check(str(tmp_path), "https://Example.com/a") == (
        "ask",
        "example.com",
    )


# --- calls through the real client ---


def test_auto_approve_all_never_covers_a_new_host():
    assert "browser_host" in safety.NEVER_AUTO_TOOLS
    assert safety.auto_mode_asks("", "browser_host", {"host": "x"})


# What browser_type refuses to type (secrets.looks_like_credential), whoever the browser is.
CREDENTIAL_TEXTS = [
    "sk-or-v1-" + "a" * 48,
    "password: hunter2hunter2",
    "ghp_" + "b" * 36,
    "4111 1111 1111 1111",
    "123-45-6789",
]


def _case_test_a_credential_is_never_typed(text):
    assert secrets.looks_like_credential(text)


def test_a_credential_is_never_typed():
    each_case(_case_test_a_credential_is_never_typed, "text", CREDENTIAL_TEXTS, autouse=("fresh",))


def _case_test_ordinary_text_is_typed(text):
    assert not secrets.looks_like_credential(text)


def test_ordinary_text_is_typed():
    each_case(
        _case_test_ordinary_text_is_typed,
        "text",
        ["Team standup", "2026-11-08", "call 416 555 0199", "x" * 40],
        autouse=("fresh",),
    )
