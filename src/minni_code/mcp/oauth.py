"""Signing in to a remote MCP server with OAuth, following the MCP
authorization spec.

- **Discovery:** the server's 401 names its protected-resource metadata (RFC 9728), or the
  well-known address is tried; that names the authorization server, whose own metadata
  (RFC 8414, or OpenID's) gives the endpoints. The metadata's `issuer` must be the server it
  came from, every endpoint must pass the same https rule as a server URL, and the
  authorization server must offer PKCE with S256, or MinniCode stops.
- **Client:** dynamic client registration when the server offers it, else the `client_id` in
  the server's config entry. MinniCode is a public client: no secret of its own.
- **Sign-in:** authorization code with PKCE (S256) and `resource` set to the MCP server, so a
  token is good for that server only. The browser comes back to a one-shot listener on
  127.0.0.1 at a random port; an answer whose `state` does not match is refused and the wait
  goes on. The caller asks before the browser opens.
- **Tokens:** kept in the credential store (tokens.py) with the URL they belong to, refreshed a
  minute before they expire and once after a 401. A refresh that fails means signing in again;
  `/mcp logout` deletes them. A token is sent only to its MCP server, in the Authorization
  header, by http.py's origin rules."""

import base64
import hashlib
import json
import re
import secrets
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import TYPE_CHECKING, Callable, Optional
from urllib.parse import parse_qs, urlencode, urlsplit, urlunsplit

from minni_code.core.crashreport import redact
from minni_code.mcp import tokens
from minni_code.mcp.client import McpError
from minni_code.mcp.http import origin, url_problem

if TYPE_CHECKING:  # httpx loads with the first request, not with this module
    import httpx

LOGIN_TIMEOUT_S = 300
REFRESH_MARGIN_S = 60
HTTP_TIMEOUT_S = 15
CALLBACK_PATH = "/callback"

# Replaced in tests; a real session opens the person's browser.
open_browser: Callable[[str], object] = webbrowser.open

_PARAM = re.compile(r'(\w+)\s*=\s*"([^"]*)"')


class NeedsSignIn(McpError):
    """The server signs in with OAuth and there is no usable token."""


class SignInCancelled(McpError):
    """The person said no before the browser opened."""


def store_key(name: str) -> str:
    return f"mcp/{name}"


def canonical(url: str) -> str:
    """The MCP server as a `resource` value: lowercase scheme and host, no fragment, no
    trailing slash."""
    parts = urlsplit(url)
    path = parts.path.rstrip("/")
    return urlunsplit((parts.scheme.lower(), parts.netloc.lower(), path, parts.query, ""))


def _client() -> "httpx.Client":
    import httpx

    return httpx.Client(timeout=HTTP_TIMEOUT_S, follow_redirects=False)


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _brief(resp: "httpx.Response") -> str:
    try:
        data = resp.json()
    except ValueError:
        data = None
    if isinstance(data, dict) and data.get("error"):
        text = str(data.get("error"))
        if data.get("error_description"):
            text += f": {data['error_description']}"
        return redact(" ".join(text.split()))[:200]
    return f"HTTP {resp.status_code}"


def _get_json(http: "httpx.Client", url: str) -> Optional[dict]:
    import httpx

    if url_problem(url):
        return None
    try:
        resp = http.get(url, headers={"Accept": "application/json"})
    except httpx.HTTPError:
        return None
    if resp.status_code != 200:
        return None
    try:
        data = resp.json()
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


# --- discovery ---


def challenge_params(header: Optional[str]) -> dict:
    """`resource_metadata` and `scope` from a `WWW-Authenticate: Bearer ...` header."""
    return dict(_PARAM.findall(header or ""))


def probe(http: "httpx.Client", url: str) -> Optional[str]:
    """The WWW-Authenticate header the MCP server sends without a token, if any."""
    import httpx

    try:
        resp = http.post(
            url,
            json={"jsonrpc": "2.0", "id": "probe", "method": "ping"},
            headers={"Accept": "application/json, text/event-stream"},
        )
    except httpx.HTTPError as e:
        raise McpError(f"could not reach {url}: {e}") from None
    return resp.headers.get("www-authenticate") if resp.status_code == 401 else None


