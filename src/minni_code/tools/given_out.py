"""A file or a folder that a command gives to another program inside a longer word.

`docker run -v ./data:/data`, `--mount type=bind,src=./data,dst=/data` and `curl -F file=@a.txt`
name a path that the gate (shell._path_tokens) sees as a part of something else. Here that path is
taken out and judged by itself: what MinniCode does not read, no container and no upload gets.

A folder of the project may be given whole, a `.env` in it too: `-v .:/app` is how people work, and
a command that then names the file is refused by its name. A folder elsewhere is judged as one that
is read whole: not the home folder or one above it, not one with a sign-in or a secrets file in it.
A folder that nobody can tell before the command runs is not given.

Not seen: what a compose file, a Dockerfile or a script says.
"""

from __future__ import annotations

import csv
import itertools
import os
import re
import tempfile
from typing import Iterator, Optional

from minni_code.tools import fs, handed_on
from minni_code.tools.command_parts import UNKNOWN, Part, Reader, repo_of

_CONTAINERS = frozenset(
    "docker podman nerdctl container finch docker-compose podman-compose k3d devcontainer".split()
)
_MOUNTERS = frozenset(["minikube", "multipass"])  # `minikube mount ./src:/src`
_SANDBOXES = frozenset(["apptainer", "singularity"])
_WINDOWS_SHELLS = frozenset("cmd powershell pwsh".split())
_ASKED = re.compile(
    r"docker|podman|\b(?:nerdctl|container|finch|k3d|devcontainer|minikube|multipass|apptainer"
    r"|singularity|curl|gh|xhs?)\b|\bhttps?\s",
    re.IGNORECASE,
)
_VERBS = frozenset(
    "run create cp build exec start stop up down ps logs pull push rm rmi volume network inspect "
    "images config restart kill tag login version info".split()
)
_SHORT_VOLUME = re.compile(r"-[itdPq]*v=?")
_LONG = re.compile(r"--(volume|mount|secret|ssh|build-context|opt)(?:=(.*))?", re.DOTALL)
_BUILDS_ALONE = re.compile(  # the options of a build that take no value
    r"-[qD]|--(?:no-cache|pull|push|load|rm|force-rm|squash|compress|quiet|check|debug)|.*=.*"
)
_NOT_A_FOLDER = re.compile(rf"[\w.{UNKNOWN}-]+:")  # `web:/app`, a container and a place in it
_A_NAME = re.compile(r"[A-Za-z0-9][\w.-]*")  # `pgdata:/data`, a volume that docker keeps itself
_PLACES = ("src", "source", "device")
# curl's options whose value may be `@file`: -d and -F, alone or behind others (`-sF`), and -T.
_CURL_SHORT = re.compile(r"-[a-zA-Z#]*?([dFT])(.*)", re.DOTALL)
_CURL_LONG = re.compile(r"--(data[\w-]*|json|form|url-query)(?:=(.*))?", re.DOTALL)
_HTTPIE = re.compile(r"(?:[\w.\[\]-]*(?:=|:=)?)@(?P<file>.+)", re.DOTALL)
_MARK = "\ue001"
_MOST_ROUNDS = 50  # of the loops in one command

# On Windows; elsewhere the reader knows it.
_THIS_FOLDER = re.compile(r"\$PWD\b|\$\{PWD\}|\$\((?:pwd|Get-Location)\)|`pwd`|%CD%", re.IGNORECASE)
# `$(realpath x)` and `$(cd x && pwd)` are x, and a new folder of the system's is nobody's.
_IS_ITS_FOLDER = re.compile(
    r"\$\((?:realpath|readlink -f|cd) +([^\s()$`&;|]+)(?: *&& *pwd(?: -P)?)?\)"
)
_NEW_FOLDER = re.compile(r"\$\(mktemp(?: -\w+)* *\)")
_LOOP = re.compile(r"\bfor\s+(\w+)\s+in\s+([^;\n]*)")

SECRETS_FILE = "'{place}' is a secrets file; its contents must not reach the model"
PRIVATE = "'{program}' would get '{place}', which is inside {why}"
HOME = (
    "'{program}' would get everything in '{place}', your home folder among it: give it the folder "
    "it needs, such as ./src"
)
HOLDS = (
    "'{program}' would get everything in '{place}', {held} among it: give it the folder it needs, "
    "such as ./src"
)
NOT_KNOWN = (
    "nobody can tell which folder '{program}' would get before the command runs: write the "
    "folder's name in it, such as ./src"
)


def reason(root: str, command: str) -> Optional[str]:
    """Why this command may not give away what it names, or None."""
    plain = re.sub(r"[\"'\\^]", "", command or "")
    if not _ASKED.search(plain):
        return None
    project = os.path.realpath(root)
    top = repo_of(project)
    if top != UNKNOWN and not _inside(_home(), top):
        project = top  # MinniCode started in a folder of the repository
    asked = set()
    for text in _rounds(_readable(command)):
        for part in _parts(text, os.path.realpath(root)):
            for place, whole in _given(part):
                if not place or (place, part.cwds) in asked:
                    continue
                asked.add((place, part.cwds))
                for cwd in part.cwds:
                    why = _why(part.program, place, cwd, project, whole)
                    if why:
                        return why
    return None


