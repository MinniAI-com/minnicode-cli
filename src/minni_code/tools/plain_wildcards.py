"""Whether a command is plain enough to judge a wildcard in it by the files it fits.

`*.json` fits credentials.json as well as package.json, so its name alone decides and it is refused
(shell._secret_reference). In a plain command more is known: the shell fills the wildcard in, in a
folder that is spelled out, or a find, a grep, an rg or a git looks below one. There the files that
exist decide (shell._wildcard_files_reason, handed_on.py).

This knows the plain shapes and nothing else. A folder that a variable or another command gives, a
pattern in pieces, one for a program that looks for files in its own way, git's history, a second
change of folder, a program that may make files first: what is not known here is not plain, and the
name decides. So a new shape that nobody thought of is refused, never let through.
"""

from __future__ import annotations

import os
import re
from collections import Counter
from typing import Callable

from minni_code.tools import handed_on, left_out, one_look
from minni_code.tools.handed_on import Word
from minni_code.tools.shell_text import BETWEEN, CLOSES, OPENS, Command, closing, parse

_DEEP = 2  # less than shell._MAX_NESTING, below which nothing looks
THIS_FOLDER = re.compile(r"(\"?)(?:\$PWD|\$\{PWD\}|\$\(pwd\)|`pwd`)\1(?=/)")
_NOWHERE = re.compile(r"(?:&|\b\d)?>>?\s*/dev/null\b")
_NAME = re.compile(r"(?:~/)?[\w./*?\[\]!@-]+")
_CD_FIRST = re.compile(r"\s*\(?\s*cd\s+((?:~/)?(?:\.\./)*[\w.@-][\w./@-]*)\s*(?:&&|;)")
_MOVES = re.compile(
    r"(?<![\w./-])(?:cd|chdir|pushd|popd|CDPATH)(?![\w-])|chdir|-execdir|-okdir|\s-C(?!\s*\d)|"
    r"--(?:directory|prefix|cwd|root|chdir|git-dir|work-tree)\b"
)
# They print, count or look. What some of them could write, or run, is in _HARMLESS.
_READERS = left_out.GREPS | frozenset(
    (
        "[ [[ : awk base64 basename cat cd cmp column comm cut diff dirname du echo exit false "
        "find fold gfind git gls gwc head hexdump jq less ls mapfile md5 md5sum more nl od paste "
        "printf pwd read readarray readlink realpath rev rg sed set sha1sum sha256sum shasum shopt "
        "sort stat strings tac tail test tr tree true uniq wc xargs xxd"
    ).split()
)
_FINDS = frozenset({"find", "gfind"})
_LOOKS = left_out.GREPS | _FINDS | {"rg", "git"}
# Given a folder, these read nothing below it.
_ONE_FILE = _READERS - _LOOKS - {"xargs", "diff"}
# Given a file that is not there, these print its name to nobody but the person: `echo`, `basename`,
# `awk` and others say it on, and a wildcard that fits nothing is such a name.
_SAY_NOTHING = left_out.GREPS | frozenset(
    (
        "base64 cat cmp comm cut diff du find fold gfind git gls gwc head hexdump less ls md5 "
        "md5sum more nl od paste rev rg sed sha1sum sha256sum shasum sort stat strings tac tail "
        "uniq wc xxd"
    ).split()
)
_ERRORS_TOO = re.compile(r">&|&>|\|&")
_RUN_BY_ANOTHER = _ONE_FILE - {"awk", "sed", "sort", "uniq", "xxd"} | left_out.GREPS
# The words after the program, joined with a line's end: only what is known to write no file and to
# start no program.
_HARMLESS = {
    "awk": re.compile(r"(?:(?!system|getline|close|[>|@]|(?:^|\n)-)[\s\S])*"),
    "base64": re.compile(r"(?!(?:[\s\S]*\n)?-[^\n]*o)[\s\S]*"),
    "less": re.compile(r"(?!-)[^\n]*(?:\n(?!-)[^\n]*)*"),
    "sed": re.compile(
        r"(?:-[nE]+\n)*(?:\d*(?:,\d+)?p"
        r"|s([/|#,])(?:(?!\1)[^\n\\]|\\.)*\1(?:(?!\1)[^\n\\]|\\.)*\1[gpI]*)"
        r"(?:\n(?!-)[^\n]*)*"
    ),
    "set": re.compile(r"--(?:\n[\s\S]*)?"),
    "shopt": re.compile(r"-s(?:\n(?:globstar|nullglob|failglob|dotglob))+"),
    "sort": re.compile(
        r"(?:-[bdfghnruVz]+|-[kt][^\n]*|(?!-)[^\n]*)(?:\n(?:-[bdfghnruVz]+|(?!-)[^\n]*))*|"
    ),
    "tree": re.compile(r"(?!(?:[\s\S]*\n)?-[a-zA-Z]*[oR])[\s\S]*"),
    "uniq": re.compile(r"(?:-[cdiu]+)?"),
    "xxd": re.compile(r"(?!-)[^\n]*"),
}
_FIND_TESTS = frozenset(
    (
        "-name -iname -path -ipath -type -maxdepth -mindepth -not -o -or -a -and -print -print0 "
        "-exec -ok -size -mtime -mmin -newer -empty -prune -depth -xdev"
    ).split()
)
_RG_OPTIONS = frozenset(
    (
        "n i S s l c w F e g o N H A B C m u . t files glob iglob hidden line-number ignore-case "
        "smart-case files-with-matches count word-regexp fixed-strings max-count no-ignore "
        "no-heading sort type"
    ).split()
)
_GIT_GREP_OPTIONS = frozenset("n i l c w h H E F P o q A B C e".split())
_GIT_PRINTS_NAMES = {
    "add": r"-[AufnN]+|--all|--update|--force|--dry-run",
    "ls-files": r".*",
    "rm": r"-[rfqn]+|--cached",
    "status": r"-[sb]+|--short|--branch|--porcelain",
}
_XARGS = r"-0|-r|-t|-[nPL]\d*|-I|\{\}|-I\{\}|\d+"
_GIT_READS = frozenset({"blame", "branch", "diff", "grep", "log", "rev-parse", "show"})


