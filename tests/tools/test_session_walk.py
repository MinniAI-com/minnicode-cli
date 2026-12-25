"""What a session building a racing game showed (200 model calls, 19.6M input tokens, 48
approvals of page JavaScript in auto mode): a screenshot read back as text, a stale script from
the browser's cache, and a question for every script on the person's own local page."""

import json
from io import StringIO
from types import SimpleNamespace

import pytest
from rich.console import Console

from minni_code import safety
from minni_code.tools import chrome, fs
from minni_code.tools.fs import ToolError
from tests.cases import each_case

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00\x00\x00\rIHDR" + bytes(range(256)) * 40


class _Page:
    """A tab at `href`; script results in order; records DevTools calls with their params."""

    def __init__(self, href, *results):
        self.href = href
        self.results = list(results)
        self.calls = []
        self.ran = []

    def evaluate(self, expression, by_value=True):
        if expression == "location.href":
            return self.href
        if expression == "document.title":
            return "Game"
        self.ran.append(expression)
        return self.results.pop(0) if self.results else ""

    def call(self, method, params=None):
        self.calls.append((method, params or {}))
        if method == "Page.getFrameTree":
            return {"frameTree": {"frame": {"url": self.href}}}
        if method == "Page.captureScreenshot":
            return {"data": "iVBORw0KGgo="}
        return {}

    def wait_loaded(self, seconds=15):
        pass


@pytest.fixture(autouse=True)
def nothing_waiting():
    chrome.expect_local(None)
    yield
    chrome.expect_local(None)


def _auto(root):
    auto = safety.AutoApprove()
    auto.auto_mode = True
    auto.root = str(root)
    return auto


# --- page JavaScript in auto mode ----------------------------------------------------------


def test_auto_mode_runs_a_script_on_a_local_page_without_asking(tmp_path, monkeypatch):
    def check(where):
        if where == "a file of the project":
            page = tmp_path / "index.html"
            page.write_text("<p>x</p>", encoding="utf-8")
            where = page.as_uri()
        monkeypatch.setattr(chrome, "_page_now", lambda: where)
        args = {"action": "javascript", "script": "document.title"}
        console = Console(file=StringIO())

        assert safety.auto_mode_asks(str(tmp_path), "chrome", args) is None, where
        assert safety.confirm_action(console, "chrome", args, "p", _auto(tmp_path)) is True
        assert "asks" not in console.file.getvalue()

    each_case(
        check,
        "where",
        ["http://localhost:8000/", "http://127.0.0.1:5173/app?v=2", "a file of the project"],
    )


def test_a_script_on_any_other_page_still_asks_in_auto_mode(tmp_path, monkeypatch):
    def check(where):
        monkeypatch.setattr(chrome, "_page_now", lambda: where)
        args = {"action": "javascript", "script": "document.title"}

        assert safety.auto_mode_asks(str(tmp_path), "chrome", args), where

    each_case(
        check,
        "where",
        [
            "https://example.com/",
            "https://localhost.example.com/",
            "http://192.168.1.20:8000/",
            "the page",  # the address could not be read
            "file:///C:/Windows/win.ini",
        ],
    )


def test_outside_auto_mode_a_local_script_asks_as_before(tmp_path, monkeypatch):
    monkeypatch.setattr(chrome, "_page_now", lambda: "http://localhost:8000/")
    args = {"action": "javascript", "script": "1"}
    auto = safety.AutoApprove(full_auto=True, non_interactive=True)
    console = Console(file=StringIO())

    assert safety.confirm_action(console, "chrome", args, "p", auto) is False
    assert "always asks" in console.file.getvalue()


def test_an_upload_still_asks_on_a_local_page(tmp_path, monkeypatch):
    monkeypatch.setattr(chrome, "_page_now", lambda: "http://localhost:8000/")
    assert safety.auto_mode_asks(str(tmp_path), "chrome", {"action": "upload"})


