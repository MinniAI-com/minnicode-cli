"""Any build that Minni AI's release script did not make shows "dev": a version that is not
published by a release is a development build. The update logic still compares numbers."""

import importlib
import subprocess
import sys
from pathlib import Path

import minni_code
from minni_code.cli import ui

ROOT = Path(__file__).resolve().parents[2]


def test_a_source_run_is_dev():
    assert minni_code.IS_RELEASE is False
    assert minni_code.VERSION_LABEL == "dev"
    assert minni_code.VERSION_LONG == f"dev ({minni_code.__version__})"
    assert ui._shown_version() == minni_code.VERSION_LONG


def test_version_prints_dev_with_the_number_behind_it():
    done = subprocess.run(
        [sys.executable, "-m", "minni_code", "--version"], capture_output=True, text=True
    )
    assert done.stdout.strip() == f"MinniCode dev ({minni_code.__version__})"


def test_a_release_marker_for_this_version_makes_it_a_release(monkeypatch):
    fake = type(sys)("minni_code._release")
    fake.RELEASE = minni_code.__version__
    monkeypatch.setitem(sys.modules, "minni_code._release", fake)
    try:
        importlib.reload(minni_code)
        assert minni_code.IS_RELEASE is True
        assert minni_code.VERSION_LONG == minni_code.__version__
        assert ui._shown_version() == f"v{minni_code.__version__}"
    finally:
        monkeypatch.delitem(sys.modules, "minni_code._release")
        importlib.reload(minni_code)
    assert minni_code.IS_RELEASE is False


def test_a_marker_for_another_version_is_still_dev(monkeypatch):
    fake = type(sys)("minni_code._release")
    fake.RELEASE = "0.0.1"
    monkeypatch.setitem(sys.modules, "minni_code._release", fake)
    try:
        importlib.reload(minni_code)
        assert minni_code.VERSION_LABEL == "dev"
    finally:
        monkeypatch.delitem(sys.modules, "minni_code._release")
        importlib.reload(minni_code)


def test_the_marker_is_never_committed():
    assert "src/minni_code/_release.py" in (ROOT / ".gitignore").read_text(encoding="utf-8")
    assert not (ROOT / "src" / "minni_code" / "_release.py").exists()
