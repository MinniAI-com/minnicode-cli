"""Which folders a search looks in, read from its words as the program reads them.

`grep -r -A 3 KEY` looks in the folder it stands in: the 3 is no pattern and KEY is no folder. The
gate (shell._recursive_reason) asks this module where a grep, an rg, a `git grep` or a `git diff`
looks, and where a command really starts: behind an `if`, a `{`, a `nice -n 5`. What cannot be told
counts as the folder the command is in, since an empty variable is that one, and never as another.

Pure text but for one question to the disk: is this path in the repository.
"""

from __future__ import annotations

import functools
import itertools
import os
import posixpath
import re
from typing import Callable, Optional

from minni_code.tools import left_out
from minni_code.tools.command_parts import UNKNOWN, repo_of
from minni_code.tools.shell_text import parse

_KEYWORDS = left_out._KEYWORDS
_ASSIGNED = re.compile(r"[A-Za-z_]\w*\+?=")
# A program that runs the words after its options, and which of its options take the next word.
WRAPPERS = {
    "arch": "",
    "builtin": "",
    "caffeinate": "tw",
    "command": "",
    "env": "uSCP",
    "exec": "a",
    "gtimeout": "ks",
    "ionice": "cnp",
    "nice": "n",
    "nohup": "",
    "setsid": "",
    "stdbuf": "ioe",
    "time": "fo",
    "timeout": "ks",
    "xargs": "nPILsdEaJRS",
}
_LONG = frozenset(
    "--unset --chdir --signal --kill-after --max-args --max-procs --max-lines --delimiter "
    "--arg-file --adjustment --input --output --error --format".split()
)
_NOT_KNOWN = re.compile(r"\$|`|\{\}|^~[-+]")  # what a shell or xargs puts there is not known
_THE_LAST = re.compile(r"^(?:\$OLDPWD|\$\{OLDPWD\}|~-)(?=/|$)")  # the folder a cd left
_VARIABLE = re.compile(r"\$(?:(\w+)|\{(\w+)\})")
_ONE_NAME = re.compile(r"[^$`]*(?:\$(\w+)|\$\{(\w+)\}|(\{\}))")
_ASKS_FOR_THE_TOP = re.compile(
    r"\$\(git rev-parse --show-toplevel(?: 2>/dev/null)?\)|`git rev-parse --show-toplevel`"
)
_KEEPS_A_FOLDER = re.compile(
    r"(?<![\w$])([A-Za-z_]\w*)=(\"?)(?:(\$PWD\b|\$\{PWD\}|\$\(pwd(?: -P)?\)|`pwd`)|%s)"
    % _ASKS_FOR_THE_TOP.pattern
)
_TOP = "$_TOP_OF_IT"
_FOLDER_MARK = re.compile(r"\$_(?:TOP|PWD)_OF_\w+")
_ELSEWHERE = re.compile(r"\bGIT_(?:DIR|WORK_TREE)\b|--(?:git-dir|work-tree)\b")
_WILD = re.compile(r"[*?\[]")


def unwrapped(words: list[str], name: Callable[[str], str]) -> list[str]:
    """The words from the program on. `name`: a word as the name of a program."""
    while words:
        program = name(words[0])
        if program == "command" and len(words) > 1 and re.match(r"-p*[vV]", words[1]):
            return []  # only asks whether the program is there
        if program in WRAPPERS:
            words = _after_options(words[1:], WRAPPERS[program])
            if program in ("timeout", "gtimeout"):
                words = words[1:]  # how long
        elif words[0] in _KEYWORDS or _ASSIGNED.match(words[0]):
            words = words[1:]
        elif words[0] == "function" and len(words) > 2:
            words = words[2:]  # its name
        elif program == "eval" and len(words) > 1 and " " not in words[1]:
            words = words[1:]  # eval's text in one word is judged as a command of its own
        else:
            break
    return words


