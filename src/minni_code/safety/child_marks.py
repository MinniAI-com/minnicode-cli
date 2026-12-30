"""Whether a child agent's command would start a MinniCode that is not held to the child's rules.

A MinniCode that a child's command starts is a child too, by the marks in its environment
(core/child_agent.marks). So a child may start only a plain `minnicode ...`. Refused: a command that
names one of the marks, one that empties or rebuilds the environment around a program that is
MinniCode or may be, and one that gives MinniCode's name to a program not known to only search,
print or hand its own environment on (a terminal server, a scheduler, a container and another
computer do not). A program that only searches or prints may have a mark's name.
"""

from __future__ import annotations

import os
import re
import shutil

from minni_code.tools import copies, handed_on, shell
from minni_code.tools.command_parts import (
    ASSIGNED,
    CODE,
    FINDS,
    RUNS_TEXT,
    UNKNOWN,
    XARGS,
    Reader,
)
from minni_code.tools.handed_on import SHELLS, Word
from minni_code.tools.shell_text import BETWEEN, CLOSES, OPENS, Command

_MARK = re.compile(r"(?i:MINNI_[A-Z]+_(?:CHILD|TOOLS|OUTSIDE)\b)|MINNI_[A-Z_]*[*?\0]")
_MINNICODE = re.compile(r"minni_?code(?![\w/\\-]*[/\\.](?!exe\b))", re.IGNORECASE)
_MAY_NAME_ONE = shell.READERS | frozenset(
    "ack ag awk black diff egrep fgrep git jq pytest ruff sed sort uniq zgrep".split()
)
# What may run in an emptied environment: programs that are not MinniCode and run no script by name.
_KNOWN = _MAY_NAME_ONE | frozenset(
    "cargo cc clang cmake docker g++ gcc go gradle java javac lsof make mvn netstat ninja npm npx "
    "pgrep pnpm printenv printf ps psql ss tsc yarn".split()
)
_TAKE_AWAY = frozenset("unset export declare typeset local readonly".split())
_SET = frozenset("read mapfile readarray getopts eval".split())
_AS_ANOTHER = frozenset("sudo doas su".split())  # what they start has an environment of its own
# So does what these have another program start.
_ELSEWHERE = _AS_ANOTHER | frozenset(
    "at batch crontab docker launchctl open osascript podman screen ssh systemd-run tmux".split()
)
_WINDOWS_SHELLS = frozenset("cmd powershell pwsh".split())
# What MinniCode's name may be given to: these start nothing, or what they start is a child too.
_KEEPS = (_KNOWN | SHELLS | FINDS | XARGS | RUNS_TEXT | _TAKE_AWAY | _SET | _WINDOWS_SHELLS).union(
    (
        # the shell's own, and files
        ". : [ [[ alias basename bg break bunzip2 bzip2 cal chflags chgrp chmod chown cksum "
        "clear cmp codesign column comm command continue cp cut date dd df diff3 dirname ditto "
        "du exec exit expr false fg fold gunzip gzip hash help iconv install jobs join kill "
        "killall less let ln locate look md5 md5sum mdfind mdls mkdir mktemp mv nl nm od otool "
        "paste patch pkill pushd pwd readlink realpath return rev rm rmdir rsync scp sdiff seq "
        "set sha1sum sha256sum sha512sum shasum shift shopt shred shuf sleep source split "
        "strings strip sum sync tac tar tee test touch tput tr trash true truncate type ulimit "
        "umask unalias uname unlink unxz unzip vared wait whereis whoami xxd xz yes zcat zip "
        "zstd "
        # programs that run others in their own environment
        "arch caffeinate chronic chrt concurrently cross-env direnv dotenv entr env expect "
        "flock gtimeout hyperfine ionice nice nohup parallel rlwrap script setsid stdbuf strace "
        "time timeout unbuffer valgrind winpty xcrun "
        # building, checking and packing
        "bandit bazel biome bundle cloc codespell composer conda coverage curl deptry dotnet "
        "electron electron-builder eslint fd flake8 gh gmake gradlew hatch hugo isort jest just "
        "lerna lint-imports meson mise mkdocs mocha mypy next nodemon nox nx pdm pip pip3 "
        "pipenv pipx playwright poetry pre-commit prettier pyinstaller pylint pyright radon "
        "rake rollup rspec rustc semgrep sphinx-build sqlite3 swift swiftc task tokei tox "
        "ts-node tsx turbo twine uv uvx vite vitest vulture webpack wget xcodebuild yamllint "
        # Windows
        "attrib call chdir clip cls copy del erase fc findstr for icacls if md move msbuild py "
        "rd rem ren robocopy setlocal start taskkill tasklist title ver where xcopy "
    ).split()
)
_CMDLETS = re.compile(
    r"(?:add|clear|compare|convert\w*|copy|export|foreach|format|get|group|import|join|measure|move|"
    r"new|out|read|remove|rename|resolve|select|set|sort|split|start|stop|tee|test|where|write)-"
    r"(?:item|itemproperty|childitem|content|path|location|object|host|output|string|error|warning|"
    r"verbose|json|csv|filehash|command|process|date|archive|variable|module|help|alias|null|file)",
    re.IGNORECASE,
)
# Of docker's and podman's: they start nothing in a container.
_CONTAINER_QUIET = frozenset(
    "build buildx images info inspect kill logs ps pull push rm rmi stop tag version".split()
)
# Of two Windows programs: what only looks at a file.
_ONLY_CHECKS = {
    "certutil": re.compile(r"[-/]hashfile", re.IGNORECASE),
    "signtool": re.compile(r"verify", re.IGNORECASE),
}
_STARTS = re.compile(
    r"subprocess|child_process|popen|spawn|\bexec(?:[lv]?p?e?|File|Sync|FileSync)\b|\bsystem\s*\(|"
    r"\bsystem\s+[\"'$%]|\bpty\b|open3|proc_open|shell_exec|passthru|%x|\bqx\b|Deno\.Command|"
    r"`[^`\n]*minni_?code",
    re.IGNORECASE,
)
_IN_PROCESS = re.compile(r"__main__|run_module|run_path|\bmain\s*\(")
_ENVIRONMENT = re.compile(r"\benv|environ|unsetenv|putenv|clearenv", re.IGNORECASE)
_POWERSHELL = re.compile(
    r"\benv:(?s:.*)\b(?:(?:remove|clear|set|rename)-item|ri|rm|del|cli|si)\b|"
    r"\b(?:(?:remove|clear|set|rename)-item|ri|rm|del|cli|si)\b(?s:.*)\benv:|"
    r"\b(?:start-process|saps|start)\b(?s:.*)\s-(?:UseN|En|Cr)",
    re.IGNORECASE,
)


