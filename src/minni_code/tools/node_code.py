r"""The signs of JavaScript in `node -e '...'`, taken out of a command before its names are judged.

`node -e "html.match(/<script>([\s\S]*?)<\/script>/)"` checks a page, and the gate
(shell.command_escape_reason) refused it: `[\s\S]*?` could be a wildcard that stands for a secrets
file. A program finds files by a wildcard only when it is given one as a text. So what stands in
quotes or backticks in the code is judged as before, and `*`, `?`, `[` and `]` anywhere else in it
(a regular expression, a sum, a comment) are a plain letter for the gate.

That holds only when it is certain where a text begins and ends, so everything here that is not
read with certainty leaves the command as it is:

- the command is words, quotes, here-documents and the operators between commands, and none of its
  programs is a shell or another one that runs what it is fed;
- node is called by its bare name, with the options below, and its code is one word in quotes that
  the shell hands on as it is written, or a here-document that the shell fills nothing into;
- a `/` is surely a division or surely the start of a regular expression;
- nothing in the code can use a wildcard: it names no glob and starts no program.

A word that spells a secrets file's name stays as well (`/\.env*/`). Pure text: nothing here looks
at the disk. Not on Windows, whose shells read quotes another way.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from typing import Optional

from minni_code.tools import handed_on, left_out
from minni_code.tools.fs import is_secret_path

_ASKED = frozenset({"-e", "-p", "-pe", "--eval", "--print"})
_OPTIONS = frozenset({"--input-type=module", "--input-type=commonjs", "--no-warnings"})
# not report words
_RUNS_WHAT_IT_IS_FED = (
    handed_on.SHELLS | (left_out._NAMES_CHANGE - {"set"}) | frozenset({"xargs", "parallel"})
)
# What finds a file by a pattern, or starts a program that does.
# not report words
_USES_A_WILDCARD = re.compile(
    r"glob(?!al)|readdir|opendir|minimatch|child_process|shell|spawn|execSync|execFile|execa|\bzx\b",
    re.IGNORECASE,
)
_RUNS_INSIDE = re.compile(r"`|\$\(")
_FILLED_IN = re.compile(r"\$[\w{@*#?!$-]")  # by the shell, between double quotes
_HERE = re.compile(r"<<(-?)[ \t]*(?:'([\w.-]+)'|\"([\w.-]+)\"|([\w.-]+))(?=[\s;|&)>]|$)")
_WILD = re.compile(r"[*?\[\]]")


class _NotSure(Exception):
    pass


def taken_out(command: str) -> str:
    """The command with a plain letter for each `*`, `?`, `[` and `]` that is only JavaScript."""
    if os.name == "nt" or "node" not in (command or "") or not _WILD.search(command):
        return command
    if left_out._FUNCTION.search(command) or "PATH=" in command:
        return command
    letters = list(command)
    try:
        for places in _code_of_node(command):
            for start, end in _words_outside_texts(command, places):
                letters[start:end] = _WILD.sub("x", command[start:end])
    except _NotSure:
        return command
    return "".join(letters)


# --- the shell's side: where node's code stands ----------------------------------------------


class _Command:
    def __init__(self):
        self.words: list[tuple[str, Optional[list[int]]]] = []  # its text, its places when quoted
        self.documents: list[_Document] = []
        self.inputs = 0  # `<`, each here-document, and a `|` before it (zsh reads both)

    def code(self) -> Optional[list[int]]:
        """Reads what it runs: the places of node's code when that is one of its words."""
        words = self.words
        while words and (words[0][0] in left_out._KEYWORDS or re.match(r"\w+=", words[0][0])):
            words = words[1:]
        if len(words) > 2 and words[0][0] == "timeout" and re.fullmatch(r"\d+[smh]?", words[1][0]):
            words = words[2:]
        program, quoted = words[0] if words else ("", None)
        if program.rsplit("/", 1)[-1] in _RUNS_WHAT_IT_IS_FED or program[:1] == "$":
            raise _NotSure
        if program != "node" or quoted is not None:
            return None
        rest = [w for w in words[1:] if w[0] not in _OPTIONS]
        if self.inputs == len(self.documents) == 1 and all(w[0] == "-" for w in rest):
            if self.documents[0].filled_in:
                raise _NotSure
            self.documents[0].is_code = True
        elif len(rest) > 1 and rest[0][0] in _ASKED:
            return rest[1][1]
        return None


@dataclass
class _Document:
    last: str  # the line that ends it
    tabs: bool  # which may stand before that line
    filled_in: bool  # by the shell
    is_code: bool = False