def _resource_metadata(http, server_url: str, hint: Optional[str]) -> Optional[dict]:
    parts = urlsplit(server_url)
    base = f"{parts.scheme}://{parts.netloc}"
    path = parts.path.rstrip("/")
    tries = [hint] if hint else []
    if path:
        tries.append(f"{base}/.well-known/oauth-protected-resource{path}")
    tries.append(f"{base}/.well-known/oauth-protected-resource")
    for url in tries:
        found = _get_json(http, url)
        if found is not None:
            return found
    return None


def _resource(metadata: dict, server_url: str) -> str:
    """The `resource` the server names, which must be this server: the same origin, and a
    path the server's URL starts with."""
    named = metadata.get("resource")
    if not isinstance(named, str) or not named:
        return canonical(server_url)
    named, mine = canonical(named), canonical(server_url)
    inside = mine == named or mine.startswith(named + "/") or not urlsplit(named).path
    if origin(named) != origin(server_url) or not inside:
        raise McpError(
            f"the server's metadata names another resource ({named}), so MinniCode stops"
        )
    return named


def _metadata_urls(issuer: str) -> list:
    parts = urlsplit(issuer)
    base = f"{parts.scheme}://{parts.netloc}"
    path = parts.path.rstrip("/")
    if not path:
        return [
            f"{base}/.well-known/oauth-authorization-server",
            f"{base}/.well-known/openid-configuration",
        ]
    return [
        f"{base}/.well-known/oauth-authorization-server{path}",
        f"{base}/.well-known/openid-configuration{path}",
        f"{base}{path}/.well-known/openid-configuration",
    ]


def discover(http: "httpx.Client", server_url: str, www_authenticate: Optional[str]) -> dict:
    challenge = challenge_params(www_authenticate)
    resource_meta = _resource_metadata(http, server_url, challenge.get("resource_metadata"))
    if resource_meta is None:
        # The 2025-03-26 spec, which some hosted servers still follow: no resource metadata,
        # and the MCP server's own origin is its authorization server.
        parts = urlsplit(server_url)
        resource_meta = {"authorization_servers": [f"{parts.scheme}://{parts.netloc}"]}
    resource = _resource(resource_meta, server_url)
    issuers = [
        s
        for s in resource_meta.get("authorization_servers") or []
        if isinstance(s, str) and not url_problem(s)
    ]
    if not issuers:
        raise McpError("the server names no authorization server MinniCode can use")
    issuer = issuers[0]
    meta = None
    for url in _metadata_urls(issuer):
        meta = _get_json(http, url)
        if meta is not None:
            break
    if meta is None:
        raise McpError(
            f"the server did not say where to sign in ({issuer} published no sign-in metadata)"
        )
    if str(meta.get("issuer") or "").rstrip("/") != issuer.rstrip("/"):
        raise McpError(f"the authorization server's metadata names another issuer than {issuer}")
    for key in ("authorization_endpoint", "token_endpoint"):
        value = meta.get(key)
        if not isinstance(value, str) or url_problem(value):
            raise McpError(f"the authorization server's {key} is missing or not https")
    registration = meta.get("registration_endpoint")
    if registration is not None and (
        not isinstance(registration, str) or url_problem(registration)
    ):
        registration = None
    if "S256" not in (meta.get("code_challenge_methods_supported") or []):
        raise McpError("the authorization server does not offer PKCE (S256), so MinniCode stops")
    scope = challenge.get("scope") or " ".join(
        s for s in resource_meta.get("scopes_supported") or [] if isinstance(s, str)
    )
    return {
        "issuer": issuer,
        "authorization_endpoint": meta["authorization_endpoint"],
        "token_endpoint": meta["token_endpoint"],
        "registration_endpoint": registration,
        "resource": resource,
        "scope": scope,
    }


def register(http: "httpx.Client", endpoint: str, redirect_uri: str) -> dict:
    import httpx

    try:
        resp = http.post(
            endpoint,
            json={
                "client_name": "MinniCode",
                "redirect_uris": [redirect_uri],
                "grant_types": ["authorization_code", "refresh_token"],
                "response_types": ["code"],
                "token_endpoint_auth_method": "none",
            },
        )
    except httpx.HTTPError as e:
        raise McpError(f"could not register with the authorization server: {e}") from None
    if resp.status_code not in (200, 201):
        raise McpError(f"the authorization server refused to register MinniCode ({_brief(resp)})")
    try:
        data = resp.json()
    except ValueError:
        data = None
    if not isinstance(data, dict) or not isinstance(data.get("client_id"), str):
        raise McpError("the authorization server registered MinniCode without a client_id")
    client = {"client_id": data["client_id"]}
    if isinstance(data.get("client_secret"), str):
        client["client_secret"] = data["client_secret"]
    return client


