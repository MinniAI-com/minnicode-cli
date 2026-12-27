"""Which model to call, and what to do when it fails: MinniCode's coding plan, run on
the user's machine.

The user's NVIDIA key first when they have one (Nemotron 3.5 Super VL, Nemotron 3.5 Lightning;
no daily cap), then their OpenRouter key (the same two; 50 a day
unfunded) as the backup. NVIDIA leads: it has no daily cap, and one long run can spend
OpenRouter's whole free day. A transient failure moves to the next model; a key-level limit or
a refused key skips the rest of that key's models; anything else stops.

A model on the user's own machine (`Local`) is the whole plan of a local session:
the cloud is reached from one only when the user opted in (`cloud_fallback`), so a session
that promised the code stays on the machine keeps that promise. A cloud session keeps the
local model as its last resort, which also answers when the network is down.
"""

import hashlib
import json
import re
import threading
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Callable, Optional

from minni_code import extensions
from minni_code.core import atomic, filelock
from minni_code.llm import anthropic_api, providers
from minni_code.llm import limits as limits_mod
from minni_code.llm.providers import ANTHROPIC, NVIDIA, OPENROUTER, ProviderSpec
from minni_code.llm.quality import ContentQualityError

if TYPE_CHECKING:  # httpx loads with the first request, not with this module
    import httpx

# Measured on the real loop, one model at a time.
# Nemotron 3.5 Super VL: 12 s, and as many of the audit's tasks solved as Nemotron 3 Ultra.
# Nemotron 3.5 Lightning: 14 s, the smallest, so it is the last. Nemotron 3 Ultra led until
# NVIDIA's free endpoint answered it with HTTP 404 on every call while its catalog still
# lists it. A catalog listing proves nothing: GLM-5.3 and Nemotron 3 Super had died in this chain
# unnoticed, and each one is now called before a release.
NVIDIA_CHAIN = [
    "nvidia/nemotron-3.5-super-vl-120b-a12b",
    "nvidia/nemotron-3.5-lightning-30b-a3b",
]


def nvidia_default() -> str:
    """The model an NVIDIA session starts on: the head of a plugged-in key source's own order when
    it holds the key (extensions.KeySource), else NVIDIA_CHAIN's."""
    source = extensions.keys()
    return (source.nvidia_chain(source.held("nvidia_api_key")) or NVIDIA_CHAIN)[0]


# The same two through OpenRouter. Each answered one tool call, spared the tasks to save the key's
# 50 a day; Nemotron 3.5 Lightning answered the release check's 3 of 3, in 2 s or less. Nemotron 3
# Ultra led here too: NVIDIA is the only host of its free copy, and OpenRouter's status page had it
# up 0% of the day. /model can still pick it.
OPENROUTER_CHAIN = [
    "nvidia/nemotron-3.5-super-vl:free",
    "nvidia/nemotron-3.5-lightning:free",
]
# 410: a provider retired the model, so the next one takes over.
TRANSIENT_STATUSES = {404, 408, 410, 429, 500, 502, 503, 504, 529}

# Every model failed to connect and none answered: the user's network, not a provider.
OFFLINE_MESSAGE = (
    "Cannot reach NVIDIA or OpenRouter. Check your internet connection (or proxy) and try again."
)


def _unreachable() -> tuple:
    import httpx

    return (httpx.ConnectError, httpx.ConnectTimeout)


def _provider_errors() -> tuple:
    """What a provider or the network can raise. Anything else is MinniCode's own fault (a lone
    surrogate in the history failed to encode): no model is to blame and a retry fails the same
    way, so it is permanent and charges no breaker (retried, it cost 30 attempts and ~13
    minutes)."""
    import httpx

    return (providers.ProviderHTTPError, httpx.HTTPError, ContentQualityError)


_KEY_LIMIT_DAY = "free-models-per-day"
_KEY_LIMIT_MINUTE = "free-models-per-min"
# MinniCode Pro's models (llm/pro.py, API contract v1): (id sent to its route, name shown), and the
# one preselected the first time someone picks Pro.
PRO_MODELS = (
    ("moonshotai/kimi-k3.1-pro", "Kimi K3.1 Pro"),
    ("deepseek/deepseek-v4-pro", "DeepSeek V4 Pro"),
    ("deepseek/deepseek-v4.1-flash", "DeepSeek V4.1 Flash"),
)
PRO_DEFAULT = "deepseek/deepseek-v4.1-flash"
# What a session on the person's own Anthropic key starts on (llm/anthropic_api.py).
ANTHROPIC_DEFAULT = anthropic_api.DEFAULT_MODEL
_RESET_RE = re.compile(r"x-ratelimit-reset['\"]?\s*[:=]\s*['\"]?(\d{10,})", re.IGNORECASE)


@dataclass(frozen=True)
class Candidate:
    spec: ProviderSpec
    model: str
    key: str


@dataclass(frozen=True)
class Local:
    """The user's local model server: its port on 127.0.0.1 and the model to run."""

    port: int
    model: str
    cloud_fallback: bool = False

    def candidate(self, model: Optional[str] = None) -> Candidate:
        # The key is never sent (send_key=False); it only names this server to Pace.
        return Candidate(providers.local_spec(self.port), model or self.model, f"local:{self.port}")


# The least context a local model may run with: one MinniCode request is about 6k tokens
# before any conversation. Ollama says the real number (/api/ps); for a server that does not,
# a request it read under half of was cut (characters / 4 is too rough to be stricter).
LOCAL_MIN_CONTEXT = 16_384
LOCAL_CUT_RATIO = 0.5
LOCAL_CUT_MIN_TOKENS = 2_000


# A scheduled run's child: its pinned provider alone, never the other key, never the local model's
# cloud fallback. Set only by the program that starts a child agent.
ONE_PROVIDER_ENV = "MINNI_ONE_PROVIDER"


def pro_plan(model: Optional[str], token: str) -> list[Candidate]:
    """MinniCode Pro (llm/pro.py): the one Pro model the person picked, at LLMService's Pro route,
    never another model behind it. A person paying for a model never has another one answer
    unasked, and the route names no default."""
    from minni_code.llm import pro

    return [Candidate(providers.pro_spec(), model or pro.DEFAULT_MODEL, token)]


def anthropic_plan(model: Optional[str], key: str) -> list[Candidate]:
    """Claude on the person's own Anthropic key: the one model they picked, never another behind
    it, and never behind another: every reply there costs them money."""
    return [Candidate(ANTHROPIC, anthropic_api.full_id(model), key)]


