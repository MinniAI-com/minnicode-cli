"""What a search is told to skip, taken out of a command before its names are judged.

`find . -name '*.py' ! -path '*/.*'` names hidden files only to leave them out, and the gate
(shell.command_escape_reason) refused it as if it asked for them. Without that pattern the same
command reads at least as much, so judging the shorter one lets nothing through that the longer one
would read. That holds only when the pattern really is one more condition on everything the
command does, so anything here that is not read with certainty is left in, and judged as before:

- the shell passes every word on as it is written (no variable, no unquoted wildcard, no `$(...)`);
- the program is `find` or a grep, by its bare name, where a command starts, and nothing in the
  command can give that name another meaning;
- in a find, the test has one `not` in front (two are none), stands outside every ( ) and beside no
  `-o`: `! -name .env -o -exec cat {} +` prints .env and nothing else;
- the word is not the value of the option before it: `grep -e --exclude .env` reads .env.

Pure text: nothing here looks at the disk. Not on Windows, where `find` is another program and
cmd reads quotes another way.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from typing import Optional

_GREPS = frozenset({"grep", "egrep", "fgrep", "ggrep"})
# These take --exclude=PATTERN too. The two-word form is read for a grep only, whose options are
# all known here.
_EXCLUDERS = _GREPS | {"rsync", "tar", "bsdtar", "gtar"}
_EXCLUDE = re.compile(r"--exclude(?:-dir)?")

# What can make `find` mean something else: a function, an alias, another PATH, a script read in.
_FUNCTION = re.compile(r"\(\s*\)\s*[({]")
_NAMES_CHANGE = frozenset(
    "alias function eval source . hash enable builtin shopt set declare typeset".split()
)
_KEYWORDS = frozenset("if then elif else while until do { ! time".split())

# find's own words. One that is not here (-prune and -quit among them, which make a wider condition
# read less) means nothing is taken out.
_FIND_LEADS = frozenset({"-H", "-L", "-P", "-E"})
_FIND_ALONE = frozenset(
    (
        "-a -and -true -false -empty -print -print0 -ls -delete -depth -mount -xdev -readable "
        "-writable -executable -daystart -noleaf -nouser -nogroup"
    ).split()
)
_FIND_ONE = frozenset(
    (
        "-name -iname -path -ipath -wholename -iwholename -regex -iregex -regextype -type -xtype "
        "-maxdepth -mindepth -newer -anewer -cnewer -newermt -size -mtime -mmin -atime -amin "
        "-ctime -cmin -user -group -perm -links -printf"
    ).split()
)
_FIND_RUNS = frozenset({"-exec", "-execdir", "-ok", "-okdir"})
_SKIPPED = frozenset({"-name", "-path"})


@dataclass
class _Word:
    text: str  # as the program gets it
    start: int
    end: int
    exact: bool  # the shell hands it on as it is written


_LITERAL = re.compile(r"[\w@%+,:./=!^-]")


def _commands(text: str) -> Optional[list[list[_Word]]]:
    """The simple commands of a text as their words, redirects left out, or None when any of it
    is more than words, quotes and the operators between commands."""
    found: list[list[_Word]] = [[]]
    word: Optional[_Word] = None
    target = False  # the next word is where a redirect goes
    i = 0

    def close(at: int) -> None:
        nonlocal word, target
        if word is not None:
            word.end = at
            if not target:
                found[-1].append(word)
            word, target = None, False

    while i < len(text):
        c = text[i]
        if c in " \t":
            close(i)
        elif c in "<>" or (c == "&" and text[i + 1 : i + 2] == ">"):
            if text.startswith("<<", i) or text[i + 1 : i + 2] == "(":
                return None
            if word is not None and re.fullmatch(r"\d+", word.text) and word.end == i:
                word = None  # 2>: the number is the redirect's
            close(i)
            i = re.compile(r"&?[<>]>?[&|]?").match(text, i).end() - 1
            target = True
        elif c in ";|&\n()":
            close(i)
            if target:
                return None
            found.append([])
        elif c in "`#" and (c == "`" or word is None):
            return None
        else:
            if word is None:
                word = _Word("", i, i, True)
            if c == "'":
                close_at = text.find("'", i + 1)
                if close_at < 0:
                    return None
                word.text += text[i + 1 : close_at]
                i = close_at
            elif c == '"':
                close_at = text.find('"', i + 1)
                inside = text[i + 1 : close_at]
                if close_at < 0 or "`" in inside or "$(" in inside:
                    return None
                if re.search(r"\\(?![^\\$\n])", inside):
                    return None  # where the quote ends is not certain; `"/\*"` keeps its backslash
                word.exact = word.exact and "$" not in inside
                word.text += inside
                i = close_at
            elif c == "\\":
                if text[i + 1 : i + 2] in ("", "\n"):
                    return None
                word.text += text[i + 1]
                i += 1
            elif text.startswith("{}", i):
                word.text += "{}"
                i += 1
            else:
                word.exact = word.exact and bool(_LITERAL.fullmatch(c))
                word.text += c
            word.end = i + 1
        i += 1
    close(len(text))
    return None if target else [words for words in found if words]


def _cut(text: str, spans: list[tuple[int, int]]) -> str:
    for start, end in sorted(spans, reverse=True):
        text = text[:start] + " " + text[end:]
    return text


def files_first(command: str) -> bool:
    """With this variable set, an option after the first file is a file's name too."""
    return "POSIXLY_CORRECT" in command


