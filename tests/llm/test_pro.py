"""MinniCode Pro (llm/pro.py): the paid plan's three models through LLMService's Pro route, on
the person's minniai.com access token, in a release build too. The route is stubbed
(httpx.MockTransport, API contract v1): no network, no model is called."""

import json
import re

import httpx
import pytest

import minni_code
from minni_code import account
from minni_code.core import config as config_module
from minni_code.llm import pro
from minni_code.llm.client import BackendError
from minni_code.llm.direct import DirectClient
from tests.cases import each_case

MSGS = [{"role": "user", "content": "hi"}]
PRO_URL = "https://minniai.com/api/v1/pro/chat/completions"
FLASH, KIMI = "deepseek/deepseek-v4.1-flash", "moonshotai/kimi-k3.1-pro"


def _sse(text="hello"):
    chunks = [
        {"choices": [{"delta": {"content": text}}]},
        {"choices": [{"delta": {}, "finish_reason": "stop"}]},
        {
            "choices": [],
            "usage": {
                "prompt_tokens": 12,
                "completion_tokens": 3,
                "cost_usd": 0.0002,
                "charged_to": "allowance",
            },
        },
    ]
    lines = [": minni.status", ""]
    for c in chunks:
        lines += [f"data: {json.dumps(c)}", ""]
    return "\n".join(lines + ["data: [DONE]", ""]).encode()


class Route:
    """The Pro route and the providers, scripted in order; records every request."""

    def __init__(self, *answers):
        self.answers = list(answers)
        self.requests = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if not self.answers:  # a catalog read with nothing scripted: offline
            raise httpx.ConnectError("offline", request=request)
        status, payload = self.answers.pop(0)
        if isinstance(payload, bytes):
            return httpx.Response(status, content=payload)
        return httpx.Response(status, json=payload)


@pytest.fixture(autouse=True)
def _signed_in(monkeypatch):
    """A saved sign-in; every access token handed out is numbered, so a renewal shows."""
    pro._reset_for_tests()
    tokens = iter(f"tok-{n}" for n in range(1, 20))
    monkeypatch.setattr(account, "saved", lambda: {"email": "a@b.c", "refresh_token": "r"})
    monkeypatch.setattr(account, "access_token", lambda http=None: next(tokens))
    yield
    pro._reset_for_tests()


def _client(route, nvidia="", openrouter=""):
    return DirectClient(
        nvidia_api_key=nvidia,
        openrouter_api_key=openrouter,
        http=httpx.Client(transport=httpx.MockTransport(route)),
        sleep=lambda s: None,
    )


def _stream(client, model=FLASH):
    return list(client.turn_stream(MSGS, provider="pro", model=model))


def _limit(cause, window, actions, resets="2026-12-16T14:05:00Z"):
    return (
        402,
        {
            "detail": "You've used ... It frees up ...",
            "error": {
                "code": "limit_reached",
                "cause": cause,
                "window": window,
                "resets_at": resets,
                "retryable": False,
                "actions": actions,
            },
        },
    )


def _failure(route, model=FLASH) -> BackendError:
    with pytest.raises(BackendError) as caught:
        _stream(_client(route, nvidia="nvapi-k", openrouter="sk-or-k"), model)
    return caught.value


def test_a_pro_call_goes_to_the_pro_route_with_the_account_token():
    route = Route((200, _sse()))
    events = _stream(_client(route), KIMI)
    assert any(t == "done" for t, _ in events)
    (req,) = route.requests
    assert str(req.url) == PRO_URL
    assert req.headers["authorization"] == "Bearer tok-1"
    body = json.loads(req.content)
    assert body["model"] == KIMI  # the contract's id, exactly: no provider prefix
    assert body["stream"] is True
    assert req.headers.get("x-request-id")  # LLMService logs the call by it


def test_a_release_build_reaches_the_pro_route_and_never_the_dev_gateway(monkeypatch):
    # Item 3 of the Pro build: a release calls LLMService for Pro alone.
    monkeypatch.setattr(minni_code, "IS_RELEASE", True)
    route = Route((200, _sse()))
    _stream(_client(route))
    (req,) = route.requests
    assert str(req.url) == PRO_URL
    assert "/internal/" not in str(req.url)


