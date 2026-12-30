"""Reports to Minni: a short, scrubbed report the person reads in full and sends with their own
Send, to minniai.com's reports endpoint.

- **Off until the person turns it on** (`helper_sends_reports`, a user-only setting), asked once
  when first needed, as "Read my errors" is; a one-shot run and a child agent never send.
- **Built from an allowlist** (`build`): the version, the system (the OS release's leading
  number only), counts of each kind of error in the last 7 days, crash types (an exception
  class of Python's, MinniCode's or a dependency's, else "UnknownError": `crash_type`), crashes
  (MinniCode's own installed package's frames only: module, function, line; the message is the
  exception line's first line), the runbook entries matched (by their stable id), MinniCode's
  own error messages, the person's feedback and their answer on AI reading (`ai_ok`). An
  error's text and a crash's message go through `scrub` and keep only MinniCode's own words
  (`own_words`, then `own_vocabulary`: any word MinniCode does not write itself is an
  ellipsis): never a key, a prompt, code, a file, a reply, a command, test or tool output, a
  quoted value, a path or URL, the user's or the computer's name, or a project's name.
  Feedback is the person's own words, sent as typed but for credentials (`scrub_feedback`:
  keys, passwords, tokens, Authorization values), under FEEDBACK_NOTE.
- **Something to look at**: a report with no error, crash or feedback is never built into
  a preview or sent (`is_empty`).
- **AI reading** (`reports_ai_reading`, user-only): Ask each time, Always or Never; on Ask,
  the question comes before the preview, so the JSON the person reads holds their answer.
- **The preview is the payload** (`body`): the person sees the exact JSON, can leave out any
  error line or crash (`without`), and Send posts those bytes; nothing is rebuilt after Send.
- **One host**, account.HOST (a development checkout may point at 127.0.0.1 by
  MINNICODE_ACCOUNT_URL, as for the account), `User-Agent: MinniCode/<version>`, no model key
  ever. The install token minniai.com issues (`/api/v1/reports/token`) is kept in the OS
  credential store like the account's tokens. No queue and no retry; the one second request is
  a new token when minniai.com does not know the kept one.
- **Records:** `report_sent` or `report_refused` in the event log (the status only), and a copy
  of each sent report in MinniCode's home (`reports/<id>.json`) for the person to read or delete.
- **After Send** the report's id, its delete-by day and the contact address to quote it to: a
  line in the terminal, the Sent card in an app (`report_sent`).
"""

from __future__ import annotations

import functools
import getpass
import json
import os
import platform
import re
import sys
import time
import unicodedata
import uuid
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional

from minni_code import __version__, extensions
from minni_code._generated.report_words import WORDS
from minni_code.core import child_agent, key_shapes
from minni_code.core import config as config_module
from minni_code.core.eventlog import _ANSI, HIDDEN

SETTING = "helper_sends_reports"
PATH = "/api/v1/reports"
TIMEOUT_S = 15
MAX_BODY_BYTES = 32 * 1024
DAYS = 7
SCHEMA = 1
KINDS = ("error", "crash", "update", "overflow")
MAX_COUNT = 10_000
MAX_LINES = 20
MAX_TEXT = 500
MAX_CRASHES = 3
MAX_CRASH_TYPES = 5
MAX_FRAMES = 20
MAX_RUNBOOK = 10
MAX_FEEDBACK = 2_000
MAX_DETAIL = 300
MIN_NAME = 4  # a project's name shorter than this is too common a word to take out
MIN_USER = 3
TOKEN_KEY = "reports/install-token"
COPIES = "reports"
_RELEASE = re.compile(r"^\d{1,4}\.\d{1,4}\.\d{1,4}$")
REPORT_ID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$")
_TOKEN = re.compile(r"^[A-Za-z0-9_-]{32,128}$")
_TYPE_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_.]{0,63}$")
_FUNCTION = re.compile(r"^[A-Za-z_<][A-Za-z0-9_.<>]{0,63}$")
_MODULE_PART = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")

ASK = "Let MinniCode send reports to Minni?"
ASK_WHY = (
    "Only when you ask for one (/report): each report is shown to you in full first, and "
    "nothing is sent until you press Send. It holds MinniCode's version, your system, the kinds "
    "of error and their scrubbed text, and your feedback; never keys, prompts, code or paths. "
    "/settings, Send reports to Minni, changes it."
)
SAVED = "(saved: you may send reports to Minni; /settings, Send reports to Minni, changes it)"
NOT_NOW = "(not now: asked again in a later session; /settings, Send reports to Minni, turns it on)"

SENT = "Sent to Minni: report {id}, kept until {until}. A copy is in MinniCode's home, {copy}."
SENT_NO_COPY = "Sent to Minni: report {id}, kept until {until}."
CONTACT = "admin@minniai.com"
QUOTE_ID = f"If you write to us at {CONTACT}, quote this id."
# minniai.com names the newest release when the report came from an older one.
NEWER = "A newer MinniCode may fix this: minnicode update."
EMPTY = "There is nothing in this report for Minni to look at."
NOT_YET = "Reports are not available yet. Nothing was sent and nothing was kept."
NOT_NOW_503 = "Reports are not available right now. Nothing was sent; try again later."
OFFLINE = "minniai.com did not answer, so nothing was sent and nothing was kept."
TOO_BIG = (
    "Minni refused the report: it is over 32 KiB. Leave out some lines and send it again. "
    "Nothing was kept."
)
REFUSED = "Minni refused the report: {detail}. Nothing was kept."
LIMITED = "Minni is not taking more reports right now: {detail}. Try again later."
SIGNED_OUT = (
    "Your MinniCode sign-in was not accepted, so nothing was sent. Sign in again (minnicode "
    "login), or sign out to send without an account."
)
TOKEN_REFUSED = (
    "Minni did not accept this computer's report token, so nothing was sent. Nothing was kept."
)
OTHER = "minniai.com answered {status}, so nothing was sent. Nothing was kept."
OFF = (
    "Send reports to Minni is off, so nothing was sent. /settings, Send reports to Minni, turns "
    "it on."
)
CHILD = "A child agent or a run never sends a report to Minni."
UNWATCHED = "A report is sent only after you read it, so a one-shot run never sends one."
NEEDS_TERMINAL = (
    "minnicode report --send needs a terminal to show you the report. Nothing was sent."
)
CHANGED = "The report on screen is not the one MinniCode built, so nothing was sent."
NOT_SENT = "Not sent. Nothing left this computer."
FEEDBACK_ASK = "Anything to tell Minni about it? (optional; Enter for nothing)"
# Shown above the feedback in the terminal's preview and on the app's card (report_preview.note).
FEEDBACK_NOTE = (
    "Your feedback is sent as you typed it. MinniCode removes keys and passwords only. Check it "
    "before you send."
)
CONFIRM = "Type send to send it to minniai.com: "
NONE_SENT = "This computer has not sent a report to Minni."
DELETED_ONE = "Deleted report {id} from Minni."
DELETED_ALL = "Deleted every report of yours from Minni."
NO_SUCH = "Minni has no such report of yours."
NO_COPIES = "There are no copies of sent reports on this computer."
COPIES_DELETED = "Deleted {n} copies of sent reports from this computer."
LIST_NOTE = f"If you write to us at {CONTACT} about a report, quote its id."

# AI reading: the person's choice, asked before the preview unless saved.
AI_SETTING = "reports_ai_reading"
AI_VALUES = ("ask", "always", "never")
AI_ASK = "May Minni's AI coding tools read grouped counts that include this report?"
AI_WHY = (
    "Minni groups reports into counts of each problem. Yes lets Minni's AI coding tools read "
    "the counts this report is part of; never this report itself or your feedback, which only "
    "named people at Minni read."
)
AI_OPTIONS = [
    ("yes", "Yes for this report"),
    ("no", "No for this report"),
    ("always", "Always"),
    ("never", "Never"),
]
AI_SAVED = "(saved: {answer} for every report; /settings, Reports to Minni, changes it)"


@dataclass(frozen=True)
class Outcome:
    """How one call to minniai.com ended, in words for the person."""

    ok: bool
    text: str
    status: int = 0
    report_id: str = ""
    delete_after: str = ""
    reports: list = field(default_factory=list)
    more: bool = False
    newer: str = ""


# --- the permission ---------------------------------------------------------------------


def allowed() -> bool:
    """Read from the user's own config each time, as the helper's other permissions are."""
    return config_module._read_json(config_module.USER_CONFIG_PATH).get(SETTING) is True


def set_allowed(value: bool) -> None:
    config_module._merge_user_config(config_module.USER_CONFIG_PATH, {SETTING: bool(value)})


def ai_reading() -> str:
    """Ask, always or never: the person's own config, read each time."""
    value = config_module._read_json(config_module.USER_CONFIG_PATH).get(AI_SETTING)
    return value if value in AI_VALUES else "ask"


def set_ai_reading(value: str) -> None:
    if value not in AI_VALUES:
        raise ValueError(value)
    config_module._merge_user_config(config_module.USER_CONFIG_PATH, {AI_SETTING: value})


_ASKED = [False]  # `minnicode report --send` has no session to mark


def _unwatched(auto) -> bool:
    return bool(getattr(auto, "non_interactive", False) or getattr(auto, "one_shot", False))


def child() -> bool:
    """A child agent or a run: its parent's person never saw a report from it."""
    return child_agent.is_child() or bool(os.environ.get("MINNI_RUN_PARENT"))


def may_send(console, cfg=None, auto=None, ask: Optional[Callable[[], str]] = None) -> bool:
    """Whether "Send reports to Minni" is on, asking once in this session (or this command)
    when it is not: through `ask` ("yes" or "no"; Settings' own menu), else the chat's guarded
    question. A run nobody watches never asks and never sends."""
    if _unwatched(auto):
        return False
    if allowed():
        return True
    if getattr(cfg, "_reports_asked", False) if cfg is not None else _ASKED[0]:
        return False
    if cfg is not None:
        cfg._reports_asked = True
    else:
        _ASKED[0] = True
    from minni_code.tools import help_tools

    if (ask or (lambda: help_tools.ask_choice(console, ASK, ASK_WHY)))() == "yes":
        set_allowed(True)
        console.print(f"[dim]{SAVED}[/dim]")
        return True
    console.print(f"[dim]{NOT_NOW}[/dim]")
    return False


