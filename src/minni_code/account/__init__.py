"""The MinniCode account: Google or an email and a password, checked by minniai.com.

MinniCode Pro needs a minniai.com account, and so may an app that runs this engine; the terminal
on the person's own key does not. The terminal offers the sign-in at launch (`require`), with a
row to go on without an account that is remembered (`skipped`). An app asks for itself, and
`minnicode login` signs in at any time. Model keys stay on the computer. This module is the
sign-in alone.

- The password is typed here, sent once over https to minniai.com, and never kept: not in a
  file, the credential store, a log or an event. What stays on the computer is the email and a
  refresh token, in the operating system's credential store (the one model keys use).
- The refresh token is renewed about once a day and lasts 30 days from its last renewal. With
  no network a sign-in keeps working until those 30 days end.
- Only a clear "no" from the service (401) signs the computer out. A network error, a 5xx or a
  rate limit never does, and nothing but "Create an account" ever creates one.
- Google sign-in happens in the person's own browser (`sign_in_with_google`): MinniCode never
  sees that password either, and listens only on 127.0.0.1 for the browser to come back.
- Model keys never go to minniai.com: these calls carry the email, the password or the token,
  the computer's name, and `User-Agent: MinniCode/<version>`.
"""

from __future__ import annotations

import json
import os
import platform
import time
from typing import Callable, NamedTuple, Optional
from urllib.parse import urlsplit

from minni_code.core import child_agent

HOST = "https://minniai.com"
PATH = "/api/v1/account"
# A development checkout may point at a service on this computer (the tests, a local site service).
URL_ENV = "MINNICODE_ACCOUNT_URL"
# A development checkout may run with no account (the tests and rigs). The installed MinniCode
# ignores both variables.
OFF_ENV = "MINNICODE_NO_ACCOUNT"
CLIENT = "minnicode"  # which Minni product is signing in
_KEY = "account/session"
RENEW_EVERY_S = 24 * 3600
SESSION_S = 30 * 24 * 3600
TIMEOUT_S = 15
MIN_PASSWORD = 11

NEEDED = "You are not signed in to MinniCode. Run `minnicode login` in a terminal."
EXPIRED = "Your MinniCode sign-in ended. Sign in again."
OFFLINE_TOO_LONG = (
    "Your MinniCode sign-in is over 30 days old and minniai.com did not answer, so it could not "
    "be renewed. Connect to the internet and start MinniCode again."
)
UNREACHABLE = "minniai.com did not answer. Check your connection and try again."


class AccountError(Exception):
    """A sign-in step that did not work, in words for the person."""


class SignedOut(AccountError):
    """The service said this sign-in is over."""


def needed() -> str:
    """What is said when nobody is signed in, in the front end's own words."""
    from minni_code import extensions

    return extensions.current().says("sign in") or NEEDED


def _source() -> bool:
    from minni_code.install.selfmanage import install_kind

    return install_kind() == "source"


def _local(url: str) -> bool:
    parts = urlsplit(url)
    return parts.scheme == "http" and parts.hostname in ("127.0.0.1", "localhost")


def host() -> str:
    """minniai.com, or a development checkout's service on this computer (URL_ENV)."""
    override = (os.environ.get(URL_ENV) or "").rstrip("/")
    if override and _source() and _local(override):
        return override
    return HOST


def base_url() -> str:
    return host() + PATH


def required() -> bool:
    """False for a child agent or a run (its parent signed in) and for a development checkout
    that says so."""
    if child_agent.is_child() or os.environ.get("MINNI_RUN_PARENT"):
        return False
    return not (os.environ.get(OFF_ENV) and _source())


def _store():
    from minni_code.core import keys
    from minni_code.mcp import tokens

    # A home a test, rig or portable copy named keeps its sign-in in its own file (keys.py).
    if any(os.environ.get(name) for name in keys._OWN_HOME):
        return tokens.TokenStore(None)
    return tokens.store()


def saved() -> Optional[dict]:
    """The sign-in kept on this computer ({email, refresh_token, renewed_at}), or None."""
    try:
        data = json.loads(_store().get(_KEY) or "")
    except (ValueError, OSError, Exception):  # noqa: BLE001 - a store that fails is "signed out"
        return None
    if not isinstance(data, dict) or not data.get("refresh_token") or not data.get("email"):
        return None
    return data