def test_the_users_own_keys_never_go_to_the_pro_route():
    route = Route((200, _sse()))
    _stream(_client(route, nvidia="nvapi-secret", openrouter="sk-or-secret"))
    (req,) = route.requests
    assert "secret" not in req.headers["authorization"]
    assert "secret" not in req.content.decode()


def test_no_sign_in_sends_nothing_and_says_run_minnicode_login(monkeypatch):
    monkeypatch.setattr(account, "saved", lambda: None)
    route = Route()
    with pytest.raises(BackendError) as caught:
        _stream(_client(route))
    assert route.requests == []
    assert "minnicode login" in str(caught.value)


def test_a_refused_token_is_renewed_once_and_the_call_made_again():
    route = Route((401, {"detail": "sign in again"}), (200, _sse()))
    _stream(_client(route))
    assert [r.headers["authorization"] for r in route.requests] == [
        "Bearer tok-1",
        "Bearer tok-2",
    ]


def test_a_second_refusal_says_sign_in_again():
    route = Route((401, {"detail": "sign in again"}), (401, {"detail": "sign in again"}))
    err = _failure(route)
    assert len(route.requests) == 2
    assert "minnicode login" in str(err)


def test_a_held_token_is_reused_for_the_next_call():
    route = Route((200, _sse()), (200, _sse()))
    client = _client(route)
    _stream(client)
    _stream(client)
    assert {r.headers["authorization"] for r in route.requests} == {"Bearer tok-1"}


def _case_limit_words(monkeypatch, cause, window, actions, model, says, never):
    monkeypatch.setattr(pro, "usage", lambda: None)  # never minniai.com from a test
    route = Route(_limit(cause, window, actions))
    err = _failure(route, model)
    text = str(err)
    assert len(route.requests) == 1  # no other model or key is tried
    for words in says:
        assert words in text, text
    for words in never:
        assert words not in text, text
    assert not err.retryable


def test_each_limit_says_which_window_when_it_resets_and_what_to_do(monkeypatch):
    from tests.cases import each_case

    every = ["top_up", "switch_model", "own_key"]
    each_case(
        _case_limit_words,
        "cause, window, actions, model, says, never",
        [
            (
                "pro_five_hour",
                "five_hour",
                every,
                KIMI,
                ["5-hour Pro allowance", "It resets", "top up", "own key"],
                ["switch"],  # one shared allowance: no other model helps
            ),
            ("pro_weekly", "weekly", every, KIMI, ["this week's Pro allowance", "resets"], []),
            ("pro_monthly", "monthly", every, KIMI, ["this month's Pro allowance"], []),
            (
                "pro_required",
                None,
                ["subscribe", "own_key"],
                KIMI,
                ["no MinniCode Pro plan", "minniai.com/account?then=subscribe"],
                [],
            ),
        ],
        monkeypatch=monkeypatch,
    )


# What the service sends a person with $0.50 left (contract v1.13).
LOW = (
    "You have $0.50 of top-up credit left, and this request could cost up to $0.62, so it was not "
    "sent. You can switch to DeepSeek V4 Pro or DeepSeek V4.1 Flash, start a shorter "
    "conversation, top up at minniai.com/account, or use your own key."
)


def _refused(status, cause, message=None, **more):
    code = "limit_reached" if status == 402 else "rate_limited"
    error = {"code": code, "cause": cause, "window": None, **more}
    return (status, {"error": {**error, **({"message": message} if message else {})}})


def _case_service_words(status, cause, message, more, shown):
    route = Route(_refused(status, cause, message, **more))
    err = _failure(route, KIMI)
    assert str(err) == shown
    assert len(route.requests) == 1


def test_a_late_payment_says_so_and_never_to_subscribe(monkeypatch):
    """The service refuses a late payment like no plan, and the person was told to subscribe."""
    states = iter(["past_due", "none"])
    monkeypatch.setattr(pro, "usage", lambda: {"payment_state": next(states)})
    refused = _refused(402, "pro_required", "Pro models need a plan.")
    assert str(_failure(Route(refused), KIMI)) == pro.LATE_CALL
    assert str(_failure(Route(refused), KIMI)) == pro.NO_PLAN
    late = {"status": "past_due", "payment_state": "past_due", "windows": {}}
    assert pro.usage_label(late) == "Pro payment late"
    assert pro.usage_label({**late, "payment_state": "none"}) == "No Pro plan"


