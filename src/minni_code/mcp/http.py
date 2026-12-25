"""A remote MCP server over streamable HTTP.

Each JSON-RPC message is a POST to the server's URL. A request is answered with one JSON body or
an event stream (parsed here, no dependency) that may carry the server's own requests and
notifications before the answer; a notification or MinniCode's own answer gets 202. The
`Mcp-Session-Id` the server gives at initialize goes on every later request, with
`MCP-Protocol-Version`. A request runs on its own thread, so Esc and the timeout work as they do
for a stdio server.

The rules that keep a token where it belongs: https only, plain
http only to localhost; no user name or password in the URL; a redirect is followed only on the
configured origin (scheme, host and port), so headers and tokens never go anywhere else; a
header value never holds a line break. The server-to-client GET stream is not opened: v1 offers
tools only, and a tool list change shows on the next listing."""

import json
import threading
from typing import TYPE_CHECKING, Callable, Optional
from urllib.parse import urlsplit

from minni_code.core.crashreport import redact
from minni_code.mcp.client import Connection, McpError, encode

if TYPE_CHECKING:  # httpx loads with the first request, not with this module
    import httpx

CONNECT_TIMEOUT_S = 10
READ_TIMEOUT_S = 130  # a little over servers.CALL_TIMEOUT_S: a slow tool is the server's to end
NOTIFY_TIMEOUT_S = 10  # a notification or an answer is only acknowledged (202)
MAX_RESPONSE_BYTES = 10_000_000
MAX_REDIRECTS = 3
LOCAL_HOSTS = ("localhost", "127.0.0.1", "::1")


def url_problem(url: str) -> Optional[str]:
    """Why a server URL is refused, or None."""
    try:
        parts = urlsplit(url)
        host = parts.hostname
    except ValueError:
        return "url is not a valid address"
    if parts.scheme not in ("http", "https") or not host:
        return "url must be an http or https address"
    if parts.username is not None or parts.password is not None:
        return "url must not carry a user name or password; put a token in headers"
    if parts.scheme == "http" and host not in LOCAL_HOSTS:
        return "plain http is allowed only for localhost and 127.0.0.1; use https"
    return None


def origin(url: str) -> tuple:
    parts = urlsplit(url)
    port = parts.port or (443 if parts.scheme == "https" else 80)
    return parts.scheme, (parts.hostname or "").lower(), port


def origin_text(url: str) -> str:
    scheme, host, port = origin(url)
    return f"{scheme}://{host}:{port}"


def check_header(name: str, value: str) -> None:
    if any(c in name + value for c in "\r\n\0"):
        raise McpError(f"header {name} has a line break in its value")


class _Unauthorized(Exception):
    pass


def _rpc_error(resp: "httpx.Response") -> dict:
    """The code and data of the JSON-RPC error a refused request's body (already read) holds."""
    try:
        error = json.loads(resp.content)["error"]
        return {"code": error.get("code"), "data": error.get("data")}
    except Exception:  # noqa: BLE001 - any other body: the status line says it
        return {}


