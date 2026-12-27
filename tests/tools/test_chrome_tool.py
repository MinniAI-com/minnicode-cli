"""The terminal's chrome tool (tools/chrome.py): MinniCode's own profile, terminal and VS Code
only, never a child agent's, page text fenced, no credentials typed. No test starts a browser."""

import io
import json
import os
import socket
import threading

import pytest
from rich.console import Console

from minni_code import extensions, safety
from minni_code.core import config as config_module
from minni_code.safety import child_rules as rules
from minni_code.tools import chrome
from minni_code.tools.fs import ToolError
from tests.cases import each_case


def test_chrome_uses_minnicodes_own_profile_never_the_users():
    assert chrome.profile_dir() == str(config_module.user_home_dir() / "chrome")


def test_an_app_never_offers_or_runs_chrome(monkeypatch, tmp_path):
    from minni_code.engine import agent

    class App(extensions.Extension):
        def own_browser(self):
            return "This app has its own browser: use its tools instead of chrome."

        def hidden_tools(self):
            return frozenset({"chrome"})

    extensions.plug_in(App())
    cfg = config_module.load_config(str(tmp_path))
    names = str(agent.session_tool_schemas(cfg))
    assert "'name': 'chrome'" not in names
    with pytest.raises(ToolError) as e:
        chrome.chrome(str(tmp_path), "open", url="https://example.com")
    assert "its own browser" in str(e.value)


def test_the_terminal_catalogues_chrome(tmp_path):
    from minni_code.engine import agent

    cfg = config_module.load_config(str(tmp_path))
    assert "chrome(action" in str(agent.session_tool_schemas(cfg))


def test_a_child_agent_never_gets_chrome():
    assert "chrome" in rules.REFUSED_TOOLS


def test_a_page_read_counts_as_reading_outside():
    assert "chrome" in safety.OUTSIDE_TOOLS


def _case_test_only_web_file_and_blank_addresses_open(url):
    with pytest.raises(ToolError):
        chrome.check_url(url)


def test_only_web_file_and_blank_addresses_open():
    each_case(
        _case_test_only_web_file_and_blank_addresses_open,
        "url",
        ["javascript:alert(1)", "data:text/html,x", "chrome://settings"],
    )


def test_a_project_file_opens_as_a_file_address(tmp_path):
    page = tmp_path / "index.html"
    page.write_text("<h1>x</h1>")
    assert chrome.check_url(str(page)).startswith("file:///")
    assert chrome.check_url("https://example.com") == "https://example.com"


def test_a_credential_folder_never_opens(tmp_path):
    path = os.path.join(os.path.expanduser("~"), ".ssh", "id_rsa")
    with pytest.raises(ToolError):
        chrome.check_url("file:///" + path.replace("\\", "/").lstrip("/"))


def _case_test_a_network_file_address_never_opens(url):
    with pytest.raises(ToolError):
        chrome.check_url(url)


def test_a_network_file_address_never_opens():
    each_case(
        _case_test_a_network_file_address_never_opens,
        "url",
        ["file://server/share/page.html", "file:////server/share/page.html"],
    )


def test_a_file_address_is_rebuilt_from_the_path_judged(tmp_path):
    page = tmp_path / "a.html"
    page.write_text("x")
    given = page.as_uri().replace("a.html", "sub/../a.html")
    assert chrome.check_url(given) == page.resolve().as_uri()


def test_an_unknown_action_is_refused(tmp_path):
    with pytest.raises(ToolError):
        chrome.chrome(str(tmp_path), "download", url="https://example.com")


def test_reading_before_open_says_to_open_first(tmp_path, monkeypatch):
    monkeypatch.setitem(chrome._state, "port", None)
    with pytest.raises(ToolError) as e:
        chrome.chrome(str(tmp_path), "read")
    assert "action open" in str(e.value)


def test_no_browser_installed_says_so(tmp_path, monkeypatch):
    monkeypatch.setitem(chrome._state, "port", None)
    monkeypatch.setattr(chrome, "find_browser", lambda: None)
    with pytest.raises(ToolError) as e:
        chrome.chrome(str(tmp_path), "open", url="https://example.com")
    assert e.value.args[0] == chrome.NOT_FOUND


def test_the_devtools_socket_is_local_only():
    with pytest.raises(ToolError):
        chrome._Socket("ws://example.com:9222/devtools/page/x")


