"""What OpenRouter says about the person's own key, kept so MinniCode can tell a paid key from a
free one: whether its account ever bought credits (`is_free_tier`) and how many `:free` model
requests it may make a UTC day (`free_model_daily_requests.limit`: 50 unfunded, 1,000 after a
one-time $10 credit). A funded key, a team's shared one for example, is then not held to a free
key's limits.

The facts come from OpenRouter's key-info endpoint, a read that spends nothing: when a key is
saved (cli/onboarding.validate_openrouter_key) and at most once a day at launch (refresh_soon).
The file holds a short fingerprint of the key, never the key. Everything fails open: facts that
cannot be read are unknown, and a key whose facts are unknown is treated as a free one, as it was
before."""

import hashlib
import json
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from minni_code.core import atomic

FILE_NAME = "openrouter_key.json"
# A `:free` model's requests a day on a key that never bought credits.
FREE_DAY = 50
# Facts older than this are read again at the next launch.
STALE_S = 24 * 3600
TIMEOUT_S = 5.0


@dataclass(frozen=True)
class Facts:
    free_tier: Optional[bool]  # True: the account never bought credits
    day_limit: Optional[int]  # `:free` model requests a UTC day


def _key_id(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()[:12]


def parse(body) -> Optional[Facts]:
    """Facts from the key-info reply's JSON, or None when it carries neither."""
    data = body.get("data") if isinstance(body, dict) else None
    if not isinstance(data, dict):
        return None
    tier = data.get("is_free_tier")
    tier = tier if isinstance(tier, bool) else None
    daily = data.get("free_model_daily_requests")
    limit = daily.get("limit") if isinstance(daily, dict) else None
    if isinstance(limit, bool) or not isinstance(limit, int) or limit <= 0:
        limit = None
    if tier is None and limit is None:
        return None
    return Facts(tier, limit)


def _path(home: Path) -> Path:
    return Path(home) / FILE_NAME


def _record(home: Path, key: str) -> Optional[dict]:
    if not key:
        return None
    try:
        data = json.loads(_path(home).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or data.get("key") != _key_id(key):
        return None  # another key's facts say nothing about this one
    return data


def save(home: Path, key: str, facts: Optional[Facts], now: Optional[float] = None) -> None:
    if not key or facts is None:
        return
    record = {
        "key": _key_id(key),
        "free_tier": facts.free_tier,
        "day_limit": facts.day_limit,
        "at": time.time() if now is None else now,
    }
    try:
        _path(home).parent.mkdir(parents=True, exist_ok=True)
        atomic.write_text(_path(home), json.dumps(record))
    except OSError:
        pass


def load(home: Path, key: str) -> Optional[Facts]:
    data = _record(home, key)
    if data is None:
        return None
    tier = data.get("free_tier")
    limit = data.get("day_limit")
    return Facts(
        tier if isinstance(tier, bool) else None,
        limit if isinstance(limit, int) and not isinstance(limit, bool) and limit > 0 else None,
    )


def stale(home: Path, key: str, now: Optional[float] = None) -> bool:
    data = _record(home, key)
    at = data.get("at") if data else None
    if not isinstance(at, (int, float)):
        return True
    return (time.time() if now is None else now) - at >= STALE_S


def fetch(key: str, url: str, timeout: float = TIMEOUT_S) -> Optional[Facts]:
    """One read of OpenRouter's key-info endpoint; None on any failure."""
    import httpx

    try:
        resp = httpx.get(url, headers={"Authorization": f"Bearer {key}"}, timeout=timeout)
        if resp.status_code != 200:
            return None
        return parse(resp.json())
    except (httpx.HTTPError, ValueError):
        return None


def refresh(home: Path, key: str, url: str) -> Optional[Facts]:
    facts = fetch(key, url) if key else None
    save(home, key, facts)
    return facts


def refresh_soon(home: Path, key: str, url: str) -> Optional[threading.Thread]:
    """Read the facts again in the background when they are missing or a day old, so a launch
    never waits on it. The answer is used from the next time it is asked for."""
    if not key or not stale(home, key):
        return None
    thread = threading.Thread(
        target=refresh, args=(home, key, url), name="openrouter-key-facts", daemon=True
    )
    thread.start()
    return thread


def paid(home: Path, key: str, model: str = "") -> bool:
    """Whether OpenRouter says this key is not a free one for `model`: its account bought
    credits, and either the model is a paid one or its day holds more than a free key's 50
    `:free` requests. Unknown facts are a free key, as before."""
    facts = load(home, key)
    if facts is None or facts.free_tier is not False:
        return False
    if model and not model.endswith(":free"):
        return True
    return facts.day_limit is not None and facts.day_limit > FREE_DAY


def day_limit(home: Path, key: str, setting: int) -> int:
    """The `:free` requests a day to count against: OpenRouter's own number for this key when
    known, else the `daily_request_limit` setting. A setting of 0 turns the count off and keeps
    it off."""
    if not setting:
        return 0
    facts = load(home, key)
    return facts.day_limit if facts is not None and facts.day_limit else setting
