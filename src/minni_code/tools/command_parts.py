"""A command as the parts it runs: each with its words, the folder it runs in, what it is fed, the
commands it runs itself (find's -exec, xargs, sh -c, eval) and who gets what it prints. For
found_writes.py, which asks where a part looks, and safety/child_rules.py, which asks what a part
does to the environment.

Pure text but for the folders a cd goes to: nothing is run. What cannot be told is UNKNOWN in a
word's text, and None among the folders.
"""

from __future__ import annotations

import os
import re
from collections import Counter
from typing import Optional

from minni_code.tools import copies, handed_on, left_out
from minni_code.tools.handed_on import SHELLS, Word
from minni_code.tools.shell_text import BETWEEN, CLOSES, OPENS, Command, parse

UNKNOWN = "\0"
FINDS = frozenset({"find", "gfind"})
XARGS = frozenset({"xargs", "gxargs"})
RUNS_TEXT = frozenset("eval trap watch".split())
CODE = re.compile(r"(?:python|pypy|node|deno|bun|perl|ruby|php|lua|osascript)[\d.]*")
ASSIGNED = re.compile(r"([A-Za-z_]\w*)\+?=")
_TOP = re.compile(r"\s*(?:pwd(?: -P)?|git rev-parse --show-toplevel)\s*")
_DEEP = 8


class Part:
    """One simple command. `cwds`: the folders it may run in, None for one that is not known."""

    def __init__(self, words: list, cwds: tuple, command: Command, held: bool, group):
        self.program = handed_on._program(words[0]) if words else ""
        self.words, self.args = words, words[1:]
        self.cwds, self.command = cwds, command
        self.targets: list = []
        self.held, self.group = held, group  # in a $(...); in a loop, an if or ( )
        self.inner: list = []  # the commands it runs
        self.given: list = []  # the texts it is fed
        self.next: object = None  # who gets what it prints: a part, or True for a whole group


