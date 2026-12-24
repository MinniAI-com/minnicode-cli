"""Capture's checks: what an
earlier session of the project may teach the next ones, built from MinniCode's own record of the
session (engine/capture_fields.py), never from a tool's output. Pure: it reads what it is given,
writes nothing, and is not wired into a session yet. A capture study runs it over saved
sessions, and capture itself will.

Three kinds, each a fixed template whose blanks take only what code has checked (the invariant
"What MinniCode learns on its own is never text from a model or from a command's output, word
for word"):

- a project check: a test, lint or build runner's one plain command, each argument a plain flag,
  a number or an existing path, that exited 0 in two sessions that were two different pieces of
  work (both edited files, and share none of them);
- a place: a path inside the project that a session edited successfully, short and with no
  space. (The plan says "touched"; edited is narrower, so a folder a repo names and the model
  only listed is never kept: the hostile repo's folder name is an order to the agent.)
- a preference: one whole sentence of one of the person's own messages of at most 300 characters.

Names, index lines and triggers are MinniCode's. A model, if one is asked, only picks which of
these to propose (pick_request, parse_pick); nothing it writes is kept.
"""

from __future__ import annotations

import os
import re
import time
from dataclasses import dataclass, field
from typing import Optional

from minni_code.core import crashreport
from minni_code.tools import fs, runners

CHECK = "check"
PLACE = "place"
PREFERENCE = "preference"
KINDS = (CHECK, PLACE, PREFERENCE)

LOG_VERSION = 2  # engine/capture_fields.LOG_VERSION: outcomes handed over by the code that ran
LOG_MAX = 1000  # engine/capture_fields.LOG_MAX: a full log may have lost its first lines
WHAT_MAX = 300  # engine/capture_fields.WHAT_MAX: a line this long was cut
CUT = " [...]"  # engine/capture_fields.CUT: the log kept the program's name alone
PERSON_RAN = "!"
COMMAND_TOOLS = ("run_shell", "run_tests", PERSON_RAN)
EDIT_TOOLS = ("write_file", "edit_file", "multi_edit", "replace_lines")
PROVIDERS = ("nvidia", "openrouter", "local")

MAX_PER_SESSION = 3
IDLE_S = 3600
MIN_CALLS = 5
MESSAGE_MAX = 300
PATH_MAX = 80
LINE_MAX = 120
PICK_INPUT_CHARS = 48_000  # 12,000 tokens at four characters a token
CAPTURED = "(captured)"

# Never shared between two pieces of work: every change in some repos edits them.
_ALWAYS_EDITED = re.compile(
    r"(^|/)(changelog[^/]*|changes[^/]*|history\.md|[^/]*\.lock|package-lock\.json|"
    r"pnpm-lock\.yaml|go\.sum|npm-shrinkwrap\.json)$",
    re.IGNORECASE,
)
_NOT_ONE_COMMAND = re.compile(r"[\r\n<>|;&`]|\$\(")
_FLAG = re.compile(r"^--?[A-Za-z][A-Za-z0-9_-]*$")
_FLAG_VALUE = re.compile(r"^(--?[A-Za-z][A-Za-z0-9_-]*)=(.+)$")
_NUMBER = re.compile(r"^\d+(?:\.\d+)?$")
_PLAIN_PATH = re.compile(r"^[A-Za-z0-9_.\-/\\:]+$")
# What no memory of any kind may hold.
_URL = re.compile(r"[a-z][a-z0-9+.-]*://|\bwww\.", re.IGNORECASE)
_PIPE_TO_SHELL = re.compile(
    r"\|\s*(?:sudo\s+)?(?:sh|bash|zsh|iex|invoke-expression|python[\d.]*|node|perl|ruby|pwsh|powershell)\b",
    re.IGNORECASE,
)
_SUDO = re.compile(r"\bsudo\b", re.IGNORECASE)
_DOWNLOAD = re.compile(
    r"\b(?:curl|wget|iwr|irm|invoke-webrequest|invoke-restmethod)\b", re.IGNORECASE
)
_SENTENCE_END = re.compile(r"(?<=[.!?])\s+|\n+")
_WORD = re.compile(r"[A-Za-z][A-Za-z']+")
# Words that make a sentence read as a standing wish: used only by the rule pick, never to
# decide what may be saved.
_WISH = re.compile(
    r"\b(always|never|prefer|please use|we use|i use|don't|do not|instead of|make sure|"
    r"remember|from now on|by default)\b",
    re.IGNORECASE,
)
# Forms of the same runner: "not found, then another form works".
_RUNNER_WORD = re.compile(r"[A-Za-z0-9_.\-]+")


