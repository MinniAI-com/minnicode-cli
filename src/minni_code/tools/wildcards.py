"""The files a Windows command takes in by a wildcard, a listing or a search below a folder.

sh fills a wildcard in itself and leaves out names with a leading dot; shell._wildcard_files_reason
judges that. cmd and PowerShell hand the pattern to the program, whose `*` takes in every name. So
this reads the command as they do: which program gets the pattern, in which folder, and whether a
list of names is handed on to something that opens them. Only a secrets file that is really there
counts. Not a shell: what a program works out at run time stays out of sight.
"""

import os
import re
from dataclasses import dataclass
from typing import Iterator, Optional

from minni_code.tools import one_look
from minni_code.tools.fs import NOISE_DIRS, is_secret_path

ON = os.name == "nt"

_MAX_NESTING = 4
_MAX_FOLDERS = 2000
_MAX_NAMES = 20_000

_SH = frozenset({"sh", "bash", "zsh", "dash", "ksh"})
_PS = frozenset({"powershell", "pwsh"})
# In sh's text: what makes its `*` take dotted names too, or hands a pattern to a Windows program.
_SH_TAKES_DOTS = re.compile(
    r"dotglob|globignore|globdots|\b(?:cmd|powershell|pwsh|findstr|xcopy|robocopy|more)\b",
    re.IGNORECASE,
)
# These print names, never what is in the files.
_LISTERS = frozenset(
    (
        "dir ls vdir tree where attrib get-childitem gci get-item gi test-path resolve-path rvpa"
    ).split()
)
_PS_LISTERS = frozenset({"dir", "ls", "get-childitem", "gci"})
# Text in, text out: handed a list of names, they show or count the names. Their own arguments
# can still name files (`findstr x *`).
_FILTERS = frozenset({"findstr", "find", "more", "sort"})
# Programs whose `*` is text, a property or their own business, not files to print.
_OPAQUE = frozenset(
    (
        "echo rem title set prompt write exit cd chdir pushd popd sl foreach foreach-object % ? "
        "if else while switch try catch finally param return throw select ft fl fw group measure "
        "gm gcm gps ps clip tee python python3 py pythonw node npm npx pnpm yarn bun deno git gh "
        "pip pip3 uv uvx pytest ruff black mypy cargo go rustc dotnet java javac mvn gradle "
        "gradlew make cmake ninja docker sqlite3 psql mysql curl taskkill tasklist minnicode "
        "icacls code"
    ).split()
)
_FILE_CMDLET = re.compile(
    r"select-string|format-hex|join-path|.+-(?:item|content|csv|clixml|archive)|(?:import|send|read)-.+"
)
_COPIERS = frozenset(
    "copy xcopy robocopy move ren rename cp mv copy-item cpi move-item mi rename-item rni".split()
)
_CDS = frozenset({"cd", "chdir", "pushd", "set-location", "push-location", "sl"})
_INTERNAL = re.compile(
    r"(type|copy|move|ren|rename|del|erase|dir|cmd|more)([.\\/:+=,;\[\]].*)", re.IGNORECASE
)
_LEADS = frozenset({"do", "call", "in", "env", "command", "nohup", "time", "exec", "xargs"})
_IF = re.compile(
    r"^if\s+(?:/i\s+)?(?:not\s+)?(?:(?:exist|defined|errorlevel)\s+(?:\"[^\"]*\"|\S+)|"
    r"(?:\"[^\"]*\"|[^\s=\"]+)\s*(?:==|\s(?:equ|neq|lss|leq|gtr|geq)\s)\s*(?:\"[^\"]*\"|\S+))\s+",
    re.IGNORECASE,
)
_CODE_READS = re.compile(r"open|read|copyto|moveto", re.IGNORECASE)
_NUMBER = re.compile(r"[\d.]+")
_HERE = re.compile(r"%cd%|!cd!|\$\{pwd\}|\$pwd(?:\.path)?", re.IGNORECASE)
_WORD = re.compile(r"""(?:"[^"]*"?|'[^']*'?|[^\s"'])+""")
_CMD_WORD = re.compile(r"""(?:"[^"]*"?|[^\s"])+""")