class HttpTransport:
    proc = None  # nothing runs on this machine

    def __init__(
        self,
        url: str,
        headers: dict,
        name: str,
        log,
        on_exit: Callable[[str], None],
        http: "Optional[httpx.Client]" = None,
        auth=None,
    ) -> None:
        import httpx

        for key, value in headers.items():
            check_header(key, value)
        self.url = url
        self.name = name
        self.log = log
        self._headers = dict(headers)
        self._on_exit = on_exit
        # oauth.Auth for a server that signs in: its token goes in the Authorization header.
        self._auth = auth
        self.session_id: Optional[str] = None
        self.protocol_version: Optional[str] = None
        self._stopping = False
        self._http = http or httpx.Client(
            timeout=httpx.Timeout(READ_TIMEOUT_S, connect=CONNECT_TIMEOUT_S),
            follow_redirects=False,
        )
        self.connection = Connection(self._send, name)

    # --- sending ---

    def _send(self, message: dict) -> None:
        if self._stopping:
            raise McpError(f"MCP server {self.name} is not running")
        if "method" in message and "id" in message:
            threading.Thread(target=self._exchange, args=(message,), daemon=True).start()
            return
        try:
            self._post(message)  # a notification or an answer: nothing comes back
        except McpError as e:
            raise McpError(f"MCP server {self.name}: {e}") from None

    def _exchange(self, message: dict) -> None:
        rid = message["id"]
        try:
            answered = self._post(message)
            if not answered:
                raise McpError("the server ended its answer without one")
        except McpError as e:
            error = {"message": str(e), "code": e.code, "data": e.data}
            self.connection.receive({"jsonrpc": "2.0", "id": rid, "error": error})
        except Exception as e:  # a reader thread never dies silently
            self.connection.receive(
                {"jsonrpc": "2.0", "id": rid, "error": {"message": f"unexpected error: {e}"}}
            )

    def _request_headers(self) -> dict:
        headers = {
            **self._headers,
            "Accept": "application/json, text/event-stream",
            "Content-Type": "application/json",
            "User-Agent": "MinniCode",
        }
        if self._auth is not None:
            headers["Authorization"] = f"Bearer {self._auth.token()}"
        if self.session_id:
            headers["Mcp-Session-Id"] = self.session_id
        if self.protocol_version:
            headers["MCP-Protocol-Version"] = self.protocol_version
        return headers

    def _post(self, message: dict) -> bool:
        """POST one message; True when the answer to it was read. A 401 with a sign-in
        refreshes the token once and tries again."""
        try:
            return self._post_once(message)
        except _Unauthorized:
            self._auth.refresh()
        try:
            return self._post_once(message)
        except _Unauthorized:
            raise McpError(
                f"the server refused the sign-in (HTTP 401); /mcp login {self.name}"
            ) from None

    def _post_once(self, message: dict) -> bool:
        import httpx

        body = encode(message)
        url = self.url
        expects_answer = "method" in message and "id" in message
        timeout = self._http.timeout if expects_answer else NOTIFY_TIMEOUT_S
        for _ in range(MAX_REDIRECTS + 1):
            try:
                with self._http.stream(
                    "POST", url, content=body, headers=self._request_headers(), timeout=timeout
                ) as resp:
                    if resp.is_redirect:
                        url = self._redirect_target(resp)
                        continue
                    return self._read(resp, message)
            except httpx.HTTPError as e:
                if self._stopping:
                    raise McpError("stopped") from None
                raise McpError(f"could not reach {origin_text(self.url)}: {e}") from None
        raise McpError(f"gave up after {MAX_REDIRECTS} redirects")

    def _redirect_target(self, resp: "httpx.Response") -> str:
        location = resp.headers.get("location") or ""
        target = str(resp.url.join(location))
        if url_problem(target) or origin(target) != origin(self.url):
            raise McpError(
                f"refused a redirect to another address ({origin_text(target)}): headers and "
                f"tokens go only to {origin_text(self.url)}"
            )
        if resp.status_code not in (307, 308):
            raise McpError(f"the server answered with a {resp.status_code} redirect")
        return target

    # --- reading ---

    def _read(self, resp: "httpx.Response", message: dict) -> bool:
        status = resp.status_code
        if message.get("method") == "initialize" and status < 300:
            self._take_session_id(resp.headers.get("mcp-session-id"))
        if status == 404 and self.session_id:
            reason = (
                f"the server ended the session; /mcp start {self.name} starts a new one "
                "(the model's next call asks to start it)"
            )
            self.connection.close(reason)
            self._on_exit(reason)
            raise McpError(reason)
        if status == 401 and self._auth is not None:
            raise _Unauthorized()
        if status >= 400:
            text = self._status_text(resp)  # reads the body
            raise McpError(text, **_rpc_error(resp))
        if "id" not in message or "method" not in message:
            return True  # 202 for a notification or an answer
        ctype = (resp.headers.get("content-type") or "").split(";")[0].strip().lower()
        if ctype == "text/event-stream":
            return self._read_events(resp, message["id"])
        if ctype == "application/json":
            data = b""
            for chunk in resp.iter_bytes():
                data += chunk
                if len(data) > MAX_RESPONSE_BYTES:
                    raise McpError("the answer was larger than 10 MB")
            try:
                parsed = json.loads(data.decode("utf-8", errors="replace"))
            except ValueError:
                raise McpError("the answer was not valid JSON") from None
            items = parsed if isinstance(parsed, list) else [parsed]
            return any(self._deliver(item, message["id"]) for item in items)
        raise McpError(
            f"the server answered with {ctype or 'no content type'}, not JSON or an event stream"
        )

    def _read_events(self, resp: "httpx.Response", rid) -> bool:
        size, data, event = 0, [], ""
        for line in resp.iter_lines():
            size += len(line) + 1
            if size > MAX_RESPONSE_BYTES:
                raise McpError("the answer was larger than 10 MB")
            if line == "":
                text, data, kind, event = "\n".join(data), [], event, ""
                if not text or kind not in ("", "message"):
                    continue
                try:
                    item = json.loads(text)
                except ValueError:
                    self.log.write(f"event: {text}")
                    continue
                if self._deliver(item, rid):
                    return True
            elif line.startswith(":"):
                continue  # a comment, often a keep-alive
            else:
                field, _, value = line.partition(":")
                value = value[1:] if value.startswith(" ") else value
                if field == "data":
                    data.append(value)
                elif field == "event":
                    event = value
        return False

    def _deliver(self, item, rid) -> bool:
        """Hand one message to the connection; True when it is the answer to `rid`."""
        if not isinstance(item, dict) or item.get("jsonrpc") != "2.0":
            return False
        self.connection.receive(item)
        return "method" not in item and item.get("id") == rid

    def _take_session_id(self, value: Optional[str]) -> None:
        if value is None:
            return
        if not (0 < len(value) <= 256 and all(0x21 <= ord(c) <= 0x7E for c in value)):
            raise McpError("the server gave a session id MinniCode cannot send back")
        self.session_id = value

    def _status_text(self, resp: "httpx.Response") -> str:
        import httpx

        try:
            snippet = resp.read()[:300].decode("utf-8", errors="replace")
        except httpx.HTTPError:
            snippet = ""
        snippet = redact(" ".join(snippet.split()))[:200]
        if resp.status_code == 401 and "resource_metadata" in (
            resp.headers.get("www-authenticate") or ""
        ):
            text = (
                'the server asks for a sign-in (HTTP 401): add "auth": "oauth" to its '
                f"entry, then /mcp login {self.name}"
            )
        elif resp.status_code in (401, 403):
            text = (
                f"the server refused the request (HTTP {resp.status_code}): check the token in "
                "this server's headers"
            )
        else:
            text = f"the server answered HTTP {resp.status_code}"
        return text + (f" ({snippet})" if snippet else "")

    # --- stopping ---

    def stop(self) -> None:
        import httpx

        if self._stopping:
            return
        self._stopping = True
        if self.session_id:
            try:
                headers = self._request_headers()
                headers.pop("Content-Type", None)
                self._http.request("DELETE", self.url, headers=headers, timeout=3)
            except httpx.HTTPError:
                pass  # the server may not offer it; the session simply times out there
        self._http.close()
        self.connection.close("stopped")