# A mark's name set or taken away, or an emptied environment with MinniCode's name behind it,
# wherever it stands in the command: in a variable, an alias, a script that is written, a setting.
# What is not known to only look (_only_looks) is refused by it, whatever is read above.
_PLAINLY = re.compile(
    r"(?:(?<!\S)-u\s*|--unset[=\s]|unset\s+(?:-\w+\s+|\w+\s+)*|env:\\?)MINNI_[A-Z]+_"
    r"(?:CHILD|TOOLS|OUTSIDE)\b|MINNI_[A-Z]+_(?:CHILD|TOOLS|OUTSIDE)\s*="
    r"|env\s+(?:-i|-|--ignore-environment)\s.*minni",
    re.IGNORECASE,
)
# A quoted path with a drive and a space in it, and nothing cmd or PowerShell would fill in.
_QUOTED_FOLDER = re.compile(
    r"""["]([^"%!$`^&|<>\r\n]*[A-Za-z]:[\\/][^"%!$`^&|<>\r\n]* [^"%!$`^&|<>\r\n]*)["]"""
)
_GREPS = frozenset("grep egrep fgrep zgrep".split())
_PRINTS = _GREPS | frozenset(": cat cd cut echo false head jq ls nl printf tail tr true wc".split())
# These start or write something with an option, so each word of theirs has to be known.
_OPTIONS = {
    "rg": re.compile(r"--(?:pre|host)"),
    "sort": re.compile(r"-(?!-)\w*[oT]|--[cot]"),
    "sed": re.compile(r"-(?!n$)"),
    "find": re.compile(r"-(?:delete|f)"),
    "git": re.compile(r"-(?!-)\w*O|--(?:op|ou|ext|text)"),
}
_SED_PRINTS = re.compile(r"(?:\d+|\$|/[^/]*/)(?:,(?:\d+|\$|/[^/]*/))?p")
_GIT_LOOKS = frozenset("blame diff grep log show status".split())


