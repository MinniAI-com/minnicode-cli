"""What a key looks like: the one list of it.

What a command prints is hidden from the model by it, a report and a record are cleaned by it, a
long text is cut by it, and no memory is saved with one in it (safety/redact.py, memory/compile.py).
A new kind of key is a row here and nowhere else."""

from __future__ import annotations

import re
from typing import Iterator, NamedTuple


class Kind(NamedTuple):
    name: str  # what a person calls it
    start: str  # how each one begins, a pattern
    body: str  # a character of the rest
    size: str  # how many of those
    in_words: bool = False  # `task-...` holds "sk-": one counts only where a word starts
    a_word: bool = False  # `hf_transfer` is a package: a short one at a cut is left


_WIDE = "[A-Za-z0-9_-]"
_PLAIN = "[A-Za-z0-9]"

# The first row that fits says what it is.
# not report words
KINDS = (
    Kind("NVIDIA key", "nvapi-", _WIDE, "{20,}"),
    Kind("Anthropic key", "sk-ant-", _WIDE, "{20,}"),
    Kind("OpenRouter key", "sk-or-", _WIDE, "{20,}"),
    Kind("API key", "sk-", _WIDE, "{20,}", in_words=True),
    Kind("GitHub token", "gh[pousr]_", _PLAIN, "{30,}"),
    Kind("GitHub token", "github_pat_", "[A-Za-z0-9_]", "{30,}"),
    Kind("AWS key", "AKIA", "[0-9A-Z]", "{16}", in_words=True),
    Kind("Slack token", "xox[abposr]-", "[A-Za-z0-9-]", "{10,}"),
    Kind("Google key", "AIza", _WIDE, "{35}", in_words=True),
    Kind("Stripe key", "[rs]k_(?:live|test)_", "[A-Za-z0-9_]", "{10,}"),
    Kind("npm token", "npm_", _PLAIN, "{30,}", in_words=True, a_word=True),
    Kind("Hugging Face token", "hf_", _PLAIN, "{30,}", in_words=True, a_word=True),
    Kind(
        "GitLab token",
        "gl(?:pat|ptt|dt|rt|cbt|soat|agent|ft|imt)-",
        _WIDE,
        r"{20,}(?:\.[0-9a-z]{2}\.[0-9a-z]{9})?",
    ),
    Kind("Stripe webhook secret", "whsec_", "[A-Za-z0-9+/]", "{24,}=*"),
    Kind("PyPI token", "pypi-AgE", _WIDE, "{40,}"),
    Kind("SendGrid key", r"SG\.", _WIDE, r"{16,}\.[A-Za-z0-9_-]{30,}", in_words=True, a_word=True),
    Kind("Groq key", "gsk_", _PLAIN, "{30,}", in_words=True, a_word=True),
    Kind("xAI key", "xai-", _PLAIN, "{40,}", in_words=True, a_word=True),
    Kind("Docker token", "dckr_[op]at_", _WIDE, "{20,}"),
    Kind("DigitalOcean token", "do[opr]_v1_", "[0-9a-f]", "{40,}"),
)
# not report words
_JWT = r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}"
# not report words
_BEGIN = r"-----BEGIN [A-Z ]*PRIVATE KEY(?: BLOCK)?-----"
# not report words
_END = r"-----END [A-Z ]*PRIVATE KEY(?: BLOCK)?-----"

# Any of them, wherever it stands, and a value with a digit in it behind a name.
ANY = re.compile(
    "|".join(k.start + k.body + k.size for k in KINDS)
    + f"|{_JWT}|{_BEGIN}"
    + r"|(?i:\b(?:api[_-]?key|secret|token|password)\b\s*[:=]\s*['\"]?"
    r"(?=[A-Za-z_/+=-]*\d)[A-Za-z0-9_/+=-]{16,})"
)