def coding_plan(
    provider: Optional[str],
    model: Optional[str],
    openrouter_key: str,
    nvidia_key: str,
    local: Optional[Local] = None,
    only: bool = False,
) -> list[Candidate]:
    """NVIDIA, then OpenRouter, unless the user picked one: that provider goes first. A model
    they picked leads its provider's chain; a paid OpenRouter model, picked by hand, is tried
    alone. A local session runs on the local model alone unless the user opted in to the cloud;
    any other session keeps the local model last. `only`: the picked provider's chain alone."""
    if provider == "local" and local is not None:
        head = [local.candidate(model)]
        if not local.cloud_fallback or only:
            return head
        return head + coding_plan(None, None, openrouter_key, nvidia_key)
    source = extensions.keys()  # its own key goes only where it says, never to the provider
    groups = []
    if nvidia_key:
        chain = list(source.nvidia_chain(nvidia_key) or NVIDIA_CHAIN)
        if provider == "nvidia" and model:
            chain = [model] + [m for m in chain if m != model]
        nv = source.route(NVIDIA, nvidia_key)
        groups.append(("nvidia", [Candidate(nv, m, nvidia_key) for m in chain]))
    if openrouter_key:
        if provider == "openrouter" and model and not model.endswith(":free"):
            chain = [model]
        else:
            chain = list(OPENROUTER_CHAIN)
            if provider == "openrouter" and model:
                chain = [model] + [m for m in chain if m != model]
        orr = source.route(OPENROUTER, openrouter_key)
        groups.append(("openrouter", [Candidate(orr, m, openrouter_key) for m in chain]))
    if provider in ("nvidia", "openrouter"):
        groups.sort(key=lambda g: g[0] != provider)
        if only:
            return [c for name, cands in groups if name == provider for c in cands]
    tail = [local.candidate()] if local is not None else []
    return [c for _, cands in groups for c in cands] + tail


class Blocked(Exception):
    """Every key is blocked by a limit; retry_after is when the first one clears."""

    def __init__(self, retry_after: float, reason: str, provider: str):
        if reason == "day":
            if provider == "openrouter":
                detail = "daily free request limit on this OpenRouter key spent"
            else:
                detail = f"daily free request limit on this {provider} key spent"
        else:
            detail = "rate limit reached, retrying shortly"
        super().__init__(detail)
        self.retry_after = retry_after
        self.reason = reason
        self.detail = detail


class Failed(Exception):
    """Nothing answered. `detail` uses the same text the backend used to send, so
    MinniCode's retry and hint logic reads it unchanged."""

    def __init__(
        self,
        detail: str,
        retryable: bool,
        offline: bool = False,
        overflow: bool = False,
        context_limit: Optional[int] = None,
        cause: Optional[str] = None,
        retry_after: Optional[float] = None,
        reason: Optional[str] = None,
    ):
        super().__init__(detail)
        self.detail = detail
        self.reason = reason  # the retry line's own words, when the failure has better ones
        self.retryable = retryable
        # The gateway's typed code (timeout, upstream_overloaded, rate_limited, cap_reached,
        # upstream_error) or MinniCode's own (connection, skipped): what the retry line says.
        self.cause = cause
        self.retry_after_s = retry_after  # the gateway's own wait, when it said one
        self.partial: Optional[dict] = None  # the part of a cut answer that came (cut_off)
        self.offline = offline
        self.overflow = overflow  # the request is too long for the model
        self.context_limit = context_limit  # the limit the provider stated, when it did


CREDITS_PAGE = "https://openrouter.ai/settings/credits"
# "billing" may be in a project's name, so a report to Minni must not keep it (reports.py).
# not report words
ANTHROPIC_BILLING_PAGE = "https://platform.claude.com/settings/billing"
ANTHROPIC_NO_CREDIT = (
    "Your Anthropic account has no credit for {model}. Add credit at {page}, or pick another "
    "model with /model (HTTP {status})."
)
ANTHROPIC_OFFLINE = (
    "Cannot reach Anthropic. Check your internet connection (or proxy) and try again."
)
_NO_CREDIT = "credit"  # OpenRouter's words: "Insufficient credits", "requires more credits"


def _no_credit(status: Optional[int], exc: BaseException) -> bool:
    return status == 402 or (status in (400, 403) and _NO_CREDIT in _text_of(exc).lower())


def _refusal(exc: BaseException) -> str:
    """A plugged-in key source's words for an answer of its route that is final, or ""."""
    return extensions.keys().refusal(_status_of(exc), _text_of(exc))


def _failure_text(cand: Candidate, status: Optional[int]) -> str:
    """Names the model as well as the provider: 'openrouter failed' does not say what did."""
    return f"{cand.spec.name} provider error (HTTP {status}) on {cand.model}"


def _status_of(exc: BaseException) -> Optional[int]:
    status = getattr(exc, "status_code", None)
    return status if isinstance(status, int) else None


# Words a stream's own timeouts start with (providers._read_stream, _no_first_data).
_TIMEOUT_WORDS = ("no reply in", "no data for", "the stream ran past")


def timed_out(exc: Optional[BaseException]) -> bool:
    """The model sent nothing in time: httpx's timeout, or one of the stream's own clocks."""
    import httpx

    if exc is None:
        return False
    if isinstance(exc, httpx.TimeoutException):
        return True
    return _status_of(exc) is None and _text_of(exc).startswith(_TIMEOUT_WORDS)


def cause_of(status: Optional[int], exc: Optional[BaseException]) -> str:
    """What really went wrong, in the gateway's typed codes (LLMService's error codes):
    its own `code` when it sent one, else read from the status or the exception."""
    code = getattr(exc, "code", None)
    if isinstance(code, str) and code:
        return code
    if isinstance(exc, ContentQualityError):
        return "quality"
    if isinstance(exc, providers.CutOff):
        return "cut_off"
    if status is None:
        return "timeout" if timed_out(exc) else "connection"
    if status == 429:
        return "rate_limited"
    if status in (503, 529):
        return "upstream_overloaded"
    return "upstream_error"


def failure_detail(cand: Candidate, status: Optional[int], exc: Optional[BaseException]) -> str:
    """The failure as it happened: the real HTTP status in the "<provider> provider error
    (HTTP n) on <model>" shape the loop reads, and a timeout or a broken connection in words.
    Never an invented status (a 90 s timeout is not an HTTP 503)."""
    import httpx

    if cand.spec.name == "pro" and exc is not None:
        from minni_code.llm import pro

        if said := pro.failed_text(_text_of(exc), cand.model):
            return said
    if status is not None:
        return _failure_text(cand, status)
    if timed_out(exc):
        if isinstance(exc, httpx.TimeoutException):
            seconds = cand.spec.read_timeout or providers.UPSTREAM_TIMEOUT_S
            said = f"nothing for {seconds:.0f} s"
        else:
            said = _text_of(exc)
        return f"{cand.spec.name}: no reply from {cand.model} ({said}, timed out)"
    if isinstance(exc, ContentQualityError):
        return f"{cand.spec.name}: {cand.model}'s reply could not be used ({exc})"
    if isinstance(exc, providers.CutOff):
        return f"{cand.spec.name}: {cand.model}'s answer broke off before its end"
    kind = type(exc).__name__ if exc is not None else "no answer"
    return f"{cand.spec.name}: the connection to {cand.model} failed ({kind})"