class Reader:
    """Goes through a command and keeps its parts."""

    def __init__(self, command: str, cwd: str):
        self.command = command
        self.parts: list[Part] = []
        self.written: list[list] = []  # every command's words as they are, wrappers and NAME= too
        self.lost = False  # a command in a command in a command, too deep to follow
        self.function = False  # one is defined: what its commands print can go anywhere
        self.values: dict[str, str] = {}
        self.taken_apart: object = None  # the names that ${NAME...} takes apart, True for all
        self.named: Counter = Counter()  # how often a name stands without its $
        self.go(command, (cwd,), 0, False)

    def takes(self, words: list, cwds: tuple, loop: bool) -> None:
        """A loop goes through these words, or a variable has a value that is not sure."""

    # -- the words -------------------------------------------------------------------------------

    def _value(self, name: str, cwds: tuple) -> str:
        """What $NAME stands for, when that is sure: it is set once, in plain words, and nowhere
        taken apart."""
        if name == "PWD" and len(cwds) == 1:
            return cwds[0] or UNKNOWN
        if self.taken_apart is None:  # once: a word can hold thousands of names
            text = self.command
            apart = re.findall(r"\$\{(\w+|[@*])(?=[^}\w])", text)
            self.taken_apart = True if re.search(r"\$\{[#!]", text) else set(apart)
            self.named = Counter(re.findall(r"(?<![\w${])\w+", text))
        if self.taken_apart is True or name in self.taken_apart:
            return UNKNOWN
        set_here = self.named[name]
        if set_here:
            return self.values.get(name, UNKNOWN) if set_here == 1 else UNKNOWN
        return UNKNOWN if name in ("_", "OLDPWD") else os.environ.get(name, UNKNOWN)

    def word(self, pieces: list, cwds: tuple) -> Word:
        word = Word("", True, False, [])
        bare = "".join("" if quoted else p if kind == "text" else "x" for kind, p, quoted in pieces)
        braces = re.search(r"\{[^{}]*(?:,|\.\.)", bare)  # {a,b} is two words
        for kind, value, quoted in pieces:
            if kind == "text":
                if not word.text and not quoted and value[:1] == "~":
                    known = value[1:2] not in ("+", "-") and UNKNOWN not in value.split("/")[0]
                    value = os.path.expanduser(value) if known else UNKNOWN
                if not word.text and not quoted and (m := re.match(r"\w+\+?=(?=~(?:/|$))", value)):
                    value = m.group() + os.path.expanduser(value[m.end() :])
                if braces and not quoted and "{" in value:
                    word.text += value[: value.index("{")] + UNKNOWN
                    break
                word.wild |= not quoted and bool(re.search(r"[*?\[]", value))
            elif kind == "run" and _TOP.fullmatch(value) and len(cwds) == 1 and cwds[0]:
                value = repo_of(cwds[0]) if "git" in value else cwds[0]
            else:
                value = UNKNOWN if kind == "run" else self._value(value, cwds)
            word.text += value
        word.sure = UNKNOWN not in word.text
        return word

    def go(self, text: str, cwds: tuple, nesting: int, held: bool) -> None:
        if nesting > _DEEP:
            unknown = [Word(UNKNOWN, False, False, [])]
            self.parts.append(Part(unknown, (None,), Command(), True, None))
            self.lost = True
            return
        groups: list[dict] = []
        closed: Optional[dict] = None
        last: Optional[Part] = None
        others: tuple = ()  # where it is when a `&& cd` did not run
        before = ""
        for c in parse(text):
            if before not in ("&&", "|") and others:
                cwds, others = tuple(dict.fromkeys(cwds + others)), ()
            opens = c.after == "(" or bool(c.words and c.words[0][0][1] in OPENS)
            for word in [*c.words, *c.opened, *c.targets, *(f for f in c.feeds if type(f) is list)]:
                for kind, inside, _quoted in word:
                    if kind == "run":
                        self.go(inside, cwds, nesting + 1, True)
            for feed in c.feeds:
                if isinstance(feed, str):
                    self.go(feed, cwds, nesting + 1, True)
            words = [self.word(w, cwds) for w in c.words]
            targets = [self.word(w, cwds) for w in c.targets]
            self.written.append(words)
            if before == "|" and last is not None and opens:
                last.next = True
            conditional = before in ("&&", "||")
            while words and words[0].text in OPENS | CLOSES | BETWEEN:
                key = words[0].text
                if key in OPENS:
                    groups.append({"out": self.function, "cwds": None})
                elif key in CLOSES and groups:
                    groups.pop()["out"] |= c.after == "|" or bool(targets)
                conditional |= key in ("then", "do", "else")
                if key in ("for", "select", "case"):
                    self.takes(words[3:] if key != "case" else [], cwds, True)
                    words = []
                words = words[1:]
            while words and (m := ASSIGNED.match(words[0].text)):
                word, value = words[0], words[0].text[m.end() :]
                plain = word.sure and not word.wild and not conditional and not groups
                self.values[m.group(1)] = value if plain else UNKNOWN
                if not plain:
                    self.takes([Word(value, word.sure, word.wild, [])], cwds, False)
                words = words[1:]
            words = handed_on.bare_words(words)
            if closed is not None and not words:
                closed["out"] |= c.after == "|" or bool(targets)
            closed = None
            if c.after == "(":  # a group, or the name of a function
                self.function |= bool(words)
                groups.append({"out": self.function, "cwds": cwds})
            elif words or c.opened or targets:
                given = [self.word(f, cwds).text for f in c.feeds if type(f) is list] + c.here
                for feed in c.feeds:
                    for fed in parse(feed) if isinstance(feed, str) else []:
                        given += said([self.word(w, cwds) for w in fed.words], fed)
                if before == "|" and last is not None:
                    through = last.program in ("cat", "tee")
                    given += last.given if through else said(last.words, last.command)
                group = groups[-1] if groups else None
                part = self.part(words, cwds, c, nesting, held, group, given)
                part.targets = targets
                if before == "|" and last is not None and last.next is None:
                    last.next = part
                last = part
                if part.program in ("cd", "chdir", "pushd", "popd") and c.after not in ("|", "&"):
                    others += cwds if conditional else ()
                    cwds = moved(part.program, cwds, part.args, self.command)
            if before == ")" and not words and c.after == "|":
                last = None
            if c.after == ")" and groups:
                closed = groups.pop()
                cwds = closed["cwds"] or cwds
            before = c.after

    def part(self, words, cwds, command, nesting, held, group, given=()) -> Part:
        """One command, and the ones it runs: find's -exec, xargs, sh -c, eval."""
        part = Part(words, cwds, command, held, group)
        part.given = list(given)
        first = len(self.parts)
        texts = [a.text for a in part.args]
        handed = Word(UNKNOWN, False, False, [])

        def run(inner: list, where: tuple, mark: str = "{}") -> None:
            inner = [
                Word(w.text.replace(mark, UNKNOWN), False, w.wild, []) if mark in w.text else w
                for w in inner
            ]
            self.written.append(inner)
            inner = handed_on.bare_words(inner)
            if inner:
                self.part(inner, where, Command(), nesting + 1, True, None)

        if nesting > _DEEP:
            part.program, self.lost = UNKNOWN, True
        elif part.program in FINDS:
            for start, end in runs(part.args):
                run(part.args[start:end], (None,) if "dir" in texts[start - 1] else cwds)
        elif part.program in XARGS:
            options, inner = handed_on._after_options(
                part.args, "nPILsdEaJRS", handed_on._XARGS_LONG
            )
            mark = options.get("I") or options.get("J") or options.get("replace") or "{}"
            run([*inner, handed] if inner else [], cwds, mark)
        elif part.program in SHELLS:
            for line in copies._lines([part.program, *texts]) + part.given:
                self.go(line, cwds, nesting + 1, True)
        elif part.program in ("source", "."):
            for line in part.given:
                self.go(line, cwds, nesting + 1, True)
        elif part.program in RUNS_TEXT:
            self.go(" ".join(texts), cwds, nesting + 1, True)
        part.inner = self.parts[first:]
        self.parts.append(part)
        return part


