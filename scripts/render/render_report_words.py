"""Render MinniCode's own vocabulary into src/minni_code/_generated/report_words.py.

A report to Minni (reports.py) keeps, in an error's text and a crash's message, only words
MinniCode itself writes: every other word becomes an ellipsis (reports.own_vocabulary). A list of
what to take out kept leaking in two probes (a name glued or spaced, a homoglyph, a password
after the word "password"), so the rule is a list of what may stay.

The words are those of every string literal in a package (parsed with `ast`; docstrings and other
bare string statements are for developers, and the generated modules are left out) and of its
runbook's headings, the messages a user sees. They are the only words a terminal's report keeps.
Also left out, as no message's words: a literal of BLOB letters or more with no space (an image's
data), a regular expression (a literal handed to `re`, assigned to a name ending in _RE, _REGEX or
_PATTERN, or holding two of REGEX_MARKS), and an assignment under a `# not report words` line
(reports.py's lists for taking things out). A word is a run of ASCII letters with apostrophes
inside it, kept lowercase. Left out: a word of two letters or fewer unless it is in SHORT, a word
longer than MAX_LETTERS, and the people named in PEOPLE.

Usage: python scripts/render/render_report_words.py           rewrite the list
       python scripts/render/render_report_words.py --check   exit 1 if it is stale
"""

from __future__ import annotations

import ast
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

SRC = ROOT / "src"
TERMINAL = "minni_code"
RUNBOOKS = {
    TERMINAL: ROOT / "docs" / "SUPPORT.md",
}
MAX_LETTERS = 30
# English words of one or two letters, and the units MinniCode writes; any other is more likely
# part of a pattern or a key.
SHORT = frozenset(
    "a i am an as at be by do go he if in is it me my no of oh ok on or so to up us we id"
    " s ms kb mb gb".split()
)
# Decisions in the code are credited to people by name, and code and tests name people as
# examples; a name is never a report's word. Common first names that are not also English
# words MinniCode writes (mark, will, max, grace, chase, may and the like stay words).
PEOPLE = frozenset("""
ada don hal lee
aaron abigail adam ahmed alan albert alex alexander alice amanda amelia amy andrea andrew
angela anna anthony arthur ashley barbara benjamin betty brandon brenda brian carlos carol
catherine charles charlotte chris christopher cynthia daniel david deborah dennis diana donald
donna dorothy douglas edward elizabeth emily emma eric ethan fatima gary george gregory hannah
harold heather helen henry isabella jacob james janet jason jeffrey jennifer jessica john
jonathan jose joseph joshua julia justin karen katherine kathleen kenneth kevin kimberly larry
laura linda lisa louis margaret maria mary matthew megan melissa michael michelle mohammed
nancy nicholas nicole olivia pamela patricia patrick paul peter priya rachel raymond rebecca
richard robert ronald ryan samantha samuel sandra sarah scott sharon sophia stephanie stephen
steven susan thomas timothy tyler victoria walter william zachary
""".split())
# Words MinniCode writes that are also a common account or project name on a user's machine
# ("admin": admin mode, 2026-11-28), so a report never keeps them from a user's own text.
NEVER_WORDS = frozenset({"admin"})
# A literal this long with no space is data (an image, a sixel logo), not words.
BLOB = 80
REGEX_MARKS = (
    re.compile(r"\\[.()\[\]{}*+?^$|\\/-]"),  # an escaped character (a backslash in a path is not)
    re.compile(r"\(\?"),
    re.compile(r"\[\^"),
    re.compile(r"\\b"),
    re.compile(r"\\d"),
    re.compile(r"\\s"),
    re.compile(r"\|"),
)
REGEX_CALLS = frozenset(("compile", "search", "match", "fullmatch", "sub", "subn", "findall"))
REGEX_CALLS |= {"finditer", "split"}
REGEX_NAME = re.compile(r"(?:_RE|_REGEX|_PATTERNS?)$", re.IGNORECASE)
SKIP_MARK = "# not report words"
WORD = re.compile(r"[A-Za-z]+(?:'[A-Za-z]+)*")
_HEADING = re.compile(r"^#{1,6} (.+)$", re.M)

HEADER = '''"""{what}: what a report to Minni may keep of an error
(support/reports.py).

GENERATED from the string literals in src/{package}/ and the headings of
{runbook} by scripts/render/render_report_words.py; never edit by hand.
Change the code or the runbook, then run: python scripts/render/render_report_words.py
"""

'''
WHAT = {
    TERMINAL: "MinniCode's own words",
}