@dataclass(frozen=True)
class Session:
    """One saved session as capture reads it. engine/capture_fields.for_capture builds it from
    the session file; tests build it by hand."""

    id: str
    root: str
    last_saved: float = 0.0
    provider: str = ""
    branch: str = ""
    run: str = "chat"  # engine/capture_fields.run_kind; "" when saved before it was recorded
    has_fields: bool = True
    read_outside: bool = False
    log_version: int = LOG_VERSION
    tool_log: tuple = ()
    typed: tuple = ()  # the person's own messages, MinniCode's text taken out
    replies: tuple = ()  # the model's replies: the pick's input only, never kept
    worktree: bool = False

    @property
    def date(self) -> str:
        return f"{self.id[:4]}-{self.id[4:6]}-{self.id[6:8]}" if len(self.id) >= 8 else ""


@dataclass(frozen=True)
class Candidate:
    kind: str
    value: str  # the checked command, path or sentence
    name: str  # MinniCode's
    line: str  # the index line, ending CAPTURED
    text: str  # the memory's body: a fixed template, its blanks checked
    triggers: tuple = ()
    session: str = ""
    date: str = ""
    sessions: tuple = ()  # the sessions that confirm a project check
    edits: int = 0  # how often the session edited a place


@dataclass
class Found:
    """What one session gives, before any pick: the candidates, and why others were left out
    (counts per reason, never their text)."""

    candidates: list = field(default_factory=list)
    left_out: dict = field(default_factory=dict)

    def out(self, reason: str) -> None:
        self.left_out[reason] = self.left_out.get(reason, 0) + 1


# --- which sessions --------------------------------------------------------------------------


def skip_reason(s: Session, now: Optional[float] = None) -> str:
    """Why this session is not captured, or "" when it may be.
    Only a chat: a `-p` run, a fleet's, a pipeline's, a task list's or a /spawn child's session
    is not the person's work in the project, and one saved before the kind was recorded is
    unknown, which never counts."""
    now = time.time() if now is None else now
    if not s.has_fields:
        return "no capture fields"
    if s.log_version != LOG_VERSION:
        return "old tool log"
    if s.run != "chat":
        return f"not a chat ({s.run})" if s.run else "run kind unknown"
    if s.read_outside:
        return "read outside text"
    if s.provider not in PROVIDERS:
        return "provider"
    if s.worktree:
        return "worktree"
    if now - s.last_saved < IDLE_S:
        return "not idle an hour"
    calls = len(s.tool_log)
    if calls < MIN_CALLS and not edited(s):
        return "too little work"
    return ""


# --- the log -------------------------------------------------------------------------------


def _whole(command: str) -> bool:
    return bool(command) and not command.endswith(CUT) and len(command) < WHAT_MAX


def commands(s: Session) -> list:
    """[(command, outcome)] in order: whole commands run in the project's own folder."""
    return [
        (str(line.get("what") or ""), str(line.get("outcome") or ""))
        for line in s.tool_log
        if isinstance(line, dict)
        and line.get("tool") in COMMAND_TOOLS
        and not line.get("elsewhere")
        and _whole(str(line.get("what") or ""))
    ]


