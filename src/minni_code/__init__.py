__version__ = "0.24.0"

# A released wheel carries its packages, at requirements.lock's versions and checksums
# (its _vendor folder): they come before any other copy. A checkout has no such folder.
import os as _os  # noqa: E402
import sys as _sys  # noqa: E402

_CARRIED = _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), "_vendor")
if _os.path.isdir(_CARRIED) and _CARRIED not in _sys.path:
    _sys.path.insert(0, _CARRIED)

# Before anything runs a program: on Windows, no program from the current folder (the user's
# project) by its bare name (winpath.py).
from minni_code.core import winpath as _winpath  # noqa: E402

_winpath.protect()

# A build is a release only when Minni AI's release script made it: it writes
# src/minni_code/_release.py
# into its clean copy of the tagged commit. Every other build (a hand build, a source run, a
# test exe) is "dev", whatever __version__ says. __version__ stays the number the update logic
# compares; VERSION_LABEL is what MinniCode shows.
try:
    from minni_code._release import RELEASE as _RELEASE
except ImportError:
    _RELEASE = ""

IS_RELEASE = _RELEASE == __version__
VERSION_LABEL = __version__ if IS_RELEASE else "dev"
# For lines that also need the number behind a dev build: "0.15.3", or "dev (0.15.2)".
VERSION_LONG = __version__ if IS_RELEASE else f"dev ({__version__})"
