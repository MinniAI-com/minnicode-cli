"""Which files one part of a command hands to another, and whether a .env would be printed.

`grep -r KEY .` is refused in a project with a .env (shell._recursive_reason). `find . -type f -exec
cat {} +`, `find . | xargs cat` and `for f in $(find .); do cat "$f"; done` get to the same file by
another way, so they are held to the same rule here:

- a part that writes out file names (find, ls -a, git ls-files, grep -rl, rg -l, du -a, tree -a)
  is asked for each .env below the folder: would you name this one? What it surely leaves out
  (`! -name '.env*'`) or surely does not pick (`-name '*.py'`) is not handed on. What cannot be
  told is;
- a wildcard in the command (`-name '*.json'`) asks the same for each secrets file it fits, and one
  that a program gets in quotes (`git diff -- '*.json'`) hands it those files;
- the names go on through pipes, $(...), <(...), variables, loops and xargs;
- a text that a shell is given is read as the command it is: `sh -c`, eval, trap, `bash <<< '...'`,
  `echo '...' | sh`, and what it names goes on from there;
- a program that only counts, lists, moves or checks files (`wc -l`, `ls`, `grep -l`) may have
  them. Any other may print them, and the command is refused.

A courtesy for ordinary commands, as the rule it follows, not a wall and not a shell: a script that
opens files by itself, a list of names read from a file and a copy made first are not seen.
"""

from __future__ import annotations

import fnmatch
import itertools
import os
import re
import subprocess
from dataclasses import dataclass, replace
from typing import Iterator, Optional

from minni_code.tools import left_out, one_look
from minni_code.tools.find_tests import (
    FIND_LEADS,
    FindTest,
    NotRead,
    Word,
    agreed,
    either,
    glob_matches,
    plain_regex,
)
from minni_code.tools.fs import ToolError, asks_for_a_secret, is_secret_path, only_a_secret
from minni_code.tools.one_look import TooMany
from minni_code.tools.shell_text import BETWEEN, CLOSES, OPENS, SHOWN_AGAIN, Command, parse

_SKIPPED_FOLDERS = (".git", "node_modules", ".venv", "venv")
_MAX_FOLDERS = 2000
_EVERY_FOLDER = 20_000
_MAX_FILES = 200  # .env files looked at below one folder
_DEEP = 8  # a command in a command in a command
_MAX_PLACES = 1000  # that one wildcard names
_MAX_SCRIPT = 100_000  # characters of a text that a shell is given
_GIT_SECONDS = 5


class TooLong(Exception):
    """A text that a shell is given grows with each step: `X1="$X0$X0"; X2="$X1$X1"; ...`."""


# `secrets.*` is a secrets file, but in a project's code it is a module: grep --include='*.py' runs
# beside a secrets.py. A command that names it or fills it in (`cat *.py`) is refused all the same.
_CODE = re.compile(
    r"secrets\.(?:pyi?|pyc|[cm]?[jt]sx?|go|rs|rb|java|kt|cs|php|swift|c|h|cc|cpp|hpp|ex|exs|scala|vue|"
    r"html?|css|md|rst)"
)
TOKENS = re.compile(r"[\s\"'=(),;|&<>]+")


def wildcards_in(text: str) -> list[tuple[str, str]]:
    """(the folder it starts from, the name) of each wildcard a command names: `src/**/*.json` is
    ("src", "*.json"). Not a bare `*`, which asks for no kind of file."""
    found = []
    for token in TOKENS.split(text):
        *folders, name = token.replace("\\", "/").split("/")
        if re.search(r"[*?\[]", name) and name not in ("*", "*.*", "**"):
            fixed = itertools.takewhile(lambda f: not re.search(r"[*?\[]", f), folders)
            found.append(("/".join(fixed) or ("/" if token[:1] == "/" else ""), name.lower()))
    return found


def own_wildcards(command: str, judged: frozenset[str]) -> set[str]:
    """Those of the `judged` wildcards that only a find, a grep, an rg or git ls-files gets: the
    shell fills none of them in, and what they fit is judged here, not there."""
    own, others = set(), set()

    def go(text: str, nesting: int) -> None:
        for c in parse(text):
            words = [
                Word("".join(p[1] for p in w if p[0] == "text"), True, False, []) for w in c.words
            ]
            bare = bare_words(words)
            program = _program(bare[0]) if bare else ""
            if program == "git":
                program = next((w.text for w in bare[1:] if w.text in ("ls-files", "grep")), "")
            for word, parts in zip(words, c.words, strict=True):
                filled = any(
                    p[0] == "text" and not p[2] and re.search(r"[*?\[]", p[1]) for p in parts
                )
                mine = program in _SEARCHES and (not filled or word.text.startswith("-"))
                (own if mine else others).update((word.text, word.text.partition("=")[2]))
                for inside in [p[1] for p in parts if p[0] == "run"] + (
                    [word.text] if program in SHELLS and " " in word.text else []
                ):
                    if nesting < _DEEP:
                        go(inside, nesting + 1)
            for feed in c.feeds:
                if isinstance(feed, str) and nesting < _DEEP:
                    go(feed, nesting + 1)

    if judged:
        go(command, 0)
    return {word for word in own - others if word in judged and "/" not in word}


