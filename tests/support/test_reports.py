"""Reports to Minni (src/minni_code/support/reports.py): built from an allowlist, every free text
scrubbed, shown in full, sent only on the person's Send to the one constant host, the exact bytes
shown; the install token minniai.com issues; every answer said plainly; no queue, no retry.
minniai.com is played by httpx.MockTransport: nothing here reaches the network."""

import importlib.util
import io
import json
import os
import re
import sys
import time
import types
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from rich.console import Console

from minni_code import __version__, account, safety
from minni_code.cli import settings
from minni_code.cli.input import set_active_reader
from minni_code.core import config as config_module
from minni_code.core import eventlog
from minni_code.core.config import user_home_dir
from minni_code.safety import AutoApprove
from minni_code.support import diagnose, reports
from tests import child_env
from tests.cases import each_case

ROOT = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location(
    "render_support", ROOT / "scripts" / "render" / "render_support.py"
)
render = importlib.util.module_from_spec(_spec)
sys.modules["render_support"] = render
_spec.loader.exec_module(render)

ENTRIES = diagnose.ENTRIES  # the terminal's runbook
GOLDEN = json.loads((ROOT / "tests" / "fixtures" / "report_render.json").read_text("utf-8"))
NVIDIA = "nvapi-" + "Q7" * 20
OPENROUTER = "sk-or-v1-" + "a1b2c3d4" * 8
GOOGLE = "AIza" + "B9x_" * 8 + "abc"
JWT = ".".join(
    ("eyJhbGciOiJIUzI1NiJ9", "eyJzdWIiOiIxMjM0NTY3ODkwIn0", "dozjgNryP4J3jVmNHl0w5N_XgL0n3I9PlF")
)
GITHUB = "ghp_" + "Z" * 36
# In pieces, as every made-up key here: a secret scanner reads the file, not the value.
DISCORD = ".".join(("MTk4NjIyMjU0NTk2NTYxNzI4", "Cl2FMQ", "ZnCjm1XVW7vRze4b7Cq4se7kKWs"))
STRIPE = "sk_test_" + "4eC39HqLyjWDarjt"
TOKEN = "issued-token-" + "x" * 30
TOKEN_2 = "second-token-" + "y" * 30
RID = "3f0c9a52-6b1e-4c2a-9d7e-0f6a1b2c3d4e"
CREATED = {
    "report_id": RID,
    "received_at": "2026-11-25T10:00:00+00:00",
    "delete_after": "2027-02-23T10:00:00+00:00",
}
ISSUED = {"token": TOKEN, "issued_at": "2026-11-25T10:00:00+00:00"}
NOW = time.mktime((2026, 11, 25, 12, 0, 0, 0, 0, -1))
ALLOWED = (
    "schema",
    "report_id",
    "version",
    "os",
    "os_release",
    "front_end",
    "errors",
    "crash_types",
    "runbook",
    "unmatched",
    "error_lines",
    "crash",
    "feedback",
    "ai_ok",
)
# minniai.com's own key shapes (LLMService app/body/guard.SECRETS): one of them refuses a report.
SERVER_SECRETS = [
    re.compile(p, re.IGNORECASE)
    for p in (
        r"\bsk-(ant|or|proj)-[a-z0-9_-]{8,}",
        r"\bnvapi-[a-z0-9_-]{16,}",
        r"\b(ghp|gho|ghs|ghu|github_pat)_[a-z0-9_]{10,}",
        r"\bAKIA[0-9A-Z]{12,}",
        r"-----BEGIN [A-Z ]*PRIVATE KEY-----",
        r"(?-i:\bAIza[0-9A-Za-z_-]{35})",
        r"(?-i:\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,})",
        r"(?-i:\b[rs]k_live_[0-9A-Za-z]{10,})",
    )
]
NAMES = reports.Scrubber(projects=("MyCoolApp",), users=("jsmith",), computer="LAPTOP-7QX2")
# minniai.com's validation._HIDDEN, built here from code points so this file holds none.
HIDDEN = re.compile(
    "["
    + "".join(
        f"{chr(a)}-{chr(b)}"
        for a, b in (
            (0x00, 0x08),
            (0x0B, 0x0C),
            (0x0E, 0x1F),
            (0x7F, 0x9F),
            (0x61C, 0x61C),
            (0x200B, 0x200F),
            (0x2028, 0x2029),
            (0x202A, 0x202E),
            (0x2060, 0x2064),
            (0x2066, 0x2069),
            (0xFEFF, 0xFEFF),
        )
    )
    + "]"
)
TYPE_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_.]{0,63}")
PRIVATE = (
    "acme",
    "merger",
    "alice",
    "hunter2",
    "secret",
    "deploy",
    "prod",
    "mycoolapp",
    "vault",
    "q7abc",
)


def at(days_ago: float = 1) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(NOW - days_ago * 86400))


def server_takes(report: dict) -> None:
    """What minniai.com's validation.Report checks, field by field."""
    assert tuple(report) == ALLOWED
    assert report["schema"] == 1 and reports.REPORT_ID.match(report["report_id"])
    assert re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+[0-9a-z.+-]*", report["version"])
    assert report["os"] in ("windows", "macos", "linux")
    assert re.fullmatch(r"[0-9A-Za-z._-]{0,24}", report["os_release"])
    assert report["front_end"] in ("terminal", "vscode")
    assert len(report["errors"]) <= 10 and len(report["crash_types"]) <= 5
    assert all(TYPE_NAME.fullmatch(t) for t in report["crash_types"])
    assert len(report["runbook"]) <= 10 and len(report["error_lines"]) <= 20
    assert len(report["crash"]) <= 3 and len(report["feedback"]) <= 2000
    assert report["ai_ok"] in (True, False)
    for item in report["errors"]:
        assert set(item) == {"kind", "count"} and item["kind"] in reports.KINDS
    for item in report["runbook"]:
        assert set(item) == {"id", "count"} and re.fullmatch(r"[a-z0-9-]{1,40}", item["id"])
    for line in report["error_lines"]:
        assert set(line) == {"kind", "text", "count", "runbook"}
        assert 1 <= len(line["text"]) <= 500 and line["kind"] in reports.KINDS
    for crash in report["crash"]:
        assert set(crash) == {"type", "message", "frames"} and len(crash["message"]) <= 500
        assert TYPE_NAME.fullmatch(crash["type"]) and len(crash["frames"]) <= 20
        for frame in crash["frames"]:
            assert len(frame) <= 200
            assert re.fullmatch(
                r"minni_code(\.[A-Za-z_][A-Za-z0-9_]*)*:[A-Za-z_<][A-Za-z0-9_.<>]{0,63}:[0-9]{1,6}",
                frame,
            )
    text = reports.body(report)
    assert len(text.encode("utf-8")) <= reports.MAX_BODY_BYTES
    assert not any(p.search(text) for p in SERVER_SECRETS)
    assert not HIDDEN.search(text)
    for said in [line["text"] for line in report["error_lines"]] + [
        c["message"] for c in report["crash"]
    ]:
        assert not re.search(r"[A-Za-z0-9+/_-]{32,}", said)


# --- minniai.com, played here ------------------------------------------------------------


class Minni:
    """minniai.com's reports routes (and the account's refresh), on a MockTransport. Each
    request takes the next answer; every request is kept."""

    def __init__(self, *answers):
        self.answers = list(answers)
        self.seen: list = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.seen.append(request)
        if not self.answers:
            raise AssertionError(f"an unexpected request: {request.method} {request.url}")
        status, data = self.answers.pop(0)
        if isinstance(data, Exception):
            raise data
        if status == 204:
            return httpx.Response(204)
        return httpx.Response(status, json=data)

    def client(self) -> httpx.Client:
        return httpx.Client(transport=httpx.MockTransport(self))

    def paths(self) -> list:
        return [f"{r.method} {r.url.path}" for r in self.seen]

    def posted(self) -> list:
        return [r for r in self.seen if r.method == "POST" and r.url.path == reports.PATH]


@pytest.fixture(autouse=True)
def _no_network(monkeypatch):
    def refused():
        raise AssertionError("a test reached for the network")

    monkeypatch.setattr(reports, "_client", refused)
    monkeypatch.delenv(account.URL_ENV, raising=False)
    monkeypatch.setattr(reports, "_ASKED", [False])
    # Saved Never, so a test about something else is not asked about AI reading; the
    # tests of that question set it back to ask.
    reports.set_ai_reading("never")
    set_active_reader(None)
    yield
    set_active_reader(None)


@pytest.fixture
def minni(monkeypatch):
    """Answers in order; `reports._client` gives a fresh client on the same script."""
    service = Minni()
    monkeypatch.setattr(reports, "_client", service.client)
    return service


@pytest.fixture
def typed(monkeypatch):
    """What the person types at each question (safety.ask), in order; every prompt is kept."""
    script = {"answers": [], "prompts": []}

    def ask(console, prompt):
        script["prompts"].append(prompt)
        if not script["answers"]:
            raise EOFError()
        return script["answers"].pop(0)

    monkeypatch.setattr(safety, "ask", ask)
    return script


def _console():
    return Console(file=io.StringIO(), force_terminal=False, width=200)


def _said(console) -> str:
    return " ".join(console.file.getvalue().split())


def _report(**over) -> dict:
    report = json.loads(json.dumps(GOLDEN["report"]))
    report.update(over)
    return report


def _sign_in(email="dev@example.com"):
    data = {"email": email, "refresh_token": "r1", "renewed_at": int(time.time())}
    account._store().put(account._KEY, json.dumps(data))


# --- the allowlist ----------------------------------------------------------------------


PACKAGE = Path(reports.PACKAGE_DIR)


def _inside(fn, offset: int = 1) -> tuple:
    """(file, a line inside it, its name) of one of MinniCode's own functions: a frame a
    report keeps names code that exists, at a line inside that function."""
    code = fn.__code__
    return Path(code.co_filename), code.co_firstlineno + offset, code.co_name


def _named(fn, offset: int = 1) -> str:
    path, line, name = _inside(fn, offset)
    return f"{reports._module_of(str(path))}:{name}:{line}"


def _crash_file(home: Path, name="crash-20261125-100000-0001.txt", frames=None) -> Path:
    from minni_code.llm import client, direct

    logs = home / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    frames = frames or [
        (*_inside(client.answered_route), f'api_key = "{NVIDIA}"'),
        (
            "C:\\Python\\Lib\\site-packages\\httpx\\_client.py",
            1014,
            "send",
            "response = self._send_handling_auth(request)",
        ),
        (*_inside(direct._error), "for chunk in body:"),
    ]
    text = (
        "MinniCode 0.17.2\nPython 3.13.0 on Windows-11\nFrozen: False\nCommand: \n\n"
        "Traceback (most recent call last):\n"
        + "".join(f'  File "{p}", line {n}, in {fn}\n    {code}\n' for p, n, fn, code in frames)
        + f"httpx.ReadTimeout: timed out reading C:\\Users\\J Smith\\MyCoolApp\\x.py {NVIDIA}\n"
    )
    path = logs / name
    path.write_text(text, encoding="utf-8")
    return path