def in_a_program(before: list[str], name: Callable[[str], str]) -> bool:
    """`env cd dist`: a program of its own changes its own folder, and not the shell's."""
    return any(name(word) in WRAPPERS and word not in ("command", "builtin") for word in before)


_OPENS = {"do": "do", "{": "{", "then": "if"}
_CLOSES = {"done": "do", "}": "{", "fi": "if", "else": "if", "elif": "if"}


def group(outer: list[tuple[str, str]], before: str, words: list[str], cwd: str) -> str:
    """The folder a command starts in when what a `( )`, a `{ }`, a loop, an if or a function
    does moves nothing after it: its body may never run. `outer`: how each group it stands in was
    opened, with the folder it was in then. `before`: the character between it and the last one."""
    if before == "(":
        outer.append(("(", cwd))
    elif before == ")" and outer and outer[-1][0] == "(":
        cwd = outer.pop()[1]
    for word in words[2:] if words[:1] == ["function"] else words:
        kind = _CLOSES.get(word)
        if kind and any(kind == k for k, _ in outer):
            while outer[-1][0] != kind:
                outer.pop()
            cwd = outer.pop()[1]
            if word in ("else", "elif"):  # the same if goes on, in the folder it began in
                outer.append(("elif" if word == "elif" else kind, cwd))
        elif word in _OPENS:
            goes_on = word == "then" and outer and outer[-1][0] == "elif"
            outer.append((_OPENS[word], outer.pop()[1] if goes_on else cwd))
        elif not kind and word not in _KEYWORDS:
            break
    return cwd


def _after_options(words: list[str], with_value: str) -> list[str]:
    i = 0
    while i < len(words) and words[i][:1] == "-" and words[i] != "-":
        word, i = words[i], i + 1
        if word == "--":
            break
        if word.startswith("--"):
            i += word in _LONG
            continue
        at = next((n for n, c in enumerate(word[1:], 2) if c in with_value), 0)
        i += at == len(word)  # its value is the rest of this word, or the next one
    return words[i:]


def named(program: str, args: list[str]) -> Optional[list[str]]:
    """The words a grep, an rg, a git grep ("git") or a git diff ("diff") takes for the places to
    look in: neither its pattern nor what an option is given. None for another program; empty when
    it names none, or has an option that is not known here."""
    if program not in left_out.GREPS and program not in ("rg", "git", "diff"):
        return None
    read = left_out.options(program, args)
    if read is None:
        return []
    found, places = read
    without = {"e", "f", "regexp", "file", "files"}  # then the first word is a place too
    places = places if without & set(found) else places[1:]
    return [place.replace(os.sep, "/") for place in places]  # Windows, and git there, take both


def filled(place: str, loops: dict[str, list[str]]) -> list[str]:
    """`$d` in the loop `for d in src tests` is src, and tests."""
    m = _VARIABLE.search(place)
    values = loops.get(m.group(1) or m.group(2)) if m else None
    return [place[: m.start()] + v + place[m.end() :] for v in values] if values else [place]


def unknown_from(place: str) -> Optional[str]:
    """The folder above the part of a place that is not known (`src` for `src/$d`, "" when nothing
    is), or None when all of it is."""
    m = _NOT_KNOWN.search(place)
    return place[: m.start()].rpartition("/")[0] if m else None


def stays_below(place: str, filled: str) -> bool:
    """`packages/$p` in a loop: something in packages, and not the folder the command is in."""
    return bool(unknown_from(filled)) and (place != filled or "{}" in place)


def is_unsure(words: list[str], named: list[str], loops: dict, command: str) -> bool:
    """Nobody can tell where this search looks: xargs hands it the places, or one is a variable."""
    return "xargs" in words or any(
        unknown_from(place) == ""
        for word in named
        if not is_one_file(word, command)
        for place in filled(word, loops)
    )


def in_the_last(place: str) -> bool:
    """A place in the folder that a cd left: `$OLDPWD/src`, `~-`."""
    return bool(_THE_LAST.match(place))