def test_the_websocket_client_round_trips_a_frame():
    """A tiny server: the handshake, then echo one masked text frame back unmasked."""
    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    server.listen(1)
    port = server.getsockname()[1]

    def serve():
        conn, _ = server.accept()
        data = b""
        while b"\r\n\r\n" not in data:
            data += conn.recv(4096)
        conn.sendall(b"HTTP/1.1 101 Switching Protocols\r\n\r\n")
        head = conn.recv(2)
        n = head[1] & 0x7F
        mask = conn.recv(4)
        payload = bytes(b ^ mask[i % 4] for i, b in enumerate(conn.recv(n)))
        conn.sendall(bytes([0x81, len(payload)]) + payload)
        conn.close()

    thread = threading.Thread(target=serve, daemon=True)
    thread.start()
    sock = chrome._Socket(f"ws://127.0.0.1:{port}/devtools/page/1")
    sock.send('{"id": 1}')
    assert sock.receive() == '{"id": 1}'
    sock.close()
    server.close()


def test_the_preview_names_the_action_and_the_profile():
    assert "own Chrome profile" in chrome.preview_chrome("r", action="open", url="https://x.io")


# --- the page as it is now ---------------------------------------------------------------------


class _FakePage:
    """A page whose frames are given; records where it was sent."""

    def __init__(self, urls):
        self.urls = list(urls)
        self.sent = []

    def call(self, method, params=None):
        if method == "Page.getFrameTree":
            tree = {"frame": {"url": self.urls[0]}, "childFrames": []}
            tree["childFrames"] = [{"frame": {"url": u}} for u in self.urls[1:]]
            return {"frameTree": tree}
        if method == "Page.navigate":
            self.sent.append(params["url"])
        return {}

    def evaluate(self, expression):
        return self.urls[0]


def _blocked_file(tmp_path):
    from minni_code.core import config

    home = config.user_home_dir()
    home.mkdir(parents=True, exist_ok=True)
    secret = home / "settings.html"
    secret.write_text("<p>MinniCode's own settings</p>")
    return secret.resolve().as_uri()


def test_a_page_that_moved_to_a_blocked_file_is_refused_and_sent_back(tmp_path):
    page = _FakePage([_blocked_file(tmp_path)])
    with pytest.raises(ToolError) as e:
        chrome._guard(page)
    assert "Nothing from that page was returned" in str(e.value)
    assert page.sent == ["about:blank"]


def test_a_blocked_file_in_an_iframe_is_refused_too(tmp_path):
    project = tmp_path / "index.html"
    project.write_text("<iframe></iframe>")
    page = _FakePage([project.resolve().as_uri(), _blocked_file(tmp_path)])
    with pytest.raises(ToolError):
        chrome._guard(page)
    assert page.sent == ["about:blank"]


def _case_test_a_page_that_moved_off_the_web_is_refused(url):
    page = _FakePage([url])
    with pytest.raises(ToolError):
        chrome._guard(page)


def test_a_page_that_moved_off_the_web_is_refused():
    each_case(
        _case_test_a_page_that_moved_off_the_web_is_refused,
        "url",
        ["data:text/html,<p>x</p>", "chrome://settings", "file://server/share/x.html"],
    )


def test_an_allowed_page_passes_untouched(tmp_path):
    project = tmp_path / "index.html"
    project.write_text("x")
    page = _FakePage(["https://example.com/a", project.resolve().as_uri(), "about:blank"])
    chrome._guard(page)
    assert page.sent == []


class _MovedPage(_FakePage):
    """A page that is at a blocked file once the action ran; `found` is what its scripts give."""

    def __init__(self, url, found):
        super().__init__([url])
        self.found = found
        self.calls = []

    def evaluate(self, expression, by_value=True):
        return self.found

    def call(self, method, params=None):
        self.calls.append(method)
        if method == "Page.getNavigationHistory":
            return {"currentIndex": 1, "entries": [{"id": 1}, {"id": 2}, {"id": 3}]}
        if method == "Network.loadNetworkResource":
            return {"resource": {"success": True, "stream": "s"}}
        if method == "IO.read":
            return {"data": "x", "eof": True}
        return super().call(method, params)

    def wait_loaded(self, seconds=15):
        pass

    def close(self):
        pass


