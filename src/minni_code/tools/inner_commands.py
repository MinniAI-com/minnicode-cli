"""The commands inside a command: what a `$(...)`, backticks, a `sh -c`, an eval or a trap runs, and
what a program gets to run on its input (`echo '...' | sh`, `make -f - <<E`, `ed <<< '!...'`).

The gate (shell.command_escape_reason) reads a command's text, and in quotes these are one word of
another program: `echo "`cat .env`"` named a file called .env`, and nothing asked where a `grep -r`
in a trap would look. So each of them is judged as a command of its own, in the folder it runs in.

What the outer command puts in and nobody can tell (`bash -c "ls src/$X"`) stays a variable there.

Pure text but for the folders a cd goes to. Not seen: a script that is in a file, and text that a
program works out at run time.
"""

from __future__ import annotations

import re
import shlex
from typing import Callable, Iterator

from minni_code.tools import handed_on, search_places
from minni_code.tools.command_parts import CODE, UNKNOWN, XARGS, Part, Reader
from minni_code.tools.shell_text import closing

_MAKES = frozenset("make gmake bmake just".split())
_EDITORS = frozenset("ed ex vi vim nvim gdb lldb sqlite3".split())
_LATER = frozenset("at batch parallel".split())
# How an editor, a debugger or sqlite3 is told to run a command.
_ORDER = re.compile(
    r"(?m)^\s*[:+]?(?:[\d.,$%]*\s*[rw]?\s*!|\.(?:shell|system)\s|(?:platform\s+)?shell\s)"
)
_RECIPE = re.compile(r"(?m)(^|;)[ \t]*[@+-]+")  # a recipe's line, `@grep` prints no echo of it
_FILLED_IN = re.compile(r"\$\{\w+[^}`$]*(?:\$\(|`)")  # ${X:-$(cat y)}
_IN_BACKTICKS = re.compile(r"`([^`]+)`")
_NOT_KNOWN = "${NOT_KNOWN}"  # in the text of a command: the reader's own mark is no text


class _Reader(Reader):
    def __init__(self, command: str, cwd: str):
        self.texts: list[tuple[str, tuple]] = []
        super().__init__(command, cwd)

    def go(self, text: str, cwds: tuple, nesting: int, held: bool) -> None:
        if nesting:
            self.texts.append((text, cwds))
        super().go(text, cwds, nesting, held)


def read(command: str, cwd: str) -> tuple[list[tuple[str, tuple]], list[list[str]], bool]:
    """(each text that runs as a command, with the folders it may run in; the words of every
    command, wrappers and all; whether one was too deep to follow)."""
    reader = _Reader(command, cwd)
    texts = reader.texts + [found for part in reader.parts for found in _orders(part)]
    for m in _FILLED_IN.finditer(command):
        end = command.find("`", m.end()) if m.group()[-1] == "`" else closing(command, m.end())
        texts.append((command[m.end() : end if end >= 0 else None], (cwd,)))
    words = [[w.text for w in written] for written in reader.written if written]
    for written in words:
        if "env" in written and (split := {"-S", "--split-string"} & {*written}):
            texts.append((" ".join(written[written.index(split.pop()) + 1 :]), (cwd,)))
    texts = [(text.replace(UNKNOWN, _NOT_KNOWN), cwds) for text, cwds in texts]
    return list(dict.fromkeys(texts)), words, reader.lost


def _orders(part: Part) -> Iterator[tuple[str, tuple]]:
    """What this program is given to run by another way than a shell's words."""
    told = [a.text for a in part.args]
    if part.program in _MAKES:
        for text in part.given:
            yield _RECIPE.sub(r"\1", text).replace("$$", "$"), part.cwds
    elif part.program in _EDITORS:
        for text in part.given + told:
            if _ORDER.search(text):
                yield _ORDER.sub("", text), part.cwds
    elif part.program in _LATER:
        yield from ((text, part.cwds) for text in part.given)
    elif part.program in XARGS and part.given:
        yield from ((line, part.cwds) for line in _filled(part))
    elif CODE.fullmatch(part.program) and not part.program.startswith("py"):
        for text in part.given + told:
            yield from ((found, part.cwds) for found in _IN_BACKTICKS.findall(text))


def _filled(part: Part) -> Iterator[str]:
    """`echo '-r KEY .' | xargs grep` as the command it runs."""
    options, inner = handed_on._after_options(part.args, "nPILsdEaJRS", handed_on._XARGS_LONG)
    mark = options.get("I") or options.get("J") or options.get("replace") or ""
    words = [shlex.quote(w.text) if w.sure else w.text for w in inner]
    for line in "\n".join(part.given).splitlines():
        if mark and any(mark in w for w in words):
            yield " ".join(words).replace(mark, line)
        else:
            yield " ".join([*words, line])


def programs(words: list[list[str]], name: Callable[[str], str]) -> list[list[str]]:
    """These commands from the program on that they start, behind `env`, `if`, `nice -n 5`."""
    return [left for written in words if (left := search_places.unwrapped(written, name))]