def failure_words(exc: BaseException) -> str:
    """What made a breaker open, for the person: "a timeout", "an HTTP 503 error"."""
    status = _status_of(exc)
    if isinstance(exc, ContentQualityError):
        return "a reply that repeated itself"
    if isinstance(exc, providers.CutOff):
        return "an answer that broke off"
    if status is None:
        return "a timeout" if timed_out(exc) else "a failed connection"
    return f"an HTTP {status} error"


def _seconds_to_utc_midnight(now: float) -> float:
    return 86_400.0 - (now % 86_400.0)


# What LLMService's gateway says:
# a 429 "nvidia rate-limited <model>; retry after Ns" is the provider limiting that one model;
# "the free models' per-minute limit is reached; retry after Ns" is Minni's own limit on the
# key; a 503 "<model> paused for Ns after repeated provider errors" is its circuit breaker
# holding that one model. Each carries Retry-After (read as the key's limit, one model's 429
# would skip every NVIDIA model).
_MODEL_LIMITED = "rate-limited"
_MINNI_LIMIT = "the free models'"
_PAUSED_RE = re.compile(r"paused for (\d+)\s*s\b", re.IGNORECASE)
_RETRY_TEXT_RE = re.compile(r"retry after (\d+)\s*s\b", re.IGNORECASE)


def _retry_after(exc: BaseException, default: float) -> float:
    """Seconds from a Retry-After header, else "retry after Ns" in the text, else `default`."""
    headers = getattr(exc, "headers", None) or {}
    raw = headers.get("Retry-After") if hasattr(headers, "get") else None
    if raw is None:
        match = _RETRY_TEXT_RE.search(_text_of(exc))
        raw = match.group(1) if match else None
    try:
        return max(1.0, float(raw))
    except (TypeError, ValueError):
        return default


def model_held(exc: BaseException) -> Optional[float]:
    """Seconds one model is held, not the key: the provider rate-limited it (429), or
    LLMService paused it after repeated provider errors (503). None for anything else."""
    status, text = _status_of(exc), _text_of(exc)
    if status == 429 and _MODEL_LIMITED in text.lower():
        return _retry_after(exc, 60.0)
    if status == 503:
        match = _PAUSED_RE.search(text)
        if match:
            return _retry_after(exc, float(match.group(1)))
    return None


# NVIDIA's words for a model it has taken out of service, a 400 on NVIDIA and on OpenRouter's
# NVIDIA endpoint alike; LLMService answers it as a 503 with the
# code model_down.
_MODEL_DOWN = "degraded function cannot be invoked"


def model_down(exc: Optional[BaseException]) -> bool:
    """Its provider took the model out of service: the model is down, not the request wrong."""
    if exc is None:
        return False
    if getattr(exc, "code", None) == "model_down":
        return True
    return _status_of(exc) == 400 and _MODEL_DOWN in _text_of(exc).lower()


def key_limit(cand: Candidate, exc: BaseException, now: float) -> Optional[tuple[float, str]]:
    """(retry_after, "day"|"minute") when the 429 is the key's limit, not one busy
    model. OpenRouter names its key bucket; LLMService names Minni's own limit; NVIDIA paces
    the whole account, except a 429 LLMService says NVIDIA gave one model (`model_held`)."""
    if _status_of(exc) != 429 or model_held(exc) is not None:
        return None
    text = str(getattr(exc, "text", "") or exc)
    lowered = text.lower()
    if _MINNI_LIMIT in lowered:
        if "daily" in lowered:
            return _retry_after(exc, _seconds_to_utc_midnight(now)), "day"
        return _retry_after(exc, 60.0), "minute"
    if cand.spec.name == "nvidia":
        return _retry_after(exc, 60.0), "minute"
    if _KEY_LIMIT_DAY in lowered:
        reason = "day"
    elif _KEY_LIMIT_MINUTE in lowered:
        reason = "minute"
    else:
        return None
    headers = getattr(exc, "headers", None) or {}
    raw = headers.get("X-RateLimit-Reset") if hasattr(headers, "get") else None
    if raw is None:
        match = _RESET_RE.search(text)
        raw = match.group(1) if match else None
    try:
        reset = float(raw)
        return max(0.0, (reset / 1000.0 if reset > 1e11 else reset) - now), reason
    except (TypeError, ValueError):
        return (_seconds_to_utc_midnight(now) if reason == "day" else 60.0), reason


# A failure that came only after this long (no reply, a timeout, the gateway's 503 after its own
# 120 s) opens the model's breaker at once, for DEAD_OPEN_S: three of them never fall inside 60 s,
# so a dead model would cost every turn another long wait.
SLOW_FAILURE_S = 45.0
DEAD_OPEN_S = 600.0

# The model the person picked, busy for a moment (NVIDIA's 529 "overloaded", or LLMService's 503
# carrying it), is asked once more after BUSY_RETRY_S before the plan falls back (NVIDIA's Kimi
# K3.1 Pro answered 2 of 5 quick calls, each 529 in under a second, and without the retry the
# first one sent every reply to Nemotron).
BUSY_STATUSES = (503, 529)
BUSY_RETRY_S = 4.0


def busy_status(exc: BaseException) -> Optional[int]:
    """The provider's own status: LLMService answers 503 for NVIDIA's 529."""
    status = _status_of(exc)
    if status == 503 and "(HTTP 529)" in _text_of(exc):
        return 529
    return status