def is_a_link(path: str) -> bool:
    """The file has another name somewhere, so this one says nothing about what is in it: a link, or
    a hard link outside a dependency's folder (some installers make those for every file)."""
    if os.path.islink(path):
        return True
    try:
        return os.stat(path).st_nlink > 1 and os.path.isfile(path) and not _is_installed(path)
    except OSError:
        return True


def is_a_secrets_file(path: str) -> bool:
    return is_secret_path(os.path.basename(path)) or is_secret_path(os.path.realpath(path))


def _is_installed(path: str) -> bool:
    return bool({*path.split(os.sep)} & {*_SKIPPED_FOLDERS})


def _below(folder: str, every: bool) -> Iterator[tuple]:
    """`every` is False for a command without a wildcard of its own to judge (`grep -r key .`):
    there the end of the time stays an end, like _MAX_FOLDERS. It is a courtesy for ordinary
    projects, and a no would refuse every recursive search in a big one."""
    try:
        yield from one_look.walk(folder)
    except TooMany:
        if every:
            raise


def secret_files(folder: str, wildcards=(), every=False, follows=True) -> Iterator[str]:
    """Every .env below `folder`, every file whose name is only ever a secret's (fs.only_a_secret)
    outside a dependency's folder, and every other secrets file whose name one of the wildcards
    fits, as a path from it. Looks at a bounded number of folders. `every`: the wildcards run
    because of what is found here, so no folder but .git is passed over, a link that one fits counts
    as well, and TooMany says that some were not looked at. `follows`: what reads the files opens a
    link too, as a recursive grep does not."""
    skipped = _SKIPPED_FOLDERS[:1] if every else _SKIPPED_FOLDERS
    for looked, (here, dirs, files) in enumerate(_below(folder, every), 1):
        dirs[:] = [d for d in dirs if d not in skipped]
        ours = not every or not {*here[len(folder) :].split(os.sep)} & {*_SKIPPED_FOLDERS}
        for name in files:
            low = name.lower()
            fits = any(fnmatch.fnmatchcase(low, w) for w in wildcards)
            path = os.path.join(here, name)
            if every and fits and is_a_link(path) and (follows or not os.path.islink(path)):
                yield os.path.relpath(path, folder).replace(os.sep, "/")
            elif (fits or low.startswith(".env") or (ours and only_a_secret(name))) and (
                (is_secret_path(name) and not _CODE.fullmatch(low))
                or (fits and os.path.islink(path) and is_secret_path(os.path.realpath(path)))
            ):
                yield os.path.relpath(path, folder).replace(os.sep, "/")
        if every and looked >= _EVERY_FOLDER:
            raise TooMany
        if not every and looked >= _MAX_FOLDERS:
            return


# -- a file that is handed on ----------------------------------------------------------------------


@dataclass(frozen=True)
class _File:
    env: str  # the .env or other secrets file, from the folder that was searched
    finder: str  # the program that names it, or the wildcard that takes it in
    paths: tuple = ()  # how it may be written on the line that names it; () is not known
    folder: bool = False  # what is handed on is a folder above it
    contents: bool = False  # an archive that holds it, not its name
    script: str = ""  # no file: a text that an echo or a here-document gives, for a shell to run

    @property
    def name(self) -> str:
        return _last(self.env)


@dataclass(frozen=True)
class Printed:
    program: str
    env: str
    finder: str


# -- what each program does with the files it is handed --------------------------------------------

_WRAPPERS = frozenset(
    "env command time nice nohup exec builtin sudo timeout gtimeout stdbuf caffeinate "
    "busybox".split()
)
SHELLS = frozenset("sh bash zsh dash ksh".split())
_CD = frozenset({"cd", "chdir", "pushd"})
_READS_NAMES = frozenset({"read", "mapfile", "readarray"})
_SETS = frozenset("export local declare typeset readonly".split())
_ASSIGNED = re.compile(r"([A-Za-z_]\w*)\+?=")
# Handed a file, these print nothing of what is in it.
_NO_TEXT = frozenset(
    (
        "[ [[ : alias b2sum basename break cd chflags chgrp chmod chown cksum continue cp dirname "
        "ditto du echo exit export false file find gcp gfind gmv grm gstat gwc install ln local ls "
        "md5 md5sum mkdir mv popd printf pushd pwd readlink realpath return rm rmdir rsync scp set "
        "sha1sum sha256sum sha512sum shasum shift stat sum tar test touch trash tree true unlink "
        "unset wc xattr zip"
    ).split()
)
_GIT_NO_TEXT = frozenset(
    "add check-attr check-ignore checkout hash-object ls-files mv reset restore rm stage status "
    "update-index".split()
)
_SEARCHES = left_out.GREPS | {"find", "gfind", "rg", "ls-files"}
_RUNS_TEXT = frozenset("eval trap watch source .".split())
_ITS_INPUT = ("-", "/dev/stdin", "/dev/fd/0", "/proc/self/fd/0", "<()")  # shell_text's `<(...)`
_FILTERS = frozenset("sed gsed awk gawk grep egrep fgrep perl".split())
_EDITORS = {"sed": r"-[nErsuz]*i|--in-place", "perl": r"-[pnlaw0]*i", "ruby": r"-[pnlaw]*i"}
_SAME_LINES = frozenset("sort gsort head tail uniq tac tee cat shuf tr".split())
_TAR = frozenset({"tar", "bsdtar", "gtar"})
_PACKS = frozenset("gzip gunzip zcat gzcat bzip2 bunzip2 xz unxz zstd unzstd lz4 pv dd".split())
# They can keep what they are handed, a name or a text, in a file or for a later command.
STORES = (
    _NO_TEXT
    | _PACKS
    | _TAR
    | frozenset("tee split csplit sponge eval source . trap exec parallel gxargs env".split())
)
_SHOWS = frozenset(
    "cat strings grep egrep fgrep head tail less more od xxd hexdump sed awk base64 tee tr cut "
    "sort".split()
)