def repo_of(folder: str) -> str:
    while not os.path.lexists(os.path.join(folder, ".git")):
        folder, last = os.path.split(folder)
        if not last:
            return UNKNOWN
    return folder


def said(words: list, command: Command) -> list:
    """The text an echo or a here-document gives to what reads it."""
    program = handed_on._program(words[0]) if words else ""
    if program in ("echo", "printf"):
        return [" ".join(w.text for w in words[1:])]
    return command.here if program == "cat" else []


def runs(args: list) -> list:
    """(start, end) of each command a find runs: up to its `;`, or the `+` after {}."""
    texts, found = [a.text for a in args], []
    for n, text in enumerate(texts):
        if text in left_out._FIND_RUNS and not any(start <= n < end for start, end in found):
            ends = (
                i
                for i in range(n + 1, len(texts))
                if texts[i] == ";" or (texts[i] == "+" and "{}" in texts[i - 1])
            )
            found.append((n + 1, next(ends, len(texts))))
    return found


def moved(program: str, cwds: tuple, args: list, command: str) -> tuple:
    """The folders it may be in after a cd."""
    target = next((a for a in args if a.text[:1] != "-"), None)
    if program == "popd" or "CDPATH" in command or any(a.text == "-" for a in args):
        return (None,)
    if target is None:
        return (os.path.realpath(os.path.expanduser("~")),)
    if not target.sure or target.wild or (None in cwds and not os.path.isabs(target.text)):
        return (None,)
    found: tuple = ()
    for cwd in cwds:
        path = os.path.realpath(os.path.join(cwd or "/", target.text))
        found += (path,) if os.path.isdir(path) else (path, cwd)
    return tuple(dict.fromkeys(found))