def email() -> str:
    found = saved()
    return str(found["email"]) if found else ""


def _keep(answer: dict) -> dict:
    data = {
        "email": str(answer["email"]),
        "refresh_token": str(answer["refresh_token"]),
        "renewed_at": int(time.time()),
    }
    _store().put(_KEY, json.dumps(data))
    if skipped():
        _save_skip(None)
    return data


SKIP_SETTING = "account_skipped"


def skipped() -> bool:
    """The person chose to use the terminal without an account. Kept in config.json, so later
    starts do not ask; a sign-in clears it. An app never reads it: see required()."""
    from minni_code.core import config

    return config._read_json(config.USER_CONFIG_PATH).get(SKIP_SETTING) is True


def _save_skip(value: Optional[bool]) -> bool:
    """False when config.json could not be written: the start goes on, and the next one asks."""
    from minni_code.cli.settings import save_user_settings
    from minni_code.core import config

    try:
        save_user_settings({SKIP_SETTING: value}, config.USER_CONFIG_PATH)
    except (OSError, ValueError):
        return False
    return True


def _forget() -> None:
    try:
        _store().delete(_KEY)
    except Exception:  # noqa: BLE001 - nothing to forget
        pass


def _post(path: str, body: dict, http=None) -> tuple[int, dict]:
    """(status, json). Raises AccountError when the service cannot be reached."""
    import httpx

    from minni_code.install.selfmanage import USER_AGENT

    client = http or httpx.Client(timeout=TIMEOUT_S)
    try:
        res = client.post(base_url() + path, json=body, headers={"User-Agent": USER_AGENT})
    except httpx.HTTPError as e:
        raise AccountError(UNREACHABLE) from e
    finally:
        if http is None:
            client.close()
    try:
        data = res.json()
    except ValueError:
        data = {}
    return res.status_code, data if isinstance(data, dict) else {}


def _why(status: int, data: dict) -> str:
    detail = data.get("detail")
    if isinstance(detail, str) and detail and status in (401, 409, 422, 423, 429):
        return detail[0].upper() + detail[1:] + "."
    return f"minniai.com answered {status}. Try again in a minute."


def _enter(path: str, address: str, password: str, http=None) -> str:
    body = {
        "email": address.strip(),
        "password": password,
        "device": platform.node()[:200],
        "client": CLIENT,
    }
    before = saved()
    status, data = _post(path, body, http)
    if status not in (200, 201) or not data.get("refresh_token") or not data.get("email"):
        raise AccountError(_why(status, data))
    return _replace(before, data, http)


def _replace(before: Optional[dict], answer: dict, http=None) -> str:
    """Keep the new sign-in and end the one it replaces at the service, so signing in again
    (or as someone else) does not leave the old one alive there for 30 days."""
    kept = _keep(answer)
    if before and before["refresh_token"] != kept["refresh_token"]:
        try:
            _post("/logout", {"refresh_token": before["refresh_token"]}, http)
        except AccountError:
            pass  # it ends by itself in 30 days
    return kept["email"]


def sign_in(address: str, password: str, http=None) -> str:
    """Sign in; returns the account's email. Never creates an account."""
    return _enter("/login", address, password, http)


RESET_NOT_YET = (
    "Resetting a password by email is not available yet. If your email is a Google account,"
    " Continue with Google signs in to the same account."
)
RESET_SENT = "If {email} has a MinniCode account, a code is on its way. Check your email."
RESET_DONE = "Password changed. Every other computer signed in to this account is signed out."


SIGN_UP_NOT_YET = (
    "Creating an account with email is not available right now. Try again in a few minutes."
)
# Never "we sent a code": an address that has an account gets an email saying so instead.
SIGN_UP_SENT = "Check your email. If {email} is new to us, there is an 8-digit code in it."
SIGN_UP_DONE = "Account created."


class CodeError(AccountError):
    """The emailed code was wrong, used or expired: the password typed can stay."""


class EmailTaken(AccountError):
    """The email got an account since its sign-up code was sent: sign in instead."""


def reset_start(address: str, http=None) -> str:
    """Ask minniai.com to email a reset code. Returns what to tell the person; the answer is
    the same whether or not the email has an account."""
    return _send_code("/reset/start", address, RESET_SENT, RESET_NOT_YET, http)