def _program(word: Word) -> str:
    name = word.text.replace("\\", "/") if os.name == "nt" else word.text
    name = name.rsplit("/", 1)[-1]
    return name[:-4] if name.lower().endswith(".exe") else name


def bare_words(words: list[Word]) -> list[Word]:
    """The words from the program on: `nice -n 5 cat` runs cat."""
    while words and _program(words[0]) in _WRAPPERS:
        words = words[1:]
        while words and re.match(r"-|\d|[A-Za-z_]\w*=", words[0].text):
            words = words[1:]
    return words


def _after_options(words: list[Word], with_value: str, long_with_value=()) -> tuple[dict, list]:
    """(options, the words after them) of a program that stops at the first other word."""
    options: dict[str, str] = {}
    i = 0
    while i < len(words):
        text = words[i].text
        if text == "--":
            return options, words[i + 1 :]
        if len(text) < 2 or text[0] != "-":
            break
        i += 1
        if text.startswith("--"):
            name, given, value = text[2:].partition("=")
            if not given and name in long_with_value and i < len(words):
                value = words[i].text
                i += 1
            options[name] = value
            continue
        for n, letter in enumerate(text[1:], 2):
            options[letter] = ""
            if letter in with_value:
                options[letter] = text[n:]
                if len(text) == n and i < len(words):
                    options[letter] = words[i].text
                    i += 1
                break
    return options, words[i:]


_HERE = "\ue000"  # in a word's text: what the shell puts here is not known