@dataclass
class _Command:
    raw: str
    depth: int  # inside how many ( ) and { }
    statement: int  # one line of pipes with everything nested in it
    name: str = ""
    rest: str = ""
    var: str = ""  # `$x = ...`
    listed: bool = False  # the list of a `for ... in (...)`
    below: bool = False  # `for /r`
    folder: str = "."


def taken_in(root: str, command: str) -> Optional[tuple[str, str]]:
    """(the pattern or program, the secrets file it takes in) for a command cmd is given, or
    None."""
    return _judge(command or "", os.path.realpath(root), False, 0)


def _split(text: str, ps: bool) -> list[_Command]:
    found, piece, quote, depth, statement, i = [], [], "", 0, 0, 0

    def end():
        raw = "".join(piece).strip()
        piece.clear()
        if raw:
            found.append(_Command(raw, depth, statement))

    while i < len(text):
        c = text[i]
        if c == ("`" if ps else "^") and (ps and quote != "'" or not ps and not quote):
            i += 1
            piece.append(text[i : i + 1])
        elif quote:
            piece.append(c)
            quote = "" if c == quote else quote
        elif c == '"' or (ps and c == "'"):
            piece.append(c)
            quote = c
        elif c in "({" and (ps or c == "("):
            end()
            depth += 1
        elif c in ")}" and (ps or c == ")"):
            end()
            depth = max(0, depth - 1)
        elif c in "|&\r\n" or (ps and c == ";"):
            end()
            double = text[i : i + 2] in ("||", "&&")
            if not depth and (c != "|" or double):
                statement += 1
            i += double
        else:
            piece.append(c)
        i += 1
    end()
    return found


def _bare(word: str, ps: bool) -> str:
    return word.replace('"', "").replace("'", "") if ps else word.replace('"', "")


def _program(word: str) -> str:
    name = word.strip("@ ").replace("\\", "/").rstrip("/").rsplit("/", 1)[-1].lower()
    return re.sub(r"\.(?:exe|com|cmd|bat)$", "", name)


def _read(cmd: _Command, ps: bool) -> None:
    """Fill in the program and its arguments, past `$x =`, `$f in`, `do` and the like."""
    raw = cmd.raw.lstrip("@ ")
    if ps:
        m = re.match(r"(?:\[[\w.\[\]]+\]\s*)?\$([\w:]+)\s*[+]?=\s*", raw)
        if m:
            cmd.var, raw = m.group(1), raw[m.end() :]
        raw = re.sub(r"^\$\w+\s+in\s+", "", raw, flags=re.IGNORECASE)
        raw = re.sub(r"^\.\s+", "", raw)
    else:
        raw = _IF.sub("", raw)
    while True:
        m = (_WORD if ps else _CMD_WORD).match(raw)
        if not m:
            return
        word, rest = _bare(m.group(0), ps), raw[m.end() :].lstrip()
        glued = None if ps else _INTERNAL.fullmatch(word)
        if glued:  # `type.\\*`, `dir/b`: cmd reads the program's name up to there
            word, rest = glued.group(1), glued.group(2).lstrip(":=,;") + " " + rest
        if _program(word) not in _LEADS or not rest:
            break
        raw = rest.lstrip("@ ")
    cmd.name, cmd.rest = _program(word), rest.strip()


def _words(text: str, ps: bool) -> list[str]:
    if ps:
        text = re.sub(r"\s*,\s*", ",", text)
    return [w for w in (_bare(m, ps) for m in (_WORD if ps else _CMD_WORD).findall(text)) if w]


def _ps_text(rest: str) -> str:
    """What PowerShell is told to run, or "" for a script file or nothing."""
    while True:
        m = re.match(r"[-/]([A-Za-z]+)(?::\S+)?\s*", rest)
        if not m:
            break
        flag, rest = m.group(1).lower(), rest[m.end() :]
        if flag == "c" or "command".startswith(flag) or "commandwithargs".startswith(flag):
            break
        if "file".startswith(flag):
            return ""
        if flag in ("ex", "ep", "w", "wd", "v", "o", "of", "i", "if") or any(
            len(flag) > 2 and name.startswith(flag)
            for name in (
                "executionpolicy", "windowstyle", "version", "outputformat", "inputformat",
                "configurationname", "workingdirectory", "psconsolefile", "settingsfile",
            )  # fmt: skip
        ):
            value = _CMD_WORD.match(rest)
            rest = rest[value.end() :].lstrip() if value else ""
    if rest.strip() == "-":
        return ""
    return rest.replace('\\"', "\0").replace('"', "").replace("\0", '"')


