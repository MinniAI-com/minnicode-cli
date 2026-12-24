# ruff: noqa: E501
"""MinniCode Desktop's logs in `minnicode diagnose` and `minnicode report`, and the runbook's
entries for the messages the app shows."""

import os
import time

import pytest

from minni_code.support import diagnose, report
from tests.cases import each_case

NOW = time.time()


def stamp(offset_s=0):
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(NOW - offset_s)) + ".123Z"


@pytest.fixture
def home(tmp_path):
    logs = tmp_path / "desktop" / "logs"
    logs.mkdir(parents=True)
    (logs / "main.log").write_text(
        f"{stamp()} INFO started 0.13.2 (packaged=true, e2e=false)\n"
        f"{stamp()} ERROR MinniCode is not installed next to the app. Reinstall with MinniCode-Setup.\n"
        f"{stamp()} WARN the page crashed; reloading it\n",
        encoding="utf-8",
    )
    (logs / "session-123.log").write_text(
        f"{stamp()} ERR Traceback (most recent call last):\n"
        f"{stamp()} ERR   File x.py, line 1\n"
        f"{stamp()} ERR ValueError: sk-or-v1-0123456789abcdef0123456789abcdef\n",
        encoding="utf-8",
    )
    return tmp_path


def test_error_lines_become_events_and_other_levels_do_not(home):
    events = diagnose.desktop_events(home, 7, NOW)
    messages = sorted(e["message"] for e in events)
    assert "MinniCode is not installed next to the app. Reinstall with MinniCode-Setup." in messages
    assert not any("started" in m or "reloading" in m for m in messages)
    assert all(e["kind"] == "error" and e["at"].endswith("Z") for e in events)


def test_a_log_older_than_the_window_is_left_out(home):
    old = NOW - 30 * 86400
    for path in (home / "desktop" / "logs").glob("*.log"):
        os.utime(path, (old, old))
    assert diagnose.desktop_events(home, 7, NOW) == []


def test_no_logs_means_no_events(tmp_path):
    assert diagnose.desktop_events(tmp_path, 7, NOW) == []


def test_report_shows_the_newest_desktop_log_lines_with_keys_removed(home, monkeypatch):
    monkeypatch.setattr(report.eventlog, "recent", lambda n: [])
    text = report.build(home)
    assert "== MinniCode Desktop logs" in text
    assert "--- main.log" in text and "--- session-123.log" in text
    assert "MinniCode is not installed next to the app" in text
    assert "sk-or-v1-0123456789abcdef0123456789abcdef" not in text


def test_report_says_when_the_app_was_never_used(tmp_path, monkeypatch):
    monkeypatch.setattr(report.eventlog, "recent", lambda n: [])
    assert "no Desktop logs" in report.build(tmp_path)


# Messages the app or the engine shows that the terminal's own runbook explains too, as they are
# written in the code.
MESSAGES = [
    "MinniCode Desktop was not updated (the download does not match the published checksum). The installed app is unchanged.",
    "Close MinniCode Desktop to finish the update; it finishes the next time you run `minnicode update` or open the app.",
    "MinniCode Desktop is still running; the update will finish next time.",
    "This release has no MinniCode Desktop build; the app was left as it is.",
    "There is no MinniCode Desktop update waiting.",
    "Could not put MinniCode Desktop 1.0.0 in place (disk error).",
    "Could not delete all of C:\\x\\Desktop: close MinniCode Desktop first.",
    "Warning: could not lock C:\\x\\config.json.lock; saving anyway.",
]


def _case_test_the_runbook_knows_the_message(message):
    assert diagnose.match(message) is not None, message


def test_the_runbook_knows_the_message():
    each_case(_case_test_the_runbook_knows_the_message, "message", MESSAGES)