class _Reader:
    """Goes through a command and keeps, for every pipe and variable, the .env files it carries.
    In `held`, "f" is the variable f, and "={}" is the text {} that xargs or find puts a name in."""

    def __init__(self, root: str, in_order: bool, wildcards: list[str], every: bool):
        self.every = every
        self.in_order = in_order  # an option after the first file is still an option
        self.wildcards = wildcards  # every one the command names
        self.found: Optional[Printed] = None
        self.values: dict[str, str] = {}  # what the command sets itself
        self.depth = 0
        self.below: dict[str, list[str]] = {}
        self.links: set[str] = set()  # files that only count because they are links

    # -- names ---------------------------------------------------------------------------------

    def _env_files(self, folder: str) -> list[str]:
        folder = os.path.realpath(folder)
        if folder not in self.below:
            found = secret_files(folder, self.wildcards, self.every)
            self.below[folder] = list(itertools.islice(found, _MAX_FILES))
            self.links |= {
                f for f in self.below[folder] if not is_a_secrets_file(os.path.join(folder, f))
            }
            if self.every and next(found, None):
                raise TooMany
        return self.below[folder]

    def _named(self, finder: str, places: list[Word], cwd: str, keep=None) -> list[_File]:
        """Every .env below the places, as `finder` writes them."""
        files = []
        for place, folder in self._places(places, cwd):
            for env in self._env_files(folder):
                if keep is None or keep(env, place):
                    files.append(_File(env, finder, _written(place, env)))
        return files

    def _places(self, words: list[Word], cwd: str) -> list[tuple[Optional[str], str]]:
        """(as written, the folder) for each word that is one; the folder the command is in when
        none is given, or when one cannot be read."""
        found: list[tuple[Optional[str], str]] = []
        for word in words:
            texts = [word.text]
            if not word.sure:
                found.append((None, cwd))
                continue
            if word.wild:
                fits = one_look.fits(os.path.join(cwd, word.text))
                if not self.every:
                    fits = filter(os.path.isdir, fits)  # the files are not places
                texts = [
                    os.path.relpath(p, cwd) if not os.path.isabs(word.text) else p
                    for p in itertools.islice(fits, _MAX_PLACES)
                ]
                if next(fits, None):
                    raise TooMany
            found += [(t, os.path.join(cwd, t)) for t in texts]
        if not words:
            found = [(".", cwd)]
        return [(place, folder) for place, folder in found if os.path.isdir(folder)]

    def _tar_places(self, tar: "_Tar", cwd: str) -> tuple[list[Word], str]:
        """What a tar packs and the folder it does so in. The shell fills a wildcard in where the
        command is, and tar looks the names up below its -C."""
        if tar.folder.wild or not tar.folder.sure:
            return [Word("", False, False, [])], cwd
        folder = os.path.join(cwd, tar.folder.text)
        if folder == os.path.join(cwd, ""):
            return tar.places, cwd
        filled = []
        for word in tar.places:
            if word.wild and word.sure:
                fits = one_look.fits(os.path.join(cwd, word.text))
                paths = [os.path.relpath(p, cwd) for p in itertools.islice(fits, _MAX_PLACES)]
                if next(fits, None):
                    raise TooMany
                filled += [Word(path, True, False, []) for path in paths]
        return tar.places + filled, folder

    def _listed(self, program: str, args: list[Word], cwd: str) -> list[_File]:
        """The .env files a program names, or packs into an archive, on its output."""
        texts = [a.text for a in args]
        plain = [a for a in args if not a.text.startswith("-")]
        if program in left_out.GREPS or program == "rg":
            read = left_out.options(program, texts)
            whole = read and {"files", "e", "f", "regexp", "file"} & set(read[0])
            if not read or not ("files" in read[0] or left_out.names_only(program, texts)):
                return []
            places = [a for a in plain if a.text in read[1]][0 if whole else 1 :]
            if program == "rg":
                return self._named("rg", places, cwd, lambda e, _: left_out.rg_prints(e, texts))
            if not left_out.recursive(texts):
                return []
            known = texts if self.in_order else []
            return self._named(
                "grep", places, cwd, lambda e, place: left_out.grep_prints(e, known, place)
            )
        if program in ("ls", "gls"):
            flags = {c for t in texts if re.match(r"-\w", t) for c in t[1:]}
            shown = bool(flags & set("aAf") or {"--all", "--almost-all"} & set(texts))
            files = self._named(program, plain, cwd)
            tops = [replace(f, paths=(f.env.split("/")[0],), folder="/" in f.env) for f in files]
            return [f for f in tops if shown or f.paths[0][0] != "."]
        if program in ("du", "tree"):
            shown = any(re.match(r"-\w*a|--all$", t) for t in texts)
            if program == "du" and not shown:
                return []
            return self._named(
                program, plain, cwd, lambda e, _: shown or not re.search(r"(^|/)\.", e)
            )
        if program in _TAR:
            tar = _Tar(args)
            if not (tar.packs and tar.to_screen):
                return []
            files = self._named(
                "tar",
                *self._tar_places(tar, cwd),
                lambda e, _: not any(glob_matches(x, _last(e)) for x in tar.skips),
            )
            return [replace(f, contents=True) for f in files]
        return self._git_names(args, cwd) if program == "git" else []

    def _taken_in(self, program: str, args: list[Word], cwd: str) -> list[_File]:
        """The secrets files that a wildcard fits which the program gets as it is written: python's
        rglob, `git diff -- '*.json'`. What the shell fills in is judged on the files it gives
        (shell._wildcard_files_reason), and a search on what it searches."""
        if program in SHELLS | _SEARCHES:
            return []
        files = []
        for word in args:
            somewhere = word.wild and _HERE in word.text  # `$d/*.json`: any folder below this one
            if word.wild and not somewhere and word.text[:1] != "-":
                if program in _SHOWS or next(one_look.fits(os.path.join(cwd, word.text)), None):
                    continue
            for folder, name in wildcards_in(word.text):
                below = cwd if somewhere else os.path.join(cwd, os.path.expanduser(folder))
                for env in self._env_files(below):
                    if any(fnmatch.fnmatchcase(p, name) for p in env.lower().split("/")):
                        shown = os.path.relpath(os.path.join(below, env), cwd)
                        files.append(_File(shown, name))
        return files

    def _git_names(self, args: list[Word], cwd: str) -> list[_File]:
        """What a git command names, asked of git itself: it knows which files are ignored."""
        options, rest = _after_options(args, "Cc", ("git-dir", "work-tree", "namespace"))
        cwd = os.path.join(cwd, options.get("C", ""))
        texts = [a.text for a in rest[1:]]
        sub = rest[0].text if rest else ""
        asked, specs = ["--cached"], []
        if sub == "ls-files":
            told = re.compile(
                r"-[comdiz]+|--(cached|others|modified|deleted|ignored|exclude-standard|"
                r"exclude=.*)"
            )
            asked = [t for t in texts if told.fullmatch(t)]
            if all(a.sure and not a.wild for a in rest):
                specs = [t for t in texts if not t.startswith("-")]
        elif sub == "status":
            asked = ["--cached", "--others", "--exclude-standard"]
        elif sub == "grep":
            outside = {"--no-index", "--untracked"} & set(texts)
            if not left_out.names_only("git", texts):
                return []
            asked += ["--others"] * bool(outside)
        elif sub not in ("diff", "show", "log") or "--name-only" not in texts:
            return []
        below = self._env_files(cwd)
        if not below:
            return []
        from minni_code.tools import git

        try:
            done = git.run_bytes(cwd, ["ls-files", "-z", *asked, "--", *specs], _GIT_SECONDS)
            named = {os.fsdecode(p) for p in done.stdout.split(b"\0")}
            if done.returncode:
                named = set(below)
        except (OSError, ToolError, subprocess.SubprocessError):
            named = set(below)
        return [_File(env, "git", _written(".", env)) for env in below if env in named]

    # -- the words of a command --------------------------------------------------------------------

    def _word(self, parts: list, cwd: str, held: dict) -> Word:
        word = Word("", True, False, [])
        for kind, value, quoted in parts:
            if kind == "text":
                if not word.text and not quoted and value.startswith("~"):
                    value = os.path.expanduser(value)
                word.text += value
                word.wild |= not quoted and bool(re.search(r"[*?\[]", value))
                word.sure &= quoted or not re.search(r"\{[^{}]*,", value)  # {a,b} is two words
                for mark, files in held.items():
                    if mark[:1] == "=" and mark[1:] in value:
                        word.files += files
            elif kind == "run":
                files = self._walk(value, cwd, dict(held), [])
                word.files += [f for f in files if not f.contents]
                word.text += _HERE
                word.sure = False
            else:
                word.files += held.get(value, [])
                known = self.values.get(value, cwd if value == "PWD" else os.environ.get(value))
                if value in held or known is None:
                    word.text += _HERE
                    word.sure = False
                else:
                    word.text += known
        return word

    def _walk(self, text: str, cwd: str, held: dict, given: list) -> list[_File]:
        """The files a command text names on its output; `given` are the ones on its input."""
        if self.every and self.depth >= _DEEP:
            raise TooMany
        if self.found or self.depth >= _DEEP:
            return []
        self.depth += 1
        out: list[_File] = []
        last: list[_File] = []
        groups: list[tuple] = []
        before = array = ""
        for command in parse(text):
            incoming = list(last if before == "|" else given)
            for feed in command.feeds:
                if isinstance(feed, str):
                    incoming += self._walk(feed, cwd, dict(held), [])
                else:
                    word = self._word(feed, cwd, held)
                    incoming += word.files + [_said(text) for text in _texts(word)]
            incoming += [_said(text) for text in command.here]
            words = [self._word(w, cwd, held) for w in command.words]
            names = last if before == ")" else []
            while words and words[0].text in OPENS | CLOSES | BETWEEN:
                key = words[0].text
                if key in OPENS:
                    groups.append((None, out, given))
                    out, given = [], incoming
                elif key in CLOSES and groups:
                    names = names + out
                    _cwd, out, given = groups.pop()
                if key in ("for", "select") and len(words) > 1:
                    listed = words[3:] if len(words) > 2 else []
                    said = [_said(w.text) for w in listed if w.sure and " " in w.text]
                    listed_files = [*_files(listed), *dict.fromkeys(said)]
                    held[words[1].text] = listed_files if listed else held.get("@", [])
                    words = []
                words = words[1:]
            listed_in, array = array, ""
            while words and _ASSIGNED.match(words[0].text):
                array = self._set(words[0], held)
                words = words[1:]
            words = bare_words(words)
            if command.after != "(":
                array = ""  # only NAME=( starts a list
            if command.after == "(":
                groups.append((cwd, out, given))
                out, given = [], incoming
            elif words or command.opened:
                if listed_in:
                    held[listed_in] = _files(words)
                else:
                    names = names + self._command(command, words, incoming, cwd, held)
            if words and _program(words[0]) in _CD and command.after not in ("|", "&"):
                cwd = _moved(cwd, words[1:])
            if command.to_file:
                names = [f for f in names if not f.contents]
            before = command.after
            if before == "(":
                continue
            if before == "|":
                last = names
                continue
            out = out + names
            if before == ")" and groups:
                last = out
                was, out, given = groups.pop()
                cwd = was or cwd
        for _cwd, earlier, _given in groups:
            out = earlier + out
        self.depth -= 1
        return list(dict.fromkeys(out))

    def _set(self, word: Word, held: dict) -> str:
        """NAME=value: keeps the files or the text it stands for from here on."""
        m = _ASSIGNED.match(word.text)
        held.pop(m.group(1), None)
        self.values.pop(m.group(1), None)
        if word.files:
            held[m.group(1)] = word.files
        elif word.sure and word.text != m.group() and len(word.text) < _MAX_SCRIPT:
            self.values[m.group(1)] = word.text[m.end() :]
        return m.group(1)

    # -- one command -------------------------------------------------------------------------------

    def _command(self, command: Command, words: list[Word], incoming, cwd, held) -> list[_File]:
        streams = [f for f in incoming if f.contents]
        scripts = [f for f in incoming if f.script]
        incoming = [f for f in incoming if not (f.contents or f.script)]
        opened = _names([self._word(w, cwd, held) for w in command.opened])
        if opened:
            self._opens(words or [Word("read", True, False, [])], opened, cwd, held)
        if not words:
            return []
        program, args = _program(words[0]), words[1:]
        if streams:
            shows = program in _SHOWS and not command.to_file
            if shows or (program in _TAR and _Tar(args).unpacks_to_screen):
                self._say(program, streams)
            streams = streams if program in _PACKS else []
        if program in _READS_NAMES:
            options, rest = _after_options(args, "adnptuNi" if program == "read" else "dnOsuCc")
            names = [n for n in (options.get("a"), *(w.text for w in rest)) if n]
            held.update(dict.fromkeys(names or ["REPLY"], incoming + scripts))
            return []
        if program == "set":
            held.update(dict.fromkeys("123456789@*", _files(args)))
            return []
        if program in _SETS:
            for word in args:
                if _ASSIGNED.match(word.text):
                    self._set(word, held)
            return []
        if program in SHELLS | _RUNS_TEXT:
            ran = self._runs_text(program, args, incoming, scripts, cwd, held)
        elif program in _SAME_LINES | _FILTERS:
            ran = scripts  # `cat <<EOF | sh`
        else:
            ran = _spoken(program, args)
        if program in ("find", "gfind"):
            return self._find(program, args, cwd, held)
        if program in ("xargs", "gxargs", "parallel"):
            self._xargs(program, args, incoming, cwd, held)
            options, inner = _after_options(args, "nPILsdEaJRS", _XARGS_LONG)
            mark = options.get("I") or options.get("J") or options.get("replace")
            for text in [f.script for f in scripts if mark]:  # `echo '...' | xargs -I{} sh -c {}`
                filled = [replace(w, text=w.text.replace(mark, text)) for w in inner]
                incoming = incoming + self._command(Command(), bare_words(filled), [], cwd, held)
            return incoming
        if program in SHELLS and incoming and all(a.text.startswith("-") for a in args):
            self._say(program, incoming)  # `... | sed 's/^/cat /' | sh`: the names are its commands
        handed = _names(args)
        taken = self._taken_in(program, args, cwd)
        if handed or taken:
            self._opens(words, handed + taken, cwd, held)
        kept = _lines_left(program, [a.text for a in args], incoming)
        return streams + self._listed(program, args, cwd) + handed + kept + ran

    def _runs_text(self, program, args: list[Word], incoming, scripts, cwd, held) -> list[_File]:
        """What the commands in a text that a shell runs name on their output. `incoming`: the
        names on its input, which those commands get. `scripts`: the texts on its input."""
        if program in _RUNS_TEXT and program not in ("source", "."):
            if program != "eval":
                args = _after_options(args, "n")[1][: 1 if program == "trap" else None]
            texts = _joined(args)
            given = held if program == "eval" else dict(held)  # eval sets this shell's variables
        else:
            at = next((i for i, a in enumerate(args) if re.fullmatch(r"-\w*c", a.text)), None)
            named = dict.fromkeys((*"0123456789@*", "={}", "=" + _HERE), _names(args))
            given = {**held, **named} if named["0"] else dict(held)
            if at is not None and program in SHELLS:
                texts = [t for a in args[at + 1 : at + 2] for t in _texts(a)]
            else:
                options, plain = _after_options(args, "oO")
                texts = [f.script for a in args for f in a.files if f.script]  # bash <(echo ...)
                if "s" in options or not plain or plain[0].text in _ITS_INPUT:
                    texts += [f.script for f in scripts]
                incoming = []
        out: list[_File] = []
        for text in texts:
            out += self._walk(text, cwd, given, incoming)
        return out

    def _find(self, program: str, args: list[Word], cwd: str, held: dict) -> list[_File]:
        start, extended = 0, False
        while start < len(args) and FIND_LEADS.fullmatch(args[start].text):
            extended |= "E" in args[start].text
            start += 1
        first = start
        while start < len(args) and not re.match(r"-|[!(),]$", args[start].text):
            start += 1
        places, tests = args[first:start], args[start:]
        runs: dict[tuple[int, int], list[_File]] = {}
        names: list[_File] = []
        for place, folder in self._places(places, cwd):
            pruned: dict[str, bool] = {}
            for env in self._env_files(folder):
                steps = env.split("/")
                for depth in range(len(steps) + 1):
                    path = "/".join(steps[:depth])
                    is_folder = depth < len(steps)
                    if path in pruned:
                        if pruned[path]:
                            break
                        continue
                    file = _File(env, program, _written(place, path), is_folder)
                    link = not is_folder and os.path.islink(os.path.join(folder, env))
                    kind = "d" if is_folder else "l" if link else "f"
                    try:
                        if place is None:
                            raise NotRead
                        test = FindTest(tests, file.paths, depth, kind, extended)
                    except NotRead:
                        names.append(file)
                        for run in _every_run(tests):
                            runs.setdefault(run, []).append(file)
                        continue
                    if is_folder:
                        pruned[path] = test.pruned
                    if test.names:
                        names.append(file)
                    for run in test.runs:
                        runs.setdefault(run, []).append(file)
                    if test.pruned:
                        break
        for (at, end), files in runs.items():
            if any("{}" in w.text for w in tests[at:end]):
                self._opens(tests[at:end], files, cwd, held)
                names += files  # `-exec grep -l x {} +` writes their names out
        return names

    def _xargs(self, program: str, args: list[Word], files, cwd: str, held: dict) -> None:
        if program == "parallel":
            if files:
                self._say(program, files)
            return
        options, words = _after_options(args, "nPILsdEaJRS", _XARGS_LONG)
        mark = options.get("I") or options.get("J") or options.get("replace")
        if options.get("I") and not any(mark in w.text for w in words):
            return
        if words and files:
            self._opens(words, files, cwd, {**held, f"={mark or '{}'}": files})

    def _opens(self, words: list[Word], files: list[_File], cwd: str, held: dict) -> None:
        """A program is handed these files: does it print one?"""
        words = bare_words(words)
        if not words:
            return
        program, args = _program(words[0]), words[1:]
        texts = [a.text for a in args]
        if program in ("xargs", "gxargs"):
            return self._xargs(program, args, files, cwd, held)
        if program in SHELLS:
            at = next((i for i, t in enumerate(texts) if re.fullmatch(r"-\w*c", t)), None)
            if at is not None:
                given = dict.fromkeys((*"0123456789@*", "={}", "=" + _HERE), files)
                self._walk(" ".join(texts[at + 1 : at + 2]), cwd, {**held, **given}, [])
                return
        inside = [f for f in files if f.folder]
        files = [f for f in files if not f.folder]
        if program in left_out.GREPS or program == "rg":
            if self.in_order and left_out.names_only(program, texts):
                return
            if program == "rg":
                files += inside if left_out.shows_hidden(texts) else []
            else:
                files += inside if left_out.recursive(texts) else []
                known = texts if self.in_order else []
                files = [f for f in files if left_out.grep_prints(f.env, known)]
        elif program in _EDITORS and any(re.match(_EDITORS[program], t) for t in texts):
            return
        elif program == "git":
            _options, rest = _after_options(args, "Cc")
            if rest and rest[0].text in _GIT_NO_TEXT:
                return
        elif program in _NO_TEXT and not any("/dev/" in t for t in texts):
            if program not in ("find", "gfind") or not left_out._FIND_RUNS & set(texts):
                return
        if files:
            self._say(program, files)

    def _say(self, program: str, files: list[_File]) -> None:
        told = next((f for f in files if f.env not in self.links), None)
        if self.found is None and told is None:
            raise TooMany
        self.found = self.found or Printed(program, told.env, told.finder)