def passed_over_text(status: Optional[int], exc: Optional[BaseException] = None) -> str:
    """Why the requested model did not answer, for the one-line note under a reply. With the
    failure itself, whose limit it was (LLMService's words, `model_held`, `_MINNI_LIMIT`)."""
    text = _text_of(exc).lower() if exc is not None else ""
    if model_down(exc):
        return f"was taken down by its provider (HTTP {status})"
    if status == 429 and _MODEL_LIMITED in text:
        who = re.findall(r"([a-z]+) " + _MODEL_LIMITED, text)  # "nvidia rate-limited <model>"
        name = {"nvidia": "NVIDIA", "openrouter": "OpenRouter"}.get(who[-1] if who else "")
        return f"was rate-limited by {name or 'its provider'} (HTTP 429)"
    if status == 429 and _MINNI_LIMIT in text:
        per = "daily" if "daily" in text else "per-minute"
        return f"hit Minni's {per} free-model limit (HTTP 429)"
    if status == 503 and exc is not None and _PAUSED_RE.search(_text_of(exc)):
        wait = _PAUSED_RE.search(_text_of(exc)).group(1)
        # Who paused it is said, so the note does not name the provider for what LLMService
        # did.
        return (
            f"was paused for {wait}s by Minni's LLMService after the provider's repeated "
            "errors (HTTP 503)"
        )
    if status == 529:
        return "was overloaded (HTTP 529)"
    if status in (502, 503, 504):
        if getattr(exc, "code", None) == "upstream_error":
            # LLMService's own word: the provider failed, which is not busy (a model id NVIDIA
            # does not serve comes back as 503 upstream_error).
            return f"failed at its provider (HTTP {status})"
        return f"was busy (HTTP {status})"
    if status == 429:
        return "hit a rate limit (HTTP 429)"
    if status in (404, 410):
        return f"is not served now (HTTP {status})"
    if status is None:
        return "did not answer"
    return f"failed (HTTP {status})"


class Breaker:
    """Per-model circuit breaker for this process: 3 failures in 60 s opens it for
    120 s, then one half-open probe. `trip` opens it at once (a slow failure)."""

    def __init__(self, clock: Callable[[], float] = time.time):
        self._clock = clock
        self._lock = threading.Lock()
        self._state: dict[str, dict] = {}

    def is_open(self, model: str) -> bool:
        with self._lock:
            st = self._state.get(model)
            if not st or st.get("opened_at") is None:
                return False
            if self._clock() - st["opened_at"] >= st.get("open_for", 120.0):
                st["opened_at"] = None  # half-open: let one call through
                return False
            return True

    def seconds_left(self, model: str) -> float:
        """How long `model` is still skipped, 0 when it is not; changes nothing."""
        with self._lock:
            st = self._state.get(model)
            if not st or st.get("opened_at") is None:
                return 0.0
            return max(0.0, st["opened_at"] + st.get("open_for", 120.0) - self._clock())

    def record_failure(self, model: str, exc: Optional[BaseException] = None) -> None:
        now = self._clock()
        with self._lock:
            st = self._state.setdefault(model, {"failures": [], "opened_at": None})
            st["failures"] = [t for t in st["failures"] if now - t <= 60.0] + [now]
            if len(st["failures"]) >= 3:
                st["opened_at"] = now
                st["open_for"] = 120.0
                st["counted"] = True
                last = f", the last {failure_words(exc)}" if exc is not None else ""
                st["why"] = f"3 failures in a minute{last}"

    def trip(self, model: str, seconds: float = DEAD_OPEN_S, why: str = "a slow failure") -> None:
        """Open `model`'s breaker now, for `seconds`: it took a long wait to fail."""
        with self._lock:
            st = self._state.setdefault(model, {"failures": [], "opened_at": None})
            st["opened_at"] = self._clock()
            st["open_for"] = seconds
            st["counted"] = False
            st["why"] = why

    def ask_anyway(self, model: str) -> bool:
        """End the pause of a model that quick failures were counted against. Not one that `trip`
        set: its provider said how long, or it fails only after a long wait."""
        with self._lock:
            st = self._state.get(model) or {}
            if st.get("opened_at") is None or not st.get("counted"):
                return False
            st["opened_at"] = None
            return True

    def why(self, model: str) -> str:
        """What opened `model`'s breaker, in words ("a timeout", "3 failures in a minute")."""
        with self._lock:
            return str((self._state.get(model) or {}).get("why") or "repeated failures")

    def record_ok(self, model: str) -> None:
        with self._lock:
            self._state.pop(model, None)


def _slot(cand: Candidate) -> tuple:
    """What a limit or a block belongs to: the key on its provider. A key source's one key may
    stand for both NVIDIA and OpenRouter, and each still has its own limits (keyed by the key
    alone, one NVIDIA 429 would skip the whole OpenRouter chain)."""
    return (cand.spec.name, cand.key)


def _paced(cand: Candidate) -> bool:
    """OpenRouter's per-minute limit is on its `:free` models. A paid one is limited only by
    OpenRouter's own capacity, so a funded key is not held to 20 a minute
    on this computer; a 429 from OpenRouter is still retried. Anthropic's limits are the
    account's own, and its 429 says how long to wait."""
    model = cand.model or ""
    if cand.spec.name == ANTHROPIC.name:
        return False
    return not (cand.spec.name == OPENROUTER.name and model and not model.endswith(":free"))


