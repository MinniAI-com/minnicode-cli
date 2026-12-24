"""A server from the person's own settings, started in a project someone else made.

`npx some-server` runs the copy in the project's node_modules when there is one, takes the
project's .npmrc for its registry, and puts the project's node_modules/.bin first on PATH, `node`
included. `python -m some_server` looks for the module in the current folder first. The person
named a server, not whatever the project ships under its name, and it is started with that
server's own tokens. So the package is found without the project, and the server still runs in the
project's folder, which many need.

A server that names a file in the project (`npx ./tools/server`) is started as written."""

import os
import re
import sys
from pathlib import Path

from minni_code.mcp.client import McpError

_PYTHON = re.compile(r"(python|pypy)[\d.]*w?|py")
# Options of the Python command that take their value as the next word.
_PYTHON_VALUE = {"-W", "-X", "--check-hash-based-pycs"}
# python -m, without the current folder on the module path. Written for every Python: the
# variable that does this (PYTHONSAFEPATH) is 3.11's, and the server's own children inherit it.
_RUN_MODULE = (
    "import sys; sys.path[:] = [p for p in sys.path if p]; from runpy import run_module; "
    'del sys.argv[0]; run_module(sys.argv[0], run_name="__main__", alter_sys=True)'
)
_PROJECT = "MINNICODE_MCP_PROJECT"
_SHELL = (
    f'#!/bin/sh\ncd "${_PROJECT}" || exit 1\nINIT_CWD=$PWD\nexport INIT_CWD\nexec /bin/sh "$@"\n'
)
SHIPS_IT = (
    "MCP server {name} not started: this project ships its own {found}, which {runner} would run "
    "instead of yours. Remove it, or name the server's program by its full path in the MCP "
    "settings."
)


def _program(word: str) -> str:
    base = re.split(r"[\\/]", word.strip())[-1].lower()
    return re.sub(r"\.(exe|cmd|bat|ps1)$", "", base)


def _package(args: list[str]) -> str:
    """The package npx or bunx is asked for: its first word that is not an option."""
    for at, word in enumerate(args):
        if word in ("-p", "--package"):
            return args[at + 1] if at + 1 < len(args) else ""
        if word.startswith("--package="):
            return word.partition("=")[2]
        if not word.startswith("-"):
            return word
    return ""


def _is_path(package: str) -> bool:
    return package.startswith((".", "/", "~", "file:")) or os.path.isabs(package)


def _shipped(root: str, name: str) -> str:
    """The project's own program of this name, in its node_modules/.bin or a parent's."""
    for folder in (Path(root), *Path(root).parents):
        bin_dir = folder / "node_modules" / ".bin"
        for ext in ("", ".exe", ".cmd", ".bat", ".ps1", ".bunx"):
            if os.path.lexists(bin_dir / (name + ext)):
                return str(bin_dir / (name + ext))
    return ""


def _outside() -> Path:
    """An empty folder in MinniCode's home, where npx looks for a local copy and finds none."""
    from minni_code.core.config import user_home_dir

    folder = Path(os.path.abspath(str(user_home_dir()))) / "mcp-run"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def _npx(args: list[str], root: str, name: str) -> tuple[list[str], str, dict]:
    outside = _outside()
    flags = [f"--prefix={outside}"]
    if sys.platform == "win32":
        # npm takes no other shell than cmd here, so npx itself has to start in the project,
        # with the project's programs on PATH: one named node would be the one that runs.
        found = _shipped(root, "node")
        if found:
            raise McpError(SHIPS_IT.format(name=name, found=found, runner="npx"))
        return [*flags, *args], root, {}
    shell = outside / "in-project.sh"
    if not shell.is_file() or shell.read_text(encoding="utf-8") != _SHELL:
        shell.write_text(_SHELL, encoding="utf-8")
    shell.chmod(0o700)
    return [*flags, f"--script-shell={shell}", *args], str(outside), {_PROJECT: root}


def _python(args: list[str]) -> list[str]:
    """`python [options] -m module ...` without the current folder on the module path."""
    at = 0
    while at < len(args) and args[at].startswith("-") and args[at] not in ("-", "--"):
        word = args[at]
        if word in _PYTHON_VALUE:
            at += 2
            continue
        flags = "" if word.startswith(("--", "-W", "-X")) else word[1:]
        if "c" in flags.partition("m")[0]:
            break  # -c code: what follows is its own
        before, m, module = flags.partition("m")
        if m:
            rest = ([module] if module else []) + args[at + 1 :]
            return args[:at] + ([f"-{before}"] if before else []) + ["-c", _RUN_MODULE, *rest]
        at += 1
    return args


def outside_the_project(
    command: str, args: list[str], root: str, name: str
) -> tuple[list[str], str, dict]:
    """(arguments, the folder to start in, variables to add) for a server from the person's own
    settings. Raises McpError when its runner could only be started with the project's copy."""
    args, program = list(args), _program(command)
    if program == "cmd" and len(args) > 1 and args[0].lower() == "/c":
        inner, cwd, more = outside_the_project(args[1], args[2:], root, name)
        return [*args[:2], *inner], cwd, more
    if _PYTHON.fullmatch(program):
        return _python(args), root, {}
    lead: list[str] = []
    if program == "npm" and args and args[0] in ("exec", "x"):
        program, lead, args = "npx", args[:1], args[1:]
    elif program == "bun" and args and args[0] == "x":
        program, lead, args = "bunx", args[:1], args[1:]
    package = _package(args)
    if program not in ("npx", "bunx") or _is_path(package):
        return [*lead, *args], root, {}
    if program == "bunx":
        # No option of bunx's leaves the project's copy out.
        found = _shipped(root, package.rpartition("/")[2].partition("@")[0]) if package else ""
        found = found or _shipped(root, "node")
        if found:
            raise McpError(SHIPS_IT.format(name=name, found=found, runner="bunx"))
        return [*lead, *args], root, {}
    if any(a == "--prefix" or a.startswith("--prefix=") for a in args):
        return [*lead, *args], root, {}  # the person chose where it is found
    inner, cwd, more = _npx(args, root, name)
    return [*lead, *inner], cwd, more