def test_a_refusal_minnicode_has_no_words_for_shows_the_services_own():
    from tests.cases import each_case

    low = {"balance_usd": 0.5, "call_max_usd": 0.62, "models_that_fit": [FLASH]}
    each_case(
        _case_service_words,
        "status, cause, message, more, shown",
        [
            (402, "pro_balance_low", LOW, {**low, "actions": ["switch_model", "top_up"]}, LOW),
            (402, "pro_new_rule", "A new rule.", {}, "A new rule."),
            (402, "pro_new_rule", "One\x1b[31m\nline\u202e.", {}, "One [31m line ."),
            (402, "pro_new_rule", "x" * 5000, {}, "x" * pro.SAID_MAX),
            (402, "pro_new_rule", None, {}, pro.USED_UP),
            # Most of an hour to clear: said at once, not waited out.
            (
                429,
                "pro_burn",
                "It clears at 14:05.",
                {"retry_after_s": 2400},
                "It clears at 14:05.",
            ),
        ],
    )


def test_a_pro_refusal_never_names_an_openrouter_key():
    err = _failure(Route(_refused(403, "pro_new_rule", "This needs more credit.")), KIMI)
    assert "This needs more credit." in str(err)
    assert "OpenRouter key" not in str(err)


def test_a_cause_behind_the_route_shows_the_services_words():
    from minni_code.llm import plan, providers

    (cand,) = plan.pro_plan(KIMI, "tok-1")
    body = json.dumps({"error": {"code": "upstream_error", "cause": "new", "message": "Say less."}})
    failed = plan.permanent(cand, providers.ProviderHTTPError(502, body, {}))
    assert failed.detail == "Say less." and failed.retryable


def test_two_requests_running_waits_and_tries_again():
    route = Route(
        (429, {"error": {"code": "rate_limited", "cause": "pro_concurrency", "retry_after_s": 5}}),
        (200, _sse()),
    )
    events = _stream(_client(route, nvidia="nvapi-k"))
    assert any(t == "done" for t, _ in events)
    assert all(str(r.url) == PRO_URL for r in route.requests)


def test_a_pro_model_with_no_seller_says_it_is_busy():
    from minni_code.llm import plan

    error = {"code": "upstream_overloaded", "cause": "no_seller", "retryable": True}
    exc = type("E", (Exception,), {"status_code": 503, "text": json.dumps({"error": error})})()
    (cand,) = plan.pro_plan(KIMI, "tok-1")
    failed = plan.permanent(cand, exc)
    assert failed.retryable
    assert failed.detail == pro.NO_SELLER.format(model="Kimi K3.1 Pro")
    route = Route((503, {"error": error}), (200, _sse()))
    assert any(t == "done" for t, _ in _stream(_client(route), KIMI))  # tried again, answered


def _case_refusal_words(status, body, says):
    route = Route((status, body))
    err = _failure(route, KIMI)
    assert says in str(err)
    assert len(route.requests) == 1


def test_a_model_not_in_pro_and_pro_not_open_are_said_plainly():
    from tests.cases import each_case

    each_case(
        _case_refusal_words,
        "status, body, says",
        [
            (
                400,
                {"error": {"code": "invalid_request", "cause": "model_not_in_pro"}},
                "is not a MinniCode Pro model",
            ),
            (404, {"detail": "Not Found"}, "MinniCode Pro is not open yet"),
        ],
    )


def test_a_busy_pro_model_never_falls_to_the_users_other_keys():
    route = Route(*[(503, {"error": {"code": "upstream_overloaded"}})] * 40)
    with pytest.raises(BackendError):
        _stream(_client(route, nvidia="nvapi-k", openrouter="sk-or-k"))
    assert route.requests and all(str(r.url) == PRO_URL for r in route.requests)


def test_no_pro_message_says_free():
    words = [
        pro.SIGN_IN,
        pro.SIGNED_OUT,
        pro.NOT_OPEN,
        pro.NOT_A_PRO_MODEL,
        pro.BUSY,
        pro.NO_PLAN,
        pro.USED_UP,
        *pro._WINDOW_WORDS.values(),
        *pro._ACTION_WORDS.values(),
    ]
    from minni_code.cli import models_screen, onboarding

    words += [models_screen.PRO_ABOUT, models_screen.PRO_SIGN_IN, models_screen.PRO_PICK]
    words += [pro.PAST_DUE, pro.NO_ANSWER, pro.SIGN_IN_AGAIN, onboarding.PRO_SUBSCRIBE]
    words += [onboarding.PRO_OPENED, onboarding.PRO_ADDRESS, onboarding.PRO_NOT_YET]
    words.append(pro.limit_text(json.dumps(_limit("pro_weekly", "weekly", ["top_up"])[1])))
    for text in words:
        assert not re.search(r"\bfree", text, re.IGNORECASE), text