BOX = {"x": 1, "y": 2, "role": "button", "label": "Go"}
# (action, its arguments, what the page's scripts give): every action run_action judges after.
GUARDED = [
    ("read", {}, "SECRET"),
    ("map", {}, {}),
    ("click", {"ref": "r1"}, BOX),
    ("hover", {"ref": "r1"}, BOX),
    ("key", {"text": "Enter"}, ""),
    ("select", {"ref": "r1", "text": "One"}, "One"),
    ("scroll", {"ref": "r1"}, BOX),
    ("scroll", {"direction": "down"}, [800, 600]),
    ("wait", {"selector": "#a"}, True),
    ("wait", {"seconds": 0.01}, ""),
    ("wait", {"text": "Done"}, True),
    ("back", {}, ""),
    ("forward", {}, ""),
    ("reload", {}, ""),
    ("screenshot", {"path": "s.png"}, ""),
    ("javascript", {"script": "1"}, 1),
    ("download", {"url": "https://example.com/a", "path": "a.txt"}, ""),
    ("upload", {"ref": "r1", "path": "mine.txt"}, {"objectId": "o"}),
]


def _case_an_action_that_ends_on_a_blocked_page(action, args, found, tmp_path, monkeypatch):
    monkeypatch.setattr(chrome, "_pages", lambda: [])
    (tmp_path / "mine.txt").write_text("x")
    page = _MovedPage(_blocked_file(tmp_path), found)
    with pytest.raises(ToolError, match="Nothing from that page was returned"):
        chrome.run_action(page, str(tmp_path), action, **args)
    assert page.sent == ["about:blank"]
    assert "Page.captureScreenshot" not in page.calls


def test_every_page_action_is_guarded(tmp_path, monkeypatch):
    each_case(
        _case_an_action_that_ends_on_a_blocked_page,
        "action, args, found",
        GUARDED,
        tmp_path=tmp_path,
        monkeypatch=monkeypatch,
    )
    # A new action needs a row in one of the two tables, or a place here: these return nothing
    # from the page's own document.
    others = {"close", "dialog", "console", "network", "tabs", "tab_close"}
    assert {row[0] for row in GUARDED + JUDGED_BY_THE_TOOL} | others == set(chrome.ACTIONS)


def test_a_click_that_opens_a_blocked_page_in_a_new_tab_is_refused(tmp_path, monkeypatch):
    page = _MovedPage("https://example.com/", BOX)
    opened = _MovedPage(_blocked_file(tmp_path), BOX)
    tabs = [[], [{"id": "new", "webSocketDebuggerUrl": "ws://new"}]]
    monkeypatch.setattr(chrome, "_state", {**chrome._state, "tab": "t"})
    monkeypatch.setattr(chrome, "_pages", lambda: tabs.pop(0))
    monkeypatch.setattr(chrome, "_watch", lambda tab: None)
    monkeypatch.setattr(chrome, "_Page", lambda url: opened)
    with pytest.raises(ToolError, match="Nothing from that page was returned"):
        chrome.run_action(page, str(tmp_path), "click", ref="r1")
    assert opened.sent == ["about:blank"] and page.sent == []


# (action, its arguments): the ones chrome() or tabs_action judges; `type` before it types.
JUDGED_BY_THE_TOOL = [
    ("open", {"url": "https://example.com/"}),
    ("type", {"ref": "r1", "text": "hello"}),
    ("tab_new", {"url": "https://example.com/"}),
    ("tab_switch", {"tab": "t"}),
]


def _case_the_tool_judges_the_page_itself(action, args, tmp_path, monkeypatch):
    page = _MovedPage(_blocked_file(tmp_path), BOX)
    tab = {"id": "t", "url": "https://example.com/", "webSocketDebuggerUrl": "ws://x"}
    monkeypatch.setattr(chrome, "_state", {**chrome._state, "tab": "t"})
    monkeypatch.setattr(chrome, "_http", lambda method, path: tab)
    monkeypatch.setattr(chrome, "_pages", lambda: [tab])
    monkeypatch.setattr(chrome, "_alive", lambda port: True)
    monkeypatch.setattr(chrome, "_current", lambda: tab)
    monkeypatch.setattr(chrome, "_watch", lambda tab: None)
    monkeypatch.setattr(chrome, "_open_dialog", lambda tab: None)
    monkeypatch.setattr(chrome, "_Page", lambda url: page)
    monkeypatch.setattr(chrome, "_connect", lambda: page)
    with pytest.raises(ToolError, match="Nothing from that page was returned"):
        chrome.chrome(str(tmp_path), action, **args)
    assert page.sent[-1] == "about:blank" and "Input.insertText" not in page.calls