# -- the command -------------------------------------------------------------------------------


def _readable(command: str) -> str:
    """The text as command_parts.Reader reads it: Windows' own ways to write it are sh's then."""
    from minni_code.tools import plain_wildcards, shell

    text = plain_wildcards.THIS_FOLDER.sub(".", command)
    if os.name == "nt":
        text = _THIS_FOLDER.sub(".", text)
        text = re.sub(r"\$\{env:(\w+)\}", r"$env:\1", text, flags=re.IGNORECASE)
        text = re.sub(r"[`^]\r?\n", " ", shell._expand_env(text)).replace("^", "")
        text = re.sub(r"\b(cd|chdir)\s+/d\s", r"\1 ", text, flags=re.IGNORECASE)
        text = re.sub(r"\b(?:set-location|sl)\s", "cd ", text, flags=re.IGNORECASE)
        text = text.replace("\\", "/")
    text = _NEW_FOLDER.sub(lambda _m: tempfile.gettempdir().replace("\\", "/") + "/new", text)
    return _IS_ITS_FOLDER.sub(r"\1", text)


def _rounds(text: str) -> list[str]:
    """The text once for each word of a `for d in a b`, with the word in the place of `$d`."""
    texts = [text]
    for m in _LOOP.finditer(text):
        name, words = m.group(1), m.group(2).split()
        uses = re.compile(rf"\$(?:{name}\b|\{{{name}\}})")
        if not words or not uses.search(text) or len(texts) * len(words) > _MOST_ROUNDS:
            continue
        texts = [uses.sub(lambda _m, w=w: w.strip("\"'"), t) for t in texts for w in words]
    return texts


def _parts(text: str, cwd: str, nesting: int = 0) -> Iterator[Part]:
    for part in Reader(text, cwd).parts:
        yield part
        if part.program.lower() in _WINDOWS_SHELLS and nesting < 3:
            texts = [a.text for a in part.args]
            flag = next((n for n, t in enumerate(texts) if re.match(r"[-/][ck]", t, re.I)), None)
            if flag is not None:
                for where in part.cwds:
                    yield from _parts(" ".join(texts[flag + 1 :]), where or cwd, nesting + 1)


# -- what a program is given ---------------------------------------------------------------------


def _given(part: Part) -> Iterator[tuple[str, bool]]:
    """(a path that this program gets, whether it gets all of a folder)."""
    program, args = part.program.lower(), [a.text for a in part.args]
    if program in _CONTAINERS:
        yield from ((place, True) for place in _to_a_container(args))
    elif program in _MOUNTERS and "mount" in args[:2]:
        named = [a for a in args[args.index("mount") + 1 :] if a[:1] != "-"]
        yield from ((place, True) for word in named[:1] for place in _before_a_colon(word))
    elif program in _SANDBOXES:
        for arg, then in _each_with_next(args):
            m = re.fullmatch(r"(?:-B|--bind)=?(.*)", arg)
            for word in (m[1] or then).split(",") if m else []:
                yield from ((place, True) for place in _before_a_colon(word))
    elif program == "gh":
        for arg, then in _each_with_next(args):  # gh api -F body=@file
            m = re.fullmatch(r"(?:-F|--field)=?(.*)", arg)
            _, given, name = (m[1] or then).partition("=@") if m else ("", "", "")
            if given:
                yield name, False
    elif program == "curl":
        yield from ((place, False) for place in _curl(args))
    elif program in ("http", "https", "xh", "xhs"):
        for arg in args:
            m = _HTTPIE.fullmatch(arg) if "://" not in arg.partition("@")[0] else None
            if m:
                yield m["file"].partition(";")[0], False


def _each_with_next(args: list[str]) -> Iterator[tuple[str, str]]:
    yield from itertools.zip_longest(args, args[1:], fillvalue="")


def _to_a_container(args: list[str]) -> Iterator[str]:
    words = [(a, before) for before, a in zip(["", *args], args, strict=False) if a[:1] != "-"]
    verb = next((n for n, (word, _) in enumerate(words) if word in _VERBS), len(words))
    does, after = "".join(w for w, _ in words[verb : verb + 1]), words[verb + 1 :]
    for arg, then in _each_with_next(args):
        short, long = _SHORT_VOLUME.match(arg), _LONG.fullmatch(arg)
        if short or (long and long[1] == "volume"):
            value = (arg[short.end() :] or then) if short else (long[2] or then)
            if ":" in value:
                yield from _volume(value)
            elif UNKNOWN in value and does in ("run", "create"):  # not `rm -v $(docker ps -aq)`
                yield value
        elif long:
            yield from _fields(long[1], long[2] or then)
        elif arg[:2] == "-o":  # docker volume create -o device=/x
            yield from _fields("opt", arg[2:] or then)
    if does == "cp":
        yield from (w for w, _ in after[:-1] if _is_drive(w) or not _NOT_A_FOLDER.match(w))
    elif does == "build":
        for word, before in after:
            value_of = before[:1] == "-" and not _BUILDS_ALONE.fullmatch(before)
            if not value_of and "://" not in word:
                yield word