# --- the text scrub ---------------------------------------------------------------------


# Control characters become a space; the invisible ones (eventlog.HIDDEN) go without one, so a
# key or a name split by one is whole again for the redactions after; a lone surrogate (which
# no UTF-8 body can carry) goes too.
_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f\N{LINE SEPARATOR}\N{PARAGRAPH SEPARATOR}]")
_SURROGATES = re.compile(f"[{chr(0xD800)}-{chr(0xDFFF)}]")
# Curly quotes and guillemets as ASCII, so own_words knows a quotation by any spelling.
_QUOTES = str.maketrans(
    {
        **dict.fromkeys((0x2018, 0x2019, 0x201A, 0x201B, 0x2032, 0x2039, 0x203A), "'"),
        **dict.fromkeys((0x201C, 0x201D, 0x201E, 0x201F, 0x2033, 0xAB, 0xBB), '"'),
    }
)


def plain(text) -> str:
    """The text as a reader sees it: no invisible character, no lone surrogate, compatibility
    forms folded (NFKC: a fullwidth letter is its ASCII one) and every quote ASCII."""
    text = HIDDEN.sub("", _SURROGATES.sub("", str(text or "")))
    return HIDDEN.sub("", unicodedata.normalize("NFKC", text)).translate(_QUOTES)


# Any URL, whatever its scheme (file:///home/<name>/... included): the whole of it.
_URL = re.compile(r"\b[A-Za-z][A-Za-z0-9+.-]*://(?:[^\s\"'`<>|]*[^\s\"'`<>|.,;:!?)\]}])?")
# A git remote written scp-style, user@host:path.
_REMOTE = re.compile(r"(?<![\w.+-])[\w.+-]+@[A-Za-z0-9.-]+:[^\s\"'`<>|]*[\w/]")
# A path segment that may hold spaces (it ends before a separator), and the last one, which may
# not, less trailing punctuation. Separators may repeat: an exception's text quotes a Windows
# path with each backslash doubled.
_SEP = r"[\\/]+"
_WIN_SEG = r"[^\\/\r\n\"'<>|:*?]*[^\s\\/\"'<>|:*?]"
_WIN_LAST = r"(?:[^\s\\/\"'<>|*?]*[^\s\\/\"'<>|:*?.,;!)\]}])?"
_PX_SEG = r"[^\s/\"'<>|]+"
_PX_SEG_SPACES = r"[^/\r\n\"'<>|]*[^\s/\"'<>|]"
_PX_LAST = r"(?:[^\s/\"'<>|]*[^\s/\"'<>|.,;:!?)\]}])?"
_PATHS = re.compile(
    "|".join(
        (
            # C:\..., \\server\share\..., ~\..., %USERPROFILE%\..., $HOME/...
            r"(?:\b[A-Za-z]:"
            + _SEP
            + r"|\\\\+|~"
            + _SEP
            + r"|%[A-Za-z_]+%"
            + _SEP
            + r"|\$HOME"
            + _SEP
            + r"|\$\{HOME\}"
            + _SEP
            + r")(?:"
            + _WIN_SEG
            + _SEP
            + r")*"
            + _WIN_LAST,
            # An absolute path of two parts or more (one part may be a slash command), whose
            # folder names after the first may hold spaces: /Volumes/Secret Drive/x.py is one.
            r"(?<![\w.~/:<>-])/+" + _PX_SEG + "/+(?:" + _PX_SEG_SPACES + "/+)*" + _PX_LAST,
        )
    )
)
# Any other word holding a separator: a relative path (src/app/x.py), a one-part absolute one
# (/myproject), a host and path; tested against MinniCode's own words in `_relative`.
_TOKEN_CHAR = r"[^\s\"'`<>|()\[\]{},;]"
_RELATIVE = re.compile(rf"(?<!{_TOKEN_CHAR}){_TOKEN_CHAR}*[\\/]{_TOKEN_CHAR}*")
_OWN_SLASHED = frozenset(
    ("and/or", "y/n", "yes/no", "on/off", "read/write", "i/o", "tcp/ip", "text/html")
    + ("application/json", "text/event-stream", "text/plain", "/quit")
)
_NUMBERS = re.compile(r"[0-9][0-9./:-]*")
# A file name by its extension, with no separator (invoice.py, notes.md).
# not report words
_EXTENSIONS = (
    "py|pyc|pyw|pyi|md|txt|rst|json|jsonl|yaml|yml|toml|ini|cfg|conf|env|lock|log|csv|tsv|xml"
    "|sql|db|sqlite|js|mjs|cjs|ts|tsx|jsx|vue|svelte|html|htm|css|scss|sass|less|sh|bash|zsh"
    "|ps1|psm1|bat|cmd|exe|dll|so|dylib|rs|go|java|kt|kts|c|h|cc|cpp|hpp|cs|rb|php|swift|dart"
    "|lua|ipynb|pdf|docx?|xlsx?|pptx?|png|jpe?g|gif|svg|webp|ico|zip|tar|gz|tgz|whl|pem|key"
    "|crt|p12|pfx|tf|gradle|bak|tmp|patch|diff"
)
_FILE = re.compile(rf"(?<![\w.-])[\w.-]*\w\.(?:{_EXTENSIONS})(?![\w-])", re.IGNORECASE)
_OWN_FILES = frozenset(
    name.lower()
    for name in (
        "AGENTS.md",
        "CLAUDE.md",
        "MINNI.md",
        "MINNI.local.md",
        "AlwaysOnMemory.md",
        "README.md",
        "SUPPORT.md",
        "CHANGELOG.md",
        "config.json",
        ".minnicode.json",
        ".mcp.json",
        "manifest.json",
        "events.jsonl",
        "settings.json",
        "package.json",
        "pyproject.toml",
        "requirements.txt",
        ".env",
        "Node.js",
    )
)
# A path next to a project's name (C:\<project>\x.py) is one path.
_PATH_RUN = re.compile(r"<(?:path|project)>(?:[\s\\/:]*<(?:path|project)>)+")
_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")
# minniai.com refuses a whole report holding one of these (body/guard.SECRETS), so they are
# taken out here first, whatever the other redactions missed.
_SERVER_SHAPES = re.compile(
    r"(?i:\bsk-(?:ant|or|proj)-[a-z0-9_-]{8,})"
    r"|(?i:\bnvapi-[a-z0-9_-]{16,})"
    r"|(?i:\b(?:ghp|gho|ghs|ghu|github_pat)_[a-z0-9_]{10,})"
    r"|(?i:\bAKIA[0-9A-Z]{12,})"
    r"|(?i:-----BEGIN [A-Z ]*PRIVATE KEY-----)"
    r"|\bAIza[0-9A-Za-z_-]{35}"
    r"|\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}"
    r"|\b[rs]k_live_[0-9A-Za-z]{10,}"
)
_LONG = re.compile(r"[A-Za-z0-9+/_-]{32,}")
_IPV4 = re.compile(r"(?<![\w.])(?:\d{1,3}\.){3}\d{1,3}(?![\w.])")
_HEX4 = r"[0-9A-Fa-f]{1,4}"
_IPV6 = re.compile(
    rf"(?<![\w:])(?:(?:{_HEX4}:){{3,7}}{_HEX4}|(?:{_HEX4}:){{1,6}}:(?:{_HEX4}(?::{_HEX4})*)?"
    rf"|::{_HEX4}(?::{_HEX4})*)(?![\w:])"
)
# Credentials by their shape, whatever the key redactions know: user:password@host, an
# Authorization scheme's value, a value after a word that names a secret, a dotted token (a
# Discord or JWT-like one). What a key looks like is in core/key_shapes.py.
_USER_PASS = re.compile(r"(?<!\w)[^\s<>\"'`@:]+:[^\s<>\"'`@]+@[\w.-]*\w")
_AUTH = re.compile(r"\b(?:Basic|Bearer|Token)\s+(?P<value>[A-Za-z0-9+/=._~-]{8,})")
_SECRET_WORD = re.compile(
    r"(?<![A-Za-z0-9/\\])(?P<key>-{0,2}(?:pin|token|secret|api[-_]?key))"
    r"(?P<sep>\s*[=:]\s*|\s+(?:is\s+|was\s+)?)"
    r"(?P<value>(?![;,.)\]}])[^\s\"'`<>]+)",
    re.IGNORECASE,
)
# A password's value: after =, : or is (was), the rest of the clause; after a space, the next
# word. "pass" counts only before =, : or is, or before a word with a digit in it.
_PASSWORD_KEY = (
    r"(?<![A-Za-z0-9/\\])(?P<key>-{0,2}(?:password|passwd|pwd|passphrase|passcode|pw"
    r"|pass(?=\s*[=:]|\s+(?:is|was)\s)))"
)
_CLAUSE = r"(?![;,.()\[\]{}])[^\s,;](?:[^,;|]*?(?=\s*(?:[,;|]|\.(?:\s|$)|$)))"
_PASSWORD = re.compile(
    _PASSWORD_KEY
    + r"(?:(?P<sep>\s*[=:]\s*|\s+(?:is|was)\s+)(?P<clause>"
    + _CLAUSE
    + r")|(?P<space>\s+)(?P<word>(?![;,.()\[\]{}])[^\s\"'`<>]+))",
    re.IGNORECASE,
)
_PASS_WORD = re.compile(
    r"(?<![A-Za-z0-9/\\])(?P<key>pass)(?P<space>\s+)"
    r"(?P<word>(?=\S*\d)(?=\S*[A-Za-z])[^\s\"'`<>]{4,})",
    re.IGNORECASE,
)
# Words that follow "password" in MinniCode's own messages and in ordinary talk about one ("the
# password field is empty", "password reset", "the password is too long"): no value follows.
# not report words
_NOT_A_PASSWORD = frozenset(
    "the a an and or nor but for to of in on at by with from into as than that this these those"
    " it its is was are were be been being has have had need needs needed goes went stopped"
    " changed change changes expired expires reset resets saved kept typed sent entered accepted"
    " refused rejected required missing match matches matched field fields prompt prompts box"
    " input manager managers hint rule rules policy length characters account accounts sign"
    " login protected protection again here there twice once only never not no too wrong"
    " incorrect invalid empty short long weak strong set use used you your yours i me my we our"
    " they them their if when every each any all can cannot could will would should must may"
    " might do does did".split()
)
_DOTTED_TOKEN = re.compile(r"[\w-]{20,}\.[\w-]{6,}\.[\w-]{20,}")
# A date, day/month/year (or month/day/year) or year-month-day, by ., / or -, with a year of
# four digits; an ISO time may follow it.
_DAY = r"(?:0?[1-9]|[12]\d|3[01])"
_DATE = re.compile(
    rf"(?<![\w.:/-])(?:{_DAY}(?P<a>[./-]){_DAY}(?P=a)(?:19|20)\d\d"
    rf"|(?:19|20)\d\d(?P<b>[./-])(?:0?[1-9]|1[0-2])(?P=b){_DAY})"
    r"(?:(?=T\d)|(?![\w/-]|\.\d))"
)
# Groups of digits joined by a space, a dot, a slash, a hyphen or " - ", with a + or brackets
# around a group (a card, an account, a phone number): `<number>` when they hold nine digits
# or more in all; and a code, a run of five or more.
_GROUPED = re.compile(r"(?<![\w.:/-])\+?\(?\d+\)?(?:(?: - |[ ./-])\(?\d+\)?)+(?![\w:/-]|\.\d)")
_CODE = re.compile(r"(?<![\w.:/-])\d{5,}(?![\w:/-]|\.\d)")
MIN_NUMBER = 9
# A dotted name: a host (two labels or more ending in a letter TLD) or a file; and a dotfile.
_DOTTED = re.compile(r"(?<![\w.@/\\-])(?:[\w-]+\.)+[A-Za-z]{2,}(?![\w-])")
_DOTFILE = re.compile(r"(?<![\w./\\-])\.[A-Za-z][\w-]*(?:\.[\w-]+)*")
# not report words
_HOST_ENDS = frozenset(
    "com net org edu gov mil int io ai dev app co me info biz cloud tech site online xyz sh gg tv"
    " uk de fr nl se no ch es it eu us ca au jp cn ru in br internal local localdomain lan corp"
    " home intranet test example invalid".split()
)
# not report words
_OWN_HOSTS = frozenset(
    "minniai.com app.minniai.com github.com api.github.com openrouter.ai build.nvidia.com"
    " integrate.api.nvidia.com ollama.com claude.com code.claude.com claude.ai anthropic.com"
    " api.githubcopilot.com duckduckgo.com html.duckduckgo.com astral.sh pypi.org nodejs.org"
    " python.org".split()
)
_OWN_DOTFILES = frozenset((".git", ".gitignore", ".minni_code", ".minnicode", ".minnimemory"))
_EXTENSION_SET = frozenset(_EXTENSIONS.split("|")) | {"config", "rc", "plist", "properties"}
_SCRIPT_WORD = re.compile(r"\w+")