_XARGS_LONG = frozenset(
    "max-args max-procs max-lines max-chars delimiter arg-file eof replace".split()
)


def _said(text: str) -> _File:
    return _File("", "", script=text)


def _texts(word: Word) -> list[str]:
    """What a word stands for, with the text of an `$(echo ...)` in its place."""
    scripts = [f.script for f in word.files if f.script]
    holes = word.text.count(_HERE)
    if len(scripts) > _MAX_FILES or any(len(text) * holes > _MAX_SCRIPT for text in scripts):
        raise TooLong
    return [word.text.replace(_HERE, text) for text in scripts] or [word.text]


def _joined(words: list[Word]) -> list[str]:
    """The words as one text, as eval and echo put them together."""
    texts = [_texts(w) for w in words]
    longest = max(map(len, texts), default=0)
    return [" ".join(t[min(n, len(t) - 1)] for t in texts) for n in range(longest)]


def _spoken(program: str, args: list[Word]) -> list[_File]:
    """The text an echo or a printf prints, which the shell behind its pipe runs."""
    if program == "echo":
        while args and re.fullmatch(r"-[neE]+", args[0].text):
            args = args[1:]
        texts = _joined(args)
    elif program == "printf" and args:
        shape, given = args[0].text, [t for a in args[1:] for t in _texts(a)]
        texts = [""]
        for _ in range(max(1, min(len(given), _MAX_FILES))):
            texts[0] += re.sub(r"%[-\d.]*[sbq]", lambda _m: given.pop(0) if given else "", shape)
            if not given:
                break
    else:
        return []
    return [_said(text.replace("\\n", "\n")) for text in texts if text]