def sign_up_start(address: str, http=None) -> str:
    """Ask minniai.com to email a sign-up code. Returns what to tell the person, the same for
    an email that already has an account."""
    return _send_code("/signup/start", address, SIGN_UP_SENT, SIGN_UP_NOT_YET, http)


def _send_code(path: str, address: str, sent: str, not_yet: str, http) -> str:
    status, data = _post(path, {"email": address.strip(), "client": CLIENT}, http)
    if status == 503:
        raise AccountError(not_yet)
    if status != 202:
        raise AccountError(_why(status, data))
    return sent.format(email=address.strip())


def reset_finish(address: str, code: str, password: str, http=None) -> str:
    """Set a new password with the emailed code and sign this computer in; every other sign-in
    of the account ends at the service. Returns the account's email."""
    return _use_code("/reset/finish", address, code, password, RESET_NOT_YET, http)


def sign_up_finish(address: str, code: str, password: str, http=None) -> str:
    """Make the account with the emailed code and a password, and sign this computer in.
    Returns the account's email."""
    return _use_code("/signup/finish", address, code, password, SIGN_UP_NOT_YET, http)


def _use_code(path: str, address: str, code: str, password: str, not_yet: str, http) -> str:
    body = {
        "email": address.strip(),
        "code": "".join(ch for ch in code if ch.isdigit()),
        "password": password,
        "device": platform.node()[:200],
        "client": CLIENT,
    }
    before = saved()
    status, data = _post(path, body, http)
    if status == 503:
        raise AccountError(not_yet)
    if status == 401:
        raise CodeError(_why(status, data))
    if status == 409:
        raise EmailTaken(_why(status, data))
    if status not in (200, 201) or not data.get("refresh_token") or not data.get("email"):
        raise AccountError(_why(status, data))
    return _replace(before, data, http)


class CodeFlow(NamedTuple):
    """One use of the code screen: what sends the code, what uses it, the words at the end."""

    start: Callable
    finish: Callable
    done: str


def _code_flow(choice: str) -> CodeFlow:
    if choice == "up":
        return CodeFlow(sign_up_start, sign_up_finish, SIGN_UP_DONE)
    return CodeFlow(reset_start, reset_finish, RESET_DONE)


def sign_out(http=None) -> None:
    """Forget the sign-in here, and end it at minniai.com when it answers."""
    found = saved()
    _forget()
    if found:
        try:
            _post("/logout", {"refresh_token": found["refresh_token"]}, http)
        except AccountError:
            pass  # it ends by itself in 30 days


def renew(http=None) -> dict:
    """Trade the refresh token for a new one. SignedOut on a clear no; AccountError when the
    service could not say (the saved sign-in is kept)."""
    return _renewed(http)[0]


def _renewed(http=None) -> tuple:
    """(the sign-in kept, the access token minniai.com gave with it, or "" when another
    MinniCode had renewed in the meantime)."""
    found = saved()
    if not found:
        raise SignedOut(needed())
    status, data = _post("/refresh", {"refresh_token": found["refresh_token"]}, http)
    if status == 401:
        # Another MinniCode on this computer (an app, a session, a terminal) may have renewed
        # in the meantime: its new sign-in is kept, never forgotten for the old token's no.
        now = saved()
        if now and now["refresh_token"] != found["refresh_token"]:
            return now, ""
        _forget()
        raise SignedOut(EXPIRED)
    if status != 200 or not data.get("refresh_token") or not data.get("email"):
        raise AccountError(_why(status, data))
    # Signed out, or in as someone else, while this call was out: that stands, and the sign-in
    # this renewal made is ended at the service, never saved.
    now = saved()
    if now is None or now["email"] != found["email"]:
        try:
            _post("/logout", {"refresh_token": data["refresh_token"]}, http)
        except AccountError:
            pass  # it ends by itself in 30 days
        if now is None:
            raise SignedOut(needed())
        return now, ""
    return _keep(data), str(data.get("access_token") or "")


NO_ACCESS = "minniai.com did not give MinniCode a sign-in for this. Try again in a minute."


