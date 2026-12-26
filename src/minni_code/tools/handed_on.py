"""Which files one part of a command hands to another, and whether a .env would be printed.

`grep -r KEY .` is refused in a project with a .env (shell._recursive_reason). `find . -type f -exec
cat {} +`, `find . | xargs cat` and `for f in $(find .); do cat "$f"; done` get to the same file by
another way, so they are held to the same rule here:

- a part that writes out file names (find, ls -a, git ls-files, grep -rl, rg -l, du -a, tree -a)
  is asked for each .env below the folder: would you name this one? What it surely leaves out
  (`! -name '.env*'`) or surely does not pick (`-name '*.py'`) is not handed on. What cannot be
  told is;
- the names go on through pipes, $(...), <(...), variables, loops and xargs;
- a program that only counts, lists, moves or checks files (`wc -l`, `ls`, `grep -l`) may have
  them. Any other may print them, and the command is refused.

A courtesy for ordinary commands, as the rule it follows, not a wall and not a shell: a script that
opens files by itself, a list of names read from a file and a copy made first are not seen.
"""

from __future__ import annotations

import glob
import itertools
import os
import re
import subprocess
from dataclasses import dataclass, replace
from typing import Iterator, Optional

from minni_code.tools import left_out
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
from minni_code.tools.fs import ToolError, is_secret_path
from minni_code.tools.shell_text import BETWEEN, CLOSES, OPENS, Command, parse

_SKIPPED_FOLDERS = (".git", "node_modules", ".venv", "venv")
_MAX_FOLDERS = 2000
_MAX_FILES = 200  # .env files looked at below one folder
_DEEP = 8  # a command in a command in a command
_GIT_SECONDS = 5


def env_files(folder: str) -> Iterator[str]:
    """Every .env below `folder`, as a path from it. Looks at a bounded number of folders."""
    for looked, (here, dirs, files) in enumerate(os.walk(folder), 1):
        dirs[:] = [d for d in dirs if d not in _SKIPPED_FOLDERS]
        for name in files:
            if name.lower().startswith(".env") and is_secret_path(name):
                yield os.path.relpath(os.path.join(here, name), folder).replace(os.sep, "/")
        if looked >= _MAX_FOLDERS:
            return


# -- a file that is handed on ----------------------------------------------------------------------


@dataclass(frozen=True)
class _File:
    env: str  # the .env, from the folder that was searched
    finder: str  # the program that names it
    paths: tuple = ()  # how it may be written on the line that names it; () is not known
    folder: bool = False  # what is handed on is a folder above it
    contents: bool = False  # an archive that holds it, not its name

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
_SHELLS = frozenset("sh bash zsh dash ksh".split())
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
        "sha1sum sha256sum sha512sum shasum shift stat sum tar test touch trash true unlink unset "
        "wc xattr zip"
    ).split()
)
_GIT_NO_TEXT = frozenset(
    "add check-attr check-ignore checkout hash-object mv reset restore rm stage status "
    "update-index".split()
)
_EDITORS = {"sed": r"-[nErsuz]*i|--in-place", "perl": r"-[pnlaw0]*i", "ruby": r"-[pnlaw]*i"}
_SAME_LINES = frozenset("sort gsort head tail uniq tac tee cat shuf tr".split())
_TAR = frozenset({"tar", "bsdtar", "gtar"})
_PACKS = frozenset("gzip gunzip zcat gzcat bzip2 bunzip2 xz unxz zstd unzstd lz4 pv dd".split())
_SHOWS = frozenset(
    "cat strings grep egrep fgrep head tail less more od xxd hexdump sed awk base64 tee tr cut "
    "sort".split()
)


def _program(word: Word) -> str:
    name = word.text.replace("\\", "/") if os.name == "nt" else word.text
    name = name.rsplit("/", 1)[-1]
    return name[:-4] if name.lower().endswith(".exe") else name


