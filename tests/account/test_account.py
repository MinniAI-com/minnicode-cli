"""The MinniCode account (account.py): the terminal can go on without one on the person's own key,
the password is never kept, and only a clear no from minniai.com signs the computer out."""

import html
import io
import json
import os
import socket
import subprocess
import sys
import threading
import time
from urllib.parse import parse_qs, urlencode, urlsplit

import httpx
import pytest
from rich.console import Console

from minni_code import account
from minni_code.mcp import tokens
from tests.cases import each_case

PASSWORD = "correct horse battery"


@pytest.fixture(autouse=True)
def _own_store(tmp_path, monkeypatch):
    monkeypatch.setenv("MINNI_CODE_HOME", str(tmp_path))
    monkeypatch.delenv(account.OFF_ENV, raising=False)
    monkeypatch.delenv(account.URL_ENV, raising=False)
    monkeypatch.delenv("MINNI_FLEET_CHILD", raising=False)
    monkeypatch.delenv("MINNI_RUN_PARENT", raising=False)
    store = tokens.TokenStore(None, tokens._File(tmp_path / "tokens.json"))
    monkeypatch.setattr(account, "_store", lambda: store)
    return store


def service(handler, google=False, signup=True, password=True):
    """minniai.com, played by `handler(path, body) -> (status, json)`; keeps every request it
    hands to the handler. It answers which ways to sign in are on (`/methods`) by itself."""
    seen = []

    def respond(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/methods"):
            ways = {"password": password, "google": google, "signup": False, "signup_code": signup}
            return httpx.Response(200, json=ways)
        body = json.loads(request.content or b"{}")
        seen.append((request, body))
        status, data = handler(request.url.path, body)
        return httpx.Response(status, json=data)

    client = httpx.Client(transport=httpx.MockTransport(respond))
    client.seen = seen
    return client


def tokens_for(email="dev@example.com", refresh="r1"):
    return {"access_token": "a", "refresh_token": refresh, "expires_in": 900, "email": email}


def down(request):
    raise httpx.ConnectError("no network")


OFFLINE = httpx.Client(transport=httpx.MockTransport(down))


def test_sign_in_keeps_the_email_and_token_and_never_the_password(_own_store, tmp_path):
    http = service(lambda path, body: (200, tokens_for()))
    assert account.sign_in(" dev@example.com ", PASSWORD, http) == "dev@example.com"
    request, body = http.seen[0]
    assert str(request.url) == "https://minniai.com/api/v1/account/login"
    assert body["email"] == "dev@example.com" and body["password"] == PASSWORD
    assert body["client"] == "minnicode"
    assert request.headers["user-agent"].startswith("MinniCode/")
    assert account.saved()["refresh_token"] == "r1"
    kept = "".join(p.read_text(encoding="utf-8") for p in tmp_path.rglob("*") if p.is_file())
    assert PASSWORD not in kept


def test_a_wrong_password_says_why_and_keeps_nothing():
    http = service(lambda path, body: (401, {"detail": "wrong email or password"}))
    with pytest.raises(account.AccountError, match="Wrong email or password."):
        account.sign_in("dev@example.com", "nope nope nope", http)
    assert account.saved() is None


def test_sign_in_never_creates_an_account():
    http = service(lambda path, body: (401, {"detail": "wrong email or password"}))
    with pytest.raises(account.AccountError):
        account.sign_in("new@example.com", PASSWORD, http)
    assert [r.url.path for r, _ in http.seen] == ["/api/v1/account/login"]


def test_a_failure_of_the_service_is_never_a_sign_in_or_a_new_account():
    for status in (500, 502, 429):
        http = service(lambda path, body, s=status: (s, {}))
        with pytest.raises(account.AccountError):
            account.sign_in("dev@example.com", PASSWORD, http)
        assert len(http.seen) == 1 and account.saved() is None
    with pytest.raises(account.AccountError, match="did not answer"):
        account.sign_in("dev@example.com", PASSWORD, OFFLINE)


def test_a_fresh_sign_in_is_not_renewed():
    account.sign_in("dev@example.com", PASSWORD, service(lambda p, b: (200, tokens_for())))
    assert account.check(OFFLINE) == "dev@example.com"


def test_a_day_old_sign_in_is_renewed_and_the_token_rotates():
    account.sign_in("dev@example.com", PASSWORD, service(lambda p, b: (200, tokens_for())))
    http = service(lambda path, body: (200, tokens_for(refresh="r2")))
    later = account.saved()["renewed_at"] + account.RENEW_EVERY_S + 5
    assert account.check(http, now=later) == "dev@example.com"
    assert http.seen[0][1] == {"refresh_token": "r1"}
    assert account.saved()["refresh_token"] == "r2"


def test_a_renewal_time_in_the_future_is_renewed_now():
    # A clock set back, or an edited file: the age was negative and never reached a day, so
    # the sign-in was never renewed.
    account.sign_in("dev@example.com", PASSWORD, service(lambda p, b: (200, tokens_for())))
    http = service(lambda path, body: (200, tokens_for(refresh="r2")))
    earlier = account.saved()["renewed_at"] - 3600
    assert account.check(http, now=earlier) == "dev@example.com"
    assert http.seen and account.saved()["refresh_token"] == "r2"


def test_no_network_keeps_the_sign_in_for_30_days_and_no_longer():
    account.sign_in("dev@example.com", PASSWORD, service(lambda p, b: (200, tokens_for())))
    at = account.saved()["renewed_at"]
    assert account.check(OFFLINE, now=at + 29 * 86400) == "dev@example.com"
    with pytest.raises(account.AccountError, match="30 days"):
        account.check(OFFLINE, now=at + 31 * 86400)
    assert account.saved() is not None  # kept: the network may come back


def test_a_server_error_at_renewal_does_not_sign_out():
    account.sign_in("dev@example.com", PASSWORD, service(lambda p, b: (200, tokens_for())))
    at = account.saved()["renewed_at"]
    http = service(lambda path, body: (503, {}))
    assert account.check(http, now=at + 2 * 86400) == "dev@example.com"
    assert account.saved()["refresh_token"] == "r1"


def test_a_clear_no_at_renewal_signs_out():
    account.sign_in("dev@example.com", PASSWORD, service(lambda p, b: (200, tokens_for())))
    at = account.saved()["renewed_at"]
    http = service(lambda path, body: (401, {"detail": "sign in again"}))
    with pytest.raises(account.SignedOut):
        account.check(http, now=at + 2 * 86400)
    assert account.saved() is None


def test_sign_out_forgets_here_even_when_the_service_is_down():
    account.sign_in("dev@example.com", PASSWORD, service(lambda p, b: (200, tokens_for())))
    account.sign_out(OFFLINE)
    assert account.saved() is None
    account.sign_in("dev@example.com", PASSWORD, service(lambda p, b: (200, tokens_for())))
    http = service(lambda path, body: (204, {}))
    account.sign_out(http)
    assert http.seen[0][0].url.path.endswith("/logout") and http.seen[0][1] == {
        "refresh_token": "r1"
    }


def _run_terminal(tmp_path, signed_in: bool, model_replies: list, **settings):
    """`minnicode -p hi` as an installed release runs it (no MINNICODE_NO_ACCOUNT), in a scratch
    home whose model is the scenarios' stand-in. Returns (exit code, what it printed, the number
    of model requests). minniai.com is a closed local port: nothing reaches it."""
    from tests.scenarios.harness import MODEL, StandIn

    stand_in = StandIn(model_replies)
    home, project = tmp_path / "run-home", tmp_path / "run-proj"
    home.mkdir()
    project.mkdir()
    config = {"local_port": stand_in.port, "local_model": MODEL, "start_provider": "local"}
    config = {k: v for k, v in {**config, **settings}.items() if v is not None}
    (home / "config.json").write_text(json.dumps(config), encoding="utf-8")
    if signed_in:
        session = {"email": "dev@example.com", "refresh_token": "r1", "renewed_at": time.time()}
        tokens._File(home / "mcp" / "tokens.json").put(account._KEY, json.dumps(session))
    env = {k: v for k, v in os.environ.items() if not k.startswith(("MINNI", "MINNICODE"))}
    env.update(
        MINNI_CODE_HOME=str(home),
        MINNICODE_WORKSPACE=str(tmp_path / "run-ws"),
        MINNI_CODE_TOKEN_STORE="file",
        MINNICODE_NO_NOTICES="1",
        MINNICODE_ACCOUNT_URL="http://127.0.0.1:9",
    )
    try:
        done = subprocess.run(
            [sys.executable, "-m", "minni_code", "-p", "hi"],
            cwd=project,
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=120,
            stdin=subprocess.DEVNULL,
        )
    finally:
        stand_in.close()
    return done.returncode, done.stdout + done.stderr, stand_in.requests


def test_a_signed_out_run_on_the_persons_own_model_goes_on(tmp_path):
    """No account is needed on a model of the person's own, and a run that cannot ask says
    nothing about one."""
    code, said, requests = _run_terminal(
        tmp_path, signed_in=False, model_replies=[{"text": "Hello from the stand-in."}]
    )
    assert code == 0, said
    assert "Hello from the stand-in." in said and "minnicode login" not in said
    assert requests >= 1


def test_a_signed_out_run_on_minnicode_pro_says_to_sign_in(tmp_path):
    from minni_code.llm import pro

    code, said, requests = _run_terminal(
        tmp_path, signed_in=False, model_replies=[], start_provider="pro"
    )
    assert code != 0 and pro.SIGN_IN in " ".join(said.split()), said
    assert requests == 0


def test_a_signed_out_run_with_no_model_of_its_own_stops_before_any_model_call(tmp_path):
    code, said, requests = _run_terminal(
        tmp_path,
        signed_in=False,
        model_replies=[],
        local_port=None,
        local_model=None,
        start_provider=None,
    )
    assert code == 2 and account.SIGN_IN_FIRST in said
    assert requests == 0


def test_a_signed_in_user_on_their_own_model_works_as_before(tmp_path):
    code, said, requests = _run_terminal(
        tmp_path, signed_in=True, model_replies=[{"text": "Hello from the stand-in."}]
    )
    assert code == 0, said
    assert "Hello from the stand-in." in said and account.SIGN_IN_FIRST not in said
    assert requests >= 1


def test_the_launch_gate_comes_before_the_model_key():
    import inspect

    from minni_code import __main__ as entry

    source = inspect.getsource(entry._main)
    gate = source.index("account.require(interactive=interactive, own_key=own_key_set(cfg))")
    assert gate < source.index("require_a_key(cfg, interactive=interactive)")
    assert gate < source.index("run_session(")


def _start(answers, http):
    """An interactive start at the launch gate. Returns (what require gave, what it printed)."""
    left, out = iter(answers), io.StringIO()
    console = Console(file=out, width=100, highlight=False)
    console.input = lambda prompt="", **kw: out.write(prompt) and next(left)
    return account.require(True, console, http=http), " ".join(out.getvalue().split())


def test_going_on_without_an_account_is_asked_once():
    http = service(lambda path, body: (500, {}), google=True, password=False)
    who, said = _start(["k"], http)
    assert who == "" and account.skipped() and http.seen == []
    assert account.SKIP_WORDS in said and account.SKIPPED in said
    assert _start([], http) == ("", "")  # the next start asks nothing and says nothing
    assert account.require(False, http=http) == ""


def test_going_on_without_an_account_needs_no_answer_from_minniai_com():
    who, said = _start(["k"], OFFLINE)
    assert who == "" and account.skipped() and account.SKIPPED in said


def test_with_no_sign_in_switched_on_the_start_still_goes_on_without_one():
    who, said = _start(["k"], service(lambda p, b: (500, {}), google=False, password=False))
    assert who == "" and account.NO_WAY_IN in said and account.skipped()


def test_a_choice_that_cannot_be_saved_still_goes_on_and_says_so(monkeypatch):
    from minni_code.cli import settings

    def full(*a, **k):
        raise OSError("disk full")

    monkeypatch.setattr(settings, "save_user_settings", full)
    who, said = _start(["k"], OFFLINE)
    assert who == "" and account.SKIPPED_ONCE in said and account.SKIPPED not in said


def test_signing_in_later_replaces_the_choice_so_a_sign_out_asks_again():
    _start(["k"], OFFLINE)
    _signed_in_now()
    assert not account.skipped()
    account.sign_out(OFFLINE)
    asked = []
    account.require(True, Console(file=io.StringIO()), lambda c: asked.append(1) or "x")
    assert asked == [1]


def test_the_choice_changes_nothing_for_desktop():
    before = account.status(OFFLINE)
    _start(["k"], OFFLINE)
    assert account.required() and account.status(OFFLINE) == before
    assert before["required"] and not before["signed_in"]


def test_only_the_terminals_start_offers_to_go_on_without_an_account():
    """`minnicode login` and MinniCode Pro's sign-in are a sign-in the person asked for."""
    http = service(lambda path, body: (500, {}))
    who, said, _ = _terminal(["k", "q"], [], http)
    assert who == "" and account.SKIP_WORDS not in said and not account.skipped()


def _signed_in_now():
    account._keep(tokens_for())


def test_a_signed_in_start_is_not_asked():
    _signed_in_now()

    def never(console):
        raise AssertionError("asked")

    assert account.require(True, Console(file=io.StringIO()), never) == "dev@example.com"


def test_a_signed_out_start_asks_and_goes_on_once_signed_in():
    asked = []

    def sign_in_here(console):
        asked.append(True)
        _signed_in_now()
        return "dev@example.com"

    assert account.require(True, Console(file=io.StringIO()), sign_in_here) == "dev@example.com"
    assert asked == [True]


def test_creating_an_account_from_the_launch_gate_signs_in():
    def handler(path, body):
        if path.endswith("/signup/start"):
            return 202, {}
        return 201, tokens_for("new@example.com")

    http = service(handler)
    answers = iter(["2", "new@example.com", "12345678"])
    hidden = iter([PASSWORD, PASSWORD])
    out = io.StringIO()
    console = Console(file=out, width=100, highlight=False)
    who = account.require(
        True,
        console,
        lambda c: account.ask(c, lambda prompt: next(answers), lambda prompt: next(hidden), http),
    )
    assert who == "new@example.com" and account.email() == "new@example.com"


def test_quitting_the_sign_in_stops_minnicode(capsys):
    with pytest.raises(SystemExit) as stopped:
        account.require(True, Console(file=io.StringIO()), lambda console: "")
    assert stopped.value.code == 0


def test_a_run_that_cannot_ask_exits_2_with_the_steps(capsys):
    with pytest.raises(SystemExit) as stopped:
        account.require(False, ask_with=lambda console: "never asked")
    assert stopped.value.code == 2
    assert account.SIGN_IN_FIRST in capsys.readouterr().err


def test_signing_out_brings_the_sign_in_back():
    _signed_in_now()
    account.sign_out(service(lambda path, body: (204, {})))
    asked = []
    account.require(True, Console(file=io.StringIO()), lambda c: asked.append(1) or "x@example.com")
    assert asked == [1]


def test_a_sign_in_the_service_ended_asks_again_and_says_why():
    _signed_in_now()
    saved = account.saved()
    saved["renewed_at"] = 0
    account._store().put(account._KEY, json.dumps(saved))
    http = service(lambda path, body: (401, {"detail": "ended"}))
    out = io.StringIO()
    asked = []
    account.require(True, Console(file=out, width=100), lambda c: asked.append(1) or "x", http)
    assert asked == [1] and out.getvalue().strip()


def test_a_fleet_child_is_never_asked(monkeypatch):
    monkeypatch.setenv("MINNI_FLEET_CHILD", "1")

    def never(console):
        raise AssertionError("asked")

    assert account.require(False, ask_with=never) == ""


def test_logout_says_the_next_start_asks(capsys, monkeypatch):
    _signed_in_now()
    monkeypatch.setattr(account, "_post", lambda *a, **k: (204, {}))  # never minniai.com
    assert account.main("logout") == 0
    assert account.SIGNED_OUT_NEXT in capsys.readouterr().out


def test_the_gate_asks_at_a_terminal_and_reads_the_password_hidden():
    http = service(lambda path, body: (200, tokens_for()))
    out = io.StringIO()
    console = Console(file=out, width=100, highlight=False)
    answers = iter(["1", "dev@example.com"])
    hidden = []

    def secret(prompt):
        hidden.append(prompt)
        return PASSWORD

    assert account.ask(console, lambda p: next(answers), secret, http) == "dev@example.com"
    assert hidden == ["Password: "] and PASSWORD not in out.getvalue()


def _terminal(texts, secrets, http):
    out = io.StringIO()
    console = Console(file=out, width=100, highlight=False)
    answers, hidden, prompts = iter(texts), iter(secrets), []

    def text(prompt):
        prompts.append(prompt)
        return next(answers)

    def secret(prompt):
        prompts.append(prompt)
        return next(hidden)

    who = account.ask(console, text, secret, http)
    return who, out.getvalue(), prompts


def test_the_terminal_sends_nothing_for_text_that_is_not_an_email():
    http = service(lambda path, body: (200, tokens_for()))
    who, said, prompts = _terminal(["1", "notanemail", "1", "a b@example.com", "q"], [], http)
    assert who == "" and http.seen == []
    assert said.count("That is not an email address.") == 2
    assert not any(p.startswith("Password") for p in prompts)


def test_after_a_wrong_password_the_terminal_keeps_the_email_on_enter():
    replies = iter([(401, {"detail": "wrong email or password"}), (200, tokens_for())])
    http = service(lambda path, body: next(replies))
    who, said, prompts = _terminal(["1", "dev@example.com", "1", ""], ["nope", PASSWORD], http)
    assert who == "dev@example.com"
    assert "Email (Enter for dev@example.com): " in prompts
    assert [body["email"] for _, body in http.seen] == ["dev@example.com"] * 2


def test_the_terminal_says_which_keys_it_takes_and_when_the_tries_are_used_up():
    http = service(lambda path, body: (401, {"detail": "wrong email or password"}))
    texts = ["9"] + ["1", "dev@example.com"] * account.MAX_TRIES
    who, said, _ = _terminal(texts, ["nope"] * account.MAX_TRIES, http)
    assert who == "" and len(http.seen) == account.MAX_TRIES
    assert "Type 1, 2, 3 or q." in said  # a wrong key is not a try
    assert said.rstrip().endswith(account.TOO_MANY_TRIES)


def test_the_app_sends_nothing_for_text_that_is_not_an_email_and_ends_after_five_tries():
    http = service(lambda path, body: (200, tokens_for()))
    said = []
    with pytest.raises(account.AccountError, match="five tries"):
        account.ask_in_app(lambda *a: "in", lambda *a: "notanemail", said.append, http)
    assert said == [account.NOT_AN_EMAIL] * account.MAX_TRIES and http.seen == []


def test_a_no_for_a_token_another_minnicode_already_renewed_keeps_the_new_sign_in():
    account.sign_in("dev@example.com", PASSWORD, service(lambda p, b: (200, tokens_for())))

    def other_renewed_first(path, body):
        assert body["refresh_token"] == "r1"
        account._keep(tokens_for(refresh="r2"))  # Desktop renewed while this call was out
        return 401, {"detail": "sign in again"}

    assert account.renew(service(other_renewed_first))["refresh_token"] == "r2"
    assert account.saved()["refresh_token"] == "r2"


def test_an_email_with_a_bracket_is_printed_as_typed_and_stops_nothing(monkeypatch):
    # The real prompt: Console.input reads its prompt as markup, and "[/" with nothing open
    # raised MarkupError on the second try.
    odd = "a[/b]@example.com"
    replies = iter([(401, {"detail": "wrong [/red] email or password"}), (200, tokens_for(odd))])
    http = service(lambda path, body: next(replies))
    out = io.StringIO()
    console = Console(file=out, width=100, highlight=False)
    typed = iter(["1", odd, "1", ""])
    monkeypatch.setattr("builtins.input", lambda *a: next(typed))
    assert account.ask(console, None, lambda prompt: PASSWORD, http) == odd
    said = out.getvalue()
    assert f"Email (Enter for {odd}): " in said and f"Signed in as {odd}." in said
    assert "Wrong [/red] email or password." in said


def test_signing_in_again_ends_the_sign_in_it_replaces_at_the_service():
    replies = iter(["r1", "r2"])

    def handler(path, body):
        return (204, {}) if path.endswith("/logout") else (200, tokens_for(refresh=next(replies)))

    http = service(handler)
    account.sign_in("dev@example.com", PASSWORD, http)
    account.sign_in("dev@example.com", PASSWORD, http)
    paths = [request.url.path.rsplit("/", 1)[1] for request, _ in http.seen]
    assert paths == ["login", "login", "logout"]
    assert http.seen[-1][1] == {"refresh_token": "r1"}  # the old one, never the new
    assert account.saved()["refresh_token"] == "r2"


def test_login_says_who_is_signed_in_before_asking_again(capsys, monkeypatch):
    account.sign_in("dev@example.com", PASSWORD, service(lambda p, b: (200, tokens_for())))
    monkeypatch.setattr(account, "ask", lambda console: "")
    assert account.main("login") == 1
    assert "signed in as dev@example.com" in capsys.readouterr().out.replace("\n", " ")


def test_a_fleet_child_and_a_checkout_that_says_so_need_no_account(monkeypatch):
    assert account.required()
    monkeypatch.setenv("MINNI_FLEET_CHILD", "1")
    assert not account.required()
    monkeypatch.delenv("MINNI_FLEET_CHILD")
    monkeypatch.setenv(account.OFF_ENV, "1")
    assert not account.required()
    # The installed MinniCode ignores the variable.
    monkeypatch.setattr(account, "_source", lambda: False)
    assert account.required()


def test_only_a_checkout_may_point_at_a_service_on_this_computer(monkeypatch):
    assert account.base_url() == "https://minniai.com/api/v1/account"
    monkeypatch.setenv(account.URL_ENV, "http://127.0.0.1:8081")
    assert account.base_url() == "http://127.0.0.1:8081/api/v1/account"
    for other in ("https://evil.example", "http://10.0.0.5:80", "http://127.0.0.1.evil.example"):
        monkeypatch.setenv(account.URL_ENV, other)
        assert account.base_url().startswith("https://minniai.com/")
    monkeypatch.setenv(account.URL_ENV, "http://127.0.0.1:8081")
    monkeypatch.setattr(account, "_source", lambda: False)
    assert account.base_url().startswith("https://minniai.com/")


def test_the_app_flow_asks_through_its_dialogs_and_says_what_went_wrong():
    replies = iter([(401, {"detail": "wrong email or password"}), (200, tokens_for())])
    http = service(lambda path, body: next(replies))
    asked, said = [], []

    def ask_text(title, intro, current):
        asked.append(title)
        return "dev@example.com" if title == "Email" else PASSWORD

    who = account.ask_in_app(lambda *a: "in", ask_text, said.append, http)
    assert who == "dev@example.com"
    assert said == ["Wrong email or password."]
    assert asked == ["Email", "Password", "Email", "Password"]


def test_after_a_wrong_password_the_email_is_already_in_the_box():
    replies = iter([(401, {"detail": "wrong email or password"}), (200, tokens_for())])
    http = service(lambda path, body: next(replies))
    offered = []

    def ask_text(title, intro, current):
        if title == "Email":
            offered.append(current)
            return "dev@example.com"
        return PASSWORD

    assert account.ask_in_app(lambda *a: "in", ask_text, lambda t: None, http) == "dev@example.com"
    assert offered == ["", "dev@example.com"]


def test_cancel_ends_the_wait_for_google_and_the_choices_come_back():
    http = service(lambda path, body: (200, tokens_for()), google=True)
    stop = threading.Event()
    stop.set()  # a Cancel left over from an earlier wait must not end this one
    picks, said = iter(["google", "quit"]), []

    def browser(url):
        threading.Timer(0.3, stop.set).start()  # the person presses Cancel
        return True

    started = time.monotonic()
    who = account.ask_in_app(
        lambda *a: next(picks), lambda *a: None, said.append, http, browser, stop=stop
    )
    assert who == "" and time.monotonic() - started < 10
    assert said == [
        "Finish signing in with Google in your browser.",
        "The Google sign-in was cancelled.",
    ]
    assert account.saved() is None


def test_closing_a_dialog_in_the_app_signs_nobody_in():
    http = service(lambda path, body: (200, tokens_for()))
    assert account.ask_in_app(lambda *a: None, lambda *a: "x", lambda t: None, http) == ""
    assert account.ask_in_app(lambda *a: "in", lambda *a: None, lambda t: None, http) == ""
    assert http.seen == [] and account.saved() is None


def test_status_never_raises_and_carries_the_reason():
    assert account.status(OFFLINE) == {
        "required": True,
        "signed_in": False,
        "email": None,
        "note": None,
    }
    account.sign_in("dev@example.com", PASSWORD, service(lambda p, b: (200, tokens_for())))
    assert account.status(OFFLINE)["email"] == "dev@example.com"


# --- Google


class Browser:
    """The person's browser during a Google sign-in: it is handed the address MinniCode opens
    and comes back to MinniCode's own port, the way minniai.com sends it after Google."""

    def __init__(self, back=None, wrong_state_first=False):
        self.back = {"code": "one-time-code"} if back is None else back
        self.wrong_state_first = wrong_state_first
        self.opened = []
        self.statuses = []
        self.pages = []
        self.thread = None

    def __call__(self, url):
        self.opened.append(url)
        if self.back is not False:
            self.thread = threading.Thread(target=self._return, args=(url,), daemon=True)
            self.thread.start()
        return True

    def finished(self):
        """Waits for the browser's own requests: the page now comes after the trade, so the
        sign-in can return a moment before the browser has read it."""
        if self.thread is not None:
            self.thread.join(5)
        return self

    def _return(self, url):
        sent = {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}
        states = (["not-ours", "café"] if self.wrong_state_first else []) + [sent["state"]]
        for state in states:
            query = urlencode({**self.back, "state": state})
            res = httpx.get(f"http://127.0.0.1:{sent['port']}/callback?{query}")
            self.statuses.append(res.status_code)
            self.pages.append(res.text)


def test_google_signs_in_through_the_browser_and_keeps_no_password(_own_store, tmp_path):
    http = service(lambda path, body: (200, tokens_for(refresh="g1")))
    browser, said = Browser(), []
    who = account.sign_in_with_google(said.append, http, browser)
    assert who == "dev@example.com"
    assert said == ["Finish signing in with Google in your browser."]
    where = urlsplit(browser.opened[0])
    assert browser.opened[0].startswith("https://minniai.com/api/v1/account/google/start?")
    sent = {k: v[0] for k, v in parse_qs(where.query).items()}
    assert sent["client"] == "minnicode" and len(sent["state"]) >= 16
    request, body = http.seen[0]
    assert request.url.path == "/api/v1/account/google/exchange"
    assert body["code"] == "one-time-code"
    # the secret never went through the browser; only its hash did
    assert body["verifier"] not in browser.opened[0]
    assert account._challenge(body["verifier"]) == sent["challenge"]
    saved = account.saved()
    assert saved["email"] == "dev@example.com" and saved["refresh_token"] == "g1"
    assert set(saved) == {"email", "refresh_token", "renewed_at"}
    assert body["verifier"] not in (tmp_path / "tokens.json").read_text(encoding="utf-8")


def test_a_callback_without_our_state_is_ignored():
    http = service(lambda path, body: (200, tokens_for()))
    browser = Browser(wrong_state_first=True)
    assert account.sign_in_with_google(None, http, browser) == "dev@example.com"
    # A non-ASCII state too: compare_digest used to raise on it.
    assert browser.finished().statuses == [404, 404, 200]


def test_the_browser_page_says_signed_in_only_after_the_trade(_own_store):
    http = service(lambda path, body: (200, tokens_for()))
    browser = Browser()
    assert account.sign_in_with_google(None, http, browser) == "dev@example.com"
    page = browser.finished().pages[0]
    assert (
        "Welcome to <em>MinniCode</em>" in page
        and "dev@example.com" in page
        and "Not signed in" not in page
    )
    assert http.seen  # the code was traded before the page was sent


def test_a_failed_trade_shows_the_browser_the_reason_not_a_yes(_own_store):
    http = service(lambda path, body: (401, {"detail": "nope"}))
    browser = Browser()
    with pytest.raises(account.AccountError) as e:
        account.sign_in_with_google(None, http, browser)
    page = browser.finished().pages[0]
    assert "Not signed in" in page and "Welcome" not in page
    assert html.escape(str(e.value)) in page
    assert account.saved() is None


def test_an_email_on_the_page_is_text_not_markup(_own_store):
    odd = "<b>x</b>@example.com"
    http = service(lambda path, body: (200, tokens_for(email=odd)))
    browser = Browser()
    assert account.sign_in_with_google(None, http, browser) == odd
    page = browser.finished().pages[0]
    assert "&lt;b&gt;x&lt;/b&gt;@example.com" in page and "<b>x</b>" not in page


def _case_test_a_google_sign_in_that_did_not_finish_says_why_and_keeps_nothing(back, message):
    http = service(lambda path, body: (200, tokens_for()))
    with pytest.raises(account.AccountError, match=message):
        account.sign_in_with_google(None, http, Browser(back))
    assert http.seen == [] and account.saved() is None


def test_a_google_sign_in_that_did_not_finish_says_why_and_keeps_nothing():
    each_case(
        _case_test_a_google_sign_in_that_did_not_finish_says_why_and_keeps_nothing,
        "back, message",
        [
            ({"error": "cancelled"}, "The Google sign-in was cancelled."),
            ({"error": "google"}, "Google could not confirm who you are. Try again."),
            ({"error": "disabled"}, "This account is switched off."),
            ({"error": "limited"}, "Too many sign-ins from your network. Wait 5 minutes"),
            ({"error": "something-new"}, "Google could not confirm who you are. Try again."),
        ],
        autouse=("_own_store",),
    )


def test_a_browser_that_never_comes_back_times_out_and_stops_listening():
    http = service(lambda path, body: (200, tokens_for()))
    browser = Browser(back=False)
    with pytest.raises(account.AccountError, match="not finished in time"):
        account.sign_in_with_google(None, http, browser, wait_s=0.3)
    port = parse_qs(urlsplit(browser.opened[0]).query)["port"][0]
    with pytest.raises(httpx.HTTPError):
        httpx.get(f"http://127.0.0.1:{port}/callback", timeout=2)
    assert http.seen == [] and account.saved() is None


def _idle_then_back(idle, back=True):
    """A browser that first opens a connection and sends nothing (a preconnect), then, when
    `back`, brings the code on a second connection while the first is still open."""

    def open_browser(url):
        sent = {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}
        idle.append(socket.create_connection(("127.0.0.1", int(sent["port"]))))
        if back:
            query = urlencode({"code": "one-time-code", "state": sent["state"]})
            port = sent["port"]
            threading.Thread(
                target=lambda: httpx.get(f"http://127.0.0.1:{port}/callback?{query}", timeout=10),
                daemon=True,
            ).start()
        return True

    return open_browser


def _in_thread(run, seconds=8):
    done: dict = {}

    def go():
        try:
            done["value"] = run()
        except Exception as e:  # noqa: BLE001 - handed back to the test
            done["error"] = e

    thread = threading.Thread(target=go, daemon=True)
    thread.start()
    thread.join(seconds)
    assert not thread.is_alive(), "the sign-in hung on a connection that sent nothing"
    return done


def test_a_silent_connection_never_holds_up_cancel_the_deadline_or_the_real_answer():
    """The listener reads one request at a time; with no socket timeout, a connection that sent
    nothing hung the sign-in, past Cancel and the deadline."""
    idle: list = []
    try:
        stop = threading.Event()
        threading.Timer(0.5, stop.set).start()
        http = service(lambda path, body: (200, tokens_for()))
        done = _in_thread(
            lambda: account.sign_in_with_google(
                None, http, _idle_then_back(idle, False), stop=stop.is_set
            )
        )
        assert "cancelled" in str(done["error"])
        done = _in_thread(
            lambda: account.sign_in_with_google(
                None, http, _idle_then_back(idle, False), wait_s=0.5
            )
        )
        assert "not finished in time" in str(done["error"])
        done = _in_thread(lambda: account.sign_in_with_google(None, http, _idle_then_back(idle)))
        assert done["value"] == "dev@example.com"
    finally:
        for s in idle:
            s.close()


def test_a_browser_that_did_not_open_gets_the_address_to_paste():
    http = service(lambda path, body: (200, tokens_for()))
    said = []
    with pytest.raises(account.AccountError):
        account.sign_in_with_google(said.append, http, lambda url: False, wait_s=0.3)
    assert said[0].startswith("Open this address in your browser to sign in with Google: https://")


def _case_test_a_refused_google_code_signs_nobody_in(status):
    http = service(lambda path, body: (status, {"detail": "sign in again"}))
    with pytest.raises(account.AccountError):
        account.sign_in_with_google(None, http, Browser())
    assert account.saved() is None


def test_a_refused_google_code_signs_nobody_in():
    each_case(
        _case_test_a_refused_google_code_signs_nobody_in,
        "status",
        [401, 429, 500],
        autouse=("_own_store",),
    )


def test_the_terminal_offers_google_and_signs_in_with_it():
    http = service(lambda path, body: (200, tokens_for()), google=True)
    out = io.StringIO()
    console = Console(file=out, highlight=False, width=200)
    who = account.ask(console, lambda prompt: "g", lambda prompt: "", http, Browser())
    assert who == "dev@example.com"
    assert "g  Continue with Google" in out.getvalue()
    # and not when it is off: "g" is then no choice at all
    off = service(lambda path, body: (200, tokens_for()))
    out = io.StringIO()
    answers = iter(["g", "q"])
    console = Console(file=out, highlight=False, width=200)
    assert account.ask(console, lambda prompt: next(answers), lambda prompt: "", off) == ""
    assert "Google" not in out.getvalue() and off.seen == []


def test_the_app_offers_google_first_when_it_is_on():
    shown = []

    def choose(title, intro, options, default):
        # The app's dialog is already titled "Sign in" and the page behind it "Sign in to
        # MinniCode": the question says what to pick, not the same title a third time.
        assert title == "Choose how to sign in"
        shown.append(([value for value, _ in options], default))
        return "google"

    http = service(lambda path, body: (200, tokens_for()), google=True)
    who = account.ask_in_app(choose, lambda *a: None, lambda t: None, http, Browser())
    assert who == "dev@example.com"
    assert shown == [(["google", "in", "up", "forgot", "quit"], "google")]
    shown.clear()
    off = service(lambda path, body: (200, tokens_for()))
    assert account.ask_in_app(choose, lambda *a: None, lambda t: None, off) == ""
    assert shown == [(["in", "up", "forgot", "quit"], "in")]


# ---- Forgot password: a code by email, typed here --------------------------


def reset_service(code="12345678", available=True):
    """minniai.com's /reset routes: `code` is the one it emailed."""

    def handler(path, body):
        if not available:
            return 503, {"detail": "resetting a password by email is not available yet"}
        if path.endswith("/reset/start"):
            return 202, {"detail": "if that email has a Minni account, a code is on its way"}
        if path.endswith("/reset/finish"):
            if body["code"] != code:
                return 401, {"detail": "that code is wrong or has expired"}
            return 200, tokens_for(refresh="after-reset")
        return 204, {}

    return service(handler)


def test_forgot_password_at_the_terminal_sets_a_new_one_and_signs_in(tmp_path):
    http = reset_service()
    texts = ["3", "dev@example.com", "1234 5678"]
    who, said, prompts = _terminal(texts, [PASSWORD, PASSWORD], http)
    assert who == "dev@example.com"
    paths = [r.url.path.rsplit("/", 2)[-2:] for r, _ in http.seen]
    assert paths == [["reset", "start"], ["reset", "finish"]]
    start, finish = http.seen[0][1], http.seen[1][1]
    assert start == {"email": "dev@example.com", "client": "minnicode"}
    assert finish["code"] == "12345678" and finish["password"] == PASSWORD
    assert "a code is on its way" in said and account.RESET_DONE in said
    assert "New password (at least 11 characters): " in prompts
    assert account.saved()["refresh_token"] == "after-reset"
    kept = "".join(p.read_text(encoding="utf-8") for p in tmp_path.rglob("*") if p.is_file())
    assert PASSWORD not in kept and PASSWORD not in said


def test_a_wrong_code_asks_for_the_code_again_and_keeps_the_new_password():
    http = reset_service()
    texts = ["3", "dev@example.com", "00000000", "12345678"]
    who, said, prompts = _terminal(texts, [PASSWORD, PASSWORD], http)
    assert who == "dev@example.com"
    assert "That code is wrong or has expired." in said
    assert sum(p.startswith("New password (") for p in prompts) == 1


def test_an_empty_code_goes_back_to_the_choices():
    http = reset_service()
    who, said, _ = _terminal(["3", "dev@example.com", "", "q"], [], http)
    assert who == "" and len(http.seen) == 1


def test_two_different_new_passwords_never_reach_the_service():
    http = reset_service()
    texts = ["3", "dev@example.com", "12345678", "12345678"]
    who, said, _ = _terminal(texts + ["", "q"], [PASSWORD, "something else!", "short"], http)
    assert who == ""
    assert [r.url.path.endswith("/finish") for r, _ in http.seen] == [False]
    assert "The two passwords are not the same." in said
    assert "The password needs at least 11 characters." in said


def test_until_mail_is_set_up_forgot_password_says_it_is_not_available():
    http = reset_service(available=False)
    who, said, prompts = _terminal(["3", "dev@example.com", "q"], [], http)
    said = " ".join(said.split())  # the console wraps long lines
    assert who == "" and account.RESET_NOT_YET in said
    assert not any(p.startswith("Code") for p in prompts)


def test_forgot_password_sends_nothing_for_text_that_is_not_an_email():
    http = reset_service()
    who, said, _ = _terminal(["3", "nope", "q"], [], http)
    assert who == "" and http.seen == [] and account.NOT_AN_EMAIL in said


def test_forgot_password_in_the_app_asks_through_its_dialogs():
    http = reset_service()
    asked, said = [], []
    answers = iter(["dev@example.com", "12345678", PASSWORD, PASSWORD])

    def ask_text(title, hint, value):
        asked.append(title)
        return next(answers)

    def choose(title, text, ways, default):
        assert ("forgot", "Forgot password") in ways
        return "forgot"

    assert account.ask_in_app(choose, ask_text, said.append, http) == "dev@example.com"
    assert asked == ["Email", "Code", "Password", "Password again"]
    assert account.RESET_DONE in said and not any(PASSWORD in s for s in said)


# ---- New accounts through Google only ----------------------------------------


def test_with_email_sign_ups_off_the_terminal_offers_no_create_and_numbers_in_order():
    http = service(lambda path, body: (202, {}), google=True, signup=False)
    who, said, _ = _terminal(["9", "q"], [], http)
    assert who == "" and "Create an account" not in said
    assert "1  Sign in with email" in said and "2  Forgot password" in said
    assert "new accounts too" in said
    assert "Type g, 1, 2 or q." in said


def test_with_email_sign_ups_off_2_is_forgot_password():
    def handler(path, body):
        if path.endswith("/reset/start"):
            return 202, {}
        return 200, tokens_for(refresh="after-reset")

    http = service(handler, signup=False)
    who, said, prompts = _terminal(["2", "dev@example.com", "12345678"], [PASSWORD, PASSWORD], http)
    assert who == "dev@example.com"
    assert [r.url.path.rsplit("/", 1)[-1] for r, _ in http.seen] == ["start", "finish"]


def test_with_email_sign_ups_off_the_app_offers_no_create():
    http = service(lambda path, body: (200, tokens_for()), google=True, signup=False)
    shown = []

    def choose(title, text, ways, default):
        shown.append([value for value, _ in ways])
        return "up"

    assert account.ask_in_app(choose, lambda *a: "dev@example.com", lambda t: None, http) == ""
    assert shown == [["google", "in", "forgot", "quit"]] and http.seen == []


# ---- Google sign-in only -----------------------------------------------------


def test_google_only_the_terminal_offers_only_google_and_sends_no_password(tmp_path):
    http = service(lambda path, body: (200, tokens_for()), google=True, password=False)
    who, said, prompts = _terminal(["1", "q"], [], http)
    assert who == "" and http.seen == []
    for gone in ("Sign in with email", "Create an account", "Forgot password", "A password goes"):
        assert gone not in said
    assert "Continue with Google" in said and account.GOOGLE_PASSWORD_NOTE in said
    assert "Type g or q." in said
    assert not any(p.startswith(("Email", "Password")) for p in prompts)


def test_google_only_the_app_offers_only_google():
    http = service(lambda path, body: (200, tokens_for()), google=True, password=False)
    shown = []

    def choose(title, text, ways, default):
        shown.append(([value for value, _ in ways], default, text))
        return "in"  # an old page could still send it

    assert account.ask_in_app(choose, lambda *a: "dev@example.com", lambda t: None, http) == ""
    assert shown[0][:2] == (["google", "quit"], "google") and http.seen == []
    assert account.GOOGLE_PASSWORD_NOTE in shown[0][2]


def test_with_no_way_in_the_terminal_says_so_instead_of_an_empty_menu():
    http = service(lambda path, body: (200, tokens_for()), google=False, password=False)
    who, said, prompts = _terminal([], [], http)
    assert who == "" and account.NO_WAY_IN in said and prompts == []
    with pytest.raises(account.AccountError, match="not available"):
        account.ask_in_app(lambda *a: "quit", lambda *a: None, lambda t: None, http)


def test_the_services_google_only_answer_is_shown_in_its_words():
    detail = "Minni accounts sign in with Continue with Google"
    http = service(lambda path, body: (422, {"detail": detail}))
    with pytest.raises(account.AccountError) as e:
        account.sign_in("dev@example.com", PASSWORD, http)
    assert str(e.value) == "Minni accounts sign in with Continue with Google."


def _case_test_every_password_box_in_the_app_is_hidden_and_nothing_else_is(choice):
    """The app used to hide a question only when its title named a password; callers now say
    `secret`, and every password question does."""
    asked = []

    def ask_text(title, intro, current, secret=False):
        asked.append((title, secret))
        return {"Email": "dev@example.com", "Code": "12345678"}.get(title, PASSWORD)

    def answer(path, body):
        return (202, {}) if path.endswith("/start") else (200, tokens_for())

    http = service(answer)
    assert account.ask_in_app(lambda *a: choice, ask_text, lambda t: None, http)
    assert asked and all(secret == title.startswith("Password") for title, secret in asked)
    assert any(title.startswith("Password") for title, _ in asked)


def test_every_password_box_in_the_app_is_hidden_and_nothing_else_is():
    each_case(
        _case_test_every_password_box_in_the_app_is_hidden_and_nothing_else_is,
        "choice",
        ["in", "up", "forgot"],
        autouse=("_own_store",),
    )


# ---- Email sign-up with a code, and no answer from minniai.com ----------------


def sign_up_service(code="12345678"):
    def handler(path, body):
        if path.endswith("/signup/start"):
            return 202, {"detail": "check your email"}
        if body["code"] != code:
            return 401, {"detail": "that code is wrong or has expired"}
        return 201, tokens_for("new@example.com")

    return service(handler, google=True)


def test_email_sign_up_at_the_terminal_takes_the_code_then_a_password_and_signs_in():
    http = sign_up_service()
    texts = ["2", "new@example.com", "r", "00000000", "12345678"]
    who, said, _ = _terminal(texts, [PASSWORD, PASSWORD], http)  # the password is typed once
    assert who == "new@example.com" == account.saved()["email"]
    paths = [r.url.path.rsplit("/account/", 1)[-1] for r, _ in http.seen]
    assert paths == ["signup/start", "signup/start", "signup/finish", "signup/finish"]
    assert http.seen[-1][1]["password"] == PASSWORD and PASSWORD not in said
    assert "That code is wrong or has expired." in said and account.SIGN_UP_DONE in said


def test_email_sign_up_in_the_app_can_send_the_code_again_from_the_code_box():
    http = sign_up_service()
    asked, said = [], []
    answers = iter(["new@example.com", account.AGAIN, "00000000", PASSWORD, PASSWORD, "12345678"])

    def ask_text(title, intro, current, secret=False, button=None):
        asked.append((title, button and button[1]))
        return next(answers)

    assert account.ask_in_app(lambda *a: "up", ask_text, said.append, http) == "new@example.com"
    assert [title for title, _ in asked] == [
        "Email",
        "Code",
        "Code",
        "Password",
        "Password again",
        "Code",
    ]
    assert asked[1][1] == "Send the code again" and asked[0][1] is None
    assert [b.get("code") for _, b in http.seen] == [None, None, "00000000", "12345678"]


def test_an_email_that_got_an_account_meanwhile_goes_back_to_the_choices():
    def handler(path, body):
        if path.endswith("/start"):
            return 202, {}
        return 409, {"detail": "that email already has an account: sign in"}

    texts = ["2", "new@example.com", "12345678", "q"]
    who, said, prompts = _terminal(texts, [PASSWORD, PASSWORD], service(handler))
    assert who == "" and "already has an account" in said and prompts[-1] == "> "


def _ways_after(*first):
    """/methods answers each of `first`, then that only Google is on."""
    answers = iter(first)

    def respond(request):
        status = next(answers, None)
        if status == "down":
            raise httpx.ConnectError("no network")
        if status:
            return httpx.Response(status, json={"detail": "too many attempts, wait 5 minutes"})
        return httpx.Response(200, json={"google": True, "password": False, "signup": False})

    return httpx.Client(transport=httpx.MockTransport(respond))


def test_no_answer_says_so_and_offers_try_again_never_an_email_way():
    who, said, _ = _terminal(["", "", "", "q"], [], _ways_after("down", 503, 429))
    assert account.UNREACHABLE in " ".join(said.split())
    assert "answered 503" in said and "Too many attempts, wait 5 minutes." in said
    assert "with email" not in said and "Continue with Google" in said

    shown = []

    def choose(title, text, ways, default):
        shown.append((text, [value for value, _ in ways]))
        return "retry" if len(shown) == 1 else "quit"

    assert account.ask_in_app(choose, None, None, _ways_after("down")) == ""
    assert shown[0] == (account.UNREACHABLE, ["retry", "quit"])
    assert shown[1][1] == ["google", "quit"]


def test_a_sign_out_or_switch_during_a_renewal_stands():
    """The renewal saved its new sign-in after the sign-out, so the computer was signed in
    again. The new sign-in is ended at the service instead."""
    for after in (None, "other@example.com"):
        account.sign_in("dev@example.com", PASSWORD, service(lambda p, b: (200, tokens_for())))

        def meanwhile(path, body, after=after):
            if path.endswith("/logout"):
                return 204, {}
            account._keep(tokens_for(after, "o1")) if after else account._forget()
            return 200, tokens_for(refresh="r2")

        http = service(meanwhile)
        if after:
            assert account.renew(http)["email"] == after
        else:
            with pytest.raises(account.SignedOut):
                account.renew(http)
        assert account.email() == (after or "")
        assert http.seen[-1][1] == {"refresh_token": "r2"}