def _names(words: list[Word]) -> list[_File]:
    return [f for f in _files(words) if not f.script]


def _last(path: str) -> str:
    return path.rsplit("/", 1)[-1]


def _files(words: list[Word]) -> list[_File]:
    return [f for w in words for f in w.files]


def _written(place: Optional[str], path: str) -> tuple:
    """The ways a program may write a path below a place, or () when they are not known."""
    if place is None:
        return ()
    if not path:
        return (place,)
    ways = {f"{place}/{path}", f"{place.rstrip('/')}/{path}"}
    return tuple(sorted(ways))


def _every_run(words: list[Word]) -> Iterator[tuple[int, int]]:
    for i, word in enumerate(words):
        if word.text in left_out._FIND_RUNS:
            end = next((n for n in range(i + 1, len(words)) if words[n].text == ";"), len(words))
            yield i + 1, end


def _moved(cwd: str, args: list[Word]) -> str:
    target = next((a for a in args if not a.text.startswith("-")), None)
    if args and (target is None or not target.sure):
        return cwd
    path = os.path.join(cwd, target.text if target else os.path.expanduser("~"))
    return os.path.realpath(path) if os.path.isdir(path) else cwd


def _lines_left(program: str, texts: list[str], files: list[_File]) -> list[_File]:
    """The names that are still there after a program that read them as lines."""
    if not files or program == "wc":
        return []
    if program in left_out.GREPS:
        return [f for f in files if not f.paths or any(_grep_keeps(texts, p) for p in f.paths)]
    bare = program == "sed" and len(texts) == 1 and re.fullmatch(r"s(.)\^\\?\./?\1\1", texts[0])
    if program in _SAME_LINES or bare:
        return files
    return [replace(f, paths=()) for f in files]