def test_the_tool_judges_a_tab_it_opens_or_switches_to_and_the_page_before_an_action(
    tmp_path, monkeypatch
):
    each_case(
        _case_the_tool_judges_the_page_itself,
        "action, args",
        JUDGED_BY_THE_TOOL,
        tmp_path=tmp_path,
        monkeypatch=monkeypatch,
    )


# --- full control: a branded tab the tool fully controls, signed in once there ---------------


def test_the_schema_lists_every_action():
    from minni_code.tools.schemas import TOOL_SCHEMAS

    schema = next(t for t in TOOL_SCHEMAS if t["function"]["name"] == "chrome")
    enum = schema["function"]["parameters"]["properties"]["action"]["enum"]
    assert tuple(enum) == chrome.ACTIONS


def test_the_window_is_branded_minni_ai_and_keeps_the_rest_of_the_profile(tmp_path, monkeypatch):
    import json

    profile = tmp_path / "chrome"
    monkeypatch.setattr(chrome, "profile_dir", lambda: str(profile))
    (profile / "Default").mkdir(parents=True)
    (profile / "Default" / "Preferences").write_text(
        json.dumps({"profile": {"exit_type": "Normal"}, "browser": "junk", "keep": 1})
    )
    chrome.brand_profile(str(profile))
    prefs = json.loads((profile / "Default" / "Preferences").read_text())
    theme = prefs["browser"]["theme"]
    assert theme["user_color"] == theme["user_color2"] == chrome._signed(chrome.LAVENDER)
    assert theme["color_scheme"] == 1  # light
    assert prefs["profile"]["name"] == "Minni AI" and prefs["profile"]["exit_type"] == "Normal"
    assert prefs["keep"] == 1
    state = json.loads((profile / "Local State").read_text())
    assert state["profile"]["info_cache"]["Default"]["name"] == "Minni AI"
    page = (profile / "minni-start.html").read_text()
    assert (
        "Minni AI<" in page
        and "Corp" not in page
        and "#8c7dff" in page
        and "never types a password" in page
    )
    assert chrome._signed(chrome.LAVENDER) < 0  # Chrome keeps a colour as a signed int


def test_the_start_tab_is_the_one_home_file_shown(tmp_path):
    from minni_code.core import config

    config.user_home_dir().mkdir(parents=True, exist_ok=True)
    start = chrome.start_page()
    os.makedirs(os.path.dirname(start), exist_ok=True)
    with open(start, "w", encoding="utf-8") as f:
        f.write(chrome.START_HTML)
    uri = __import__("pathlib").Path(start).resolve().as_uri()
    page = _FakePage([uri])
    chrome._guard(page)
    assert page.sent == []
    assert chrome._is_start(uri + "#top")
    # Every other file in MinniCode's home is still refused.
    blocked = _FakePage([_blocked_file(tmp_path)])
    with pytest.raises(ToolError):
        chrome._guard(blocked)
    with pytest.raises(ToolError):
        chrome.check_url(uri)  # the model cannot open it by name either


def test_keys_become_devtools_key_events():
    down, up = chrome.key_events("Enter")
    assert (
        down["type"] == "keyDown" and down["text"] == "\r" and down["windowsVirtualKeyCode"] == 13
    )
    assert up["type"] == "keyUp" and "text" not in up
    down, _ = chrome.key_events("ctrl+a")
    assert down["type"] == "rawKeyDown" and down["modifiers"] == 2 and "text" not in down
    down, _ = chrome.key_events("shift+Tab")
    assert down["key"] == "Tab" and down["modifiers"] == 8
    down, _ = chrome.key_events("x")
    assert down["text"] == "x" and down["code"] == "KeyX"
    down, _ = chrome.key_events("shift+x")
    assert down["text"] == "X"
    assert chrome.key_events("F5")[0]["windowsVirtualKeyCode"] == 116
    for bad in ("", "hyper+a", "Enterr"):
        with pytest.raises(ToolError):
            chrome.key_events(bad)