def from_the_last(word: str, left: list[str]) -> str:
    """The word with that folder in it: the one before the last of these."""
    return _THE_LAST.sub(lambda _m: left[-2] if len(left) > 1 else left[0], word, count=1)


def with_marks(text: str) -> str:
    """The text with a mark for a folder that depends on where the command is when it asks:
    `$(git rev-parse --show-toplevel)`, and `D=$PWD`, which a later cd does not change."""
    text = _KEEPS_A_FOLDER.sub(
        lambda m: f"{m[1]}={m[2]}$_{'PWD' if m[3] else 'TOP'}_OF_{m[1]}", text
    )
    return _ASKS_FOR_THE_TOP.sub(lambda _m: _TOP, text)


def keep(words: list[str], here: str, kept: dict[str, str]) -> None:
    """Notes what the marks stand for in the words of a command that runs in `here`."""
    for word in words:
        m = _FOLDER_MARK.search(word) if "=" in word else None
        if m and word.startswith(m.group().rpartition("_OF_")[2] + "="):
            kept[m.group()] = here if "_PWD_" in m.group() else _top(here)


def _top(here: str) -> str:
    top = repo_of(here)
    return here if top == UNKNOWN else top


def settled(word: str, here: str, kept: dict[str, str]) -> str:
    """The word with the folders in it that the marks stand for."""
    if "$_" not in word:
        return word
    return _FOLDER_MARK.sub(
        lambda m: kept.get(m.group()) or (_top(here) if "_TOP_" in m.group() else here), word
    )


# A name with one of these is a file's: `ls src/*.py`.
_A_FILE = re.compile(
    r".*\.(?:c|cc|cpp|cs|css|csv|go|h|hpp|html|java|js|json|jsx|kt|md|mjs|php|py|rb|rs|scss|sh|sql|"
    r"svelte|swift|toml|ts|tsx|txt|vue|xml|ya?ml)"
)
_LS_FILES = frozenset(
    "-c -d -m -o -z --cached --deleted --error-unmatch --exclude-standard --modified --others "
    "--".split()
)
_KEEPS_NAMES = frozenset("cat egrep fgrep grep head sort tail uniq".split())


@functools.lru_cache(maxsize=8)
def files_one_by_one(text: str) -> frozenset[str]:
    """The variables that each hold the name of one file and never a folder, as far as the command
    says: `for f in $(git ls-files '*.py')`, `git diff --name-only | while read -r f`, and "{}" for
    an `xargs -I{}`. Not `F=$(git diff --name-only)`: nothing at all when nothing changed. Not seen:
    a submodule's folder among the names git prints."""
    given: dict[str, list] = {}  # each variable: True for names of files, or a variable they are in
    assigned: dict[str, list] = {}  # of these, what a `F=` gives
    before: list = []  # the commands whose output comes through the pipe
    for command in parse(text):
        words = command.words
        for word in words:
            m = _ASSIGNED.match(word[0][1]) if word[0][0] == "text" else None
            if m and "+" not in m.group():
                rest = [(k, t) for k, t, _q in word if (k, t) != ("text", m.group())]
                given.setdefault(m.group()[:-1], []).append(_holds(rest))
                assigned.setdefault(m.group()[:-1], []).append(_holds(rest))
        plain = [_plain(word) for word in words]
        while plain and (plain[0] in _KEYWORDS or _ASSIGNED.match(plain[0] or "")):
            plain, words = plain[1:], words[1:]
        first = plain[0] if plain else None
        if first == "for" and len(words) > 3 and plain[2] == "in" and plain[1]:
            held = [_holds([(k, t) for k, t, _q in word]) for word in words[3:]]
            given.setdefault(plain[1], []).extend(held)
        elif first == "read":
            names = [w for w in plain[1:] if w and w[:1] != "-"]
            for name in names:
                given.setdefault(name, []).append(len(names) == 1 and _prints_files(before))
        elif first == "xargs" and ("-I{}" in plain or "-I" in plain and "{}" in plain):
            given.setdefault("{}", []).append(_prints_files(before))
        before = [*before, command] if command.after == "|" else []

    def sure(name: str, seen: tuple = ()) -> bool:
        held = given.get(name)
        if not held or name in seen or re.search(rf"\$\{{[#!]?{re.escape(name)}[^}}\w]", text):
            return False  # ${f%/*} is its folder
        return all(h is True or (isinstance(h, str) and sure(h, (*seen, name))) for h in held)

    def empty(name: str, seen: tuple = ()) -> bool:
        return name not in seen and any(
            h is True or (isinstance(h, str) and empty(h, (*seen, name)))
            for h in assigned.get(name, [])
        )

    return frozenset(name for name in given if sure(name) and not empty(name))


