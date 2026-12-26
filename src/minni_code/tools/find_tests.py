"""What a find surely does with one file: hand it on, leave it out, or cannot be told.

`find . -name '*.py' -o -name '*.md' ! -path './docs/*' -exec cat {} +` is gone through for a file
as find goes through it, with a third answer beside yes and no: None, for a test that depends on
more than the file's name, place and kind (-newer, -size), or on what the shell fills in. For
handed_on.py, which asks it about each .env. Pure text: nothing looks at the disk.
"""

from __future__ import annotations

import fnmatch
import re
from dataclasses import dataclass
from typing import Optional

from minni_code.tools import left_out


@dataclass
class Word:
    text: str
    sure: bool  # the program gets exactly this text
    wild: bool  # the shell may put file names in its place
    files: list  # the .env files it stands for (handed_on.py)


# -- patterns, read three ways: yes, no, cannot be told (None) -------------------------------------


def either(a: Optional[bool], b: Optional[bool]) -> Optional[bool]:
    return True if a or b else None if a is None or b is None else False


def opposite(a: Optional[bool]) -> Optional[bool]:
    return None if a is None else not a


def agreed(values) -> Optional[bool]:
    found = set(values)
    return found.pop() if len(found) == 1 else None


def glob_matches(pattern: str, text: str, any_case: bool = False) -> Optional[bool]:
    """find's -name and -path. After a [set] of more than plain letters anything goes: when even
    that does not match, nothing does."""
    pattern = re.sub(r"\\([\w.-])", r"\1", pattern)
    if "\\" in pattern:
        return None
    sets = re.compile(r"\[([!^]?)([\w.]+)\]")
    known = sets.sub(lambda m: f"[{'!' if m[1] else ''}{m[2]}]", pattern)
    at = sets.sub(lambda m: "x" * len(m[0]), pattern).find("[")
    exact = at < 0
    if not exact:
        known = sets.sub(lambda m: f"[{'!' if m[1] else ''}{m[2]}]", pattern[:at]) + "*"
    flags = re.IGNORECASE if any_case else 0
    matches = bool(re.fullmatch(fnmatch.translate(known), text, flags))
    return matches if exact or not matches else None


def plain_regex(pattern: str, extended: bool, any_case: bool = False) -> Optional[re.Pattern]:
    """The plain regular expressions people filter file names with, which grep, find and Python
    read alike. None for any other."""
    out, i = "", 0
    if re.search(r"[)][*+?{]|^\*|\n", pattern.replace("\\)", ")")) or len(pattern) > 200:
        return None
    if len(re.findall(r"[*+]", pattern)) > 3:
        return None  # many of them can take Python very long
    while i < len(pattern):
        c = pattern[i]
        if c == "\\":
            i += 1
            c = pattern[i : i + 1]
            if c not in tuple(".*[]^$/-_()|"):
                return None
            out += c if c in "()|" and not extended else re.escape(c)
        elif c == "[":
            plain = re.compile(r"\[\^?[\w.]+\]").match(pattern, i)
            if not plain:
                return None
            out += plain.group()
            i = plain.end() - 1
        elif c in "+?{}" and not (extended and c in "+?"):
            return None
        elif c in ".*^$" or (extended and c in "()|+?"):
            out += c
        else:
            out += re.escape(c)
        i += 1
    try:
        return re.compile(out, re.IGNORECASE if any_case else 0)
    except re.error:
        return None


# -- find ------------------------------------------------------------------------------------------


class NotRead(Exception):
    """A find with a word that is not known here."""


FIND_LEADS = re.compile(r"-(?:[HLPEXdsx]+|O\d)")