def test_javascript_and_upload_ask_every_time_in_every_mode():
    from io import StringIO

    from rich.console import Console

    for action in ("javascript", "upload"):
        args = {"action": action}
        assert safety.chrome_always_asks("chrome", args)
        assert safety.auto_mode_asks("/x", "chrome", args)
        auto = safety.AutoApprove(full_auto=True, non_interactive=True)
        console = Console(file=StringIO())
        assert safety.confirm_action(console, "chrome", args, "p", auto) is False
        assert "always asks" in console.file.getvalue()
    click = {"action": "click", "ref": "r1"}
    assert safety.chrome_always_asks("chrome", click) is None
    assert safety.auto_mode_asks("/x", "chrome", click) is None
    auto = safety.AutoApprove(full_auto=True, non_interactive=True)
    assert safety.confirm_action(Console(file=StringIO()), "chrome", click, "p", auto) is True


class _Scripted:
    """A tab whose script results are given in order; records DevTools calls."""

    def __init__(self, *results):
        self.results = list(results)
        self.calls = []

    def evaluate(self, expression, by_value=True):
        return self.results.pop(0) if self.results else ""

    def call(self, method, params=None):
        self.calls.append(method)
        if method == "Page.getFrameTree":
            return {"frameTree": {"frame": {"url": "https://example.com/"}}}
        return {}

    def wait_loaded(self, seconds=15):
        pass


def test_typing_never_goes_into_a_sign_in_field_or_types_a_credential(tmp_path):
    page = _Scripted({"x": 1, "y": 2, "secret": True, "role": "input[password]", "label": "P"})
    with pytest.raises(ToolError) as e:
        chrome.run_action(page, str(tmp_path), "type", ref="r1", text="hello")
    assert "never types a password" in str(e.value) and "Minni AI Chrome window" in str(e.value)
    assert "Input.insertText" not in page.calls
    with pytest.raises(ToolError):
        chrome.run_action(_Scripted(), str(tmp_path), "type", ref="r1", text="password: hunter22")
    # No field named: the focused one is judged the same way.
    page = _Scripted({"secret": True, "label": "", "role": "input"})
    with pytest.raises(ToolError):
        chrome.run_action(page, str(tmp_path), "type", text="hello")
    assert "Input.insertText" not in page.calls


def test_page_javascript_never_carries_a_credential(tmp_path):
    token = "ghp_" + "a1B2c3D4e5F6g7H8i9J0k1L2m3N4o5P6q7R8"
    page = _Scripted()
    with pytest.raises(ToolError):
        chrome.run_action(page, str(tmp_path), "javascript", script=f"use('{token}')")
    assert page.calls == []


def test_a_script_result_comes_back_fenced(tmp_path):
    page = _Scripted({"n": 3}, "https://example.com/")
    out = chrome.run_action(page, str(tmp_path), "javascript", script="({n: 3})")
    assert '{"n": 3}' in out and "UNTRUSTED" in out.upper()


def test_a_download_lands_only_inside_the_project(tmp_path):
    root = tmp_path / "proj"
    root.mkdir()
    page = _Scripted()
    with pytest.raises(ToolError) as e:
        chrome.run_action(
            page, str(root), "download", url="https://x.io/a.zip", path=str(tmp_path / "a.zip")
        )
    assert "inside the project" in str(e.value)
    assert "Network.loadNetworkResource" not in page.calls
    with pytest.raises(ToolError):
        chrome.run_action(page, str(root), "download", url="data:text/plain,x", path="a.txt")


def test_a_file_saved_while_chrome_worked_is_not_written_over(tmp_path):
    """The guard read the file before the download began, and a download can take a minute."""
    mine = tmp_path / "a.txt"

    class Slow(_MovedPage):
        def call(self, method, params=None):
            if method in ("IO.read", "Page.captureScreenshot"):
                mine.write_text("saved meanwhile\n", encoding="utf-8")
            return super().call(method, params)

    for action, more in (("download", {"url": "https://x.io/a.txt"}), ("screenshot", {})):
        mine.write_text("mine\n", encoding="utf-8")
        page = Slow("https://x.io/", "https://x.io/")
        with pytest.raises(ToolError, match="changed while Chrome worked"):
            chrome.run_action(page, str(tmp_path), action, path="a.txt", **more)
        assert mine.read_text(encoding="utf-8") == "saved meanwhile\n"


