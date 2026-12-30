"""Commands that write into the system's Python as administrator, or save a setting that turns
off its guard (PEP 668), judged on the text before anything runs. Each command is read as the shell
splits it, so text that only mentions one (a grep, an echo into a doc) is not one.

Not seen: what a script does, a command built while it runs ("$(...)" in quotes, python -c), a
setting that is saved already."""

from __future__ import annotations

import os
import re

from minni_code.tools import shell

_ADMIN = frozenset({"sudo", "doas"})
# Options of sudo and doas that take the next word as their value.
_ADMIN_LETTERS = "ughpCTRDUrta"
_ADMIN_NAMES = frozenset(
    "--user --group --host --prompt --chdir --chroot --close-from --role --type --other-user "
    "--command-timeout --auth-type".split()
)
_WRAPPERS = frozenset("env command time nice nohup exec builtin xargs".split())
_WRAPPER_LETTERS = {"env": "uCP", "nice": "n", "time": "fo", "exec": "a", "xargs": "IiLnPsdEa"}
_KEYWORDS = frozenset({"{", "!", "then", "do", "else", "elif", "if", "while", "until"})
_ASSIGNMENT = re.compile(r"[A-Za-z_]\w*\+?=")
_SHELL_FLAG = re.compile(r"-[A-Za-z]*c[A-Za-z]*")

_PIP = re.compile(r"pip(?:3(?:\.\d+)?)?")
_PYTHON = re.compile(r"python[\d.]*|py|pypy[\d.]*")
_PIP_COMMANDS = frozenset(
    "install download uninstall freeze inspect list show check config search cache index wheel "
    "hash completion debug help lock".split()
)
# A folder that says it is an environment: .venv, venv, my-env, envs, virtualenvs, $VIRTUAL_ENV.
_ENV_FOLDER = re.compile(r"(?:^|[._-])v?envs?(?:$|[._}-]|\d)|virtualenv", re.IGNORECASE)
_UV_SYSTEM = re.compile(
    r"\bUV_(?:PIP_)?SYSTEM_PYTHON[\"'}]*(?:\s*[=,]\s*|\s+)[\"']?(?:(?:1|true|t|yes|y|on)\b|\$)",
    re.IGNORECASE,
)
_OFF = frozenset({"0", "false", "f", "no", "n", "off", ""})

# The same setting in a file: uv has no command that saves it (docs.astral.sh/uv, settings: [pip]
# in uv.toml, [tool.uv.pip] in pyproject.toml), so it is saved by writing the file.
_SAVED = re.compile(
    r"(?<!no-)break[-_]system[-_]packages[\"']?\s*=\s*[\"']?(?:1|true|t|yes|y|on)\b", re.IGNORECASE
)
_SETTINGS_FILE = re.compile(r"(?:^|[\\/])(?:uv\.toml|pyproject\.toml|pip\.conf|pip\.ini)$", re.I)
_WRITES_SETTINGS = re.compile(
    r"\b(?:tee|sed\s[^|;&]*-i|perl\s[^|;&]*-\w*i|set-content|add-content|out-file)\b"
    r"[^|;&]*\b(?:uv\.toml|pyproject\.toml|pip\.conf|pip\.ini)\b",
    re.IGNORECASE,
)


def saves_setting(path, text) -> bool:
    """Whether writing `text` to `path` turns the guard off in pip's or uv's saved settings."""
    return bool(_SETTINGS_FILE.search(str(path or "")) and _SAVED.search(str(text or "")))


def command_reaches(command: str) -> bool:
    """Whether a command installs into the system's Python as administrator, or turns off its
    guard for good."""
    if _SAVED.search(command) and (
        _WRITES_SETTINGS.search(command)
        or any(
            _SETTINGS_FILE.search(m.group(1).strip("\"'"))
            for m in shell._REDIRECT.finditer(command)
        )
    ):
        return True
    uv_system = bool(_UV_SYSTEM.search(command))
    return any(
        _turns_guard_off(words) or (admin and _installs(words, uv_system))
        for words, admin in _ran(command)
    )


def _name(word: str) -> str:
    name = word.replace("\\", "/").rsplit("/", 1)[-1].lower()
    return name[:-4] if name.endswith(".exe") else name