def access_token(http=None) -> str:
    """A fresh access token for one call that needs the signed-in account (a report to Minni,
    reports.py). It comes with a renewal, as `renew` does, and is used for that call alone:
    never kept in a file, the store or a log."""
    for _ in range(2):  # a second time when another MinniCode had just renewed
        _, token = _renewed(http)
        if token:
            return token
    raise AccountError(NO_ACCESS)


def check(http=None, now: Optional[float] = None) -> str:
    """The signed-in email, renewing the sign-in when it is a day old. Raises SignedOut when
    there is none (or the service ended it), AccountError when it is over 30 days old and
    could not be renewed."""
    found = saved()
    if not found:
        raise SignedOut(needed())
    age = (time.time() if now is None else now) - float(found.get("renewed_at") or 0)
    # A renewal time in the future (a clock set back, an edited file) is due now: otherwise the
    # age would stay negative and the sign-in would never be renewed.
    if 0 <= age < RENEW_EVERY_S:
        return str(found["email"])
    try:
        return str(renew(http)["email"])
    except SignedOut:
        raise
    except AccountError:
        if age >= SESSION_S:
            raise AccountError(OFFLINE_TOO_LONG) from None
        return str(found["email"])  # no answer today: the saved sign-in still stands


def status(http=None) -> dict:
    """What a front end shows: {required, signed_in, email, note}. Never raises."""
    if not required():
        return {"required": False, "signed_in": True, "email": email() or None, "note": None}
    try:
        return {"required": True, "signed_in": True, "email": check(http), "note": None}
    except SignedOut as e:
        note = None if str(e) == needed() else str(e)
        return {"required": True, "signed_in": False, "email": None, "note": note}
    except AccountError as e:
        return {"required": True, "signed_in": False, "email": None, "note": str(e)}


# --- Google


GOOGLE_WAIT_S = 300
_GOOGLE_ERRORS = {
    "cancelled": "The Google sign-in was cancelled.",
    "google": "Google could not confirm who you are. Try again.",
    "disabled": "This account is switched off.",
    "limited": "Too many sign-ins from your network. Wait 5 minutes and try again.",
}
GOOGLE_TIMED_OUT = "The Google sign-in was not finished in time. Try again."


def _open_browser(url: str) -> bool:
    import webbrowser

    try:
        return bool(webbrowser.open(url))
    except Exception:  # noqa: BLE001 - no browser is the same as one that did not open
        return False


def methods(http=None) -> dict:
    """Which ways in minniai.com has switched on: `google`, `password` (an email and a password)
    and `signup`, a new account with an email and an emailed code. The service calls that last
    one `signup_code`; its own `signup` is the older way, with no code, and stays false. Raises
    AccountError when there is no answer: which ways are on is then not known."""
    import httpx

    from minni_code.install.selfmanage import USER_AGENT

    client = http or httpx.Client(timeout=TIMEOUT_S)
    try:
        res = client.get(base_url() + "/methods", headers={"User-Agent": USER_AGENT})
        data = res.json() if res.content else {}
    except httpx.HTTPError as e:
        raise AccountError(UNREACHABLE) from e
    except ValueError:
        data = None
    finally:
        if http is None:
            client.close()
    if res.status_code != 200:
        raise AccountError(_why(res.status_code, data if isinstance(data, dict) else {}))
    if not isinstance(data, dict):  # a page in the way, such as a hotel's sign-in
        raise AccountError(UNREACHABLE)
    password = data.get("password") is not False
    return {
        "google": data.get("google") is True,
        "password": password,
        "signup": data.get("signup_code") is True and password,
    }


def _challenge(verifier: str) -> str:
    import base64
    import hashlib

    digest = hashlib.sha256(verifier.encode()).digest()
    return base64.urlsafe_b64encode(digest).decode().rstrip("=")