def _secret_value(found: re.Match) -> str:
    """The value after a word naming a token, a secret, an API key or a pin; after a bare space
    only when it is not one of MinniCode's words ("the token was revoked" stays)."""
    value = found["value"]
    if not re.search(r"[=:]", found["sep"]) and _vocabulary_word(value.rstrip(".,;!?)")):
        return found.group(0)
    return found["key"] + found["sep"] + "[redacted]"


def _first_word(text: str) -> str:
    found = re.match(r"[A-Za-z]+", text.strip("([{"))
    return found.group(0).lower() if found else ""


def _password_value(found: re.Match) -> str:
    """A password's value `[redacted]` ("password: correct horse battery staple", "my password
    is welcome", "pw hunter22"), unless the word after it is one of _NOT_A_PASSWORD ("the
    password is too long", "password reset"); after = always."""
    if found["clause"] is not None:
        sep, value = found["sep"], found["clause"]
        if "=" not in sep and _first_word(value) in _NOT_A_PASSWORD:
            return found.group(0)
        return found["key"] + sep + "[redacted]"
    if _first_word(found["word"]) in _NOT_A_PASSWORD:
        return found.group(0)
    return _redacted_word(found)


def _redacted_word(found: re.Match) -> str:
    word = found["word"]
    core = word.rstrip(".,;:!?")
    return found["key"] + found["space"] + "[redacted]" + word[len(core) :]


def _auth(found: re.Match) -> str:
    """An Authorization value: digits, symbols or mixed case (a credential), not a word."""
    value = found["value"]
    rest = value[1:]
    looks = bool(re.search(r"[0-9+/=_~]", value)) or (
        any(c.isupper() for c in rest) and any(c.islower() for c in rest)
    )
    return "[redacted]" if looks else found.group(0)


def _dotted(found: re.Match) -> str:
    word = found.group(0)
    lowered = word.lower()
    if lowered in _OWN_FILES or lowered in _OWN_HOSTS or _known_class(word):
        return word
    end = lowered.rsplit(".", 1)[-1]
    return "<host>" if end in _HOST_ENDS and end not in _EXTENSION_SET else "<path>"


def _dotfile(found: re.Match) -> str:
    word = found.group(0)
    return word if word.lower() in _OWN_FILES | _OWN_DOTFILES else "<path>"


def _path_run(found: re.Match) -> str:
    return "<path>" if "<path>" in found.group(0) else found.group(0)


def _script(char: str) -> str:
    try:
        return unicodedata.name(char).split(" ")[0]
    except ValueError:
        return ""


# Alphabets whose letters pass for one another (a Cyrillic a for a Latin one).
_LOOK_ALIKE = frozenset(("LATIN", "CYRILLIC", "GREEK", "ARMENIAN", "CHEROKEE", "COPTIC"))


def _one_script(found: re.Match) -> str:
    """A word mixing look-alike alphabets (Latin with a Cyrillic letter) is an ellipsis; a word
    in one alphabet, or in Japanese kana and kanji, stays."""
    word = found.group(0)
    if word.isascii():
        return word
    scripts = {_script(c) for c in word if c.isalpha()} & _LOOK_ALIKE
    return ELIDED if len(scripts) > 1 else word


def _project(name: str) -> Optional[re.Pattern]:
    """A project's name in any case, with or without -, _, . or spaces between its letters
    (Quasar Billing, quasar_billing), alone or leading a longer CamelCase or _ word
    (QuasarBillingService), whatever is around it (<QuasarBilling>); a placeholder is kept
    out of reach by `_protected`."""
    letters = [c for c in name if c not in "-_. "]
    if len(letters) < MIN_NAME:
        return None
    body = r"[-_.\s]?".join(re.escape(c) for c in letters)
    return re.compile(rf"(?<!\w){body}(?-i:[A-Z_]\w*)?(?!\w)", re.IGNORECASE)


def _word(name: str) -> re.Pattern:
    """A name as a whole word in any case, whatever is around it (<tbalwin>)."""
    return re.compile(rf"(?<!\w){re.escape(name)}(?!\w)", re.IGNORECASE)


# The placeholders the scrub writes. While the names are taken out, each one stands as a
# noncharacter and a private-use one (its place in a list), so a name rule can match a name in
# angle brackets and still never a placeholder's word (a project called "path"); the person's
# own text loses every such noncharacter first.
_PLACEHOLDERS = (
    r"<(?:path|url|remote|email|user|computer|project|ip|long|host|number|date)>"
    r"|\[redacted\]|\[Errno \d{1,4}\]"
)
_PLACEHOLDER = re.compile(_PLACEHOLDERS)
_KEEP = chr(0xFDD0)
_FIRST_SLOT, _LAST_SLOT = 0xE000, 0xF8FF
_KEPT = re.compile(f"{_KEEP}([{chr(_FIRST_SLOT)}-{chr(_LAST_SLOT)}])")


def _protected(text: str, step: Callable[[str], str]) -> str:
    saved: list = []

    def stash(found: re.Match) -> str:
        if _FIRST_SLOT + len(saved) > _LAST_SLOT:
            return found.group(0)
        saved.append(found.group(0))
        return _KEEP + chr(_FIRST_SLOT + len(saved) - 1)

    text = step(_PLACEHOLDER.sub(stash, text))
    return _KEPT.sub(lambda found: saved[ord(found.group(1)) - _FIRST_SLOT], text)


def _user_names() -> list:
    names = set()
    try:
        names.add(getpass.getuser())
    except Exception:  # noqa: BLE001 - no user name is nothing to take out
        pass
    names.add(Path.home().name)
    return sorted((n for n in names if n and len(n) >= MIN_USER), key=len, reverse=True)


def project_names(roots=()) -> list:
    """The folder names to take out: each root's and its repo top's, and the projects of the
    saved sessions (an error from last week may name another project)."""
    from minni_code.cli.workspace_cli import repo_top
    from minni_code.engine import sessions

    folders = [str(r) for r in roots if r]
    try:
        folders += [str(s["root"]) for s in sessions.list_sessions(limit=50) if s.get("root")]
    except Exception:  # noqa: BLE001 - the sessions are a help, not a need
        pass
    names = set()
    for folder in folders:
        for each in (folder, repo_top(folder) or ""):
            name = os.path.basename(os.path.normpath(each)) if each else ""
            if len(name) >= MIN_NAME:
                names.add(name)
    return sorted(names, key=len, reverse=True)


@dataclass(frozen=True)
class Scrubber:
    """The names this computer's reports take out, read once per report."""

    projects: tuple = ()
    users: tuple = ()
    computer: str = ""

    @classmethod
    def here(cls, roots=()) -> "Scrubber":
        node = platform.node() or ""
        return cls(tuple(project_names(roots)), tuple(_user_names()), node)

    def __call__(self, text, cap: int) -> str:
        return scrub(text, cap, self)


@functools.lru_cache(maxsize=1)
def _slash_commands() -> frozenset:
    from minni_code.cli.input import RUN_COMMANDS, SLASH_COMMANDS

    return frozenset((*SLASH_COMMANDS, *RUN_COMMANDS))


