"""A copy or an archive made with a wildcard, which another part of the same command may print.

`cp -R * q; cat q/conf/*`, `tar czf x.tgz *; zcat < x.tgz`: when the command is judged the copy is
not there yet, so no other check sees a secrets file in it. A `*` beside a program that writes was
refused in every project once (shell._WRITE_PROGRAMS). Here it is refused only when a secret is in
what it stands for and a part of the command is not known to print nothing. So a new way to print is
refused, and no other command than before.
"""

import fnmatch
import itertools
import os
import re
import subprocess
from typing import Optional

from minni_code.tools import handed_on, one_look
from minni_code.tools.fs import MINNICODE_DIR, ToolError, is_secret_path
from minni_code.tools.one_look import TooMany
from minni_code.tools.shell_text import BETWEEN, CLOSES, OPENS, Command, parse

# What makes a file out of another. Of the other programs that write, only `git diff` prints what
# they changed or removed.
_COPIES = re.compile(
    r"(?<![\w.-])(?:g?cp|g?mv|ditto|rsync|scp|g?install|ln|(?:bsd|g)?tar|tee|dd|unzip|cpio|pax)"
    r"(?![\w.-])"
)
_ONLY_CHANGES = re.compile(  # cmd's and PowerShell's too
    r"\s*(?:del|erase|rd|rmdir|mkdir|md|rm|touch|truncate|clear-content|clc|new-item|ni|remove-item|ri)\b",
    re.IGNORECASE,
)
_GIT_QUIET = handed_on._GIT_NO_TEXT | frozenset("branch commit fetch init push tag".split())
_GIT_ASKS = re.compile(r"-[a-zA-Z]*[pie]|--(?:patch|interactive|edit)")
_NODE = frozenset("build ci i install run start test".split())
_BUILDS = {  # what a project's own program prints is not known, here or in any other command
    "npm": _NODE,
    "pnpm": _NODE,
    "yarn": _NODE,
    "cargo": frozenset("build check clippy fmt test".split()),
    "go": frozenset("build test vet".split()),
}
_QUIET = (handed_on._NO_TEXT - handed_on._TAR - {"alias"}) | {"make", "pytest", "sleep"}
_PACKERS = frozenset({"gzip", "bzip2", "xz", "zstd"})
_IN_PLACE = re.compile(r"-[1-9fkqv]+|[^-].*", re.DOTALL)
_RUNS_ANOTHER = {  # the options that start a program, or read commands from somewhere
    "tar": re.compile(r"--(?:to-c|use|check|rsh|info|new-vol).*|-[a-zA-Z]*[IF].*", re.DOTALL),
    "rsync": re.compile(r"--rsh.*|-[a-zA-Z]*e.*", re.DOTALL),
    "scp": re.compile(r"-[So].*", re.DOTALL),
    "make": re.compile(r"--(?:eval|file|makefile).*|-[fE].*", re.DOTALL),
}
_IN_A_NAME = re.compile(r"\$\{[^}]*(?:\$\(|`|<)")  # ${x:-$(cat y)}
_DEEP = 8
_MAX_FOUND = 1000


class _Part:
    """One simple command: its words without the wrappers, and the folder it runs in."""

    def __init__(self, command: Command, words: list, cwd: Optional[str]):
        self.command, self.cwd = command, cwd
        values = {"PWD": cwd or "\0"}
        self.texts = [
            "".join(p[1] if p[0] == "text" else values.get(p[1], "\0") for p in w) for w in words
        ]
        self.program = self.texts[0].rsplit("/", 1)[-1] if words else ""
        inside = [p[1] for w in words for p in w if p[0] == "run"]
        self.whole = " ".join([*self.texts, *inside])

    @property
    def args(self) -> list:
        return [handed_on.Word(t, "\0" not in t, False, []) for t in self.texts[1:]]

    def wildcards(self) -> list:
        """Those that could name any file: `*`, `src/*`, `*/`, not `*.py`."""
        return _any_file(self.whole)


def _any_file(text: str) -> list:
    if os.name != "nt" and "{" in text:
        from minni_code.tools.shell import _braces

        text = _braces(text)  # {conf,src}/* is conf/* and src/*
    words = (w.strip("{}`") for w in handed_on.TOKENS.split(text))
    return [
        w
        for w in words
        if any(
            re.search(r"[*?\[]", c) and fnmatch.fnmatchcase(MINNICODE_DIR, c) for c in w.split("/")
        )
    ]