class _NotPlain(Exception):
    pass


def judged(root: str, command: str, fits: Callable[[str], bool]) -> frozenset[str]:
    """The wildcards of a command that the files they fit may decide, as they are written in it: all
    that `fits` says could be a secrets file, or none. None on Windows, whose shells read a command
    in another way."""
    if os.name == "nt":
        return frozenset()
    text = _NOWHERE.sub(" ", THIS_FOLDER.sub(".", command or ""))
    text = re.sub(r"\\([*?\[])", r"\1", text)
    there = Counter(t for t in handed_on.TOKENS.split(text.replace("`", " ")) if fits(t))
    if not there:
        return frozenset()
    try:
        reader = _Plain(root, text, fits)
        reader.read(text, 0)
    except _NotPlain:
        return frozenset()
    # Each one is accounted for, as often as it is written: what was overlooked is not plain.
    return frozenset(there) if reader.seen == there else frozenset()


class _Plain:
    def __init__(self, root: str, text: str, fits: Callable[[str], bool]):
        self.fits, self.seen = fits, Counter()
        self.made = False  # a program ran that may make a file
        self.alone = sum(bool(c.words) for c in parse(text)) == 1
        self.cwd = root
        moves = _MOVES.findall(text)
        first = _CD_FIRST.match(text)
        if len(moves) > 1 or (moves and not first):
            raise _NotPlain
        if first:
            self.cwd = os.path.join(root, os.path.expanduser(first.group(1)))
            start = len(text) - len(text.lstrip())
            inside = text[start] == "("  # then all of the command is, not only the cd
            if not os.path.isdir(self.cwd) or (
                inside and closing(text, start + 1) != len(text.rstrip()) - 1
            ):
                raise _NotPlain
        self.hidden = "dotglob" in text
        self.errors = bool(_ERRORS_TOO.search(text))  # and what goes wrong is handed on

    def read(self, text: str, nesting: int) -> None:
        if nesting > _DEEP:
            raise _NotPlain
        commands = parse(text)
        # In a loop the last command runs before the first one too.
        loops = any(len(w) == 1 and w[0][1] in OPENS for c in commands for w in c.words[:1])
        for n, c in enumerate(commands):
            before = commands[n - 1] if n else Command()
            array = before.after == "(" and _is_array(before)
            self._command(c, nesting, array, loops)

    def _command(self, c: Command, nesting: int, array: bool, loops: bool) -> None:
        if c.words and c.after == "(":
            if _is_array(c):
                return
            raise _NotPlain  # cat() { ... }
        words = list(c.words)
        if words and words[0][0][1] == "for" and len(words[0]) == 1:
            words = words[3:] and [[("text", "echo", False)], *words[3:]]
        while words and len(words[0]) == 1 and words[0][0][1] in OPENS | CLOSES | BETWEEN:
            words = words[1:]
        bare = words if array else _without_wrappers(words)
        program = "" if array or not bare else _text(bare[0])
        if re.fullmatch(r"/(?:usr/)?bin/\w+", program):
            program = program.rsplit("/", 1)[-1]
        if c.to_file or c.here:
            raise _NotPlain
        for word in [*words, *c.opened, *(f for f in c.feeds if not isinstance(f, str))]:
            for kind, inside, _quoted in word:
                if kind == "run":
                    self.read(inside, nesting + 1)
        for feed in c.feeds:
            if isinstance(feed, str):
                self.read(feed, nesting + 1)
        if program in handed_on.SHELLS:
            return self._shell(bare, nesting)
        made = self.made
        if program and not _only_reads(program, bare):
            stores = program in handed_on.STORES and not self.alone
            if loops or stores or not all(map(_is_text, bare)):
                raise _NotPlain
            self.made = True
        args = bare[1:] if program else bare
        self._options(program, [_text(w) for w in args])
        if program in _LOOKS and not all(map(_is_text, bare)):
            raise _NotPlain  # find "$there" -name '*.json'
        if any(_joins_a_path(w) for w in words):
            raise _NotPlain
        if program and any(re.match(r"\w+\+?=.", _text(w)) for w in words[:1]):
            raise _NotPlain
        for word in [*args, *c.opened]:
            text = _text(word)
            if any(self.fits(t) for t in handed_on.TOKENS.split(text)):
                if made:
                    raise _NotPlain  # it may have made the file that this one fits
                self._wildcard(program, bare, word, text, self.alone and not nesting)
        if bare and program and self.fits(program):
            raise _NotPlain  # the wildcard is the program

    def _shell(self, bare: list, nesting: int) -> None:
        """`sh -c 'cat *.json'` and nothing more."""
        if len(bare) != 3 or _text(bare[1]) != "-c" or not _is_text(bare[2]):
            raise _NotPlain
        self.read(_text(bare[2]), nesting + 1)

    def _options(self, program: str, texts: list[str]) -> None:
        """What each program is told, where a word can make it write, run, or look elsewhere."""
        harmless = _HARMLESS.get(program)
        if harmless and not harmless.fullmatch("\n".join(texts)):
            raise _NotPlain
        runs: list[str] = []
        if program in left_out.GREPS:
            read = left_out.options("grep", texts)
            if read is None or {"R", "dereference-recursive"} & set(read[0]):
                raise _NotPlain  # it follows links
        elif program == "rg":
            read = left_out.options("rg", texts)
            if read is None or not set(read[0]) <= _RG_OPTIONS:
                raise _NotPlain
        elif program in _FINDS:
            at = next((i for i, t in enumerate(texts) if t in ("-exec", "-ok")), len(texts))
            runs, asked = texts[at + 1 :], [t for t in texts[:at] if t.startswith("-")]
            if not set(asked) <= _FIND_TESTS or {"-exec", "-ok", "-delete"} & set(runs):
                raise _NotPlain
        elif program == "xargs":
            at = next((i for i, t in enumerate(texts) if not re.fullmatch(_XARGS, t)), len(texts))
            runs = texts[at:]
        if runs and (
            runs[0] not in _RUN_BY_ANOTHER
            or (runs[0] in left_out.GREPS and left_out.recursive(runs[1:]))
        ):
            raise _NotPlain

    def _wildcard(self, program: str, bare: list, word: list, text: str, alone: bool) -> None:
        """One that fits a secrets file: where it is filled in, or what is looked for, is known."""
        option = re.match(r"--?[\w-]+=", text)
        text = text[option.end() :] if option else text
        negated = text.startswith("!")
        folder, _, _name = text.rpartition("/")
        if (
            not all(map(_is_text, bare))
            or any(_unfilled(w) for w in bare)
            or not _NAME.fullmatch(text)
            or re.search(r"\[[^\]]*[A-Z]", text)
            or re.search(r"(?:^|/)\.[*?\[]", text)  # `.*/` is the folder above, too
            or (self.hidden and re.search(r"[*?\[]", folder))
        ):
            raise _NotPlain
        if program in _FINDS:
            at = next(n for n, w in enumerate(bare) if w is word)
            if any(_text(w) in ("-exec", "-ok") for w in bare[:at]):
                raise _NotPlain  # find . -exec echo 'c*.json' \;
        given = option or negated or word[-1][2]
        if given and program in left_out.GREPS and not re.fullmatch(r"\*[^*?\[]*", text):
            raise _NotPlain  # macOS's grep holds it against the whole path: '*conf*', 'co*.json'
        if program == "git":
            if not _git_names_only([_text(w) for w in bare[1:]]):
                raise _NotPlain
            if _text(bare[1]) == "grep" and not self._git_reads_files(text, word[-1][2]):
                raise _NotPlain
        elif word[-1][2]:  # in quotes: the program gets it as it is
            if program not in _LOOKS or folder or text.startswith("~"):
                raise _NotPlain
        elif option or negated:
            if program not in left_out.GREPS or folder:
                raise _NotPlain  # grep -r x --include=*.json: no file has such a name
        else:
            there = self._there(text)
            # One that fits nothing stays a wildcard: the program may look for it anywhere, or say
            # it on, to be filled in in another folder.
            quiet = program in _SAY_NOTHING and not self.errors
            if not there and not quiet and not (alone and program in _READERS):
                raise _NotPlain
            if any(map(os.path.isdir, there)) and not (alone and program in _ONE_FILE):
                raise _NotPlain  # and all that is below the folder with it
        self.seen[text] += 1

    def _there(self, text: str) -> list:
        try:
            return list(one_look.fits(os.path.join(self.cwd, os.path.expanduser(text))))
        except one_look.TooMany:
            raise _NotPlain from None

    def _git_reads_files(self, text: str, quoted: bool) -> bool:
        """A `git grep k -- <this>` searches files by that name and no folder: git reads all below a
        folder that the shell or its own `*` names, a tracked .env too."""
        there = [] if quoted else self._there(text)
        if there:
            return not any(map(os.path.isdir, there))
        return bool(re.fullmatch(r"(?:[\w./-]*/)?\*\.\w+", text))


