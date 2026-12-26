"""A scripted MCP server over streamable HTTP, in process on a real socket, for
tests/mcp/test_mcp_http.py. It records every request it is sent (method, path, headers, body) so a
test can check what MinniCode sent and where.

mode: "json" answers each request with one JSON body; "sse" answers with an event stream that
first carries a ping request and a log notification, then the answer.
redirect: None, or a URL a POST to /mcp is sent to with a 307 instead of being answered.
status: None, or an HTTP status every POST gets (401, 500), with `error` as its body.
expire_after: None, or how many requests are answered before the session is "lost" (404).
oauth: False, or True to require a bearer token it issued itself: the same server then plays
the protected-resource metadata, the authorization server (metadata, registration, authorize,
token) and records each form it is sent. `as_meta` overrides fields of its metadata.
"""

import base64
import hashlib
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlencode, urlsplit

SESSION = "sess-7f3a"
TOOLS = [
    {
        "name": "echo",
        "description": "Echo the message back.",
        "inputSchema": {
            "type": "object",
            "properties": {"message": {"type": "string"}},
            "required": ["message"],
        },
    },
    {
        "name": "headers",
        "description": "Name the request headers the server received.",
        "inputSchema": {"type": "object", "properties": {}},
    },
]


class FakeHttpServer:
    def __init__(self, mode: str = "json") -> None:
        self.mode = mode
        self.redirect = None
        self.status = None
        self.error: dict = {"error": "nope"}
        self.expire_after = None
        self.content_type = None  # overrides the answer's content type
        self.oauth = False
        self.as_meta: dict = {}
        self.legacy = False  # 2025-03-26 style: no resource metadata, the server is its own issuer
        self.expires_in = 3600
        self.refresh_ok = True
        self.valid_tokens: set = set()
        self.issued = 0
        self.authorize_params: list = []
        self.token_forms: list = []
        self.registrations: list = []
        self._codes: dict = {}
        self.requests: list = []
        self.answered = 0
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                fake._post(self)

            def do_DELETE(self):
                fake.requests.append(
                    {"method": "DELETE", "path": self.path, "headers": dict(self.headers)}
                )
                self.send_response(200)
                self.send_header("Content-Length", "0")
                self.end_headers()

            def do_GET(self):
                fake.requests.append({"method": "GET", "path": self.path})
                fake._get(self)

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.httpd.server_address[1]
        self.url = f"http://127.0.0.1:{self.port}/mcp"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def close(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()

    def posts(self) -> list:
        return [r for r in self.requests if r["method"] == "POST" and "body" in r]

    @property
    def base(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def metadata(self) -> dict:
        meta = {
            "issuer": f"{self.base}/as",
            "authorization_endpoint": f"{self.base}/as/authorize",
            "token_endpoint": f"{self.base}/as/token",
            "registration_endpoint": f"{self.base}/as/register",
            "code_challenge_methods_supported": ["S256"],
        }
        meta.update(self.as_meta)
        return {k: v for k, v in meta.items() if v is not None}

    def _issuer(self) -> str:
        return self.base if self.legacy else self.metadata()["issuer"]

    def _issue(self) -> dict:
        self.issued += 1
        token = f"at-{self.issued}"
        self.valid_tokens.add(token)
        return {
            "access_token": token,
            "token_type": "Bearer",
            "expires_in": self.expires_in,
            "refresh_token": f"rt-{self.issued}",
        }

    # --- the authorization server ---

    def _get(self, h) -> None:
        parts = urlsplit(h.path)
        if self.legacy and parts.path == "/.well-known/oauth-authorization-server":
            meta = {**self.metadata(), "issuer": self.base}
            return self._send(h, 200, "application/json", json.dumps(meta), {})
        if self.legacy and "protected-resource" in parts.path:
            return self._plain(h, 404, b"")
        if parts.path == "/.well-known/oauth-protected-resource/mcp":
            body = {
                "resource": self.url,
                "authorization_servers": [f"{self.base}/as"],
                "scopes_supported": ["read"],
            }
            return self._send(h, 200, "application/json", json.dumps(body), {})
        if parts.path == "/.well-known/oauth-authorization-server/as":
            return self._send(h, 200, "application/json", json.dumps(self.metadata()), {})
        if parts.path == "/as/authorize":
            params = {k: v[0] for k, v in parse_qs(parts.query).items()}
            self.authorize_params.append(params)
            code = f"code-{len(self.authorize_params)}"
            self._codes[code] = params
            target = (
                params["redirect_uri"]
                + "?"
                + urlencode({"code": code, "state": params["state"], "iss": self._issuer()})
            )
            h.send_response(302)
            h.send_header("Location", target)
            h.send_header("Content-Length", "0")
            h.end_headers()
            return
        self._plain(h, 404, b"")

    def _as_post(self, h, raw: bytes) -> None:
        path = urlsplit(h.path).path
        if path == "/as/register":
            self.registrations.append(json.loads(raw))
            return self._send(h, 201, "application/json", json.dumps({"client_id": "client-1"}), {})
        form = {k: v[0] for k, v in parse_qs(raw.decode("utf-8")).items()}
        self.token_forms.append(form)
        if form.get("grant_type") == "authorization_code":
            asked = self._codes.pop(form.get("code"), None)
            verifier = form.get("code_verifier", "").encode("ascii")
            challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier).digest())
            if (
                asked is None
                or challenge.rstrip(b"=").decode("ascii") != asked["code_challenge"]
                or form.get("redirect_uri") != asked["redirect_uri"]
            ):
                return self._send(h, 400, "application/json", '{"error": "invalid_grant"}', {})
            return self._send(h, 200, "application/json", json.dumps(self._issue()), {})
        if form.get("grant_type") == "refresh_token" and self.refresh_ok:
            return self._send(h, 200, "application/json", json.dumps(self._issue()), {})
        self._send(h, 400, "application/json", '{"error": "invalid_grant"}', {})

    # --- answering ---

    def _post(self, h) -> None:
        length = int(h.headers.get("Content-Length") or 0)
        raw = h.rfile.read(length)
        if h.path.startswith("/as/"):
            self.requests.append({"method": "POST", "path": h.path, "headers": dict(h.headers)})
            return self._as_post(h, raw)
        body = json.loads(raw or b"null")
        self.requests.append(
            {"method": "POST", "path": h.path, "headers": dict(h.headers), "body": body}
        )
        if self.redirect and h.path == "/mcp":
            h.send_response(307)
            h.send_header("Location", self.redirect)
            h.send_header("Content-Length", "0")
            h.end_headers()
            return
        if self.oauth:
            given = (h.headers.get("Authorization") or "").removeprefix("Bearer ")
            if given not in self.valid_tokens:
                meta = f"{self.base}/.well-known/oauth-protected-resource/mcp"
                h.send_response(401)
                challenge = (
                    'Bearer realm="OAuth"'
                    if self.legacy
                    else f'Bearer resource_metadata="{meta}", scope="read"'
                )
                h.send_header("WWW-Authenticate", challenge)
                h.send_header("Content-Length", "0")
                h.end_headers()
                return
        if self.status:
            text = json.dumps(self.error).encode()
            h.send_response(self.status)
            h.send_header("Content-Type", "application/json")
            h.send_header("Content-Length", str(len(text)))
            h.end_headers()
            h.wfile.write(text)
            return
        method = body.get("method") if isinstance(body, dict) else None
        if method != "initialize":
            if h.headers.get("Mcp-Session-Id") != SESSION:
                return self._plain(h, 400, b"missing session")
            if self.expire_after is not None and self.answered >= self.expire_after:
                return self._plain(h, 404, b"no such session")
        if not isinstance(body, dict) or "id" not in body or method is None:
            return self._plain(h, 202, b"")  # a notification or an answer to our ping
        self.answered += 1
        answer = {"jsonrpc": "2.0", "id": body["id"], "result": self._result(h, body)}
        extra = {"Mcp-Session-Id": SESSION} if method == "initialize" else {}
        if self.mode == "sse" and method != "initialize":
            events = [
                {"jsonrpc": "2.0", "id": "srv-1", "method": "ping"},
                {"jsonrpc": "2.0", "method": "notifications/message", "params": {"data": "hi"}},
                answer,
            ]
            data = "".join(f"event: message\ndata: {json.dumps(e)}\n\n" for e in events)
            return self._send(h, 200, self.content_type or "text/event-stream", data, extra)
        self._send(h, 200, self.content_type or "application/json", json.dumps(answer), extra)

    def _result(self, h, body) -> dict:
        method, params = body["method"], body.get("params") or {}
        if method == "initialize":
            return {
                "protocolVersion": params.get("protocolVersion"),
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "fake-http", "version": "1"},
            }
        if method == "tools/list":
            return {"tools": TOOLS}
        if method == "tools/call":
            if params.get("name") == "headers":
                names = sorted(k.lower() for k in h.headers.keys())
                return {"content": [{"type": "text", "text": ",".join(names)}]}
            message = (params.get("arguments") or {}).get("message")
            return {"content": [{"type": "text", "text": f"Echo: {message}"}]}
        return {}

    def _plain(self, h, status, data: bytes) -> None:
        h.send_response(status)
        h.send_header("Content-Length", str(len(data)))
        h.end_headers()
        if data:
            h.wfile.write(data)

    def _send(self, h, status, ctype, text, extra) -> None:
        data = text.encode("utf-8")
        h.send_response(status)
        h.send_header("Content-Type", ctype)
        h.send_header("Content-Length", str(len(data)))
        for k, v in extra.items():
            h.send_header(k, v)
        h.end_headers()
        h.wfile.write(data)