def _begun(kind: Kind) -> str:
    more = rf"(?:\.{kind.body}*)*" if r"\." in kind.size else ""
    return kind.start + ("(?=[a-z]*[A-Z0-9])" if kind.a_word else "") + kind.body + "*" + more


# A key cut short at the very end of a text, too short for the pattern above. Not after a letter
# or a digit, so "task-" is no "sk-" key.
# not report words
CUT_SHORT = (
    rf"(?<![A-Za-z0-9])(?:{'|'.join(map(_begun, KINDS))}"
    r"|eyJ[A-Za-z0-9_-]+(?:\.[A-Za-z0-9_-]*){0,2})\Z"
)


# --- in what a command printed: only what is a key, and never a word that looks like one ------

# A key begins where a word does, or right behind an escape in a log's JSON (`\nsk-...`) or an
# address (`%3Dsk-...`): "task-1a2b..." is no "sk-" key.
# not report words
_AT_A_START = r"(?:(?<![A-Za-z0-9])|(?<=\\[nrt])|(?<=%[0-9A-Fa-f]{2}))"
_KEYS = re.compile(
    "|".join(
        (_AT_A_START if k.in_words else "") + f"(?P<k{n}>{k.start}(?P<b{n}>{k.body}{k.size}))"
        for n, k in enumerate(KINDS)
    )
)
_SIGN_IN = re.compile(_AT_A_START + _JWT.removeprefix(r"\b") + r"(?:\.[A-Za-z0-9_-]*){0,2}")

# not report words
_VALUE = r"(?P<value>[A-Za-z0-9_/+=.:~-]{16,})"
# not report words
_NAMES = r"(?P<name>(?i:api[_-]?key|secret|token|password|passwd))"
# TOKEN=, "accessToken":, AWS_SECRET_ACCESS_KEY=, <password>; not tokenizer: or secrets:.
# not report words
NAME = (
    _NAMES
    + r"(?P<rest>(?:[_.-][\w.-]{0,40}|[A-Z]\w{0,40})?)\\*[\"'`]?[ \t]*(?:=>|:=|[:=]|(?<=\w)>)"
)
_NAMED = re.compile(NAME + r"[ \t]*\\*[\"'`]?" + _VALUE + r"(?!\()")
_FLAG = re.compile(rf"--(?:[\w-]{{1,30}}-)?{_NAMES}[ \t]+[\"']?" + _VALUE)  # as `ps` shows it
# The one id that signs in: HashiCorp Vault's secret_id. It is known by its form, a UUID, because
# AWS's SecretId is a name and an app's client_secret_id only lists one. Vault prints it in a table,
# with blanks behind the name.
# not report words
SECRET_ID = (
    r"(?<!(?i:client)[_-])(?<!(?i:client))(?:(?i:secret[_-]id)|secretId|(?<=[a-z])SecretId)"
    r"\\*[\"'`]?(?:[ \t]*(?:=>|:=|[:=])[ \t]*|[ \t]+)\\*[\"'`]?"
)
_SECRET_ID = re.compile(
    SECRET_ID + r"(?P<value>[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12})(?![\w-])"
)
# Two names that hold one of those words and no secret: the token of the next page, without which
# nobody can go on through a long list (nextPageToken), and what a key is listed by (api_key_id).
# A Facebook page's token is one: FB_PAGE_TOKEN.
# not report words
_A_PAGES_OWN = re.compile(
    r"(?:(?<![A-Za-z0-9])|(?<=_))(?i:fb|facebook|meta|instagram|ig|messenger)[_-]?(?i:page[_-]?token)\Z"
)
_NO_SECRET = re.compile(
    r"(?i:next|page|continuation|pagination|starting|next[_-]?sync)[_-]?(?i:token)\Z"
    r"|[_-](?i:id)\Z|(?<=[a-z])I[dD]\Z"
)
_NAME_BEFORE = re.compile(r"[\w-]*\Z")
_BEARER = re.compile(r"\b(?i:bearer)[ \t]+" + _VALUE)
_BASIC = re.compile(
    r"(?i:authorization)[\"']?[ \t]*[:=][ \t]*[\"']?(?i:basic)[ \t]+(?P<value>[A-Za-z0-9+/]{6,}=*)"
)
# scheme://user:password@host. Not a port, nor an image's digest (nginx:1.25@sha256:...).
_ADDRESS = re.compile(
    r"://[^\s/:\"'<>`?#]*:(?!\d{1,5}[/?#\\,;)])(?P<value>[^\s/\"'<>`]+)@(?!sha\d+:)(?=[\w\[$%{(.-])"
)
# A database on this computer or in its own containers. A plain word is its password in every
# docker-compose file, and the model cannot set the project up without it.
_LOCAL = re.compile(
    r"(?:(?:localhost|127(?:\.\d+){3}|\[::1\]|host\.docker\.internal|[\w-]+)(?::\w+)?(?:,|\Z))+"
)
_HOSTS = re.compile(r"(?:\[[0-9a-fA-F:]*\]|[\w.:,%-])*")
# What stands for a password there: ${PW}, $PW, %PW%, {pw}, %s, ***.
_STANDS_FOR_IT = re.compile(
    r"\$\{.*\}|\$\(.*\)|\$\w+|%\w+%|%(?:\(\w+\))?s|\{.*\}|\[.*\]|:?[*.]+|[xX]{3,}|:\w+"
)