def test_an_upload_never_sends_a_secrets_file_or_a_refused_one(tmp_path):
    root = tmp_path / "proj"
    root.mkdir()
    (root / ".env").write_text("KEY=1")
    page = _Scripted()
    with pytest.raises(ToolError):
        chrome.run_action(page, str(root), "upload", ref="r1", path=".env")
    with pytest.raises(ToolError):
        chrome.run_action(page, str(root), "upload", ref="r1", path=_home_file())
    with pytest.raises(ToolError):
        chrome.run_action(page, str(root), "upload", text="Choose file", path="x.txt")
    assert "DOM.setFileInputFiles" not in page.calls


def _home_file():
    from minni_code.core import config

    home = config.user_home_dir()
    home.mkdir(parents=True, exist_ok=True)
    (home / "notes.txt").write_text("x")
    return str(home / "notes.txt")


def test_the_map_lists_refs_and_flags_sign_in_fields(tmp_path):
    data = {
        "title": "Log in",
        "url": "https://example.com/login",
        "sy": 0,
        "h": 900,
        "vw": 1200,
        "vh": 800,
        "items": [
            {"ref": "r1", "role": "button", "label": "Sign in", "x": 10, "y": 20, "on": True},
            {
                "ref": "r2",
                "role": "input[password]",
                "label": "",
                "x": 5,
                "y": 6,
                "on": True,
                "secret": True,
            },
            {"ref": "r3", "role": "a", "label": "Help", "x": 5, "y": 2000, "on": False},
        ],
    }
    out = chrome.run_action(_Scripted(data), str(tmp_path), "map")
    assert 'r1 button "Sign in" at 10,20' in out
    assert "r2 input[password] at 5,6 (sign-in field" in out
    assert 'r3 a "Help" at 5,2000 (off screen)' in out
    assert chrome.SIGN_IN_NOTE in out and "UNTRUSTED" in out.upper()


def test_the_start_tab_is_never_closed(monkeypatch, tmp_path):
    import pathlib

    uri = pathlib.Path(chrome.start_page()).resolve().as_uri()
    monkeypatch.setattr(chrome, "_pages", lambda: [{"id": "ABC123FF", "url": uri}])
    monkeypatch.setattr(chrome, "_http", lambda *a: pytest.fail("no tab may be closed"))
    with pytest.raises(ToolError) as e:
        chrome.tabs_action("tab_close", tab="abc123")
    assert "start tab stays" in str(e.value)


def test_the_approval_shows_the_script_and_the_file():
    shown = chrome.preview_chrome("r", action="javascript", script="document.title = 'x'")
    assert "document.title = 'x'" in shown
    shown = chrome.preview_chrome("r", action="upload", ref="r4", path="report.pdf")
    assert "report.pdf" in shown and "receives this file" in shown
    assert "Minni AI window" in chrome.preview_chrome("r", action="open", url="https://x.io")


def _bare_watcher():
    """A _Watcher with its state but no connection, to feed events by hand."""
    import collections
    import threading

    w = chrome._Watcher.__new__(chrome._Watcher)
    w.lock = threading.Lock()
    w.console = collections.deque(maxlen=chrome.MAX_LOG)
    w.network = collections.deque(maxlen=chrome.MAX_LOG)
    w.requests = {}
    w.seen = {"console": 0, "network": 0}
    w.count = {"console": 0, "network": 0}
    w.dialog = None
    return w


def test_the_watcher_keeps_console_errors_and_requests_never_headers(monkeypatch):
    w = _bare_watcher()
    w._event(
        {
            "method": "Runtime.exceptionThrown",
            "params": {
                "exceptionDetails": {
                    "exception": {"description": "TypeError: x is undefined"},
                    "url": "https://a.io/app.js",
                    "lineNumber": 9,
                }
            },
        }
    )
    w._event(
        {
            "method": "Runtime.consoleAPICalled",
            "params": {"type": "log", "args": [{"value": "hello"}, {"value": 3}]},
        }
    )
    w._event(
        {
            "method": "Network.requestWillBeSent",
            "params": {
                "requestId": "1",
                "type": "Fetch",
                "request": {
                    "method": "GET",
                    "url": "https://a.io/api?x=1",
                    "headers": {"Authorization": "Bearer abc"},
                },
            },
        }
    )
    w._event(
        {
            "method": "Network.responseReceived",
            "params": {"requestId": "1", "response": {"status": 404}},
        }
    )
    tab = {"id": "T1", "webSocketDebuggerUrl": "ws://127.0.0.1:1/devtools/page/T1"}
    monkeypatch.setattr(chrome, "_current", lambda: tab)
    monkeypatch.setattr(chrome, "_watch", lambda t: w)
    errors = chrome.log_action("console", "errors")
    assert "TypeError: x is undefined" in errors and "app.js:10" in errors and "hello" not in errors
    assert "no new console messages" in chrome.log_action("console")  # read once only
    network = chrome.log_action("network")
    assert "GET 404 Fetch https://a.io/api?x=1" in network
    assert "Authorization" not in network and "Bearer" not in network
    assert "UNTRUSTED" in network.upper()


