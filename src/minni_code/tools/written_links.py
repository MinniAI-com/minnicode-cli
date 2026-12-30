"""A write that goes through a link in the project to a file outside it.

`cp build/python .venv/bin/python*` shows a path in the project and writes over the Python on this
computer: the link in a virtualenv leads there. The gate judges each path by where it really leads
(shell._alias_or_resolved_reason), but not the names a folder gets (`cp python3 .venv/bin/`), and a
program that sits in the person's own folders is in no refused place. So this asks of each file a
command writes: is it a link out of the project, and to a program or into a refused place? Then the
command is refused, and the answer names the real file, which may be written by its own name if it
is in no refused place.

mv, ln, install, rm, sed -i, rsync (with --inplace too) and ditto change the link and never what is
behind it. Not seen: names that find or xargs hand on, a script that writes by itself, and the
option of another program that names its output. Not on Windows, where a virtualenv has no links.
"""

from __future__ import annotations

import itertools
import os
import re
from typing import Iterator, Optional

from minni_code.tools import fs, one_look
from minni_code.tools.command_parts import UNKNOWN, Part, Reader
from minni_code.tools.handed_on import Word

_COPIES = ("cp", "gcp", "scp")
# The letters and the long names of the options whose value is a file the program writes.
_OUTPUT = {
    "sort": ("o", ("--output",)),
    "gsort": ("o", ("--output",)),
    "curl": ("oDc", ("--output", "--dump-header", "--cookie-jar")),
    "wget": ("Ooa", ("--output-document", "--output-file", "--append-output")),
    "openssl": ("", ("-out", "-keyout")),
}
# These change the file itself: its permissions, its owner, what is in it.
_CHANGES = {
    "chmod": None,
    "chown": None,
    "chgrp": None,
    "strip": None,
    "install_name_tool": None,
    "codesign": re.compile(r"-\w*[sf]\w*|--(?:sign|force|remove-signature)\b.*"),  # not -dv
}
_ONLY_ADDS = re.compile(r"[ugoa]*\+[rxX]+")  # `chmod +x .venv/bin/*`: a program has that
_WRITERS = re.compile(
    r">|\b(?:%s)\b" % "|".join([*_COPIES, "g?tee", "truncate", *_OUTPUT, *_CHANGES])
)
_PROGRAMS = (  # how a script and the programs of Linux and macOS begin
    b"#!",
    b"\x7fELF",
    b"\xcf\xfa\xed\xfe",
    b"\xce\xfa\xed\xfe",
    b"\xca\xfe\xba\xbe",
)
_MAX_PLACES = 1000  # that one wildcard names


class _Reader(Reader):
    """Keeps the words that loops go through: `for f in bin/*; do cp x "$f"; done`."""

    def __init__(self, command: str, cwd: str):
        self.looped: list = []
        super().__init__(command, cwd)

    def takes(self, words: list, cwds: tuple, loop: bool) -> None:
        self.looped += [(word, cwds) for word in words] if loop else []


def reason(root: str, command: str) -> Optional[str]:
    """Why this command may not run, or None."""
    if os.name == "nt" or not _WRITERS.search(command or ""):
        return None
    root = os.path.realpath(root)
    read = _Reader(command, root)
    for part in read.parts:
        for word, sources in _written(part):
            asked = [(word, part.cwds)] if word.sure else read.looped
            for place, cwds in asked:
                for cwd in cwds:
                    found = _behind(root, cwd, place, sources) if cwd and place.sure else None
                    if found:
                        return _why(root, part.program, place.text, *found)
    return None


def _written(part: Part) -> Iterator[tuple]:
    """(a word that names a file this part writes, the files that go into it when it is a
    folder)."""
    for word in part.targets:
        yield word, []
    named = [a for a in part.args if a.text[:1] != "-"]
    if part.program in _COPIES:
        given = _values(part.args, "t", ("--target-directory",)) if part.program != "scp" else []
        if given:
            yield given[0], [n for n in named if n is not given[0]]
        elif len(named) > 1:
            yield named[-1], named[:-1]
    elif part.program in ("tee", "gtee", "truncate"):
        yield from ((word, []) for word in named)
    elif part.program in _OUTPUT:
        yield from ((word, []) for word in _values(part.args, *_OUTPUT[part.program]))
        if part.program == "curl":  # -O: the last part of the address is the name
            folder = _values(part.args, "", ("--output-dir",)) or [Word(".", True, False, [])]
            if any(re.match(r"-\w*O|--remote-name", a.text) for a in part.args):
                yield folder[0], named
    elif part.program in _CHANGES:
        asks = _CHANGES[part.program]
        texts = [a.text for a in part.args]
        if asks and not any(map(asks.fullmatch, texts)):
            return
        if any(re.fullmatch(r"-[a-zA-Z]*h[a-zA-Z]*|--no-dereference", text) for text in texts):
            return  # the link only
        if part.program != "chmod" or not any(map(_ONLY_ADDS.fullmatch, texts)):
            yield from ((word, []) for word in named)


