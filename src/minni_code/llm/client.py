"""The model client's retry, backoff, budget and counting, around a transport.

MinniCode runs on the user's own keys: it talks to exactly two places, NVIDIA and OpenRouter
(llm/direct.py supplies the transport). There is no backend route: no Minni host,
no backend URL, no key header. This module keeps what does not depend on where the
call goes: when to retry, how long to wait, when a key's day is spent, and which
answered requests count.
"""

import re
import time
import uuid
from typing import Optional

from minni_code import extensions


class BackendError(Exception):
    """A model call that failed after the fallback plan ran. The name predates direct
    calls; the text is what the loop reads (retryable status, model gone, key
    refused, budget spent). retry_after: seconds until a blocked key frees up. offline:
    no provider could even be connected to (the user's network, not a provider)."""

    def __init__(
        self,
        message: str = "",
        retry_after: Optional[float] = None,
        offline: bool = False,
        overflow: bool = False,
        context_limit: Optional[int] = None,
        retries: Optional[int] = None,
        retryable: bool = False,
        reason: Optional[str] = None,
        cause: Optional[str] = None,
        partial: Optional[dict] = None,
    ):
        super().__init__(message)
        self.retry_after = retry_after
        self.offline = offline
        self.overflow = overflow  # too long for the model: compact, never retry as is
        self.context_limit = context_limit
        self.retries = retries  # at most this many retries, when set (fewer than the schedule)
        # Asked again whatever the text says (a reply that could not be used, not an HTTP
        # error), with `reason` on the retry line instead of "provider busy".
        self.retryable = retryable
        self.reason = reason
        # What really failed (llm/plan.cause_of): timeout, connection, upstream_overloaded,
        # rate_limited, cap_reached, upstream_error, cut_off, or skipped (nothing was sent).
        self.cause = cause
        self.partial = partial  # cut_off: the part of the answer that came, as a done event


# Free-tier providers fail transiently all the time (NVIDIA returns 429 and 529
# "temporarily overloaded" under load). Retry those with a backoff before giving up,
# and never retry anything that looks like a real request problem (4xx other than
# 429), because re-sending it just fails again.
RETRYABLE_STATUS = {429, 502, 503, 504, 529}
# 30 attempts, ~13 minutes of backoff (capped at 30s a step): an 8-attempt/~112s
# budget was not enough for a real NVIDIA overload burst (seen live three times in one
# session). 30 tries before an error message: a long wait behind the "working..." spinner
# beats a hard error the user has to notice and retype.
RETRY_DELAYS = tuple([2.0, 5.0, 10.0, 15.0, 20.0] + [30.0] * 24)  # 29 delays -> 30 attempts
# No network at all: a dropped Wi-Fi or a VPN reconnecting is back within a minute or not
# soon, and waiting 13 minutes behind a spinner for it looked like a hang.
OFFLINE_RETRY_DELAYS = (2.0, 5.0, 10.0, 15.0, 30.0)  # 6 attempts, about a minute
# A connection that breaks and a provider's own error, before anything arrived, wait as long: they
# are over within a minute too, or not soon.
MINUTE_CAUSES = ("connection", "upstream_error")
# Every other failure (a timeout, a reply that could not be used) is asked again at most
# this many times. The 30-attempt budget above is only for a real rate limit or overload
# status, sent before the model wrote anything, so a retry costs nothing.
MAX_RETRIES = 3
# A timeout means the model may have written a whole reply that never arrived: asking again
# pays for it again, so once.
TIMEOUT_RETRIES = 1
# An answer that broke off (providers.CutOff) is asked for whole once more. When that breaks off
# too, the part that came goes to the loop with the finish reason CUT, which asks for the rest: what
# closes a long answer closes it again.
CUT_RETRIES = 1
CUT = "cut"
# Causes that are a provider saying "not now" before any work: the long budget applies.
WAIT_CAUSES = ("rate_limited", "upstream_overloaded")
# Causes that are never asked again: nothing was sent (a paused model), or a cap that will not
# reset within the turn.
FINAL_CAUSES = ("skipped", "cap_reached")
# Causes where MinniCode itself cut a reply it could not use (a repetition collapse): asking again,
# on the next model, is the fix, even after part of it was shown.
REDO_CAUSES = ("quality", "cut_off")

