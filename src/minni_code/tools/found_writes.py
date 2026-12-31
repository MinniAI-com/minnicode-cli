"""Whether a command may write a file later sessions read that it finds by itself: `find ~ -name
'*.md' -exec ...`, `grep -rl x ~ | xargs ...`, a loop over either, python's rglob. Those files are
the project's notes and the saved memories, in MinniCode's home, and the notes in the project where
an app keeps them there. After a session read outside text such a command asks first, as one that
names a note does (note_writes.may_write).

It is judged by its kind, not by a list of ways. Does a part of it look through a folder that holds
one of those files, or hand that folder to a program? Then every part that the names can get to has
to be known to only read, or to write only files it names itself. What cannot be told asks.
"""

from __future__ import annotations

import fnmatch
import os
import re
from typing import Optional

from minni_code.memory import notes_trust
from minni_code.tools import fs, handed_on, left_out, one_look, shell
from minni_code.tools.command_parts import (
    CODE,
    FINDS,
    RUNS_TEXT,
    UNKNOWN,
    XARGS,
    Part,
    Reader,
    runs,
)
from minni_code.tools.find_tests import FIND_LEADS
from minni_code.tools.handed_on import SHELLS, Word

_EVERYWHERE = frozenset("locate plocate mlocate mdfind".split())
_LISTS_HERE = frozenset("ag ack du fd fdfind gdu tree".split())
_LS = frozenset("ls gls dir vdir".split())
_GIT_LISTS = frozenset("diff grep log ls-files ls-tree show status".split())
_GIT_READS = _GIT_LISTS | frozenset("add blame commit describe remote rev-parse".split())
_KEEPS = frozenset("tee read mapfile readarray".split())  # the names, for a later part
_READS = (shell.READERS - {"more"}) | frozenset(
    "[ [[ : ack ag basename break cksum cmp column comm continue cut date declare df diff dirname "
    "du egrep exit export false fd fdfind fgrep gdu ggrep gls gstat id jq local mapfile md5 "
    "md5sum nl od popd printenv printf pwd read readarray readlink readonly realpath return rev "
    "seq set sha1sum sha256sum shasum shift sleep sort strings tac test tr true typeset uname uniq "
    "unset vdir wait whoami zgrep".split()
)
_READS |= _EVERYWHERE
# The options of a reader that write a file or start a program.
_NOT_READING = {
    "ack": r"--(?:pager|output).*",
    "ag": r"--pager.*",
    "date": r"-\w*s.*|--s.*",
    "fd": r"-\w*[xX].*|--exec.*",
    "fdfind": r"-\w*[xX].*|--exec.*",
    "file": r"-\w*C.*|--c.*",
    "rg": r"--(?:pre|host).*",
    "sort": r"-\w*o.*|--(?:o|compress-p).*",
    "tree": r"-\w*o.*|--o.*",
}
_FIND_TAKES = frozenset(
    "-amin -atime -cmin -ctime -group -iname -inum -ipath -iregex -iwholename -maxdepth -mindepth "
    "-mmin -mtime -name -newer -path -perm -printf -regex -regextype -samefile -size -type -user "
    "-wholename".split()
)
_FIND_ALONE = frozenset(
    "! ( ) , -a -and -daystart -depth -empty -executable -false -follow -ls -mount -noleaf -not -o "
    "-or -print -print0 -prune -quit -readable -true -writable -xdev".split()
)
_WRITES_WHAT_IT_NAMES = frozenset("chmod cp ln mkdir mv rm rmdir tee touch".split())
_SED_PRINTS = re.compile(r"[\d,$]*p|(?:s([/|,#])(?:(?!\1).)*\1(?:(?!\1).)*\1[gpI\d]*;?)+")
_AWK_MORE = re.compile(r"[>|]|system|getline|@")
_RUNS_A_SCRIPT = re.compile(  # programs with words of their own for a command or a file
    r"[gm]?awk|vim?|nvim|ex|ed|emacs|make|expect|tclsh|sqlite3|pwsh|ssh|su|script|tmux|screen|docker|"
    r"parallel"
)
_CODE_LISTS = re.compile(
    r"walk|glob|scandir|listdir|iterdir|readdir|opendir|directory|childitem|\*\*|"
    r"\b(?:find|Dir|ls|gci|args)\b",
    re.IGNORECASE,
)
_CODE_HOME = re.compile(r"\.home\b|homedir|\bHOME\b|USERPROFILE|~(?!/?[\w.-])|[\"'`]/[\"'`]")
_CODE_HERE = re.compile(  # it starts in the folder it runs in
    r"[\"'`]\.?/?[\"'`]|\(\s*\)|cwd|chdir|(?<!\))(?:\.|\b)i?glob\w*\(\s*[\"'`]\*|\bDir\["
)
_CODE_PATH = re.compile(r"(?<![^\s\"'`=(,;])(?:/|[^\s\"'`]*\.\.)[^\s\"'`;,)]+")
_CODE_FULL_PATH = re.compile(r"(?<![^\s\"'`=(,;])/[^\s\"'`;,)]+")  # the same without the ..
_CODE_WORD = re.compile(r"[^\s\"'`]+")  # no path in code goes past a space or a quote
_CODE_TYPES = frozenset("c cpp css go html java js kotlin php py ruby rust sh swift ts".split())
_PIECES = re.compile(r"[\s\"'`=(),;:|&<>]+")
_MAX_NAMES = 5000
# They write whatever an archive, a patch or a commit has, below the folder they run in.
_UNPACK_HERE = frozenset("bsdtar cpio git gtar patch pax tar unzip".split())
_LIST_BYTES = 256_000