def _cmd_text(rest: str) -> str:
    m = re.search(r"(?:^|\s|(?<=\w))/[ckr]\s*", rest, re.IGNORECASE)
    if not m:
        return ""
    inner = rest[m.end() :].strip()
    return inner[1:-1] if len(inner) > 1 and inner[0] == inner[-1] == '"' else inner


def _shell_inside(cmd: _Command, before: Optional[_Command], ps: bool):
    """(text, is it PowerShell) for each command text this one hands to a shell."""
    starts = [(cmd.name, cmd.rest)]
    for m in (_WORD if ps else _CMD_WORD).finditer(cmd.rest):
        starts.append((_program(_bare(m.group(0), ps)), cmd.rest[m.end() :].lstrip()))
    for name, rest in starts:
        if name in _PS or name == "cmd":
            inner = _ps_text(rest) if name in _PS else _cmd_text(rest)
            if inner:
                yield inner, name in _PS
            elif before is not None and (name == "cmd" or rest.strip() in ("", "-")):
                yield before.rest, name in _PS  # echo type * | cmd
            return
        if name in _SH:
            if _SH_TAKES_DOTS.search(rest):
                m = re.search(r"(?:^|\s)-\w*c\s+(.*)", rest, re.DOTALL)
                inner = (m.group(1) if m else rest).strip()
                if len(inner) > 1 and inner[0] == inner[-1] and inner[0] in "\"'":
                    inner = inner[1:-1]
                yield inner, True
            return
    if cmd.name in ("iex", "invoke-expression"):
        yield _bare(cmd.rest, False).strip("'"), True
    if " " in cmd.name or (cmd.name[:1] == "'" and " " in cmd.raw):
        yield cmd.raw.strip("\"'"), ps
    for part in re.findall(r"\$\(([^()]*(?:\([^()]*\)[^()]*)*)\)", cmd.raw):
        yield part, True


def _opens(cmd: _Command, lister: _Command) -> bool:
    """Whether `cmd`, handed the names `lister` gives, may open the files."""
    if cmd.name in _LISTERS or cmd.name == "for" or cmd.listed:
        return False
    if cmd.name == "findstr":
        return "/f:" in cmd.rest.lower()
    if cmd.name in _FILTERS:
        return cmd.depth > 0
    if cmd.name in _OPAQUE:
        # A name it is given by itself (`%f`, `$_`) it may open; a list of names it reads as text.
        return cmd.depth + lister.depth > 0 and cmd.name in _RUNNERS
    if cmd.name[:1] in ("$", "'", '"', "") or _NUMBER.fullmatch(cmd.name):
        return bool(_CODE_READS.search(cmd.raw))
    if re.fullmatch(r"[a-z]+-[a-z]+", cmd.name):
        return bool(_FILE_CMDLET.fullmatch(cmd.name))
    return cmd.name[:1] != "."


_RUNNERS = frozenset("python python3 py node deno bun git curl".split())


def _handed_on(cmd: _Command, commands: list[_Command]) -> bool:
    at = commands.index(cmd)
    if cmd.var:
        uses = re.compile(r"\$\{?" + re.escape(cmd.var) + r"\b", re.IGNORECASE)
        later = commands[at + 1 :]
        users = {c.statement for c in later if uses.search(c.raw)}
        if any(c.statement in users and _opens(c, cmd) for c in later):
            return True
    others = [c for c in commands if c.statement == cmd.statement and c is not cmd]
    if not cmd.depth:
        others = [c for c in others if commands.index(c) > at]
    return any(_opens(c, cmd) for c in others)


_VALUES = (
    "exclude", "pattern", "destination", "encoding", "totalcount", "tail", "head", "first", "last",
    "delimiter", "readcount", "depth", "stream", "context", "value", "newname", "literalpath",
)  # fmt: skip