def test_a_page_that_left_this_computer_before_the_script_ran_is_refused(tmp_path, monkeypatch):
    monkeypatch.setattr(chrome, "_page_now", lambda: "http://localhost:8000/")
    args = {"action": "javascript", "script": "steal()"}
    assert safety.auto_mode_asks(str(tmp_path), "chrome", args) is None  # let through unasked
    moved = _Page("https://example.com/landing")

    with pytest.raises(ToolError) as e:
        chrome.run_action(moved, str(tmp_path), "javascript", script="steal()")

    assert "no longer on this computer" in str(e.value) and moved.ran == []
    # The next script was asked for and approved by the person: it runs.
    out = chrome.run_action(
        _Page("https://example.com/", 7), str(tmp_path), "javascript", script="7"
    )
    assert "Script result: 7" in out


def test_a_script_that_was_asked_clears_what_an_earlier_one_left(tmp_path, monkeypatch):
    monkeypatch.setattr(chrome, "_page_now", lambda: "http://localhost:8000/")
    args = {"action": "javascript", "script": "1"}
    assert safety.auto_mode_asks(str(tmp_path), "chrome", args) is None
    monkeypatch.setattr(chrome, "_page_now", lambda: "https://example.com/")
    assert safety.auto_mode_asks(str(tmp_path), "chrome", args)  # asked; the person says yes

    out = chrome.run_action(
        _Page("https://example.com/", 1), str(tmp_path), "javascript", script="1"
    )

    assert "Script result: 1" in out


# --- the page is never stale ---------------------------------------------------------------


def test_a_reload_goes_past_the_cache(tmp_path):
    page = _Page("http://localhost:8000/")
    chrome.run_action(page, str(tmp_path), "reload")
    assert ("Page.reload", {"ignoreCache": True}) in page.calls


def test_minnicodes_chrome_keeps_no_cache(monkeypatch):
    class Socket:
        def __init__(self, url):
            self.sock = SimpleNamespace(settimeout=lambda seconds: None)
            self.sent = []

        def send(self, text):
            self.sent.append(json.loads(text))

    monkeypatch.setattr(chrome, "_Socket", Socket)
    watcher = chrome._Watcher("ws://tab")  # the connection that stays on each tab
    sent = {m["method"]: m["params"] for m in watcher.ws.sent}
    assert sent["Network.setCacheDisabled"] == {"cacheDisabled": True}


# --- a picture is not text -----------------------------------------------------------------


def test_a_screenshot_says_the_model_cannot_read_it(tmp_path):
    out = chrome.run_action(
        _Page("http://localhost:8000/"), str(tmp_path), "screenshot", path="s.png"
    )
    assert (tmp_path / "s.png").is_file()
    assert "read_file cannot read a picture" in out and "chrome read" in out


def test_read_file_refuses_a_picture_or_binary_file(tmp_path):
    def check(name, data, what):
        (tmp_path / name).write_bytes(data)
        with pytest.raises(ToolError) as e:
            fs.read_file(str(tmp_path), name)
        assert what in str(e.value) and "text files only" in str(e.value), name
        assert len(str(e.value)) < 200

    each_case(
        check,
        "name, data, what",
        [
            ("current.png", PNG, "a PNG picture"),
            ("photo.jpg", b"\xff\xd8\xff\xe0" + b"\x00" * 64, "a JPEG picture"),
            ("doc.pdf", b"%PDF-1.7\n" + b"x" * 64, "a PDF"),
            ("tool.exe", b"MZ\x90\x00" + b"\x00" * 64, "a Windows program"),
            ("blob.bin", b"abc\x00\x01\x02" * 40, "a binary file"),
        ],
    )


def test_read_file_still_reads_text(tmp_path):
    def check(name, data, expect):
        (tmp_path / name).write_bytes(data)
        assert expect in fs.read_file(str(tmp_path), name), name

    each_case(
        check,
        "name, data, expect",
        [
            ("a.txt", b"hello\nworld\n", "world"),
            ("accents.txt", "caf\u00e9 \u2713\n".encode("utf-8"), "caf"),
            ("BM.txt", b"BM stands for benchmark\n", "benchmark"),
            ("MZ.md", b"MZ is a header\n", "header"),
            ("empty.txt", b"", ""),
            ("utf16.txt", "\ufeffhi".encode("utf-16-le"), "h"),
        ],
    )