def _code_of_node(text: str) -> list[list[int]]:
    """For each piece of node's code, where in the command each of its characters stands."""
    found: list[list[int]] = []
    command, waiting = _Command(), []
    target = False  # the next word is where a redirect goes
    i = 0
    while i < len(text):
        c = text[i]
        if c in " \t":
            i += 1
        elif c in "<>" or text.startswith("&>", i):
            document = _HERE.match(text, i)
            if document:
                tabs, one, two, plain = document.groups()
                command.documents.append(_Document(one or two or plain, bool(tabs), bool(plain)))
                waiting.append(command.documents[-1])
                i = document.end()
            elif text.startswith("<<", i) or text[i + 1 : i + 2] == "(":
                raise _NotSure
            else:
                i = re.compile(r"&?[<>]>?[&|]?").match(text, i).end()
                target = True
            command.inputs += c == "<"
        elif c in ";|&()\n":
            found += filter(None, [command.code()])
            command, target = _Command(), False
            command.inputs += c == "|" and "|" not in (text[i - 1 : i], text[i + 1 : i + 2])
            i += 1
            if c == "\n":
                for document in waiting:
                    places, i = _here_document(text, i, document)
                    found += [places] if document.is_code else []
                waiting = []
        else:
            word, places, i = _word(text, i)
            if not target and not (word.isdigit() and text[i : i + 1] in ("<", ">")):
                command.words.append((word, places))
            target = False
    found += filter(None, [command.code()])
    if waiting:
        raise _NotSure
    return found


def _word(text: str, i: int) -> tuple[str, Optional[list[int]], int]:
    """(the word at `i`, where its characters stand when it is one text in quotes, its end)"""
    parts, quoted = 0, None
    said: list[str] = []
    while i < len(text) and text[i] not in " \t\n;|&()<>":
        c = text[i]
        parts += 1
        if c in "`#" or text[i : i + 2] in ("$'", '$"', "$(", "${") or text[i:] == "\\":
            raise _NotSure
        if c == "'":
            end = text.find("'", i + 1)
            if end < 0:
                raise _NotSure
            quoted = list(range(i + 1, end))
            i = end + 1
        elif c == '"':
            quoted, exact, i = _in_double_quotes(text, i + 1)
            parts += not exact
        else:
            i += 2 if c == "\\" else 1
            said.append(text[i - 1])
            continue
        said += [text[n] for n in quoted]
    word = "".join(said)
    return word, quoted if parts == 1 else None, i


def _in_double_quotes(text: str, i: int) -> tuple[list[int], bool, int]:
    """(where its characters stand, whether the shell hands it on as it is written, its end)"""
    places, exact = [], True
    while i < len(text) and text[i] != '"':
        if _RUNS_INSIDE.match(text, i) or text.startswith("\\\n", i):
            raise _NotSure
        exact = exact and not _FILLED_IN.match(text, i)
        if text[i] == "\\" and text[i + 1 : i + 2] in ('"', "\\", "$", "`"):
            i += 1
        places.append(i)
        i += 1
    if i >= len(text):
        raise _NotSure
    return places, exact, i + 1


def _here_document(text: str, i: int, document: _Document) -> tuple[list[int], int]:
    """(where its characters stand, where the line after it begins)"""
    places: list[int] = []
    while i < len(text):
        end = text.find("\n", i)
        end = len(text) if end < 0 else end
        while document.tabs and text[i : i + 1] == "\t":
            i += 1  # the shell takes them out
        if text[i:end] == document.last:
            return places, min(end + 1, len(text))
        places += range(i, min(end + 1, len(text)))
        i = end + 1
    raise _NotSure


# --- JavaScript's side: what in it is a text -------------------------------------------------

_NAME = re.compile(r"\d[\w.]*|[\w$]+")  # or a number
_FLAGS = re.compile(r"[\w$]*")
# What a `/` begins behind them: a regular expression.
_SIGNS = frozenset("(,=:[!&|?{;+-*%~^<>")
_AS_A_SIGN = frozenset("return typeof case do else in instanceof new void delete throw".split())
# `if (a) /b/.test(c)`: behind these and what is in ( ) after them, too.
_HEADS = frozenset("if while for with".split())
# Behind these it can be either.
_EITHER = frozenset(
    "of await yield default break continue debugger async static get set extends".split()
)