def _after_options(words: list[str], letters: str, names=frozenset()) -> list[str]:
    """`words` past the options at their start, each with its value."""
    i = 0
    while i < len(words) and words[i].startswith("-") and words[i] != "-":
        word = words[i]
        i += 1
        if word == "--":
            break
        if word.startswith("--"):
            i += word in names
            continue
        for at, letter in enumerate(word[1:], 2):
            if letter in letters:
                i += at == len(word)  # -u root; -uroot holds its own value
                break
    return words[i:]


def _ran(text: str, admin: bool = False, nesting: int = 0):
    """Each command a text runs, as its words from the program on, and whether it runs as
    administrator: past sudo, env and settings, and inside sh -c."""
    for words in shell._commands(text):
        as_admin = admin
        while words:
            name = _name(words[0])
            if _ASSIGNMENT.match(words[0]) or name in _KEYWORDS:
                words = words[1:]
            elif name in _ADMIN:
                as_admin = True
                words = _after_options(words[1:], _ADMIN_LETTERS, _ADMIN_NAMES)
            elif name in _WRAPPERS:
                words = _after_options(words[1:], _WRAPPER_LETTERS.get(name, ""), {"--unset"})
                if name == "nice" and words and words[0].isdigit():
                    words = words[1:]
            else:
                break
        if not words:
            continue
        yield words, as_admin
        if nesting < shell._MAX_NESTING:
            for inner in _inner(_name(words[0]), words[1:]):
                yield from _ran(inner, as_admin, nesting + 1)


def _inner(name: str, args: list[str]) -> list[str]:
    """The command text a shell is given to run."""
    if name == "eval":
        return [" ".join(args)]
    if name in shell._SHELLS:
        for i, arg in enumerate(args):
            if _SHELL_FLAG.fullmatch(arg):
                return _after_options(args[i + 1 :], "o")[:1]
    if name in shell._WINDOWS_SHELLS:
        for i, arg in enumerate(args):
            if shell._COMMAND_FLAG.fullmatch(arg):
                return [" ".join(args[i + 1 :])]
    return []


def _pip_args(words: list[str]):
    """What pip is given when the command is pip, by its own name or as python -m pip."""
    name, args = _name(words[0]), words[1:]
    if _PIP.fullmatch(name):
        return args
    if _PYTHON.fullmatch(name):
        for i, arg in enumerate(args):
            if arg == "-mpip":
                return args[i + 1 :]
            if re.fullmatch(r"-[A-Za-z]*m", arg):
                return args[i + 2 :] if args[i + 1 : i + 2] == ["pip"] else None
            if not arg.startswith("-") and args[i - 1 : i] not in (["-W"], ["-X"]):
                return None  # a script: what follows is its own
    return None


def _subcommand(args: list[str]) -> tuple[str, list[str]]:
    for i, arg in enumerate(args):
        if arg in _PIP_COMMANDS:
            return arg, args[i + 1 :]
    return "", []


def _turns_guard_off(words: list[str]) -> bool:
    """pip config set <section>.break-system-packages <on>, as pip reads the name."""
    command, args = _subcommand(_pip_args(words) or [])
    if command != "config" or "set" not in args:
        return False
    given = [a for a in args[args.index("set") + 1 :] if not a.startswith("-")]
    key = given[0].lower().replace("_", "-") if given else ""
    if key.partition(".")[2].removeprefix("--") != "break-system-packages":
        return False
    return len(given) > 1 and given[1].strip().lower() not in _OFF


def _installs(words: list[str], uv_system: bool) -> bool:
    """An install into the system's Python: pip outside an environment named by its path, or uv
    pip told to use the system's Python."""
    if _name(words[0]) == "uv":
        args = words[1:]
        rest = args[args.index("pip") + 1 :] if "pip" in args else []
        return "install" in rest and (uv_system or "--system" in rest)
    return _subcommand(_pip_args(words) or [])[0] == "install" and not _in_environment(words[0])


def _in_environment(program: str) -> bool:
    """Whether a program's path is inside a Python environment: a relative path (the project's
    own), a folder named like one, or a folder that holds one."""
    path = program.replace("\\", "/")
    folder = path.rpartition("/")[0]
    if not folder:
        return False
    parts = folder.split("/")
    if any(_ENV_FOLDER.search(p) for p in parts):
        return True
    if not path.startswith(("/", "~", "$")) and ":" not in parts[0] and ".." not in parts:
        return True
    top = os.path.dirname(os.path.expanduser(folder))
    return os.path.isfile(os.path.join(top, "pyvenv.cfg"))
