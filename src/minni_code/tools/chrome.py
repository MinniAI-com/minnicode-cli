"""The terminal's Chrome: a Minni AI branded window the terminal fully controls. An app has
its own browser instead.

The `chrome` tool starts the user's installed Google Chrome (or Edge or Chromium when Chrome is
missing) with MinniCode's own profile, `<MinniCode home>/chrome`, never the user's own profile:
their sign-ins, saved passwords and cookies live there. The window is branded Minni AI: a light
purple theme, the profile named Minni AI, the window titled Minni AI and a Minni AI start tab.
The user signs in there themselves, once, to the sites MinniCode should use, and those sign-ins
stay in that profile; MinniCode never types a credential.

It drives the window over the DevTools protocol on 127.0.0.1: open, read, a page map with refs,
click (by ref, selector, visible text or position), type, keys, hover, select, scroll, wait,
back, forward, reload, tabs, screenshot, page JavaScript, download and upload, close. Page
JavaScript and an upload ask every time, in every mode (safety.chrome_always_asks).

Terminal and VS Code only: an app with a browser of its own does
not offer this tool (agent.session_tool_schemas) and refuses it here. A child agent never gets it
(safety/child_rules.REFUSED_TOOLS). Page text reaches the model fenced as untrusted web content, and
any chrome call counts as reading outside (safety.OUTSIDE_TOOLS), so a later memory save asks.
Every action judges the page as it is now, every frame, before and after (_guard).

No new dependency: the WebSocket client below is the small part of RFC 6455 a local DevTools
connection needs (text frames, masking, ping, close).
"""

import base64
import collections
import json
import os
import pathlib
import re
import select
import shutil
import socket
import struct
import subprocess
import sys
import threading
import time
import urllib.parse
from typing import Optional

# httpx is imported where it is used, so an app's start does not load it.
from minni_code.tools.fs import ToolError

ACTIONS = (
    "open",
    "read",
    "map",
    "click",
    "type",
    "key",
    "hover",
    "select",
    "scroll",
    "wait",
    "back",
    "forward",
    "reload",
    "tabs",
    "tab_new",
    "tab_switch",
    "tab_close",
    "screenshot",
    "console",
    "network",
    "dialog",
    "javascript",
    "download",
    "upload",
    "close",
)
# Asked every time, whatever approves the rest (an upload sends a file of the user's to a
# website).
ALWAYS_ASK = frozenset({"javascript", "upload"})
MAX_CHARS = 20000
MAX_MAP = 150
MAX_WAIT_S = 30
MAX_HOLD_S = 10
MAX_SCRIPT = 20000
MAX_DOWNLOAD = 50 * 1024 * 1024
START_WAIT_S = 15
CALL_TIMEOUT_S = 20
NOT_FOUND = (
    "No Chrome, Edge or Chromium found on this computer. Install Google Chrome, or open the page "
    "with run_shell and its path or address."
)
NOT_OPEN = "Chrome is not open: call chrome with action open and a url first."
STILL_OPEN = (
    "The Minni AI Chrome window of an earlier session is still running and does not answer. Tell "
    "the person: quit that window, then this works again. Their everyday Chrome is another one."
)
CREDENTIAL_REFUSED = (
    "Refused: MinniCode never types a password, card number, CVV, SSN, one-time code or other "
    "credential into a page. Nothing was typed. If the page needs a sign-in, tell the user: they "
    "sign in themselves in the Minni AI Chrome window, and it stays signed in there."
)
SIGN_IN_NOTE = (
    "This page asks for a sign-in. MinniCode never types passwords: ask the person to sign in "
    "themselves in the Minni AI Chrome window (it stays signed in there), then carry on."
)
_SECRET_FIELD = ("password", "cc-", "card", "cvv", "cvc", "one-time", "otp", "ssn")

_state: dict = {"proc": None, "port": None, "tab": None, "key": None}


# ---- finding and starting the browser -------------------------------------------------------