class Pace:
    """Keeps each key under its provider's per-minute limit, so a busy session waits
    a moment instead of collecting 429s.

    With a `path`, the last minute's request times live in a small file under the user's
    MinniCode home, behind a file lock, so every MinniCode process on the machine (the terminal,
    each app session) paces the same key together. The file holds a short fingerprint of a
    key, never the key. A file that cannot be read or written falls back to this process's own
    memory: pacing is a courtesy and never stops a turn."""

    def __init__(self, clock: Callable[[], float] = time.time, path: Optional[Path] = None):
        self._clock = clock
        self._lock = threading.Lock()
        self._hits: dict[tuple, list[float]] = {}
        self._path = Path(path) if path else None

    @staticmethod
    def _fingerprint(cand: Candidate) -> str:
        name, key = _slot(cand)
        return hashlib.sha256(f"{name}:{key}".encode("utf-8")).hexdigest()[:12]

    def _shared(self) -> dict:
        return self._read_shared() or {}

    def _read_shared(self) -> Optional[dict]:
        """The shared file's hits, or None when it cannot be read."""
        try:
            data = json.loads(self._path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        return data if isinstance(data, dict) else None

    def _recent(self, hits, now: float) -> list:
        return [t for t in hits if isinstance(t, (int, float)) and -60.0 < now - t < 60.0]

    def wait_needed(self, cand: Candidate) -> float:
        if not _paced(cand):
            return 0.0
        now = self._clock()
        with self._lock:
            hits = self._recent(self._hits.get(_slot(cand), []), now)
            if self._path is not None:
                try:
                    with filelock.locked(self._path, timeout=2.0):
                        shared = self._read_shared()
                    # The file holds every process's hits, this one's included, so when it
                    # reads it alone is the count. A set of both would merge two requests made
                    # in the same clock tick into one and let a key go over.
                    # If a write of this process's failed, its memory holds more: the longer wins.
                    if shared is not None:
                        mine = self._fingerprint(cand)
                        found = sorted(self._recent(shared.get(mine, []), now))
                        hits = found if len(found) >= len(hits) else hits
                except OSError:
                    pass
            self._hits[_slot(cand)] = hits
            if len(hits) < cand.spec.rpm:
                return 0.0
            return max(0.0, 60.0 - (now - hits[0]))

    def record(self, cand: Candidate) -> None:
        if not _paced(cand):
            return  # a paid model's request takes nothing from the free models' minute
        now = self._clock()
        with self._lock:
            self._hits.setdefault(_slot(cand), []).append(now)
            if self._path is None:
                return
            try:
                with filelock.locked(self._path, timeout=2.0):
                    data = self._shared()
                    mine = self._fingerprint(cand)
                    data = {k: self._recent(v, now) for k, v in data.items() if isinstance(v, list)}
                    data[mine] = [*self._recent(data.get(mine, []), now), now]
                    self._path.parent.mkdir(parents=True, exist_ok=True)
                    atomic.write_text(self._path, json.dumps(data))
            except OSError:
                pass


class _Attempts:
    def __init__(self, runner: "Runner"):
        self.runner = runner
        self.blocked_keys: set = set()
        self.blocks: dict = {}  # _slot -> (retry_after, reason, provider)
        self.rejected: Optional[tuple[ProviderSpec, int]] = None
        # (candidate, real status or None, the exception): what the last real failure was.
        self.last_failure: Optional[tuple] = None
        # Models skipped before any request, their breaker open: said so when nothing was sent.
        self.skipped: list = []
        # A model that could not even be connected to is held here, not charged to its
        # breaker yet: if nothing in the walk answered, the network is down, and opening
        # every breaker would skip every model for two minutes after it comes back.
        self.unreachable: list = []
        self.unreachable_exc: dict = {}  # model -> its connection error, for the pause's words
        self.answered = False
        self.alone = False  # the plan has one model
        self.requested: Optional[str] = None  # the plan's first model, the one asked for
        self.requested_status: Optional[int] = None
        self.requested_exc: Optional[BaseException] = None
        self.requested_failed = False

    def charge(self, model: str, exc: Optional[BaseException] = None) -> None:
        """Count a failure against the model, never against a plan's only one: with nothing else to
        ask, a pause only makes the person wait (15 s without a network cost them 132 s)."""
        if not self.alone:
            self.runner.breaker.record_failure(model, exc)

    def _charge_unreachable(self) -> None:
        for cand in self.unreachable:
            self.charge(cand.model, self.unreachable_exc.get(cand.model))
        self.unreachable = []

    def skip(self, cand: Candidate) -> bool:
        if _slot(cand) in self.blocked_keys:
            return True
        if self.runner.breaker.is_open(cand.model):
            self.skipped.append(cand)
            self.runner.log_skip(cand, self.requested, "breaker_open")
            return True
        wait = self.runner.pace.wait_needed(cand)
        if wait > 0:
            self._block(cand, wait, "minute")
            return True
        return False

    def _block(self, cand: Candidate, retry_after: float, reason: str) -> None:
        self.blocked_keys.add(_slot(cand))
        current = self.blocks.get(_slot(cand))
        if current is None or (reason == "day" and current[1] != "day"):
            self.blocks[_slot(cand)] = (retry_after, reason, cand.spec.name)

    def failed(self, cand: Candidate, exc: BaseException) -> bool:
        """True: try the next candidate. False: a permanent error, stop now."""
        if cand.model == self.requested and not self.requested_failed:
            self.requested_failed = True
            self.requested_status = None if isinstance(exc, _unreachable()) else busy_status(exc)
            self.requested_exc = exc
        if isinstance(exc, _unreachable()):
            if self.answered:
                self.charge(cand.model)
            else:
                self.unreachable.append(cand)
                self.unreachable_exc[cand.model] = exc
            if cand.spec.name != "local":
                # A local server that is down, last in a cloud chain, hid the cloud's own
                # failure: a spent OpenRouter day read as a retryable local error.
                self.last_failure = (cand, None, exc)
            return True
        self.answered = True
        if self.unreachable:
            self._charge_unreachable()  # a host answered, so those were real failures
        if cand.spec.name == "pro" and _status_of(exc) != 401:
            # Pro has one model and no other key: permanent() says what the route answered
            # (a limit, the concurrency cap, a model not in Pro) in Pro's own words.
            self.last_failure = (cand, _status_of(exc), exc)
            return False
        if limits_mod.looks_like_overflow(_text_of(exc)):
            return False  # too long for this model: permanent() says so, no other model tried
        if cand.spec.name == "local" and _status_of(exc) == 404:
            return False  # the server does not have that model: permanent() names the fix
        held = model_held(exc)
        if held is not None:
            # One model held (its provider's 429, or LLMService's pause): skip it for that
            # long, and the plan's next model, on the same key too, is tried now.
            why = "it " + passed_over_text(_status_of(exc), exc)
            self.runner.breaker.trip(cand.model, held, why=why)
            self.last_failure = (cand, _status_of(exc), exc)
            return True
        if model_down(exc):
            # Asking it again cannot help: skip it for DEAD_OPEN_S, and try the next model now.
            if not self.alone:
                self.runner.breaker.trip(cand.model, DEAD_OPEN_S, why="its provider took it down")
            self.last_failure = (cand, _status_of(exc), exc)
            return True
        limited = key_limit(cand, exc, self.runner.clock())
        if limited is not None:
            self._block(cand, *limited)
            return True
        status = _status_of(exc)
        if _no_credit(status, exc) or _refusal(exc):
            return False  # nothing to wait for: permanent() says so
        if status in (401, 403):
            self.blocked_keys.add(_slot(cand))
            self.rejected = (cand.spec, status)
            return True
        if status is None or status in TRANSIENT_STATUSES:
            if status != 429:  # one busy model is not the model's health
                self.charge(cand.model, exc)
            self.last_failure = (cand, status, exc)
            return True
        return False

    def succeeded(self, cand: Candidate, payload: dict) -> None:
        self.answered = True
        self._charge_unreachable()
        self.runner.breaker.record_ok(cand.model)
        payload["provider"] = cand.spec.name
        payload["model"] = cand.model
        if self.requested_failed and cand.model != self.requested:
            payload["passed_over"] = passed_over_text(self.requested_status, self.requested_exc)
        if self.requested and not _same_model(cand.model, self.requested):
            self.runner.stood_in = {self.requested: cand.model}

    def final(self) -> Exception:
        if self.rejected is not None:
            spec, status = self.rejected
            if spec.name == "pro":
                from minni_code.llm import pro

                # The access token was refused: DirectClient asks for a new one once.
                return Failed(pro.SIGNED_OUT, retryable=False, cause="signed_out")
            return Failed(
                f"{spec.label} rejected your key (HTTP {status}). Check it at "
                f"{spec.keys_page} and update it in /settings.",
                retryable=False,
            )
        if self.unreachable and not self.answered and not self.skipped:
            if all(c.spec.name == "local" for c in self.unreachable):
                # The user's own server is not running: retrying for a minute will not start it.
                return Failed(local_down_message(self.unreachable[0].spec), retryable=False)
            if all(c.spec.name == ANTHROPIC.name for c in self.unreachable):
                said = "no connection to Anthropic"
                return Failed(ANTHROPIC_OFFLINE, retryable=True, offline=True, reason=said)
            return Failed(OFFLINE_MESSAGE, retryable=True, offline=True)
        if self.last_failure is not None:
            cand, status, exc = self.last_failure
            return Failed(
                failure_detail(cand, status, exc),
                retryable=cause_of(status, exc) != "cap_reached",
                cause=cause_of(status, exc),
                retry_after=getattr(exc, "retry_after_s", None),
            )
        if self.blocks:
            retry_after, reason, provider = min(self.blocks.values(), key=lambda b: b[0])
            return Blocked(retry_after, reason, provider)
        if self.skipped:
            # Every model is paused: nothing was sent. The client waits until the first pause
            # ends and then really asks (or stops with this text when that is too far off),
            # never a retry that skips again at once.
            left = min(self.runner.breaker.seconds_left(c.model) for c in self.skipped)
            return Failed(
                self._nothing_sent(), retryable=True, cause="paused", retry_after=max(1.0, left)
            )
        return Failed(self._nothing_sent(), retryable=False, cause="skipped")

    def _nothing_sent(self) -> str:
        """Every model was skipped before a request: which one, for how long and why, never an
        HTTP status no server sent."""
        if not self.skipped:
            return "Nothing was sent: no model in the plan could be asked."
        breaker = self.runner.breaker
        cand = min(self.skipped, key=lambda c: breaker.seconds_left(c.model))
        left = max(1, round(breaker.seconds_left(cand.model)))
        wait = f"{left} s" if left < 120 else f"{round(left / 60)} min"
        more = f" (and {len(self.skipped) - 1} more)" if len(self.skipped) > 1 else ""
        return (
            f"Nothing was sent: {cand.model}{more} is paused for {wait} more after "
            f"{breaker.why(cand.model)}. Wait and send again, or pick another model with /model."
        )


def _text_of(exc: BaseException) -> str:
    return str(getattr(exc, "text", "") or "")


def _provider_message(text: str) -> str:
    """The provider's own explanation, one line, short: its JSON error message when there is
    one, else the raw text."""
    try:
        data = json.loads(text)
        err = data.get("error", data) if isinstance(data, dict) else {}
        # OpenAI-style {"error": {"message"}}; LLMService's gateway (FastAPI) sends {"detail"}.
        message = (err.get("message") or err.get("detail")) if isinstance(err, dict) else None
        text = str(message or text)
    except ValueError:
        pass
    return " ".join(text.split())[:300]


def permanent(cand: Candidate, exc: BaseException, limits=None) -> Failed:
    status = _status_of(exc)
    text = _text_of(exc)
    if cand.spec.name == "pro":
        from minni_code.llm import pro

        found = pro.failure(status, text, cand.model, getattr(exc, "retry_after_s", None))
        if found is not None:
            words, retryable, cause, wait = found
            reason = (pro.said(text) or pro.BUSY_REASON) if cause == "rate_limited" else None
            return Failed(words, retryable=retryable, cause=cause, retry_after=wait, reason=reason)
        if status is None or status in TRANSIENT_STATUSES:
            return Failed(
                failure_detail(cand, status, exc),
                retryable=True,
                cause=cause_of(status, exc),
                retry_after=getattr(exc, "retry_after_s", None),
            )
    if limits_mod.looks_like_overflow(text):
        # Before 0.8.5 only the status survived, so "too long" read as a bare HTTP 400.
        limit = limits_mod.parse_limit(text)
        if limits is not None and limit:
            limits.learn(cand.spec.name, cand.model, limit)
        return Failed(
            f"{cand.spec.name} provider error (HTTP {status or 400}): "
            f"too long for {cand.model}: {_provider_message(text)}",
            retryable=False,
            overflow=True,
            context_limit=limit,
        )
    if refusal := _refusal(exc):
        return Failed(refusal, retryable=False)
    if cand.spec.name == ANTHROPIC.name and _no_credit(status, exc):
        words = ANTHROPIC_NO_CREDIT.format(
            model=cand.model, page=ANTHROPIC_BILLING_PAGE, status=status
        )
        return Failed(words, retryable=False)
    if cand.spec.name != "pro" and _no_credit(status, exc):
        # A paid model on a key with no credit says so plainly. Nothing else is tried: the free
        # chain would answer on another model than the one picked.
        where = f"your OpenRouter key has no credit for it. Add credit at {CREDITS_PAGE}"
        if cand.spec.route == "gateway":
            where = extensions.keys().no_credit or where
        return Failed(
            f"{cand.model} is a paid model, and {where}, or pick a free model with /model "
            f"(HTTP {status}).",
            retryable=False,
        )
    if cand.spec.name == "local" and status == 404:
        return Failed(
            f"Your local model server at {cand.spec.keys_page} does not have {cand.model}. "
            f"Download it there (Ollama: ollama pull {cand.model}), or pick one it has in "
            "/settings (Local model).",
            retryable=False,
        )
    # The provider's reason, not only the status (a bare "HTTP 400" hides that the gateway
    # refused the model's name).
    reason = _provider_message(text)
    return Failed(_failure_text(cand, status) + (f": {reason}" if reason else ""), retryable=False)


def local_failure(cand: Candidate, exc: BaseException) -> Failed:
    return Failed(
        f"MinniCode could not send the request to {cand.spec.label} "
        f"({type(exc).__name__}: {str(exc)[:200]}). Nothing was retried.",
        retryable=False,
    )


def local_down_message(spec: ProviderSpec) -> str:
    return (
        f"Cannot reach your local model server at {spec.keys_page}. Start it (Ollama: "
        "ollama serve; LM Studio: start its local server) and try again, or switch with "
        "/provider."
    )


def local_context_too_small(length: int) -> Failed:
    return Failed(
        f"Your local model server runs this model with {length:,} tokens of context, and "
        f"MinniCode needs at least {LOCAL_MIN_CONTEXT:,}: what does not fit is dropped without "
        "an error, so the model loses MinniCode's instructions or your conversation. Raise it to "
        "32k or more (Ollama: set OLLAMA_CONTEXT_LENGTH=32768 and restart it, or use the context "
        "slider in its app; LM Studio: the model's Context Length setting) and try again.",
        retryable=False,
    )


def check_local_cut(cand: Candidate, call: dict, payload: dict) -> None:
    """For a server that does not say its context length: raise Failed when it read far fewer
    tokens than the request holds, so it cut the prompt."""
    read = ((payload or {}).get("usage") or {}).get("input_tokens") or 0
    size = providers.estimate_tokens(call.get("messages"), call.get("tools"))
    if not read or size < LOCAL_CUT_MIN_TOKENS or read >= size * LOCAL_CUT_RATIO:
        return
    raise Failed(
        f"Your local model server read only {read:,} tokens of this request's {size:,} or so: "
        "its context length is too small, so it dropped part of it. Raise it to 32k or more "
        "(Ollama: set OLLAMA_CONTEXT_LENGTH=32768 and restart it; LM Studio: the model's "
        "Context Length setting) and try again.",
        retryable=False,
    )


STAND_IN_NOTE = (
    "(MinniCode: {asked} did not answer, so {model} is answering in its place. If you say "
    "which model is answering, say {model}.)"
)


# The picked model answering again after a stand-in (without it, a model answered a greeting
# with "I am currently running on nvidia/nemotron-3.5-super-vl:free", read from the stand-in's
# own words in the history).
BACK_NOTE = (
    "(MinniCode: you are {asked}, the model the person picked, and you are answering now. "
    "Earlier replies here from {other} stood in for you while you did not answer. If you say "
    "which model is answering, say {asked}.)"
)


def _same_model(a: str, b: str) -> bool:
    return a.removesuffix(":free") == b.removesuffix(":free")


def stand_in_call(
    call: dict, asked: Candidate, cand: Candidate, stood_in: Optional[str] = None
) -> dict:
    """The call as a fallback model gets it: told, in the system message, that it answers for
    the model the plan led with. Without it a stand-in read "Switched to <model>" and said it
    was that model (Nemotron 3.5 Super VL has answered as a model that never replied). History
    is not changed, only this request; the same model on another provider is no stand-in.
    `stood_in`: the model that last answered in the picked one's place this session; the
    picked model, answering again, is told it is back (BACK_NOTE).

    The system message, not the last message: appended to a list_models result, Mistral Large 4
    called the note "just text in the tool result, not a fact" and said it was Nemotron 3
    Ultra. Models are taught to distrust tool output; the system message is MinniCode's own
    voice. With no system message, the last message as before."""
    messages = call.get("messages")
    if not messages:
        return call
    if _same_model(asked.model, cand.model):
        if not stood_in or _same_model(stood_in, asked.model):
            return call
        note = BACK_NOTE.format(asked=asked.model, other=stood_in)
    else:
        note = STAND_IN_NOTE.format(asked=asked.model, model=cand.model)
    first = messages[0]
    if first.get("role") == "system" and isinstance(first.get("content"), str):
        head = {**first, "content": f"{first['content']}\n\n{note}"}
        return {**call, "messages": [head, *messages[1:]]}
    last = messages[-1]
    if last.get("role") in ("user", "tool") and isinstance(last.get("content"), str):
        tail = [{**last, "content": f"{last['content']}\n\n{note}"}]
        return {**call, "messages": [*messages[:-1], *tail]}
    return {**call, "messages": [*messages, {"role": "user", "content": note}]}


class Runner:
    """Runs a plan against the providers. One per session: the breaker and the
    pace remember across turns."""

    def __init__(
        self,
        http: "httpx.Client",
        clock: Callable[[], float] = time.time,
        limits=None,
        pace_path: Optional[Path] = None,
    ):
        self.http = http
        self.clock = clock
        self.breaker = Breaker(clock)
        self.pace = Pace(clock, pace_path)
        self.limits = limits  # llm/limits.ModelLimits, or None
        self.sleep: Callable[[float], None] = time.sleep  # tests replace it
        # The picked model -> the model that last answered in its place, for BACK_NOTE. Kept
        # while it stays the pick: the stand-in's words stay in the conversation.
        self.stood_in: dict = {}
        # (server, model) -> the context length a local server reported, None when it does not.
        self._local_context: dict = {}

    def _check_local(self, cand: Candidate, call: dict, payload: dict) -> None:
        """After a local reply: is the model's context big enough? Asked once per model."""
        if cand.spec.name != "local":
            return
        key = (cand.spec.base_url, cand.model)
        if key not in self._local_context:
            length = providers.local_context_length(self.http, cand.spec, cand.model)
            self._local_context[key] = length
            if length and self.limits is not None:
                self.limits.learn("local", cand.model, length)
        length = self._local_context[key]
        if length and length < LOCAL_MIN_CONTEXT:
            del self._local_context[key]  # asked again next time: the user may have raised it
            raise local_context_too_small(length)
        if not length:
            check_local_cut(cand, call, payload)

    def _call_for(self, cand: Candidate, call: dict) -> dict:
        """The call with max_tokens capped to this model's catalog reply limit, when lower."""
        cap = self.limits.max_output(cand.spec.name, cand.model) if self.limits else None
        if cap and isinstance(call.get("max_tokens"), int) and cap < call["max_tokens"]:
            return {**call, "max_tokens": cap}
        return call

    def _busy_again(self, plan: list, cand: Candidate, began: float, exc: BaseException) -> bool:
        """The picked model was busy for a moment: wait BUSY_RETRY_S and ask it once more."""
        if cand is not plan[0] or cand.spec.name == "local" or model_held(exc) is not None:
            return False  # a paused model answers the same in 4 s: its Retry-After says when
        if _refusal(exc):
            return False
        if busy_status(exc) not in BUSY_STATUSES or self.clock() - began >= SLOW_FAILURE_S:
            return False
        self.sleep(BUSY_RETRY_S)
        return True

    def _stood_in_for(self, plan: list[Candidate]) -> Optional[str]:
        """The model that stood in for the plan's first, forgotten once another is picked."""
        asked = plan[0].model if plan else None
        self.stood_in = {k: v for k, v in self.stood_in.items() if k == asked}
        return self.stood_in.get(asked) if asked else None

    def _tries(self, plan: list[Candidate]):
        """Each candidate once; the first a second time when `_busy_again` says so."""
        for cand in plan:
            yield cand, True
            if cand is plan[0]:
                yield cand, False

    def _begin(self, plan: list[Candidate]) -> _Attempts:
        attempts = _Attempts(self)
        attempts.requested = plan[0].model if plan else None
        attempts.alone = len({c.model for c in plan}) == 1
        paused = sorted(plan, key=lambda c: self.breaker.seconds_left(c.model))
        if plan and self.breaker.seconds_left(paused[0].model) > 0:
            # Every model is paused, so nothing else could answer: of those that quick failures
            # were counted against, the one paused longest ago is asked again. The next time it
            # is another one, and the client spaces the requests.
            next((c for c in paused if self.breaker.ask_anyway(c.model)), None)
        return attempts

    def turn(self, plan: list[Candidate], **call) -> dict:
        attempts = self._begin(plan)
        retry = False
        for cand, first in self._tries(plan):
            if not first and not retry:
                continue
            if first and attempts.skip(cand):
                continue
            self.pace.record(cand)
            began = self.clock()
            request_id = uuid.uuid4().hex
            try:
                result = providers.complete(
                    self.http,
                    cand.spec,
                    cand.key,
                    cand.model,
                    request_id=request_id,
                    **self._call_for(
                        cand, stand_in_call(call, plan[0], cand, self._stood_in_for(plan))
                    ),
                )
            except Failed:
                raise  # already in the person's words (Claude declined the request)
            except _provider_errors() as e:
                self.log_attempt(cand, plan, began, request_id, exc=e)
                retry = first and self._busy_again(plan, cand, began, e)
                if retry:
                    continue
                self._trip_if_slow(plan, cand, began, e)
                if attempts.failed(cand, e):
                    continue
                raise permanent(cand, e, self.limits) from e
            except Exception as e:
                raise local_failure(cand, e) from e
            self._check_local(cand, call, result)
            attempts.succeeded(cand, result)
            self.log_attempt(cand, plan, began, request_id, payload=result)
            return result
        raise attempts.final()

    def stream(self, plan: list[Candidate], **call):
        """Falls back only before anything was sent on; after the first event a
        failure is final for this attempt (the client retries the whole turn)."""
        attempts = self._begin(plan)
        retry = False
        for cand, first in self._tries(plan):
            if not first and not retry:
                continue
            if first and attempts.skip(cand):
                continue
            self.pace.record(cand)
            forwarded = False
            began = self.clock()
            request_id = uuid.uuid4().hex
            try:
                for event_type, payload in providers.stream(
                    self.http,
                    cand.spec,
                    cand.key,
                    cand.model,
                    request_id=request_id,
                    **self._call_for(
                        cand, stand_in_call(call, plan[0], cand, self._stood_in_for(plan))
                    ),
                ):
                    forwarded = True
                    if event_type == "done":
                        self._check_local(cand, call, payload)
                        attempts.succeeded(cand, payload)
                        self.log_attempt(cand, plan, began, request_id, payload=payload)
                    yield (event_type, payload)
                return
            except Failed:
                raise
            except _provider_errors() as e:
                self.log_attempt(cand, plan, began, request_id, exc=e, received=forwarded)
                if forwarded:
                    status = _status_of(e)
                    if status is None or status in TRANSIENT_STATUSES:
                        attempts.charge(cand.model, e)
                    failed = Failed(
                        failure_detail(cand, status, e),
                        retryable=status is None or status in TRANSIENT_STATUSES,
                        cause=cause_of(status, e),
                    )
                    part = getattr(e, "reply", None)
                    if part:
                        failed.partial = {**part, "provider": cand.spec.name, "model": cand.model}
                    raise failed from e
                retry = first and self._busy_again(plan, cand, began, e)
                if retry:
                    continue
                self._trip_if_slow(plan, cand, began, e)
                if attempts.failed(cand, e):
                    continue
                raise permanent(cand, e, self.limits) from e
            except Exception as e:
                raise local_failure(cand, e) from e
        raise attempts.final()

    def log_attempt(
        self,
        cand: Candidate,
        plan: list,
        began: float,
        request_id: str,
        payload: Optional[dict] = None,
        exc: Optional[BaseException] = None,
        received: bool = False,
    ) -> None:
        """One line per request in the event log (kind `call_attempt`): what was asked, what
        answered, how it ended and how long it took; names and numbers only, never a prompt, a
        reply or a key, so a "provider busy" has evidence behind it."""
        from minni_code.core import eventlog

        status = _status_of(exc) if exc is not None else None
        usage = (payload or {}).get("usage") or {}
        eventlog.record(
            "call_attempt",
            "answered" if exc is None else failure_detail(cand, status, exc),
            provider=cand.spec.name,
            route=cand.spec.route,
            asked=plan[0].model if plan else cand.model,
            model=cand.model,
            sent=True,
            request_id=request_id,
            status=status,
            cause=None if exc is None else cause_of(status, exc),
            received=received if exc is not None else True,
            elapsed_s=round(float(self.clock() - began), 1),
            finish_reason=(payload or {}).get("finish_reason"),
            input_tokens=int(usage.get("input_tokens") or 0),
            output_tokens=int(usage.get("output_tokens") or 0),
            reasoning_tokens=int(usage.get("reasoning_tokens") or 0),
        )

    def log_skip(self, cand: Candidate, asked: Optional[str], reason: str) -> None:
        """A model skipped before any request (its breaker open): `sent` false, and why."""
        from minni_code.core import eventlog

        eventlog.record(
            "call_attempt",
            f"not sent: {reason}",
            provider=cand.spec.name,
            asked=asked or cand.model,
            model=cand.model,
            sent=False,
            skip_reason=reason,
            seconds_left=round(self.breaker.seconds_left(cand.model)),
            why=self.breaker.why(cand.model),
        )

    def _trip_if_slow(
        self, plan: list[Candidate], cand: Candidate, began: float, exc: BaseException
    ) -> None:
        """A hosted model that failed only after a long wait is skipped for DEAD_OPEN_S, so the
        plan's next model answers sooner next time. Never the plan's only model (nothing else
        could answer: skipping it sends nothing and fails every retry at once), and never a
        timeout of the model asked for (a long reply is not a dead model: one 90 s timeout
        would open its breaker for 600 s, and retries 2 to 5 would never leave the computer
        while the screen said "provider busy")."""
        status = _status_of(exc)
        if cand.spec.name == "local" or status not in (None, 408, 502, 503, 504, 529):
            return
        if len(plan) == 1 or (status is None and plan and cand is plan[0]):
            return
        if self.clock() - began >= SLOW_FAILURE_S:
            self.breaker.trip(cand.model, why=failure_words(exc))