def test_an_open_dialog_stops_every_action_until_answered(monkeypatch):
    w = _bare_watcher()
    w._event(
        {"method": "Page.javascriptDialogOpening", "params": {"type": "alert", "message": "Saved!"}}
    )
    monkeypatch.setitem(chrome._watchers, "T1", w)
    told = chrome._open_dialog("T1")
    assert "an alert box: 'Saved!'" in told and "action dialog" in told
    w._event({"method": "Page.javascriptDialogClosed", "params": {}})
    assert chrome._open_dialog("T1") is None


def test_a_prompt_reply_is_never_a_credential(monkeypatch):
    w = _bare_watcher()
    w.dialog = {"type": "prompt", "message": "Password?"}
    w.send = lambda *a: pytest.fail("nothing may be sent")
    monkeypatch.setattr(chrome, "_current", lambda: {"id": "T1"})
    monkeypatch.setattr(chrome, "_watch", lambda t: w)
    with pytest.raises(ToolError):
        chrome.dialog_action("accept: password: hunter22")


# --- a Chrome left running by a window that was closed ----------------------------------------


@pytest.fixture
def left_running(tmp_path, monkeypatch):
    """MinniCode's Chrome of an earlier session: its port answers, and its file names it."""
    import http.server

    address = "/devtools/browser/11-22"

    class Answers(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            port = self.server.server_address[1]
            body = json.dumps({"webSocketDebuggerUrl": f"ws://127.0.0.1:{port}{address}"})
            self.send_response(200)
            self.end_headers()
            self.wfile.write(body.encode())

        def log_message(self, *_a):
            pass

    server = http.server.HTTPServer(("127.0.0.1", 0), Answers)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    profile = tmp_path / "chrome"
    profile.mkdir()
    started = []

    class Handed:
        """A second Chrome on the same profile gives its page to the first, and ends."""

        def __init__(self, args, **_kw):
            started.append(args)

        def poll(self):
            return 0

    monkeypatch.setattr(chrome, "_state", dict.fromkeys(chrome._state))
    monkeypatch.setattr(chrome, "profile_dir", lambda: str(profile))
    monkeypatch.setattr(chrome, "find_browser", lambda: "chrome")
    monkeypatch.setattr(chrome, "START_WAIT_S", 0.3)
    monkeypatch.setattr(chrome.subprocess, "Popen", Handed)
    yield server.server_address[1], address, profile / "DevToolsActivePort", started
    server.shutdown()
    server.server_close()


def test_a_chrome_left_running_is_used_again(left_running):
    port, address, marker, started = left_running
    marker.write_text(f"{port}\n{address}")
    chrome._start()
    assert chrome._state["port"] == port and chrome._state["key"]
    assert started == [] and marker.exists()
    assert not (marker.parent / "Default").exists()  # its settings are not written under it


def test_a_port_that_is_another_programs_by_now_is_not_used(left_running):
    port, _address, marker, started = left_running

    def case(text):
        marker.write_text(text)
        with pytest.raises(ToolError, match="quit that window"):
            chrome._start()
        assert chrome._state["port"] is None and started

    for text in (f"{port}\n/devtools/browser/other", f"{port}\n", f"{port}", "x\ny", ""):
        case(text)


def test_a_script_for_a_page_that_is_not_there_asks_nobody(tmp_path, monkeypatch):
    from minni_code.core.config import Config
    from minni_code.engine import agent
    from minni_code.safety import AutoApprove

    monkeypatch.setattr(chrome, "_state", dict.fromkeys(chrome._state))
    monkeypatch.setattr(agent, "confirm_action", lambda *a, **k: pytest.fail("asked"))
    console = Console(file=io.StringIO(), width=100)
    cfg = Config(provider="nvidia", model=None, root=str(tmp_path))
    asked = {"action": "javascript", "script": "1"}
    result = agent._execute_tool(console, cfg, AutoApprove(), "chrome", asked)
    assert "Chrome is not open" in str(result)