def _plain(word: list) -> Optional[str]:
    """The text of a word that has nothing to fill in, else None."""
    return "".join(p[1] for p in word) if all(p[0] == "text" for p in word) else None


def _holds(pieces: list) -> object:
    """True for the names a command prints, the name of another variable, or False."""
    if len(pieces) != 1:
        return False
    kind, value = pieces[0]
    if kind == "var":
        return value
    if kind != "run":
        return False
    line: list = []
    for command in parse(value):
        line.append(command)
        if command.after != "|":
            if line[0].words and not _prints_files(line):
                return False
            line = []
    return True


def _prints_files(line: list) -> bool:
    """These commands, one piped into the next, print names of files and nothing else."""
    if not line or not all(c.words and not c.after == "&" for c in line):
        return False
    program, *args = [_plain(w) or "$" for w in line[0].words]
    for command in line[1:]:
        then = [_plain(w) or "$" for w in command.words]
        cuts = then[0].endswith("grep") and any(
            re.match(r"--only|-\w*[ohHnc]", w) for w in then[1:]
        )
        if then[0] not in _KEEPS_NAMES or cuts:
            return False
    if program == "git":
        while args[:1] in (["-C"], ["-c"]):
            args = args[2:]
        verb, args = (args[0], args[1:]) if args else ("", [])
        if verb == "ls-files":
            return all(a in _LS_FILES for a in args if a[:1] == "-")
        if verb == "grep":
            return left_out.names_only("git", args)
        return verb in ("diff", "diff-tree") and "--name-only" in args
    if program in left_out.GREPS or program == "rg":
        return left_out.names_only(program, args)
    if program == "find":
        if any(re.match(r",$|-(?:or?|exec\w*|ok\w*|f?ls|f?printf|fprint0?)$", a) for a in args):
            return False
        tests = list(zip(["", *args], args, args[1:], strict=False))
        sure = [(test, value) for no, test, value in tests if no not in ("!", "-not")]
        named = [value for test, value in sure if test in ("-name", "-iname")]
        return ("-type", "f") in sure or any(map(_A_FILE.fullmatch, named))
    return program == "ls" and bool(args) and all(map(_A_FILE.fullmatch, args))


def is_one_file(place: str, command: str) -> bool:
    """`$f` or `src/$f`, where f is one of files_one_by_one in this command."""
    m = _ONE_NAME.fullmatch(place)
    return bool(m) and (m.group(1) or m.group(2) or m.group(3)) in files_one_by_one(command)


def git_place(place: str, here: str) -> Optional[tuple[str, str]]:
    """(the folder, the pattern below it or "") for a place that git reads in its own way: `:/`
    and the other `:(...)` look from the top of the repository, and a `*` that git gets takes in
    every name below, hidden ones too. None for a plain path. Git cleans the place first, so
    `src/./*`, `src//*` and `x/../src/*` are `src/*`, and `*/../src/*` is too."""
    if place[:1] == ":":
        top = repo_of(here)
        return (here if top == UNKNOWN else top), ""
    if not _WILD.search(place):
        return None
    clean = posixpath.normpath(place.replace("\\", "/") if os.name == "nt" else place)
    m = _WILD.search(clean)
    if not m:  # `*/../src/.env`
        return os.path.join(here, clean), ""
    above, cut, _ = clean[: m.start()].rpartition("/")
    return os.path.join(here, above + cut), clean[len(above + cut) :]