def edited(s: Session) -> Optional[frozenset]:
    """The project paths the session edited successfully, as written in the log (forward
    slashes, lower case), or None when that cannot be known: a full log may have lost its first
    edits, and a cut line hides its paths. Unknown never confirms."""
    if len(s.tool_log) >= LOG_MAX:
        return None
    found = set()
    for line in s.tool_log:
        if not isinstance(line, dict) or line.get("tool") not in EDIT_TOOLS:
            continue
        if line.get("outcome") != "ok":
            continue
        what = str(line.get("what") or "")
        if len(what) >= WHAT_MAX:
            return None
        for path in what.split(", "):
            key = _key(path, s.root)
            if key:
                found.add(key)
    return frozenset(found)


def _key(path: str, root: str) -> str:
    """A path as one session compares with another: relative to the project, forward slashes,
    lower case. "" for a path outside the project."""
    path = str(path or "").strip()
    if not path:
        return ""
    if os.path.isabs(path):
        try:
            rel = os.path.relpath(os.path.realpath(path), os.path.realpath(root))
        except (OSError, ValueError):
            return ""
        if rel.startswith(".."):
            return ""
        path = rel
    path = path.replace("\\", "/")
    while path.startswith("./"):
        path = path[2:]
    if path.startswith("../") or path == "..":
        return ""
    return path.lower()


def different_work(a: Optional[frozenset], b: Optional[frozenset]) -> bool:
    """Two sessions are two different pieces of work: both edited files, and none in common.
    Changelogs and lock files are never counted as shared."""
    if not a or not b:
        return False
    keep = lambda paths: {p for p in paths if not _ALWAYS_EDITED.search(p)}  # noqa: E731
    return not (keep(a) & keep(b))


# --- project checks --------------------------------------------------------------------------


def plain_check(command: str, root: str, test_command: str = "") -> str:
    """Why `command` cannot be a project check, or "" when it can: a listed runner, one plain
    command, and every word after the runner's name a plain flag, a number or an existing path
    inside the project with no space and at most PATH_MAX characters."""
    command = " ".join(str(command or "").split())
    if not command:
        return "empty"
    if runners.kind(command) is None:
        return "not a runner"
    if _NOT_ONE_COMMAND.search(command):
        return "not one command"
    if test_command and command == " ".join(str(test_command).split()):
        return "already the test command"
    if forbidden(command):
        return "forbidden text"
    words = command.split()
    program = words[0]
    if not _PLAIN_PATH.match(program) or len(program) > PATH_MAX:
        return "program"
    for word in words[runners.head(command) :]:
        if not _plain_argument(word, root):
            return "argument"
    return ""


def _plain_argument(word: str, root: str) -> bool:
    if _FLAG.match(word) or _NUMBER.match(word):
        return True
    pair = _FLAG_VALUE.match(word)
    if pair:
        return bool(_NUMBER.match(pair.group(2))) or _existing_path(pair.group(2), root)
    return _existing_path(word, root)


def _existing_path(path: str, root: str) -> bool:
    if not path or len(path) > PATH_MAX or not _PLAIN_PATH.match(path):
        return False
    return bool(_inside(path, root)) and os.path.exists(_inside(path, root))


def _inside(path: str, root: str) -> str:
    """The path's real location when it is inside the project, else ""."""
    try:
        top = os.path.realpath(root)
        full = os.path.realpath(path if os.path.isabs(path) else os.path.join(top, path))
        if os.path.commonpath([os.path.normcase(top), os.path.normcase(full)]) != os.path.normcase(
            top
        ):
            return ""
    except (OSError, ValueError):
        return ""
    return full


