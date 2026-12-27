"""The project's own Python, taken out of a command before its paths are judged.

A virtualenv's `bin/python` is a link to the Python it was made with, which on many computers is in
a system folder. The gate (shell.command_escape_reason) judges where a path really leads, so
`.venv/bin/python` was let through only as the first word of a command, and `PYTHON=.venv/bin/python
make test` was refused. Running that link is no wider than running python by its name. Opening it
is: what a command writes to the link lands in the system's file.

So this knows the few places where the link is only run, handed to a build as the Python to use, or
asked about, and puts a plain `python3` there. In any other place it stays in the command and is
judged as before, and so is every command that is more than words, quotes and the operators between
commands:

- `PY=.venv/bin/python; $PY -m pytest`: every later `$PY` starts a command. A `cp x $PY` keeps it.
- `env -u NAME .venv/bin/python ...`, with no other option of env's.
- `PYTHON=.venv/bin/python make test`, and the same after `env`, for the build programs below, when
  what they print only goes to the screen (`make -p` prints its variables).
- `test -x .venv/bin/python` and `[ -x ... ]`, which print nothing, and a `readlink` whose answer
  only goes to the screen.

The link itself has to be one: in the folder of a virtualenv (`pyvenv.cfg`) that is really inside
the project, to a file with a Python's name. Off Windows only, where the file is no link.
"""

from __future__ import annotations

import os
import re
from typing import Optional

from minni_code.tools import fs, left_out, plain_wildcards, search_patterns

STAND_IN = "python3"
_WRITTEN = re.compile(r"(?:[^\n]*/)?bin/python(?:3(?:\.\d+)?)?")
_REAL_NAME = re.compile(r"python(?:\d(?:\.\d+)?)?")
_GIVEN = re.compile(r"([A-Za-z_]\w*)=(.*)", re.DOTALL)
_BUILDS = frozenset("make gmake just tox nox npm yarn pnpm cargo".split())
_ASKS = frozenset({"-x", "-e", "-f", "-h", "-L"})
_READLINK = frozenset({"-f", "-e", "-m", "-n"})
# What the shell fills in, all of it: a name of the command's own. Not `$_`, the last word of the
# command before, nor `$BASH_COMMAND`, nor a name inside a name.
_FILLED_IN = re.compile(r"\$(?:\?|(?!BASH|_\b)[A-Za-z_]\w*|\{(?!BASH|_\})[A-Za-z_]\w*\})")
_OTHER_PATH = re.compile(r"(?<!\w)PATH\+?=")
_TESTS = {"test": None, "[": "]", "[[": "]]"}


def taken_out(command: str, root: str) -> str:
    """The command with STAND_IN for the project's own Python where that is only run."""
    if os.name == "nt" or "bin/python" not in (command or ""):
        return command
    base = _folder(command, root)
    if base is None or "(" in command or _OTHER_PATH.search(command):
        return command
    if command.count("$") != len(_FILLED_IN.findall(command)):
        return command
    commands = left_out._commands(command) or []
    shown = search_patterns._ends_on_the_screen(
        command, commands
    )  # and nothing takes it from there
    links: dict[str, bool] = {}

    def own(word: str) -> bool:
        if word not in links:
            links[word] = is_own(word, base, root)
        return links[word]

    spans: list[tuple[int, int, str]] = []
    set_here: dict[str, list] = {}  # name: the spans of its assignments
    named: dict[str, int] = {}  # name: how often it is accounted for
    for words in commands:
        while words and words[0].text in left_out._KEYWORDS:
            words = words[1:]
        given = []
        while words and _GIVEN.fullmatch(words[0].text):
            given.append(words[0])
            words = words[1:]
        program = words[0].text if words else ""
        if program in left_out._NAMES_CHANGE:
            return command
        if not words:  # NAME=value alone: it is this shell's from here on
            for word, name in _python_given(given, own):
                span = (word.start, word.end, f"{name}={STAND_IN}")
                set_here.setdefault(name, []).append(span)
            for word in given:  # PY=python3 in the else too
                name = _GIVEN.fullmatch(word.text).group(1)
                named[name] = named.get(name, 0) + word.exact
            continue
        if program == "env":
            words = _after_env(words[1:], given)
            if not words:
                continue
            program = words[0].text
            if words[0].exact and own(program):
                spans.append((words[0].start, words[0].end, STAND_IN))
        used = None if words[0].exact else re.fullmatch(r"\$(?:(\w+)|\{(\w+)\})", program)
        if used:
            name = used.group(1) or used.group(2)
            named[name] = named.get(name, 0) + 1
        if program in _BUILDS and shown:
            spans += [(w.start, w.end, f"{n}={STAND_IN}") for w, n in _python_given(given, own)]
        asked = _asked_about(words, shown)
        if asked is not None and own(asked.text):
            spans.append((asked.start, asked.end, STAND_IN))
    for name, found in set_here.items():
        everywhere = len(re.findall(rf"(?<!\w){name}(?!\w)", command))
        if everywhere == named[name] and name not in os.environ:
            spans += found
    for start, end, text in sorted(spans, reverse=True):
        command = command[:start] + text + command[end:]
    return command


