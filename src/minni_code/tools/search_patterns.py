"""The pattern of a search, taken out of a command before its names are judged.

`grep -rn '/*' src` looks for the start of a comment, and the gate (shell.command_escape_reason)
refused it as a command that names every folder at the top of the disk. A pattern opens no file, so
the command is judged with a plain word in its place. That holds only when the word really is the
pattern, so whatever is not read with certainty stays in and is judged as before:

- the command is words, quotes and the operators between commands (left_out._read), and what it
  prints goes to the screen, through programs that only shorten or sort it at most: a name that a
  `grep -o` prints can be a file for the next program;
- the program is a grep, rg, `git grep` or `git log` by its bare name, every option before the
  pattern is known here, and the shell hands the pattern on as it is written;
- no word that the shell fills in can turn into an option.

Greps differ: macOS's takes no separate word for `--context`, so `--context x key` looks for x in
key. An option belongs in a list here only when every grep reads it that way. Not on Windows, whose
shells read quotes another way.
"""

from __future__ import annotations

import glob
import os
import re
from typing import Optional

from minni_code.tools import left_out, one_look

STAND_IN = "a-pattern"
# Each gives a search options that its command does not show.
_SET_ELSEWHERE = ("GREP_OPTIONS", "RIPGREP_CONFIG_PATH", "POSIXLY_CORRECT")


class _Options:
    """What a program takes: letters and long names without a value and with one, and the ones whose
    value is the pattern. `first`: with none of these, the first other word is the pattern."""

    def __init__(self, alone, values, patterns, long_alone, long_values, first=True, joined=False):
        self.alone, self.values, self.patterns = alone, values, patterns.split()
        self.long_alone, self.long_values = set(long_alone.split()), set(long_values.split())
        self.first = first
        self.joined = joined  # any --name=value is one word and changes nothing here


_GREP = _Options(
    "EFGPTuivywxcLloqsbHhnUZzrRaIOSp0123456789",
    "ABCDdefm",
    "e regexp",
    "extended-regexp fixed-strings basic-regexp perl-regexp ignore-case no-ignore-case word-regexp "
    "line-regexp null-data no-messages invert-match byte-offset line-number line-buffered "
    "with-filename no-filename only-matching quiet silent text recursive dereference-recursive "
    "files-without-match files-with-matches count null color colour",
    "after-context before-context context include exclude include-dir exclude-dir max-count regexp "
    "file",
)
_RG = _Options(
    "acFHiIlLnNopPqsSuUvwxz0.",
    "ABCEMTdefgjmrt",
    "e regexp",
    "hidden no-hidden no-ignore no-ignore-vcs no-ignore-parent line-number no-line-number "
    "ignore-case smart-case case-sensitive fixed-strings word-regexp line-regexp multiline "
    "multiline-dotall count count-matches files-with-matches files-without-match only-matching "
    "invert-match follow text pcre2 heading no-heading with-filename no-filename trim vimgrep json "
    "stats quiet passthru column pretty null unrestricted no-messages no-config crlf",
    "after-context before-context context glob iglob max-columns max-count max-depth regexp file "
    "replace sort sortr threads type type-not color encoding",
)
_GIT_GREP = _Options(
    "aIivwhHEGPFnlLzocpWqr0123456789",
    "ABCefm",
    "e",
    "cached untracked no-index text ignore-case word-regexp invert-match extended-regexp "
    "basic-regexp perl-regexp fixed-strings line-number column files-with-matches name-only "
    "files-without-match null only-matching count color no-color break heading show-function "
    "function-context all-match quiet recursive no-recursive and or not full-name",
    "after-context before-context context max-count max-depth threads",
)
_GIT_LOG = _Options(
    "pizuEFPs0123456789",
    "nSG",
    "S G grep",
    "oneline all branches tags remotes graph decorate no-decorate stat shortstat numstat patch "
    "no-patch name-only name-status reverse merges no-merges first-parent follow "
    "regexp-ignore-case extended-regexp fixed-strings perl-regexp all-match invert-grep "
    "pickaxe-regex pickaxe-all abbrev-commit color no-color date-order topo-order cherry-pick",
    "grep max-count skip since after until before author committer",
    first=False,
    joined=True,
)
_NUMBERS = frozenset("after-context before-context context max-count max-depth threads".split())
_ODD = frozenset({"context"})  # macOS's grep: a value only behind a `=`
_FILTERS = frozenset("head tail wc sort uniq cat less more cut nl tr column".split())
_BETWEEN = re.compile(
    r"(?:\s|;|&&|\|\|?|(?:[12]?>&[12]|[12]?>>?\s*/dev/null|&>\s*/dev/null)(?=[\s;|&]|$))*"
)
_FILLED_IN = re.compile(r"[\w@%+,:./=~*?\[\]'\"-]+")