def only_leaves_out(place: str) -> bool:
    return bool(re.match(r":[!^]|:\([^)]*\bexclude\b", place))


def git_outside(
    args: list[str],
    cwd: str,
    command: str,
    words_of: Callable[[str], list[str]],
    loops: dict[str, list[str]],
) -> Optional[tuple[str, str, list[str]]]:
    """("git" or "diff" for left_out.names_only, the folder, the words of a recursive grep) for a
    git command that reads files git does not track: `git grep --no-index` or --untracked,
    `git diff --no-index`, and a `git diff` of two paths that are not both in the repository, which
    is the same. Else None. `words_of` splits an alias given with -c."""
    args = _without_alias(args, words_of)
    folder = "."
    for i, a in enumerate(args):
        if a == "-C" and i + 1 < len(args):
            folder = os.path.join(folder, args[i + 1])
        if a not in ("grep", "diff"):
            continue
        rest = args[i + 1 :]
        outside = any(re.match(r"--no-i|--unt|--no-e", w) for w in rest) or any(
            "fallbacktonoindex" in w.lower() for w in args[:i]
        )
        if a == "diff" and not outside:
            here = os.path.join(cwd, os.path.expanduser(folder))
            outside = _two_paths_outside(rest, here, bool(_ELSEWHERE.search(command)), loops)
        if not outside:
            return None
        if a == "grep":
            return "git", folder, ["-r", *rest]
        return "diff", folder, ["-r", "x", *rest]
    return None


def _without_alias(args: list[str], words_of: Callable[[str], list[str]]) -> list[str]:
    """`git -c alias.g='grep --no-index' g KEY` as the command it runs."""
    for i, a in enumerate(args[:-1]):
        name, given, text = args[i + 1].partition("=")
        if a == "-c" and given and name.lower().startswith("alias.") and text[:1] != "!":
            at = next((n for n in range(i + 2, len(args)) if args[n] == name[6:]), None)
            if at is not None:
                return args[:at] + words_of(text) + args[at + 1 :]
    return args


def _two_paths_outside(rest: list[str], here: str, elsewhere: bool, loops: dict) -> bool:
    """`git diff ../other src`. Two commits are what a `git diff $A $B` mostly gets, so a word that
    is not known is no path, and is one only beside a path that no repository here holds."""
    read = left_out.options("diff", rest)
    paths = read[1] if read else []
    if len(paths) != 2:
        return False
    pairs = itertools.product(*(filled(place, loops) for place in paths))
    return any(_outside(pair, here, elsewhere) for pair in itertools.islice(pairs, 100))


def _outside(places: tuple, here: str, elsewhere: bool) -> bool:
    top = repo_of(os.path.realpath(here))
    known = [place for place in places if not _NOT_KNOWN.search(place)]
    outside = len(known) == len(places) and (elsewhere or top == UNKNOWN)
    top = os.path.realpath(here) if top == UNKNOWN else top
    for place in known:
        if place == "/dev/null":  # git's own word for no file, on Windows too
            outside = True
            continue
        if os.name == "nt" and place.lower() == "nul":
            continue
        path = os.path.join(here, os.path.expanduser(place))
        if not os.path.lexists(path):
            return False  # a branch or a commit
        # git goes by the name, not by where a link leads.
        path = os.path.join(os.path.realpath(os.path.dirname(path)), os.path.basename(path))
        outside |= not (os.path.normpath(path) + os.sep).startswith(top.rstrip(os.sep) + os.sep)
    return outside