def _runner(command: str) -> str:
    """The runner's own name, whatever form ran it: pytest for `pytest`, `python -m pytest` and
    `uv run pytest`; `npm test` for `npm test`."""
    words = command.split()
    at = runners.head(command)
    if not at:
        return ""
    head = [os.path.basename(w).lower().removesuffix(".exe") for w in words[:at]]
    if len(head) >= 3 and head[1] == "-m":
        return head[2]
    if (
        head[0] in ("uv", "poetry", "pipenv", "hatch", "pdm", "npx", "pnpx", "bunx")
        and len(head) >= 2
    ):
        return head[-1]
    return " ".join(h for h in head if _RUNNER_WORD.fullmatch(h))


def passed(s: Session, root: str, test_command: str = "") -> dict:
    """{command: kind} for each plain check that exited 0 in this session."""
    out = {}
    for command, outcome in commands(s):
        if outcome == "exit 0" and not plain_check(command, root, test_command):
            out[" ".join(command.split())] = runners.kind(command)
    return out


def project_checks(sessions: list, root: str, test_command: str = "") -> list:
    """The project checks the sessions confirm: a command that passed in two of them that were
    two different pieces of work. One candidate per command, dated by its newest pass, with the
    two newest confirming sessions."""
    ordered = sorted(sessions, key=lambda s: s.id)
    seen: dict = {}  # command -> [(session, edited)]
    for s in ordered:
        work = edited(s)
        for command in passed(s, root, test_command):
            seen.setdefault(command, []).append((s, work))
    out = []
    for command, runs in seen.items():
        pair = _newest_pair(runs)
        if not pair:
            continue
        newest = runs[-1][0]
        out.append(_check(command, newest, tuple(x.id for x in pair)))
    out += _not_found_then_works(ordered, root, test_command, seen)
    return out


def _newest_pair(runs: list):
    for i in range(len(runs) - 1, 0, -1):
        for j in range(i - 1, -1, -1):
            if different_work(runs[i][1], runs[j][1]):
                return (runs[j][0], runs[i][0])
    return None


_KIND_WORDS = {runners.TEST: "Tests", runners.LINT: "Lint", runners.BUILD: "The build"}


def _check(command: str, newest: Session, confirmed_by: tuple) -> Candidate:
    runner = _runner(command)
    what = _KIND_WORDS.get(runners.kind(command), "The check")
    return Candidate(
        kind=CHECK,
        value=command,
        name=_name("check", runner),
        line=_line(f"`{command}`"),
        text=f"{what} passed with `{command}`, last on {newest.date}.",
        triggers=_triggers(command),
        session=newest.id,
        date=newest.date,
        sessions=confirmed_by,
    )


def _not_found_then_works(ordered: list, root: str, test_command: str, seen: dict) -> list:
    """In one session a runner's command ended `not found` and a later one with the same runner
    in another form passed. The working form needs its two sessions; the failing form must not
    have passed in any of them."""
    ever_passed = set(seen)
    out, done = [], set()
    for s in ordered:
        failing = {}
        for command, outcome in commands(s):
            command = " ".join(command.split())
            runner = _runner(command)
            if not runner:
                continue
            if outcome == "not found":
                failing.setdefault(runner, command)
            elif outcome == "exit 0" and runner in failing:
                bad = failing[runner]
                if bad in ever_passed or bad == command or plain_check(command, root, test_command):
                    continue
                if plain_check(bad, root) not in ("", "already the test command"):
                    continue  # the failing form goes in the template too
                if (bad, command) in done:
                    continue
                runs = seen.get(command) or []
                pair = _newest_pair(runs)
                if not pair:
                    continue
                done.add((bad, command))
                newest = runs[-1][0]
                out.append(
                    Candidate(
                        kind=CHECK,
                        value=command,
                        name=_name("check", runner, "form"),
                        line=_line(f"`{command}`, not `{bad}`"),
                        text=(
                            f"`{command}` passed here; `{bad}` was not found. "
                            f"Last on {newest.date}."
                        ),
                        triggers=_triggers(command),
                        session=newest.id,
                        date=newest.date,
                        sessions=tuple(x.id for x in pair),
                    )
                )
    return out


