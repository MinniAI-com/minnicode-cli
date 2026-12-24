"""MinniCode Pro: MinniCode's paid plan's models, through Minni AI's LLMService.

Three OpenRouter models: Kimi K3.1 Pro, DeepSeek V4 Pro and DeepSeek V4.1 Flash. The call goes
to LLMService's Pro route (`/api/v1/pro/chat/completions`, API contract v1) with the person's
minniai.com access token from `minnicode login`: no key of their own, and the route meters it
against their plan. It is the one route MinniCode itself sends model calls to LLMService for. A
plugged-in key source's route (extensions.KeySource) never mixes with it: the Pro route takes
none of its keys, and it gets no account token.

The access token lives 15 minutes and is held in memory only, never written anywhere. It comes
from the account's `access_token`, which renews the saved sign-in; a 401 drops it and asks once
more. The base URL is the account's host: minniai.com, or a development
checkout's LLMService on this computer (`MINNICODE_ACCOUNT_URL`). The account module is a front
end's, so it hands its sign-in down with `connect` when it loads; until then
there is no sign-in and nothing is sent.

Limits are checked by LLMService before a call, never during one: a reply
that started always finishes. Past every limit the route answers 402 with the window, when it
resets and what to do; `limit_text` says it in MinniCode's words. Any other refusal shows the
service's own message (`said`), since only it knows why. MinniCode never computes a
price; the status line shows the shares `/account/usage` says.
"""

from __future__ import annotations

import json
import os
import threading
import time
from datetime import datetime, timezone
from typing import Optional

NAME = "pro"
LABEL = "MinniCode Pro"
PATH = "/api/v1/pro"
USAGE_PATH = "/api/v1/account/usage"
ME_PATH = "/api/v1/account/me"
# The website signs the person in there and then opens checkout (Website, AccountPage).
SUBSCRIBE_PATH = "/account?then=subscribe"
ACCOUNT_PATH = "/account"
# (id sent to the route, name shown), and the one preselected: llm/plan.py holds them, beside the
# other chains, so the config reads every provider's start model from one place.
from minni_code.llm.plan import PRO_DEFAULT as DEFAULT_MODEL  # noqa: E402,F401
from minni_code.llm.plan import PRO_MODELS as MODELS  # noqa: E402

MODEL_IDS = tuple(m for m, _ in MODELS)
TOKEN_LIFE_S = 10 * 60  # renewed before the service's 15 minutes are up
USAGE_EVERY_S = 60  # the status line's allowance is read at most once a minute
TIMEOUT_S = 15

# /topup's words: top-up credit is bought on the account page, never in MinniCode.
TOPUP_OPENED = (
    "minniai.com is open in your browser. Buy top-up credit there: MinniCode Pro uses it once "
    "your monthly allowance runs out."
)
TOPUP_ADDRESS = "No browser opened here. Open this address to top up:\n{url}"
TOPUP_SIGN_IN = (
    "Top-ups are bought on your minniai.com account. Run `minnicode login`, then /topup again."
)
SIGN_IN = (
    "MinniCode Pro needs your minniai.com sign-in. Run `minnicode login`, then send again, or pick "
    "your own key in /settings."
)
SIGNED_OUT = (
    "Your minniai.com sign-in ended, so nothing was sent to MinniCode Pro. Run `minnicode login`, "
    "then send again."
)
NOT_OPEN = (
    "MinniCode Pro is not open yet, so nothing was sent. Pick your own key or another model in "
    "/settings."
)
NOT_A_PRO_MODEL = (
    "{model} is not a MinniCode Pro model. Pro runs Kimi K3.1 Pro, DeepSeek V4 Pro and DeepSeek "
    "V4.1 Flash: pick one with /model."
)
BUSY = (
    "Two MinniCode Pro requests are already running on your account, and Pro runs two at a time. "
    "This one tries again in {wait} s."
)
# The retry line's words while that request waits.
BUSY_REASON = "two MinniCode Pro requests are already running on your account"
NO_PLAN = (
    "Your account has no MinniCode Pro plan and no top-up balance, so nothing was sent. Subscribe "
    "at minniai.com/account?then=subscribe, or use your own key in /settings."
)
PAST_DUE = (
    "Your MinniCode Pro payment is late, so your allowance is paused. Nothing changed here. See "
    "minniai.com/account."
)
LATE_CALL = (
    "Your MinniCode Pro payment is late, so your allowance is paused and nothing was sent. See "
    "minniai.com/account, or use your own key in /settings."
)
NO_ANSWER = (
    "minniai.com did not answer, so your plan could not be checked. Nothing changed. Check your "
    "connection and try again."
)
SIGN_IN_AGAIN = "Your minniai.com sign-in ended. Sign in again, then pick MinniCode Pro."
NO_SELLER = (
    "{model} is busy right now. Try again in a minute, or pick another Pro model with /model."
)
USED_UP = (
    "You've used your Pro allowance, so nothing was sent. Top up at minniai.com/account, or use "
    "your own key in /settings."
)
_WINDOW_WORDS = {
    "five_hour": "your 5-hour Pro allowance",
    "weekly": "this week's Pro allowance",
    "monthly": "this month's Pro allowance",
}
# The service also offers "switch_model". It is left out: the three models share one allowance,
# so a full window refuses every one of them.
_ACTION_WORDS = {
    "top_up": "top up at minniai.com/account",
    "own_key": "use your own key in /settings",
    "subscribe": "subscribe at minniai.com/account?then=subscribe",
}