def test_a_report_holds_only_the_allowlist_and_minniai_would_take_it(tmp_path):
    home = tmp_path / "home"
    _crash_file(home)
    events = [
        {"at": at(1), "kind": "error", "message": "The update did not finish: timed out"},
        {"at": at(2), "kind": "error", "message": "The update did not finish: timed out"},
        {"at": at(1), "kind": "crash", "message": "ReadTimeout"},
        {"at": at(1), "kind": "overflow", "message": "context overflow"},
        {"at": at(1), "kind": "session", "message": "started"},
        {"at": at(30), "kind": "error", "message": "an old error"},
        {"at": at(1), "kind": "error", "message": "usage: /attach <path>"},  # a slip
    ]
    report = reports.build("It hung.", "terminal", home=home, events=events, now=NOW, names=NAMES)
    server_takes(report)
    assert report["version"] == __version__ and report["schema"] == 1
    assert {e["kind"]: e["count"] for e in report["errors"]} == {
        "error": 2,
        "crash": 1,
        "overflow": 1,
    }
    assert report["crash_types"] == ["ReadTimeout", "httpx.ReadTimeout"]
    assert [line["count"] for line in report["error_lines"]] == [2]
    assert "an old error" not in reports.body(report) and "usage" not in reports.body(report)
    from minni_code.llm import client, direct

    crash = report["crash"][0]
    assert crash["frames"] == [_named(client.answered_route), _named(direct._error)]
    assert crash["type"] == "httpx.ReadTimeout"
    assert "Smith" not in crash["message"] and "Q7Q7" not in crash["message"]
    assert report["feedback"] == "It hung."


def test_a_runbook_match_is_named_by_its_stable_id(tmp_path):
    message = "Cannot reach your local model server at 127.0.0.1:11434"
    entry = next(e for e in ENTRIES if "Cannot reach your local model server" in e["heading"])
    events = [{"at": at(1), "kind": "error", "message": message}] * 3
    report = reports.build("", home=tmp_path, events=events, now=NOW, names=NAMES)
    assert report["runbook"] == [{"id": entry["id"], "count": 3}]
    assert report["unmatched"] == 0
    line = report["error_lines"][0]
    assert (line["kind"], line["count"], line["runbook"]) == ("error", 3, entry["id"])


def test_errors_the_runbook_does_not_know_are_counted(tmp_path):
    events = [{"at": at(1), "kind": "error", "message": f"Odd thing {n}"} for n in range(3)]
    report = reports.build("", home=tmp_path, events=events, now=NOW, names=NAMES)
    assert report["unmatched"] == 3 and report["runbook"] == []
    assert [line["runbook"] for line in report["error_lines"]] == [None, None, None]


def test_error_lines_are_capped_newest_first_and_merged(tmp_path):
    events = [{"at": at(1 + n / 100), "kind": "error", "message": f"Update {n}"} for n in range(30)]
    events.append({"at": at(0.5), "kind": "error", "message": "Update 29"})
    report = reports.build("", home=tmp_path, events=events, now=NOW, names=NAMES)
    lines = report["error_lines"]
    assert len(lines) == reports.MAX_LINES
    assert lines[0] == {"kind": "error", "text": "Update 29", "count": 2, "runbook": None}
    assert lines[1]["text"] == "Update 0"


def test_a_report_over_32_kib_is_cut_to_fit():
    lines = [
        {"kind": "error", "text": f"{n} " + "y" * 490, "count": 1, "runbook": None}
        for n in range(200)
    ]
    fitted = reports.fit(_report(error_lines=lines, feedback="hi"))
    assert reports.size(fitted) <= reports.MAX_BODY_BYTES
    kept = fitted["error_lines"]
    assert 0 < len(kept) < 200 and kept == lines[: len(kept)]  # newest first: the oldest go
    assert fitted["feedback"] == "hi" and fitted["crash"]
    long = reports.fit(_report(error_lines=lines, feedback="x" * 40_000))
    assert reports.size(long) <= reports.MAX_BODY_BYTES
    assert long["error_lines"] == [] and long["feedback"]


# --- the scrub --------------------------------------------------------------------------


def _case_test_every_scrub_rule(text, gone, kept):
    out = reports.scrub(text, 500, NAMES)
    for word in gone:
        assert word.lower() not in out.lower(), out
    for word in kept:
        assert word in out, out
    assert not any(p.search(out) for p in SERVER_SECRETS)


def test_every_scrub_rule():
    each_case(
        _case_test_every_scrub_rule,
        "text,gone,kept",
        [
            (
                r"Could not read C:\Users\John Smith\proj\a.txt because x",
                ["John", "Smith"],
                ["<path>"],
            ),
            ("No such file: 'C:\\\\Users\\\\bob\\\\x.py'", ["bob", "x.py"], ["<path>"]),
            (r"see \\server\share\dir\f.txt now", ["server", "share"], ["<path>", "now"]),
            ("opened /home/John Smith/code/x.py then", ["John", "Smith", "code"], ["then"]),
            ("in /tmp/build/out.log and /usr/bin/env", ["build", "out.log", "bin"], ["<path>"]),
            ("~/.minni_code/logs/x.txt failed", [".minni_code", "x.txt"], ["<path> failed"]),
            ("C:/Users/ann/Projects/a.py:12: boom", ["ann", "Projects"], ["boom"]),
            ("Open /settings, then /report", [], ["/settings", "/report"]),
            ("mail bob.smith@example.com now", ["bob.smith", "example.com"], ["<email>"]),
            ("MyCoolApp and mycoolapp-v2 broke", ["MyCoolApp", "mycoolapp"], ["<project>-v2"]),
            ("user jsmith on LAPTOP-7QX2", ["jsmith", "LAPTOP-7QX2"], ["<user>", "<computer>"]),
            (f"keys {NVIDIA} {OPENROUTER}", ["Q7Q7", "a1b2c3d4"], []),
            (f"google {GOOGLE} jwt {JWT} gh {GITHUB}", ["B9x_", "eyJ", "ZZZZ"], []),
            (f"aws AKIA{'Q' * 16} stripe sk_live_{'a' * 20}", ["QQQQ", "sk_live"], []),
            ("run " + "x" * 40 + " done", ["x" * 40], ["<long>", "done"]),
            (
                "url https://jo:pw@minniai.com/api/v1/x?token=abc#frag ok",
                ["jo:pw", "token=abc", "#frag", "api/v1"],
                ["url <url> ok"],
            ),
            (
                "file:///home/alice/acme/x.py and file:///Users/alice/Projects/acme",
                PRIVATE,
                ["<url>"],
            ),
            (
                "on /Volumes/Secret Drive/acme/x.py now",
                ["Secret", "Drive", "acme"],
                ["on <path> now"],
            ),
            ("remote git@github.com:alice/acme-secret-repo.git", PRIVATE, ["remote <remote>"]),
            ("relative path src/acme_billing/invoice.py", PRIVATE, ["relative path <path>"]),
            ("in acme_billing.py and MyCoolApp\\x.json", PRIVATE, ["in <path> and <path>"]),
            ("Unknown command /acme, try /help", ["acme"], ["<path>, try /help"]),
            ("see AGENTS.md and .minnicode.json, 1/3 and/or 2026/11/25", [], ["AGENTS.md", "1/3"]),
            (
                "feedback with a lone " + chr(0xD800) + " surrogate",
                [chr(0xD800)],
                ["lone surrogate"],
            ),
            ("at 192.168.1.20 and fe80::1ff:fe23:4567:890a", ["192.168", "fe80"], ["<ip>"]),
            ("version 0.17.2 at 12:30:45", [], ["0.17.2", "12:30:45"]),
            ("bidi a\u202ebc\u200b zero" + chr(7) + "bell", ["\u202e", "\u200b", chr(7)], ["bell"]),
            ("split nvapi-QQQQQQQQ\u200bQQQQQQQQQQQQQQQQQQQQ key", ["QQQQQQQQ"], ["key"]),
            ("\x1b[31mred\x1b[0m text", ["\x1b"], ["red text"]),
        ],
        autouse=("_no_network",),
    )


def test_a_scrubbed_text_is_capped_and_never_ends_in_half_a_key():
    out = reports.scrub("word " * 200 + NVIDIA, 120, NAMES)
    assert len(out) <= 120 and out.endswith("...") and "nvapi-Q" not in out


def test_the_user_and_project_names_come_from_this_computer(tmp_path, monkeypatch):
    project = tmp_path / "Zephyrine"
    project.mkdir()
    monkeypatch.setattr(reports.getpass, "getuser", lambda: "quillon")
    names = reports.Scrubber.here([str(project)])
    assert "Zephyrine" in names.projects and "quillon" in names.users
    out = reports.scrub("quillon broke zephyrine today", 500, names)
    assert out == "<user> broke <project> today"


def test_a_short_project_name_is_left_alone(tmp_path):
    (tmp_path / "app").mkdir()
    assert "app" not in reports.project_names([str(tmp_path / "app")])


def _case_test_an_error_keeps_only_minnicodes_own_words(message, expected):
    assert reports.own_words(message) == expected


def test_an_error_keeps_only_minnicodes_own_words():
    each_case(
        _case_test_an_error_keeps_only_minnicodes_own_words,
        "message,expected",
        [
            ("Setup failed. Its output ends: npm ERR! secret", "Setup failed. " + reports.LEFT_OUT),
            ("Tests failed:\n```\nassert 1 == 2\n```", "Tests failed " + reports.LEFT_OUT),
            ('Could not run "pytest -q": not found', "Could not run " + reports.LEFT_OUT),
            ("Could not run `git push origin main` here", "Could not run " + reports.LEFT_OUT),
            ('Open /settings and pick "Retry" now', 'Open /settings and pick "Retry" now'),
            (
                "The update stopped | FAILED test_a | FAILED test_b",
                "The update stopped " + reports.LEFT_OUT,
            ),
            ("Command failed. Output: rm -rf build", "Command failed. " + reports.LEFT_OUT),
            ('"npm test" failed', reports.LEFT_OUT),
        ],
        autouse=("_no_network",),
    )


def _case_test_a_quoted_value_or_a_relative_path_never_survives(message, expected):
    assert reports.scrub(reports.own_words(message), 500, NAMES) == expected


def test_a_quoted_value_or_a_relative_path_never_survives():
    each_case(
        _case_test_a_quoted_value_or_a_relative_path_never_survives,
        "message,expected",
        [
            (
                "FileNotFoundError: [Errno 2] No such file or directory: 'notes/acme-merger plan.md'",  # noqa: E501
                "FileNotFoundError: [Errno 2] No such file or directory: '...'",
            ),
            (
                "invalid literal for int() with base 10: 'acme internal secret thing'",
                "invalid literal for int() with base 10: '...'",
            ),
            (
                "/memory apply: AGENTS.md line 12: 'Never deploy to acme-prod with key xyz'",
                "/memory apply: AGENTS.md line 12: '...'",
            ),
            (
                "No Claude Code server named 'acme internal server'",
                "No Claude Code server named '...'",
            ),
            ("Command 'npm run deploy --prod' failed", "Command '...' failed"),
            ("No server named 'acmeserver' or \"acmeprod\"", "No server named '...' or \"...\""),
            ("relative path src/acme_billing/invoice.py", "relative path <path>"),
            ("Unclosed 'acme secret", "Unclosed " + reports.LEFT_OUT),
            (
                "Pick 'Retry' or 'AGENTS.md', or /settings",
                "Pick 'Retry' or 'AGENTS.md', or /settings",
            ),
            (
                "Don't panic: MinniCode's users' files stay",
                "Don't panic: MinniCode's users' files stay",
            ),
            ("first line | second line has secret hunter2", "first line " + reports.LEFT_OUT),
        ],
        autouse=("_no_network",),
    )