def is_own(word: str, base: str, root: str) -> bool:
    """`word`, seen from the folder `base`, is the Python link of a virtualenv inside `root`, and
    leads into a system folder: any other place is judged as it is."""
    if not _WRITTEN.fullmatch(word):
        return False
    link = os.path.join(base, word)
    folder = os.path.dirname(link)
    venv = os.path.realpath(os.path.dirname(folder))
    if not venv.startswith(os.path.realpath(root) + os.sep):
        return False
    if os.path.realpath(folder) != os.path.join(venv, "bin"):
        return False
    if not os.path.isfile(os.path.join(venv, "pyvenv.cfg")) or not os.path.islink(link):
        return False
    real = os.path.realpath(link)
    return (
        os.path.isfile(real)
        and bool(_REAL_NAME.fullmatch(os.path.basename(real)))
        and fs.refused_location(real) == fs.SYSTEM_FOLDER
    )


def _folder(command: str, root: str) -> Optional[str]:
    """The folder the whole command runs in: the root, or the one a first `cd` moves to. None when
    it changes later on."""
    moves = plain_wildcards._MOVES.findall(command)
    if not moves:
        return root
    first = plain_wildcards._CD_FIRST.match(command)
    folder = os.path.join(root, os.path.expanduser(first.group(1))) if first else ""
    return os.path.realpath(folder) if len(moves) == 1 and os.path.isdir(folder) else None


def _python_given(words: list, own) -> list:
    """(word, name) of each NAME=<the project's Python>."""
    parts = ((w, _GIVEN.fullmatch(w.text)) for w in words if w.exact)
    return [(w, m.group(1)) for w, m in parts if m and own(m.group(2))]


def _after_env(words: list, given: list) -> list:
    """The command that env runs, its assignments added to `given`; [] when an option is not one of
    these, or there is no command: env then prints them."""
    while words:
        text = words[0].text
        if _GIVEN.fullmatch(text):
            given.append(words[0])
            words = words[1:]
        elif text in ("-i", "-", "--ignore-environment") or re.fullmatch(r"--unset=\w+", text):
            words = words[1:]
        elif text == "-u" and len(words) > 1 and re.fullmatch(r"\w+", words[1].text):
            words = words[2:]
        else:
            return [] if text.startswith("-") else words
    return []


def _asked_about(words: list, shown: bool):
    """The one word a `test`, a `[` or a readlink asks about, or None."""
    if not all(w.exact or w.text in ("[", "]", "[[", "]]") for w in words):
        return None
    texts = [w.text for w in words]
    if texts[0] in _TESTS:
        closed = _TESTS[texts[0]]
        if closed and texts[-1] != closed:
            return None
        inside = words[1:-1] if closed else words[1:]
        if inside and inside[0].text == "!":
            inside = inside[1:]
        return inside[1] if len(inside) == 2 and inside[0].text in _ASKS else None
    if texts[0] == "readlink" and all(t in _READLINK for t in texts[1:-1]) and len(texts) > 1:
        return words[-1] if shown else None
    return None