def taken_off(command: str) -> bool:
    texts = _on_windows(command) if os.name == "nt" else {command}
    if any(map(_taken_off, texts)):
        return True
    return any(map(_PLAINLY.search, texts)) and not all(map(_only_looks, texts))


def _on_windows(command: str) -> set[str]:
    """The ways cmd and PowerShell may read it. Without its quotes a folder with a space in it falls
    in two, so one that is there stands for itself first. A `'` quotes nothing in cmd: `echo it's &
    set NAME=& ...` is three commands there."""
    folders = _QUOTED_FOLDER.sub(_a_folder, command)
    texts = {command, shell.flatten(folders)}
    named = _MARK.search(command) or _PLAINLY.search(command)
    if "'" in command and named and re.search(r"[&|\n]", command):  # else it is one command
        texts.add(shell.flatten(folders).replace("'", " "))
    return texts


def _a_folder(m: re.Match) -> str:
    before, quoted = m.string[: m.start()], m.group(1)
    given = re.search(r"[^\s&|;({]\s*$", before)  # to a program, and no program itself
    sure = given and before.count('"') % 2 == 0 and not re.search("['`^]", before)
    if sure and _MINNICODE.search(quoted) and not _names_it(quoted):
        return "a-folder"
    return m.group()


def _only_looks(command: str) -> bool:
    """Every program in the command only searches, or prints to the screen."""
    if ">(" in command or re.search(r"\$\{(?!\w+\})", command):
        return False
    reader = Reader(command, os.getcwd())
    if reader.lost or reader.function:
        return False
    for words in reader.written:
        while words and words[0].text in OPENS | CLOSES | BETWEEN:
            words = [] if words[0].text in ("for", "select", "case") else words[1:]
        if words and handed_on._program(words[0]) not in {*_PRINTS, *_OPTIONS, *XARGS}:
            return False  # a variable that is set, and env or nohup before a program, too
    return all(map(_looks, reader.parts))


def _looks(part) -> bool:
    texts, program = [a.text for a in part.args], part.program
    path = part.words[0].text if part.words else ""
    if part.targets or part.command.writes or ("/" in path and path != f"/usr/bin/{program}"):
        return False
    if program in XARGS:  # what it hands on could be an option
        return all(p.program in _PRINTS for p in part.inner)
    if program in _PRINTS:
        return not (program == "printf" and "-v" in texts)
    if program not in _OPTIONS or any(UNKNOWN in t for t in texts):
        return False
    if program == "git":
        texts = texts[1:] if texts[:1] == ["--no-pager"] else texts
        if texts[:1] and texts[0] not in _GIT_LOOKS:
            return False
    if program == "sed" and not (
        texts[:1] == ["-n"] and _SED_PRINTS.fullmatch("".join(texts[1:2]))
    ):
        return False
    return not any(map(_OPTIONS[program].match, texts))


def _taken_off(command: str) -> bool:
    reader = Reader(command, os.getcwd())
    for words in list(reader.written):
        _follow(reader, words)
    starts = [_Start(words[at:]) for words in reader.written for at in _beginnings(words)]
    if reader.lost or any(s.names_a_mark for s in starts) or any(map(_script, reader.parts)):
        return True
    if any(s.emptied and (s.minnicode or s.may_be) for s in starts):
        return True
    minnicode = any(s.minnicode for s in starts)
    if minnicode and _POWERSHELL.search(command):
        return True
    unknown = any(s.unknown for s in starts)
    if any((s.changed and minnicode) or (s.removed and (minnicode or unknown)) for s in starts):
        return True
    return _handed_on(reader, starts)