def _error_text(message: str) -> str:
    """An error's text as a report holds it: own words, the scrub, then the vocabulary."""
    return reports.own_vocabulary(
        reports.scrub(reports.own_words(message), 500, reports.Scrubber())
    )


def _survive(entries) -> None:
    """The runbook's messages are MinniCode's own words: neither the scrub nor the vocabulary
    may eat them. Every one, not a sample."""
    messages = [found.group(1) for e in entries if (found := re.match(r'^"([^"]+)"', e["heading"]))]
    shares = {}
    for message in messages:
        out = _error_text(message)
        words = [w.strip(".,:;!?()\"'") for w in message.split()]
        words = [w for w in words if w] or message.split()
        assert out, message
        shares[message] = sum(w in out for w in words) / len(words)
    average = sum(shares.values()) / len(shares)
    print(f"\n{len(shares)} runbook messages, kept on average {average:.3f}")
    assert len(messages) > 100 and average >= 0.9
    assert {m: _error_text(m) for m, s in shares.items() if s < 0.6} == {}


def test_minnicodes_own_messages_survive_the_scrub_mostly_whole():
    _survive(ENTRIES)


def _seed_survivors():
    for message in (
        "FileNotFoundError: [Errno 2] No such file or directory: 'notes/acme-merger plan.md'",
        "invalid literal for int() with base 10: 'acme internal secret thing'",
        "/memory apply: AGENTS.md line 12: 'Never deploy to acme-prod with key xyz'",
        "No Claude Code server named 'acme internal server'",
        "Command 'npm run deploy --prod' failed",
        "relative path src/acme_billing/invoice.py",
        "Could not open file:///home/alice/acme/x.py or file:///Users/alice/Projects/acme",
        "Could not read /Volumes/Secret Drive/acme/x.py",
        "Could not clone git@github.com:alice/acme-secret-repo.git",
        "first line\nsecond line has secret hunter2",
    ):
        eventlog.record("error", message)


def test_the_verified_survivors_leave_nothing_private_in_a_report(tmp_path):
    _seed_survivors()
    report = reports.build("", home=tmp_path, names=NAMES)
    server_takes(report)
    text = reports.body(report).lower()
    assert len(report["error_lines"]) == 10
    for word in PRIVATE:
        assert word not in text, word


def test_a_line_break_in_an_error_is_where_its_own_words_end(tmp_path):
    eventlog.record("error", "first line\nsecond line has secret hunter2")
    assert eventlog.recent()[-1]["message"] == "first line | second line has secret hunter2"
    report = reports.build("", home=tmp_path, names=NAMES)
    assert report["error_lines"][0]["text"] == "first line " + reports.LEFT_OUT


def test_a_key_split_by_a_zero_width_character_is_redacted_when_logged(tmp_path):
    key = "nvapi-" + "Q7abC" * 4 + chr(0x200B) + "Q7abC" * 5
    eventlog.record("error", f"NVIDIA refused the key {key} today")
    assert "Q7abC" not in eventlog.recent()[-1]["message"]
    assert "[redacted]" in eventlog.recent()[-1]["message"]
    text = reports.body(reports.build("", home=tmp_path, names=NAMES))
    assert "Q7abC" not in text and chr(0x200B) not in text


def _raise(exc):
    try:
        raise exc
    except Exception as e:  # noqa: BLE001 - a crash, for crashreport.write
        return e


def test_a_crash_type_is_its_class_never_a_line_of_its_message():
    from minni_code.core import crashreport

    for exc in (
        RuntimeError("could not load the plan for\nacme_merger_2027"),
        ValueError("bad settings line\nDetails: deploy key for acme-prod lives in vault"),
        FileNotFoundError(2, "No such file or directory", "notes/acme-merger plan.md"),
    ):
        crashreport.write(_raise(exc), user_home_dir())
    report = reports.build("", names=NAMES)
    server_takes(report)
    assert report["crash_types"] == ["RuntimeError", "ValueError", "FileNotFoundError"]
    assert sorted(c["type"] for c in report["crash"]) == sorted(report["crash_types"])
    messages = {c["type"]: c["message"] for c in report["crash"]}
    assert messages == {
        "RuntimeError": "could not load the plan for",
        "ValueError": "bad settings line",
        "FileNotFoundError": "[Errno 2] No such file or directory: '...'",
    }
    text = reports.body(report).lower()
    for word in PRIVATE + ("details",):
        assert word not in text, word


def test_a_crash_file_with_no_event_takes_only_a_class_from_its_exception_line(tmp_path):
    path, line, fn = _inside(reports.build)
    logs = tmp_path / "logs"
    logs.mkdir()
    (logs / "crash-20261125-100000-0001.txt").write_text(
        "MinniCode 0.17.2\n\nTraceback (most recent call last):\n"
        f'  File "{path}", line {line}, in {fn}\n'
        "    raise Thing()\n"
        "AcmeMergerError: the acme merger plan\nhunter2secret: more\n",
        encoding="utf-8",
    )
    (crash,) = reports.build("", home=tmp_path, events=[], now=NOW, names=NAMES)["crash"]
    assert crash == {"type": "UnknownError", "message": "", "frames": [_named(reports.build)]}


def test_a_crash_line_in_the_event_log_names_only_a_known_exception_class(tmp_path):
    events = [
        {"at": at(1), "kind": "crash", "message": name}
        for name in (
            "MyCoolApp",
            "hunter2secret",
            "acme.Thing",
            "os.acme_merger",
            "ReadTimeout",
            "httpx.ReadTimeout",
            "KeyError",
        )
    ]
    report = reports.build("", home=tmp_path, events=events, now=NOW, names=NAMES)
    assert report["crash_types"] == ["UnknownError", "ReadTimeout", "httpx.ReadTimeout", "KeyError"]


def _case_test_a_crash_type_is_checked_against_the_known_exception_classes(name, expected):
    assert reports.crash_type(name, reports._exception_names()) == expected


def test_a_crash_type_is_checked_against_the_known_exception_classes():
    each_case(
        _case_test_a_crash_type_is_checked_against_the_known_exception_classes,
        "name,expected",
        [
            ("ValueError", "ValueError"),
            ("httpx.ConnectError", "httpx.ConnectError"),
            ("json.decoder.JSONDecodeError", "json.decoder.JSONDecodeError"),
            ("BackendError", "BackendError"),
            ("Details", "UnknownError"),
            ("acme_merger_2027", "UnknownError"),
            ("acme.ValueError", "UnknownError"),
            ("x" * 70 + "Error", "UnknownError"),
            ("", "UnknownError"),
        ],
        autouse=("_no_network",),
    )


def test_frames_come_only_from_minnicodes_own_installed_package(tmp_path):
    from minni_code.tools import fs

    _, fs_line, fs_name = _inside(fs.read_file)
    frames = [
        (*_inside(reports.crash_of), "x()"),
        (tmp_path / "projects" / "minni_code" / "app.py", 20, "main", "y()"),
        (
            "minni_code\\tools\\fs.py" if sys.platform == "win32" else "minni_code/tools/fs.py",
            fs_line,
            fs_name,
            "z()",
        ),
    ]
    _crash_file(tmp_path, frames=frames)
    (crash,) = reports.build("", home=tmp_path, events=[], now=NOW, names=NAMES)["crash"]
    assert crash["frames"] == [_named(reports.crash_of), _named(fs.read_file)]


def _forged(home: Path, message: str) -> Path:
    """A crash whose exception's message holds lines shaped like a traceback's, written by
    crashreport.write itself."""
    from minni_code.core import crashreport

    return crashreport.write(_raise(RuntimeError(message)), home)


def _old_style(path: Path) -> str:
    """The same crash file as a MinniCode before the header's Frames line wrote it."""
    lines = path.read_text(encoding="utf-8").splitlines()
    return "\n".join(x for x in lines if not x.startswith(("Frames: ", "Exception: ")))


def _case_test_a_frame_in_an_exceptions_message_is_never_a_frame(tmp_path, fake):
    path = _forged(tmp_path, "could not start\n" + fake())
    for text in (path.read_text(encoding="utf-8"), _old_style(path)):
        crash = reports.crash_of(text, NAMES, known=reports._exception_names())
        assert crash["frames"] == [], crash
        said = json.dumps(crash).lower()
        for word in ("nebulapay", "tbalwin", "grace", "hopper", "payroll", "999999", "482913"):
            assert word not in said, said
    crash = reports.crash_of(path.read_text(encoding="utf-8"), NAMES)
    assert crash["type"] == "RuntimeError" and crash["message"] == "could not start"


def test_a_frame_in_an_exceptions_message_is_never_a_frame(tmp_path):
    each_case(
        _case_test_a_frame_in_an_exceptions_message_is_never_a_frame,
        "fake",
        [
            # A frame of a real module and a made-up function, inside the message.
            lambda: f'  File "{PACKAGE / "engine" / "agent.py"}", line 9, in NebulaPay_tbalwin',
            # A module MinniCode does not have, by its full path and by a relative one.
            lambda: f'  File "{PACKAGE / "grace_hopper_payroll.py"}", line 3, in build',
            lambda: '  File "minni_code/grace_hopper_payroll.py", line 4, in build',
            # A whole forged block: a real function at a line outside it, then a made-up one.
            lambda: (
                "Traceback (most recent call last):\n"
                f'  File "{PACKAGE / "support" / "reports.py"}", line 999999, in build\n'
                f'  File "{PACKAGE / "support" / "reports.py"}", line 482913, in crash_of\n'
                f'  File "{PACKAGE / "support" / "reports.py"}", line 9, in NebulaPay\n'
                "ValueError: Grace Hopper"
            ),
        ],
        tmp_path=tmp_path,
        autouse=("_no_network",),
    )


def test_a_crash_keeps_its_real_frames_from_the_exception_itself(tmp_path):
    from minni_code.core import crashreport

    try:
        reports.crash_of(None, None)
    except AttributeError as e:
        path = crashreport.write(e, tmp_path)
    for text in (path.read_text(encoding="utf-8"), _old_style(path)):
        crash = reports.crash_of(text, NAMES)
        assert crash["type"] == "AttributeError"
        assert len(crash["frames"]) == 1
        assert crash["frames"][0].startswith("minni_code.support.reports:crash_of:")


def _case_test_a_frame_names_only_a_function_minnicode_defines_at_a_line_inside_it(path, line, fn):
    assert reports._frame(str(path), line, fn) == ""