# --- the browser's way back ---


class Callback:
    """A one-shot listener on 127.0.0.1 for the authorization code. Only an answer carrying the
    expected `state` counts; any other request is refused and the wait goes on."""

    def __init__(self, state: str) -> None:
        self.state = state
        self.result: Optional[dict] = None
        self.refused = 0
        self._done = threading.Event()
        callback = self

        class Handler(BaseHTTPRequestHandler):
            timeout = 5  # a connection that says nothing, such as a browser's preconnect

            def log_message(self, *args):
                pass

            def do_GET(self):
                parts = urlsplit(self.path)
                query = {k: v[0] for k, v in parse_qs(parts.query).items()}
                # As bytes: compare_digest raises on a str with non-ASCII characters.
                if parts.path != CALLBACK_PATH or not secrets.compare_digest(
                    query.get("state", "").encode("utf-8"), callback.state.encode("utf-8")
                ):
                    callback.refused += 1
                    self._page(400, "This sign-in answer was not expected; it was ignored.")
                    return
                if callback._done.is_set():
                    self._page(400, "MinniCode already has its answer.")
                    return
                callback.result = query
                callback._done.set()
                if "error" in query:
                    self._page(200, "Sign-in was not completed. You can close this tab.")
                else:
                    self._page(200, "Signed in. You can close this tab and go back to MinniCode.")

            def _page(self, status, text):
                body = f"<!doctype html><title>MinniCode</title><p>{text}</p>".encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        # One thread a connection: an idle one must not hold up the browser's real answer, or
        # close(), which waits for the request in hand.
        self._httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self._httpd.server_address[1]
        self.redirect_uri = f"http://127.0.0.1:{self.port}{CALLBACK_PATH}"
        threading.Thread(target=self._httpd.serve_forever, daemon=True).start()

    def wait(self, timeout: float, poll: Optional[Callable[[], None]] = None) -> dict:
        deadline = time.monotonic() + timeout
        while not self._done.wait(0.1):
            if poll is not None:
                poll()
            if time.monotonic() > deadline:
                raise McpError(f"no answer from the browser within {int(timeout)} s")
        return self.result or {}

    def close(self) -> None:
        self._httpd.shutdown()
        self._httpd.server_close()


# --- tokens ---


def _token_request(http: "httpx.Client", endpoint: str, form: dict) -> dict:
    import httpx

    try:
        resp = http.post(endpoint, data=form, headers={"Accept": "application/json"})
    except httpx.HTTPError as e:
        raise McpError(f"could not reach the authorization server: {e}") from None
    if resp.status_code != 200:
        raise McpError(f"the authorization server refused ({_brief(resp)})")
    try:
        data = resp.json()
    except ValueError:
        data = None
    if not isinstance(data, dict) or not isinstance(data.get("access_token"), str):
        raise McpError("the authorization server answered without an access token")
    if str(data.get("token_type") or "bearer").lower() != "bearer":
        raise McpError(f"the authorization server gave a {data.get('token_type')} token")
    return data


def _expiry(data: dict) -> Optional[float]:
    seconds = data.get("expires_in")
    if isinstance(seconds, (int, float)) and seconds > 0:
        return time.time() + float(seconds)
    return None


def load(spec, store=None) -> Optional[dict]:
    """The saved sign-in for this server, if it was made for this exact URL."""
    raw = (store or tokens.store()).get(store_key(spec.name))
    try:
        record = json.loads(raw) if raw else None
    except ValueError:
        return None
    if not isinstance(record, dict) or record.get("url") != spec.url:
        return None
    if not isinstance(record.get("access_token"), str) or url_problem(
        str(record.get("token_endpoint") or "")
    ):
        return None
    return record


def save(spec, record: dict, store=None) -> None:
    (store or tokens.store()).put(store_key(spec.name), json.dumps(record))


def logout(spec, store=None) -> None:
    (store or tokens.store()).delete(store_key(spec.name))