def _paths_in(code: str) -> list:
    """The paths code names. A word without a .. is not searched for one from each of its signs:
    a long one took seconds."""
    found = []
    for word in _CODE_WORD.findall(code):
        found += (_CODE_PATH if ".." in word else _CODE_FULL_PATH).findall(word)
    return found


def may_write(command: str, cwd: str) -> bool:
    places = _Places()
    if os.name == "nt":
        return _in_any_shell(command, cwd, places)
    return _Reader(command or "", os.path.realpath(cwd), places).asks()


class _Places:
    """Where the files are that later sessions read."""

    def __init__(self):
        self.homes = [*fs._minni_homes_real(), *fs._NOTES]
        self.own = [os.path.normcase(p) for p in notes_trust.own_places()]
        self._names: Optional[set] = None

    def touches(self, path: str, everywhere: bool = True) -> bool:
        """The path is one of the places, in one, or a folder that holds one. `everywhere`: the
        notes an app keeps in the project count as well."""
        real = os.path.normcase(os.path.realpath(path))
        if os.path.dirname(real) == real:
            return True
        places = self.homes + (self.own if everywhere else [])
        return any(fs._inside(place, real) or fs._inside(real, place) for place in places)

    def holds(self, path: str) -> bool:
        """The path is one of the places, or in one."""
        real = os.path.normcase(os.path.realpath(path))
        return any(fs._inside(real, place) for place in self.homes + self.own)

    def fits(self, patterns: list) -> bool:
        """A search for these names may give one of the files, or a folder above one."""
        if self._names is None:
            names = {step for place in self.homes + self.own for step in place.split(os.sep)}
            try:
                for place in {*self.homes, *self.own}:
                    for _here, dirs, files in one_look.walk(place):
                        names.update(dirs, files)
                        if len(names) > _MAX_NAMES:
                            raise one_look.TooMany
            except one_look.TooMany:
                names = {None}
            self._names = names
        if None in self._names:
            return True
        return any(
            fnmatch.fnmatchcase(name.lower(), pattern.lower())
            for pattern in patterns
            for name in self._names
        )