# A blocked key carries when it frees up. Above this, retrying automatically just
# burns the whole 30-attempt budget on a wait that cannot succeed in time (a spent
# day is hours away), so the error is raised at once; at or below it, that one retry
# waits that long (at least the schedule's step). It also caps one call's waits on blocked
# keys in all (MinniClient._wait).
MAX_WAIT_S = 300.0

BUDGET_EXHAUSTED_PREFIX = "free budget exhausted"


def _budget_exhausted_message(retry_after: float) -> str:
    minutes = max(1, round(retry_after / 60))
    when = f"~{minutes} minutes" if minutes < 90 else f"~{round(minutes / 60)} hours"
    return (
        f"{BUDGET_EXHAUSTED_PREFIX} on your OpenRouter key, resets in {when}. Add a free "
        "NVIDIA key in /settings, or a one-time $10 credit on OpenRouter "
        "raises its free limit to 1,000 requests a day"
    )


_MODEL_GONE_MARKERS = ("404", "not found", "does not exist", "no such model", "unknown model")


def looks_like_model_gone(detail: str) -> bool:
    """Free catalogs rotate models; a provider 404 mid-session almost always means the
    configured model id was retired. NVIDIA's own text for a retired id is just '404
    page not found', so any provider-side 404 counts."""
    lowered = detail.lower()
    if "provider error" in lowered and ("404" in lowered or "410" in lowered):
        return True
    return "model" in lowered and any(m in lowered for m in _MODEL_GONE_MARKERS)


def answered_route(cfg, client) -> tuple:
    """(provider, model) to show the user: what really answered the session's latest call, since
    a busy model falls back to the next, maybe on another provider. What was chosen, once the
    user changes it or before any reply. Claude keeps its own name (ui.model_status)."""
    seen = getattr(client, "answered", None)
    if (
        seen
        and seen["model"]
        and seen["provider"] != "claude"
        and seen["asked"] == (cfg.provider, cfg.model)
    ):
        return seen["provider"], seen["model"]
    return cfg.provider, cfg.model


def call_record(answer: Optional[dict], payload: Optional[dict]) -> dict:
    """What one answered call cost: input as the provider counted it (the cache reads and
    writes inside it are listed apart), output, and the shape of the request."""
    answer, payload = answer or {}, payload or {}
    usage = answer.get("usage") or {}
    record = {
        "provider": answer.get("provider") or payload.get("provider"),
        "model": answer.get("model") or payload.get("model"),
        "input_tokens": int(usage.get("input_tokens") or 0),
        "cache_read_input_tokens": int(usage.get("cache_read_input_tokens") or 0),
        "cache_write_input_tokens": int(usage.get("cache_write_input_tokens") or 0),
        "output_tokens": int(usage.get("output_tokens") or 0),
        "tools": len(payload.get("tools") or []),
        "messages": len(payload.get("messages") or []),
    }
    reasoning = int(usage.get("reasoning_tokens") or 0)
    if reasoning:
        record["reasoning_tokens"] = reasoning
    return record