HOST = "https://minniai.com"
_auth: dict = {}  # what `connect` handed down: saved, access_token, host, user_agent, errors


def connect(saved, access_token, host, user_agent: str, signed_out, account_error) -> None:
    """The account's sign-in, handed down by `minni_code.account` when it loads: `saved()` the
    saved sign-in or None, `access_token(http)` a fresh token, `host()` the service's address,
    and its two error types (the sign-in ended; the service could not say)."""
    _auth.update(
        saved=saved,
        access_token=access_token,
        host=host,
        user_agent=user_agent,
        signed_out=signed_out,
        account_error=account_error,
    )


def _who() -> str:
    """The email signed in on this computer now, or ""."""
    saved = _auth.get("saved")
    found = saved() if saved else None
    return str(found.get("email") or "") if found else ""


def signed_in() -> bool:
    return bool(_who())


def _host() -> str:
    host = _auth.get("host")
    return host() if host else HOST


# Fleets never run on Pro in v1: Pro's 2-request cap and its allowance cannot carry a fleet's
# agents. Said by the fleet's Start and, as a backstop, by a
# fleet agent's first call (MINNI_FLEET_CHILD, safety/child_rules.ENV, read here as a name).
NO_FLEET = "Pro runs one session at a time; use your own key for fleets."
FLEET_CHILD_ENV = "MINNI_FLEET_CHILD"


def in_fleet() -> bool:
    return bool(os.environ.get(FLEET_CHILD_ENV))


_lock = threading.Lock()
# {"value": str, "at": float, "who": email}: the one access token this process holds
_token: dict = {}
_usage: dict = {}  # {"data": dict, "at": float, "who": email}: the last /account/usage answer


def name_of(model: str) -> str:
    return dict(MODELS).get(model, model)


def base_url() -> str:
    return _host() + PATH


class SignedOut(Exception):
    """No minniai.com sign-in to send, in words for the person."""


def token(http=None) -> str:
    """The access token for the next Pro call: the held one while it is fresh, else a new one
    from the saved sign-in. Raises SignedOut when there is no sign-in or it ended.

    A held token counts only for the account signed in now: a sign-out or another account, in
    this process or another one (Desktop, a second terminal), drops it and the old account's
    allowance at once (otherwise calls went on for up to 10 minutes on the old account)."""
    who = _who()
    with _lock:
        if _token.get("who") not in (None, who):
            _token.clear()
        if _usage.get("who") not in (None, who):
            _usage.clear()
        held = _token.get("value")
        if held and time.time() - _token.get("at", 0.0) < TOKEN_LIFE_S:
            return held
    if not who:
        raise SignedOut(SIGN_IN)
    try:
        value = _auth["access_token"](http)
    except _auth["signed_out"] as e:
        raise SignedOut(SIGNED_OUT) from e
    except _auth["account_error"] as e:
        raise SignedOut(str(e)) from e
    with _lock:
        _token.update(value=value, at=time.time(), who=who)
    return value