def _bare(words: list[Word]) -> list[Word]:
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

    def __init__(self, root: str, in_order: bool):
        self.in_order = in_order  # an option after the first file is still an option
        self.found: Optional[Printed] = None
        self.values: dict[str, str] = {"PWD": root}  # what the command sets itself
        self.depth = 0
        self.below: dict[str, list[str]] = {}

    # -- names ---------------------------------------------------------------------------------

    def _env_files(self, folder: str) -> list[str]:
        folder = os.path.realpath(folder)
        if folder not in self.below:
            self.below[folder] = list(itertools.islice(env_files(folder), _MAX_FILES))
        return self.below[folder]

    def _named(self, finder: str, places: list[Word], cwd: str, keep=None) -> list[_File]:
        """Every .env below the places, as `finder` writes them."""
        files = []
        for place, folder in self._places(places, cwd):
            for env in self._env_files(folder):
                if keep is None or keep(env):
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
                texts = [
                    os.path.relpath(p, cwd) if not os.path.isabs(word.text) else p
                    for p in itertools.islice(glob.iglob(os.path.join(cwd, word.text)), 1000)
                ]
            found += [(t, os.path.join(cwd, t)) for t in texts]
        if not words:
            found = [(".", cwd)]
        return [(place, folder) for place, folder in found if os.path.isdir(folder)]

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
                return self._named("rg", places, cwd) if left_out.shows_hidden(texts) else []
            if not left_out.recursive(texts):
                return []
            known = texts if self.in_order else []
            return self._named("grep", places, cwd, lambda e: left_out.grep_prints(_last(e), known))
        if program in ("ls", "gls"):
            flags = {c for t in texts if re.match(r"-\w", t) for c in t[1:]}
            shown = bool(flags & set("aAf") or {"--all", "--almost-all"} & set(texts))
            files = self._named(program, plain, cwd)
            tops = [replace(f, paths=(f.env.split("/")[0],), folder="/" in f.env) for f in files]
            return [f for f in tops if shown or f.paths[0][0] != "."]
        if program in ("du", "tree"):
            shown = any(re.match(r"-\w*a|--all$", t) for t in texts)
            return self._named(program, plain, cwd) if shown else []
        if program in _TAR:
            tar = _Tar(texts)
            if not (tar.packs and tar.to_screen):
                return []
            files = self._named(
                "tar",
                [Word(p, True, False, []) for p in tar.places],
                os.path.join(cwd, tar.folder),
                lambda e: not any(glob_matches(x, _last(e)) for x in tar.skips),
            )
            return [replace(f, contents=True) for f in files]
        return self._git_names(args, cwd) if program == "git" else []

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
                known = self.values.get(value, os.environ.get(value))
                if value in held or known is None:
                    word.text += _HERE
                    word.sure = False
                else:
                    word.text += known
        return word

    def _walk(self, text: str, cwd: str, held: dict, given: list) -> list[_File]:
        """The files a command text names on its output; `given` are the ones on its input."""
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
                    incoming += self._word(feed, cwd, held).files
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
                    held[words[1].text] = _files(listed) if listed else held.get("@", [])
                    words = []
                words = words[1:]
            listed_in, array = array, ""
            while words and _ASSIGNED.match(words[0].text):
                array = self._set(words[0], held)
                words = words[1:]
            words = _bare(words)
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
        elif word.sure and word.text != m.group():
            self.values[m.group(1)] = word.text[m.end() :]
        return m.group(1)

    # -- one command -------------------------------------------------------------------------------

    def _command(self, command: Command, words: list[Word], incoming, cwd, held) -> list[_File]:
        streams = [f for f in incoming if f.contents]
        incoming = [f for f in incoming if not f.contents]
        opened = _files([self._word(w, cwd, held) for w in command.opened])
        if opened:
            self._opens(words or [Word("read", True, False, [])], opened, cwd, held)
        if not words:
            return []
        program, args = _program(words[0]), words[1:]
        if streams:
            shows = program in _SHOWS and not command.to_file
            if shows or (program in _TAR and _Tar([a.text for a in args]).unpacks_to_screen):
                self._say(program, streams)
            streams = streams if program in _PACKS else []
        if program in _READS_NAMES:
            options, rest = _after_options(args, "adnptuNi" if program == "read" else "dnOsuCc")
            names = [n for n in (options.get("a"), *(w.text for w in rest)) if n]
            held.update(dict.fromkeys(names or ["REPLY"], incoming))
            return []
        if program == "set":
            held.update(dict.fromkeys("123456789@*", _files(args)))
            return []
        if program in _SETS:
            for word in args:
                if _ASSIGNED.match(word.text):
                    self._set(word, held)
            return []
        if program in _SHELLS and command.here:
            for text in command.here:
                self._walk(text, cwd, dict(held), [])
        if program in ("find", "gfind"):
            return self._find(program, args, cwd, held)
        if program in ("xargs", "gxargs", "parallel"):
            self._xargs(program, args, incoming, cwd, held)
            return incoming
        handed = _files(args)
        if handed or program in _SHELLS:
            self._opens(words, handed, cwd, held)
        kept = _lines_left(program, [a.text for a in args], incoming)
        return streams + self._listed(program, args, cwd) + handed + kept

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
        words = _bare(words)
        if not words:
            return
        program, args = _program(words[0]), words[1:]
        texts = [a.text for a in args]
        if program in ("xargs", "gxargs"):
            return self._xargs(program, args, files, cwd, held)
        if program in _SHELLS:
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
                files = [f for f in files if left_out.grep_prints(f.name, known)]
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
        self.found = self.found or Printed(program, files[0].env, files[0].finder)


_XARGS_LONG = frozenset(
    "max-args max-procs max-lines max-chars delimiter arg-file eof replace".split()
)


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

    def __init__(self, texts: list[str]):
        self.places: list[str] = []
        self.skips: list[str] = []
        self.folder = archive = ""
        given: set[str] = set()
        waiting: list[str] = []  # options whose value is a word still to come
        for i, word in enumerate(texts):
            values = []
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
                self.places.append(word)
            for option, value in values:
                archive = value if option == "f" else archive
                self.folder = value if option == "C" else self.folder
                if option == "exclude" and not self.places:
                    self.skips.append(value)  # GNU's tar uses it only for the folders after it
        self.packs = "c" in given and bool(self.places)
        self.to_screen = archive in ("", "-")
        self.unpacks_to_screen = {"x", "O"} <= given


# Without one of these no file is handed on, and nothing is looked at.
_HANDS_ON = re.compile(r"-exec|-ok|xargs|parallel|read|mapfile|\$|`|<\(|tar\b|<<")


def printed(root: str, command: str) -> Optional[Printed]:
    """The first .env this command would print because one part of it hands it to another."""
    if not _HANDS_ON.search(command or ""):
        return None
    root = os.path.realpath(root)
    reader = _Reader(root, not left_out.files_first(command))
    left = reader._walk(command, root, {}, [])
    packed = [f for f in left if f.contents]
    if packed:
        reader._say("tar", packed)
    return reader.found