class MinniClient:
    """Retry, backoff, budget and counting around a transport. A subclass supplies
    _turn_once(payload) -> dict, _stream_once(payload) -> events and list_models();
    each raises BackendError on a failure (llm/direct.py's DirectClient)."""

    def __init__(
        self,
        openrouter_api_key: str = "",
        nvidia_api_key: str = "",
        sleep=time.sleep,
        counter=None,
        anthropic_api_key: str = "",
    ):
        self._openrouter_api_key = openrouter_api_key
        self._nvidia_api_key = nvidia_api_key
        self._anthropic_api_key = anthropic_api_key
        self._sleep = sleep
        # requests_today.RequestCounter, or None: every answered OpenRouter call is
        # one of the key's daily free requests.
        self.counter = counter
        # True: turn_stream also yields ("retry", info) before each wait, so an interactive
        # session can say it is retrying instead of showing a bare spinner for minutes.
        self.report_retries = False
        # llm/limits.ModelLimits once a session sets it: model windows and reply caps.
        self.limits = None
        # One record per answered model call (turns, plans and summaries alike), saved with
        # the session so a run's cost can be read call by call (scripts/measure/session_cost.py).
        self.calls: list[dict] = []
        self.answered: Optional[dict] = None  # the latest call: what was asked, what served it

    def _count(
        self, answer: dict, payload: Optional[dict] = None, asked: Optional[tuple] = None
    ) -> None:
        """Only OpenRouter has a daily cap, and only on its ":free" models: an NVIDIA answer
        or a paid OpenRouter model costs no day (counted, a paid model would show
        "OpenRouter 6/50 today" and be stopped at 45)."""
        model = str((answer or {}).get("model") or (payload or {}).get("model") or "")
        not_theirs = extensions.keys().owns(getattr(self, "_openrouter_api_key", ""))
        if (
            self.counter is not None
            and not not_theirs  # a key source's key, not the person's free day
            and (answer or {}).get("provider") in (None, "openrouter")
            and (not model or model.endswith(":free"))
        ):
            self.counter.record()
        record = call_record(answer, payload)
        self.calls.append(record)
        # What the caller asked for, passed in: the plan writes the model that answered back into
        # the payload (plan.succeeded), so after a fallback the payload no longer says what was
        # asked, and the status bar would keep the chosen model's name under a reply another
        # model gave.
        if asked is None:
            asked = ((payload or {}).get("provider"), (payload or {}).get("model"))
        self.answered = {"asked": asked, "provider": record["provider"], "model": record["model"]}

    @property
    def has_nvidia_key(self) -> bool:
        return bool(self._nvidia_api_key)

    def _spent(self, retry_after: float) -> BackendError:
        if self.counter is not None:
            self.counter.mark_spent()
        return BackendError(_budget_exhausted_message(retry_after))

    def set_openrouter_api_key(self, key: str) -> None:
        """Swap the user's key mid-session (/settings), effective next request."""
        self._openrouter_api_key = key

    def set_anthropic_api_key(self, key: str) -> None:
        self._anthropic_api_key = key

    def set_nvidia_api_key(self, key: str) -> None:
        self._nvidia_api_key = key

    def _payload(
        self, messages, tools, tool_choice, provider, model, max_tokens, temperature, thinking=False
    ):
        return {
            # One id per call, kept by every retry of it: LLMService's Idempotency-Key is built
            # from it (providers._request), so a retry of a reply already paid for replays it.
            "turn_id": uuid.uuid4().hex,
            "thinking": bool(thinking),
            "messages": messages,
            "tools": tools,
            "tool_choice": tool_choice,
            "provider": provider,
            "model": model,
            "max_tokens": max_tokens,
            "temperature": temperature,
        }

    @staticmethod
    def _transient(e: BackendError) -> bool:
        if getattr(e, "cause", None) in FINAL_CAUSES:
            return False  # nothing was sent, or a cap: asking again changes nothing
        if getattr(e, "offline", False):
            return True
        if getattr(e, "overflow", False):
            return False  # the same request would be refused again
        if getattr(e, "retryable", False):
            return True
        text = str(e)
        return _status_is_retryable(text) or looks_like_transient_provider_error(text)

    @staticmethod
    def _schedule(e: BackendError) -> tuple:
        if getattr(e, "offline", False) or getattr(e, "cause", None) in MINUTE_CAUSES:
            schedule = OFFLINE_RETRY_DELAYS
        elif e.retry_after is not None or _waits_long(e):
            schedule = RETRY_DELAYS
        elif getattr(e, "cause", None) == "timeout":
            schedule = RETRY_DELAYS[:TIMEOUT_RETRIES]
        elif getattr(e, "cause", None) == "cut_off":
            schedule = RETRY_DELAYS[:CUT_RETRIES]
        else:
            schedule = RETRY_DELAYS[:MAX_RETRIES]
        retries = getattr(e, "retries", None)
        return schedule[:retries] if retries is not None else schedule

    def _wait(self, e: BackendError, attempt: int, blocked: float) -> Optional[float]:
        """Seconds before the next attempt, or None to give up. A blocked key waits its own
        time but never less than the schedule's step: a reset already past said 0, and the
        retries ran back to back. `blocked` is what this call already waited
        on blocked keys, MAX_WAIT_S in all at most: NVIDIA's fixed 60 s on every step of the
        schedule was about 29 minutes behind the spinner."""
        schedule = self._schedule(e)
        if attempt >= len(schedule):
            return None
        if e.retry_after is None:
            return schedule[attempt]
        wait = max(e.retry_after, schedule[attempt])
        return None if blocked + wait > MAX_WAIT_S else wait

    @staticmethod
    def _retry_info(e: BackendError, attempt: int, delay: float) -> dict:
        schedule = MinniClient._schedule(e)
        if getattr(e, "offline", False):
            reason = getattr(e, "reason", None) or "no connection to NVIDIA or OpenRouter"
        elif getattr(e, "cause", None) == "paused":
            reason = str(e).split(". Wait", 1)[0].replace("Nothing was sent: ", "")
        elif e.retry_after is not None:
            # MinniCode Pro's concurrency cap names itself (otherwise the third request waits
            # under a bare "rate limit reached").
            reason = getattr(e, "reason", None) or "rate limit reached"
        elif getattr(e, "reason", None):
            reason = e.reason
        else:
            reason = retry_reason(e)
        return {"attempt": attempt, "of": len(schedule) + 1, "delay": delay, "reason": reason}

    def turn(
        self,
        messages: list[dict],
        tools: Optional[list[dict]] = None,
        tool_choice: str = "auto",
        provider: Optional[str] = None,
        model: Optional[str] = None,
        max_tokens: int = 16_384,
        temperature: float = 0.3,
        thinking: bool = False,
        alone: bool = False,
    ) -> dict:
        """One non-streamed turn, retried on a transient failure up to RETRY_DELAYS. `alone`:
        only the model named answers, never the next one of its chain, and it is asked once:
        a failure or a limit goes back to the caller as it is (look_handoff.py)."""
        payload = self._payload(
            messages, tools, tool_choice, provider, model, max_tokens, temperature, thinking
        )
        if alone:
            payload["alone"] = True
        attempt, blocked = 0, 0.0
        while True:
            try:
                body = self._turn_once(payload)
            except BackendError as e:
                if e.retry_after is not None and e.retry_after > MAX_WAIT_S:
                    if getattr(e, "cause", None) is not None:
                        raise  # its own words say what to do: not OpenRouter's spent day
                    raise self._spent(e.retry_after) from e
                if alone or not self._transient(e):
                    raise
                wait = self._wait(e, attempt, blocked)
                if wait is None:
                    raise BackendError(
                        f"{e} (gave up after {attempt + 1} attempts)", offline=e.offline
                    ) from e
                if e.retry_after is not None:
                    blocked += wait
                self._sleep(wait)
                attempt += 1
                continue
            self._count(body, payload, (provider, model))
            return body

    def turn_stream(
        self,
        messages: list[dict],
        tools: Optional[list[dict]] = None,
        tool_choice: str = "auto",
        provider: Optional[str] = None,
        model: Optional[str] = None,
        max_tokens: int = 16_384,
        temperature: float = 0.3,
        thinking: bool = False,
    ):
        """Yields ("text", str) for each fragment as it arrives, then exactly one
        ("done", dict). Raises BackendError on a failure.

        Retries any transient failure as long as no "done" event has been yielded
        yet: a dropped connection can happen mid-text, and giving up on the whole
        turn just because some text already arrived wasted the retry budget that
        would have recovered it. If text was already yielded on the failed attempt,
        a ("restart", None) event comes first so the caller discards the partial
        text rather than keeping or duplicating it."""
        payload = self._payload(
            messages, tools, tool_choice, provider, model, max_tokens, temperature, thinking
        )

        attempt, blocked = 0, 0.0
        while True:
            done_yielded = False
            text_yielded = False
            try:
                for event in self._stream_once(payload):
                    if event[0] == "done":
                        done_yielded = True
                        self._count(event[1], payload, (provider, model))
                    elif event[0] == "text":
                        text_yielded = True
                    yield event
                return
            except BackendError as e:
                if e.retry_after is not None and e.retry_after > MAX_WAIT_S:
                    if getattr(e, "cause", None) is not None:
                        raise  # its own words say what to do: not OpenRouter's spent day
                    raise self._spent(e.retry_after) from e
                if not self._transient(e) or done_yielded:
                    raise
                if text_yielded and getattr(e, "cause", None) not in REDO_CAUSES:
                    # Part of the reply arrived: asking again pays for the whole reply again,
                    # so the turn stops here and says so.
                    raise BackendError(
                        f"{e} (the reply broke off part-way; send your message again to retry)",
                        cause=getattr(e, "cause", None),
                    ) from e
                wait = self._wait(e, attempt, blocked)
                part = (e.partial or {}).get("message") or {}
                if wait is None and (part.get("content") or part.get("tool_calls")):
                    self._count(e.partial, payload, (provider, model))
                    yield ("done", {**e.partial, "finish_reason": CUT})
                    return
                if wait is None:
                    raise BackendError(
                        f"{e} (gave up after {attempt + 1} attempts)", offline=e.offline
                    ) from e
                if e.retry_after is not None:
                    blocked += wait
                if text_yielded:
                    yield ("restart", None)
                attempt += 1
                if self.report_retries:
                    yield ("retry", self._retry_info(e, attempt, wait))
                self._sleep(wait)

    def _turn_once(self, payload: dict) -> dict:
        raise NotImplementedError

    def _stream_once(self, payload: dict):
        raise NotImplementedError

    def list_models(self, provider: Optional[str] = None) -> dict:
        raise NotImplementedError


