"""A turn stuck on the same failure, which the failure streak misses because each call succeeds
as a call. Pure: the caller feeds one message's checks and edits in order, and gets back the
name of a signal, never any text. The turn loop does not use it yet: a redirect is added only
if the replay (scripts/measure/stuck_turns.py) passes its bar.

Two signals, counted within one message and only over checks (the project's test command, or a
test, lint or build runner, tools/runners.py; a plain `rg` that finds nothing is not a check):
  - SAME_ERROR: the same masked error line is in ERROR_RUNS failing runs of a check, with an
    edit between each of them;
  - SAME_FILE: one file was edited FILE_EDITS times, with at least FAILS_BETWEEN failing checks
    between its first edit and the last.
Neither fires while there is progress: a passing check starts both counts again; a run with
fewer error lines than the first run its count began with is progress (fixing ten failing
tests one at a time leaves the last error in place nine times); and a run whose output was cut
at its cap is never judged, since a drop could not be seen.

Masking: paths, numbers and addresses become fixed marks; a quoted name stays, because
`KeyError: 'a'` then `KeyError: 'b'` is progress; a line that only counts ("3 failed, 9
passed") is left out. Masked lines live in the detector for the message and are never saved,
shown or sent.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Optional

SAME_ERROR = "same error"
SAME_FILE = "same file"
ERROR_RUNS = 4
FILE_EDITS = 5
FAILS_BETWEEN = 4

_ERROR = re.compile(
    r"error|exception|traceback|failed|failure|assert|panic|fatal|cannot|can't|not found|"
    r"undefined|unexpected|refused|denied|^E\s{2,}",
    re.IGNORECASE,
)
_ONLY_COUNTS = re.compile(
    r"^[\W_]*(?:=+\s*)?(?:\d+\s+(?:failed|passed|errors?|skipped|warnings?|xfailed|xpassed|"
    r"deselected|selected|tests?|checks?)[,\s]*)+(?:in\s+[\d.]+\s*m?s.*)?(?:=+)?\W*$",
    re.IGNORECASE,
)
_HEADER = re.compile(r"^\s*exit code:\s*-?\d+\s*$", re.IGNORECASE)
_QUOTED = re.compile(r"('[^'\n]*'|\"[^\"\n]*\")")
_PATH = re.compile(r"(?:[A-Za-z]:)?(?:[\\/][\w.\-]+)+[\\/]?|\b[\w.\-]+(?:[\\/][\w.\-]+)+")
_ADDRESS = re.compile(r"\b0x[0-9a-fA-F]+\b")
_NUMBER = re.compile(r"\d+(?:\.\d+)?")
_CAPPED = (
    "chars omitted from the middle",  # tools/shell.py _truncate_output
    "[...truncated...]",  # tools/testing.py summarize_output
    "failure detail capped",
)


def is_check(command: str, test_command: str = "") -> bool:
    """The command is a check: the project's test command, or a listed runner."""
    from minni_code.tools import runners

    command = " ".join(str(command or "").split())
    if test_command and command == " ".join(str(test_command).split()):
        return True
    return runners.kind(command) is not None


def capped(output: str) -> bool:
    return any(mark in str(output or "") for mark in _CAPPED)


def _mask(line: str) -> str:
    parts = _QUOTED.split(line)
    for i in range(0, len(parts), 2):  # outside the quotes only
        text = _ADDRESS.sub("<addr>", parts[i])
        text = _PATH.sub("<path>", text)
        parts[i] = _NUMBER.sub("<n>", text)
    return " ".join("".join(parts).split())


def error_lines(output: str) -> frozenset:
    """The output's error lines, masked. Count-only lines and MinniCode's own exit line are left
    out."""
    found = set()
    for line in str(output or "").splitlines():
        text = line.strip()
        if not text or _HEADER.match(text) or _ONLY_COUNTS.match(text) or not _ERROR.search(text):
            continue
        found.add(_mask(text))
    return frozenset(found)


@dataclass
class _Line:
    runs: int  # failing runs holding it, an edit between each
    first_errors: int  # error lines in the run its count began with
    last_run: int  # the run that last counted


@dataclass
class _File:
    edits: int = 0
    fails: int = 0  # failing checks since its first edit
    first_errors: Optional[int] = None  # error lines in the first failing run after that edit


@dataclass
class Detector:
    """One message's detector. check() and edit() return a signal the first time one fires in
    the message, else None; after a signal it stays quiet."""

    error_runs: int = ERROR_RUNS
    file_edits: int = FILE_EDITS
    fails_between: int = FAILS_BETWEEN
    fired: Optional[str] = None
    checks: int = 0
    _run: int = 0
    _edited: bool = False  # an edit since the last failing run
    _lines: dict = field(default_factory=dict)
    _files: dict = field(default_factory=dict)
    _blind: bool = False  # a capped run since the last pass
    _last_count: Optional[int] = None  # error lines in the latest failing run

    def _reset(self) -> None:
        self._lines, self._files, self._edited, self._blind = {}, {}, False, False
        self._last_count = None

    def check(self, passed: bool, output: str = "") -> Optional[str]:
        self.checks += 1
        if passed:
            self._reset()
            return None
        self._run += 1
        if capped(output):
            self._blind = True
        lines = error_lines(output)
        count = len(lines)
        self._last_count = count
        for line in lines:
            seen = self._lines.get(line)
            if seen is None:
                self._lines[line] = _Line(1, count, self._run)
            elif self._edited:
                seen.runs += 1
                seen.last_run = self._run
        for state in self._files.values():
            if state.edits:
                state.fails += 1
                if state.first_errors is None:
                    state.first_errors = count
        self._edited = False
        if self.fired or self._blind:
            return None
        for line in lines:
            seen = self._lines[line]
            if seen.runs >= self.error_runs and count >= seen.first_errors:
                return self._fire(SAME_ERROR)
        return None

    def edit(self, path: str) -> Optional[str]:
        self._edited = True
        key = str(path or "").replace("\\", "/").strip().lower()
        if not key:
            return None
        state = self._files.setdefault(key, _File())
        state.edits += 1
        if self.fired or self._blind:
            return None
        if state.edits >= self.file_edits and state.fails >= self.fails_between:
            latest = self._last_count
            if state.first_errors is None or latest is None or latest >= state.first_errors:
                return self._fire(SAME_FILE)
        return None

    def _fire(self, signal: str) -> str:
        self.fired = signal
        return signal