def login(
    spec,
    confirm: Callable[[str], bool],
    poll: Optional[Callable[[], None]] = None,
    http: "Optional[httpx.Client]" = None,
    store=None,
    timeout: float = LOGIN_TIMEOUT_S,
) -> None:
    """Sign in to `spec`'s server in the browser and save the tokens. `confirm(url)` is asked
    before the browser opens; False stops without opening it."""
    own = http is None
    http = http or _client()
    try:
        meta = discover(http, spec.url, probe(http, spec.url))
        callback = Callback(secrets.token_urlsafe(32))
        try:
            if spec.client_id:
                client = {"client_id": spec.client_id}
            elif meta["registration_endpoint"]:
                client = register(http, meta["registration_endpoint"], callback.redirect_uri)
            else:
                raise McpError(
                    'the authorization server does not register clients: add "client_id" to '
                    "this server's entry (from the service's developer settings)"
                )
            verifier = _b64url(secrets.token_bytes(48))
            params = {
                "response_type": "code",
                "client_id": client["client_id"],
                "redirect_uri": callback.redirect_uri,
                "code_challenge": _b64url(hashlib.sha256(verifier.encode("ascii")).digest()),
                "code_challenge_method": "S256",
                "state": callback.state,
                "resource": meta["resource"],
            }
            if meta["scope"]:
                params["scope"] = meta["scope"]
            endpoint = meta["authorization_endpoint"]
            url = endpoint + ("&" if "?" in endpoint else "?") + urlencode(params)
            if not confirm(url):
                raise SignInCancelled("sign-in cancelled")
            open_browser(url)
            answer = callback.wait(timeout, poll)
        finally:
            callback.close()
        if "error" in answer:
            text = answer.get("error_description") or answer["error"]
            raise McpError(f"sign-in was refused: {redact(' '.join(str(text).split()))[:200]}")
        if "iss" in answer and answer["iss"].rstrip("/") != meta["issuer"].rstrip("/"):
            raise McpError("the sign-in answer came from another authorization server")
        if not answer.get("code"):
            raise McpError("the sign-in answer carried no code")
        form = {
            "grant_type": "authorization_code",
            "code": answer["code"],
            "redirect_uri": callback.redirect_uri,
            "client_id": client["client_id"],
            "code_verifier": verifier,
            "resource": meta["resource"],
        }
        if client.get("client_secret"):
            form["client_secret"] = client["client_secret"]
        data = _token_request(http, meta["token_endpoint"], form)
    finally:
        if own:
            http.close()
    save(
        spec,
        {
            "url": spec.url,
            "issuer": meta["issuer"],
            "token_endpoint": meta["token_endpoint"],
            "resource": meta["resource"],
            "client_id": client["client_id"],
            "client_secret": client.get("client_secret"),
            "access_token": data["access_token"],
            "refresh_token": data.get("refresh_token"),
            "expires_at": _expiry(data),
        },
        store,
    )


class Auth:
    """The access token of one signed-in server, for http.py: fresh on every request."""

    def __init__(self, spec, store=None, http: "Optional[httpx.Client]" = None) -> None:
        self.spec = spec
        self._store = store
        self._http = http
        self._lock = threading.Lock()
        record = load(spec, store)
        if record is None:
            raise NeedsSignIn(f"MCP server {spec.name} is not signed in: /mcp login {spec.name}")
        self._record = record

    def token(self) -> str:
        with self._lock:
            expires = self._record.get("expires_at")
            if isinstance(expires, (int, float)) and time.time() > expires - REFRESH_MARGIN_S:
                self._refresh()
            return self._record["access_token"]

    def refresh(self) -> None:
        with self._lock:
            self._refresh()

    def _refresh(self) -> None:
        name = self.spec.name
        record = self._record
        if not record.get("refresh_token"):
            raise NeedsSignIn(f"MCP server {name}: the sign-in expired; /mcp login {name}")
        form = {
            "grant_type": "refresh_token",
            "refresh_token": record["refresh_token"],
            "client_id": record["client_id"],
            "resource": record["resource"],
        }
        if record.get("client_secret"):
            form["client_secret"] = record["client_secret"]
        http = self._http or _client()
        try:
            data = _token_request(http, record["token_endpoint"], form)
        except McpError:
            raise NeedsSignIn(
                f"MCP server {name}: the sign-in expired or was revoked; /mcp login {name}"
            ) from None
        finally:
            if self._http is None:
                http.close()
        record = {
            **record,
            "access_token": data["access_token"],
            "refresh_token": data.get("refresh_token") or record.get("refresh_token"),
            "expires_at": _expiry(data),
        }
        self._record = record
        save(self.spec, record, self._store)