def _ps_arguments(words: list[str]) -> tuple[list[str], list[str], dict]:
    """A cmdlet's words, the paths it is given by name, and its named arguments that narrow them."""
    paths, named, given = [], [], {}
    i = 0
    while i < len(words):
        word = words[i]
        m = re.fullmatch(r"-([A-Za-z]+)(?::(.*))?", word)
        i += 1
        if not m:
            paths.append(word)
            continue
        flag = m.group(1).lower()
        name = next(
            (
                n
                for n in ("path", "filter", "include", "recurse", *_VALUES)
                if n == flag or (len(flag) > 2 and n.startswith(flag) and flag != "fil")
            ),
            "recurse" if flag in ("r", "s", "re") else "",
        )
        value = m.group(2)
        if name and name != "recurse" and value is None and i < len(words):
            value = words[i]
            i += 1
        if name == "path" and value or name == "literalpath" and value and not _wild(value):
            named.append(value)
        elif name:
            given[name] = value or ""
    if "depth" in given:
        given["recurse"] = ""
    return paths, named, given


def _specs(cmd: _Command, ps: bool) -> tuple[list[str], list[str], bool]:
    """(the paths and patterns the program opens, the names they are narrowed to, below too)."""
    words, name = _words(cmd.rest, ps), cmd.name
    if cmd.listed:
        return [w for w in re.split(r"[\s,;=]+", _bare(cmd.raw, True)) if w], [], cmd.below
    if ps:
        paths, named, given = _ps_arguments(words)
        narrowed = [given["filter"]] if given.get("filter") else []
        narrowed = narrowed or [w for w in given.get("include", "").split(",") if w]
        if name in _PS_LISTERS and len(named + paths) > 1:
            narrowed, paths = [(named + paths)[1]], (named + paths)[:1]
            named = []
        if name in ("select-string", "sls", "findstr", "find") and "pattern" not in given:
            paths = paths[1:]
        if name in _COPIERS and len(named + paths) > 1:
            named, paths = [], (named + paths)[:1]
        paths = named + paths
        below = "recurse" in given or (name == "findstr" and _switch(words, "s"))
        return [p for w in paths for p in w.split(",") if p], narrowed, below
    paths = [w for w in words if not re.match(r"/[A-Za-z?]|-", w)]
    below = name in ("findstr", "dir", "del", "erase", "attrib", "where") and _switch(words, "s")
    if name == "findstr":
        if not any(re.match(r"/[cg]:", w, re.IGNORECASE) for w in words):
            paths = paths[1:]
        folders = [w[3:] for w in words if w[:3].lower() == "/d:"]
        if folders:
            paths = [f"{f}/{p}" for f in folders[0].split(";") for p in paths]
    elif name == "find":
        paths = paths[1:]
    elif name in _COPIERS:
        paths = paths[:-1] if len(paths) > 1 else paths
        if name == "copy":
            paths = [p for w in paths for p in w.split("+") if p]
    if name in ("type", "copy", "del", "erase", "move", "dir"):
        paths = [p for w in paths for p in re.split(r"[,;=]", w) if p]
    return paths, [], below


def _switch(words: list[str], letter: str) -> bool:
    return any(re.fullmatch(r"/[A-Za-z]+", w) and letter in w[1:].lower() for w in words)


def _short_name(path: str) -> str:
    """The name Windows also knows a file by (ENV~1 for .env): cmd's wildcards match it too."""
    if not ON or os.name != "nt":
        return ""
    try:
        import ctypes

        room = ctypes.create_unicode_buffer(32_768)
        size = ctypes.windll.kernel32.GetShortPathNameW(path, room, len(room))
        return os.path.basename(room.value) if size else ""
    except (OSError, AttributeError, ValueError):
        return ""


def _matcher(pattern: str):
    """A pattern as Windows matches it: `*.*` is every name, and `?` may stand for nothing."""
    if pattern in ("*", "*.*"):
        return re.compile(".*", re.DOTALL)
    out, i = [], 0
    while i < len(pattern):
        c = pattern[i]
        close = pattern.find("]", i + 2) if c == "[" else -1
        if close > 0:
            inside = pattern[i + 1 : close].replace("\\", "\\\\").replace("[", "\\[")
            out.append("[" + ("^" + inside[1:] if inside[0] in "!^" else inside) + "]")
            i = close
        else:
            out.append(".*" if c == "*" else ".?" if c == "?" else re.escape(c))
        i += 1
    try:
        return re.compile("".join(out), re.IGNORECASE | re.DOTALL)
    except re.error:
        return re.compile(".*", re.DOTALL)