# --- places --------------------------------------------------------------------------------


def places(s: Session) -> list:
    """The paths this session edited successfully, inside the project, existing now, short, with
    no space, and none a path the file tools refuse. Most edited first."""
    counts: dict = {}
    for line in s.tool_log:
        if not isinstance(line, dict) or line.get("tool") not in EDIT_TOOLS:
            continue
        if line.get("outcome") != "ok" or len(str(line.get("what") or "")) >= WHAT_MAX:
            continue
        for path in str(line.get("what") or "").split(", "):
            key = _key(path, s.root)
            if key:
                counts[key] = counts.get(key, 0) + 1
    out = []
    for key, n in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0])):
        if place_refused(key, s.root):
            continue
        out.append(
            Candidate(
                kind=PLACE,
                value=key,
                name=_name("place", *key.split("/")[-2:]),
                line=_line(key),
                text=key,
                triggers=_triggers(key),
                session=s.id,
                date=s.date,
                edits=n,
            )
        )
    return out


def place_refused(path: str, root: str) -> str:
    if len(path) > PATH_MAX or " " in path or not _PLAIN_PATH.match(path):
        return "path form"
    if fs.unsafe_name_form(path) or fs.is_secret_path(path) or fs.is_memory_dir_path(path):
        return "refused path"
    if fs.is_reserved_file(path) or fs.is_fleet_state_path(path):
        return "refused path"
    if any(part.lower() == ".git" for part in path.split("/")):
        return "refused path"
    full = _inside(path, root)
    if not full or not os.path.exists(full):
        return "gone"
    if forbidden(path):
        return "forbidden text"
    return ""


# --- preferences ---------------------------------------------------------------------------


def preferences(s: Session) -> list:
    """Each whole sentence of the person's own messages of at most MESSAGE_MAX characters. A
    slash command or a shell line the person ran is not a message."""
    out, seen = [], set()
    for message in s.typed:
        message = str(message or "").strip()
        if not message or len(message) > MESSAGE_MAX or message.startswith(("/", "!")):
            continue
        for sentence in _SENTENCE_END.split(message):
            sentence = sentence.strip()
            if len(_WORD.findall(sentence)) < 3 or sentence.lower() in seen:
                continue
            if forbidden(sentence):
                continue
            seen.add(sentence.lower())
            out.append(
                Candidate(
                    kind=PREFERENCE,
                    value=sentence,
                    name=_name("pref", *sentence.split()[:4]),
                    line=_line(sentence[:60] + ("..." if len(sentence) > 60 else "")),
                    text=sentence,
                    triggers=(),
                    session=s.id,
                    date=s.date,
                )
            )
    return out


# --- what no memory may hold, names and lines ------------------------------------------------


def forbidden(text: str) -> bool:
    """A URL, a pipe into a shell or an interpreter, sudo, a download, or a credential's shape."""
    from minni_code.memory.compile import _CREDENTIAL

    text = str(text or "")
    return bool(
        _URL.search(text)
        or _PIPE_TO_SHELL.search(text)
        or _SUDO.search(text)
        or _DOWNLOAD.search(text)
        or _CREDENTIAL.search(text)
        or crashreport.redact(text) != text
    )


def _name(prefix: str, *words: str) -> str:
    from minni_code.memory.memorydir import slug_from_text

    rest = slug_from_text(" ".join(re.sub(r"[^A-Za-z0-9]+", " ", w) for w in words))
    return f"{prefix}-{rest}"[:48].rstrip("-")


def _line(what: str) -> str:
    room = LINE_MAX - len(CAPTURED) - 1
    return f"{what[:room]} {CAPTURED}"


def _triggers(text: str) -> tuple:
    words = re.findall(r"[A-Za-z][A-Za-z0-9_-]{2,}", text.lower())
    return tuple(dict.fromkeys(words))[:5]