def _listen(state: str, finish):
    """A one-page web server on this computer only, for the browser to come back to. Returns
    (server, answer): `answer` fills with the query of the first callback carrying our state.
    `finish(query)` runs then, before the browser gets its page, and returns that page, so the
    page says what really happened: it never says "You are signed in." before MinniCode has
    traded the code, so a failed trade cannot leave a browser that says yes and a terminal
    that says no. A second visit gets the same page; the code is traded once. `answer` is filled
    only once the page is decided, so the wait never ends before the trade."""
    import hmac
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from urllib.parse import parse_qs

    answer: dict = {}
    shown: list = []
    once = threading.Lock()

    class Back(BaseHTTPRequestHandler):
        timeout = 5  # a connection that says nothing, such as a browser's preconnect

        def do_GET(self):  # noqa: N802 - the base class names it
            parts = urlsplit(self.path)
            query = {k: v[0] for k, v in parse_qs(parts.query).items()}
            # As bytes: compare_digest raises on a str with non-ASCII characters, and any local
            # program can call this address (mcp/oauth.py does the same).
            ours = parts.path == "/callback" and hmac.compare_digest(
                query.get("state", "").encode("utf-8"), state.encode("utf-8")
            )
            if not ours:
                self.send_error(404)
                return
            with once:
                if not shown:
                    shown.append(finish(query))
                    answer.update(query)
            page = shown[0].encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(page)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(page)

        def log_message(self, *args):  # the code in the address must not reach a log
            pass

    # One thread a connection (as mcp/oauth.py): an idle one would hold the only reader, so
    # Cancel and the deadline would never run.
    server = ThreadingHTTPServer(("127.0.0.1", 0), Back)
    server.daemon_threads = True
    server.block_on_close = False
    threading.Thread(target=server.serve_forever, args=(0.1,), daemon=True).start()
    return server, answer


def sign_in_with_google(say=None, http=None, open_browser=None, wait_s=None, stop=None) -> str:
    """Sign in through Google in the person's own browser; returns the account's email.

    MinniCode never sees the Google password. It listens on 127.0.0.1, opens the browser at
    minniai.com (which sends it to Google and back), and trades the one-time code the browser
    brings for the same sign-in an email and password give. The code is useless without a
    secret that never leaves this process. `stop()` true ends the wait."""
    import secrets
    from urllib.parse import urlencode

    from minni_code.account import signin_page

    state, verifier = secrets.token_urlsafe(24), secrets.token_urlsafe(48)
    result: dict = {}

    def finish(query: dict) -> str:
        try:
            result["who"] = _trade(query, verifier, http)
        except AccountError as e:
            result["error"] = str(e)
            return signin_page.not_signed_in(str(e))
        return signin_page.signed_in(result["who"])

    server, answer = _listen(state, finish)
    try:
        query = {
            "port": server.server_address[1],
            "state": state,
            "challenge": _challenge(verifier),
            "client": CLIENT,
            "device": platform.node()[:200],
        }
        url = f"{base_url()}/google/start?{urlencode(query)}"
        opened = (open_browser or _open_browser)(url)
        if say:
            say(
                "Finish signing in with Google in your browser."
                if opened
                else f"Open this address in your browser to sign in with Google: {url}"
            )
        deadline = time.monotonic() + (GOOGLE_WAIT_S if wait_s is None else wait_s)
        while not answer and time.monotonic() < deadline and not (stop and stop()):
            time.sleep(0.1)
    finally:
        server.shutdown()
        server.server_close()
    if not answer:
        stopped = bool(stop and stop())
        raise AccountError(_GOOGLE_ERRORS["cancelled"] if stopped else GOOGLE_TIMED_OUT)
    if "error" in result:
        raise AccountError(result["error"])
    return result["who"]


def _trade(query: dict, verifier: str, http=None) -> str:
    """The callback's one-time code for the account's sign-in, kept on this computer; returns
    the email. Raises AccountError with the reason the person sees, in the terminal and in the
    browser."""
    if query.get("error") or not query.get("code"):
        raise AccountError(_GOOGLE_ERRORS.get(str(query.get("error")), _GOOGLE_ERRORS["google"]))
    before = saved()
    status, data = _post("/google/exchange", {"code": query["code"], "verifier": verifier}, http)
    if status != 200 or not data.get("refresh_token") or not data.get("email"):
        raise AccountError(_why(status, data))
    return _replace(before, data, http)


# --- the terminal


TOO_MANY_TRIES = "That is five tries. Start again when you are ready."
NOT_AN_EMAIL = "That is not an email address."
MAX_TRIES = 5


def _plain(text) -> str:
    """Text from the person or the service, safe to print: a `[` in an email or an answer is
    a character, never the terminal's formatting (an unmatched one stopped MinniCode)."""
    from rich.markup import escape

    return escape(str(text))