def _grep_keeps(texts: list[str], path: str) -> bool:
    """Whether `... | grep PATTERN` lets this line through, or may."""
    read = left_out.options("grep", texts)
    if not read or {"f", "file"} & set(read[0]):
        return True
    flags = set(read[0])
    if flags & {"c", "count", "q", "quiet", "silent"}:
        return False
    patterns = read[0].get("e", []) + read[0].get("regexp", []) or read[1][:1]
    path = path[2:] if path.startswith("./") and "x" not in flags else path
    matches: Optional[bool] = False
    for text in patterns:
        any_case = bool(flags & {"i", "y", "ignore-case"})
        if flags & {"F", "fixed-strings"}:
            pattern = re.compile(re.escape(text), re.IGNORECASE if any_case else 0)
        else:
            extended = bool(flags & {"E", "P", "extended-regexp", "perl-regexp"})
            pattern = plain_regex(text, extended, any_case)
        one = pattern and agreed(bool(pattern.search(p)) for p in (path, "./" + path))
        if one and flags & {"w", "x", "word-regexp", "line-regexp"}:
            one = None
        matches = either(matches, one)
    return matches is not (True if flags & {"v", "invert-match"} else False)


_TAR_LONG = {
    "create": "c", "extract": "x", "get": "x", "to-stdout": "O", "file": "f", "directory": "C",
    "exclude": "exclude",
}  # fmt: skip
_TAR_VALUE = frozenset({*"fbCXT", "exclude"})


