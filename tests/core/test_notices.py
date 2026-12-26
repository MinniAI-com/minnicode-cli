"""Notices on the screen (core/notices.py) start nothing while their switch is off, as in every
test."""

import os
import subprocess

from minni_code.core import notices


def test_no_notice_starts_a_process_while_the_switch_is_set(monkeypatch):
    started = []
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **k: started.append(a))
    monkeypatch.setenv(notices.NO_NOTICES_ENV, "1")
    assert notices.show_notice("MinniCode", "done") is False
    assert started == []


def test_the_suite_runs_with_the_notice_switch_on():
    assert os.environ.get(notices.NO_NOTICES_ENV) == "1"  # tests/conftest.py, children inherit it