def test_a_frame_names_only_a_function_minnicode_defines_at_a_line_inside_it():
    each_case(
        _case_test_a_frame_names_only_a_function_minnicode_defines_at_a_line_inside_it,
        "path,line,fn",
        [
            (PACKAGE / "engine" / "agent.py", 9, "NebulaPay_tbalwin"),
            (PACKAGE / "grace_hopper_payroll.py", 3, "build"),
            ("minni_code/grace_hopper_payroll.py", 3, "build"),
            (PACKAGE / "support" / "reports.py", 999_999, "build"),
            (PACKAGE / "support" / "reports.py", 1, "build"),
            (PACKAGE / "support" / "reports.py", 5, "Nebula.Pay"),
            (PACKAGE / "support" / "reports.py", 5, "<NebulaPay>"),
        ],
        autouse=("_no_network",),
    )


def test_pythons_own_frame_names_count():
    assert (
        reports._frame(str(PACKAGE / "support" / "reports.py"), 1, "<module>")
        == "minni_code.support.reports:<module>:1"
    )


def _case_test_the_os_release_is_its_leading_number_only(monkeypatch, release, expected):
    monkeypatch.setattr(reports.platform, "release", lambda: release)
    assert reports._os_release() == expected


def test_the_os_release_is_its_leading_number_only(monkeypatch):
    each_case(
        _case_test_the_os_release_is_its_leading_number_only,
        "release,expected",
        [
            ("6.6.0-jsmith", "6.6.0"),
            ("11", "11"),
            ("10", "10"),
            ("23.1.0", "23.1.0"),
            ("jsmith", ""),
        ],
        monkeypatch=monkeypatch,
        autouse=("_no_network",),
    )


def test_a_lone_surrogate_in_feedback_never_stops_a_send(minni, tmp_path):
    reports.set_allowed(True)
    minni.answers += [(201, ISSUED), (201, CREATED)]
    report = reports.build("it broke " + chr(0xD800) + " here", home=tmp_path, names=NAMES)
    assert report["feedback"] == "it broke here"
    assert reports.send(reports.body(report)).ok
    assert reports.send("{" + chr(0xDC00) + "}").text == reports.CHANGED


def test_a_seeded_event_log_leaks_no_key_prompt_path_or_name(tmp_path, monkeypatch):
    """The whole path: errors recorded as MinniCode records them, a crash report, and feedback
    full of what must never leave; the report holds none of it."""
    project = tmp_path / "MyCoolApp"
    project.mkdir()
    monkeypatch.setattr(reports.getpass, "getuser", lambda: "jsmith")
    secrets = [NVIDIA, OPENROUTER, GOOGLE, JWT, GITHUB, "hunter2-password-" + "z" * 30]
    for message in (
        f"Could not read {project}\\src\\main.py: permission denied",
        f'The command "pytest -q {project}" failed. Its output ends: {secrets[5]}',
        f"NVIDIA said 401 for key {NVIDIA} (jsmith@corp.example)",
        f"The model asked for MyCoolApp's file at /home/jsmith/MyCoolApp/.env {OPENROUTER}",
        f"Fetch failed for https://api.example/x?key={GOOGLE}&u=jsmith from 10.1.2.3",
    ):
        eventlog.record("error", message)
    _crash_file(user_home_dir())
    feedback = f"my project MyCoolApp at {project} broke; key {JWT} {GITHUB}; mail jsmith@x.io"
    report = reports.build(feedback, roots=[str(project)])
    server_takes(report)
    filled = reports.body({k: v for k, v in report.items() if k != "feedback"})
    for leak in [*secrets, str(project), "MyCoolApp", "jsmith", "corp.example", "10.1.2.3"]:
        assert leak.lower() not in filled.lower(), leak
    for gone in ("main.py", ".env", "pytest -q", "key=", "Smith"):
        assert gone not in filled, gone
    # Feedback is sent as typed but for credentials.
    for key in (JWT, GITHUB):
        assert key not in report["feedback"]
    for kept in ("MyCoolApp", str(project), "jsmith@x.io"):
        assert kept in report["feedback"], kept


# --- the probe: what a remove-list let through --------------------------------------------

L_QUOTE, R_QUOTE = chr(0x201C), chr(0x201D)
SPLIT_NVIDIA = "nvapi-" + "Q7abC" * 4 + chr(0xAD) + "Q7abC" * 5
SPLIT_OPENROUTER = "sk-or-v1-" + "a1b2c3d4" * 4 + chr(0x3164) + "a1b2c3d4" * 4
PROBE = (
    "QuasarBillingService failed to build",
    "quasar_billing could not start",
    "Quasar Billing could not start",
    "Quasar" + chr(0x34F) + "Billing could not start",
    "Qu" + chr(0x430) + "sarBilling could not start",
    f"No server named {L_QUOTE}zephyr payroll{R_QUOTE}",
    "No server named " + chr(0xAB) + "zephyr ledger" + chr(0xBB),
    "Sign-in failed with --password hunter2xyz",
    "The server refused Authorization: Basic dXNlcjpodW50ZXIy",
    "Could not reach admin:Hunter2pw@db01",
    f"Discord refused {DISCORD}",
    f"Stripe refused {STRIPE}",
    "The form took card 4111-1111-1111-1111",
    "The form took ssn 123-45-6789",
    "The form took otp 482913",
    "Sign-in failed: password Tr0ub4dor&3xQ9!zR2#",
    "Could not reach db01.zephyrcorp.internal",
    "Could not reach zephyrcorp.com",
    "Could not open C:\\Zephyr Payroll Data",
    "Could not read Zephyr.config",
    "Could not read .zephyrrc",
    "The model replied: zephyr secret",
    "Ran: git push origin feature-zephyr-payroll",
    "The tests failed stderr zephyrsecret",
    "The update stopped " + chr(0x2502) + " zephyr ledger export " + chr(0x2502) + " exit 1",
    f"NVIDIA refused the key {SPLIT_NVIDIA}",
    f"OpenRouter refused the key {SPLIT_OPENROUTER}",
    "quillon could not sign in on ZWS-0042",
)
# Never in a report's error text or crash, whatever else the report holds.
PROBE_PRIVATE = (
    "zephyrcorp",
    "zephyr",
    "quasar",
    "billing",
    "ledger",
    "payroll",
    "hunter2",
    "tr0ub4dor",
    "4111",
    "123-45-6789",
    "482913",
    "mtk4njiy",
    "sk_test",
    "dxnlcjpodw50zxiy",
    "admin",
    "db01",
    "quillon",
    "zws-0042",
    "q7abc",
    "a1b2c3d4",
)
# Feedback is the person's own words, sent as typed but for credentials: never a
# key, a password, a token or a user:password; names, numbers, hosts and files they chose to
# type stay.
FEEDBACK_PRIVATE = (
    "hunter2",
    "tr0ub4dor",
    "mtk4njiy",
    "sk_test",
    "dxnlcjpodw50zxiy",
    "q7abc",
    "a1b2c3d4",
)


class ZephyrLedgerError(Exception):
    """A class of the person's own: its name is never a crash type."""


def test_the_probe_leaves_nothing_private_in_a_report(tmp_path, monkeypatch):
    """Every input the remove-list leaked, recorded as MinniCode records them (the event log
    and crash files) and typed as feedback: the built report holds none of it."""
    from minni_code.core import crashreport

    for name in ("QuasarBilling", "zephyr-payroll"):
        (tmp_path / name).mkdir()
    monkeypatch.setattr(reports.getpass, "getuser", lambda: "quillon")
    monkeypatch.setattr(reports.platform, "node", lambda: "ZWS-0042")
    for exc in (
        ValueError("could not parse the zephyr payroll ledger for QuasarBilling admin"),
        ZephyrLedgerError("ledger zephyr hunter2"),
        KeyError("Qu" + chr(0x430) + "sarBilling"),
    ):
        crashreport.write(_raise(exc), user_home_dir())
    roots = [str(tmp_path / "QuasarBilling"), str(tmp_path / "zephyr-payroll")]
    log = user_home_dir() / "logs" / eventlog.FILE_NAME
    # In two halves, so no line is left out by the cap of 20 and every one is checked.
    half = len(PROBE) // 2
    for part in (PROBE[:half], PROBE[half:]):
        log.unlink(missing_ok=True)
        for message in part:
            eventlog.record("error", message)
        report = reports.build(" ; ".join(part), roots=roots)
        server_takes(report)
        assert len(report["error_lines"]) < reports.MAX_LINES
        shown = {k: report[k] for k in ("crash_types", "error_lines", "crash", "feedback")}
        print("\n" + reports.body(shown))
        said = reports.body({k: report[k] for k in ("crash_types", "error_lines", "crash")})
        for word in PROBE_PRIVATE:
            assert word not in said.lower(), word
        feedback = report["feedback"].lower()
        for word in FEEDBACK_PRIVATE:
            assert word not in feedback, word
        assert "ZephyrLedgerError" not in report["crash_types"]
    assert "zephyr secret" in feedback and "could not sign in" in feedback
    assert "zephyrcorp.com" in feedback and "quillon" in feedback


def _case_test_an_error_keeps_only_minnicodes_own_vocabulary(message, expected):
    assert _error_text(message) == expected


def test_an_error_keeps_only_minnicodes_own_vocabulary():
    each_case(
        _case_test_an_error_keeps_only_minnicodes_own_vocabulary,
        "message,expected",
        [
            ("QuasarBillingService failed to build", f"{reports.ELIDED} failed to build"),
            ("Quasar Billing could not start", f"{reports.ELIDED} could not start"),
            ("Qu" + chr(0x430) + "sar could not start", f"{reports.ELIDED} could not start"),
            ("feature-zephyr-payroll could not start", f"feature-{reports.ELIDED} could not start"),
            ("Run `minnicode login` in a terminal", "Run `minnicode login` in a terminal"),
            ("See `/memory apply --write` first", "See `/memory apply --write` first"),
            (
                "Could not reach minniai.com (503) on 0.17.2",
                "Could not reach minniai.com (503) on 0.17.2",
            ),
            ("httpx.ReadTimeout after 120 s", "httpx.ReadTimeout after 120 s"),
            (
                "FileNotFoundError: [Errno 2] No such file or directory",
                "FileNotFoundError: [Errno 2] No such file or directory",
            ),
            (
                "Open /settings, AGENTS.md and .minnicode.json",
                "Open /settings, AGENTS.md and .minnicode.json",
            ),
            # "users" was a word of a regular expression only, not of a message (it is no word now).
            ("MinniCode's sessions' files stay", "MinniCode's sessions' files stay"),
            ("code 482913 and 1234", "code <number> and 1234"),
            ("zephyr ledger payroll failed", f"{reports.ELIDED} failed"),
        ],
        autouse=("_no_network",),
    )


def _case_test_an_output_marker_or_a_curly_quote_cuts_the_rest(message):
    assert "zephyr" not in reports.own_words(message)
    assert reports.own_words(message).endswith(reports.LEFT_OUT)


def test_an_output_marker_or_a_curly_quote_cuts_the_rest():
    each_case(
        _case_test_an_output_marker_or_a_curly_quote_cuts_the_rest,
        "message",
        [
            "The model replied: zephyr",
            "The model said: zephyr",
            "Ran: git push zephyr",
            "Tests failed stderr zephyr",
            "Tests failed stdout: zephyr",
            "Update stopped " + chr(0x2502) + " zephyr",
            "Update stopped " + chr(0xA6) + " zephyr",
            "Update stopped " + chr(0x2014) + " zephyr",
            "No server named " + L_QUOTE + "zephyr payroll" + R_QUOTE,
            "No server named " + chr(0xAB) + "zephyr payroll" + chr(0xBB),
        ],
        autouse=("_no_network",),
    )


