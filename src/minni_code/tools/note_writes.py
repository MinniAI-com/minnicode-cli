"""Whether a command may write one of the project's own notes, where those are kept in the project
(an app: MINNI.md, its local twin, their modules). After a session read outside text such a change
asks first, as one by a file tool does (safety.outside_save).

A command that names a note and is not known to only read counts, so a new way to write asks. A
script that opens the file by itself, a name put together from pieces and a folder copied over the
project are not seen.
"""

import fnmatch
import os
import re

from minni_code.memory import notes_trust
from minni_code.tools import found_writes, one_look, shell
from minni_code.tools.shell_text import parse

_WORDS = re.compile(r"[\s\"'=(),;|&<>]+")
_CHOICE = re.compile(r"(?<=[\w./-])\{[^{}\s]*\}|\{[^{}\s]*\}(?=[\w./-])")  # {MINNI,README}.md
_NOWHERE = re.compile(r"(?:&|\b\d)?>>?\s*(?:/dev/null|\$null|nul)(?![^\s;|&)])", re.IGNORECASE)
_READERS = shell.READERS | frozenset(
    "[ cmp cut diff false nl pwd shasum md5 md5sum sha256sum test true".split()
)
_GIT_KEEPS = frozenset("add blame commit diff log ls-files show status".split())
_SED_PRINTS = re.compile(r"[\d,$]+p")
_MAX_FOUND = 2000  # files looked at behind one wildcard


@one_look.one_question()
def may_write(command: str, cwd: str) -> bool:
    if notes_trust.kept_here() and _names_a_note(command, cwd) and not _only_reads(command):
        return True
    return found_writes.may_write(command, cwd)


def _names_a_note(command: str, cwd: str) -> bool:
    texts = {command, command.replace("\\", "/"), shell.flatten(command)}
    words = {w for t in texts for w in _WORDS.split(_CHOICE.sub("*", t)) if w}
    return any(_is_a_note(word, cwd) for word in words)


def _is_a_note(word: str, cwd: str) -> bool:
    if notes_trust.is_name(word):
        return True
    path = os.path.join(cwd, os.path.expanduser(word))
    try:
        if not any(c in word for c in "*?["):
            return notes_trust.is_own(os.path.realpath(path))
        name = word.rpartition("/")[2].lower()
        if name.strip("*.") and any(fnmatch.fnmatchcase(n, name) for n in notes_trust.names_here()):
            return True  # `sed -i s/a/b/ *.md`, in whatever folder it is by then
        for n, found in enumerate(one_look.fits(path)):
            if n >= _MAX_FOUND or notes_trust.is_own(os.path.realpath(found)):
                return True
    except (OSError, ValueError, re.error, one_look.TooMany):
        return True
    return False


def _only_reads(command: str) -> bool:
    text = _NOWHERE.sub(" ", command)
    if shell.only_reads(text):
        return True
    if os.name == "nt":
        return False
    return all(_reads(c) for c in parse(text) if c.words or c.writes)


def _reads(command) -> bool:
    if command.writes or command.here or command.feeds or not command.words:
        return False
    if any(kind != "text" for word in command.words for kind, _value, _quoted in word):
        return False
    program, *args = ("".join(value for _k, value, _q in word) for word in command.words)
    program = program.lower()
    if program == "git":
        rest = args[1:]
        return args[:1] != [] and args[0] in _GIT_KEEPS and not any("--o" in a for a in rest)
    if program == "sed":
        return (
            len(args) > 1
            and args[0] == "-n"
            and bool(_SED_PRINTS.fullmatch(args[1]))
            and (not any(a.startswith("-") for a in args[2:]))
        )
    safe = shell._SAFE_FLAGS.get(program)
    if safe is not None:
        return all(a.split("=", 1)[0] in safe for a in args if a.startswith("-"))
    return program in _READERS