def _own_command(word: str) -> bool:
    """A slash command of the terminal's, or one that the app answers."""
    return word in _slash_commands() or bool(extensions.current().command_answer(word))


def _relative(found: re.Match) -> str:
    """A word with a separator is `<path>` unless it is MinniCode's own: a slash command, a
    number or date, and/or and the like."""
    word = found.group(0)
    core = word.rstrip(".:!?")
    lowered = core.lower()
    if _own_command(lowered) or lowered in _OWN_SLASHED or _NUMBERS.fullmatch(core):
        return word
    return "<path>" + word[len(core) :]


def _file(found: re.Match) -> str:
    return found.group(0) if found.group(0).lower() in _OWN_FILES else "<path>"


def scrub(text, cap: int, names: Optional[Scrubber] = None) -> str:
    """One line for a report, in this order: control, invisible and surrogate characters out,
    compatibility forms and quotes folded (`plain`), runs of spaces made one; every URL `<url>`;
    a git remote and a user:password@host `<remote>`; credentials by their shape `[redacted]`
    (an Authorization value, a password's value, a value after token, secret and the like, a
    dotted token, a key of core/key_shapes.py); project names `<project>` (in any case and
    spacing, and in angle brackets too, `_project`); every absolute path
    `<path>`, then any other word holding a separator and any file name by its extension
    (MinniCode's own slash commands and file names stay); email addresses `<email>`; a host
    `<host>`, any other dotted name and a dotfile `<path>`; the user's name `<user>` and the
    computer's `<computer>`; the key redactions (safety/redact.redact, crashreport.redact,
    then minniai.com's own key shapes); a run of 32 or more key characters `<long>`; an IP
    address `<ip>`; a date `<date>`; nine digits or more in groups, or a run of five,
    `<number>`; a word mixing alphabets an ellipsis; then
    capped at `cap` with redact.clean, which checks the cut for half a key."""
    from minni_code.core import crashreport
    from minni_code.safety import redact as redaction

    names = names or Scrubber()
    text = _CONTROL.sub(" ", plain(_ANSI.sub("", str(text or ""))))
    # One space for any run of them, so "4111  1111" or "123 - 45" is grouped as one number.
    text = re.sub(r"\s+", " ", text.replace(_KEEP, ""))
    # A URL and a remote go before the email rule, which would take "pw@host" for an address.
    text = _REMOTE.sub("<remote>", _URL.sub("<url>", text))
    text = _USER_PASS.sub("<remote>", text)
    text = _PASSWORD.sub(_password_value, _AUTH.sub(_auth, text))
    text = _SECRET_WORD.sub(_secret_value, _PASS_WORD.sub(_redacted_word, text))
    text = key_shapes.ANY.sub("[redacted]", _DOTTED_TOKEN.sub("[redacted]", text))
    # Names before paths: C:\Zephyr Payroll Data is no path to its end, so a name with a space
    # in it would be cut in two.
    text = _without_projects(text, names.projects)
    text = _PATHS.sub("<path>", text)
    text = _FILE.sub(_file, _RELATIVE.sub(_relative, text))
    text = _EMAIL.sub("<email>", text)
    text = _DOTFILE.sub(_dotfile, _DOTTED.sub(_dotted, text))
    text = _PATH_RUN.sub(_path_run, text)
    text = _without_people(text, names)
    text = crashreport.redact(redaction.redact(text))
    text = _SERVER_SHAPES.sub("[redacted]", text)
    text = _LONG.sub("<long>", text)
    text = _IPV6.sub("<ip>", _IPV4.sub("<ip>", text))
    text = _CODE.sub("<number>", _GROUPED.sub(_grouped, _DATE.sub("<date>", text)))
    text = _SCRIPT_WORD.sub(_one_script, text)
    return redaction.clean(text, cap)


def scrub_feedback(text, cap: int) -> str:
    """The person's feedback as they typed it, but for credentials:
    control, invisible and surrogate characters out and one line, as `scrub`; then a
    user:password@host, an Authorization value, a password's value, a value after token, secret
    and the like, a dotted token, a key of core/key_shapes.py, the key redactions and
    minniai.com's own key shapes are `[redacted]` or `<remote>`. Emails, names, paths, dates and
    numbers stay: the person chose to send them."""
    from minni_code.core import crashreport
    from minni_code.safety import redact as redaction

    text = _CONTROL.sub(" ", plain(_ANSI.sub("", str(text or ""))))
    text = re.sub(r"\s+", " ", text.replace(_KEEP, ""))
    text = _USER_PASS.sub("<remote>", text)
    text = _PASSWORD.sub(_password_value, _AUTH.sub(_auth, text))
    text = _SECRET_WORD.sub(_secret_value, _PASS_WORD.sub(_redacted_word, text))
    text = key_shapes.ANY.sub("[redacted]", _DOTTED_TOKEN.sub("[redacted]", text))
    text = crashreport.redact(redaction.redact(text))
    text = _SERVER_SHAPES.sub("[redacted]", text)
    return redaction.clean(text, cap)


def _without(text: str, pattern: Optional[re.Pattern], placeholder: str) -> str:
    """Every match of a name's pattern `placeholder`, never inside a placeholder written so far
    (`_protected`), this name's own included."""
    if pattern is None:
        return text
    return _protected(text, lambda t: pattern.sub(placeholder, t))


def _without_projects(text: str, projects) -> str:
    for name in projects:
        text = _without(text, _project(name), "<project>")
    return text


def _without_people(text: str, names: Scrubber) -> str:
    for name in names.users:
        text = _without(text, _word(name), "<user>")
    if names.computer and len(names.computer) >= MIN_USER:
        text = _without(text, _word(names.computer), "<computer>")
    return text


def _grouped(found: re.Match) -> str:
    run = found.group(0)
    return "<number>" if sum(c.isdigit() for c in run) >= MIN_NUMBER else run


# What follows these in one of MinniCode's messages is not its own words: a command's or a
# test's output, a model's reply, a command run, a traceback, a program's output tail (its lines
# joined by a box line, a broken bar or a long dash, none of which MinniCode writes), or the
# next line (the event log writes a line break as " | ", eventlog.LINE_BREAK).
_CUT = re.compile(
    r"```|\bits output ends:|\boutput ends:|\boutput:|\b(?:stdout|stderr)\b"
    r"|\b(?:replied|said|ran):|\btraceback\b|\s\|\s"
    + f"|[\r\n{chr(0x2502)}{chr(0xA6)}{chr(0x2014)}]",
    re.IGNORECASE,
)
LEFT_OUT = "(the rest left out)"


# The one-word quotes MinniCode's own messages use (a button, a choice, a provider); any other
# quoted word may be a value of the person's and is not kept.
_QUOTE_OK = frozenset(
    (
        "retry",
        "send",
        "apply",
        "dismiss",
        "yes",
        "no",
        "y",
        "n",
        "a",
        "ok",
        "cancel",
        "continue",
        "stop",
        "start",
        "resume",
        "back",
        "skip",
        "done",
        "on",
        "off",
        "auto",
        "nvidia",
        "openrouter",
        "claude",
        "local",
        "...",
    )
)


def _quote_kept(inside: str, quote: str = "'") -> bool:
    """A one-word quote of MinniCode's own, or a backtick span that is one of its commands
    ("Run `minnicode login`", "`/memory apply --write`"); what such a span holds still goes
    through the scrub and the vocabulary after."""
    word = inside.strip().lower()
    if quote == "`" and (
        word.startswith("minnicode ") or word.split(" ", 1)[0] in _slash_commands()
    ):
        return True
    if not word or any(c.isspace() for c in word):
        return False
    return word in _QUOTE_OK or word in _slash_commands() or word in _OWN_FILES


def _opens(text: str, i: int) -> bool:
    """A single quote that opens a quotation, not an apostrophe (don't, MinniCode's)."""
    before = text[i - 1] if i else " "
    after = text[i + 1] if i + 1 < len(text) else " "
    possessive = after == "s" and not text[i + 2 : i + 3].isalnum()
    return not before.isalnum() and before not in "'\"`" and not after.isspace() and not possessive


def _closing(text: str, i: int, quote: str) -> int:
    """Where the quotation opened at `i` ends, or -1."""
    if quote != "'":
        return text.find(quote, i + 1)
    for j in range(i + 1, len(text)):
        after = text[j + 1] if j + 1 < len(text) else " "
        if text[j] == "'" and not text[j - 1].isspace() and not after.isalnum():
            return j
    return -1


def own_words(text: str) -> str:
    """A MinniCode message up to the first fence, output marker or line break, with every
    quoted value taken out: a backtick or double-quoted span of more than one word (a command,
    a path, a test's line) cuts the rest, and any other quoted span (a single-quoted value
    above all: a file, a setting's text, a server's name) becomes '...'. A one-word quote of
    MinniCode's own (`/settings`, "Retry", 'AGENTS.md') stays, and so does a backtick span
    that is one of its commands. The text is made `plain` first, so a curly quote or an
    invisible character hides nothing."""
    text = plain(text)
    found = _CUT.search(text)
    cut = found.start() if found else len(text)
    kept = []
    start = i = 0
    while i < cut:
        quote = text[i]
        if quote not in "`\"'" or (quote == "'" and not _opens(text, i)):
            i += 1
            continue
        end = _closing(text, i, quote)
        if end < 0 or end >= cut:
            cut = i
            break
        inside = text[i + 1 : end]
        if not _quote_kept(inside, quote):
            if quote != "'" and any(c.isspace() for c in inside):
                cut = i
                break
            kept.append(text[start:i] + quote + "..." + quote)
            start = end + 1
        i = end + 1
    kept.append(text[start:cut])
    words = "".join(kept).rstrip(" :;,-")
    if cut < len(text.rstrip()):
        words = f"{words} {LEFT_OUT}".strip()
    return words


# --- MinniCode's own vocabulary -----------------------------------------------------------