def _case_test_feedback_loses_credentials_numbers_hosts_and_dotted_names(text, gone, kept):
    names = reports.Scrubber(projects=("QuasarBilling",))
    out = reports.scrub(text, 2000, names)
    for word in gone:
        assert word.lower() not in out.lower(), out
    for word in kept:
        assert word in out, out


def test_feedback_loses_credentials_numbers_hosts_and_dotted_names():
    each_case(
        _case_test_feedback_loses_credentials_numbers_hosts_and_dotted_names,
        "text,gone,kept",
        [
            ("login --password hunter2xyz now", ["hunter2xyz"], ["--password [redacted] now"]),
            ("password Tr0ub4dor&3xQ9!zR2#", ["Tr0ub4dor"], ["password [redacted]"]),
            ("my password is hunter2", ["hunter2"], ["password is [redacted]"]),
            ("DB_PASSWORD=hunter2 api_key: abc123", ["hunter2", "abc123"], ["[redacted]"]),
            ("the token was revoked and the pin it", [], ["the token was revoked and the pin it"]),
            (
                "Authorization: Basic dXNlcjpodW50ZXIy",
                ["dXNlcjpodW50ZXIy"],
                ["Authorization: [redacted]"],
            ),
            ("Basic authentication failed", [], ["Basic authentication failed"]),
            (
                "reach admin:Hunter2pw@db01 now",
                ["admin", "Hunter2pw", "db01"],
                ["reach <remote> now"],
            ),
            (f"token {DISCORD}", ["MTk4"], []),
            (f"stripe {STRIPE}", ["sk_test"], ["stripe [redacted]"]),
            ("card 4111 1111 1111 1111, ssn 123-45-6789", ["4111", "6789"], ["card <number>"]),
            (
                "code 482913 on 2026-11-25 at 12:30",
                ["482913", "2026"],
                ["<number> on <date> at 12:30"],
            ),
            (
                "db01.zephyrcorp.internal and zephyrcorp.com",
                ["zephyrcorp", "db01"],
                ["<host> and <host>"],
            ),
            ("minniai.com and openrouter.ai answered", [], ["minniai.com and openrouter.ai"]),
            (
                "read Zephyr.config and .zephyrrc and .env",
                ["zephyr"],
                ["<path> and <path> and .env"],
            ),
            ("httpx.ReadTimeout and e.g. this", [], ["httpx.ReadTimeout and e.g. this"]),
            ("Qu" + chr(0x430) + "sarBilling here", ["sarbilling"], [f"{reports.ELIDED} here"]),
            ("Quasar" + chr(0xAD) + "Bill" + chr(0x180E) + "ing", ["bill"], ["<project>"]),
            (
                "\N{KATAKANA LETTER BO}\N{KATAKANA LETTER TA}\N{KATAKANA LETTER N}"
                "\N{HIRAGANA LETTER GA}\N{CJK UNIFIED IDEOGRAPH-898B} "
                "caf\N{LATIN SMALL LETTER E WITH ACUTE}",
                [reports.ELIDED],
                ["\N{HIRAGANA LETTER GA}\N{CJK UNIFIED IDEOGRAPH-898B} caf"],
            ),
        ],
        autouse=("_no_network",),
    )


def _case_test_a_project_name_is_taken_out_in_any_case_or_spacing(text):
    out = reports.scrub(text, 500, reports.Scrubber(projects=("QuasarBilling",)))
    assert out == "<project> broke"


def test_a_project_name_is_taken_out_in_any_case_or_spacing():
    each_case(
        _case_test_a_project_name_is_taken_out_in_any_case_or_spacing,
        "text",
        [
            "QuasarBilling broke",
            "quasarbilling broke",
            "Quasar Billing broke",
            "quasar_billing broke",
            "quasar-billing broke",
            "Quasar.Billing broke",
            "QuasarBillingService broke",
            "quasar_billing_v2 broke",
        ],
        autouse=("_no_network",),
    )


def test_a_project_name_is_not_taken_out_of_a_longer_lowercase_word():
    out = reports.scrub("mycoolapps and mycoolapp-v2", 500, NAMES)
    assert out == "mycoolapps and <project>-v2"


NUMBERS = [
    ("4111.1111.1111.1111", "<number>"),
    ("4111/1111/1111/1111", "<number>"),
    ("555.123.4567", "<number>"),
    ("123.45.6789", "<number>"),
    ("12.04.1990", "<date>"),
    ("12/04/1990", "<date>"),
    ("1990-04-12", "<date>"),
    ("+1 (555) 123-4567", "<number>"),
    ("(555) 123 4567", "<number>"),
    ("4111  1111  1111  1111", "<number>"),
    ("4111 - 1111 - 1111 - 1111", "<number>"),
    ("123 - 45 - 6789", "<number>"),
]


def _case_test_a_number_or_a_date_in_any_spelling_is_taken_out(number, placeholder):
    digits = re.sub(r"\D", "", number)
    feedback = reports.scrub(f"it took {number} today", 2000, NAMES)
    error = _error_text(f"The form took {number} today")
    assert feedback == f"it took {placeholder} today"
    assert error == f"The form took {placeholder} today"
    for text in (feedback, error):
        assert not re.search(r"\d{3}", text), text
        assert digits[-4:] not in text


def test_a_number_or_a_date_in_any_spelling_is_taken_out():
    each_case(
        _case_test_a_number_or_a_date_in_any_spelling_is_taken_out,
        "number,placeholder",
        NUMBERS,
        autouse=("_no_network",),
    )


def _case_test_versions_times_http_codes_errnos_and_small_numbers_stay(text):
    assert reports.scrub(text, 500, NAMES) == text
    assert _error_text(text) == text


def test_versions_times_http_codes_errnos_and_small_numbers_stay():
    each_case(
        _case_test_versions_times_http_codes_errnos_and_small_numbers_stay,
        "text",
        [
            "MinniCode 0.17.2 on Python 3.13.0",
            "at 12:30:45, HTTP 503 after 120 s",
            "FileNotFoundError: [Errno 2] No such file or directory",
            "retried 3 times in 2026",
            "port 8080 and 1/3 done",
        ],
        autouse=("_no_network",),
    )


def test_a_date_or_a_long_dotted_number_is_never_a_version():
    assert reports._version("0.17.2") and reports._version("3.13.0")
    for token in ("12.04.1990", "4111.1111.1111.1111", "1990.04.12", "123.45.6789"):
        assert not reports._version(token), token


def _case_test_a_password_after_the_word_is_redacted(text, secret):
    for out in (reports.scrub(text, 2000, NAMES), _error_text(text)):
        assert "[redacted]" in out, out
        for word in secret.lower().split():
            assert word not in out.lower(), out


def test_a_password_after_the_word_is_redacted():
    each_case(
        _case_test_a_password_after_the_word_is_redacted,
        "text,secret",
        [
            ("my password is welcome", "welcome"),
            ("password master", "master"),
            ("password: correct horse battery staple", "correct horse battery staple"),
            ("pw hunter22", "hunter22"),
            ("pass is hunter22", "hunter22"),
            ("pass: hunter22", "hunter22"),
            ("passcode 4821", "4821"),
            ("user admin pass Summer2026!", "Summer2026"),
            ("password was hunter22", "hunter22"),
            ("PASSWORD=welcome home", "welcome"),
            ("passphrase: open sesame, then", "sesame"),
        ],
        autouse=("_no_network",),
    )


def test_the_clause_after_a_password_ends_at_its_punctuation():
    out = reports.scrub("password: correct horse battery staple, then it broke", 2000, NAMES)
    # decisions.redact, run after, takes the comma with the value it redacts.
    assert out == "password: [redacted] then it broke"
    out = reports.scrub("my password is welcome home. Then it broke", 2000, NAMES)
    assert out == "my password is [redacted]. Then it broke"


def _case_test_minnicodes_own_messages_about_passwords_stay_readable(message):
    assert "[redacted]" not in reports.scrub(message, 500, NAMES), message
    assert "[redacted]" not in _error_text(message), message


def test_minnicodes_own_messages_about_passwords_stay_readable():
    each_case(
        _case_test_minnicodes_own_messages_about_passwords_stay_readable,
        "message",
        [
            "the password field is empty",
            "password reset",
            "The password needs at least 11 characters.",
            "The password is too long (at most 72 bytes).",
            "Resetting a password by email is not available yet.",
            "Password changed. Every other computer signed in to this account is signed out.",
            "Wrong email or password.",
            "MinniCode never sees your Google password.",
            "A password goes only to minniai.com. MinniCode never keeps it.",
            "Create an account asks for the password twice and they differed.",
            "5 wrong passwords in a row lock the account for 15 minutes.",
            "Tool error: a proposal cannot carry text that looks like a key, a password or a token.",  # noqa: E501
            "url must not carry a user name or password; put a token in headers",
            "Refused: that field takes a password, card number, CVV, SSN or one-time code",
            "My password stopped working after I used Google",
            "Forgot password",
            "tests pass on 3.13 and pass --yes",
        ],
        autouse=("_no_network",),
    )


def _case_test_a_name_in_angle_brackets_is_taken_out(text, expected):
    names = reports.Scrubber(
        projects=("NebulaPay", "orionfield-ops"), users=("tbalwin",), computer="TBW-LAPTOP7"
    )
    assert reports.scrub(text, 2000, names) == expected


def test_a_name_in_angle_brackets_is_taken_out():
    each_case(
        _case_test_a_name_in_angle_brackets_is_taken_out,
        "text,expected",
        [
            ("<NebulaPay> broke", "<<project>> broke"),
            ("NebulaPay> broke", "<project>> broke"),
            ("<orionfield-ops> broke", "<<project>> broke"),
            ("In [3]: NebulaPay>", "In [3]: <project>>"),
            ("<tbalwin> broke", "<<user>> broke"),
            ("<TBW-LAPTOP7> broke", "<<computer>> broke"),
            ("<invoice.py> and <db01.corp.internal>", "<<path>> and <<host>>"),
            ("<admin:pw@db01>", "<<remote>>"),
        ],
        autouse=("_no_network",),
    )


def test_a_placeholder_is_never_taken_for_a_name():
    names = reports.Scrubber(projects=("path", "project", "redacted"), users=("user",))
    out = reports.scrub("a path to <url> and project at /a/b by user, [redacted]", 500, names)
    assert out == "a <project> to <url> and <project> at <path> by <user>, [redacted]"
    sentinel = reports._KEEP + chr(0xE000)
    assert reports.scrub(f"x{sentinel}y", 500, names) == "x" + chr(0xE000) + "y"