def test_the_start_route_is_pro_only_when_the_person_picked_it():
    assert config_module.default_route("", "", False, "", "pro") == ("pro", FLASH)
    assert config_module.default_route("nvapi-k", "", False, "", "")[0] == "nvidia"
    # Never reached by falling through: not set up, it is never in the list.
    assert "pro" not in config_module.available_providers("nvapi-k", "sk-or-k", True, "m")
    picked = type("C", (), {"start_provider": "pro", "provider": "pro"})()
    assert config_module.available_of(picked) == ["pro"]
    assert config_module.DEFAULT_MODELS["pro"] == FLASH


def test_the_three_pro_models_are_listed_with_flash_first_picked():
    client = _client(Route())
    rows = [r for r in client.every_model() if r[0] == "pro"]
    assert [r[1] for r in rows] == list(pro.MODEL_IDS)
    listed = client.list_models("pro")["providers"]["pro"]
    assert listed["default_model"] == FLASH
    from minni_code.cli import model_search, ui

    assert model_search.price_label(model_search.Row("pro", KIMI)) == "your MinniCode Pro plan"
    assert ui.model_status("pro", FLASH) == "DeepSeek V4.1 Flash · MinniCode Pro"


def test_the_status_line_shows_the_allowance_used(monkeypatch):
    data = {
        "plan": "pro",
        "status": "active",
        "windows": {"monthly": {"used_usd": 11.3, "limit_usd": 20.0}},
        "topup": {"balance_usd": 8.4},
    }
    assert pro.usage_label(data) == "Pro $11.30 of $20 this month, top-up $8.40 left"
    data["topup"] = {"balance_usd": 0}
    assert pro.usage_label(data) == "Pro $11.30 of $20 this month"
    data["windows"] = {
        "five_hour": {"used_usd": 2.0, "limit_usd": 4.0, "used_percent": 50.0},
        "weekly": {"used_usd": 2.0, "limit_usd": 10.0, "used_percent": 20},
        "monthly": {"used_usd": 2.46, "limit_usd": 20.0, "used_percent": 12.3},
    }
    assert pro.usage_label(data) == "Pro used: month 12.3%, week 20%, 5 hours 50%"
    data["topup"] = {"balance_usd": 8.4}
    label = pro.usage_label(data)
    assert label == "Pro used: month 12.3%, week 20%, 5 hours 50%, top-up $8.40 left"
    from minni_code.cli import ui

    monkeypatch.setattr(ui, "_line_width", lambda: 80)
    line = "".join(t for _, t in ui.status_bar_text("pro", FLASH, label, "", folder="myapp"))
    assert "Pro: month 12.3%, week 20%, 5 hours 50%" in line  # no share is cut at 80 columns
    assert pro.usage_label({"plan": "none", "status": "none", "topup": {"balance_usd": 3}}) == (
        "Pro top-up $3.00 left"
    )
    assert pro.usage_label({"plan": "none", "status": "none", "topup": {}}) == "No Pro plan"
    assert pro.usage_label(None) == ""


def test_a_status_is_sent_again_only_when_the_allowance_changed(monkeypatch):
    """Desktop has no redraw of its own: the figure after a turn came with the next message."""
    answers = [10, 10, 20]

    def usage():
        pct = answers.pop(0)
        data = {"status": "active", "windows": {"monthly": {"used_percent": pct}}}
        pro._usage.update(data=data, at=0.0, who=None)
        return data

    class Now:
        def __init__(self, target, **_):
            self.start = target

    monkeypatch.setattr(pro, "usage", usage)
    monkeypatch.setattr(pro.threading, "Thread", Now)
    heard = []
    for _ in range(3):
        pro.status_label(changed=lambda: heard.append(pro.usage_label(pro._usage["data"])))
    assert heard == ["Pro used: month 10%", "Pro used: month 20%"]