def _read(command: str) -> list[list[_Word]]:
    if os.name == "nt" or not command or _FUNCTION.search(command) or files_first(command):
        return []
    commands = _commands(command) or []
    for words in commands:
        first = next((w.text for w in words if w.text not in _KEYWORDS), "")
        if first in _NAMES_CHANGE or any("PATH=" in w.text for w in words):
            return []
    return commands


def _find_spans(words: list[_Word]) -> list[tuple[int, int]]:
    """Where the tests are that only leave files out of this find."""
    if not all(w.exact for w in words):
        return []
    i = 1
    while i < len(words) and words[i].text in _FIND_LEADS:
        i += 1
    while i < len(words) and words[i].text[:1] != "-" and words[i].text not in ("!", "(", ")", ","):
        i += 1
    spans, depth, negations = [], 0, []
    while i < len(words):
        text = words[i].text
        if text in ("!", "-not"):
            negations.append(words[i])
            i += 1
            continue
        if text == "(":
            depth += 1
        elif text == ")":
            depth -= 1
        elif text in ("-o", "-or", ","):
            if depth == 0:
                return []
        elif text in _FIND_ONE:
            if i + 1 >= len(words):
                return []
            if text in _SKIPPED and depth == 0 and len(negations) % 2:
                spans.append((negations[0].start, words[i + 1].end))
            i += 1
        elif text in _FIND_RUNS:
            # Up to its `;`, or the `+` after {}, which -ok does not have. What it runs is no part
            # of the tests.
            plus = text.startswith("-exec")
            ends = (
                n
                for n in range(i + 1, len(words))
                if words[n].text == ";"
                or (plus and words[n].text == "+" and words[n - 1].text == "{}")
            )
            i = next(ends, len(words))
            if i == len(words):
                return []
        elif text not in _FIND_ALONE:
            return []
        negations = []
        i += 1
    return spans if depth == 0 and not negations else []


def find_tests(command: str) -> str:
    """The command without the `! -path`, `-not -path`, `! -name` and `-not -name` tests that only
    leave files out of a find."""
    spans = [s for words in _read(command) if words[0].text == "find" for s in _find_spans(words)]
    return _cut(command, spans)


# -- grep's options ---------------------------------------------------------------------------

_TAKES_VALUE = frozenset("ABCDdefm")
_ALONE = frozenset("EFGPivywxcLloqsbHhnTuZzrRUaIOSpJ0123456789")
_LONG_VALUE = frozenset(
    (
        "after-context before-context context binary-files devices directories exclude exclude-dir "
        "exclude-from include include-dir file label max-count regexp group-separator"
    ).split()
)
_LONG_ALONE = frozenset(
    (
        "extended-regexp fixed-strings basic-regexp perl-regexp ignore-case no-ignore-case "
        "word-regexp line-regexp null-data no-messages invert-match byte-offset line-number "
        "line-buffered with-filename no-filename only-matching quiet silent text recursive "
        "dereference-recursive files-without-match files-with-matches count initial-tab null "
        "color colour binary"
    ).split()
)