def _is_drive(text: str) -> bool:
    return os.name == "nt" and bool(re.match(r"[A-Za-z]:/", text))


def _before_a_colon(value: str) -> Iterator[str]:
    yield value[: 2 + value[2:].find(":")] if _is_drive(value) else value.partition(":")[0]


def _volume(value: str) -> Iterator[str]:
    """The folder in `folder:/place[:ro]`. `/place` alone is an empty volume, and `name:/place`
    one that docker keeps."""
    end = value.find(":", 2 if _is_drive(value) else 0)
    if end >= 0 and not _kept_by_name(value[:end]):
        yield value[:end]


def _kept_by_name(place: str) -> bool:
    return bool(_A_NAME.fullmatch(place)) and not fs.is_secret_path(place)


def _fields(option: str, value: str) -> Iterator[str]:
    """The path in `type=bind,src=./data,dst=/data`, `id=x,src=./key`, `name=./folder`."""
    line = value.replace("\n", " ").replace(UNKNOWN, _MARK)  # csv takes no null before 3.11
    fields = [f.replace(_MARK, UNKNOWN) for f in next(csv.reader([line]), [])]
    said = {k.strip().lower(): v for k, _, v in (f.partition("=") for f in fields)}
    for name, given in said.items():
        name = given.partition("=")[0] if name == "volume-opt" else name
        given = given.partition("=")[2] if name == "device" and "=" in given else given
        named = name in _PLACES or option in ("ssh", "build-context")
        if not named or not given or "://" in given:
            continue
        if option == "mount" and said.get("type") != "bind" and _kept_by_name(given):
            continue
        yield given


def _curl(args: list[str]) -> Iterator[str]:
    """The file in `-d @file`, `--data-urlencode name@file`, `-F field=@file;type=x`."""
    for arg, then in _each_with_next(args):
        long = _CURL_LONG.fullmatch(arg)
        short = None if arg.startswith("--") else _CURL_SHORT.fullmatch(arg)
        if not long and not short:
            continue
        value = (long[2] if long else short[2]) or then
        form = long[1].startswith("form") if long else short[1] == "F"
        if short and short[1] == "T":
            yield value
            continue
        if form:
            for given in re.findall(r"(?:^|[=,])[@<]\"?([^;,\"]+)", value):
                yield given
        elif value.startswith("@") or (long and "urlencode" in long[1] and "@" in value):
            yield value.partition("@")[2]


# -- a path ----------------------------------------------------------------------------------------


def _home() -> str:
    return os.path.realpath(os.path.expanduser("~"))


def _inside(path: str, folder: str) -> bool:
    path, folder = (os.path.normcase(p).casefold() for p in (path, folder))
    return path == folder or path.startswith(folder.rstrip("\\/") + os.sep)


def _why(program: str, place: str, cwd: Optional[str], project: str, whole: bool) -> Optional[str]:
    known = re.split(rf"[{UNKNOWN}*?\[]", place, maxsplit=1)[0]
    if known != place:  # a wildcard or a variable: whatever is below the part that is known
        if not whole:
            return None  # a file by its name: the gate judges the wildcard itself
        known = known.rpartition("/")[0] + "/" if "/" in known else ""
    path = os.path.expanduser(known)
    if not known or (cwd is None and not os.path.isabs(path)):
        return NOT_KNOWN.format(program=program) if whole else None
    path = os.path.join(cwd or os.sep, path)
    real = os.path.realpath(path)
    shown = fs.one_line(place.replace(UNKNOWN, "$…"))
    names = {os.path.basename(p.rstrip("\\/")) for p in (path, real)}
    if any(fs.is_secret_path(name) for name in names) and not os.path.isdir(real):
        return SECRETS_FILE.format(place=shown)
    if fs.is_memory_dir_path(real):
        return ".minni_code/ holds MinniCode's own settings, sessions and keys; hands off"
    if ".git" in real.split(os.sep) or ".git" in names:
        return ".git/ is git's own folder (hooks and config run programs); use git commands"
    why = fs.refused_location(real)
    if why:
        return PRIVATE.format(program=program, place=shown, why=why)
    if not whole:
        return None
    if _inside(_home(), real):
        return HOME.format(program=program, place=shown)
    held = fs.holds_credentials(real)
    if held is None and os.path.isdir(real) and not _inside(real, project):
        held = next(handed_on.secret_files(real, fs.SECRET_PATTERNS), None)
        held = held and f"the secrets file {fs.one_line(held)}"
    return HOLDS.format(program=program, place=shown, held=held) if held else None