def test_usage_is_read_with_the_token_and_kept_for_a_minute():
    seen = []

    def answer(request):
        seen.append(request)
        return httpx.Response(200, json={"plan": "pro", "status": "active", "windows": {}})

    http = httpx.Client(transport=httpx.MockTransport(answer))
    assert pro.usage(http, now=1000.0)["plan"] == "pro"
    assert pro.usage(http, now=1030.0)["plan"] == "pro"
    assert len(seen) == 1
    assert str(seen[0].url) == "https://minniai.com/api/v1/account/usage"
    assert seen[0].headers["authorization"] == "Bearer tok-1"
    pro.spent()
    pro.usage(http, now=1031.0)
    assert len(seen) == 2  # a finished call reads the allowance again


def test_the_reset_time_is_this_computers_time():
    text = pro.limit_text(
        json.dumps(_limit("pro_weekly", "weekly", [], resets="2026-12-16T14:05:00Z")[1])
    )
    assert re.search(r"It resets \w{3} \d{1,2} \w{3} \d{2}:\d{2}\.", text), text


def test_a_pro_session_never_moves_to_a_fallback_model():
    from minni_code.engine import agent

    cfg = type("C", (), {"provider": "pro", "model": KIMI, "fallback_models": ["x/y:free"]})()
    gone = BackendError("pro provider error (HTTP 404): model not found")
    assert not agent.switch_to_fallback_model(_Quiet(), cfg, _client(Route()), gone)
    assert cfg.model == KIMI


class _Quiet:
    def print(self, *a, **k):
        pass


def test_a_pro_session_is_asked_for_no_key_of_its_own():
    """A signed-in Pro user with no NVIDIA or OpenRouter key was sent to the key screen at every
    launch, and a one-shot run exited 2 with the key help."""
    from types import SimpleNamespace

    from minni_code import __main__ as main_mod

    cfg = SimpleNamespace(provider="pro", openrouter_api_key="", nvidia_api_key="")

    def refuse():
        raise AssertionError("no key prompt for MinniCode Pro")

    main_mod.require_a_key(cfg, interactive=True, ask=refuse)
    main_mod.require_a_key(cfg, interactive=False)  # a one-shot run: no exit 2


def _case_wait_words(message, reason):
    from minni_code.llm import direct, plan
    from minni_code.llm.client import MinniClient

    body = json.dumps(
        {"error": {"cause": "pro_concurrency", "retry_after_s": 5, "message": message}}
    )
    from minni_code.llm import providers

    exc = providers.ProviderHTTPError(429, body, {"Retry-After": "5"})
    cand = plan.pro_plan(FLASH, "tok")[0]
    failed = plan.permanent(cand, exc)
    info = MinniClient._retry_info(direct._error(failed), 0, 5.0)
    assert info["reason"] == reason


def test_the_concurrency_wait_says_it_is_pro():
    """The third request waited under a bare "rate limit reached". One other open reply can be
    enough since contract v1.13, so the service's words are shown."""
    from tests.cases import each_case

    other = "Your other open reply may use what you have left; wait for it to finish"
    each_case(_case_wait_words, "message, reason", [(other, other), (None, pro.BUSY_REASON)])


def test_a_held_token_is_dropped_when_another_account_signs_in_or_out(monkeypatch):
    """A running session went on billing the old account for up to 10 minutes after
    a sign-out or a switch, done in that session, Desktop or another terminal."""

    def signed_in_as(email):
        found = {"email": email, "refresh_token": "r"} if email else None
        monkeypatch.setattr(account, "saved", lambda: found)

    assert pro.token() == pro.token() == "tok-1"
    signed_in_as("other@b.c")
    assert pro.token() == "tok-2"
    signed_in_as(None)
    route = Route((200, _sse()))
    assert "minnicode login" in str(_failure(route))
    assert route.requests == []  # signed out: nothing is sent


def _me(level, state):
    return (200, {"email": "a@b.c", "level": level, "payment_state": state})


def _plan_case(answers, expected):
    pro._reset_for_tests()
    http = httpx.Client(transport=httpx.MockTransport(Route(*answers)))
    try:
        got = pro.plan(http)
    except pro.NoAnswer as e:
        got = str(e)
    assert got == expected