class _Tar:
    """What a tar command does, from its words."""

    def __init__(self, args: list[Word]):
        self.places: list[Word] = []
        self.skips: list[str] = []
        self.folder = Word("", True, False, [])
        archive = ""
        given: set[str] = set()
        waiting: list[str] = []  # options whose value is a word still to come
        for i, arg in enumerate(args):
            values, word = [], arg.text
            if waiting:
                values = [(waiting.pop(0), word)]
            elif word.startswith("--"):
                name, equals, value = word[2:].partition("=")
                option = _TAR_LONG.get(name, "")
                given.add(option)
                if equals:
                    values = [(option, value)]
                elif option in _TAR_VALUE:
                    waiting = [option]
            elif word.startswith("-") and len(word) > 1:
                for n, letter in enumerate(word[1:], 2):
                    given.add(letter)
                    if letter in _TAR_VALUE:
                        values = [(letter, word[n:])] if word[n:] else []
                        waiting = [] if word[n:] else [letter]
                        break
            elif i == 0:  # the old way, `tar cf - .`: the values follow in the letters' order
                given |= set(word)
                waiting = [letter for letter in word if letter in _TAR_VALUE]
            else:
                self.places.append(arg)
            for option, value in values:
                archive = value if option == "f" else archive
                self.folder = replace(arg, text=value) if option == "C" else self.folder
                if option == "exclude" and not self.places:
                    self.skips.append(value)  # GNU's tar uses it only for the folders after it
        self.packs = "c" in given and bool(self.places)
        self.to_screen = archive in ("", "-") or bool(SHOWN_AGAIN.fullmatch(archive))
        self.unpacks_to_screen = {"x", "O"} <= given


# Without one of these no file is handed on, and nothing is looked at.
_HANDS_ON = re.compile(r"-exec|-ok|xargs|parallel|read|mapfile|\$|`|<\(|tar\b|<<")


def printed(root: str, command: str, judged=frozenset()) -> Optional[Printed]:
    """The first secrets file this command would print because one part of it hands it to another,
    or a wildcard does. `judged`: the wildcards that run because of what is there."""
    # One that spells a secrets file's name was refused by it (shell._secret_reference).
    names = [n for _folder, n in wildcards_in(command or "") if not asks_for_a_secret(n)]
    if not names and not _HANDS_ON.search(command or ""):
        return None
    root = os.path.realpath(root)
    reader = _Reader(root, not left_out.files_first(command), names, bool(judged))
    left = reader._walk(command, root, {}, [])
    packed = [f for f in left if f.contents]
    if packed:
        reader._say("tar", packed)
    return reader.found