def _only_reads(program: str, bare: list) -> bool:
    if program == "git":
        return len(bare) > 1 and _text(bare[1]) in _GIT_READS | set(_GIT_PRINTS_NAMES)
    return program in _READERS


def _text(word: list) -> str:
    return "".join(value for kind, value, _quoted in word if kind == "text")


def _is_text(word: list) -> bool:
    return all(kind == "text" for kind, _value, _quoted in word)


def _is_array(c: Command) -> bool:
    return bool(c.words) and re.fullmatch(r"\w+\+?=", _text(c.words[-1])) is not None


def _unfilled(word: list) -> bool:
    """The shell makes something else of it: `~+/src`, `{src,conf}`."""
    text = "".join(value for kind, value, quoted in word if kind == "text" and not quoted)
    return bool(re.match(r"~(?!/|$)", text)) or bool(re.search(r"[{}]", text.replace("{}", "")))


def _joins_a_path(word: list) -> bool:
    """`conf/$f`, `conf/{}`: what was read in one folder is used in another."""
    for (kind, value, _q), (after, then, _r) in zip(word, word[1:], strict=False):
        if after != "text" and (kind != "text" or value.endswith("/")):
            return True
        if kind != "text" and then.startswith("/"):
            return True  # `$(ls -d c*)/b.json`
    return "/{" in _text(word)


def _without_wrappers(words: list) -> list:
    bare = handed_on.bare_words([Word(_text(w), True, False, []) for w in words])
    left = words[len(words) - len(bare) :] if bare else []
    skipped = words[: len(words) - len(left)]
    if any(_text(w).startswith("-") or "=" in _text(w) or not _is_text(w) for w in skipped):
        raise _NotPlain
    return left


def _git_names_only(texts: list[str]) -> bool:
    """git that prints names, or searches the files that are here, never what it once kept."""
    if not texts:
        return False
    if texts[0] in _GIT_PRINTS_NAMES:
        options = [t for t in texts[1:] if t.startswith("-") and t != "--"]
        return all(re.fullmatch(_GIT_PRINTS_NAMES[texts[0]], t) for t in options)
    if texts[0] != "grep" or "--" not in texts:
        return False
    read = left_out.options("git", texts[1 : texts.index("--")])
    # One word beside its options is what it looks for. Another is a commit.
    return (
        read is not None
        and set(read[0]) <= _GIT_GREP_OPTIONS
        and len(read[1]) + len(read[0].get("e", [])) == 1
    )