def taken_out(command: str, cwd: str) -> str:
    """The command with STAND_IN for each word that is surely a search's pattern."""
    if not command or any(name in command or name in os.environ for name in _SET_ELSEWHERE):
        return command
    commands = left_out._read(command)
    # `cat $_`: the last word of the command before it, which may be the pattern.
    filled = any("$" in _raw(command, w) for words in commands for w in words if not w.exact)
    if not commands or filled or not _ends_on_the_screen(command, commands):
        return command
    moved = any(words[0].text in ("cd", "pushd", "popd") for words in commands)
    spans = []
    for words in commands:
        found = _patterns(command, words, None if moved else cwd)
        spans += [
            (words[n].start, words[n].end, kept + STAND_IN)
            for n, kept in found
            if words[n].text != kept  # an empty pattern names nothing
        ]
    for start, end, text in sorted(spans, reverse=True):
        command = command[:start] + text + command[end:]
    return command


def _ends_on_the_screen(text: str, commands: list) -> bool:
    at = 0
    for words in commands:
        for n, word in enumerate(words):
            between = text[at : word.start]
            if not _BETWEEN.fullmatch(between):
                return False
            if n == 0 and re.search(r"(?<!\|)\|(?!\|)", between) and not _only_shortens(words):
                return False
            at = word.end
    return bool(_BETWEEN.fullmatch(text[at:]))


def _only_shortens(words: list) -> bool:
    """It prints what it is fed, or some of it, and takes none of it for a file's name."""
    program, args = words[0].text, [w.text for w in words[1:]]
    if program in left_out._GREPS or program == "rg":
        return not any(re.match(r"-\w*f|--(?:file|pre)", a) for a in args)
    if program not in _FILTERS or any(a.startswith("--") for a in args):
        return False
    writes = {"sort": r"-\w*[oT]", "uniq": r"[^-]"}.get(program)
    return not writes or not any(re.match(writes, a) for a in args)


def _patterns(command: str, words: list, cwd: Optional[str]) -> list[tuple[int, str]]:
    """(which word, what of it is not the pattern) for each pattern of this command, up to the first
    word that is not understood: what is read before that one is sure."""
    program, at = words[0].text, 1
    if program in left_out._GREPS or program == "rg":
        known = _RG if program == "rg" else _GREP
    elif program == "git":
        while at < len(words) and words[at].text in ("--no-pager", "-P", "-C"):
            at += 1 + (words[at].text == "-C")
        if at >= len(words) or not all(w.exact for w in words[: at + 1]):
            return []
        known = {"grep": _GIT_GREP, "log": _GIT_LOG}.get(words[at].text)
        at += 1
    else:
        return []
    found: list[tuple[int, str]] = []
    first: Optional[int] = None  # the first word that is no option
    placed = False
    while known and at < len(words):
        word, n = words[at], at
        text = word.text
        at += 1
        if text[:1] != "-" or text == "-":
            if not _stays_a_file(command, word, cwd):
                return found
            first = n if first is None else first
            if known is _GIT_GREP:
                break  # git reads no option after it
        elif text == "--" and word.exact:
            if known.first and known is not _GIT_GREP and first is None and at < len(words):
                first = at
            break
        elif text[:2] == "--":
            name, given, value = text[2:].partition("=")
            if not word.exact and not (given and _FILLED_IN.fullmatch(_raw(command, word))):
                return found
            if name in known.long_values:
                if not given:
                    if name in _ODD or not _is_its_value(words, at, name in _NUMBERS):
                        return found
                    n, value, at = at, words[at].text, at + 1
                if name in known.patterns and words[n].exact:
                    found.append((n, words[n].text[: len(words[n].text) - len(value)]))
            elif name not in known.long_alone and not (known.joined and given):
                return found
            placed |= name == "file"
        else:
            if not word.exact:
                return found
            letters = re.match(f"-[{re.escape(known.alone)}]*", text).group()
            letter, value = text[len(letters) :][:1], text[len(letters) + 1 :]
            if not letter:
                continue
            if letter not in known.values:
                return found
            if not value:
                if not _is_its_value(words, at, letter in "ABCm"):
                    return found
                n, value, at = at, words[at].text, at + 1
            if letter in known.patterns:
                found.append((n, words[n].text[: len(words[n].text) - len(value)]))
            placed |= letter == "f"
    if known and known.first and not found and not placed and first and words[first].exact:
        return [(first, "")]
    return found


def _is_its_value(words: list, at: int, number: bool) -> bool:
    """The word there is surely the value of the option before it."""
    return at < len(words) and words[at].exact and (words[at].text.isdigit() or not number)


def _raw(command: str, word) -> str:
    return command[word.start : word.end]


def _stays_a_file(command: str, word, cwd: Optional[str]) -> bool:
    """The shell makes no option of the word: `{-e,x}` is two words, and `*` may be a file -e."""
    raw = _raw(command, word)
    if word.exact or (_FILLED_IN.fullmatch(raw) and raw[0] not in "*?["):
        return True
    if cwd is None or not _FILLED_IN.fullmatch(raw):
        return False
    try:
        fits = one_look.fits(os.path.join(glob.escape(cwd), word.text))
        return not any(os.path.relpath(path, cwd).startswith("-") for path in fits)
    except (OSError, ValueError, re.error, one_look.TooMany):
        return False