def _grep_options(args: list[str]) -> Optional[list[tuple[str, str, int, int]]]:
    """(name, value, index, index after it) for each long option a grep reads as one with a value,
    or None for an option not known here, whose value could be the word after it."""
    found, i = [], 0
    while i < len(args):
        word, at = args[i], i
        i += 1
        if word == "--":
            break  # the rest are files, whatever they look like
        if word.startswith("--"):
            name, given, value = word[2:].partition("=")
            if name in _LONG_VALUE:
                if not given:
                    if i >= len(args):
                        return None
                    value = args[i]
                    i += 1
                found.append((name, value, at, i))
            elif name not in _LONG_ALONE:
                return None
        elif word.startswith("-") and len(word) > 1:
            for n, letter in enumerate(word[1:], 2):
                if letter in _TAKES_VALUE:
                    i += len(word) == n  # its value is the rest of this word, or the next one
                    break
                if letter not in _ALONE:
                    return None
    return found


def grep_prints(path: str, args: list[str], place: Optional[str] = None) -> bool:
    """Whether a recursive grep with these words reads this file, a path below the folder `place`
    (as the command writes it). The last --include or --exclude that matches it decides, as in grep;
    with none, it is read unless the first of them is an --include. Words that cannot be read for
    certain leave nothing out. macOS's grep holds an --include against the whole path as well:
    `--include='*conf*'` reads conf/.env there. An --exclude counts by the name alone."""
    import fnmatch

    options = _grep_options(args) or []
    globs = [(kind, value) for kind, value, *_ in options if kind in ("include", "exclude")]
    read = not globs or globs[0][0] == "exclude"
    name = path.rsplit("/", 1)[-1]
    whole = (path, "./" + path, "/" + path, f"{(place or '.').rstrip('/')}/{path}")
    for kind, glob in globs:
        if fnmatch.fnmatchcase(name, glob):
            read = kind == "include"
        elif kind == "include" and any(fnmatch.fnmatchcase(p, glob) for p in whole):
            read = True
    return read


def rg_prints(path: str, args: list[str]) -> bool:
    """The same for an rg and a path below the folder: a hidden one only when it is told to, and
    the last -g that fits the name decides. A `!` with a folder in it leaves nothing out here."""
    import fnmatch

    if not shows_hidden(args) and any(part.startswith(".") for part in path.split("/")):
        return False
    given = (options("rg", args) or ({}, []))[0]
    globs = [g for name in ("g", "glob", "iglob") for g in given.get(name, [])]
    read = all(g.startswith("!") for g in globs)
    for glob in globs:
        if glob.startswith("!") and "/" in glob:
            continue
        name, last = os.path.basename(path), glob.lstrip("!").rsplit("/", 1)[-1]
        if fnmatch.fnmatchcase(name, last):
            read = not glob.startswith("!")
        elif not glob.startswith("!") and fnmatch.fnmatchcase(name.lower(), last.lower()):
            read = True  # --iglob
    return read


# -- which options a grep or an rg is given ------------------------------------------------------