def forget_token() -> None:
    """The route refused the held token (401): the next call asks for a new one."""
    with _lock:
        _token.clear()


def subscribe_url() -> str:
    return _host() + SUBSCRIBE_PATH


def account_url() -> str:
    return _host() + ACCOUNT_PATH


class NoAnswer(Exception):
    """The account's plan could not be read, in words for the person."""


# What `plan` answers. ON: Pro, a plan Minni gave, or one that is ending.
ON, LATE, NONE, CLOSED = "on", "late", "none", "closed"


def _ask(path: str, http=None):
    """One signed-in GET to the service, with a new token once after a 401."""
    import httpx

    client = http or httpx.Client(timeout=TIMEOUT_S)
    try:
        for last in (False, True):
            try:
                bearer = token(http)
            except SignedOut as e:
                ended = str(e) in (SIGN_IN, SIGNED_OUT)
                raise NoAnswer(SIGN_IN_AGAIN if ended else NO_ANSWER) from e
            head = {"Authorization": f"Bearer {bearer}", "User-Agent": _auth["user_agent"]}
            res = client.get(_host() + path, headers=head)
            if res.status_code != 401:
                return res
            forget_token()
            if last:
                raise NoAnswer(SIGN_IN_AGAIN)
    except httpx.HTTPError as e:
        raise NoAnswer(NO_ANSWER) from e
    finally:
        if http is None:
            client.close()


def plan(http=None) -> str:
    """The signed-in account's plan now, asked of the service every time: ON, LATE (the
    allowance is paused), NONE, or CLOSED when it has none and Pro is switched off. Raises
    NoAnswer when the service did not say; nothing may change then.

    `/account/me` reads the same for "no plan" and "Pro is off", so a person with no plan is
    checked against the Pro route's model list: 404 while the switch is off, like its chat."""
    res = _ask(ME_PATH, http)
    try:
        data = res.json() if res.status_code == 200 else None
    except ValueError:
        data = None
    level = data.get("level") if isinstance(data, dict) else None
    if level not in ("free", "pro"):
        raise NoAnswer(NO_ANSWER)
    if level == "pro":
        return LATE if data.get("payment_state") == "past_due" else ON
    status = _ask(PATH + "/models", http).status_code
    if status not in (200, 404):
        raise NoAnswer(NO_ANSWER)
    return CLOSED if status == 404 else NONE


# What `billing` answers besides LATE.
PAYING, ENDING, OTHER = "paying", "ending", "other"


def billing(http=None) -> tuple[str, str]:
    """(how the signed-in account's plan is paid, the day it ends): PAYING, LATE, ENDING (it is
    cancelled, with its last day when the service gave one) or OTHER, which has no
    billing to manage: no plan, a plan Minni gave, or no answer. `/account/me` reads the same for
    a paid and a given plan; `/account/usage` gives a given one no `period_end`."""
    try:
        res = _ask(USAGE_PATH, http)
        data = res.json() if res.status_code == 200 else None
    except (NoAnswer, ValueError):
        return OTHER, ""
    if not isinstance(data, dict) or data.get("level") != "pro":
        return OTHER, ""
    state, ends = data.get("payment_state"), data.get("period_end")
    if state == "ending":
        return ENDING, _day(ends)
    if state == "past_due":
        return LATE, ""
    return (PAYING if state == "active" and ends else OTHER), ""


def _day(iso: Optional[str]) -> str:
    """ "16 January 2027" in UTC, the day minniai.com shows, or "" when the service gave no
    time."""
    try:
        at = datetime.fromisoformat(str(iso).replace("Z", "+00:00"))
    except ValueError:
        return ""
    if at.tzinfo is not None:
        at = at.astimezone(timezone.utc)
    return f"{at.day} {at.strftime('%B %Y')}"