class _Reader(Reader):
    """The parts of a command, and what each has to do with the places."""

    def __init__(self, command: str, cwd: str, places: _Places):
        self.places = places
        self.looped = False  # a loop or a variable goes through one of the places
        super().__init__(command, cwd)

    def takes(self, words: list, cwds: tuple, loop: bool) -> None:
        self.looped |= any(self._may_be(w, cwds, everywhere=loop) for w in words)

    # -- where it looks --------------------------------------------------------------------------

    def _may_be(self, word: Word, cwds: tuple, search=False, everywhere=True) -> bool:
        """The word may name one of the places, or a folder that holds one. `search`: a program
        starts to look there, so one that cannot be told counts."""
        text = word.text
        if not word.sure:
            if search:
                return True
            folder, slash, begin = text[: text.index(UNKNOWN)].rpartition("/")
            if not slash or not self.places.touches(folder or "/", False):
                return False
            if self.places.holds(folder or "/"):
                return True
            return any(
                os.path.relpath(home, os.path.realpath(folder or "/")).startswith(begin)
                for home in self.places.homes
                if fs._inside(home, os.path.normcase(os.path.realpath(folder or "/")))
            )
        if not text:
            return False
        for cwd in (None,) if os.path.isabs(text) else cwds:
            if cwd is None and not os.path.isabs(text):
                if search or word.wild:
                    return True
                continue
            if not word.wild:
                if self.places.touches(os.path.join(cwd or "/", text), everywhere):
                    return True
                continue
            fixed = re.split(r"[*?\[]", text, maxsplit=1)[0].rpartition("/")
            folder = os.path.join(cwd or "/", fixed[0] + fixed[1])
            if not self.places.touches(folder, everywhere):
                continue
            if "**" in text:
                return True
            try:
                found = shell._filled(cwd or "/", text)
                if any(self.places.touches(path, everywhere) for path in found):
                    return True
            except (OSError, ValueError, re.error, handed_on.TooMany):
                return True
        return False

    def _starts(self, part: Part) -> Optional[list]:
        """The folders this part looks through and writes out the names of, or None."""
        program, args = part.program, part.args
        here = Word(".", True, False, [])
        plain = [a for a in args if a.text[:1] != "-"]
        if program in _EVERYWHERE:
            return [Word("/", True, False, [])]
        if program in FINDS:
            at = 0
            while at < len(args) and FIND_LEADS.fullmatch(args[at].text):
                at += 1
            end = next(
                (n for n in range(at, len(args)) if re.match(r"-|[!(),]$", args[n].text)), len(args)
            )
            return args[at:end] or [here]
        if program in left_out.GREPS or program == "rg":
            texts = [a.text for a in args]
            if program != "rg" and not left_out.recursive(texts):
                return None
            read = left_out.options(program, texts)
            if read is None:
                return [here, *plain]
            whole = {"files", "e", "f", "regexp", "file"} & set(read[0])
            folders = [a for a in plain if a.text in read[1]][0 if whole else 1 :]
            return folders or [here]
        if program in _LS:
            takes = any(re.match(r"-\w*[IwT]|--(?:ig|hid|wid|tab)", a.text) for a in args)
            return plain + ([here] if takes or not plain else [])
        if program in _LISTS_HERE:
            return [here, *plain]
        if UNKNOWN in program:
            return plain
        if program == "git":
            options, rest = handed_on._after_options(args, "Cc", ("git-dir", "work-tree"))
            if not rest or rest[0].text not in _GIT_LISTS:
                return None
            return [Word(options.get("C") or ".", True, False, []), *rest[1:]]
        return None

    def _asked_for(self, part: Part) -> Optional[list]:
        """The names a search is limited to, or None when it is not, or not surely."""
        program, texts = part.program, [a.text for a in part.args]
        if program in FINDS:
            if {"-o", "-or", ",", "!", "-not"} & set(texts):
                return None
            run = {n for start, end in runs(part.args) for n in range(start, end)}
            names = [
                texts[n + 1]
                for n, t in enumerate(texts[:-1])
                if t in ("-name", "-iname") and n not in run
            ]
        elif program in left_out.GREPS:
            names = (left_out.options(program, texts) or ({},))[0].get("include", [])
        elif program == "rg":
            found = (left_out.options("rg", texts) or ({},))[0]
            names = found.get("g", []) + found.get("glob", [])
            if {"iglob", "type-add"} & set(found) or any(n[:1] == "!" for n in names):
                return None
            types = found.get("t", []) + found.get("type", [])
            if types and not names:
                return [] if set(types) <= _CODE_TYPES else None
        elif program == "git":
            rest = handed_on._after_options(part.args, "Cc", ("git-dir", "work-tree"))[1]
            words = [w.text for w in rest[1:]]
            if "--" in words:
                names = words[words.index("--") + 1 :]
            else:
                names = [w for w in words if w[:1] != "-"][rest[0].text == "grep" :]
            if not all(re.search(r"[*?\[]", n) for n in names):
                return None
        else:
            return None
        names = [n.rsplit("/", 1)[-1] for n in names]
        # Only `*` and `?` are read here as every one of these programs reads them.
        return names if names and not any(re.search(r"[\[\\{:\0]", n) for n in names) else None

    def _searches(self, part: Part) -> bool:
        if CODE.fullmatch(part.program):
            return self._code_searches(part)
        if _RUNS_A_SCRIPT.fullmatch(part.program) or (part.given and part.program not in _READS):
            if self._code_searches(part):
                return True
        if self._names(part) and part.program in _READS:
            return True  # `echo <a note> | xargs ...`
        starts = self._starts(part)
        if not starts or not any(self._may_be(s, part.cwds, search=True) for s in starts):
            return False
        names = self._asked_for(part)
        if names is None or self.places.fits(names):
            return True
        # None of the files has such a name, but one may stand beside a file that has.
        found = [q for p in self._reached(part) for q in (p, *p.inner) if q in self.writes]
        return any(w.text != UNKNOWN for q in found for w in q.args + q.targets if not w.sure)

    def _code_searches(self, part: Part) -> bool:
        code = "\n".join([a.text for a in part.args] + part.given)
        if not _CODE_LISTS.search(code):
            return False
        if _CODE_HOME.search(code):
            return True
        if _CODE_HERE.search(code) and any(c is None or self.places.touches(c) for c in part.cwds):
            return True
        paths = [Word(p, UNKNOWN not in p, False, []) for p in _paths_in(code)]
        return any(self._may_be(p, part.cwds) for p in paths)

    def _names(self, part: Part) -> bool:
        """The part is handed MinniCode's home, or a folder that holds it."""
        words = part.args + part.targets
        pieces = [
            Word(t, UNKNOWN not in t, w.wild, [])
            for w in words
            for t in {w.text, *re.split(r"[=:,]", w.text), re.sub(r"^-\w+(?=/)", "", w.text)}
        ]
        if part.program in _UNPACK_HERE:
            pieces.append(Word(".", True, False, []))
        if any(self._may_be(p, part.cwds, everywhere=False) for p in pieces):
            return True
        inside = _PIECES.split("\n".join([w.text for w in words] + part.given))  # of a script
        paths = {os.path.expanduser(t) for t in inside if re.match(r"~?/.|\.\./", t)}
        return any(
            self.places.holds(os.path.join(cwd or "/", path))
            for path in paths
            if UNKNOWN not in path
            for cwd in part.cwds
        )

    def _reads_a_list(self, part: Part) -> bool:
        """It is fed a file that names one of the places: a list an earlier command made."""
        opened = [self.word(w, part.cwds) for w in part.command.opened]
        if part.held or part.next or part.program in XARGS:
            opened += part.args
        for word in opened:
            for cwd in part.cwds:
                path = os.path.join(cwd or "/", word.text)
                try:
                    if not word.sure or not os.path.isfile(path):
                        continue
                    with open(path, encoding="utf-8", errors="replace") as f:
                        lines = {line.strip() for line in f.read(_LIST_BYTES).split("\n")}
                except (OSError, ValueError):
                    continue
                for line in (os.path.join(cwd or "/", t) for t in lines if "/" in t):
                    if self.places.holds(line):
                        return True
        return False

    # -- what it does ----------------------------------------------------------------------------

    def _only_reads(self, part: Part) -> bool:
        """Known to change nothing, or to write only files it names itself, away from the places."""
        program, args, texts = part.program, part.args, [a.text for a in part.args]
        if part.targets and (
            None in part.cwds or any(not t.sure or self._may_be(t, part.cwds) for t in part.targets)
        ):
            return False
        if not program:
            return True
        if program in SHELLS | RUNS_TEXT:
            return bool(part.inner) and all(map(self._only_reads, part.inner))
        if program in XARGS:
            return all(map(self._only_reads, part.inner))
        if program in FINDS:
            return _find_reads(args) and all(map(self._only_reads, part.inner))
        if program == "git":
            options, rest = handed_on._after_options(args, "Cc", ("git-dir", "work-tree"))
            risky = any(re.match(r"--o[pu]|-O|\0", w.text) for w in rest[1:])
            risky |= bool({"c", "config-env", "exec-path"} & set(options))
            return bool(rest) and rest[0].text in _GIT_READS and not risky
        if program == "sed":
            script = [t for t in texts if t not in ("-n", "-E", "-r")][:1]
            options = [t for t in texts if t[:1] == "-" and t not in ("-n", "-E", "-r")]
            return not options and bool(script and _SED_PRINTS.fullmatch(script[0]))
        if program in ("awk", "gawk"):
            words = [t for n, t in enumerate(texts) if t[:1] != "-" and texts[n - 1 : n] != ["-F"]]
            options = [t for t in texts if t[:1] == "-" and not re.match(r"-[Fv]", t)]
            return not options and not any(UNKNOWN in t or _AWK_MORE.search(t) for t in words)
        if program in _WRITES_WHAT_IT_NAMES:
            return self._names_all(part)
        if program == "uniq" and len([t for t in texts if t[:1] != "-"]) > 1:
            return False
        risky = _NOT_READING.get(program)
        if risky and any(t[:1] == UNKNOWN or re.fullmatch(risky, t, re.DOTALL) for t in texts):
            return False
        return program in _READS or program == "rg"

    def _names_all(self, part: Part) -> bool:
        if None in part.cwds or not all(a.sure for a in part.args):
            return False
        words = [a for a in part.args if a.text[:1] != "-"]
        options = "".join(a.text for a in part.args if a.text[:1] == "-")
        if part.program == "cp" and len(words) > 1 and not re.search(r"[aRrt]", options):
            folder = os.path.join(part.cwds[0], words[-1].text)
            if len(part.cwds) == 1 and not words[-1].wild and not self.places.holds(folder):
                words = words[:-1]  # a file into a folder above them, under its own name
        return not any(self._may_be(w, part.cwds) for w in words)

    def _reached(self, part: Part) -> list:
        """The parts that what this one prints can get to."""
        chain = [part]
        while True:
            now = chain[-1]
            kept = now.targets or now.program in _KEEPS or now.next is True
            if kept or now.held or (now.group and now.group["out"]):
                return self.parts
            if now.next is None:
                return chain
            chain.append(now.next)

    def asks(self) -> bool:
        writes = self.writes = [p for p in self.parts if not self._only_reads(p)]
        if not writes:
            return False
        if self.looped or self.lost or any(map(self._names, writes)):
            return True
        if any(map(self._reads_a_list, self.parts)):
            return True
        return any(
            any(p in writes for p in self._reached(part))
            for part in self.parts
            if self._searches(part)
        )