def test_the_last_reviews_inputs_leave_nothing_private_in_a_built_report(tmp_path, monkeypatch):
    """Every input the last review found, recorded as MinniCode records them (the event log and
    a crash file) and typed as feedback: the report that would be sent holds none of it."""
    for name in ("NebulaPay", "orionfield-ops"):
        (tmp_path / name).mkdir()
    monkeypatch.setattr(reports.getpass, "getuser", lambda: "tbalwin")
    monkeypatch.setattr(reports.platform, "node", lambda: "TBW-LAPTOP7")
    _forged(
        user_home_dir(),
        "could not start\n"
        f'  File "{PACKAGE / "engine" / "agent.py"}", line 9, in NebulaPay_tbalwin\n'
        '  File "minni_code/grace_hopper_payroll.py", line 4, in build',
    )
    said = [n for n, _ in NUMBERS] + [
        "my password is welcome",
        "password: correct horse battery staple",
        "pw hunter22",
        "user admin pass Summer2026!",
    ]
    for text in said:
        eventlog.record("error", f"The form took {text}")
    feedback = " ; ".join(said + ["<NebulaPay>", "<orionfield-ops> on <TBW-LAPTOP7> as <tbalwin>"])
    roots = [str(tmp_path / "NebulaPay"), str(tmp_path / "orionfield-ops")]
    report = reports.build(feedback, roots=roots)
    server_takes(report)
    shown = {k: report[k] for k in ("error_lines", "crash", "feedback")}
    print("\n" + reports.body(shown))
    text = reports.body(report).lower()
    # The report's own id is random and can hold any four of the digits looked for below.
    filled = {k: v for k, v in report.items() if k not in ("feedback", "report_id")}
    filled = reports.body(filled).lower()
    for word in ("nebulapay", "orionfield", "tbalwin", "tbw-laptop7", "grace", "payroll"):
        assert word not in filled, word
    for word in ("4111", "4567", "6789", "1990", "12.04", "12/04"):
        assert word not in filled, word
    # The passwords are gone from the feedback too; the names the person typed stay (A).
    for word in ("welcome", "correct horse", "hunter22", "summer2026"):
        assert word not in text, word
    assert "nebulapay" in report["feedback"].lower()
    assert report["crash"][0]["frames"] == []


def test_a_spaced_project_folder_is_one_path():
    names = reports.Scrubber(projects=("zephyr-payroll",))
    assert reports.scrub(r"open C:\Zephyr Payroll Data now", 500, names) == "open <path> Data now"
    assert reports.scrub(r"open C:\Users\x\zephyr_payroll\a.py", 500, names) == "open <path>"