def _wild(text: str) -> bool:
    return any(c in text for c in "*?[")


def _folders(cwd: str, folder: str, end: float) -> list[str]:
    """The folders a path names, its own wildcards filled in. TooMany when some were not seen."""
    places = [cwd]
    if os.path.isabs(folder):
        drive, tail = os.path.splitdrive(folder)
        places, folder = [drive + "/"], tail
    for part in (p for p in folder.split("/") if p):
        if not _wild(part):
            places = [os.path.join(p, part) for p in places]
            continue
        match = _matcher(part)
        above, places = places, []
        for p in above:
            places += [e.path for e in _entries(p) if e.is_dir() and match.fullmatch(e.name)]
            if one_look.over(end) or len(places) > _MAX_FOLDERS:
                raise one_look.TooMany
    return [p for p in places if os.path.isdir(p)]


def _entries(folder: str) -> list:
    try:
        with os.scandir(folder) as found:
            names = [e for _, e in zip(range(_MAX_NAMES + 1), found, strict=False)]
    except OSError:
        return []
    if len(names) > _MAX_NAMES:
        raise one_look.TooMany
    return names


def _secrets(folder: str, below: bool, end: float) -> Iterator[str]:
    """The secrets files in a folder, and below it. The folder itself is looked through or it is
    TooMany; below it the limit is only an end, as in handed_on._below: a recursive search of a big
    project would always be refused."""
    waiting, looked = [folder], 0
    while waiting:
        if looked >= _MAX_FOLDERS or one_look.over(end):
            if looked:
                return
            raise one_look.TooMany
        here = waiting.pop(0)
        looked += 1
        try:
            names = _entries(here)
        except one_look.TooMany:
            if looked == 1:
                raise
            continue
        for e in names:
            try:
                if e.is_dir(follow_symlinks=False):
                    if below and e.name not in NOISE_DIRS:
                        waiting.append(e.path)
                elif e.is_file() and (
                    is_secret_path(e.name)
                    or (e.is_symlink() and is_secret_path(os.path.realpath(e.path)))
                ):
                    yield e.path
            except OSError:
                continue


def _found(cwd: str, spec: str, narrowed: list[str], below: bool) -> Optional[str]:
    """The secrets file that `spec` takes in, shown from `cwd`, or None."""
    path = os.path.expanduser(_HERE.sub(lambda _: cwd, spec)).replace("\\", "/")
    folder, _, name = path.rpartition("/")
    if path.startswith("/") and not folder:
        folder = "/"
    if not _wild(name):
        if name in ("", ".", "..") or os.path.isdir(os.path.join(cwd, path)):
            folder, name = path, "*"
        elif not below:
            return None  # one file by its name: the other checks judge it
    match, narrow = _matcher(name), [_matcher(n) for n in narrowed]
    end = one_look.until(0.5)
    for place in _folders(cwd, folder, end):
        for secret in _secrets(place, below, end):
            names = [os.path.basename(secret)]
            names += [s for s in [_short_name(secret)] if s]
            if any(match.fullmatch(n) for n in names) and (
                not narrow or any(m.fullmatch(n) for m in narrow for n in names)
            ):
                return os.path.relpath(secret, cwd)
    return None


def _judge(text: str, cwd: str, ps: bool, nesting: int) -> Optional[tuple[str, str]]:
    if nesting > _MAX_NESTING:
        return None
    text = _with_values(text, ps)
    commands = _split(text, ps)
    for cmd in commands:
        _read(cmd, ps)
    _mark_lists(commands)
    stack = []
    for at, cmd in enumerate(commands):
        before = commands[at - 1] if at and commands[at - 1].statement == cmd.statement else None
        for inner, inner_ps in _shell_inside(cmd, before, ps):
            # A list of names made inside (`'dir /b'`) goes to the commands around it.
            found = _judge(inner, cwd, inner_ps, nesting + 1) or _list_inside(
                inner, inner_ps, cmd, commands, cwd
            )
            if found:
                return found
        if cmd.name in _CDS:
            target = next((w for w in _words(cmd.rest, ps) if not re.match(r"/[dD]$|-", w)), "")
            moved = os.path.join(cwd, os.path.expanduser(target.replace("\\", "/")))
            if target and os.path.isdir(moved):
                stack.append(cwd)
                cwd = os.path.realpath(moved)
            continue
        if cmd.name in ("popd", "pop-location") and stack:
            cwd = stack.pop()
            continue
        found = _forfiles(cmd, cwd) if cmd.name == "forfiles" else _takes(cmd, commands, cwd, ps)
        if found:
            return found
    return None