ELIDED = "\N{HORIZONTAL ELLIPSIS}"
_VOCAB_TOKEN = re.compile(rf"(?P<placeholder>{_PLACEHOLDERS})|(?P<run>[\w.'/:-]+)")
_PART = re.compile(r"[./:-]+|[^./:-]+")
_ALPHA = re.compile(r"[A-Za-z]+(?:'[A-Za-z]+)*")
_VERSION = re.compile(r"\d{1,4}(?:\.\d{1,4}){1,3}")
_ELIDED_RUN = re.compile(f"{ELIDED}(?:[\\s./:'&!#@=+*%$^~_-]*{ELIDED})+")
_OWN_SHORTHAND = frozenset(("e.g", "i.e", "etc"))


@functools.lru_cache(maxsize=1)
def _known_classes() -> frozenset:
    return _exception_names()


def _known_class(word: str) -> bool:
    return crash_type(word, _known_classes()) != UNKNOWN_TYPE


def _vocabulary_word(word: str) -> bool:
    """One of MinniCode's own words, whole: QuasarBillingService is not, nor quasar_billing."""
    if not _ALPHA.fullmatch(word):
        return False
    word = word.lower()
    return word in WORDS or word in extensions.current().report_words()


def _version(token: str) -> bool:
    """0.17.2 or 3.13.0, never a date or a dotted number of nine digits or more (a card)."""
    return (
        bool(_VERSION.fullmatch(token))
        and sum(c.isdigit() for c in token) < MIN_NUMBER
        and not _DATE.fullmatch(token)
    )


def _own_token(token: str) -> bool:
    lowered = token.lower()
    return (
        _own_command(lowered)
        or lowered in _OWN_FILES
        or lowered in _OWN_HOSTS
        or lowered in _OWN_SLASHED
        or lowered in _OWN_SHORTHAND
        or _version(token)
        or _known_class(token)
    )


def _part_kept(part: str) -> str:
    core = part.strip("'")
    short_number = core.isascii() and core.isdigit() and len(core) <= 4
    if not core or short_number or _vocabulary_word(core):
        return part
    return ELIDED


def _run_kept(run: str) -> str:
    """A run of word characters and . ' / : -: whole when it is MinniCode's own (a slash
    command, a file or host of its own, a version, a known exception class), else each part
    between those separators kept only when it is one of its words or a short number."""
    core = run.rstrip(".:'-")
    if core and _own_token(core):
        return run
    return "".join(p if re.fullmatch(r"[./:-]+", p) else _part_kept(p) for p in _PART.findall(run))


def own_vocabulary(text: str) -> str:
    """An error's text with only MinniCode's own words kept (report_words.WORDS, rendered from
    its strings by scripts/render/render_report_words.py): the placeholders and `[redacted]`,
    punctuation, numbers of up to four digits, versions, an errno, its slash commands, file
    names and hosts, the exception classes `crash_type` knows, and words it writes itself.
    Every other word becomes an ellipsis, a run of them one."""
    out = []
    last = 0
    for found in _VOCAB_TOKEN.finditer(text):
        out.append(text[last : found.start()])
        token = found.group(0)
        out.append(token if found["placeholder"] else _run_kept(token))
        last = found.end()
    out.append(text[last:])
    return _ELIDED_RUN.sub(ELIDED, "".join(out)).strip()


# --- the report -------------------------------------------------------------------------


def _since(now: float) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now - DAYS * 86400))


def _count(n: int) -> int:
    return max(0, min(MAX_COUNT, int(n)))


def _os_name() -> str:
    if sys.platform.startswith("win"):
        return "windows"
    return "macos" if sys.platform == "darwin" else "linux"


def _os_release() -> str:
    """The release's leading number only (6.6.0 of 6.6.0-jsmith: a custom kernel's suffix may
    name its builder)."""
    found = re.match(r"[0-9]+(?:\.[0-9]+)*", platform.release() or "")
    return found.group(0)[:24] if found else ""


def front_end(console=None) -> str:
    """Which front end the person is in: the terminal or an app."""
    from minni_code.cli.input import active_reader

    if named := extensions.current().report_front_end():
        return named
    reader = getattr(console, "reader", None) or active_reader()
    return "vscode" if getattr(reader, "remote", False) is True else "terminal"


_FRAME = re.compile(r'^\s*File "(?P<path>[^"]+)", line (?P<line>\d{1,6}), in (?P<fn>\S+)\s*$')
_EXCEPTION_LINE = re.compile(r"^(?P<type>[A-Za-z_][A-Za-z0-9_.]*)(?::\s?(?P<message>.*))?$")
UNKNOWN_TYPE = "UnknownError"
MAX_FRAME = 200
PACKAGE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# Where a crash's class may come from: MinniCode, its dependencies, and Python's own library.
# not report words
_KNOWN_PACKAGES = frozenset(
    (
        "minni_code",
        "httpx",
        "httpcore",
        "h11",
        "anyio",
        "sniffio",
        "certifi",
        "idna",
        "rich",
        "pygments",
        "markdown_it",
        "mdurl",
        "dotenv",
        "prompt_toolkit",
        "wcwidth",
    )
) | frozenset(getattr(sys, "stdlib_module_names", ()))


def _packages() -> dict:
    """MinniCode's own packages, each with its folder: this one, and what the app this engine runs
    in adds (extensions.report_packages)."""
    return {"minni_code": PACKAGE_DIR, **extensions.current().report_packages()}


def _known_packages() -> frozenset:
    return _KNOWN_PACKAGES | frozenset(_packages())


def _reported(name: str) -> str:
    """A module or class of MinniCode's own under `minni_code`, whichever of its packages holds
    it: the one name minniai.com accepts in a report."""
    package, dot, rest = name.partition(".")
    return f"minni_code{dot}{rest}" if dot and package in _packages() else name


def _trusted_dirs() -> tuple:
    """Where Python's own library, MinniCode and its dependencies are installed: a module named
    like one of them counts only from here, never a file of the person's on sys.path (a
    project's secrets.py, read first when MinniCode runs from its folder)."""
    import site
    import sysconfig

    paths = sysconfig.get_paths()
    dirs = [paths.get(k) for k in ("stdlib", "platstdlib", "purelib", "platlib")]
    dirs += [os.path.join(sys.base_prefix, "DLLs"), *_packages().values()]
    try:
        dirs += [*site.getsitepackages(), site.getusersitepackages()]
    except AttributeError:  # an old virtualenv's site module has neither
        pass
    if getattr(sys, "frozen", False):
        dirs.append(getattr(sys, "_MEIPASS", os.path.dirname(sys.executable)))
    # Homebrew's Python names its library through a link (opt/python@3.15) and loads its modules
    # from the folder behind it (Cellar): the same folder, so both spellings count.
    both = [form(d) for d in dirs if d for form in (os.path.abspath, os.path.realpath)]
    return tuple(dict.fromkeys(os.path.normcase(d) for d in both))


def _trusted(module, dirs: tuple) -> bool:
    path = getattr(module, "__file__", None)
    if not path:
        return True  # built into Python
    real = os.path.normcase(os.path.abspath(path))
    return any(real.startswith(d.rstrip("\\/") + os.sep) for d in dirs)


def _exception_names() -> frozenset:
    """The names of the exception classes Python and the known packages loaded here define,
    from modules installed where they belong (`_trusted_dirs`)."""
    import builtins

    import httpx  # noqa: F401 - its exceptions are the commonest crash; their names count

    from minni_code.llm import client  # noqa: F401 - and MinniCode's own

    names = set()
    dirs = _trusted_dirs()
    packages = _known_packages() | {"builtins"}
    modules = [("builtins", builtins), *list(sys.modules.items())]
    for name, module in modules:
        if module is None or name.split(".")[0] not in packages:
            continue
        if not _trusted(module, dirs):
            continue
        try:
            items = list(vars(module).values())
        except TypeError:
            continue
        names.update(
            v.__name__ for v in items if isinstance(v, type) and issubclass(v, BaseException)
        )
    return frozenset(names)


def crash_type(name, known: frozenset) -> str:
    """`name` when it is an exception class of Python's or a known package's (bare, or dotted
    from a known package: httpx.ReadTimeout), else "UnknownError": a crash's type is never
    words of the person's, whatever a crash file or the event log holds."""
    name = str(name or "")
    parts = name.split(".")
    if (
        len(name) <= 64
        and _TYPE_NAME.match(name)
        and all(_MODULE_PART.match(p) for p in parts)
        and parts[-1] in known
        and (len(parts) == 1 or parts[0] in _known_packages())
    ):
        return name
    return UNKNOWN_TYPE


def _module_of(path: str) -> str:
    """`minni_code.llm.direct` for a file in one of MinniCode's own installed packages (or a
    frozen build's, which names it relative), else "": a project of the person's that is itself
    named minni_code is not MinniCode."""
    norm = os.path.normpath(path)
    parts = re.split(r"[\\/]", path)
    packages = _packages()
    if os.path.isabs(path) or parts[0] not in packages:
        for name, folder in packages.items():
            package = os.path.normpath(folder)
            if os.path.normcase(norm).startswith(os.path.normcase(package) + os.sep):
                parts = [name, *re.split(r"[\\/]", norm[len(package) + 1 :])]
                break
        else:
            return ""
    if not parts[-1].endswith(".py"):
        return ""
    parts[-1] = parts[-1][:-3]
    if parts[-1] == "__init__":
        parts.pop()
    if not all(_MODULE_PART.match(p) for p in parts):
        return ""
    return ".".join(parts)


def _blocks(lines: list) -> list:
    """Each traceback block of a crash report's text as (its frame lines, its exception line):
    a block runs from "Traceback (most recent call last):" over its indented lines, and its
    exception line is the first one not indented after them. What comes after that line (the
    rest of a message, which may hold lines shaped like frames) is never a frame."""
    blocks = []
    i = 0
    while i < len(lines):
        if lines[i].rstrip() != "Traceback (most recent call last):":
            i += 1
            continue
        frames = []
        i += 1
        while i < len(lines) and lines[i][:1].isspace() and lines[i].strip():
            found = _FRAME.match(lines[i])
            if found:
                frames.append((found["path"], int(found["line"]), found["fn"]))
            i += 1
        blocks.append((frames, lines[i].rstrip() if i < len(lines) else ""))
    return blocks