def test_a_user_module_named_like_python_s_own_never_names_a_crash(tmp_path, monkeypatch):
    """A project's own tabnanny.py (on sys.path when MinniCode runs from its folder) is not
    Python's: its exception classes are never a crash type."""
    path = tmp_path / "tabnanny.py"
    path.write_text("class QuasarLedgerError(Exception):\n    pass\n", encoding="utf-8")
    spec = importlib.util.spec_from_file_location("tabnanny", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setitem(sys.modules, "tabnanny", module)
    monkeypatch.syspath_prepend(str(tmp_path))
    known = reports._exception_names()
    assert "QuasarLedgerError" not in known
    assert reports.crash_type("QuasarLedgerError", known) == reports.UNKNOWN_TYPE
    assert reports.crash_type("tabnanny.QuasarLedgerError", known) == reports.UNKNOWN_TYPE
    assert {"JSONDecodeError", "ReadTimeout", "ValueError"} <= known
    assert reports._trusted(json, reports._trusted_dirs())
    assert not reports._trusted(module, reports._trusted_dirs())


def test_a_library_reached_through_a_link_is_still_python_s_own(tmp_path, monkeypatch):
    """Homebrew's Python names its library through a link and loads modules from the folder
    behind it, so every crash of Python's own was reported as UnknownError."""
    import sysconfig

    (tmp_path / "Cellar" / "lib").mkdir(parents=True)
    link = tmp_path / "opt"
    try:
        link.symlink_to(tmp_path / "Cellar", target_is_directory=True)
    except OSError:
        pytest.skip("this account cannot make links")
    monkeypatch.setattr(sysconfig, "get_paths", lambda: {"stdlib": str(link / "lib")})
    dirs = reports._trusted_dirs()
    real = os.path.realpath(str(tmp_path / "Cellar" / "lib"))
    for folder in (real, str(link / "lib")):
        module = types.SimpleNamespace(__file__=os.path.join(folder, "json.py"))
        assert reports._trusted(module, dirs)
    outside = types.SimpleNamespace(__file__=str(tmp_path / "project" / "json.py"))
    assert not reports._trusted(outside, dirs)


# --- the preview is the payload ---------------------------------------------------------


def test_python_and_the_page_render_a_report_to_the_same_text():
    shown = reports.without(GOLDEN["report"], GOLDEN["leave_lines"], GOLDEN["leave_crashes"])
    assert reports.body(shown) == "\n".join(GOLDEN["lines"])


def test_leaving_out_takes_only_those_lines():
    report = _report()
    out = reports.without(report, [0], [0])
    assert [line["kind"] for line in out["error_lines"]] == ["update"]
    assert out["crash"] == [] and out["crash_types"] == report["crash_types"]
    assert report["crash"]  # the report itself is unchanged


class FakeReader:
    """The app's card: answers the preview with what the test says, as the page would."""

    remote = True

    def __init__(self, send=True, lines=(), crashes=(), text=None):
        self.answer = dict(send=send, lines=list(lines), crashes=list(crashes), text=text)
        self.previews: list = []

    def can_choose(self):
        return False

    def report_preview(self, preview):
        self.previews.append(preview)
        shown = json.loads(preview["text"])
        text = self.answer["text"]
        if text is None:
            text = reports.body(
                reports.without(shown, self.answer["lines"], self.answer["crashes"])
            )
        return {
            "type": "report_answer",
            "id": "p1",
            "send": self.answer["send"],
            "leave_lines": self.answer["lines"],
            "leave_crashes": self.answer["crashes"],
            "text": text,
        }


def _with_lines():
    for n in range(3):
        eventlog.record("error", f"Update number {n} went wrong")


def test_the_app_sends_exactly_the_bytes_its_card_showed(minni):
    reports.set_allowed(True)
    _with_lines()
    minni.answers += [(201, ISSUED), (201, CREATED)]
    reader = FakeReader(lines=[1])
    set_active_reader(reader)
    outcome = reports.offer(_console(), feedback="It hung")
    assert outcome is not None and outcome.ok
    shown = json.loads(reader.previews[0]["text"])
    assert len(shown["error_lines"]) == 3
    sent = minni.posted()[0].content
    assert sent == reports.body(reports.without(shown, [1], [])).encode("utf-8")
    assert b"Update number 1" not in sent and b"Update number 2" in sent
    assert reader.previews[0]["account"] is None
    assert reader.previews[0]["note"] == reports.FEEDBACK_NOTE


def test_a_card_that_shows_other_text_sends_nothing(minni):
    reports.set_allowed(True)
    _with_lines()
    reader = FakeReader(text='{"schema": 1}')
    set_active_reader(reader)
    console = _console()
    outcome = reports.offer(console, feedback="x")
    assert outcome is not None and not outcome.ok and outcome.text == reports.CHANGED
    assert minni.seen == [] and reports.CHANGED in _said(console)


def test_dont_send_on_the_card_sends_nothing(minni):
    reports.set_allowed(True)
    set_active_reader(FakeReader(send=False))
    console = _console()
    assert reports.offer(console, feedback="x") is None
    assert minni.seen == [] and reports.NOT_SENT in _said(console)


def test_the_terminal_prints_the_report_and_sends_it_only_after_a_typed_send(minni, typed):
    reports.set_allowed(True)
    for n in range(2):
        eventlog.record("error", f"Update number {n} went wrong")
    minni.answers += [(201, ISSUED), (201, CREATED)]
    console = _console()
    typed["answers"] += ["l", "1", "s", "send"]
    outcome = reports.offer(console, feedback="Hello Minni")
    assert outcome.ok
    printed = console.file.getvalue()
    assert "exactly as it would be sent to minniai.com" in printed
    assert " ".join(reports.FEEDBACK_NOTE.split()) in " ".join(printed.split())
    sent = minni.posted()[0].content.decode("utf-8")
    assert sent in printed  # the second printing, after Leave out, is what went
    assert "Update number 1" in sent and "Update number 0" not in sent
    assert typed["prompts"][-1] == reports.CONFIRM


def test_the_terminal_shows_the_feedback_note_only_with_feedback(minni, typed):
    reports.set_allowed(True)
    _with_lines()  # an empty report is never shown
    typed["answers"] += ["d"]
    console = _console()
    reports.offer(console, feedback="")
    assert "exactly as it would be sent to minniai.com" in console.file.getvalue()
    assert "Your feedback is sent as you typed it" not in console.file.getvalue()


def _case_test_the_terminal_sends_nothing_without_send_and_the_typed_word(minni, typed, answers):
    reports.set_allowed(True)
    typed["answers"] += answers
    console = _console()
    assert reports.offer(console, feedback="x") is None
    assert minni.seen == [] and reports.NOT_SENT in _said(console)


def test_the_terminal_sends_nothing_without_send_and_the_typed_word(minni, typed):
    each_case(
        _case_test_the_terminal_sends_nothing_without_send_and_the_typed_word,
        "answers",
        [["d"], ["s", "yes"], ["s", ""], []],
        minni=minni,
        typed=typed,
        autouse=("_no_network",),
    )


def test_feedback_is_asked_for_when_none_was_given(minni, typed):
    reports.set_allowed(True)
    typed["answers"] += ["d"]
    asked = []
    reports.offer(_console(), ask_text=lambda p: asked.append(p) or "the button is hidden")
    assert asked == [reports.FEEDBACK_ASK]
    assert minni.seen == []


def test_closing_the_feedback_question_sends_nothing(minni, typed):
    reports.set_allowed(True)
    console = _console()
    assert reports.offer(console, ask_text=lambda p: None) is None
    assert typed["prompts"] == [] and minni.seen == [] and reports.NOT_SENT in _said(console)


# --- the permission ---------------------------------------------------------------------


def test_off_asks_once_a_session_and_not_now_sends_nothing(minni, typed):
    console, cfg = _console(), SimpleNamespace()
    typed["answers"] += ["n"]
    assert reports.offer(console, cfg, AutoApprove(), feedback="x") is None
    assert reports.offer(console, cfg, AutoApprove(), feedback="x") is None
    assert [p for p in typed["prompts"] if reports.ASK in p] == [f"{reports.ASK} [y/N] "]
    assert not reports.allowed() and minni.seen == []
    assert "asked again in a later session" in _said(console)


def test_yes_saves_the_permission_for_every_session(minni, typed):
    typed["answers"] += ["y", "d"]
    reports.offer(_console(), SimpleNamespace(), AutoApprove(), feedback="x")
    assert reports.allowed()
    assert json.loads(config_module.USER_CONFIG_PATH.read_text())[reports.SETTING] is True
    assert reports.SETTING in config_module.USER_ONLY_KEYS


def _case_test_a_one_shot_run_never_asks_and_never_sends(minni, typed, flag):
    reports.set_allowed(True)
    auto = AutoApprove()
    setattr(auto, flag, True)
    console = _console()
    assert reports.offer(console, SimpleNamespace(), auto, feedback="x") is None
    assert typed["prompts"] == [] and minni.seen == []
    assert reports.UNWATCHED in _said(console)


def test_a_one_shot_run_never_asks_and_never_sends(minni, typed):
    each_case(
        _case_test_a_one_shot_run_never_asks_and_never_sends,
        "flag",
        ["one_shot", "non_interactive"],
        minni=minni,
        typed=typed,
        autouse=("_no_network",),
    )


def test_a_child_agent_or_a_run_never_sends(minni, monkeypatch):
    reports.set_allowed(True)
    for name in (child_env.CHILD, "MINNI_RUN_PARENT"):
        monkeypatch.setenv(name, "1")
        assert reports.offer(_console(), feedback="x") is None
        assert reports.send("{}").text == reports.CHILD
        monkeypatch.delenv(name)
    assert minni.seen == []


def test_send_with_the_permission_off_sends_nothing(minni):
    assert reports.send(reports.body(_report())).text == reports.OFF
    assert minni.seen == []


def test_no_model_tool_can_send_a_report():
    from minni_code.tools import EXECUTORS
    from minni_code.tools.schemas import TOOL_SCHEMAS

    names = {s["function"]["name"] if "function" in s else s["name"] for s in TOOL_SCHEMAS}
    assert not any("report" in n for n in names | set(EXECUTORS))


# --- the host, the headers and the token ------------------------------------------------


def test_one_constant_host_and_only_a_checkout_may_point_at_this_computer(monkeypatch):
    assert reports.base_url() == "https://minniai.com/api/v1/reports"
    monkeypatch.setenv(account.URL_ENV, "http://127.0.0.1:8081")
    assert reports.base_url() == "http://127.0.0.1:8081/api/v1/reports"
    for other in ("https://evil.example", "http://10.0.0.5:80", "http://127.0.0.1.evil.example"):
        monkeypatch.setenv(account.URL_ENV, other)
        assert reports.base_url() == "https://minniai.com/api/v1/reports"
    monkeypatch.setenv(account.URL_ENV, "http://localhost:8081")
    monkeypatch.setattr(account, "_source", lambda: False)  # the exe and the wheel
    assert reports.base_url() == "https://minniai.com/api/v1/reports"


def test_a_token_is_asked_for_once_kept_in_the_store_and_reused(minni, monkeypatch):
    monkeypatch.setenv("MINNI_NVIDIA_API_KEY", NVIDIA)
    reports.set_allowed(True)
    minni.answers += [(201, ISSUED), (201, CREATED), (201, {**CREATED, "report_id": RID})]
    text = reports.body(_report())
    assert reports.send(text).ok
    assert account._store().get(reports.TOKEN_KEY) == TOKEN
    assert reports.send(text).ok
    assert minni.paths() == [
        "POST /api/v1/reports/token",
        "POST /api/v1/reports",
        "POST /api/v1/reports",
    ]
    for request in minni.seen:
        assert request.headers["user-agent"] == f"MinniCode/{__version__}"
        assert "authorization" not in request.headers
        assert NVIDIA not in str(request.headers) and NVIDIA.encode() not in request.content
    token_request, report_request = minni.seen[0], minni.seen[1]
    assert token_request.content == b"" and "x-report-token" not in token_request.headers
    assert report_request.headers["x-report-token"] == TOKEN
    assert report_request.headers["content-type"] == "application/json"


def test_an_unknown_token_is_renewed_once(minni):
    reports.set_allowed(True)
    account._store().put(reports.TOKEN_KEY, TOKEN)
    not_issued = {
        "detail": "this computer's report token is not one Minni gave out; ask for a new one"
    }
    minni.answers += [(401, not_issued), (201, {**ISSUED, "token": TOKEN_2}), (201, CREATED)]
    assert reports.send(reports.body(_report())).ok
    assert minni.seen[2].headers["x-report-token"] == TOKEN_2
    assert account._store().get(reports.TOKEN_KEY) == TOKEN_2


def test_a_renewed_token_refused_again_is_not_tried_a_third_time(minni):
    reports.set_allowed(True)
    account._store().put(reports.TOKEN_KEY, TOKEN)
    not_issued = {
        "detail": "this computer's report token is not one Minni gave out; ask for a new one"
    }
    minni.answers += [(401, not_issued), (201, {**ISSUED, "token": TOKEN_2}), (401, not_issued)]
    outcome = reports.send(reports.body(_report()))
    assert outcome.text == reports.TOKEN_REFUSED and len(minni.seen) == 3


def test_signed_in_a_report_carries_the_accounts_access_token(minni):
    reports.set_allowed(True)
    _sign_in()
    fresh = {
        "access_token": "acc-1",
        "refresh_token": "r2",
        "expires_in": 900,
        "email": "dev@example.com",
    }
    minni.answers += [(200, fresh), (201, ISSUED), (201, CREATED)]
    assert reports.send(reports.body(_report())).ok
    assert minni.paths()[0] == "POST /api/v1/account/refresh"
    assert minni.seen[1].headers["authorization"] == "Bearer acc-1"
    assert minni.seen[2].headers["authorization"] == "Bearer acc-1"
    assert account.saved()["refresh_token"] == "r2"  # the renewal is kept, the access token not
    assert "acc-1" not in json.dumps(account.saved())


def test_the_card_names_the_account_a_report_goes_as(minni):
    reports.set_allowed(True)
    _sign_in("me@example.com")
    reader = FakeReader(send=False)
    set_active_reader(reader)
    reports.offer(_console(), feedback="x")
    assert reader.previews[0]["account"] == "me@example.com"


def test_a_sign_in_minniai_refuses_sends_nothing(minni):
    reports.set_allowed(True)
    _sign_in()
    minni.answers += [(401, {"detail": "sign in again"})]
    assert reports.send(reports.body(_report())).text == reports.SIGNED_OUT
    assert minni.posted() == []


# --- every answer -----------------------------------------------------------------------


def test_a_report_taken_is_said_with_its_id_and_date_and_kept_here(minni):
    reports.set_allowed(True)
    minni.answers += [(201, ISSUED), (201, CREATED)]
    text = reports.body(_report())
    outcome = reports.send(text)
    assert outcome.ok and outcome.report_id == RID
    assert RID in outcome.text and "2027-02-23" in outcome.text
    copy = json.loads((user_home_dir() / "reports" / f"{RID}.json").read_text("utf-8"))
    assert copy["report"] == json.loads(text) and copy["delete_after"] == CREATED["delete_after"]
    assert [c["report_id"] for c in reports.copies()] == [RID]
    assert reports.delete_copies() == 1 and reports.copies() == []


def test_the_same_report_again_is_answered_200_as_the_first(minni):
    reports.set_allowed(True)
    account._store().put(reports.TOKEN_KEY, TOKEN)
    minni.answers += [(200, CREATED)]
    assert reports.send(reports.body(_report())).ok


def _case_test_every_refusal_is_said_plainly_and_nothing_is_kept(minni, status, data, said):
    reports.set_allowed(True)
    account._store().put(reports.TOKEN_KEY, TOKEN)
    minni.answers += [(status, data)]
    outcome = reports.send(reports.body(_report()))
    assert not outcome.ok and said in outcome.text
    assert len(minni.seen) == 1  # no retry
    assert not (user_home_dir() / "reports").exists()  # no queue, no copy
    events = [e for e in eventlog.recent() if e["kind"].startswith("report_")]
    assert events[-1]["kind"] == "report_refused" and events[-1]["message"] == ""
    assert events[-1]["status"] == status


def test_every_refusal_is_said_plainly_and_nothing_is_kept(minni):
    each_case(
        _case_test_every_refusal_is_said_plainly_and_nothing_is_kept,
        "status,data,said",
        [
            (503, {"detail": "Reports are not available yet."}, reports.NOT_YET),
            (503, {"detail": "Reports are not available right now."}, reports.NOT_NOW_503),
            (413, {"detail": "a report is at most 32768 bytes"}, reports.TOO_BIG),
            (
                422,
                {
                    "detail": "the report does not match schema 1: feedback: String should have at "
                    "most 2000 characters"
                },
                "Minni refused the report: the report does not match schema 1: feedback:",
            ),
            (422, {"detail": "version: not a MinniCode version Minni released"}, "version: not a"),
            (
                429,
                {"detail": "too many reports from here today, try again tomorrow"},
                "Try again later",
            ),
            (401, {"detail": "this computer's report token is revoked"}, reports.TOKEN_REFUSED),
            (500, {}, "minniai.com answered 500"),
        ],
        minni=minni,
        autouse=("_no_network",),
    )


def test_reports_not_available_yet_on_the_token_route_says_so(minni):
    reports.set_allowed(True)
    minni.answers += [(503, {"detail": "Reports are not available yet."})]
    outcome = reports.send(reports.body(_report()))
    assert outcome.text == reports.NOT_YET and minni.paths() == ["POST /api/v1/reports/token"]


def _files() -> set:
    """Every file in MinniCode's home but its event log."""
    home = user_home_dir()
    return {p for p in home.rglob("*") if p.is_file() and p.parent != home / "logs"}


def test_no_answer_sends_nothing_keeps_nothing_and_does_not_try_again(minni):
    reports.set_allowed(True)
    account._store().put(reports.TOKEN_KEY, TOKEN)
    minni.answers += [(0, httpx.ConnectError("no route"))]
    before = _files()
    outcome = reports.send(reports.body(_report()))
    assert outcome.text == reports.OFFLINE and len(minni.seen) == 1
    assert not (user_home_dir() / "reports").exists()
    assert _files() == before


def test_the_event_log_records_a_send_without_its_content(minni):
    reports.set_allowed(True)
    minni.answers += [(201, ISSUED), (201, CREATED)]
    reports.send(reports.body(_report(feedback="secret words here")))
    sent = [e for e in eventlog.recent() if e["kind"] == "report_sent"]
    assert sent and set(sent[-1]) == {"at", "v", "kind", "message", "status"}
    assert sent[-1]["message"] == "" and "secret words" not in json.dumps(eventlog.recent())


def test_a_report_too_big_is_refused_before_anything_is_sent(minni):
    reports.set_allowed(True)
    assert reports.send("x" * (reports.MAX_BODY_BYTES + 1)).text == reports.TOO_BIG
    assert minni.seen == []


# --- the person's own reports -----------------------------------------------------------


def test_listing_and_deleting_use_the_token_and_say_what_minni_answered(minni):
    assert reports.list_sent().text == reports.NONE_SENT and minni.seen == []
    account._store().put(reports.TOKEN_KEY, TOKEN)
    minni.answers += [
        (200, {"reports": [{**CREATED, "signed_in": False, "feedback": "x"}], "more": True}),
        (204, None),
        (404, {"detail": "no such report"}),
        (204, None),
        (503, {"detail": "Reports are not available yet."}),
    ]
    found = reports.list_sent()
    assert found.ok and found.reports == [
        {k: CREATED[k] for k in ("report_id", "received_at", "delete_after")}
    ]
    assert "1 report of yours" in found.text and "Older ones" in found.text
    assert reports.delete_sent(RID).text == reports.DELETED_ONE.format(id=RID)
    assert reports.delete_sent(RID).text == reports.NO_SUCH
    assert reports.delete_sent(None).text == reports.DELETED_ALL
    assert reports.list_sent().text == reports.NOT_YET
    assert minni.paths() == [
        "GET /api/v1/reports",
        f"DELETE /api/v1/reports/{RID}",
        f"DELETE /api/v1/reports/{RID}",
        "DELETE /api/v1/reports",
        "GET /api/v1/reports",
    ]
    assert all(r.headers["x-report-token"] == TOKEN for r in minni.seen)


def test_a_made_up_report_id_is_never_sent(minni):
    account._store().put(reports.TOKEN_KEY, TOKEN)
    assert reports.delete_sent("../../etc").text == reports.NO_SUCH and minni.seen == []


# --- Settings ---------------------------------------------------------------------------


def _state():
    cfg = SimpleNamespace(root=str(user_home_dir()))
    return SimpleNamespace(cfg=cfg, console=_console(), auto=AutoApprove())


def test_the_permission_row_turns_it_on_and_off():
    state = _state()
    settings._set_helper_reports(state, lambda *a: True, lambda *a: None)
    assert reports.allowed()
    settings._set_helper_reports(state, lambda *a: False, lambda *a: None)
    assert not reports.allowed()
    assert settings.ROW_SCOPE["helper_sends_reports"] == "shared"
    assert settings.ROW_SCOPE["reports"] == "shared"


def test_the_reports_row_lists_and_deletes_one(minni):
    account._store().put(reports.TOKEN_KEY, TOKEN)
    minni.answers += [(200, {"reports": [CREATED], "more": False}), (204, None)]
    picks = iter(["list", RID, "delete"])
    state = _state()
    settings._set_reports(state, lambda *a: next(picks), lambda *a: None)
    assert minni.paths()[-1] == f"DELETE /api/v1/reports/{RID}"
    assert reports.DELETED_ONE.format(id=RID) in _said(state.console)


def test_the_reports_row_sends_one_through_the_same_preview(minni, typed):
    minni.answers += [(201, ISSUED), (201, CREATED)]
    picks = iter(["send", True])  # Send a report now; Yes to the permission
    typed["answers"] += ["s", "send"]
    state = _state()
    settings._set_reports(state, lambda *a: next(picks), lambda *a: "from settings")
    assert reports.allowed()
    assert json.loads(minni.posted()[0].content)["feedback"] == "from settings"


# --- the app's card over the protocol ---------------------------------------------------


def test_the_front_end_is_named_by_the_host():
    assert reports.front_end(_console()) == "terminal"
    set_active_reader(FakeReader())
    assert reports.front_end(_console()) == "vscode"


# --- stable runbook ids -----------------------------------------------------------------


def _stable_and_unique(entries) -> None:
    ids = [e["id"] for e in entries]
    assert ids and len(ids) == len(set(ids))
    assert all(re.fullmatch(r"[a-z0-9-]{1,40}", i) for i in ids)
    for entry in entries:
        assert entry["id"] == render.entry_id(entry["heading"]), entry["heading"]


def test_every_runbook_entry_has_a_stable_unique_id():
    _stable_and_unique(ENTRIES)


def test_an_id_comes_from_the_heading_alone_and_never_changes():
    # Pinned: these ids are in reports already sent; a change here breaks minniai.com's records.
    assert render.entry_id("A short heading") == "a-short-heading"
    long = '"No MINNI.md in the working root. /init writes one." or "No MINNI.md found"'
    assert render.entry_id(long) == "no-minni-md-in-the-working-root-9b97d1"
    first = ENTRIES[0]
    assert first["id"] == "no-minni-md-in-the-working-root-b8901a"


def test_adding_an_entry_leaves_the_other_ids_alone():
    runbook = (ROOT / "docs" / "SUPPORT.md").read_text(encoding="utf-8")
    before = {e["heading"]: e["id"] for e in render.parse(runbook)}
    added = runbook.replace(
        "\n### ", '\n### "A brand new message nobody has seen before"\n\n- **Cause:** x\n\n### ', 1
    )
    after = {e["heading"]: e["id"] for e in render.parse(added)}
    assert len(after) == len(before) + 1
    assert all(after[h] == i for h, i in before.items())


def test_two_entries_with_the_same_words_each_get_a_hashed_id():
    runbook = (
        '## 1. One\n\n### "The very same message here"\n\n- **Cause:** a\n\n'
        '## 2. Two\n\n### "The very same message here"\n\n- **Cause:** b\n'
    )
    ids = [e["id"] for e in render.parse(runbook)]
    assert len(set(ids)) == 2 and all(re.search(r"-[0-9a-f]{6}$", i) for i in ids)


# --- the support loop


def test_feedback_keeps_what_the_person_typed_but_credentials():
    """Feedback: an email, a path, a name, a date and a number stay; a key and a password go."""
    typed = (
        r"Mail me at jo@example.com; it broke in C:\work\app.py on 12/04/2026 after 45 runs. "
        f"My key {NVIDIA} and password hunter2xyz"
    )
    out = reports.scrub_feedback(typed, reports.MAX_FEEDBACK)
    for kept in ("jo@example.com", r"C:\work\app.py", "12/04/2026", "45 runs", "Mail me"):
        assert kept in out, kept
    assert NVIDIA not in out and "hunter2xyz" not in out
    assert reports.build(typed)["feedback"] == out
    assert reports.FEEDBACK_NOTE == (
        "Your feedback is sent as you typed it. MinniCode removes keys and passwords only. "
        "Check it before you send."
    )


def test_an_empty_report_is_neither_shown_nor_sent(minni, typed):
    reports.set_allowed(True)
    console = _console()
    assert reports.offer(console, feedback="   ") is None
    assert reports.EMPTY in console.file.getvalue()
    assert minni.seen == [] and typed["prompts"] == []
    empty = reports.build("")
    assert reports.is_empty(empty)
    refused = reports.send(reports.body(empty))
    assert not refused.ok and refused.text.startswith(reports.EMPTY) and minni.seen == []
    assert not reports.is_empty(reports.build("hello"))


def _sent_as(minni) -> dict:
    return json.loads(minni.posted()[0].content.decode("utf-8"))


def _case_test_the_ai_question_comes_before_the_preview(minni, typed, answer, ai_ok, saved):
    reports.set_allowed(True)
    reports.set_ai_reading("ask")
    minni.answers += [(201, ISSUED), (201, CREATED)]
    typed["answers"] += [answer, "s", "send"]
    console = _console()
    assert reports.offer(console, feedback="it froze").ok
    assert reports.AI_ASK in typed["prompts"][0]
    assert _sent_as(minni)["ai_ok"] is ai_ok
    assert reports.ai_reading() == saved
    assert f'"ai_ok": {"true" if ai_ok else "false"}' in console.file.getvalue()


def test_the_ai_question_comes_before_the_preview(minni, typed):
    each_case(
        _case_test_the_ai_question_comes_before_the_preview,
        "answer,ai_ok,saved",
        [
            ("y", True, "ask"),
            ("n", False, "ask"),
            ("always", True, "always"),
            ("never", False, "never"),
        ],
        minni=minni,
        typed=typed,
        autouse=("_no_network",),
    )


def test_a_saved_answer_is_not_asked_again(minni, typed):
    reports.set_allowed(True)
    reports.set_ai_reading("always")
    minni.answers += [(201, ISSUED), (201, CREATED)]
    typed["answers"] += ["s", "send"]
    assert reports.offer(_console(), feedback="it froze").ok
    assert not any(reports.AI_ASK in p for p in typed["prompts"])
    assert _sent_as(minni)["ai_ok"] is True


def test_closing_the_ai_question_sends_nothing(minni, typed):
    reports.set_allowed(True)
    reports.set_ai_reading("ask")
    console = _console()
    assert reports.offer(console, feedback="it froze") is None
    assert minni.seen == [] and reports.NOT_SENT in console.file.getvalue()


class SentCardReader(FakeReader):
    """An app that can choose (the AI question's card) and shows the Sent card."""

    def __init__(self, pick="yes", **kw):
        super().__init__(**kw)
        self.pick = pick
        self.choices: list = []
        self.cards: list = []

    def can_choose(self):
        return True

    def choose(self, options, default=None, letters=None, header=None, guard=False):
        self.choices.append([value for value, _ in options])
        return self.pick

    def report_sent(self, sent):
        self.cards.append(sent)


def test_the_app_asks_on_its_card_and_shows_the_sent_card(minni):
    reports.set_allowed(True)
    reports.set_ai_reading("ask")
    minni.answers += [(201, ISSUED), (201, {**CREATED, "newer": "9.9.9"})]
    reader = SentCardReader(pick="never")
    console = _console()
    console.reader = reader
    outcome = reports.offer(console, feedback="it froze")
    assert outcome.ok and outcome.newer == "9.9.9"
    assert reader.choices == [["yes", "no", "always", "never"]]
    assert json.loads(reader.previews[0]["text"])["ai_ok"] is False
    assert reports.ai_reading() == "never"
    assert reader.cards == [
        {
            "report_id": RID,
            "delete_after": CREATED["delete_after"][:10],
            "contact": reports.CONTACT,
            "newer": "9.9.9",
        }
    ]
    assert RID not in console.file.getvalue()  # the card says it, not a line as well


def test_the_terminal_names_the_contact_and_a_newer_release(minni):
    reports.set_allowed(True)
    minni.answers += [(201, ISSUED), (201, {**CREATED, "newer": "9.9.9"})]
    said = reports.send(reports.body(reports.build("it froze"))).text
    assert RID in said and reports.QUOTE_ID in said and said.endswith(reports.NEWER)
    minni.answers += [(201, {**CREATED, "newer": reports.__version__})]
    again = reports.send(reports.body(reports.build("it froze again"))).text
    assert reports.QUOTE_ID in again and reports.NEWER not in again
    minni.answers += [(201, {**CREATED, "newer": "not a version"})]
    assert reports.NEWER not in reports.send(reports.body(reports.build("once more"))).text


def test_the_ai_reading_row_is_the_users_own_and_never_proposed():
    from minni_code.tools import fix_tools

    assert reports.ai_reading() == "never"  # the fixture's
    state = types.SimpleNamespace(console=_console())
    settings._set_reports_ai(state, lambda *a: "always", lambda *a: None)
    assert reports.ai_reading() == "always"
    assert settings.ROW_SCOPE["reports_ai_reading"] == "shared"
    assert "reports_ai_reading" in config_module.USER_ONLY_KEYS
    assert "reports_ai_reading" not in fix_tools.SETTING_ROWS
    with pytest.raises(ValueError):
        reports.set_ai_reading("sometimes")


def test_the_list_shows_each_whole_id_and_where_to_quote_it(minni, monkeypatch):
    monkeypatch.setattr(reports, "saved_token", lambda: TOKEN)
    minni.answers += [(200, {"reports": [CREATED], "more": False})]
    seen: list = []

    def choose(title, intro, rows, current):
        seen.append((title, intro, rows))
        return None

    settings._my_reports(types.SimpleNamespace(console=_console()), choose)
    title, intro, rows = seen[0]
    assert reports.LIST_NOTE in intro and rows[0][1].startswith(RID)