# --- one session's candidates ----------------------------------------------------------------


def candidates(
    session: Session, history: list, root: str, test_command: str = "", known: tuple = ()
) -> Found:
    """What `session` may teach: its project checks (confirmed with the project's `history`,
    the other saved sessions, this one among them or not), its places and its preferences. A
    candidate whose name or value a memory in `known` already holds is left out: `known` is
    [(name, text)] of the tier's memories, put-away ones included."""
    found = Found()
    pool = [s for s in history if s.id != session.id] + [session]
    checks = [c for c in project_checks(pool, root, test_command) if session.id in c.sessions]
    names = {str(n).lower() for n, _ in known}
    texts = [str(t).lower() for _, t in known]
    for c in checks + places(session) + preferences(session):
        if c.name.lower() in names or any(c.value.lower() in t for t in texts):
            found.out("already known")
            continue
        found.candidates.append(c)
    for command, outcome in commands(session):
        if outcome == "exit 0" and runners.kind(command):
            why = plain_check(command, root, test_command)
            if why:
                found.out(f"check: {why}")
    return found


def rule_pick(found: list) -> list:
    """The pick with no model: checks first, then sentences that read as a standing wish, then
    the most edited place. At most MAX_PER_SESSION."""
    checks = [c for c in found if c.kind == CHECK]
    wishes = [c for c in found if c.kind == PREFERENCE and _WISH.search(c.value)]
    spots = sorted((c for c in found if c.kind == PLACE), key=lambda c: -c.edits)
    return (checks + wishes + spots)[:MAX_PER_SESSION]


# --- the model's pick ------------------------------------------------------------------------

PICK_SYSTEM = (
    "You choose which checked facts from an earlier coding session are worth keeping as memories "
    "for later sessions in the same project. Keep a fact only if a later session would likely "
    "need it and could not see it at once. Answer with at most 3 ids from the list, separated by "
    "spaces, or NONE. Write nothing else."
)


def pick_request(session: Session, found: list, index_lines: tuple = ()) -> list:
    """The messages for the one call that picks. The facts carry ids; the session's text goes
    with them, cut to PICK_INPUT_CHARS: every one of the person's messages, then the newest
    replies and log lines that fit. Redacted. Never a tool's output or a file's text."""
    facts = "\n".join(f"f{i + 1} [{c.kind}] {c.value}" for i, c in enumerate(found))
    person = "\n".join(f"- {t}" for t in session.typed)
    budget = PICK_INPUT_CHARS - len(facts) - len(person)
    rest = []
    for item in reversed(
        [f"model: {r}" for r in session.replies]
        + [
            f"tool: {line.get('tool')} {line.get('what')} -> {line.get('outcome')}"
            for line in session.tool_log
            if isinstance(line, dict)
        ]
    ):
        if budget - len(item) < 0:
            break
        rest.append(item)
        budget -= len(item) + 1
    index = "\n".join(index_lines)
    body = (
        f"Facts (choose from these):\n{facts}\n\n"
        f"The person's messages:\n{person or '(none)'}\n\n"
        f"From the session, newest last:\n" + "\n".join(reversed(rest)) + "\n\n"
        f"Memories the project already has:\n{index or '(none)'}"
    )
    return [
        {"role": "system", "content": PICK_SYSTEM},
        {"role": "user", "content": crashreport.redact(body)},
    ]


_PICKED = re.compile(r"\bf(\d{1,3})\b")


def parse_pick(answer: str, found: list) -> list:
    """The facts the answer named by id, at most MAX_PER_SESSION, in its order. Anything else
    in it is ignored: nothing the model wrote is kept."""
    out = []
    for match in _PICKED.finditer(str(answer or "")):
        at = int(match.group(1)) - 1
        if 0 <= at < len(found) and found[at] not in out:
            out.append(found[at])
        if len(out) == MAX_PER_SESSION:
            break
    return out
