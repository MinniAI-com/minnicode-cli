"""How much each model can take: its context window and its reply cap.

Two sources, kept in MinniCode's home (`model_limits.json`):

- learned: the limit a provider states when it refuses a request as too long ("maximum
  context length is 131072"). The only source for NVIDIA, whose public catalog lists names
  only, and the one that wins, since it is what the provider actually enforced;
- OpenRouter's public catalog (`context_length`, `top_provider.max_completion_tokens`),
  fetched without a key at most once a day from the host MinniCode already calls.

They set the point where a conversation is compacted (`compact_point`) and cap `max_tokens`
per model (`llm/plan.Runner`). An unknown window changes nothing: MinniCode behaves as before.
"""

from __future__ import annotations

import json
import re
import threading
import time
from pathlib import Path
from typing import Callable, Optional

from minni_code.core import atomic

FILE_NAME = "model_limits.json"
CATALOG_MAX_AGE_S = 24 * 3600
# Compact at this share of the window, leaving the rest for the reply and the next results.
WINDOW_SHARE = 0.75
# The floor config.MIN_COMPACT_TOKENS also uses: below it a summary costs more than it saves.
MIN_COMPACT_POINT = 5_000
_PLAUSIBLE = range(1_024, 10_000_001)

_OVERFLOW_MARKERS = (
    "context length",
    "context_length",
    "context window",
    "maximum context",
    "too many tokens",
    "reduce the length",
    "prompt is too long",
    "max_new_tokens must be",
)
_LIMIT_PATTERNS = (
    re.compile(r"maximum context length is (\d[\d,]*)", re.I),
    re.compile(r"context (?:length|window) (?:of|is) (\d[\d,]*)", re.I),
    re.compile(r">\s*(\d[\d,]*)\s*maximum", re.I),
    re.compile(r"must be <=\s*(\d[\d,]*)", re.I),
)


def looks_like_overflow(text: str) -> bool:
    lowered = (text or "").lower()
    return any(m in lowered for m in _OVERFLOW_MARKERS)


def parse_limit(text: str) -> Optional[int]:
    """The token limit a "too long" message states, or None."""
    for pattern in _LIMIT_PATTERNS:
        found = pattern.search(text or "")
        if found:
            value = int(found.group(1).replace(",", ""))
            if value in _PLAUSIBLE:
                return value
    return None


def compact_point(configured: int, window: Optional[int], max_tokens: int) -> int:
    """Where a conversation is compacted: the configured point, lowered to fit a known
    window. 0 (size compaction off) stays off."""
    if not configured or not window:
        return configured
    fits = int(window * WINDOW_SHARE) - max_tokens
    return max(MIN_COMPACT_POINT, min(configured, fits))


def default_model(provider: Optional[str]) -> str:
    from minni_code.llm.plan import OPENROUTER_CHAIN, nvidia_default

    if provider == "claude":
        # Claude's own alias, never an OpenRouter id: an app's model button read
        # "claude · nvidia/nemotron...:free" after "default" otherwise.
        from minni_code.llm.claudecli import DEFAULT_MODEL

        return DEFAULT_MODEL
    if provider == "anthropic":
        from minni_code.llm.anthropic_api import DEFAULT_MODEL

        return DEFAULT_MODEL
    return nvidia_default() if provider == "nvidia" else OPENROUTER_CHAIN[0]


class ModelLimits:
    def __init__(self, home, clock: Callable[[], float] = time.time):
        self._path = Path(home) / FILE_NAME
        self._clock = clock
        self._lock = threading.Lock()
        self._learned: dict = {}
        self._catalog: dict = {}
        self._fetched = 0.0
        self._load()

    @staticmethod
    def _key(provider: Optional[str], model: Optional[str]) -> str:
        return f"{provider or 'openrouter'}|{model or default_model(provider)}"

    def _load(self) -> None:
        try:
            data = json.loads(self._path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        if not isinstance(data, dict):
            return
        learned = data.get("learned")
        if isinstance(learned, dict):
            self._learned = {k: v for k, v in learned.items() if isinstance(v, int)}
        catalog = data.get("catalog")
        if isinstance(catalog, dict) and isinstance(catalog.get("models"), dict):
            self._catalog = {
                k: v
                for k, v in catalog["models"].items()
                if isinstance(v, list) and len(v) == 2 and all(isinstance(n, int) for n in v)
            }
            fetched = catalog.get("fetched")
            self._fetched = float(fetched) if isinstance(fetched, (int, float)) else 0.0

    def _save(self) -> None:
        data = {
            "learned": self._learned,
            "catalog": {"fetched": self._fetched, "models": self._catalog},
        }
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            atomic.write_text(self._path, json.dumps(data))
        except OSError:
            pass  # a limit not remembered is only a limit learned again

    def window(self, provider: Optional[str], model: Optional[str]) -> Optional[int]:
        with self._lock:
            learned = self._learned.get(self._key(provider, model))
            if learned:
                return learned
            if (provider or "openrouter") == "openrouter":
                entry = self._catalog.get(model or default_model(provider))
                return entry[0] if entry and entry[0] else None
        if provider == "anthropic":
            from minni_code.llm import anthropic_api

            return anthropic_api.window(model)
        return None

    def max_output(self, provider: Optional[str], model: Optional[str]) -> Optional[int]:
        if (provider or "openrouter") != "openrouter":
            return None
        with self._lock:
            entry = self._catalog.get(model or default_model(provider))
        return entry[1] if entry and entry[1] else None

    def learn(self, provider: Optional[str], model: Optional[str], window: int) -> None:
        if window not in _PLAUSIBLE:
            return
        with self._lock:
            self._learned[self._key(provider, model)] = window
            self._save()

    def refresh(self, fetch: Callable[[], dict]) -> None:
        """Re-read OpenRouter's catalog when the saved copy is over a day old. Never raises."""
        with self._lock:
            if self._clock() - self._fetched < CATALOG_MAX_AGE_S:
                return
        try:
            fetched = fetch() or {}
        except Exception:  # noqa: BLE001 - a catalog that cannot be read changes nothing
            return
        models = {
            str(k): [int(v[0] or 0), int(v[1] or 0)]
            for k, v in fetched.items()
            if isinstance(v, (tuple, list)) and len(v) == 2
        }
        with self._lock:
            self._catalog = models
            self._fetched = self._clock()
            self._save()

    def refresh_in_background(self, fetch: Callable[[], dict]) -> None:
        threading.Thread(
            target=self.refresh, args=(fetch,), name="model-limits", daemon=True
        ).start()


# NVIDIA's list says no size. Its chat models have this or more, and one that has less says so when
# it refuses a request, which counts from then on.
NOT_KNOWN = 128_000


def taken_at_once(provider: Optional[str], model: Optional[str]) -> int:
    """The tokens a model takes at once, for what is made to fit it before the first request
    (memory/host_notes.py). A local model that has not said it yet counts as none: a small one drops
    what does not fit without a word."""
    from minni_code.core.config import user_home_dir

    limits = ModelLimits(user_home_dir())
    known = limits.window(provider, model)
    if known is None and provider == "nvidia":  # OpenRouter's list has many of them
        model = model or default_model(provider)
        known = limits.window("openrouter", model) or limits.window("openrouter", f"{model}:free")
    return known or (0 if provider == "local" else NOT_KNOWN)