def _recorded(lines: list, label: str):
    """A value crashreport.write took from the exception itself, as JSON on the header's line
    `label` (the header ends at its first blank line, before any of the exception's text);
    None for a report written before it did."""
    for line in lines:
        if not line.strip():
            return None
        if line.startswith(label):
            try:
                return json.loads(line[len(label) :])
            except ValueError:
                return None
    return None


def _recorded_frames(lines: list) -> Optional[list]:
    from minni_code.core import crashreport

    data = _recorded(lines, crashreport.FRAMES)
    if not isinstance(data, list):
        return None
    return [
        (f[0], f[1], f[2])
        for f in data
        if isinstance(f, list)
        and len(f) == 3
        and isinstance(f[0], str)
        and isinstance(f[1], int)
        and isinstance(f[2], str)
    ]


_PYTHON_NAMES = frozenset(
    ("<module>", "<lambda>", "<genexpr>", "<listcomp>", "<dictcomp>", "<setcomp>")
)


@functools.lru_cache(maxsize=64)
def _code_spans(module: str) -> dict:
    """{name: [(first line, last line)]} of every function, class body and comprehension in one
    of MinniCode's own modules, read from its compiled code (a frozen build has no source);
    {} when MinniCode's package has no such module."""
    import importlib.util
    import types

    try:
        spec = importlib.util.find_spec(module)
    except Exception:  # noqa: BLE001 - a name that is no module of MinniCode's is not one
        return {}
    if spec is None or spec.loader is None or not hasattr(spec.loader, "get_code"):
        return {}
    origin = spec.origin or ""
    if os.path.isfile(origin):
        folder = _packages().get(module.partition(".")[0], PACKAGE_DIR)
        package = os.path.normcase(os.path.normpath(folder))
        if not os.path.normcase(os.path.abspath(origin)).startswith(package + os.sep):
            return {}
    elif not getattr(sys, "frozen", False):
        return {}
    try:
        code = spec.loader.get_code(module)
    except Exception:  # noqa: BLE001 - code that cannot be read names no frame
        return {}
    spans: dict = {}
    todo = [code] if code is not None else []
    while todo:
        each = todo.pop()
        lines = [n for _, _, n in each.co_lines() if n is not None] + [each.co_firstlineno]
        spans.setdefault(each.co_name, []).append((min(lines), max(lines)))
        todo.extend(c for c in each.co_consts if isinstance(c, types.CodeType))
    return spans


def _frame(path: str, line: int, fn: str) -> str:
    """`module:function:line` when the module is one of MinniCode's own, the function is
    defined in it (Python's own <module>, <lambda> and comprehension names too) and the line
    is inside that function; else "": a frame is never words or numbers of anyone's."""
    module = _module_of(path)
    if not module or not _FUNCTION.match(fn) or not 0 < line < 1_000_000:
        return ""
    if not (fn.isidentifier() or fn in _PYTHON_NAMES):
        return ""
    frame = f"{_reported(module)}:{fn}:{line}"
    spans = _code_spans(module).get(fn, ())
    if len(frame) > MAX_FRAME or not any(lo <= line <= hi for lo, hi in spans):
        return ""
    return frame


def crash_of(
    text: str,
    scrubbed: Callable[[str, int], str],
    recorded_type: str = "",
    known: Optional[frozenset] = None,
) -> dict:
    """One crash report (crashreport.write) as {type, message, frames}: where in MinniCode's
    own code it happened, innermost last, and no other library's frames or local values. The
    frames and the exception line are those the report's header recorded from the exception
    itself, else (an older report) those of its traceback blocks, and each frame is checked
    against MinniCode's own code (`_frame`). The type is the one its crash event recorded
    (`recorded_type`), else the exception line's, and checked by `crash_type`; the message is
    that line only."""
    from minni_code.core import crashreport

    known = _exception_names() if known is None else known
    lines = text.splitlines()
    blocks = _blocks(lines)
    raw = _recorded_frames(lines)
    if raw is None:
        raw = [frame for each, _ in blocks for frame in each]
    frames = [frame for frame in (_frame(*f) for f in raw) if frame]
    line = _recorded(lines, crashreport.EXCEPTION)
    if not isinstance(line, str):
        said = [said for _, said in blocks if said]
        line = said[-1] if said else ""
    found = _EXCEPTION_LINE.match(line.splitlines()[0] if line.splitlines() else "")
    line_type = crash_type(found["type"], known) if found else UNKNOWN_TYPE
    kind = crash_type(recorded_type, known) if recorded_type else UNKNOWN_TYPE
    if kind == UNKNOWN_TYPE:
        kind = line_type
    message = (found["message"] or "") if found and line_type != UNKNOWN_TYPE else ""
    return {
        "type": _reported(kind),
        "message": own_vocabulary(scrubbed(own_words(message), MAX_TEXT)),
        "frames": frames[-MAX_FRAMES:],
    }


def _crashes(home: Path, now: float, scrubbed, events: list, known: frozenset) -> list:
    from minni_code.support import diagnose

    recorded = {
        str(e.get("report") or ""): str(e.get("message") or "")
        for e in events
        if e.get("kind") == "crash" and e.get("report")
    }
    out = []
    for path in diagnose._crash_reports(home, DAYS, now)[:MAX_CRASHES]:
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        out.append(crash_of(text, scrubbed, recorded.get(path.name, ""), known))
    return out


def _error_lines(events: list, cutoff: str, scrubbed) -> list:
    """MinniCode's own messages from the event log (what ui.print_error and an update
    recorded), newest first, one line per text with a count."""
    from minni_code.support import diagnose

    merged: dict = {}
    for event in events:
        at = str(event.get("at") or "")
        kind = event.get("kind")
        if at < cutoff or kind not in ("error", "update"):
            continue
        message = diagnose.problem_message(event)
        if not message:
            continue
        entry = diagnose.match(message)
        text = own_vocabulary(scrubbed(own_words(message), MAX_TEXT)) or LEFT_OUT
        key = (kind, text)
        line = merged.get(key)
        if line is None:
            line = merged[key] = {
                "kind": kind,
                "text": text,
                "count": 0,
                "runbook": entry["id"] if entry else None,
                "_last": at,
            }
        line["count"] += 1
        line["_last"] = max(line["_last"], at)
    ordered = sorted(merged.values(), key=lambda line: line["_last"], reverse=True)
    return [
        {
            "kind": line["kind"],
            "text": line["text"],
            "count": _count(line["count"]),
            "runbook": line["runbook"],
        }
        for line in ordered[:MAX_LINES]
    ]


def build(
    feedback: str = "",
    front: str = "terminal",
    roots=(),
    home: Optional[Path] = None,
    events: Optional[list] = None,
    now: Optional[float] = None,
    names: Optional[Scrubber] = None,
    ai_ok: bool = False,
) -> dict:
    """The report, field by field from the allowlist: nothing else can reach it."""
    from minni_code.core import eventlog
    from minni_code.support import diagnose

    now = time.time() if now is None else now
    home = config_module.user_home_dir() if home is None else Path(home)
    events = eventlog.recent(10_000) if events is None else list(events)
    names = names or Scrubber.here(roots)
    cutoff = _since(now)
    recent = [e for e in events if str(e.get("at") or "") >= cutoff]
    counts = {kind: 0 for kind in KINDS}
    for event in recent:
        kind = event.get("kind")
        if kind in ("error", "update") and not diagnose.problem_message(event):
            continue
        if kind in counts:
            counts[kind] += 1
    matched, unknown = diagnose.known_problems(
        [*events, *extensions.app_beside().events(home, DAYS, now)], DAYS, now
    )
    known = _exception_names()
    crashes = _crashes(home, now, names, events, known)
    crash_types = []
    for event in recent:
        if event.get("kind") != "crash":
            continue
        name = crash_type(event.get("message"), known)
        if name not in crash_types:
            crash_types.append(name)
    for crash in crashes:
        if crash["type"] not in crash_types:
            crash_types.append(crash["type"])
    report = {
        "schema": SCHEMA,
        "report_id": str(uuid.uuid4()),
        "version": __version__,
        "os": _os_name(),
        "os_release": _os_release(),
        "front_end": front if re.fullmatch("[a-z]{1,20}", front) else "terminal",
        "errors": [{"kind": k, "count": _count(n)} for k, n in counts.items() if n],
        "crash_types": crash_types[:MAX_CRASH_TYPES],
        "runbook": [{"id": f.id, "count": _count(f.count)} for f in matched[:MAX_RUNBOOK] if f.id],
        "unmatched": _count(sum(f.count for f in unknown)),
        "error_lines": _error_lines(events, cutoff, names),
        "crash": crashes,
        "feedback": scrub_feedback(feedback, MAX_FEEDBACK),
        "ai_ok": ai_ok is True,
    }
    return fit(report)


def is_empty(report: dict) -> bool:
    """Nothing for Minni to look at: no error counted, crash type, runbook match,
    unmatched line, error line or crash, and no feedback but white space."""
    return not (
        report.get("errors")
        or report.get("crash_types")
        or report.get("runbook")
        or report.get("unmatched")
        or report.get("error_lines")
        or report.get("crash")
        or str(report.get("feedback") or "").strip()
    )


def body(report: dict) -> str:
    """The exact text Send posts, and the preview shows: JSON indented by two spaces. It is the
    same as JSON.stringify(report, null, 2) in the app's page, which shows it the same way
    (tests/fixtures/report_render.json holds the two to one text)."""
    return json.dumps(report, indent=2, ensure_ascii=False)


def size(report: dict) -> int:
    return len(body(report).encode("utf-8"))