def _when(iso: Optional[str], now: Optional[float] = None) -> str:
    """ "Tue 16 Dec 14:05" in this computer's time, or "" when the service gave no time."""
    if not iso:
        return ""
    try:
        at = datetime.fromisoformat(str(iso).replace("Z", "+00:00"))
    except ValueError:
        return ""
    if at.tzinfo is None:
        at = at.replace(tzinfo=timezone.utc)
    local = at.astimezone()
    return f"{local.strftime('%a')} {local.day} {local.strftime('%b %H:%M')}"


def _error_of(text: str) -> dict:
    try:
        data = json.loads(text)
    except (TypeError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    err = data.get("error")
    out = dict(err) if isinstance(err, dict) else {}
    if isinstance(data.get("detail"), str):
        out.setdefault("detail", data["detail"])
    return out


SAID_MAX = 600  # the longest message shown: the balance one runs to about 350


def said(text: str) -> str:
    """The service's own message for a refused call, as one line of printable characters (it is
    outside text), or "" when there is none."""
    message = _error_of(text).get("message")
    if not isinstance(message, str):
        return ""
    shown = "".join(c if c.isprintable() else " " for c in message)
    return " ".join(shown.split())[:SAID_MAX]


def limit_text(text: str) -> str:
    """The 402 answer. A window MinniCode knows is said in its words: which limit, when it
    resets, what to do. Anything else (a balance too small for this call, `pro_balance_low`) is
    the service's own message, and a general line only when it sent none."""
    err = _error_of(text)
    cause = str(err.get("cause") or "")
    if cause == "pro_required":
        return NO_PLAN
    window = str(err.get("window") or "")
    what = _WINDOW_WORDS.get(window)
    if not what:
        return said(text) or USED_UP
    when = _when(err.get("resets_at"))
    line = f"You've used 100% of {what}."
    if when:
        line += f" It resets {when}."
    actions = [a for a in err.get("actions") or [] if a in _ACTION_WORDS]
    if actions:
        steps = [_ACTION_WORDS[a] for a in actions]
        joined = steps[0] if len(steps) == 1 else ", ".join(steps[:-1]) + ", or " + steps[-1]
        line += f" Meanwhile, {joined}."
    return line + " Nothing was sent."


def failed_text(text: str, model: str) -> str:
    """The words for a failure behind the route: MinniCode's own when no provider offers the
    model now (cause `no_seller`), the service's message for any other cause it names, else ""."""
    cause = _error_of(text).get("cause")
    if cause == "no_seller":
        return NO_SELLER.format(model=name_of(model))
    return said(text) if cause else ""


def _payment_late() -> bool:
    """The service refuses a late payment like no plan at all; its usage answer tells them
    apart. Read again now: the one kept can be a minute old."""
    spent()
    data = usage()
    return isinstance(data, dict) and data.get("payment_state") == "past_due"


def failure(status: Optional[int], text: str, model: str, retry_after: Optional[float]):
    """(words, retryable, cause, wait) for a Pro route's error status, or None for an error the
    plan's own words cover (a provider failure behind the route)."""
    err = _error_of(text)
    cause = str(err.get("cause") or "")
    if status == 402:
        if cause == "pro_required" and _payment_late():
            return LATE_CALL, False, "limit_reached", None
        return limit_text(text), False, "limit_reached", None
    words = said(text)
    if status == 429 and (cause == "pro_concurrency" or (cause and words)):
        # The service's words: one other open reply can be enough for `pro_concurrency`, and the
        # speed limits (pro_rate, pro_burn, pro_busy) each say their own reason. A wait over five
        # minutes is said at once (client.MAX_WAIT_S).
        wait = retry_after if retry_after is not None else 5.0
        return words or BUSY.format(wait=round(wait)), True, "rate_limited", wait
    if status == 400 and cause == "model_not_in_pro":
        return NOT_A_PRO_MODEL.format(model=model), False, "invalid_request", None
    if status == 404:
        return NOT_OPEN, False, "not_open", None
    return None


def usage(http=None, now: Optional[float] = None) -> Optional[dict]:
    """The last `/account/usage` answer, read again when it is a minute old. None when there is
    no sign-in or the service did not answer (the status line then says nothing)."""
    now = time.time() if now is None else now
    with _lock:
        if _usage and now - _usage["at"] < USAGE_EVERY_S:
            return _usage["data"]
    try:
        bearer = token(http)
    except SignedOut:
        return None
    import httpx

    client = http or httpx.Client(timeout=TIMEOUT_S)
    data, refused = None, False
    try:
        res = client.get(
            _host() + USAGE_PATH,
            headers={"Authorization": f"Bearer {bearer}", "User-Agent": _auth["user_agent"]},
        )
        refused = res.status_code == 401
        data = res.json() if res.status_code == 200 else None
    except (httpx.HTTPError, ValueError):
        data = None
    finally:
        if http is None:
            client.close()
    if refused:
        forget_token()
    if not isinstance(data, dict):
        return None
    with _lock:
        _usage.update(data=data, at=now, who=_token.get("who"))
    return data


_reading = threading.Event()  # set while one background read of /account/usage runs


def status_label(now: Optional[float] = None, changed=None) -> str:
    """The status line's allowance without waiting: the last answer at once, and, when it is a
    minute old or missing, one read started in the background for the next redraw. `changed` is
    called when that read brought another label: Desktop sends its status again, the terminal
    redraws its waiting input."""
    now = time.time() if now is None else now
    with _lock:
        data = _usage.get("data")
        fresh = bool(_usage) and now - _usage["at"] < USAGE_EVERY_S
    before = usage_label(data)
    if not fresh and not _reading.is_set():
        _reading.set()

        def read() -> None:
            try:
                after = usage_label(usage())
            finally:
                _reading.clear()
            if changed is not None and after and after != before:
                changed()

        threading.Thread(target=read, name="minni-pro-usage", daemon=True).start()
    return before


def spent() -> None:
    """A Pro call finished: the next status line reads the allowance again (the last figure
    stays on screen until the new one comes)."""
    with _lock:
        if _usage:
            _usage["at"] = 0.0


_SHARES = (("monthly", "month"), ("weekly", "week"), ("five_hour", "5 hours"))


def usage_label(data: Optional[dict]) -> str:
    """The status line's allowance: "Pro used: month 10%, week 20%, 5 hours 50%" (the three
    models share one pool, so each share is right whichever runs), or "Pro $11.30 of $20
    this month" from a service with no `used_percent` yet, with ", top-up $4.95 left" when there
    is top-up credit (a full allowance runs on it, so "$20.00 of $20" alone would show while
    calls went on), or the top-up balance alone when there is no plan."""
    if not isinstance(data, dict):
        return ""
    windows = data.get("windows") or {}
    monthly = windows.get("monthly") or {}
    shares = []
    for key, name in _SHARES:
        share = (windows.get(key) or {}).get("used_percent")
        if isinstance(share, (int, float)):
            shares.append(f"{name} {share:g}%")
    limit = monthly.get("limit_usd")
    balance = (data.get("topup") or {}).get("balance_usd")
    topup = float(balance) if isinstance(balance, (int, float)) and balance > 0 else 0.0
    label = ""
    if data.get("status") == "active":
        if shares:
            label = f"Pro used: {', '.join(shares)}"
        elif isinstance(limit, (int, float)) and limit > 0:
            used = float(monthly.get("used_usd") or 0)
            label = f"Pro ${used:.2f} of ${limit:g} this month"
    if label:
        return f"{label}, top-up ${topup:.2f} left" if topup else label
    if topup:
        return f"Pro top-up ${topup:.2f} left"
    return "Pro payment late" if data.get("payment_state") == "past_due" else "No Pro plan"


def _reset_for_tests() -> None:
    with _lock:
        _token.clear()
        _usage.clear()