def _is_email(address: str) -> bool:
    """A quick look before anything is sent: a mistyped email should not count as a wrong
    password at the service. The service still decides."""
    name, at, host = address.strip().rpartition("@")
    return bool(at and name and "." in host and not any(c.isspace() for c in address.strip()))


_GREY = "#a8a4c4"  # Nebula's grey: a terminal keeps MinniCode's colours
_OK = "#8fe3b0"


SKIP = "skip"  # what ask() returns for the row below; never an email
SKIP_WORDS = "Continue without an account (use your own key)"


def _menu(
    google: bool, signup: bool = True, password: bool = True, skip: bool = False
) -> list[tuple[str, str, str, str]]:
    """The sign-in choices as (key, action, words, hint): g for Google, numbers in order for
    the email ways shown, k to go on without an account (the terminal's start only), q to quit.
    Create an account is shown only while minniai.com takes new email accounts, and no email
    way at all while it is Google only."""
    email = [("in", "Sign in with email", "")] if password else []
    if password and signup:
        email.append(("up", "Create an account with email", "a code by email"))
    if password:
        email.append(("forgot", "Forgot password", "a code by email"))
    hint = (
        "opens your browser" if signup or not password else "opens your browser; new accounts too"
    )
    rows = [("g", "google", "Continue with Google", hint)] if google else []
    rows += [(str(i), *way) for i, way in enumerate(email, 1)]
    if skip:
        rows.append(("k", SKIP, SKIP_WORDS, ""))
    return rows + [("q", "quit", "Quit", "")]


def _choices(google: bool, signup: bool = True, password: bool = True, skip: bool = False):
    """The sign-in choices, each key in the theme's colour ("g  Continue with Google": the
    tests read that spacing)."""
    from rich.text import Text

    from minni_code.cli import ui

    rows = [(key, words, hint) for key, _, words, hint in _menu(google, signup, password, skip)]
    lines = Text()
    for i, (key, words, hint) in enumerate(rows):
        lines.append(("\n" if i else "") + "  ")
        lines.append(key, style=f"bold {ui.accent()}")
        lines.append("  " + words)
        if hint:
            lines.append("   " + hint, style=_GREY)
    return lines


GOOGLE_PASSWORD_NOTE = "MinniCode never sees your Google password."
PASSWORD_NOTE = "A password goes only to minniai.com. MinniCode never keeps it."
NO_WAY_IN = "Sign-in is not available right now. Try again in a few minutes."


# The terminal's start: an account is for MinniCode Pro, and your own key works without one.
OPTIONAL_NOTE = "Sign in for MinniCode Pro, or go on without an account on your own model key."
LOGIN_NOTE = "Sign in to your minniai.com account, or create one."
PRO_NOTE = "MinniCode Pro runs on your minniai.com account."


def _sign_in_screen(
    console,
    google: bool,
    signup: bool = True,
    password: bool = True,
    note: str = LOGIN_NOTE,
    skip: bool = False,
) -> None:
    """The first screen of a signed-out start: a rounded box in the theme's colour, drawn the
    way the banner is."""
    from minni_code.cli import ui

    ui.setup_card(
        console,
        "Sign in to MinniCode",
        note,
        _choices(google, signup, password, skip),
        PASSWORD_NOTE if password else GOOGLE_PASSWORD_NOTE,
        label="account",
    )


def _signed_in(console, who: str) -> None:
    console.print(f"[{_OK}]Signed in as {_plain(who)}.[/]")


def _new_password(ask_secret, say) -> str:
    """A new password typed twice, hidden; "" when it is too short or the two differ."""
    password = ask_secret(f"New password (at least {MIN_PASSWORD} characters): ")
    if len(password) < MIN_PASSWORD:
        say(f"The password needs at least {MIN_PASSWORD} characters.")
        return ""
    if ask_secret("New password again: ") != password:
        say("The two passwords are not the same.")
        return ""
    return password