GREPS = _GREPS | {"zgrep"}
RECURSIVE = frozenset({"r", "R", "recursive", "dereference-recursive"})
_NAMES_ONLY = frozenset(
    "l c q files-with-matches files-without-match count count-matches quiet silent".split()
)
# Programs whose other options are not all listed here: (letters, long names) that take a value.
# "git" is git grep, "diff" is git diff.
_OTHERS = {
    "rg": (
        frozenset("ABCEMTdefgjmrt"),
        frozenset(
            (
                "after-context before-context color colors context context-separator "
                "dfa-size-limit encoding engine field-context-separator field-match-separator "
                "file generate glob hostname-bin hyperlink-format iglob ignore-file max-columns "
                "max-count max-depth max-filesize maxdepth path-separator pre pre-glob "
                "regex-size-limit regexp replace sort sortr threads type type-add type-clear "
                "type-not"
            ).split()
        ),
    ),
    "git": (
        frozenset("ABCefm"),
        frozenset("after-context before-context context max-count max-depth threads".split()),
    ),
    "diff": (
        frozenset("GIOSl"),
        frozenset(
            (
                "anchored diff-algorithm diff-filter dst-prefix find-object inter-hunk-context "
                "line-prefix output rotate-to skip-to src-prefix word-diff-regex "
                "ws-error-highlight"
            ).split()
        ),
    ),
}
_PAGER = "O"  # git grep's -O[<program>] opens the files it finds; its value is never the next word
_PRINTS_NAMES = {
    "rg": _NAMES_ONLY | {"files"},  # its -L follows links
    "git": _NAMES_ONLY | {"L", "name-only"},
    "diff": frozenset({"name-only", "name-status", "quiet"}),
}


def options(program: str, args: list[str]) -> Optional[tuple[dict[str, list[str]], list[str]]]:
    """(each option's name with its values, the other words), read as the program reads them: the
    letters after -e are its pattern, not options (`-eclient`). None when a word is not known
    here, so nothing may be taken from it."""
    other = program in _OTHERS
    takes, long_takes = _OTHERS.get(program, (_TAKES_VALUE, _LONG_VALUE))
    found: dict[str, list[str]] = {}
    rest: list[str] = []
    i = 0
    while i < len(args):
        word = args[i]
        i += 1
        if word == "--":
            return found, rest + args[i:]
        if word.startswith("--"):
            name, given, value = word[2:].partition("=")
            if not other and name not in _LONG_VALUE and name not in _LONG_ALONE:
                return None
            if name in long_takes and not given:
                if i >= len(args):
                    return None
                value = args[i]
                i += 1
            found.setdefault(name, []).append(value)
        elif word.startswith("-") and len(word) > 1:
            for n, letter in enumerate(word[1:], 2):
                value = ""
                if program == "git" and letter == _PAGER:
                    found.setdefault(letter, []).append(word[n:])
                    break
                if letter in takes:
                    value = word[n:]
                    if not value:
                        value = args[i] if i < len(args) else ""
                        i += 1
                elif not other and letter not in _ALONE:
                    return None
                found.setdefault(letter, []).append(value)
                if letter in takes:
                    break
        else:
            rest.append(word)
    return found, rest


def recursive(args: list[str]) -> bool:
    """A grep with these words reads what is below a folder, or may."""
    read = options("grep", args)
    if read is None:
        return any(re.match(r"--(?:r|de|di)|-[A-Za-z]*[rR]", a) for a in args)
    folders = read[0].get("d", []) + read[0].get("directories", [])
    return bool(RECURSIVE & set(read[0])) or any(v.startswith("r") for v in folders)


def shows_hidden(args: list[str]) -> bool:
    """An rg with these words looks at hidden files too, or may."""
    read = options("rg", args)
    return read is None or bool({".", "u", "hidden", "unrestricted"} & set(read[0]))


def names_only(program: str, args: list[str]) -> bool:
    """These words surely tell the program to print names or a number, never a line."""
    read = options(program, args)
    names = _PRINTS_NAMES.get(program, _NAMES_ONLY | {"L"})
    if read is None or (
        program == "git" and any(name == _PAGER or name.startswith("op") for name in read[0])
    ):
        return False
    return bool(names & set(read[0]))


def excludes(command: str) -> str:
    """The command without what a grep, rsync or tar is told to leave out: `--exclude=X` as one
    word, and as two for a grep."""
    spans = []
    for words in _read(command):
        program, args = words[0].text, words[1:]
        if program not in _EXCLUDERS:
            continue
        for word in args:
            name, given, _value = word.text.partition("=")
            if given and word.exact and _EXCLUDE.fullmatch(name):
                spans.append((word.start, word.end))
        if program in _GREPS and all(w.exact for w in args):
            for name, _value, at, after in _grep_options([w.text for w in args]) or []:
                if after == at + 2 and _EXCLUDE.fullmatch("--" + name):
                    spans.append((args[at].start, args[at + 1].end))
    return _cut(command, spans)
