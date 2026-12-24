"""`minnicode --licenses`: the third-party notices MinniCode ships (THIRD_PARTY_NOTICES.txt,
written by scripts/render/third_party_notices.py). The exe bundles Python and every runtime
dependency, and their licenses require these notices to travel with each copy."""

import sys
from pathlib import Path

from minni_code.cli.star import REPO_URL

NAME = "THIRD_PARTY_NOTICES.txt"


def notices_path() -> Path:
    # PyInstaller onefile extracts data files to sys._MEIPASS; the exe's build line adds this one.
    if getattr(sys, "frozen", False):
        return Path(sys._MEIPASS) / "minni_code" / NAME
    return Path(__file__).parent.parent / NAME


def notices_text() -> str:
    try:
        return notices_path().read_text(encoding="utf-8")
    except OSError:
        return (
            "The third-party notices file is missing from this install. They are "
            f"published at {REPO_URL}/blob/main/src/minni_code/"
            "THIRD_PARTY_NOTICES.txt\n"
        )