def _find_reads(args: list) -> bool:
    """Every word of a find is known, and none of them writes. What -exec runs is judged apart."""
    texts = [a.text for a in args]
    skip = {n for start, end in runs(args) for n in range(start - 1, end + 1)}
    tests = (n for n, t in enumerate(texts) if re.match(r"-[^HLPEXdsxO]|-\w\w|[!(]", t))
    at = next(tests, len(texts))
    if any(t[:1] == UNKNOWN for t in texts[:at]):
        return False
    while at < len(texts):
        if at not in skip and texts[at] in _FIND_TAKES:
            at += 1
        elif at not in skip and texts[at] not in _FIND_ALONE:
            return False
        at += 1
    return True


# cmd and PowerShell, whose commands are not read here.
_GOES_BELOW = re.compile(
    r"\b(?:get-childitem|gci|ls|dir)\b[^|;&]*\s(?:-r\w*|/s\b)|\bfor\s+/r|\bforfiles\b|\bxargs\b|\s-exec",
    re.IGNORECASE,
)
_LOOKS = re.compile(r"\b(?:find|fd|grep|rg|where|dir|ls|gci|get-childitem|tree)\b|glob|walk", re.I)


def _in_any_shell(command: str, cwd: str, places: _Places) -> bool:
    """The same for cmd and PowerShell: a command that goes through folders, starts at one that
    holds the files, and is not known to only read."""
    below = _GOES_BELOW.search(command or "")
    if not (below or _LOOKS.search(command or "")) or shell.only_reads(command):
        return False
    words = [os.path.expanduser(w) for w in handed_on.TOKENS.split(shell._expand_env(command)) if w]
    named = [os.path.join(cwd, w) for w in words if os.path.isabs(w) or ".." in w]
    return any(places.touches(path, False) for path in named) or bool(below and places.touches(cwd))