def _words_outside_texts(command: str, places: list[int]) -> list[tuple[int, int]]:
    """Where in the command the words are that hold a wildcard's sign and no part of a text."""
    code = "".join(command[n] for n in places)
    if _USES_A_WILDCARD.search(code) or re.search("[\r\u2028\u2029]", code):
        raise _NotSure
    texts: list[tuple[int, int]] = []
    _read(code, 0, texts, False)
    outside = set(places)
    for start, end in texts:
        outside.difference_update(places[start:end])
    words = []
    first, last = (places[0], places[-1] + 1) if places else (0, 0)
    for word in re.finditer(r"[^\s\"'=(),;|&<>]+", command[first:last]):
        start, end = first + word.start(), first + word.end()
        # A backslash that the shell takes out has no place in the code.
        own = [n for n in range(start, end) if n in outside or command[n] == "\\"]
        if len(own) == end - start and _WILD.search(word.group()) and not _spells(word.group()):
            words.append((start, end))
    return words


def _spells(word: str) -> bool:
    """`.env*`, `secrets.*`: with its signs filled in, a part of it is a secrets file's name."""
    parts = [p for p in re.split(r"[\\/]", word.lower()) if p]
    return any(
        is_secret_path(re.sub(r"\[[^]]*\]|[*?\[\]]", by, part))
        for part in [*parts, word.lower().replace("\\", "")]
        for by in ("x", "", ".json")
    )


def _read(code: str, i: int, texts: list[tuple[int, int]], filled_in: bool) -> int:
    """Reads code from `i` on and writes down where its texts are. `filled_in`: this is the part of
    a text in backticks between `${` and `}`, and where that ends is the answer."""
    # What stands before: a value, a sign, or either. A `/` behind a value divides it.
    before, word = "sign", ""
    brackets: list[str] = []  # for each `(` that is open, what stands behind its `)`
    depth = 0
    while i < len(code):
        c = code[i]
        name = _NAME.match(code, i)
        if code.startswith(("<!--", "-->", "#!"), i):
            raise _NotSure  # a comment, in some code
        if c.isspace():
            i += 1
        elif code.startswith("//", i):
            end = code.find("\n", i)
            i = len(code) if end < 0 else end
        elif code.startswith("/*", i):
            i = code.find("*/", i + 2) + 2
            if i < 2:
                raise _NotSure
        elif name:
            word = "" if word in (".", "#") else name.group()  # a.return is a name like any other
            before = "sign" if word in _AS_A_SIGN else "either" if word in _EITHER else "value"
            i = name.end()
        elif c == "}" and filled_in and not depth:
            return i
        elif c in "\"'`":
            end = _text(code, i, texts)
            texts.append((i, end))
            before, word, i = "value", "", end
        elif c == "/" and before == "sign":
            before, word, i = "value", "", _expression(code, i)
        elif c == "/":
            if before == "either" and "/" in code[i + 1 :].split("\n", 1)[0]:
                raise _NotSure
            before, word, i = "sign", "", i + 1
        else:
            size = 1
            if c == "(":
                head = "sign" if word in _HEADS else "either" if word == "await" else "value"
                brackets.append(head)
                before = "sign"
            elif c == ")":
                before = brackets.pop() if brackets else "either"
            elif code.startswith(("++", "--"), i):
                before, size = "either", 2
            elif c in "}.#" or (c == "!" and before != "sign") or (c == ">" and word != "="):
                before = "either"  # TypeScript, which node takes too: `a! / 2`, `f<b> / 2`
            elif c == "]":
                before = "value"
            elif c in _SIGNS:
                before = "sign"
            else:
                raise _NotSure
            depth += (c == "{") - (c == "}")
            word, i = c, i + size
    if filled_in:
        raise _NotSure
    return i


def _text(code: str, i: int, texts: list[tuple[int, int]]) -> int:
    """Where the text ends that begins at `i`."""
    quote = code[i]
    i += 1
    while i < len(code) and code[i] != quote:
        if code[i] == "\n" and quote != "`":
            raise _NotSure
        if quote == "`" and code.startswith("${", i):
            i = _read(code, i + 2, texts, True)
        i += 2 if code[i] == "\\" else 1
    if i >= len(code):
        raise _NotSure
    return i + 1


def _expression(code: str, i: int) -> int:
    """Where the regular expression ends that begins at `i`."""
    i, in_a_class = i + 1, False
    while i < len(code) and code[i] != "\n":
        if code[i] == "\\":
            if code[i + 1 : i + 2] == "\n":
                break
            i += 2
        elif code[i] == "/" and not in_a_class:
            return _FLAGS.match(code, i + 1).end()
        else:
            in_a_class = code[i] == "[" or (in_a_class and code[i] != "]")
            i += 1
    raise _NotSure