def _handed_on(reader: Reader, starts: list) -> bool:
    """MinniCode is named to a program that may start it, and not as this child: in its words, in
    what it is fed, or somewhere in the command when what it gets cannot be told."""
    for part in reader.parts:
        if not _keeps(part.words) and any(map(_MINNICODE.search, part.given)):
            return True
    named = any(s.minnicode and s.program not in handed_on._CD for s in starts)
    fed = "|" in reader.command or "<" in reader.command
    return any(
        s.hands_over or (named and s.program in _ELSEWHERE and not s.keeps and (fed or s.untold))
        for s in starts
    )


def _follow(reader: Reader, words: list) -> None:
    """What the reader does not go into: a shell or an interpreter that another program starts
    (`uv run sh -c ...`), and cmd's and PowerShell's own command."""
    names = [handed_on._program(w).lower() for w in words]
    if names[:1] and _may_name_one(names[0]):
        return
    for n, name in enumerate(names):
        if name in _WINDOWS_SHELLS:
            text = " ".join(w.text for w in words[n + 1 :])
            if found := re.search(r"(?:^|\s)(?:/[ck]|-c\w*)\s+(?s:(.*))", text, re.IGNORECASE):
                reader.go(found.group(1).strip("\"' "), (None,), 1, True)
        elif n and (name in SHELLS or CODE.fullmatch(name)):
            reader.part(words[n:], (None,), Command(), 1, True, None)


def _may_name_one(program: str) -> bool:
    """It only searches or prints. PowerShell's own are written in any case: Select-String."""
    return program in _MAY_NAME_ONE or bool(
        _CMDLETS.fullmatch(program) and program.lower() in _MAY_NAME_ONE
    )


def _keeps(words: list) -> bool:
    """The program is MinniCode itself, or known to only search, print or hand its own environment
    on to what it starts."""
    if not words or _MINNICODE.search(words[0].text):
        return True
    name = re.sub(r"\.(?:cmd|bat)$", "", handed_on._program(words[0]).lower())
    if name in ("docker", "podman"):
        first = next((w.text for w in words[1:] if w.text[:1] != "-"), "")
        return first in _CONTAINER_QUIET
    if name in _ONLY_CHECKS:
        return bool(_ONLY_CHECKS[name].fullmatch("".join(w.text for w in words[1:2])))
    if name == "osascript":
        return False
    unnumbered = re.sub(r"[-\d.]+$", "", name)  # pip3.12, clang-18
    known = name in _KEEPS or unnumbered in _KEEPS
    return bool(known or CODE.fullmatch(name) or _CMDLETS.fullmatch(name))


def _beginnings(words: list) -> list:
    """Where a command begins in these words: at the first, and at an env, or a program that starts
    others elsewhere, that the first word's program is handed (`setsid env -i minnicode`)."""
    names = [handed_on._program(w) for w in words]
    if names[:1] and _may_name_one(names[0]):
        return [0]
    return [0] + [n for n, name in enumerate(names) if n and name in _ELSEWHERE | {"env", "exec"}]