def fit(report: dict) -> dict:
    """The report under minniai.com's 32 KiB: the oldest error lines go first, then crashes,
    then feedback is cut."""
    report = json.loads(json.dumps(report))
    while size(report) > MAX_BODY_BYTES and report["error_lines"]:
        report["error_lines"].pop()
    while size(report) > MAX_BODY_BYTES and report["crash"]:
        report["crash"].pop()
    while size(report) > MAX_BODY_BYTES and report["feedback"]:
        report["feedback"] = report["feedback"][: len(report["feedback"]) // 2]
    return report


def without(report: dict, lines=(), crashes=()) -> dict:
    """The report with the error lines and crashes the person left out taken away (by their
    place in the preview); everything else as it was."""
    out = json.loads(json.dumps(report))
    leave_lines = {int(i) for i in lines}
    leave_crashes = {int(i) for i in crashes}
    out["error_lines"] = [x for i, x in enumerate(out["error_lines"]) if i not in leave_lines]
    out["crash"] = [x for i, x in enumerate(out["crash"]) if i not in leave_crashes]
    return out


# --- minniai.com ------------------------------------------------------------------------


def base_url() -> str:
    from minni_code import account

    return account.host() + PATH


def _headers(token: str = "", bearer: str = "", json_body: bool = False) -> dict:
    from minni_code.install.selfmanage import USER_AGENT

    headers = {"User-Agent": USER_AGENT}
    if json_body:
        headers["Content-Type"] = "application/json"
    if token:
        headers["X-Report-Token"] = token
    if bearer:
        headers["Authorization"] = f"Bearer {bearer}"
    return headers


def _client():
    import httpx

    return httpx.Client(timeout=TIMEOUT_S, follow_redirects=False)


@contextmanager
def _connection(http=None):
    """One client for every request of one action (the account's renewal too), closed after."""
    client = http or _client()
    try:
        yield client
    finally:
        if http is None:
            client.close()


def _call(method: str, url: str, headers: dict, content: Optional[bytes], http):
    """(status, json). Raises ConnectionError when minniai.com cannot be reached."""
    import httpx

    try:
        res = http.request(method, url, headers=headers, content=content)
    except httpx.HTTPError as e:
        raise ConnectionError(OFFLINE) from e
    try:
        data = res.json() if res.content else {}
    except ValueError:
        data = {}
    return res.status_code, data if isinstance(data, dict) else {}


def _detail(data: dict) -> str:
    from minni_code.safety import redact as redaction

    detail = data.get("detail")
    return redaction.clean(detail, MAX_DETAIL).rstrip(".") if isinstance(detail, str) else ""


def _store():
    from minni_code import account

    return account._store()


def saved_token() -> str:
    try:
        token = _store().get(TOKEN_KEY) or ""
    except Exception:  # noqa: BLE001 - a store that fails holds no token
        return ""
    return token if _TOKEN.match(token) else ""


def forget_token() -> None:
    try:
        _store().delete(TOKEN_KEY)
    except Exception:  # noqa: BLE001 - nothing to forget
        pass


class _Refused(Exception):
    def __init__(self, outcome: Outcome):
        super().__init__(outcome.text)
        self.outcome = outcome


def _answer(status: int, data: dict) -> Outcome:
    """Words for an answer that is not a success."""
    detail = _detail(data)
    if status == 503:
        if detail == "Reports are not available yet":
            return Outcome(False, NOT_YET, status)
        return Outcome(False, NOT_NOW_503, status)
    if status == 413:
        return Outcome(False, TOO_BIG, status)
    if status == 422:
        return Outcome(False, REFUSED.format(detail=detail or "it did not say why"), status)
    if status == 429:
        return Outcome(False, LIMITED.format(detail=detail or "too many reports"), status)
    if status == 401:
        return Outcome(False, TOKEN_REFUSED, status)
    return Outcome(False, OTHER.format(status=status), status)


def _new_token(bearer: str, http) -> str:
    """A token minniai.com issues, kept in the credential store."""
    try:
        status, data = _call("POST", base_url() + "/token", _headers(bearer=bearer), None, http)
    except ConnectionError:
        raise _Refused(Outcome(False, OFFLINE)) from None
    if status == 401 and bearer:
        raise _Refused(Outcome(False, SIGNED_OUT, status))
    token = str(data.get("token") or "")
    if status != 201:
        raise _Refused(_answer(status, data))
    if not _TOKEN.match(token):
        raise _Refused(Outcome(False, OTHER.format(status=status), status))
    try:
        _store().put(TOKEN_KEY, token)
    except Exception:  # noqa: BLE001 - used for this call; asked for again next time
        pass
    return token


def _bearer(http) -> str:
    """The account's access token when this computer is signed in, else ""."""
    from minni_code import account

    if not account.saved():
        return ""
    try:
        return account.access_token(http)
    except account.SignedOut:
        raise _Refused(Outcome(False, SIGNED_OUT, 401)) from None
    except account.AccountError as e:
        raise _Refused(Outcome(False, f"{e} Nothing was sent.")) from None


def _not_issued(data: dict) -> bool:
    detail = _detail(data).lower()
    return "ask for a new one" in detail or "needs this computer's token" in detail


def _record(kind: str, status: int) -> None:
    from minni_code.core import eventlog

    eventlog.record(kind, "", status=int(status))


def send(text: str, http=None) -> Outcome:
    """Post `text`, exactly as the person saw it, once. Nothing is kept unless minniai.com
    took it; nothing is ever sent again on its own."""
    if child():
        return Outcome(False, CHILD)
    if not allowed():
        return Outcome(False, OFF)
    try:
        content = text.encode("utf-8")
    except UnicodeEncodeError:
        return Outcome(False, CHANGED)
    if len(content) > MAX_BODY_BYTES:
        return Outcome(False, TOO_BIG, 413)
    try:
        shown = json.loads(text)
    except ValueError:
        return Outcome(False, CHANGED)
    if not isinstance(shown, dict) or is_empty(shown):
        return Outcome(False, f"{EMPTY} {NOT_SENT}")
    try:
        with _connection(http) as client:
            outcome = _post(content, client)
    except _Refused as e:
        outcome = e.outcome
    if outcome.ok:
        _record("report_sent", outcome.status)
        copy = keep_copy(outcome, text)
        until = outcome.delete_after[:10] or "90 days from now"
        said = SENT if copy else SENT_NO_COPY
        said = said.format(id=outcome.report_id, until=until, copy=copy) + " " + QUOTE_ID
        if outcome.newer:
            said += " " + NEWER
        return Outcome(
            True,
            said,
            outcome.status,
            outcome.report_id,
            outcome.delete_after,
            newer=outcome.newer,
        )
    _record("report_refused", outcome.status)
    return outcome


def _post(content: bytes, http) -> Outcome:
    bearer = _bearer(http)
    token = saved_token() or _new_token(bearer, http)
    renewed = False
    while True:
        try:
            status, data = _call(
                "POST", base_url(), _headers(token, bearer, json_body=True), content, http
            )
        except ConnectionError:
            return Outcome(False, OFFLINE)
        if status == 401 and not bearer and not renewed and _not_issued(data):
            # The one second request: minniai.com does not know the kept token.
            forget_token()
            token, renewed = _new_token(bearer, http), True
            continue
        if status == 401 and bearer:
            return Outcome(False, SIGNED_OUT, status)
        if status in (200, 201):
            report_id = str(data.get("report_id") or "")
            if not REPORT_ID.match(report_id):
                return Outcome(False, OTHER.format(status=status), status)
            newer = str(data.get("newer") or "")
            newer = newer if _RELEASE.match(newer) and newer != __version__ else ""
            return Outcome(
                True, "", status, report_id, str(data.get("delete_after") or ""), newer=newer
            )
        return _answer(status, data)


# --- the person's own reports -----------------------------------------------------------


def list_sent(http=None) -> Outcome:
    """The reports minniai.com holds from this computer (or this account), newest first."""
    with _connection(http) as client:
        try:
            token, bearer = saved_token(), _bearer(client)
        except _Refused as e:
            return e.outcome
        if not token and not bearer:
            return Outcome(True, NONE_SENT)
        try:
            status, data = _call("GET", base_url(), _headers(token, bearer), None, client)
        except ConnectionError:
            return Outcome(False, OFFLINE)
    if status != 200:
        return _answer(status, data)
    items = [r for r in data.get("reports") or [] if isinstance(r, dict)]
    shown = [
        {
            "report_id": str(r.get("report_id") or ""),
            "received_at": str(r.get("received_at") or ""),
            "delete_after": str(r.get("delete_after") or ""),
        }
        for r in items
        if REPORT_ID.match(str(r.get("report_id") or ""))
    ]
    more = data.get("more") is True
    text = f"Minni holds {len(shown)} report{'s' if len(shown) != 1 else ''} of yours."
    if not shown:
        text = "Minni holds no reports of yours."
    if more:
        text += " Older ones show once newer ones are deleted."
    return Outcome(True, text, status, reports=shown, more=more)


def delete_sent(report_id: Optional[str] = None, http=None) -> Outcome:
    """Delete one report at minniai.com (or every one, with None), and this computer's copy."""
    if report_id is not None and not REPORT_ID.match(report_id):
        return Outcome(False, NO_SUCH)
    with _connection(http) as client:
        try:
            token, bearer = saved_token(), _bearer(client)
        except _Refused as e:
            return e.outcome
        if not token and not bearer:
            return Outcome(True, NONE_SENT)
        url = base_url() + (f"/{report_id}" if report_id else "")
        try:
            status, data = _call("DELETE", url, _headers(token, bearer), None, client)
        except ConnectionError:
            return Outcome(False, OFFLINE)
    if status == 404:
        return Outcome(False, NO_SUCH, status)
    if status != 204:
        return _answer(status, data)
    delete_copies(report_id)
    if report_id:
        return Outcome(True, DELETED_ONE.format(id=report_id), status, report_id)
    return Outcome(True, DELETED_ALL, status)


# --- this computer's copies -------------------------------------------------------------


def copies_dir() -> Path:
    return config_module.user_home_dir() / COPIES


def keep_copy(outcome: Outcome, text: str) -> str:
    """A copy of what was sent, in MinniCode's home, owner-only; "" when it could not be
    written (the report was sent all the same)."""
    from minni_code import account
    from minni_code.core import atomic

    if not REPORT_ID.match(outcome.report_id):
        return ""
    copy = {
        "report_id": outcome.report_id,
        "sent_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "delete_after": outcome.delete_after,
        "sent_as": account.email() or None,
        "report": json.loads(text),
    }
    folder = copies_dir()
    path = folder / f"{outcome.report_id}.json"
    try:
        folder.mkdir(parents=True, exist_ok=True)
        atomic.write_text(path, json.dumps(copy, indent=2, ensure_ascii=False) + "\n", private=True)
    except OSError:
        return ""
    return f"{COPIES}/{path.name}"


def copies() -> list:
    """This computer's copies, newest first: [{report_id, sent_at, delete_after}]."""
    out = []
    for path in copies_dir().glob("*.json"):
        if not REPORT_ID.match(path.stem):
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(data, dict):
            out.append(
                {
                    "report_id": path.stem,
                    "sent_at": str(data.get("sent_at") or ""),
                    "delete_after": str(data.get("delete_after") or ""),
                }
            )
    return sorted(out, key=lambda c: c["sent_at"], reverse=True)


def delete_copies(report_id: Optional[str] = None) -> int:
    """Delete one copy (or all, with None); how many went."""
    gone = 0
    for path in copies_dir().glob("*.json"):
        if REPORT_ID.match(path.stem) and report_id in (None, path.stem):
            try:
                path.unlink()
                gone += 1
            except OSError:
                pass
    return gone


# --- showing a report and sending it ----------------------------------------------------


def _line_list(report: dict) -> list:
    """The error lines and crashes, numbered as the terminal's Leave out takes them."""
    rows = []
    for i, line in enumerate(report["error_lines"], 1):
        rows.append(f"  {i}. {line['text']} ({line['count']}x)")
    for i, crash in enumerate(report["crash"], 1):
        message = f": {crash['message']}" if crash["message"] else ""
        rows.append(f"  c{i}. {crash['type']}{message}")
    return rows


def _sent_as() -> str:
    from minni_code import account

    who = account.email()
    if who:
        return f"Sent as {who} (signed in), with this computer's report token."
    return "Sent without an account, with this computer's report token."


def _choose(console, options: list, default: str) -> Optional[str]:
    """One of `options` [(value, label)]: the guarded arrow-key menu, else a typed letter."""
    from minni_code import safety
    from minni_code.cli.input import active_reader
    from minni_code.cli.ui import clean
    from minni_code.core import interrupt

    reader = active_reader()
    if reader is not None and getattr(reader, "can_choose", lambda: False)():
        letters = {label[0].lower(): value for value, label in options}
        with interrupt.paused():
            try:
                return reader.choose(options, default, letters, guard=True)
            except (EOFError, KeyboardInterrupt):
                return None
    labels = ", ".join(f"{label[0].lower()} = {label}" for _, label in options)
    try:
        typed = (safety.ask(console, f"{clean(labels)}: ") or "").strip().lower()
    except (EOFError, KeyboardInterrupt):
        return None
    for value, label in options:
        if typed and (typed == label.lower() or typed == label[0].lower()):
            return value
    return None


def _picked(typed: str, report: dict) -> tuple:
    lines, crashes = set(), set()
    for word in re.split(r"[\s,]+", typed.strip().lower()):
        if word.startswith("c") and word[1:].isdigit():
            n = int(word[1:])
            if 1 <= n <= len(report["crash"]):
                crashes.add(n - 1)
        elif word.isdigit() and 1 <= int(word) <= len(report["error_lines"]):
            lines.add(int(word) - 1)
    return lines, crashes


def _in_terminal(console, report: dict) -> Optional[str]:
    """The report printed in full, then Send / Leave out lines / Don't send; Send asks for a
    typed "send". The text to post, or None."""
    from minni_code import safety

    lines: set = set()
    crashes: set = set()
    while True:
        shown = without(report, lines, crashes)
        text = body(shown)
        console.print("This is the report, exactly as it would be sent to minniai.com:")
        if shown["feedback"]:
            console.print(FEEDBACK_NOTE, style="yellow", markup=False)
        console.print(text, markup=False, highlight=False)
        console.print(_sent_as(), style="dim", markup=False)
        numbered = _line_list(shown)
        options = [("send", "Send"), ("dont", "Don't send")]
        if numbered:
            console.print("Error lines and crashes you can leave out:", markup=False)
            for row in numbered:
                console.print(row, markup=False)
            options.insert(1, ("leave", "Leave out lines"))
        pick = _choose(console, options, "dont")
        if pick == "leave":
            try:
                typed = safety.ask(
                    console, "Numbers to leave out (1 2 for lines, c1 for a crash): "
                )
            except (EOFError, KeyboardInterrupt):
                return None
            more_lines, more_crashes = _picked(typed or "", shown)
            # Numbers are of the list just shown; map them back to the report's places.
            kept_lines = [i for i in range(len(report["error_lines"])) if i not in lines]
            kept_crashes = [i for i in range(len(report["crash"])) if i not in crashes]
            lines |= {kept_lines[i] for i in more_lines}
            crashes |= {kept_crashes[i] for i in more_crashes}
            continue
        if pick != "send":
            return None
        try:
            typed = (safety.ask(console, CONFIRM) or "").strip().lower()
        except (EOFError, KeyboardInterrupt):
            return None
        return text if typed == "send" else None


def ai_answer(console, reader=None) -> Optional[bool]:
    """The report's `ai_ok`: the saved Always or Never, else the person's answer to AI_ASK
    (an app's choice card, the terminal's guarded menu, else a typed word). Always and Never
    are saved. None when they closed the question: nothing is sent then."""
    saved = ai_reading()
    if saved != "ask":
        return saved == "always"
    from minni_code import safety
    from minni_code.cli.ui import clean
    from minni_code.core import interrupt

    pick = None
    if reader is not None and getattr(reader, "can_choose", lambda: False)():
        header = safety._ansi(console, f"[bold]{clean(AI_ASK)}[/bold] [dim]{clean(AI_WHY)}[/dim]")
        letters = {"y": "yes", "n": "no", "a": "always"}
        with interrupt.paused():
            try:
                pick = reader.choose(AI_OPTIONS, "no", letters, header=header, guard=True)
            except (EOFError, KeyboardInterrupt):
                return None
    else:
        console.print(AI_WHY, style="dim", markup=False)
        prompt = f"{AI_ASK} (y = yes for this report, n = no for this report, always, never): "
        try:
            typed = (safety.ask(console, clean(prompt)) or "").strip().lower()
        except (EOFError, KeyboardInterrupt):
            return None
        pick = {"y": "yes", "yes": "yes", "n": "no", "no": "no", "a": "always"}.get(typed, typed)
    if pick in ("always", "never"):
        set_ai_reading(pick)
        console.print(AI_SAVED.format(answer="yes" if pick == "always" else "no"), style="dim")
        return pick == "always"
    if pick in ("yes", "no"):
        return pick == "yes"
    return None


def _in_app(reader, report: dict) -> Optional[str]:
    """The app's preview card: the exact JSON, a Leave out box on each error line and crash,
    Send or Don't send. Its answer carries the text it showed, which must be the report with
    those lines taken out, byte for byte."""
    from minni_code import account

    answer = reader.report_preview(
        {"text": body(report), "account": account.email() or None, "note": FEEDBACK_NOTE}
    )
    if not answer or answer.get("send") is not True:
        return None
    text = body(without(report, answer.get("leave_lines") or [], answer.get("leave_crashes") or []))
    if answer.get("text") != text:
        raise _Refused(Outcome(False, CHANGED))
    return text


def offer(
    console,
    cfg=None,
    auto=None,
    feedback: Optional[str] = None,
    ask_text: Optional[Callable[[str], Optional[str]]] = None,
    roots=(),
    http=None,
    ask: Optional[Callable[[], str]] = None,
) -> Optional[Outcome]:
    """Show a report and send it on the person's Send: /report, `minnicode report --send` and
    Settings' "Send a report now". Returns how the send ended, or None when nothing was sent."""
    if child():
        console.print(CHILD, style="dim", markup=False)
        return None
    if _unwatched(auto):
        console.print(UNWATCHED, style="dim", markup=False)
        return None
    if not may_send(console, cfg, auto, ask):
        return None
    if feedback is None and ask_text is not None:
        try:
            feedback = ask_text(FEEDBACK_ASK)
        except (EOFError, KeyboardInterrupt):
            feedback = None
        if feedback is None:
            console.print(NOT_SENT, style="dim", markup=False)
            return None
    from minni_code.cli.input import active_reader

    reader = getattr(console, "reader", None) or active_reader()
    report = build(feedback or "", front_end(console), roots)
    if is_empty(report):
        console.print(f"{EMPTY} {NOT_SENT}", style="dim", markup=False)
        return None
    ai_ok = ai_answer(console, reader)
    if ai_ok is None:
        console.print(NOT_SENT, style="dim", markup=False)
        return None
    report["ai_ok"] = ai_ok
    try:
        if callable(getattr(reader, "report_preview", None)):
            text = _in_app(reader, report)
        else:
            text = _in_terminal(console, report)
    except _Refused as e:
        _record("report_refused", 0)
        console.print(e.outcome.text, style="yellow", markup=False)
        return e.outcome
    if text is None:
        console.print(NOT_SENT, style="dim", markup=False)
        return None
    outcome = send(text, http)
    if outcome.ok and callable(getattr(reader, "report_sent", None)):
        # The app's Sent card: the id with Copy, the delete-by day and the address to quote it.
        reader.report_sent(
            {
                "report_id": outcome.report_id,
                "delete_after": outcome.delete_after[:10],
                "contact": CONTACT,
                "newer": outcome.newer or None,
            }
        )
    else:
        console.print(outcome.text, style="green" if outcome.ok else "yellow", markup=False)
    return outcome


def main(argv: list) -> int:
    """`minnicode report --send [feedback words]`."""
    from rich.console import Console

    console = Console(highlight=False)
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        console.print(NEEDS_TERMINAL, markup=False)
        return 1
    words = " ".join(a for a in argv if a != "--send").strip()
    outcome = offer(
        console,
        feedback=words or None,
        ask_text=lambda prompt: console.input(prompt + " "),
        roots=(os.getcwd(),),
    )
    return 0 if outcome is not None and outcome.ok else 1