def _with_code(console, ask_text, ask_secret, address: str, http, flow: CodeFlow) -> tuple:
    """The code screen of Forgot password and Create an account at the terminal: the email, the
    code sent to it, a new password. Returns (the email typed, the account's email once signed
    in, or "" to go back to the choices). An empty code goes back; r sends the code again."""
    red = lambda text: console.print(f"[red]{_plain(text)}[/red]")  # noqa: E731
    typed = ask_text(f"Email (Enter for {_plain(address)}): " if address else "Email: ").strip()
    address = typed or address
    if not _is_email(address):
        red(NOT_AN_EMAIL)
        return "", ""

    def send() -> bool:
        try:
            console.print(f"[{_GREY}]{_plain(flow.start(address, http))}[/]")
        except AccountError as e:
            red(e)
            return False
        return True

    if not send():
        return address, ""
    password, tries, asked = "", 0, 0
    while tries < MAX_TRIES and asked < 4 * MAX_TRIES:
        asked += 1
        code = ask_text("Code from the email (r to send it again, Enter to go back): ").strip()
        if not code:
            return address, ""
        if code.lower() == "r":
            send()
            continue
        tries += 1
        password = password or _new_password(ask_secret, red)
        if not password:
            continue
        try:
            who = flow.finish(address, code, password, http)
        except CodeError as e:
            red(e)
            continue
        except EmailTaken as e:
            red(e)
            return address, ""
        except AccountError as e:
            red(e)
            password = ""
            continue
        console.print(f"[{_OK}]{flow.done}[/]")
        return address, who
    return address, ""


def _ways_at_terminal(console, ask_text, http, skip: bool = False):
    """methods(), asked again for as long as the person wants when there is no answer; None when
    they quit, SKIP when they go on without an account (offered with `skip`). Never a guess at
    the choices: a guess could hide Google and offer an email sign-in that is switched off."""
    while True:
        try:
            return methods(http)
        except AccountError as e:
            console.print(f"[red]{_plain(e)}[/red]")
        try:
            go_on = f"k to {SKIP_WORDS[0].lower()}{SKIP_WORDS[1:]}, " if skip else ""
            typed = ask_text(f"Enter to try again, {go_on}q to quit: ").strip().lower()
            if typed in ("q", "quit"):
                return None
            if skip and typed == "k":
                return SKIP
        except (EOFError, KeyboardInterrupt):
            return None


def ask(
    console,
    ask_text=None,
    ask_secret=None,
    http=None,
    open_browser=None,
    note: str = LOGIN_NOTE,
    skip: bool = False,
) -> str:
    """Sign in or create an account at the terminal. Returns the email, "" when the person
    quit, or SKIP when they go on without an account, a row shown only with `skip`. The password
    is read hidden and never kept."""
    ask_text = ask_text or (lambda prompt: console.input(prompt))
    ask_secret = ask_secret or (lambda prompt: console.input(prompt, password=True))
    ways = _ways_at_terminal(console, ask_text, http, skip)
    if ways is None:
        return ""
    if ways == SKIP:
        return SKIP
    google, signup, password = ways["google"], ways["signup"], ways["password"]
    if not google and not password:
        console.print(f"[red]{NO_WAY_IN}[/red]")
        if not skip:
            return ""
    menu = _menu(google, signup, password, skip)
    actions = {key: action for key, action, _, _ in menu}
    shown = [key for key, _, _, _ in menu]
    keys = ", ".join(shown[:-1]) + " or " + shown[-1]
    _sign_in_screen(console, google, signup, password, note, skip)
    address, tries, asked = "", 0, 0
    while tries < MAX_TRIES and asked < 4 * MAX_TRIES:
        asked += 1
        if asked > 1:
            console.print(_choices(google, signup, password, skip))
        try:
            typed_key = ask_text("> ").strip().lower()
            if typed_key in ("q", "quit", ""):
                return ""
            choice = actions.get(typed_key, "")
            if choice == SKIP:
                return SKIP
            if choice == "google":
                tries += 1
                try:
                    who = sign_in_with_google(
                        lambda text: console.print(text, markup=False), http, open_browser
                    )
                except AccountError as e:
                    console.print(f"[red]{_plain(e)}[/red]")
                    continue
                except KeyboardInterrupt:
                    console.print(f"[{_GREY}]Stopped. Pick another way, or q to quit.[/]")
                    continue
                _signed_in(console, who)
                return who
            if choice not in ("in", "up", "forgot"):
                console.print(f"Type {keys}.")
                continue
            tries += 1
            if choice in ("up", "forgot"):
                flow = _code_flow(choice)
                address, who = _with_code(console, ask_text, ask_secret, address, http, flow)
                if who:
                    _signed_in(console, who)
                    return who
                continue
            # After a failed try, Enter keeps the email typed before.
            typed = ask_text(
                f"Email (Enter for {_plain(address)}): " if address else "Email: "
            ).strip()
            address = typed or address
            if not _is_email(address):
                console.print(f"[red]{NOT_AN_EMAIL}[/red]")
                address = ""
                continue
            password = ask_secret("Password: ")
        except (EOFError, KeyboardInterrupt):
            return ""
        try:
            who = sign_in(address, password, http)
        except AccountError as e:
            console.print(f"[red]{_plain(e)}[/red]")
            continue
        _signed_in(console, who)
        return who
    console.print(TOO_MANY_TRIES)
    return ""


