"""A command's text as the simple commands in it: their words, what joins them, and what each one is
fed. For handed_on.py, which follows file names through a command.

It reads what sh, bash and zsh read alike: quotes, $NAME, $(...), backticks, <(...), redirects,
here-documents and the operators. Pure text: nothing is run and nothing looks at the disk.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from typing import Optional

OPENS = frozenset("{ if while until for case select".split())
CLOSES = frozenset("} done fi esac".split())
BETWEEN = frozenset("do then else elif !".split())
_VARIABLE = re.compile(r"\$(?:([A-Za-z_]\w*|[0-9@*])|\{[#!]?([A-Za-z_]\w*|[0-9@*])[^}]*\})")
_PLAIN = re.compile(r"[^\s'\"\\$`<>#;|&()]+")
_PLAIN_IN_QUOTES = re.compile(r"[^\"\\$`]+")
SHOWN_AGAIN = re.compile(r"/dev/(?:stdout|stderr|tty|fd/\d+)|/proc/self/fd/\d+")


@dataclass
class Command:
    words: list = field(default_factory=list)  # each a list of (kind, text, in quotes)
    after: str = ""  # the operator that ends it
    feeds: list = field(default_factory=list)  # commands and words whose text is its input
    opened: list = field(default_factory=list)  # words after `<`
    to_file: bool = False  # what it prints goes to a file
    writes: bool = False  # a redirect of any kind writes one
    targets: list = field(default_factory=list)  # the words that name the files it writes
    here: list = field(default_factory=list)  # here-documents


def closing(text: str, i: int) -> int:
    """Where the `)` is that closes the one opened before `i`."""
    depth, quote = 1, ""
    while i < len(text):
        c = text[i]
        if c == "\\" and quote != "'":
            i += 1
        elif quote:
            quote = "" if c == quote else quote
        elif c in "\"'":
            quote = c
        elif c in "()":
            depth += 1 if c == "(" else -1
            if not depth:
                return i
        i += 1
    return len(text)


def _dollar(text: str, i: int) -> Optional[tuple[tuple[str, str], int]]:
    """What `$` or a backtick at `i` stands for, and where it ends: ("run", a command) or
    ("var", a name)."""
    if text[i] == "`":
        end = text.find("`", i + 1)
        end = len(text) if end < 0 else end
        return ("run", text[i + 1 : end]), end + 1
    if text.startswith("$(", i):
        end = closing(text, i + 2)
        return ("run", text[i + 2 : end]), end + 1
    m = _VARIABLE.match(text, i)
    return (("var", m.group(1) or m.group(2)), m.end()) if m else None


def _runs_in(text: str) -> list[str]:
    """The commands of the `$(...)` and backticks in a text that the shell fills in."""
    found, i = [], 0
    while i < len(text):
        run = _dollar(text, i) if text[i] in "$`" else None
        found += [run[0][1]] if run and run[0][0] == "run" else []
        i = run[1] if run else i + 1 + (text[i] == "\\")
    return found


def _unescaped(text: str) -> str:
    try:
        return text.encode("latin-1", "backslashreplace").decode("unicode_escape")
    except UnicodeDecodeError:
        return text


def parse(text: str) -> list[Command]:
    """The simple commands of a text, in order. Never fails: an unclosed quote runs to the end."""
    commands = [Command()]
    word: Optional[list] = None
    goes, waiting = "", []  # what the next word is for; here-documents that start at a line's end
    i = 0

    def add(kind: str, value: str, quoted: bool) -> None:
        nonlocal word
        word = word if word is not None else []
        if kind == "text" and word and word[-1][0] == "text" and word[-1][2] == quoted:
            value = word.pop()[1] + value
        word.append((kind, value, quoted))

    def close() -> None:
        nonlocal word, goes
        if word is None:
            return
        plain = "".join(p[1] for p in word if p[0] == "text")
        if goes in ("out", "both", "other"):
            again = SHOWN_AGAIN.fullmatch(plain) or (
                goes != "out" and re.fullmatch(r"\d+-?|-", plain)  # >&2
            )
            if not again and plain != "/dev/null":
                commands[-1].writes = True
                commands[-1].targets.append(word)
            # `>&$X` may be `>&1`
            commands[-1].to_file |= not again and (
                goes == "out" or (goes == "both" and plain != "")
            )
        elif goes == "in":
            commands[-1].opened.append(word)
        elif goes == "text":
            commands[-1].feeds.append(word)
        elif goes == "here":
            waiting.append((commands[-1], plain, any(p[2] for p in word)))
        elif not goes:
            commands[-1].words.append(word)
        word, goes = None, ""

    while i < len(text):
        c = text[i]
        two = text[i : i + 2]
        if c in " \t\r":
            close()
        elif c == "'":
            end = text.find("'", i + 1)
            end = len(text) if end < 0 else end
            add("text", text[i + 1 : end], True)
            i = end
        elif c == '"':
            add("text", "", True)
            i += 1
            while i < len(text) and text[i] != '"':
                found = _dollar(text, i) if text[i] in "$`" else None
                if found:
                    add(*found[0], True)
                    i = found[1]
                    continue
                run = _PLAIN_IN_QUOTES.match(text, i)
                if not run and text[i] == "\\" and text[i + 1 : i + 2] in ('"', "\\", "$", "`"):
                    i += 1
                add("text", run.group() if run else text[i : i + 1], True)
                i = run.end() if run else i + 1
        elif c == "\\" and (os.name != "nt" or text[i + 1 : i + 2] in (";", "(", ")", "!", "{")):
            if text[i + 1 : i + 2] != "\n":
                add("text", text[i + 1 : i + 2], True)
            i += 1
        elif two == "$'":
            m = re.compile(r"\$'((?:\\.|[^'\\])*)'?", re.DOTALL).match(text, i)
            add("text", _unescaped(m.group(1)), True)
            i = m.end() - 1
        elif two == '$"':
            pass
        elif c in "$`" and _dollar(text, i):
            what, end = _dollar(text, i)
            add(*what, False)
            i = end - 1
        elif two in ("<(", ">("):
            end = closing(text, i + 2)
            if two == "<(":
                commands[-1].feeds.append(text[i + 2 : end])
                if not goes:
                    add("text", "<()", True)
            goes = "" if two == "<(" else goes
            i = end
        elif c in "<>" or two == "&>":
            if word and re.fullmatch(r"\d+", word[0][1]) and len(word) == 1:
                goes, word = ("" if word[0][1] == "1" else "other"), None
            close()
            m = re.compile(r"<<<|<<-?|<>|<&|<|&?>[>&|]?").match(text, i)
            kind = {"<<<": "text", "<<": "here", "<<-": "here", "<": "in"}.get(m.group(), "out")
            if m.group() == "<&":
                kind = "copy"
            elif m.group() == ">&":
                kind = goes or "both"  # `>&2`, or a file for all it says
            elif goes == "other" and kind == "out" or m.group() == "<>":
                kind = "other"
            goes = kind
            i = m.end() - 1
        elif c == "#" and word is None:
            end = text.find("\n", i)
            i = (len(text) if end < 0 else end) - 1
        elif c == "\n" and not waiting and not (word or commands[-1].words) and _goes_on(commands):
            pass  # `find . |` at the end of a line: the pipe goes on in the next
        elif c in ";|&\n()":
            close()
            op = two if two in ("||", "&&", "|&", ";;") else c
            commands[-1].after = "|" if op == "|&" else ";" if op in ("\n", ";;") else op
            commands.append(Command())
            i += len(op) - 1
            if c == "\n" and waiting:
                for owner, end_word, quoted in waiting:
                    lines = []
                    while i + 1 < len(text):
                        end = text.find("\n", i + 1)
                        end = len(text) if end < 0 else end
                        line, i = text[i + 1 : end], end
                        if line.strip("\t") == end_word:
                            break
                        lines.append(line)
                    owner.here.append("\n".join(lines))
                    if not quoted:  # the shell fills in what the text runs
                        owner.feeds.extend(_runs_in("\n".join(lines)))
                waiting.clear()
        else:
            run = _PLAIN.match(text, i)
            add("text", run.group() if run else c, False)
            i = run.end() - 1 if run else i
        i += 1
    close()
    return _with_loop_input(commands)


def _goes_on(commands: list[Command]) -> bool:
    return len(commands) > 1 and commands[-2].after in ("|", "&&", "||")


def _with_loop_input(commands: list[Command]) -> list[Command]:
    """`while read f; do ...; done < <(find .)`: what is fed to `done` is the loop's input."""
    open_at = []
    for c in commands:
        for word in c.words:
            key = word[0][1] if len(word) == 1 else ""
            if key in OPENS:
                open_at.append(c)
            elif key in CLOSES and open_at:
                open_at.pop().feeds.extend(c.feeds)
            elif key not in BETWEEN:
                break
    return commands