def printed(root: str, command: str) -> Optional[str]:
    """The wildcard of a copy with a secret in it that a part of the command may print, or None."""
    from minni_code.tools.shell import _WRITE_PROGRAMS

    if not re.search(r"[*?\[]", command or ""):
        return None
    if os.name == "nt":
        return in_any_shell(root, command)
    parts = _parts(command, root)
    shows = [p.program for p in parts if _may_print(p)]
    if not shows:
        return None
    folders = {p.cwd for p in parts}
    for part in parts:
        staged = _staged(part) if "git" in shows else None
        if staged:
            return staged
        if "\0" not in part.program and not _WRITE_PROGRAMS.search(part.whole):
            continue
        copies = "\0" in part.program or _COPIES.search(part.whole)
        if not copies and "git" not in shows:
            continue
        skips = handed_on._Tar(part.args).skips if part.program in handed_on._TAR else []
        for wild in part.wildcards():
            if any(_holds_a_secret(folder, wild, skips) for folder in folders):
                return wild.replace("\0", "$…")
    return None


def _staged(part: _Part) -> Optional[str]:
    """The wildcard of a `git add` or `git rm` that takes a secrets file, whose text a later `git
    diff --cached` prints. What git ignores is not added. A bare `*` is as `git add .` is."""
    from minni_code.tools import git

    words = handed_on._after_options(part.args, "Cc", ("git-dir", "work-tree"))[1]
    if part.program != "git" or not words or words[0].text not in ("add", "stage", "rm"):
        return None
    texts = [w.text for w in words[1:]]
    wild = [
        t for t in texts if re.search(r"[*?\[]", t) and t.rsplit("/", 1)[-1] not in ("*", "*.*")
    ]
    asked = ["ls-files", "-z", "--cached"]
    if words[0].text != "rm":
        forced = any(re.fullmatch(r"-\w*f\w*|--force", t) for t in texts)
        asked += ["--others"] if forced else ["--others", "--exclude-standard"]
    for word in wild:
        if part.cwd is None or "\0" in word:
            continue
        try:
            fits = one_look.fits(os.path.join(part.cwd, word))
            found = list(itertools.islice(fits, _MAX_FOUND + 1))
            if len(found) > _MAX_FOUND:
                return word
            if not found:
                continue
            done = git.run_bytes(part.cwd, [*asked, "--", *found], handed_on._GIT_SECONDS)
            named = [os.fsdecode(p) for p in done.stdout.split(b"\0")]
        except (OSError, ValueError, re.error, ToolError, subprocess.SubprocessError, TooMany):
            return word
        for name in map(os.path.basename, named):
            if is_secret_path(name) and not handed_on._CODE.fullmatch(name.lower()):
                return word
    return None


def in_any_shell(root: str, command: str) -> Optional[str]:
    """The same for cmd and PowerShell, whose commands are not read here: a copy with a secret in it
    beside any other part, and a tar on its own."""
    from minni_code.tools.shell import _SEGMENT_SPLIT, _WRITE_PROGRAMS

    segments = [s for s in _SEGMENT_SPLIT.split(command) if s.strip()]
    moved = any(re.match(r"\W*(?:cd|chdir|pushd|set-location|sl)\b", s, re.I) for s in segments)
    for segment in segments:
        if not _WRITE_PROGRAMS.search(segment):
            continue
        if _ONLY_CHANGES.match(segment):
            if not re.search(r"\bgit\b", command, re.IGNORECASE):
                continue
        elif len(segments) == 1 and not re.search(r"\btar\b|[$`(]", segment, re.IGNORECASE):
            continue
        for wild in _any_file(segment.replace("\\", "/")):
            if _holds_a_secret(None if moved else root, wild, []):
                return wild
    return None


def _parts(command: str, root: str) -> list:
    parts: list[_Part] = []
    unknown = [[("text", "?", True)]]
    if _IN_A_NAME.search(command):
        parts.append(_Part(Command(), unknown, root))

    def go(text: str, cwd: Optional[str], nesting: int) -> None:
        if nesting > _DEEP:
            parts.append(_Part(Command(), unknown, cwd))
            return
        for c in parse(text):
            words = list(c.words)
            for word in [*words, *c.opened, *(f for f in c.feeds if not isinstance(f, str))]:
                for kind, inside, _quoted in word:
                    if kind == "run":
                        go(inside, cwd, nesting + 1)
            for feed in c.feeds:
                if isinstance(feed, str):
                    go(feed, cwd, nesting + 1)
            while words and len(words[0]) == 1 and words[0][0][1] in OPENS | CLOSES | BETWEEN:
                words = [] if words[0][0][1] in ("for", "select", "case") else words[1:]
            words = _bare(words)
            if not words and not c.opened:
                continue
            part = _Part(c, words, cwd)
            if part.program in handed_on.SHELLS:
                for text in _lines(part.texts) + _fed(c):
                    go(text, cwd, nesting + 1)
            elif part.program == "cat" and c.after == "|":  # `cat <<E | sh`
                for text in c.here:
                    go(text, cwd, nesting + 1)
            parts.append(part)
            if part.program in handed_on._CD and c.after not in ("|", "&"):
                cwd = _moved(cwd, part.args)

    go(command, os.path.realpath(root), 0)
    return parts