SIGN_IN_FIRST = (
    "MinniCode has no model key and no minniai.com sign-in. Run `minnicode` once to add your own "
    "key, or `minnicode login` for MinniCode Pro, then run this again."
)
SKIPPED = (
    "Going on without an account. MinniCode will not ask again. `minnicode login` signs in at "
    "any time."
)
SKIPPED_ONCE = (
    "Going on without an account. The choice could not be saved, so the next start asks again."
)
NOT_SIGNED_IN = "Not signed in. Run `minnicode` again to sign in or go on without an account."
SIGNED_OUT_NEXT = "MinniCode asks you to sign in at its next start."


def require(
    interactive: bool, console=None, ask_with=None, http=None, own_key: bool = False
) -> str:
    """The terminal's launch gate, before any model call: the signed-in email, "" for a person
    who goes on without an account, or SystemExit. The account is for MinniCode Pro: a person
    who chose "Continue without an account" is never asked again, and a one-shot or piped run
    on the person's own key (`own_key`) goes on signed out. A signed-out interactive start shows
    the sign-in screen with that row; a one-shot or piped run with no key either exits 2 with
    the steps, since it must never wait on a question. Nothing to do for a child agent or a run,
    or a development checkout with OFF_ENV. An app never calls this: it keeps required()."""
    import sys

    if not required():
        return email()
    note = ""
    try:
        return check(http)
    except SignedOut as e:
        note = "" if str(e) == needed() else str(e)
    except AccountError as e:
        note = str(e)
    if skipped():
        return ""
    if not interactive and own_key:
        return ""
    if not interactive:
        print("\n".join(line for line in (note, SIGN_IN_FIRST) if line), file=sys.stderr)
        raise SystemExit(2)
    if console is None:
        from rich.console import Console

        console = Console(highlight=False, emoji=False)
    if note:
        console.print(f"[yellow]{_plain(note)}[/yellow]")
    who = (ask_with or (lambda c: ask(c, http=http, note=OPTIONAL_NOTE, skip=True)))(console)
    if who == SKIP:
        remembered = _save_skip(True)
        console.print(SKIPPED if remembered else SKIPPED_ONCE)
        return ""
    if not who:
        console.print(NOT_SIGNED_IN)
        raise SystemExit(0)
    return who


def main(command: str) -> int:
    """`minnicode login`, `minnicode logout`, `minnicode account`."""
    from rich.console import Console

    console = Console(highlight=False)
    if command == "logout":
        who = email()
        sign_out()
        then = "" if skipped() else f" {SIGNED_OUT_NEXT}"
        console.print(f"Signed out{' of ' + _plain(who) if who else ''}.{then}")
        return 0
    if command == "account":
        found = status()
        if found["signed_in"] and found["email"]:
            console.print(f"Signed in as {_plain(found['email'])}.")
            return 0
        console.print(found["note"] or "Not signed in. Run `minnicode login`.")
        return 1
    who = email()
    if who:
        console.print(
            f"This computer is signed in as {_plain(who)}. Signing in again replaces that."
        )
    return 0 if ask(console) else 1


def _connect_pro() -> None:
    """Hand the sign-in down to MinniCode Pro (llm/pro.py), which may not import this front-end
    module."""
    from minni_code.install.selfmanage import USER_AGENT
    from minni_code.llm import pro

    pro.connect(
        lambda: saved(),
        lambda http=None: access_token(http),
        lambda: host(),
        USER_AGENT,
        SignedOut,
        AccountError,
    )


_connect_pro()
