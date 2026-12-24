"""How many model requests this OpenRouter key has spent today, counted on this
computer.

On an unfunded key OpenRouter allows 50 free-model requests a day, and every tool
round trip is one of them, so a long task can spend the whole day. The backend
sets no daily cap on a user's own key (its budget snapshot reports day_limit 0),
so the loop had no number to stop on before the wall. This is that number: an
approximate count (another program on the same key is not seen), corrected to
the limit when OpenRouter itself reports the key spent. It fails open: a file it
cannot read or write never stops a turn.
"""

import hashlib
import json
import time
from pathlib import Path
from typing import Optional

from minni_code.core import atomic, filelock

FILE_NAME = "requests_today.json"


def _today() -> str:
    return time.strftime("%Y-%m-%d", time.gmtime())  # OpenRouter's day is UTC


def _key_id(key: str) -> str:
    # Never store the raw key, only enough to keep two keys' counts apart.
    return hashlib.sha256(key.encode()).hexdigest()[:12]


class RequestCounter:
    def __init__(self, home: Path, key: str, limit: int, today=_today):
        self._path = Path(home) / FILE_NAME
        self._key = _key_id(key) if key else ""
        self.limit = limit
        self._today = today

    def _load(self) -> dict:
        try:
            data = json.loads(self._path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        if not isinstance(data, dict) or data.get("date") != self._today():
            return {}  # a new UTC day starts from zero
        counts = data.get("counts")
        return counts if isinstance(counts, dict) else {}

    def _save(self, counts: dict) -> None:
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            atomic.write_text(self._path, json.dumps({"date": self._today(), "counts": counts}))
        except OSError:
            pass

    def used(self) -> int:
        value = self._load().get(self._key, 0)
        return value if isinstance(value, int) and value >= 0 else 0

    def record(self) -> None:
        """One model request that got an answer (a refused one is not billed)."""
        if not self._key:
            return
        with filelock.locked(self._path, timeout=2.0):  # every process counts into one file
            counts = self._load()
            counts[self._key] = self.used() + 1
            self._save(counts)

    def mark_spent(self) -> None:
        """OpenRouter said the key's day is over: trust it over the local count."""
        if not self._key or not self.limit:
            return
        with filelock.locked(self._path, timeout=2.0):
            counts = self._load()
            counts[self._key] = max(self.used(), self.limit)
            self._save(counts)

    def snapshot(self) -> Optional[dict]:
        """{"day_used", "day_limit"} in the backend budget's shape, or None when
        there is no key or no limit to count against."""
        if not self._key or not self.limit:
            return None
        return {"day_used": self.used(), "day_limit": self.limit}

    def label(self) -> str:
        snap = self.snapshot()
        return f"OpenRouter {snap['day_used']}/{snap['day_limit']} today" if snap else ""