_HTTP_STATUS_RE = re.compile(r"\(HTTP (\d+)\)")


def _status_is_retryable(message: str) -> bool:
    """A failure in the "<provider> provider error (HTTP <status>)" shape is
    retryable when its status is."""
    match = _HTTP_STATUS_RE.search(message)
    return bool(match) and int(match.group(1)) in RETRYABLE_STATUS


def _waits_long(e: BackendError) -> bool:
    """A provider's "not now" sent before any work: the gateway's typed code, or else the real
    status in the text (a 429, 503 or 529)."""
    cause = getattr(e, "cause", None)
    if cause:
        return cause in WAIT_CAUSES
    match = _HTTP_STATUS_RE.search(str(e))
    return bool(match) and int(match.group(1)) in (429, 503, 529)


_CAUSE_WORDS = {
    "timeout": "no reply in time",
    "connection": "the connection failed",
    "upstream_overloaded": "the model's provider is overloaded",
    "rate_limited": "rate limit reached",
    "upstream_error": "the model's provider returned an error",
    "quality": "the reply could not be used",
    "cut_off": "the answer broke off",
}


def retry_reason(e: BackendError) -> str:
    """The retry line's words, from what really failed: the cause, else the status, else the
    failure's own first words. Never a blanket "provider busy" (a timeout and a model
    MinniCode itself had paused would both read as "provider busy")."""
    cause = getattr(e, "cause", None)
    if cause in _CAUSE_WORDS:
        return _CAUSE_WORDS[cause]
    match = _HTTP_STATUS_RE.search(str(e))
    if match:
        status = int(match.group(1))
        if status == 429:
            return "rate limit reached"
        if status in (503, 529):
            return f"the model's provider is overloaded (HTTP {status})"
        return f"the model's provider returned HTTP {status}"
    first = str(e).strip().splitlines()[0] if str(e).strip() else "the call failed"
    return first[:80]


_TRANSIENT_STATUS_RE = re.compile(r"(?<!\d)(?:429|529)(?!\d)")


def looks_like_transient_provider_error(detail: str) -> bool:
    # A status code counts only as a whole number: "resets in 25529d" is not a 529.
    lowered = detail.lower()
    return bool(_TRANSIENT_STATUS_RE.search(lowered)) or any(
        m in lowered for m in ("rate limit", "overloaded", "temporarily", "timed out", "timeout")
    )
