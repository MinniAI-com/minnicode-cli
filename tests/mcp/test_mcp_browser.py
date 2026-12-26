"""The rules for an app's built-in browser that hold without an app plugged in: a child agent is
refused its tools by name, a local host is free and another site asks once per host, javascript:
and data: are refused, and a credential is never typed."""

import pytest

from minni_code import safety
from minni_code.mcp import secrets
from minni_code.mcp import session as mcp_session
from minni_code.safety import child_rules as rules
from tests import child_env
from tests.cases import each_case


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    for name in (child_env.CHILD, "MINNI_RUN_PARENT"):
        monkeypatch.delenv(name, raising=False)
    mcp_session.reset()
    yield
    mcp_session.reset()


# --- a child agent ---


def test_the_browser_tools_are_refused_to_a_child_agent_by_name():
    for name in rules.BROWSER_TOOLS:
        assert name in rules.REFUSED_TOOLS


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


# --- a new host in auto mode, and what is never typed ---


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