_SEGMENT = re.compile(r"[A-Z]?[a-z]+|[A-Z]+|\d+")
_WORD = re.compile(r"[A-Z]?[a-z]+\d{0,3}|[A-Z]+\d{0,3}|\d+")


def _parts(value: str) -> list[str]:
    """What is left of a value without the words and numbers of a name."""
    return [p for p in re.split(r"[^A-Za-z0-9]+", value) if p and not _WORD.fullmatch(p)]


def made(value: str) -> bool:
    """Whether a machine made it: letters and digits in no order, as in a key, and not a name
    (`generate_token_v2`) or a sentence. Asked of a value that only its name says is a secret."""
    parts = _parts(value)
    size = sum(map(len, parts))
    if size < 8:
        return False
    pieces = [piece for part in parts for piece in _SEGMENT.findall(part)]
    numbers = sum(piece.isdigit() for piece in pieces)
    return numbers >= 3 or size < (2.3, 3.5, 4.5)[numbers] * len(pieces)


def _signs_in(value: str) -> bool:
    """`Basic` and what it holds: a name, a colon and a password."""
    import base64

    whole = value.rstrip("=")
    try:
        said = base64.b64decode(whole[: len(whole) // 4 * 4]).decode("utf-8")
    except ValueError:
        return False
    return ":" in said and said.isprintable()


_LOOK = 20_000  # no private key is longer
_BEGINS, _ENDS = re.compile(_BEGIN), re.compile(_END)
_LINE = re.compile(r"[A-Za-z0-9+/]{40,}={0,2}")
# The rest of a text that ends inside one, in its last line too.
_REST = re.compile(r"(?:\\+[nrt]|[\sA-Za-z0-9+/=])*(?:-{1,5}(?:E[A-Z ]*-{0,4})?)?\Z")


def blocks(text: str) -> Iterator[tuple[int, int]]:
    """Each private key from its BEGIN line to its END line, or as far as it goes when that is
    missing. Two lines that only name the marks, as this file does, are none."""
    at = 0
    while begin := _BEGINS.search(text, at):
        start, at = begin.span()
        end = _ENDS.search(text, at, at + _LOOK)
        if end:
            lines = sum(len(m.group()) for m in _LINE.finditer(text, at, end.start()))
            held = re.sub(r"\\+[nrt]|\s", "", text[at : end.start()])
            if lines and lines * 2 >= len(held):
                at = end.end()
                yield start, at
                continue
        upto = at
        while line := _LINE.search(text, upto, upto + 200):
            upto = line.end()
        if upto > at:
            at = upto if not _REST.match(text, upto) else len(text)
            yield start, at


def found(text: str) -> list[tuple[int, int, str]]:
    """(start, end, what it is) of every key in a text, and of every password in an address, in
    order, none inside another."""
    spans = [(a, b, "private key") for a, b in blocks(text)]
    for m in _KEYS.finditer(text):
        n = int(m.lastgroup[1:]) if m.lastgroup else 0
        kind = KINDS[n]
        # `sk-container-id-12` is a page's, and `ghp_xxxxxxxx` stands for a key in a text.
        if _parts(m[f"b{n}"]) or kind.body == "[0-9A-Z]":
            spans.append((*m.span(), kind.name))
    spans += [(*m.span(), "sign-in token") for m in _SIGN_IN.finditer(text)]
    for m in _ADDRESS.finditer(text):
        hosts = _HOSTS.match(text, m.end())[0].rstrip(".,:")
        plain = _LOCAL.fullmatch(hosts) and not made(m["value"])
        if not plain and not _STANDS_FOR_IT.fullmatch(m["value"]):
            spans.append((*m.span("value"), "password"))
    for pattern in (_NAMED, _FLAG, _BEARER, _BASIC):
        sure = _signs_in if pattern is _BASIC else made
        for m in pattern.finditer(text):
            value = m["value"].rstrip(".:")
            if sure(value) and not _no_secret(_whole_name(text, m)):
                a = m.start("value")
                spans.append((a, a + len(value), _called(m)))
    spans += [(*m.span("value"), "secret") for m in _SECRET_ID.finditer(text)]
    kept: list[tuple[int, int, str]] = []
    # Of two that begin at one place the list's own name for it stays: it says more.
    for a, b, name in sorted(spans, key=lambda s: s[0]):
        if kept and a < kept[-1][1]:
            first = kept[-1]
            kept[-1] = (first[0], max(first[1], b), first[2])
        else:
            kept.append((a, b, name))
    return kept


def _no_secret(name: str) -> bool:
    return bool(_NO_SECRET.search(name)) and not _A_PAGES_OWN.search(name)


def _whole_name(text: str, m: re.Match) -> str:
    """The name a value stands behind, with what is before and after the word that was found."""
    if "name" not in m.groupdict():
        return ""
    start = m.start("name")
    before = _NAME_BEFORE.search(text[max(0, start - 40) : start])[0]
    return before + m["name"] + (m.groupdict().get("rest") or "")


def _called(m: re.Match) -> str:
    name = (m.groupdict().get("name") or "").lower()
    if name.startswith("pass") or m.re is _BASIC:
        return "password"
    return {"secret": "secret", "token": "token"}.get(name, "token" if m.re is _BEARER else "key")


# The end of a text that is still being printed: a name and the first part of its value.
_VALUE_BEGUN = re.compile(
    rf"(?:{NAME}(?:[ \t]*\\*[\"'`]?[A-Za-z0-9_/+=.:~-]+|(?<==))|\b(?i:bearer)[ \t]+[^\s\"']+"
    rf"|{SECRET_ID}[0-9a-fA-F-]{{0,36}})\Z"
)
_CUT_SHORT = re.compile(CUT_SHORT + r"|://[^/\s:@]*:(?!\d{1,5}\Z)[^/\s@\"']+\Z")


def unfinished(text: str) -> int:
    """Where a key begins that may go on in what a program prints next, else the text's length."""
    looked = text[-_LOOK:]
    before = len(text) - len(looked)
    starts = [a for a, b, _ in found(looked) if b == len(looked)]
    starts += [m.start() for m in (_VALUE_BEGUN.search(looked), _CUT_SHORT.search(looked)) if m]
    for begin in _BEGINS.finditer(looked):
        if _REST.match(looked, begin.end()):
            starts.append(begin.start())
    return before + min(starts, default=len(looked))