def _moved(cwd: Optional[str], args: list) -> Optional[str]:
    """The folder after a cd, or None when it cannot be told or is not there yet."""
    if cwd is None or len(args) != 1 or not args[0].sure or re.search(r"[*?\[]", args[0].text):
        return None
    path = os.path.join(cwd, args[0].text)
    return os.path.realpath(path) if os.path.isdir(path) else None


def _bare(words: list) -> list:
    """Without `X=1`, sudo, time and the like."""
    while words and re.match(r"\w+\+?=", "".join(p[1] for p in words[0] if p[0] == "text")):
        words = words[1:]
    plain = [
        handed_on.Word("".join(p[1] if p[0] == "text" else "\0" for p in w), True, False, [])
        for w in words
    ]
    left = len(handed_on.bare_words(plain))
    return words[len(words) - left :] if left else []


def _fed(command: Command) -> list:
    """The commands a here-document or a here-string gives a shell."""
    strings = [f for f in command.feeds if not isinstance(f, str)]
    return command.here + ["".join(p[1] for p in f if p[0] == "text") for f in strings]


def _lines(texts: list) -> list:
    at = next((i for i, t in enumerate(texts) if i and re.fullmatch(r"-\w*c", t)), None)
    return texts[at + 1 : at + 2] if at else []


def _may_print(part: _Part) -> bool:
    program, texts, command = part.program, part.texts[1:], part.command
    if not program or "\0" in program:
        return True
    if any("/dev/" in t for t in texts if t != "/dev/null"):
        return True
    kept = command.to_file or command.after == "|"
    asks = _RUNS_ANOTHER.get("tar" if program in handed_on._TAR else program)
    if asks and any(map(asks.fullmatch, texts)):
        return True
    if program in ("find", "gfind"):
        return any(re.match(r"-(exec|ok)", t) for t in texts)
    if program in handed_on.SHELLS:
        return not (_lines(part.texts) or _fed(command))  # what is in its -c is a part of its own
    if program == "git":
        options, words = handed_on._after_options(part.args, "Cc", ("git-dir", "work-tree"))
        if not words or "c" in options or words[0].text not in _GIT_QUIET:
            return True
        return any(_GIT_ASKS.fullmatch(w.text) for w in words[1:])
    if program in handed_on._TAR:
        tar = handed_on._Tar(part.args)
        return tar.unpacks_to_screen or (tar.packs and tar.to_screen and not kept)
    if program in handed_on._PACKS:
        here = program in _PACKERS and all(map(_IN_PLACE.fullmatch, texts)) and bool(texts)
        writes = program == "dd" and any(t.startswith("of=") for t in texts)
        return not (kept or here or writes)
    if program in _BUILDS:
        return not texts or texts[0] not in _BUILDS[program]
    if program in ("tee", "split"):
        return program == "tee" and not kept
    if program == "cat":
        return not kept
    return program not in _QUIET


def _holds_a_secret(cwd: Optional[str], wild: str, skips: list) -> bool:
    """One of the files it stands for is a secret, or is in one of the folders. A limit, a link and
    what cannot be told count as one."""
    if cwd is None or "\0" in wild:
        return True

    def counts(path: str) -> bool:
        return not any(handed_on.glob_matches(s, os.path.basename(path)) for s in skips)

    try:
        for n, path in enumerate(one_look.fits(os.path.join(cwd, os.path.expanduser(wild)))):
            if n >= _MAX_FOUND:
                return True
            if os.path.isdir(path):
                if any(map(counts, handed_on.secret_files(path, ("*",), every=True))):
                    return True
            elif counts(path) and (is_secret_path(path) or handed_on.is_a_link(path)):
                return True
    except (OSError, ValueError, re.error, TooMany):
        return True
    return False