class FindTest:
    """A find's tests and actions, gone through for one file or folder: what would find do with
    it? `reach` is 2 when find surely gets to a word, 1 when it may, 0 when it does not."""

    def __init__(self, words: list[Word], paths: tuple, depth: int, kind: str, extended: bool):
        self.words, self.paths, self.kind = words, paths, kind
        self.extended = extended
        self.i, self.inside = 0, 0
        self.runs: list[tuple[int, int]] = []  # the words of each -exec it may be given to
        self.names = self.acts = self.pruned = self.last_first = False
        self.deepest, self.highest = None, 0
        value = self._any(2)
        if self.i < len(words):
            raise NotRead
        if not self.acts:
            self.names = value is not False
        if depth < self.highest or (self.deepest is not None and depth > self.deepest):
            self.runs, self.names, self.pruned = [], False, False
        self.pruned = (self.pruned and not self.last_first) or depth == self.deepest

    def _next(self) -> str:
        return self.words[self.i].text if self.i < len(self.words) else ""

    def _any(self, reach: int) -> Optional[bool]:
        value = self._all(reach)
        while self._next() in ("-o", "-or", ","):
            self.i += 1
            if self.words[self.i - 1].text == ",":
                value = self._all(reach)
            else:
                value = either(value, self._all(_reach(reach, opposite(value))))
        return value

    def _all(self, reach: int) -> Optional[bool]:
        value: Optional[bool] = True
        while self.i < len(self.words) and self._next() not in ("-o", "-or", ",", ")"):
            if self._next() in ("-a", "-and"):
                self.i += 1
                continue
            one = self._one(_reach(reach, value))
            value = opposite(either(opposite(value), opposite(one)))
        return value

    def _one(self, reach: int) -> Optional[bool]:
        turned = False
        while self._next() in ("!", "-not"):
            turned = not turned
            self.i += 1
        if self._next() == "(":
            self.i, self.inside = self.i + 1, self.inside + 1
            if self.inside > 20:
                raise NotRead
            value = self._any(reach)
            if self._next() != ")":
                raise NotRead
            self.i, self.inside = self.i + 1, self.inside - 1
        else:
            value = self._word(reach)
        return opposite(value) if turned else value

    def _word(self, reach: int) -> Optional[bool]:
        if self.i >= len(self.words) or not self.words[self.i].sure or self.words[self.i].wild:
            raise NotRead
        text = self._next()
        self.i += 1
        if text in left_out._FIND_RUNS:
            return self._run(text, reach)
        if text in left_out._FIND_ONE:
            if self.i >= len(self.words):
                raise NotRead
            word = self.words[self.i]
            self.i += 1
            if text == "-printf":
                self.acts = True
                self.names |= bool(reach)
                return True
            value = self._told(text, word)
            # What the shell puts in place of an open * still matches it, so a no stays a no.
            return value if word.sure and not (word.wild and value) else None
        if text not in left_out._FIND_ALONE and text not in ("-prune", "-quit"):
            raise NotRead
        if text in ("-print", "-print0", "-ls", "-delete"):
            self.acts = True
            self.names |= bool(reach) and text != "-delete"
        self.last_first |= text in ("-delete", "-depth")
        self.pruned |= text == "-prune" and reach == 2
        return None if text in _CANNOT_TELL else text != "-false"

    def _run(self, text: str, reach: int) -> Optional[bool]:
        start = self.i
        while self.i < len(self.words):
            word = self.words[self.i].text
            many = word == "+" and self.i > start and self.words[self.i - 1].text == "{}"
            if word == ";" or (many and text.startswith("-exec")):
                self.acts = True
                if reach:
                    self.runs.append((start, self.i))
                self.i += 1
                return True if many else None
            self.i += 1
        raise NotRead

    def _told(self, test: str, word: Word) -> Optional[bool]:
        value, any_case = word.text, test.startswith("-i")
        if test in ("-maxdepth", "-mindepth"):
            if not value.isdigit():
                raise NotRead
            if test == "-maxdepth":
                self.deepest = int(value)
            else:
                self.highest = int(value)
            return True
        if test == "-type":
            kinds = set(value.split(","))
            if self.kind == "l":  # find -L sees what a link leads to
                return None if kinds & {"f", "l"} else False
            return self.kind in kinds
        if test == "-regextype":
            self.extended = "extended" in value or "egrep" in value or "awk" in value
            return True
        if test in ("-name", "-iname"):
            names = {p.rstrip("/").rsplit("/", 1)[-1] or p for p in self.paths}
            return agreed(glob_matches(value, n, any_case) for n in names)
        if test in ("-path", "-ipath", "-wholename", "-iwholename"):
            return agreed(glob_matches(value, p, any_case) for p in self.paths)
        if test in ("-regex", "-iregex"):
            pattern = plain_regex(value, self.extended, any_case)
            return pattern and agreed(bool(pattern.fullmatch(p)) for p in self.paths)
        return None


_CANNOT_TELL = frozenset(
    "-empty -readable -writable -executable -nouser -nogroup -quit".split()  # true of some files
)


def _reach(reach: int, so_far: Optional[bool]) -> int:
    return reach if so_far else min(reach, 1) if so_far is None else 0