def words_of(text: str) -> set:
    found = set()
    for word in WORD.findall(text):
        word = word.lower()
        if len(word) > MAX_LETTERS or word in PEOPLE or word in NEVER_WORDS:
            continue
        if len(word) <= 2 and word not in SHORT:
            continue
        found.add(word)
    return found


def _bare_strings(tree: ast.AST) -> set:
    """The ids of string constants that stand as a statement of their own (docstrings)."""
    return {
        id(node.value)
        for node in ast.walk(tree)
        if isinstance(node, ast.Expr)
        and isinstance(node.value, ast.Constant)
        and isinstance(node.value.value, str)
    }


def _strings_in(node: ast.AST) -> set:
    return {
        id(each)
        for each in ast.walk(node)
        if isinstance(each, ast.Constant) and isinstance(each.value, str)
    }


def _not_words(tree: ast.AST, source: str) -> set:
    """The ids of string constants that are a regular expression's (handed to `re`, or
    assigned to a regex-named variable) or under a SKIP_MARK line."""
    marked = {n for n, line in enumerate(source.splitlines(), 1) if line.strip() == SKIP_MARK}
    out = set()
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and isinstance(node.func.value, ast.Name)
            and node.func.value.id == "re"
            and node.func.attr in REGEX_CALLS
            and node.args
        ):
            out |= _strings_in(node.args[0])
        elif isinstance(node, (ast.Assign, ast.AnnAssign)) and node.value is not None:
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            names = [t.id for t in targets if isinstance(t, ast.Name)]
            if node.lineno - 1 in marked or any(REGEX_NAME.search(n) for n in names):
                out |= _strings_in(node.value)
    return out


def is_words(text: str) -> bool:
    """A literal that may be a message: not a blob of data and not a regular expression."""
    if len(text) >= BLOB and not any(c.isspace() for c in text):
        return False
    return sum(bool(mark.search(text)) for mark in REGEX_MARKS) < 2


def literals(source: str) -> list:
    tree = ast.parse(source)
    skipped = _bare_strings(tree) | _not_words(tree, source)
    return [
        node.value
        for node in ast.walk(tree)
        if isinstance(node, ast.Constant)
        and isinstance(node.value, str)
        and id(node) not in skipped
        and is_words(node.value)
    ]


def target(package: str) -> Path:
    return SRC / package / "_generated" / "report_words.py"


def sources(package: str) -> list:
    """The package's modules, without its generated ones: those are rendered from the docs, or are
    these lists themselves, not words MinniCode's code writes."""
    found = sorted((SRC / package).rglob("*.py"))
    return [p for p in found if p.parent.name != "_generated" and not p.name.startswith("test_")]


def _written(package: str) -> set:
    words = set()
    for path in sources(package):
        for text in literals(path.read_text(encoding="utf-8")):
            words |= words_of(text)
    for heading in _HEADING.findall(RUNBOOKS[package].read_text(encoding="utf-8")):
        words |= words_of(heading)
    return words


def vocabulary(package: str) -> list:
    """The package's words. Another package's are only what it adds to the terminal's own."""
    words = _written(package)
    return sorted(words if package == TERMINAL else words - _written(TERMINAL))


def render(package: str) -> str:
    import black

    lines, line = [], ""
    for word in vocabulary(package):
        if line and len(line) + 1 + len(word) > 96:
            lines.append(line)
            line = word
        else:
            line = f"{line} {word}" if line else word
    if line:
        lines.append(line)
    text = "\n".join(lines)
    runbook = RUNBOOKS[package].relative_to(ROOT).as_posix()
    body = HEADER.format(what=WHAT[package], package=package, runbook=runbook)
    body += f'WORDS = frozenset(\n    """\n{text}\n""".split()\n)\n'
    return black.format_str(body, mode=black.Mode(line_length=100, magic_trailing_comma=True))


def main(argv: list) -> int:
    stale = False
    for package in RUNBOOKS:
        path, text = target(package), render(package)
        shown = path.relative_to(ROOT)
        if "--check" not in argv:
            path.write_text(text, encoding="utf-8", newline="\n")
            print(f"Wrote {shown}: {len(vocabulary(package))} words.")
        elif path.exists() and path.read_text(encoding="utf-8") == text:
            print(f"{shown} is up to date.")
        else:
            print(f"{shown} is stale: run python scripts/render/render_report_words.py")
            stale = True
    return 1 if stale else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