def _values(args: list, letters: str, names: tuple) -> list:
    """What these options are given: `-o x`, `-sLo x`, `-ox`, `--output x`, `--output=x`."""
    found = []
    for a, then in itertools.zip_longest(args, args[1:]):
        name, given, value = a.text.partition("=")
        if a.text[:2] == "--" or a.text in names:
            if len(name) > 3 and any(n.startswith(name) for n in names):
                found.append(_word(value) if given else then)
        elif a.text[:1] == "-":
            for n, letter in enumerate(a.text[1:20], 2):
                if letter in letters:
                    found.append(_word(a.text[n:]) if a.text[n:] else then)
    return [word for word in found if word is not None]


def _word(text: str) -> Word:
    return Word(text, UNKNOWN not in text, False, [])


def _behind(root: str, cwd: str, word, sources: list) -> Optional[tuple[str, str]]:
    """(the path, the file it leads to) of the first of the files written that a link in the
    project takes out of it: the file itself, or a folder above it."""
    for path in _files(cwd, word):
        for link in _named_in(root, cwd, path, sources) if os.path.isdir(path) else [path]:
            real = os.path.realpath(link)
            if not _inside(root, link) or _inside(root, real) or not os.path.isfile(real):
                continue  # one outside the project shows that in its own path
            if fs.refused_location(real) or _is_a_program(real):
                return link, real
    return None


def _inside(root: str, path: str) -> bool:
    """By its name, whatever links are in it: `real` paths are given as they are."""
    folder, name = os.path.split(path)
    here = os.path.join(os.path.realpath(folder), name)
    return any(p.startswith(root + os.sep) for p in (os.path.normpath(path), here))


def _named_in(root: str, cwd: str, folder: str, sources: list) -> Iterator[str]:
    """Where these files go in that folder. A folder goes in with all it holds, and `dist/.`, and
    for some a cp `dist/`, is what dist holds."""
    if folder.rstrip("/") != root and not _inside(root, folder.rstrip("/")):
        return
    for path in (p for s in sources if s.sure for p in _files(cwd, s)):
        name = os.path.basename(path.rstrip("/")).rpartition(":")[2]  # scp's host:python
        if os.path.isdir(path):
            if re.search(r"/\.?$", path):
                yield from _merged(path, folder)
            yield from _merged(path, os.path.join(folder, name))
        else:
            yield os.path.join(folder, name)


def _merged(folder: str, into: str) -> Iterator[str]:
    """The files of one folder that is copied over another, as far as both have the folders. A
    link that is copied takes the other's place."""
    if not os.path.isdir(into):
        return
    end = one_look.until(0.5)
    try:
        found = list(os.scandir(folder))
    except OSError:
        return  # the copy cannot read it either
    for entry in found:
        if one_look.over(end):
            raise one_look.TooMany
        there = os.path.join(into, entry.name)
        if entry.is_dir(follow_symlinks=False):
            yield from _merged(entry.path, there)
        elif not entry.is_symlink():
            yield there


def _files(cwd: str, word) -> list[str]:
    path = os.path.join(cwd, word.text)
    if not word.wild:
        return [path]
    return list(itertools.islice(one_look.fits(path), _MAX_PLACES))


def _is_a_program(path: str) -> bool:
    try:
        with open(path, "rb") as f:
            return os.access(path, os.X_OK) and f.read(4).startswith(_PROGRAMS)
    except OSError:
        return False


def _why(root: str, program: str, word: str, link: str, real: str) -> str:
    itself = os.path.islink(link)
    link = os.path.relpath(link, root)
    how = "is" if os.path.normpath(word) == link else f"reaches '{link}',"
    does = "change it" if program in _CHANGES else "write over it"
    instead = "Leave it out"
    if not itself:
        how = ("leads" if how == "is" else how) + " through"
    elif program not in _CHANGES:
        instead = "To replace only the link, remove it first"
    return (
        f"'{word}' {how} a link to {real}, a file outside this project, and this command would "
        f"{does}. {instead}"
    )
