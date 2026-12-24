"""The slow list never holds a safety test, and every name on it is a real test.

A plain local run skips `slow` (pyproject addopts), so a safety test on the list would stop
running locally; CI and a release pass `-m ""` and run everything.
"""

import pathlib
import re

from tests.slow_rules import UI_FILES, is_safety

ROOT = pathlib.Path(__file__).resolve().parents[2]
LISTED = [
    line
    for line in (ROOT / "tests" / "slow_tests.txt").read_text(encoding="utf-8").splitlines()
    if line and not line.startswith("#")
]


def in_this_checkout(node):
    """A test in a folder of tests/ this checkout has. The structure test holds that the folders
    of the open tests are all there."""
    return (ROOT / "/".join(node.split("/")[:2])).is_dir()


def test_no_safety_test_is_slow():
    assert [n for n in LISTED if is_safety(n)] == []


def test_every_slow_test_exists():
    missing = []
    for node in filter(in_this_checkout, LISTED):
        path, *names = node.split("::")
        source = (ROOT / path).read_text(encoding="utf-8") if (ROOT / path).exists() else ""
        if not re.search(rf"def {re.escape(names[-1].split('[')[0])}\(", source):
            missing.append(node)
    assert missing == []


def test_every_ui_file_exists():
    assert [f for f in UI_FILES if not list((ROOT / "tests").glob(f"*/{f}"))] == []


def test_ci_and_releases_run_the_slow_tests():
    ci = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    assert '-m pytest -q -n auto -m ""' in ci
