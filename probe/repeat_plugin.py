"""Repeats every collected test REPEATS times (this draft PR only)."""

import os

import pytest


@pytest.fixture
def _repeat_step():
    return None


def pytest_generate_tests(metafunc):
    metafunc.fixturenames.append("_repeat_step")
    metafunc.parametrize("_repeat_step", range(int(os.environ.get("REPEATS", "1"))))