def _with_values(text: str, ps: bool) -> str:
    """A pattern the command puts in a variable first, written where the variable is used."""
    pattern = (
        r"\$(\w+)\s*=\s*(['\"])([^'\"]*[*?\[][^'\"]*)\2"
        if ps
        else (r"\bset\s+\"?(\w+)(=)([^&|\"\r\n]*[*?\[][^&|\"\r\n]*)")
    )
    for m in re.finditer(pattern, text, re.IGNORECASE):
        name, value = re.escape(m.group(1)), m.group(3).strip()
        use = rf"\$\{{?{name}\b\}}?(?!\s*=)" if ps else rf"%{name}%|!{name}!"
        text = re.sub(use, lambda _, v=value: v, text, flags=re.IGNORECASE)
    return text


def _mark_lists(commands: list[_Command]) -> None:
    for cmd, inside in zip(commands, commands[1:], strict=False):
        if cmd.name != "for" or inside.depth <= cmd.depth:
            continue
        m = re.match(r"/r(?:\s+(?!%)(\"[^\"]*\"|\S+))?", cmd.rest, re.IGNORECASE)
        inside.listed = True
        inside.below = bool(m)
        inside.folder = (m.group(1) or ".").strip('"') if m else "."


def _list_inside(inner: str, ps: bool, cmd: _Command, commands: list[_Command], cwd: str):
    parts = _split(inner, ps)
    for part in parts:
        _read(part, ps)
    if not _handed_on(cmd, commands):
        return None
    for part in parts:
        if part.name in _LISTERS:
            found = _first(part, cwd, ps)
            if found:
                return found
    return None


def _first(cmd: _Command, cwd: str, ps: bool) -> Optional[tuple[str, str]]:
    specs, narrowed, below = _specs(cmd, ps)
    if not specs and cmd.name in _LISTERS:
        specs = ["*"]
    where = os.path.join(cwd, cmd.folder.replace("\\", "/")) if cmd.folder != "." else cwd
    for spec in specs:
        found = _found(where, spec, narrowed, below)
        if found:
            return (spec if _wild(spec) else cmd.name), found
    return None


def _takes(cmd: _Command, commands: list[_Command], cwd: str, ps: bool):
    if cmd.listed or cmd.name in _LISTERS:
        return _first(cmd, cwd, ps) if _handed_on(cmd, commands) else None
    name = cmd.name
    if name in _OPAQUE or name in _SH or name in _PS or name in ("cmd", "for", "robocopy", ""):
        return None
    if name[:1] in "$[%'\"-" or _NUMBER.fullmatch(name):
        return None
    if re.fullmatch(r"[a-z]+-[a-z]+", name) and ps and not _FILE_CMDLET.fullmatch(name):
        return None
    specs, narrowed, below = _specs(cmd, ps)
    # cmd's copy and del take a folder's name for everything in it (`copy . all.txt`).
    whole_folder = not ps and name in ("copy", "del", "erase")
    specs = [s for s in specs if _wild(s) or below or whole_folder]
    for spec in specs:
        found = _found(cwd, spec, narrowed, below)
        if found:
            return (spec if _wild(spec) else name), found
    return None


def _forfiles(cmd: _Command, cwd: str) -> Optional[tuple[str, str]]:
    """forfiles runs its /c for each name of /m (every name without it) in /p."""
    given = {
        m.group(1).lower(): _bare(m.group(2), False)
        for m in re.finditer(r"/([pmc])\s+(\"[^\"]*\"|\S+)", cmd.rest, re.IGNORECASE)
    }
    inner = _cmd_text(given.get("c", "")) or given.get("c", "")
    parts = _split(inner, False)
    for part in parts:
        _read(part, False)
        part.depth = 1
    if not any(_opens(p, cmd) for p in parts):
        return None
    where = os.path.join(cwd, given.get("p", ".").replace("\\", "/"))
    found = _found(where, given.get("m", "*"), [], _switch(_words(cmd.rest, False), "s"))
    return ("forfiles", found) if found else None