def find_browser() -> Optional[str]:
    """Chrome first, then Edge, then Chromium; None when none is installed."""
    if sys.platform == "win32":
        bases = [os.environ.get(n) for n in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA")]
        tails = (
            ("Google", "Chrome", "Application", "chrome.exe"),
            ("Microsoft", "Edge", "Application", "msedge.exe"),
            ("Chromium", "Application", "chrome.exe"),
        )
        for tail in tails:
            for base in bases:
                if base and os.path.isfile(os.path.join(base, *tail)):
                    return os.path.join(base, *tail)
        return None
    if sys.platform == "darwin":
        for app in ("Google Chrome", "Microsoft Edge", "Chromium"):
            path = f"/Applications/{app}.app/Contents/MacOS/{app}"
            if os.path.isfile(path):
                return path
        return None
    for name in (
        "google-chrome",
        "google-chrome-stable",
        "chromium",
        "chromium-browser",
        "microsoft-edge",
    ):
        found = shutil.which(name)
        if found:
            return found
    return None


def profile_dir() -> str:
    from minni_code.core import config

    return str(config.user_home_dir() / "chrome")


# ---- the Minni AI window: branding and the start tab --------------------------------------

BRAND = "Minni AI"
LAVENDER = 0xFF8C7DFF  # minniai.com's accent (MinniUXSkill --accent #8c7dff), as Chrome's ARGB
START_NAME = "minni-start.html"
START_HTML = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>Minni AI</title>
<link rel="icon" href="data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' \
viewBox='0 0 32 32'%3E%3Crect width='32' height='32' rx='8' fill='%238c7dff'/%3E%3Ctext x='16' \
y='22' font-family='Arial' font-weight='700' font-size='17' fill='white' \
text-anchor='middle'%3EM%3C/text%3E%3C/svg%3E">
<style>
body{margin:0;min-height:100vh;display:flex;align-items:center;justify-content:center;
background:#efebff;color:#1d1b26;font:16px/1.5 system-ui,-apple-system,"Segoe UI",sans-serif}
main{max-width:560px;margin:24px;padding:40px;background:#fff;border-radius:6px;
border-top:3px solid #8c7dff;box-shadow:0 1px 3px rgba(29,27,38,.08)}
h1{margin:0 0 8px;font-size:28px;letter-spacing:-.02em}
.mark{display:inline-block;width:12px;height:12px;border-radius:3px;background:#8c7dff;
margin-right:10px}
p{margin:8px 0;color:#4a4757}
</style></head>
<body><main>
<h1><span class="mark"></span>Minni AI</h1>
<p>MinniCode is driving this window. It is MinniCode's own Chrome profile, apart from your
everyday Chrome and its sign-ins.</p>
<p>Sign in here yourself to the sites you want MinniCode to use. Your sign-ins stay in this
window, and MinniCode never types a password, card or one-time code.</p>
</main></body></html>
"""


def start_page() -> str:
    return os.path.join(profile_dir(), START_NAME)


def _file_path(url: str) -> Optional[str]:
    parts = urllib.parse.urlsplit(str(url or ""))
    if parts.scheme.lower() != "file" or (parts.netloc and parts.netloc.lower() != "localhost"):
        return None
    path = urllib.parse.unquote(parts.path)
    if sys.platform == "win32" and path.startswith("/") and len(path) > 2 and path[2] == ":":
        path = path[1:]
    return path


def _is_start(url: str) -> bool:
    """Whether `url` is the Minni AI start tab: the one file in MinniCode's home Chrome may
    show (MinniCode writes it, it holds nothing else, and _guard lets only it through)."""
    path = _file_path(url)
    if not path:
        return False
    try:
        return os.path.normcase(os.path.realpath(path)) == os.path.normcase(
            os.path.realpath(start_page())
        )
    except (OSError, ValueError):
        return False


def _signed(argb: int) -> int:
    return argb - (1 << 32) if argb >= 1 << 31 else argb


def _read_json(path: str) -> dict:
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _branch(data: dict, *keys) -> dict:
    for key in keys:
        if not isinstance(data.get(key), dict):
            data[key] = {}
        data = data[key]
    return data


def brand_profile(profile: str) -> None:
    """Theme MinniCode's own profile light purple and name it Minni AI, before Chrome starts.
    Only these keys change; every other setting, sign-in and cookie is left as Chrome wrote
    it."""
    from minni_code.core import atomic

    prefs_path = os.path.join(profile, "Default", "Preferences")
    prefs = _read_json(prefs_path)
    theme = _branch(prefs, "browser", "theme")
    # Chrome has stored the theme under both spellings across versions; both are written.
    for name in ("user_color", "user_color2"):
        theme[name] = _signed(LAVENDER)
    for name in ("color_variant", "color_variant2"):
        theme[name] = 1  # tonal spot: the colour itself, lightened
    for name in ("color_scheme", "color_scheme2"):
        theme[name] = 1  # light
    for name in ("is_grayscale", "is_grayscale2"):
        theme[name] = False
    profile_prefs = _branch(prefs, "profile")
    profile_prefs["name"] = BRAND
    profile_prefs["using_default_name"] = False
    os.makedirs(os.path.dirname(prefs_path), exist_ok=True)
    atomic.write_text(prefs_path, json.dumps(prefs), private=True)
    state_path = os.path.join(profile, "Local State")
    state = _read_json(state_path)
    cache = _branch(state, "profile", "info_cache", "Default")
    cache["name"] = BRAND
    cache["is_using_default_name"] = False
    atomic.write_text(state_path, json.dumps(state), private=True)
    atomic.write_text(start_page(), START_HTML)


# ---- the running browser --------------------------------------------------------------------


def _alive(port) -> bool:
    import httpx

    if not port:
        return False
    try:
        return httpx.get(f"http://127.0.0.1:{port}/json/version", timeout=2).status_code == 200
    except httpx.HTTPError:
        return False


def _left_open(marker: str) -> Optional[int]:
    """The port of MinniCode's own Chrome when it still runs from a session whose window was
    closed, or from another session. Chrome writes the file with its port and its own address,
    and keeps one process for a profile, so a second start would only hand its page to the first.
    The address has to match: by now the port may be another program's."""
    import httpx

    try:
        with open(marker, encoding="utf-8") as f:
            port, address = int(f.readline().strip()), f.readline().strip()
        if not address.startswith("/devtools/browser/"):
            return None
        info = httpx.get(f"http://127.0.0.1:{port}/json/version", timeout=2).json()
        found = str(info.get("webSocketDebuggerUrl") or "")
    except (OSError, ValueError, AttributeError, httpx.HTTPError):
        return None
    return port if urllib.parse.urlsplit(found).path == address else None


def _start() -> None:
    exe = find_browser()
    if not exe:
        raise ToolError(NOT_FOUND)
    profile = profile_dir()
    os.makedirs(profile, exist_ok=True)
    marker = os.path.join(profile, "DevToolsActivePort")
    port = _left_open(marker)
    if port:
        _state.update(proc=None, port=port, tab=None, key="__minni_" + os.urandom(6).hex())
        return
    brand_profile(profile)
    try:
        os.remove(marker)
    except OSError:
        pass
    args = [
        exe,
        f"--user-data-dir={profile}",
        "--remote-debugging-port=0",
        "--remote-debugging-address=127.0.0.1",
        "--no-first-run",
        "--no-default-browser-check",
        f"--window-name={BRAND}",
        pathlib.Path(start_page()).resolve().as_uri(),
    ]
    kwargs = {
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
    }
    if sys.platform != "win32":
        kwargs["start_new_session"] = True
    _state["proc"] = subprocess.Popen(args, **kwargs)
    _state["tab"] = None
    _state["key"] = "__minni_" + os.urandom(6).hex()
    deadline = time.monotonic() + START_WAIT_S
    handed_over = None  # when it ended: it gave its page to one that runs already
    while time.monotonic() < deadline and time.monotonic() < (handed_over or deadline) + 3:
        if handed_over is None and _state["proc"].poll() == 0:
            handed_over = time.monotonic()
        try:
            with open(marker, encoding="utf-8") as f:
                port = int(f.readline().strip())
            if _alive(port):
                _state["port"] = port
                return
        except (OSError, ValueError):
            pass
        time.sleep(0.2)
    if handed_over is not None:
        raise ToolError(STILL_OPEN)
    raise ToolError(f"Chrome started but its DevTools port did not answer within {START_WAIT_S}s.")


def _http(method: str, path: str):
    import httpx

    port = _state["port"]
    response = httpx.request(method, f"http://127.0.0.1:{port}{path}", timeout=5)
    try:
        return response.json()
    except ValueError:
        return response.text


def _pages() -> list:
    """The window's tabs, as DevTools lists them."""
    found = _http("GET", "/json/list")
    return [p for p in found or [] if p.get("type") == "page" and p.get("webSocketDebuggerUrl")]


def _short(tab_id: str) -> str:
    return str(tab_id or "")[:6].lower()


def _new_tab(url: str) -> dict:
    """A new tab, in use from now on. It opens blank and gets its watcher first, so the page's
    first console messages and requests are seen, then loads `url`."""
    made = _http("PUT", "/json/new?about:blank")
    if not isinstance(made, dict) or not made.get("id"):
        raise ToolError("Chrome did not open a new tab.")
    _state["tab"] = made["id"]
    _http("GET", f"/json/activate/{made['id']}")
    if _watch(made) is not None:
        time.sleep(0.2)  # its enable commands reach Chrome before the page starts loading
    if url != "about:blank":
        page = _Page(made["webSocketDebuggerUrl"])
        try:
            page.call("Page.navigate", {"url": url})
        finally:
            page.close()
    return made


def _current() -> dict:
    """The tab MinniCode works in: the one it last used, else the newest that is not the start
    tab, else a new blank one."""
    pages = _pages()
    for p in pages:
        if p["id"] == _state["tab"]:
            return p
    for p in pages:
        if not _is_start(p.get("url")):
            _state["tab"] = p["id"]
            return p
    return _new_tab("about:blank")


# ---- a minimal WebSocket client (RFC 6455) -------------------------------------------------


class _Socket:
    def __init__(self, url: str, timeout: float = CALL_TIMEOUT_S) -> None:
        parts = urllib.parse.urlsplit(url)
        if parts.scheme != "ws" or parts.hostname not in ("127.0.0.1", "localhost"):
            raise ToolError("Chrome's DevTools address is not on this computer; refused.")
        self.sock = socket.create_connection((parts.hostname, parts.port or 80), timeout=timeout)
        key = base64.b64encode(os.urandom(16)).decode()
        path = parts.path + (f"?{parts.query}" if parts.query else "")
        request = (
            f"GET {path} HTTP/1.1\r\nHost: {parts.hostname}:{parts.port}\r\n"
            "Upgrade: websocket\r\nConnection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n"
        )
        self.sock.sendall(request.encode())
        head = b""
        while b"\r\n\r\n" not in head:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise ToolError("Chrome closed the DevTools connection.")
            head += chunk
        status = head.split(b"\r\n", 1)[0]
        if b" 101 " not in status + b" ":
            raise ToolError(
                f"Chrome refused the DevTools connection: {status.decode(errors='replace')}"
            )
        self.buffer = head.split(b"\r\n\r\n", 1)[1]

    def _read(self, n: int) -> bytes:
        while len(self.buffer) < n:
            chunk = self.sock.recv(65536)
            if not chunk:
                raise ToolError("Chrome closed the DevTools connection.")
            self.buffer += chunk
        data, self.buffer = self.buffer[:n], self.buffer[n:]
        return data

    def send(self, text: str, opcode: int = 0x1) -> None:
        data = text.encode() if isinstance(text, str) else text
        header = bytes([0x80 | opcode])
        n = len(data)
        if n < 126:
            header += bytes([0x80 | n])
        elif n < 65536:
            header += bytes([0x80 | 126]) + struct.pack(">H", n)
        else:
            header += bytes([0x80 | 127]) + struct.pack(">Q", n)
        mask = os.urandom(4)
        masked = bytes(b ^ mask[i % 4] for i, b in enumerate(data))
        self.sock.sendall(header + mask + masked)

    def receive(self) -> str:
        message = b""
        while True:
            first, second = self._read(2)
            opcode = first & 0x0F
            n = second & 0x7F
            if n == 126:
                n = struct.unpack(">H", self._read(2))[0]
            elif n == 127:
                n = struct.unpack(">Q", self._read(8))[0]
            if second & 0x80:
                mask = self._read(4)
                payload = bytes(b ^ mask[i % 4] for i, b in enumerate(self._read(n)))
            else:
                payload = self._read(n)
            if opcode == 0x8:
                raise ToolError("Chrome closed the DevTools connection.")
            if opcode == 0x9:
                self.send(payload, opcode=0xA)
                continue
            if opcode in (0x1, 0x2, 0x0):
                message += payload
                if first & 0x80:
                    return message.decode("utf-8", errors="replace")

    def close(self) -> None:
        try:
            self.sock.close()
        except OSError:
            pass


class _Page:
    """One DevTools connection to a tab; call() returns a command's result."""

    def __init__(self, ws_url: str) -> None:
        self.ws = _Socket(ws_url)
        self.next_id = 0
        self.tab = ws_url.rstrip("/").rsplit("/", 1)[-1]  # .../devtools/page/<id>

    def call(self, method: str, params: Optional[dict] = None) -> dict:
        self.next_id += 1
        mine = self.next_id
        self.ws.send(json.dumps({"id": mine, "method": method, "params": params or {}}))
        deadline = time.monotonic() + CALL_TIMEOUT_S
        while True:
            # Waiting a second at a time, between whole frames: a page's alert() or confirm()
            # holds every script call, so an open dialog ends the wait with what it says.
            if not self.ws.buffer and not select.select([self.ws.sock], [], [], 1.0)[0]:
                dialog = _open_dialog(self.tab)
                if dialog:
                    raise ToolError(dialog)
                if time.monotonic() > deadline:
                    raise ToolError(f"Chrome did not answer {method} within {CALL_TIMEOUT_S}s.")
                continue
            reply = json.loads(self.ws.receive())
            if reply.get("id") != mine:
                continue  # an event
            if "error" in reply:
                raise ToolError(f"Chrome: {reply['error'].get('message', 'error')}")
            return reply.get("result") or {}

    def evaluate(self, expression: str, by_value: bool = True):
        result = self.call(
            "Runtime.evaluate",
            {"expression": expression, "returnByValue": by_value, "awaitPromise": True},
        )
        if result.get("exceptionDetails"):
            text = result["exceptionDetails"].get("exception", {}).get("description") or "error"
            raise ToolError(f"The page's script failed: {text.splitlines()[0]}")
        value = result.get("result") or {}
        return value.get("value") if by_value else value

    def wait_loaded(self, seconds: float = 15) -> None:
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            try:
                if self.evaluate("document.readyState") in ("interactive", "complete"):
                    return
            except ToolError:
                pass
            time.sleep(0.25)

    def close(self) -> None:
        self.ws.close()


# ---- what each tab says while MinniCode works: console, network, dialogs ---------------------

MAX_LOG = 200
_watchers: dict = {}


class _Watcher(threading.Thread):
    """Its own DevTools connection to one tab, listening for as long as the tab lives: console
    messages and uncaught errors, the network requests (method, address, status; never a
    header or a body) and an open alert, confirm or prompt."""

    def __init__(self, ws_url: str) -> None:
        super().__init__(daemon=True)
        self.ws = _Socket(ws_url)
        self.ws.sock.settimeout(None)
        self.lock = threading.Lock()
        self.console: collections.deque = collections.deque(maxlen=MAX_LOG)
        self.network: collections.deque = collections.deque(maxlen=MAX_LOG)
        self.requests: dict = {}
        self.seen = {"console": 0, "network": 0}
        self.count = {"console": 0, "network": 0}
        self.dialog: Optional[dict] = None
        self.next_id = 0
        for method in ("Runtime.enable", "Log.enable", "Network.enable", "Page.enable"):
            self.send(method)
        # MinniCode's Chrome is where a person's own pages are tested: never a stale script.
        self.send("Network.setCacheDisabled", {"cacheDisabled": True})

    def send(self, method: str, params: Optional[dict] = None) -> None:
        self.next_id += 1
        self.ws.send(json.dumps({"id": self.next_id, "method": method, "params": params or {}}))

    def _add(self, kind: str, item: dict) -> None:
        with self.lock:
            getattr(self, kind).append(item)
            self.count[kind] += 1

    def run(self) -> None:
        try:
            while True:
                self._event(json.loads(self.ws.receive()))
        except (ToolError, OSError, ValueError):
            pass
        finally:
            self.ws.close()

    def _event(self, message: dict) -> None:
        method, p = message.get("method"), message.get("params") or {}
        if method == "Runtime.consoleAPICalled":
            parts = []
            for arg in p.get("args") or []:
                value = arg.get("value", arg.get("description", arg.get("type", "")))
                parts.append(value if isinstance(value, str) else json.dumps(value))
            frame = ((p.get("stackTrace") or {}).get("callFrames") or [{}])[0]
            self._add("console", {"level": p.get("type"), "text": " ".join(parts), "at": frame})
        elif method == "Runtime.exceptionThrown":
            d = p.get("exceptionDetails") or {}
            text = (d.get("exception") or {}).get("description") or d.get("text") or "error"
            self._add("console", {"level": "uncaught error", "text": text, "at": d})
        elif method == "Log.entryAdded":
            e = p.get("entry") or {}
            self._add("console", {"level": e.get("level"), "text": e.get("text"), "at": e})
        elif method == "Network.requestWillBeSent":
            r = p.get("request") or {}
            item = {"method": r.get("method"), "url": r.get("url"), "type": p.get("type")}
            self.requests[p.get("requestId")] = item
            self._add("network", item)
        elif method == "Network.responseReceived":
            item = self.requests.get(p.get("requestId"))
            if item is not None:
                item["status"] = (p.get("response") or {}).get("status")
        elif method == "Network.loadingFailed":
            item = self.requests.get(p.get("requestId"))
            if item is not None:
                item["status"] = p.get("errorText") or "failed"
        elif method == "Page.javascriptDialogOpening":
            self.dialog = {"type": p.get("type"), "message": p.get("message") or ""}
        elif method == "Page.javascriptDialogClosed":
            self.dialog = None

    def new(self, kind: str) -> list:
        """What arrived since the last time this kind was read."""
        with self.lock:
            items = list(getattr(self, kind))
            fresh = self.count[kind] - self.seen[kind]
            self.seen[kind] = self.count[kind]
        return items[-fresh:] if fresh else []


def _watch(tab: dict) -> Optional["_Watcher"]:
    found = _watchers.get(tab.get("id"))
    if found is not None and found.is_alive():
        return found
    try:
        watcher = _Watcher(tab["webSocketDebuggerUrl"])
    except (ToolError, OSError, KeyError):
        return None
    watcher.start()
    _watchers[tab["id"]] = watcher
    return watcher


def _open_dialog(tab_id: str) -> Optional[str]:
    watcher = _watchers.get(tab_id)
    dialog = watcher.dialog if watcher is not None else None
    if not dialog:
        return None
    message = str(dialog.get("message") or "")[:300]
    return (
        f"The page shows {_a(dialog.get('type') or 'dialog')} box: {message!r}. Nothing else "
        "runs on it until it is answered: chrome action dialog with text accept or dismiss."
    )


def _a(word: str) -> str:
    return ("an " if str(word)[:1].lower() in "aeiou" else "a ") + str(word)


def _redact(url: str) -> str:
    from minni_code.safety import redact as redaction

    url = redaction.redact(str(url or ""))
    return url if len(url) <= 300 else url[:300] + "..."


def log_action(action: str, text: str = "") -> str:
    """The tab's new console messages or network requests since the last look, fenced."""
    tab = _current()
    watcher = _watch(tab)
    if watcher is None:
        raise ToolError("Chrome's console and network for this tab cannot be read.")
    wanted = str(text or "").lower()
    lines = []
    if action == "console":
        for item in watcher.new("console"):
            level = str(item.get("level") or "log")
            if wanted == "errors" and "error" not in level:
                continue
            at = item.get("at") or {}
            where = at.get("url") or ""
            if where:
                where = f" ({_redact(where)}:{int(at.get('lineNumber') or 0) + 1})"
            line = f"[{level}] {str(item.get('text') or '')[:500]}{where}"
            if wanted and wanted != "errors" and wanted not in line.lower():
                continue
            lines.append(line)
        empty = "(no new console messages since the last look)"
    else:
        for item in watcher.new("network"):
            line = (
                f"{item.get('method')} {item.get('status', 'pending')} {item.get('type') or ''} "
                f"{_redact(item.get('url'))}"
            )
            if wanted and wanted not in line.lower():
                continue
            lines.append(line)
        empty = "(no new requests since the last look)"
    return _fence(f"chrome {action}", "\n".join(lines[-MAX_LOG:]) or empty)


def dialog_action(text: str) -> str:
    """Answer the page's alert, confirm or prompt: accept, dismiss, or accept:<reply>."""
    from minni_code.mcp.secrets import looks_like_credential

    tab = _current()
    watcher = _watch(tab)
    if watcher is None or not watcher.dialog:
        return "No dialog is open on this tab."
    answer = str(text or "accept").strip()
    accept = answer.lower().startswith("accept")
    reply = answer.split(":", 1)[1].strip() if accept and ":" in answer else ""
    if reply and looks_like_credential(reply):
        raise ToolError(CREDENTIAL_REFUSED)
    shown = dict(watcher.dialog)
    params = {"accept": accept}
    if reply:
        params["promptText"] = reply
    watcher.send("Page.handleJavaScriptDialog", params)
    deadline = time.monotonic() + 3
    while watcher.dialog and time.monotonic() < deadline:
        time.sleep(0.1)
    verb = "Accepted" if accept else "Dismissed"
    return f"{verb} the page's {shown.get('type') or 'dialog'} box."


# ---- what the model may ask -----------------------------------------------------------------


def check_url(url) -> str:
    """http(s), about:blank, or a file:/// that is no refused place and no secrets file."""
    from minni_code.tools import fs

    text = str(url or "").strip()
    if not text:
        raise ToolError("chrome open needs a url (http://, https:// or a file path).")
    if os.path.isabs(text) and os.path.exists(text):
        text = pathlib.Path(text).resolve().as_uri()
    parts = urllib.parse.urlsplit(text)
    scheme = parts.scheme.lower()
    if text == "about:blank" or scheme in ("http", "https"):
        return text
    if scheme == "file":
        # A host in a file address is a network share (file://server/share/x): the path alone
        # would be judged as a local one. Refused, as every tool refuses a network path.
        if parts.netloc and parts.netloc.lower() != "localhost":
            raise ToolError("Refused: a network file address is not on this computer.")
        path = urllib.parse.unquote(parts.path)
        if sys.platform == "win32" and path.startswith("/") and len(path) > 2 and path[2] == ":":
            path = path[1:]
        if path.startswith(("\\\\", "//")):
            raise ToolError("Refused: a network path is not on this computer.")
        real = os.path.realpath(path)
        why = fs.refused_location(real)
        if why:
            raise ToolError(f"Refused: that file is inside {why}.")
        if fs.is_secret_path(real):
            raise ToolError("Refused: that file looks like a secrets file.")
        # The address Chrome opens is rebuilt from the path judged, never the one given.
        return pathlib.Path(real).as_uri()
    raise ToolError(
        f"Refused: chrome opens http(s), file and about:blank addresses, not {scheme}:."
    )


def not_open(action) -> Optional[str]:
    """Why an action that always asks cannot run at all: there is no page for the person's yes."""
    asks = str(action or "").strip().lower() in ALWAYS_ASK
    return NOT_OPEN if asks and not _alive(_state["port"]) else None


def _connect() -> "_Page":
    if not _alive(_state["port"]):
        raise ToolError(NOT_OPEN)
    tab = _current()
    _watch(tab)
    return _Page(tab["webSocketDebuggerUrl"])


_IMAGE_REF = re.compile(r"minni-image:", re.IGNORECASE)


def page_text(text: str) -> str:
    """Page text cannot pass for an attached image marker (attachments.IMAGE_MARKER)."""
    return _IMAGE_REF.sub("minni-image (quoted):", text)


def _fence(url: str, text: str) -> str:
    from minni_code.tools import web

    return (
        web.UNTRUSTED_HEADER.format(url=url) + web._defenced(page_text(text)) + web.UNTRUSTED_FOOTER
    )


def _where(page: "_Page") -> str:
    title = page.evaluate("document.title") or ""
    href = page.evaluate("location.href") or ""
    return f"{title} ({href})" if title else str(href)


MOVED_REFUSED = (
    "Refused: Chrome is now at {url}, which MinniCode does not open ({why}). Nothing from that "
    "page was returned or saved; Chrome was sent back to a blank page."
)


def _frame_urls(tree: dict) -> list:
    """Every frame's address in a Page.getFrameTree result, the top page first."""
    found = []
    frame = (tree or {}).get("frame") or {}
    if frame.get("url"):
        found.append(frame["url"] + (frame.get("urlFragment") or ""))
    for child in (tree or {}).get("childFrames") or []:
        found.extend(_frame_urls(child))
    return found


def _guard(page: "_Page") -> None:
    """The page as it is now, not as it was opened, passes check_url: a redirect, a link the
    page followed, a script's navigation or an iframe can reach a file:// address in a refused
    place. Every frame is judged, before and after each action;
    a failing page is left for about:blank and the action refused, with nothing returned from
    it (not its title either). The Minni AI start tab is the one exception."""
    urls = []
    for _ in range(4):
        try:
            urls = _frame_urls(page.call("Page.getFrameTree").get("frameTree") or {})
        except ToolError:
            urls = []
        # A frame still loading has no address yet (Chrome reports ":"): look again shortly;
        # one that never gets one is refused below like any other address.
        if all(":" in u[1:] or u.startswith("about:") for u in urls):
            break
        time.sleep(0.3)
    if not urls:
        urls = [page.evaluate("location.href") or ""]
    for url in urls:
        if url in ("about:blank", "about:srcdoc") or _is_start(url):
            continue
        try:
            check_url(url)
        except ToolError as e:
            try:
                page.call("Page.navigate", {"url": "about:blank"})
            except ToolError:
                pass
            why = str(e).removeprefix("Refused: ").rstrip(".")
            shown = url if len(url) <= 200 else url[:200] + "..."
            raise ToolError(MOVED_REFUSED.format(url=shown, why=why)) from None


# ---- the page's elements --------------------------------------------------------------------

# Interactive elements, their accessible names and whether they hold a secret. Shared by the
# page map and every action that takes a ref, a selector or visible text.
_JS_HELPERS = r"""
const SEL = 'a[href],button,input:not([type=hidden]),select,textarea,summary,'
  + '[role=button],[role=link],[role=checkbox],[role=radio],[role=tab],[role=menuitem],'
  + '[role=option],[role=switch],[role=textbox],[role=combobox],[contenteditable=""],'
  + '[contenteditable=true],[onclick],[tabindex]:not([tabindex="-1"])';
const vis = e => { const r = e.getBoundingClientRect();
  if (r.width <= 0 || r.height <= 0) return false;
  const s = getComputedStyle(e); return s.visibility !== 'hidden' && s.display !== 'none'; };
const nm = e => { const t = (e.tagName || '').toLowerCase();
  const ty = (e.type || '').toLowerCase();
  let n = e.getAttribute('aria-label') || '';
  if (!n && e.labels && e.labels.length) n = e.labels[0].innerText;
  if (!n && t !== 'input' && t !== 'textarea' && t !== 'select') n = e.innerText || '';
  if (!n && t === 'input' && ['button', 'submit', 'reset'].includes(ty)) n = e.value || '';
  if (!n) n = e.getAttribute('placeholder') || e.getAttribute('title')
    || e.getAttribute('alt') || e.getAttribute('name') || '';
  return n.replace(/\s+/g, ' ').trim(); };
const role = e => { const t = e.tagName.toLowerCase();
  return e.getAttribute('role') || (t === 'input' ? 'input[' + (e.type || 'text') + ']' : t); };
const secret = e => { const s = ((e.getAttribute('type') || '') + '|'
  + (e.getAttribute('autocomplete') || '') + '|' + (e.name || '') + '|' + (e.id || ''))
  .toLowerCase();
  return ['password', 'cc-', 'card', 'cvv', 'cvc', 'one-time', 'otp', 'ssn']
    .some(w => s.includes(w)); };
"""


def _element_js(key: str, by: str, value: str, then: str) -> str:
    """A script that finds the element (by ref from the last map, a CSS selector, or visible
    text) and runs `then` with it as `e`; null when there is none."""
    return (
        "(() => {"
        + _JS_HELPERS
        + f"const K = {json.dumps(key)}, by = {json.dumps(by)}, v = {json.dumps(value)};"
        + "let e = null;"
        + "if (by === 'ref') e = (window[K] && window[K].get(v)) || null;"
        + "else if (by === 'selector') e = document.querySelector(v);"
        + "else { const f = v.toLowerCase();"
        + "  for (const c of document.querySelectorAll(SEL)) {"
        + "    if (vis(c) && nm(c).toLowerCase().includes(f)) { e = c; break; } } }"
        + "if (!e || !e.isConnected) return null;"
        + then
        + "})()"
    )


_BOX = (
    "e.scrollIntoView({block: 'center', inline: 'center'});"
    "const r = e.getBoundingClientRect();"
    "return {x: r.left + r.width / 2, y: r.top + r.height / 2, label: nm(e), role: role(e),"
    " secret: secret(e), tag: e.tagName.toLowerCase()};"
)


def _target(ref=None, selector=None, text=None):
    if ref:
        return "ref", str(ref).strip()
    if selector:
        return "selector", str(selector)
    if text:
        return "text", str(text)
    return None


def _find(page: "_Page", how, action: str) -> dict:
    if how is None:
        raise ToolError(
            f"chrome {action} needs ref (from action map), selector, or text to find the element."
        )
    found = page.evaluate(_element_js(_state["key"] or "__minni", how[0], how[1], _BOX))
    if not found:
        hint = " Run action map again: the page has changed." if how[0] == "ref" else ""
        raise ToolError(f"No element matches {how[0]} {how[1]!r} on {_where(page)}.{hint}")
    return found


def _describe(found: dict) -> str:
    label = str(found.get("label") or "")[:60]
    return f"{found.get('role')} \"{label}\"" if label else str(found.get("role"))


def map_page(page: "_Page", text: str = "") -> str:
    """The page as a list of what can be used: a ref per element, its role, its visible name
    and its centre on screen. Values in fields are never listed."""
    script = (
        "(() => {"
        + _JS_HELPERS
        + f"const K = {json.dumps(_state['key'] or '__minni')}, f = {json.dumps(str(text or ''))}"
        + ".toLowerCase(); const m = new Map(); window[K] = m; const out = []; let i = 0;"
        + "for (const e of document.querySelectorAll(SEL)) {"
        + "  if (!vis(e)) continue; const label = nm(e);"
        + "  if (f && !label.toLowerCase().includes(f)) continue;"
        + "  i += 1; const ref = 'r' + i; m.set(ref, e); const r = e.getBoundingClientRect();"
        + "  out.push({ref, role: role(e), label: label.slice(0, 80),"
        + "    x: Math.round(r.left + r.width / 2), y: Math.round(r.top + r.height / 2),"
        + "    on: r.bottom > 0 && r.top < innerHeight && r.right > 0 && r.left < innerWidth,"
        + "    secret: secret(e)});"
        + f"  if (out.length >= {MAX_MAP}) break; }}"
        + "return {title: document.title, url: location.href, sy: Math.round(scrollY),"
        + " h: document.documentElement.scrollHeight, vw: innerWidth, vh: innerHeight,"
        + " items: out}; })()"
    )
    data = page.evaluate(script) or {}
    lines = [
        f"Title: {data.get('title', '')}",
        f"Window {data.get('vw')}x{data.get('vh')}, scrolled to {data.get('sy')} of "
        f"{data.get('h')}. Click by ref, or by x and y.",
    ]
    secret = False
    for item in data.get("items") or []:
        line = f"{item.get('ref')} {item.get('role')}"
        if item.get("label"):
            line += f' "{item["label"]}"'
        line += f" at {item.get('x')},{item.get('y')}"
        if not item.get("on"):
            line += " (off screen)"
        if item.get("secret"):
            line += " (sign-in field: the person types here, never MinniCode)"
            secret = True
        lines.append(line)
    if not data.get("items"):
        lines.append("(nothing to click or type into" + (" matches that text)" if text else ")"))
    body = _fence(str(data.get("url") or ""), "\n".join(lines))
    return body + ("\n" + SIGN_IN_NOTE if secret else "")


# ---- mouse and keys -------------------------------------------------------------------------

_MODIFIERS = {"alt": 1, "ctrl": 2, "control": 2, "meta": 4, "cmd": 4, "command": 4, "shift": 8}
_NAMED_KEYS = {
    "enter": ("Enter", "Enter", 13, "\r"),
    "return": ("Enter", "Enter", 13, "\r"),
    "tab": ("Tab", "Tab", 9, ""),
    "escape": ("Escape", "Escape", 27, ""),
    "esc": ("Escape", "Escape", 27, ""),
    "backspace": ("Backspace", "Backspace", 8, ""),
    "delete": ("Delete", "Delete", 46, ""),
    "space": (" ", "Space", 32, " "),
    "up": ("ArrowUp", "ArrowUp", 38, ""),
    "arrowup": ("ArrowUp", "ArrowUp", 38, ""),
    "down": ("ArrowDown", "ArrowDown", 40, ""),
    "arrowdown": ("ArrowDown", "ArrowDown", 40, ""),
    "left": ("ArrowLeft", "ArrowLeft", 37, ""),
    "arrowleft": ("ArrowLeft", "ArrowLeft", 37, ""),
    "right": ("ArrowRight", "ArrowRight", 39, ""),
    "arrowright": ("ArrowRight", "ArrowRight", 39, ""),
    "home": ("Home", "Home", 36, ""),
    "end": ("End", "End", 35, ""),
    "pageup": ("PageUp", "PageUp", 33, ""),
    "pagedown": ("PageDown", "PageDown", 34, ""),
}


def _wait_held(seconds: float) -> None:
    """A key stays down for this long, as a game needs it; Esc lets go."""
    from minni_code.core import interrupt

    until = time.monotonic() + seconds
    while time.monotonic() < until:
        interrupt.check()
        time.sleep(min(0.05, max(0.0, until - time.monotonic())))


def key_events(combo: str) -> list:
    """The DevTools key events for one press: "Enter", "ctrl+a", "shift+Tab", "x"."""
    parts = [p.strip() for p in str(combo or "").split("+")]
    if not parts or not parts[-1]:
        if str(combo or "").endswith("+"):
            parts = parts[:-2] + ["+"]
        else:
            raise ToolError("chrome key needs text naming the key: Enter, Tab, ctrl+a, ...")
    *mods, name = parts
    flags = 0
    for mod in mods:
        bit = _MODIFIERS.get(mod.lower())
        if bit is None:
            raise ToolError(f"Unknown key modifier {mod!r}: use ctrl, shift, alt or meta.")
        flags |= bit
    named = _NAMED_KEYS.get(name.lower())
    if named:
        key, code, vk, text = named
    elif len(name) == 1:
        char = name.upper() if flags & 8 and name.isalpha() else name
        key = char
        code = f"Key{name.upper()}" if name.isalpha() else f"Digit{name}" if name.isdigit() else ""
        vk = ord(name.upper()) if name.isalnum() else 0
        text = char
    elif len(name) in (2, 3) and name[0] in "fF" and name[1:].isdigit():
        key = code = name.upper()
        vk, text = 111 + int(name[1:]), ""
    else:
        raise ToolError(f"Unknown key {name!r}.")
    if flags & (1 | 2 | 4):
        text = ""  # a shortcut types nothing
    down = {
        "type": "keyDown" if text else "rawKeyDown",
        "key": key,
        "code": code,
        "windowsVirtualKeyCode": vk,
        "nativeVirtualKeyCode": vk,
        "modifiers": flags,
    }
    if text:
        down["text"] = text
        down["unmodifiedText"] = text
    up = {k: v for k, v in down.items() if k not in ("text", "unmodifiedText")}
    up["type"] = "keyUp"
    return [down, up]


def _click_at(page: "_Page", x: float, y: float) -> None:
    for kind in ("mouseMoved", "mousePressed", "mouseReleased"):
        event = {"type": kind, "x": x, "y": y}
        if kind != "mouseMoved":
            event.update(button="left", clickCount=1)
        page.call("Input.dispatchMouseEvent", event)


def _numbers(x, y) -> Optional[tuple]:
    if x is None or y is None:
        return None
    try:
        return float(x), float(y)
    except (TypeError, ValueError):
        raise ToolError("chrome x and y are numbers: a position from action map.") from None


# ---- the actions on a tab -------------------------------------------------------------------


def _after_move(page: "_Page", before: set) -> str:
    """After something that may load a page or open a tab: wait, judge, and say where."""
    import httpx

    page.wait_loaded(5)
    _guard(page)
    try:
        opened = [p for p in _pages() if p["id"] not in before]
    except (httpx.HTTPError, ValueError):
        opened = []
    if opened:
        _state["tab"] = opened[0]["id"]
        _watch(opened[0])
        other = _Page(opened[0]["webSocketDebuggerUrl"])
        try:
            other.wait_loaded(5)
            _guard(other)
            tab = _short(opened[0]["id"])
            return f"It opened a new tab, {tab}, now the one in use: {_where(other)}."
        finally:
            other.close()
    return f"The page is {_where(page)}."


def _tab_ids() -> set:
    import httpx

    try:
        return {p["id"] for p in _pages()}
    except (httpx.HTTPError, ValueError):
        return set()


def run_action(page: "_Page", root: str, action: str, **a) -> str:
    """One action on the current tab, already judged by _guard."""
    if action == "read":
        cap = max(1, min(int(a.get("max_chars") or MAX_CHARS), MAX_CHARS))
        body = page.evaluate("document.body ? document.body.innerText : ''") or ""
        href = page.evaluate("location.href") or ""
        title = page.evaluate("document.title") or ""
        _guard(page)  # and after: what was read is returned only if the page stayed allowed
        return _fence(href, f"Title: {title}\n\n{body[:cap]}")
    if action == "map":
        result = map_page(page, a.get("text") or "")
        _guard(page)
        return result
    how = _target(a.get("ref"), a.get("selector"), None if action == "type" else a.get("text"))
    if action in ("click", "hover"):
        at = _numbers(a.get("x"), a.get("y"))
        if at:
            what = f"the point {int(at[0])},{int(at[1])}"
        else:
            found = _find(page, how, action)
            at, what = (found["x"], found["y"]), _describe(found)
        if action == "hover":
            page.call("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": at[0], "y": at[1]})
            _guard(page)
            return f"Moved the mouse over {what}."
        before = _tab_ids()
        _click_at(page, *at)
        return f"Clicked {what}. " + _after_move(page, before)
    if action == "type":
        from minni_code.mcp.secrets import looks_like_credential

        value = str(a.get("text") or "")
        if looks_like_credential(value):
            raise ToolError(CREDENTIAL_REFUSED)
        if how is not None:
            found = _find(page, how, action)
            if found.get("secret"):
                raise ToolError(CREDENTIAL_REFUSED)
            page.evaluate(_element_js(_state["key"] or "__minni", how[0], how[1], "e.focus();"))
            where = _describe(found)
        else:
            focused = page.evaluate(
                "(() => {" + _JS_HELPERS + "const e = document.activeElement;"
                " return e && e !== document.body ? {secret: secret(e), label: nm(e),"
                " role: role(e)} : null; })()"
            )
            if not focused:
                raise ToolError(
                    "Nothing has the focus: give ref, selector, or click a field first."
                )
            if focused.get("secret"):
                raise ToolError(CREDENTIAL_REFUSED)
            where = _describe(focused)
        page.call("Input.insertText", {"text": value})
        return f"Typed {len(value)} characters into {where}."
    if action == "key":
        combo = str(a.get("text") or "")
        times = max(1, min(int(a.get("amount") or 1), 50))
        before = _tab_ids()
        hold = max(0.0, min(float(a.get("seconds") or 0), MAX_HOLD_S))
        for _ in range(times):
            down, up = key_events(combo)
            page.call("Input.dispatchKeyEvent", down)
            try:
                _wait_held(hold)
            finally:
                page.call("Input.dispatchKeyEvent", up)
        return (
            (f"Held {combo} for {hold:g}s" if hold else f"Pressed {combo}")
            + (f" {times} times" if times > 1 else "")
            + ". "
            + _after_move(page, before)
        )
    if action == "select":
        choice = str(a.get("text") or "")
        if how is None or not choice:
            raise ToolError(
                "chrome select needs ref or selector for the list, and text: the option."
            )
        picked = page.evaluate(
            _element_js(
                _state["key"] or "__minni",
                how[0],
                how[1],
                f"if (e.tagName !== 'SELECT') return 'not a list';"
                f"const want = {json.dumps(choice)};"
                "const o = [...e.options].find(o => o.value === want || o.text.trim() === want);"
                "if (!o) return null; e.value = o.value;"
                "e.dispatchEvent(new Event('input', {bubbles: true}));"
                "e.dispatchEvent(new Event('change', {bubbles: true})); return o.text.trim();",
            )
        )
        if picked == "not a list":
            raise ToolError("That element is not a drop-down list (select).")
        if picked is None:
            raise ToolError(f"No such element or no option {choice!r} in it.")
        _guard(page)
        return f"Selected {picked!r}."
    if action == "scroll":
        if how is not None:
            found = _find(page, how, action)
            _guard(page)
            return f"Scrolled {_describe(found)} into view."
        direction = str(a.get("direction") or "down").lower()
        amount = max(1, min(int(a.get("amount") or 600), 20000))
        dx, dy = {"up": (0, -amount), "down": (0, amount), "left": (-amount, 0)}.get(
            direction, (amount, 0) if direction == "right" else (0, amount)
        )
        size = page.evaluate("[innerWidth, innerHeight]") or [800, 600]
        at = _numbers(a.get("x"), a.get("y")) or (size[0] / 2, size[1] / 2)
        page.call(
            "Input.dispatchMouseEvent",
            {"type": "mouseWheel", "x": at[0], "y": at[1], "deltaX": dx, "deltaY": dy},
        )
        time.sleep(0.3)
        _guard(page)
        where = page.evaluate("[Math.round(scrollY), document.documentElement.scrollHeight]")
        return f"Scrolled {direction}; now at {where[0]} of {where[1]}." if where else "Scrolled."
    if action == "wait":
        seconds = max(0.0, min(float(a.get("seconds") or 10), MAX_WAIT_S))
        wanted = str(a.get("text") or "")
        if a.get("selector") and not wanted:
            script = f"!!document.querySelector({json.dumps(str(a['selector']))})"
            deadline = time.monotonic() + seconds
            while not (seen := page.evaluate(script)) and time.monotonic() < deadline:
                time.sleep(0.25)
            _guard(page)
            found = (
                f"{a['selector']} is on the page."
                if seen
                else f"No {a['selector']} after {seconds:g}s."
            )
            return f"{found} The page is {_where(page)}."
        if not wanted:
            time.sleep(seconds)
            _guard(page)
            return f"Waited {seconds:g}s. The page is {_where(page)}."
        deadline = time.monotonic() + seconds
        script = (
            "(document.body ? document.body.innerText : '').includes(" + json.dumps(wanted) + ")"
        )
        while True:
            seen = page.evaluate(script)
            if seen or time.monotonic() >= deadline:
                break
            time.sleep(0.25)
        _guard(page)
        return ("The text appeared." if seen else f"Still not there after {seconds:g}s.") + (
            f" The page is {_where(page)}."
        )
    if action in ("back", "forward"):
        history = page.call("Page.getNavigationHistory")
        index = int(history.get("currentIndex", 0)) + (-1 if action == "back" else 1)
        entries = history.get("entries") or []
        if not 0 <= index < len(entries):
            raise ToolError(f"There is no page to go {action} to.")
        page.call("Page.navigateToHistoryEntry", {"entryId": entries[index]["id"]})
        page.wait_loaded()
        _guard(page)
        return f"Went {action}: {_where(page)}."
    if action == "reload":
        # Past the cache: a reload is how the model sees its own edit (a cached game.js can make
        # the model chase a change the page never loaded).
        page.call("Page.reload", {"ignoreCache": True})
        page.wait_loaded()
        _guard(page)
        return f"Reloaded {_where(page)}."
    if action == "screenshot":
        from minni_code.core import atomic
        from minni_code.tools import fs

        if not a.get("path"):
            raise ToolError("chrome screenshot needs a path for the .png, in the project.")
        full = fs._resolve_write(root, a["path"])
        there = fs.digest(root, a["path"])
        _guard(page)  # again just before the picture: a timer may have moved it meanwhile
        shot = page.call("Page.captureScreenshot", {"format": "png"})
        _still_as_it_was(root, a["path"], there)
        atomic.write_bytes(full, base64.b64decode(shot.get("data") or ""))
        return f"Saved a screenshot of {_where(page)} to {a['path']}. {SCREENSHOT_NOTE}"
    if action == "javascript":
        return _run_script(page, str(a.get("script") or ""))
    if action == "download":
        return _download(page, root, a.get("url"), a.get("path"))
    if action == "upload":
        return _upload(page, root, how, a.get("path"))
    raise ToolError(f"chrome cannot {action} here.")


# A screenshot is for the person: read back as text, the .png is 50,000 characters of noise
# carried by every later call.
SCREENSHOT_NOTE = (
    "To see the picture yourself call look with this path; read_file cannot read a picture. "
    "chrome read, map, console and javascript check the page as text."
)

# Set by safety when auto mode let a script run unasked because the page was local: the root to
# judge the page by. Taken (and cleared) by the next script, which runs only on a local page.
_expect_local: dict = {"root": None}
NOT_LOCAL_NOW = (
    "Not run: the page is no longer on this computer ({where}), and JavaScript in any other "
    "page asks first. Call chrome javascript again to be asked."
)


def expect_local(root: str) -> None:
    _expect_local["root"] = root


def _still_local(page: "_Page") -> None:
    """The script auto mode let through unasked runs only where it was allowed: a local page."""
    root, _expect_local["root"] = _expect_local["root"], None
    if not root:
        return
    from minni_code.safety import browser_url_check

    href = str(page.evaluate("location.href") or "")
    if browser_url_check(root, href)[0] != "free":
        raise ToolError(NOT_LOCAL_NOW.format(where=href[:120] or "unknown"))


def _run_script(page: "_Page", script: str) -> str:
    from minni_code.mcp.secrets import looks_like_credential

    _still_local(page)
    if not script.strip():
        raise ToolError("chrome javascript needs script: the code to run in the page.")
    if len(script) > MAX_SCRIPT:
        raise ToolError(f"The script is over {MAX_SCRIPT} characters.")
    if looks_like_credential(script):
        raise ToolError(CREDENTIAL_REFUSED)
    value = page.evaluate(script)
    _guard(page)  # the script may have moved the page
    href = page.evaluate("location.href") or ""
    from minni_code.safety import redact

    shown = "(no value)" if value is None else json.dumps(value, ensure_ascii=False, default=str)
    return _fence(href, "Script result: " + redact.head(shown, MAX_CHARS))


def _inside(root: str, full: str) -> bool:
    try:
        rel = os.path.relpath(os.path.realpath(full), os.path.realpath(root))
    except ValueError:
        return False
    return not rel.startswith("..") and not os.path.isabs(rel)


def _still_as_it_was(root: str, path: str, there: Optional[str]) -> None:
    """Just before a file is written: a download can take a minute, and the person may have saved
    the file meanwhile."""
    from minni_code.tools import fs

    if fs.digest(root, path) != there:
        raise ToolError(
            f"{path} changed while Chrome worked, so it was not written over. Save under a name "
            "that is not in use."
        )


def _download(page: "_Page", root: str, url, path) -> str:
    from minni_code.core import atomic
    from minni_code.tools import fs

    if not url or not path:
        raise ToolError("chrome download needs url (the file's address) and path (in the project).")
    target = check_url(url)
    if not target.startswith(("http://", "https://", "file:")):
        raise ToolError("chrome download takes an http(s) or file address.")
    full = fs._resolve_write(root, path)
    if not _inside(root, full):
        raise ToolError("A download goes inside the project only.")
    there = fs.digest(root, path)
    frame = (page.call("Page.getFrameTree").get("frameTree") or {}).get("frame") or {}
    loaded = (
        page.call(
            "Network.loadNetworkResource",
            {
                "frameId": frame.get("id"),
                "url": target,
                "options": {"disableCache": False, "includeCredentials": True},
            },
        ).get("resource")
        or {}
    )
    if not loaded.get("success") or not loaded.get("stream"):
        status = loaded.get("httpStatusCode")
        raise ToolError(
            "Chrome could not download it" + (f" (HTTP {int(status)})." if status else ".")
        )
    data = b""
    try:
        while True:
            chunk = page.call("IO.read", {"handle": loaded["stream"], "size": 1 << 20})
            piece = chunk.get("data") or ""
            data += base64.b64decode(piece) if chunk.get("base64Encoded") else piece.encode()
            if len(data) > MAX_DOWNLOAD:
                raise ToolError(f"The file is over {MAX_DOWNLOAD // (1 << 20)} MB; not saved.")
            if chunk.get("eof"):
                break
    finally:
        try:
            page.call("IO.close", {"handle": loaded["stream"]})
        except ToolError:
            pass
    _still_as_it_was(root, path, there)
    atomic.write_bytes(full, data)
    _guard(page)
    return f"Downloaded {len(data):,} bytes to {path}."


def _upload(page: "_Page", root: str, how, path) -> str:
    from minni_code.tools import fs

    if how is None or how[0] == "text" or not path:
        raise ToolError("chrome upload needs ref or selector (the file field) and path (the file).")
    full = os.path.realpath(fs._resolve(root, str(path)))
    why = fs.refused_location(full)
    if why:
        raise ToolError(f"Refused: that file is inside {why}.")
    if fs.is_secret_path(full):
        raise ToolError("Refused: that file looks like a secrets file; it is never uploaded.")
    if not os.path.isfile(full):
        raise ToolError(f"No file at {path}.")
    handle = page.evaluate(
        _element_js(
            _state["key"] or "__minni",
            how[0],
            how[1],
            "return (e.tagName === 'INPUT' && (e.type || '').toLowerCase() === 'file') ? e : 0;",
        ),
        by_value=False,
    )
    if not handle.get("objectId"):
        raise ToolError("That element is not a file field (input type=file).")
    page.call("DOM.setFileInputFiles", {"files": [full], "objectId": handle["objectId"]})
    _guard(page)
    return (
        f"Attached {path} to the file field on {_where(page)}. Nothing is sent until the "
        "page's own button is clicked."
    )


# ---- tabs -----------------------------------------------------------------------------------


def _tab_line(p: dict) -> str:
    url = str(p.get("url") or "")
    mark = " (in use)" if p["id"] == _state["tab"] else ""
    if _is_start(url):
        return f"{_short(p['id'])} Minni AI start tab{mark}"
    try:
        if url not in ("about:blank",):
            check_url(url)
    except ToolError:
        return f"{_short(p['id'])} (a page MinniCode does not open){mark}"
    return f"{_short(p['id'])} {p.get('title') or ''} ({url}){mark}"


def _tab_by(short: str) -> dict:
    wanted = str(short or "").strip().lower()
    if not wanted:
        raise ToolError("Name the tab: its id from action tabs.")
    for p in _pages():
        if p["id"].lower().startswith(wanted):
            return p
    raise ToolError(f"No tab {wanted}: action tabs lists them.")


def tabs_action(action: str, tab=None, url=None) -> str:
    if action == "tabs":
        lines = [_tab_line(p) for p in _pages()]
        return _fence("chrome tabs", "\n".join(lines) or "(no tabs)")
    if action == "tab_new":
        target = check_url(url or "about:blank")
        made = _new_tab(target)
        page = _Page(made["webSocketDebuggerUrl"])
        try:
            page.wait_loaded()
            _guard(page)
            return f"Opened tab {_short(made['id'])}, now the one in use: {_where(page)}."
        finally:
            page.close()
    if action == "tab_switch":
        found = _tab_by(tab)
        _state["tab"] = found["id"]
        _http("GET", f"/json/activate/{found['id']}")
        page = _Page(found["webSocketDebuggerUrl"])
        try:
            _guard(page)
            return f"Tab {_short(found['id'])} is in use: {_where(page)}."
        finally:
            page.close()
    # tab_close
    found = _tab_by(tab) if tab else _current()
    if _is_start(found.get("url")):
        raise ToolError("The Minni AI start tab stays; action close closes the whole window.")
    _http("GET", f"/json/close/{found['id']}")
    if _state["tab"] == found["id"]:
        _state["tab"] = None
    return f"Closed tab {_short(found['id'])}."


# ---- the tool -------------------------------------------------------------------------------


def chrome(
    root: str,
    action: str,
    url: str = None,
    ref: str = None,
    selector: str = None,
    text: str = None,
    x=None,
    y=None,
    direction: str = None,
    amount: int = None,
    seconds: float = None,
    tab: str = None,
    path: str = None,
    script: str = None,
    max_chars: int = MAX_CHARS,
) -> str:
    from minni_code import extensions

    if refused := extensions.current().own_browser():
        raise ToolError(refused)
    action = str(action or "").strip().lower()
    if action not in ACTIONS:
        raise ToolError(f"chrome action must be one of {', '.join(ACTIONS)}; got {action!r}.")
    if action == "close":
        return close()
    if action == "open":
        target = check_url(url)
        if not _alive(_state["port"]):
            _start()
            made = _new_tab(target)
        else:
            current = _current()
            made = None
            if _is_start(current.get("url")):
                made = _new_tab(target)
        page = _Page((made or _current())["webSocketDebuggerUrl"])
        try:
            if made is None:
                page.call("Page.navigate", {"url": target})
            page.wait_loaded()
            _guard(page)  # a redirect may have moved it
            return f"Chrome (the Minni AI window) shows {_where(page)}."
        finally:
            page.close()
    if not _alive(_state["port"]):
        raise ToolError(NOT_OPEN)
    if action in ("tabs", "tab_new", "tab_switch", "tab_close"):
        return tabs_action(action, tab, url)
    if action == "dialog":
        return dialog_action(text)
    in_use = _current()
    _watch(in_use)
    if action in ("console", "network"):
        return log_action(action, text)
    dialog = _open_dialog(in_use["id"])
    if dialog:
        raise ToolError(dialog)
    page = _connect()
    try:
        _guard(page)  # wherever the page has gone since it was opened
        return run_action(
            page,
            root,
            action,
            url=url,
            ref=ref,
            selector=selector,
            text=text,
            x=x,
            y=y,
            direction=direction,
            amount=amount,
            seconds=seconds,
            path=path,
            script=script,
            max_chars=max_chars,
        )
    finally:
        page.close()


def close() -> str:
    import httpx

    port = _state["port"]
    if not _alive(port):
        _state["port"] = None
        return "Chrome is not open."
    try:
        info = httpx.get(f"http://127.0.0.1:{port}/json/version", timeout=3).json()
        sock = _Socket(info["webSocketDebuggerUrl"])
        try:
            sock.send(json.dumps({"id": 1, "method": "Browser.close"}))
        finally:
            sock.close()
    except (httpx.HTTPError, KeyError, OSError, ToolError):
        pass
    _state.update(port=None, proc=None, tab=None)
    _watchers.clear()
    return "Closed Chrome."


def preview_chrome(
    root: str,
    action: str = "",
    url: str = None,
    ref: str = None,
    selector: str = None,
    text: str = None,
    path: str = None,
    script: str = None,
    **_kw,
) -> str:
    action = str(action or "").lower()
    if action == "open":
        return f"chrome: open {url} (the Minni AI window, MinniCode's own Chrome profile)"
    target = ref or selector or (text if action not in ("type", "key", "select", "wait") else None)
    if action == "javascript":
        shown = str(script or "")
        shown = shown if len(shown) <= 2000 else shown[:2000] + "\n... (cut here, longer in full)"
        return f"chrome: run this JavaScript in the page ({_page_now()}):\n{shown}"
    if action == "upload":
        return f"chrome: upload {path} into {target} on {_page_now()}: the site receives this file"
    if action == "download":
        return f"chrome: download {url} to {path}"
    if action == "type":
        return (
            f"chrome: type {len(str(text or ''))} characters into {target or 'the focused field'}"
        )
    detail = target or text or url or ""
    return f"chrome: {action} {detail}".rstrip()


def _page_now() -> str:
    """The address of the tab in use, for an approval; "the page" when it cannot be read."""
    import httpx

    try:
        if _alive(_state["port"]):
            return str(_current().get("url") or "the page")
    except (httpx.HTTPError, ValueError, ToolError, KeyError):
        pass
    return "the page"