class _Start:
    """One command as it is written: what stands before its program does something to the
    environment, or the program does."""

    def __init__(self, words: list):
        listed = False  # `for d in ...`: words, and no program
        while words and words[0].text in OPENS | CLOSES | BETWEEN:
            listed |= words[0].text in ("for", "select", "case")
            words = words[1:]
        # `env -i`; a name nobody can tell is set; one is taken away
        self.emptied = self.changed = self.removed = False
        written = [w.text for w in words]
        words = self._program(words)
        texts = [w.text for w in words]
        program = handed_on._program(words[0]) if words else ""
        module = program.startswith("python") and texts[1:2] == ["-m"]
        only_names = _may_name_one(program) or module or (program == "printf" and "-v" not in texts)
        before = written[: len(written) - len(texts)]
        if program in XARGS:  # and what it hands on is only searched for
            _, inner = handed_on._after_options(words[1:], "nPILsdEaJRS", handed_on._XARGS_LONG)
            only_names = bool(inner) and handed_on._program(inner[0]) in _GREPS
            before = written[: len(written) - len(inner)]
        self.names_a_mark = any(map(_MARK.search, before if only_names else written + texts))
        self.minnicode = any(map(_MINNICODE.search, written + texts))
        self.unknown = bool(words) and (UNKNOWN in program or words[0].wild)
        self.may_be = bool(words) and _may_be(words)
        self.program, self.keeps = program, listed or _keeps(words)
        given = texts[1:] + (before if program in _ELSEWHERE else [])
        self.hands_over = not self.keeps and any(map(_names_it, given))
        self.untold = any(UNKNOWN in t for t in texts[1:])
        names = [t.partition("=")[0] for t in texts[1:]]
        if any(UNKNOWN in n for n in names):
            away = program == "unset" or any(re.match(r"-\w*n|\+\w*x", n) for n in names)
            self.removed |= program in _TAKE_AWAY and away
            self.changed |= program in _TAKE_AWAY | _SET or (program == "printf" and "-v" in texts)

    def _program(self, words: list) -> list:
        """The words from the program on, past NAME= and the programs that start another."""
        while words:
            name = handed_on._program(words[0])
            if ASSIGNED.match(words[0].text):
                words = words[1:]
            elif name == "env":
                words = self._env(words[1:])
            elif name == "exec":
                options, words = handed_on._after_options(words[1:], "a")
                self.emptied |= "c" in options
            elif name in _AS_ANOTHER:
                self.emptied = True
                words = [w for w in words[1:] if w.text[:1] != "-"]
            elif name in handed_on._WRAPPERS:
                words = words[1:]
                while words and re.match(r"-|\d", words[0].text):
                    words = words[1:]
            else:
                break
        return words

    def _env(self, words: list) -> list:
        """What env starts, and what it does first. An option may be cut short, and one that takes
        a value may have it in the same word."""
        while words:
            word, words = words[0], words[1:]
            text = word.text
            if ASSIGNED.match(text):
                continue
            if text[:1] != "-":
                self.changed |= text[:1] == UNKNOWN
                return [word, *words]
            option, value = text[2:3], None
            if text.startswith("--"):
                value = text.partition("=")[2] if "=" in text else None
            else:
                found = re.match(r"-([^uSCPa]*)([uSCPa]?)(.*)", text, re.DOTALL)
                self.emptied |= text == "-" or "i" in found.group(1)
                option, value = found.group(2).lower(), found.group(3) or None
            self.emptied |= text.startswith("--i")
            if option and option in "uscpa":
                if value is None:
                    value, words = (words[0].text if words else ""), words[1:]
                self.removed |= option == "u" and UNKNOWN in value
                if option == "s":
                    split = [Word(t, UNKNOWN not in t, "*" in t, []) for t in value.split()]
                    words = split + words
        return words


def _names_it(text: str) -> bool:
    """MinniCode, and not a folder of that name (`docker run -v /work/minnicode:/app`)."""
    pieces = []
    for piece in re.split("[=,]", text):
        drive, rest = os.path.splitdrive(piece)  # Windows: the colon of `D:` parts nothing
        first, *others = rest.split(":")
        pieces += [drive + first, *others]
    return any(
        # Windows starts minnicode.exe by the name of a folder beside it, too
        not (os.path.isabs(p) and os.path.isdir(p)) or shutil.which(p)
        for p in pieces
        if _MINNICODE.search(p)
    )


def _may_be(words: list) -> bool:
    """The program may be a MinniCode. A shell's own command is read, a script's file is not."""
    program = handed_on._program(words[0])
    if program in SHELLS and (lines := copies._lines([w.text for w in words])):
        parts = [p for line in lines for p in Reader(line, os.getcwd()).parts]
        return any(p.words and _may_be(p.words) for p in parts)
    own = "/" in words[0].text and not words[0].text.startswith(("/usr/", "/bin/", "/sbin/"))
    return UNKNOWN in program or words[0].wild or own or program not in _KNOWN


def _script(part) -> bool:
    """An interpreter is given a script that names a mark, that names MinniCode and starts a
    program, or that runs MinniCode in its own process with something to say about the
    environment."""
    if not CODE.fullmatch(part.program) or [a.text for a in part.args[:1]] == ["-m"]:
        return False
    code = "\n".join([a.text for a in part.args] + part.given)
    starts = _MINNICODE.search(code) and _STARTS.search(code)
    runs = _ENVIRONMENT.search(code) and _IN_PROCESS.search(code) and re.search("minni_code", code)
    return bool(_MARK.search(code) or starts or runs)