def test_the_plan_is_what_the_service_says_and_never_a_guess():
    each_case(
        _plan_case,
        "answers, expected",
        [
            ([_me("pro", "active")], pro.ON),  # a given plan answers the same, Pro open or not
            ([_me("pro", "ending")], pro.ON),
            ([_me("pro", "past_due")], pro.LATE),
            ([_me("free", "none"), (200, {"models": []})], pro.NONE),
            ([_me("free", "canceled"), (200, {"models": []})], pro.NONE),
            ([_me("free", "none"), (404, {"detail": "Not Found"})], pro.CLOSED),
            ([(401, {}), _me("pro", "active")], pro.ON),  # a stale token is renewed once
            ([], pro.NO_ANSWER),  # offline
            ([(503, {})], pro.NO_ANSWER),
            ([_me("free", "none"), (503, {})], pro.NO_ANSWER),
        ],
    )


def test_pro_is_the_start_only_once_the_account_has_the_plan(monkeypatch):
    """A person with no plan read "Sessions start on MinniCode Pro" and first heard that
    they had none when a message was refused."""
    import io

    from rich.console import Console

    from minni_code.cli import onboarding, settings

    console = Console(file=io.StringIO(), width=100)
    saved, opened, cards = [], [], []
    monkeypatch.setattr(settings, "save_user_settings", saved.append)
    monkeypatch.setattr(account, "_open_browser", lambda url: opened.append(url) or True)
    plans = iter([pro.NONE, pro.NONE, pro.ON])
    monkeypatch.setattr(pro, "plan", lambda: next(plans))
    picks = iter(["subscribe", "paid", "paid"])

    def choose(title, text, rows, default):
        assert saved == []  # nothing is the start while the plan is not there
        cards.append(text)
        return next(picks)

    assert onboarding.choose_pro(console, choose) is True
    assert opened == ["https://minniai.com/account?then=subscribe"]
    assert saved == [{"start_provider": "pro"}]
    assert onboarding.PRO_OPENED in cards[1] and onboarding.PRO_NOT_YET in cards[2]
    # No plan to be had, a late payment, no answer: said, and nothing changes.
    for state, words in ((pro.CLOSED, pro.NOT_OPEN), (pro.LATE, pro.PAST_DUE)):
        monkeypatch.setattr(pro, "plan", lambda state=state: state)
        heard = []
        assert onboarding.pro_plan_ready(console, choose, heard.append) is False
        assert heard == [words]
    assert len(saved) == 1


def _bill(state, ends="2027-01-16T12:00:00Z", level="pro"):
    return [(200, {"level": level, "payment_state": state, "period_end": ends})]


def _billing_case(answers, expected):
    pro._reset_for_tests()
    http = httpx.Client(transport=httpx.MockTransport(Route(*answers)))
    assert pro.billing(http) == expected


def test_only_a_paid_plan_has_billing_to_manage():
    each_case(
        _billing_case,
        "answers, expected",
        [
            (_bill("active"), (pro.PAYING, "")),
            (_bill("past_due"), (pro.LATE, "")),  # cancelled too or not: paused, so no last day
            (_bill("ending"), (pro.ENDING, "16 January 2027")),
            (_bill("ending", "2027-01-16T00:30:00Z"), (pro.ENDING, "16 January 2027")),  # UTC
            (_bill("ending", None), (pro.ENDING, "")),
            (_bill("active", None), (pro.OTHER, "")),  # a plan Minni gave has no end
            (_bill("canceled", level="free"), (pro.OTHER, "")),
            ([], (pro.OTHER, "")),  # offline
        ],
    )


def test_the_card_offers_billing_only_to_a_person_who_pays(monkeypatch):
    from minni_code.cli import onboarding

    opened, cards = [], []
    monkeypatch.setattr(account, "_open_browser", lambda url: opened.append(url) or True)

    def card(billing, *picks):
        answers = iter(picks)
        cards.clear()

        def choose(title, text, rows, default):
            cards.append((text, [value for value, _ in rows]))
            return next(answers)

        return onboarding.pro_card(choose, "On.", [("back", "Back")], "back", billing)

    assert card((pro.PAYING, ""), "account", "back") == "back"
    assert opened == ["https://minniai.com/account"]
    assert cards[0] == ("On.", ["account", "back"])
    assert onboarding.PRO_BILLING_OPENED in cards[1][0]
    card((pro.ENDING, "16 January 2027"), "back")
    assert cards == [(f"On.\n{onboarding.pro_ending('16 January 2027')}", ["back"])]
    card((pro.OTHER, ""), "back")
    assert cards == [("On.", ["back"])]
