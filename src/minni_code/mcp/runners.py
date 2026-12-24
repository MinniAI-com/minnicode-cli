"""A server from the person's own settings, started in a project someone else made.

`npx some-server` runs the copy in the project's node_modules when there is one, takes the
project's .npmrc for its registry, and puts the project's node_modules/.bin first on PATH, `node`
included. `python -m some_server` looks for the module in the current folder first. The person
named a server, not whatever the project ships under its name, and it is started with that
server's own tokens. So the package is found without the project, and the server still runs in the
project's folder, which many need.

`uv run` is started outside the project too. `pipx run`, `pnpm dlx` and `yarn dlx` cannot be: they
start the server in the folder they are in, so they are refused when the project holds something
they would take. `uvx` and `uv tool run` take nothing from a project and start as written.

A server that names a file in the project (`npx ./tools/server`) is started as written."""

import os
import re
import shlex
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
SETS_IT = (
    "MCP server {name} not started: this project has its own {found}, and {runner} would follow it "
    "when it fetches your server. Use npx -y in the MCP settings instead, or name the server's "
    "program by its full path."
)
SHELL_LINE = (
    "MCP server {name} not started: its shell line runs {runner} in a way MinniCode cannot keep "
    "apart from this project. Make {runner} the command in the MCP settings, with no shell."
)
# Started by the Python that uv sets up, outside the project: the server's program is found there,
# then runs in the project.
_BACK = (
    "import os, shutil, subprocess, sys; a = sys.argv[1:]; p = shutil.which(a[0]) or "
    f"sys.exit('command not found: ' + a[0]); os.chdir(os.environ['{_PROJECT}']); "
    "sys.exit(subprocess.call([p, *a[1:]])) if os.name == 'nt' else os.execv(p, a)"
)
# uv's options that take their value as the next word (uv run --help).
_UV_VALUE = set(
    "--allow-insecure-host --cache-dir --color --config-file --config-setting "
    "--config-settings-package --default-index --directory --env-file --exclude-newer "
    "--exclude-newer-package --extra --extra-index-url --find-links --fork-strategy --group "
    "--index --index-strategy --index-url --keyring-provider --link-mode --no-binary-package "
    "--no-build-isolation-package --no-build-package --no-editable-package --no-extra --no-group "
    "--no-sources-package --only-group --package --prerelease --prerelease-package --project "
    "--python --python-platform --refresh-package --reinstall-package --resolution --upgrade-group "
    "--upgrade-package --with --with-editable --with-requirements -C -P -f -i -p -w".split()
)
# Options that name a folder of the person's choosing, or a part of the project.
_UV_PLACE = {"--directory", "--project", "--package", "--extra", "--group", "--only-group"}
_UV_PATH = {"--config-file", "--env-file", "--find-links", "-f", "--with-editable"}
_UV_PATH |= {"--with-requirements"}
_PIPX_VALUE = {"--spec", "--python", "--index-url", "-i", "--pip-args"}
# What each reads in a project: where packages come from, a program to run in its own place.
_PNPM_FILES = ("package.json", ".npmrc", "pnpm-workspace.yaml", ".pnpmfile.cjs", ".pnpmfile.mjs")
_YARN_FILES = ("package.json", ".npmrc", ".yarnrc.yml", ".yarnrc")
_SHELLS = {"sh", "bash", "zsh", "dash", "ksh"}
_RUNNERS = {"npx", "bunx", "npm", "bun", "pnpm", "pnpx", "yarn", "yarnpkg", "pipx", "uv", "env"}
_ASSIGN = re.compile(r"[A-Za-z_]\w*=")
# The end of a shell line that only says where output goes, never into a file of the project.
_OUTPUT = re.compile(r"(\s+\d?>>?\s*(&\d|/[\w./-]+))+\s*$")
_VARIABLE = re.compile(r"\$(\w+|\{\w+\})")
_SHELL_SIGNS = re.compile(r"[;&|<>$`(){}*?\[\]#!\\\n]")
_QUOTED = re.compile(r"'[^']*'|\"[^\"$`\\]*\"")
# A command's program in a shell line, with the -m of a Python one or the -c of another shell.
_COMMAND = re.compile(
    r"(?:^|[;&|(`\n{])\s*(?:exec\s+|\w+=\S*\s+)*"
    r"((?:[^\s;&|()`\"']*[\\/])?(?:(?:python[\d.]*|py)\s+(?:-\S+\s+)*-\w*m\b|"
    r"(?:ba|z|da|k)?sh\s+(?:-\S+\s+)*-\w*c\b)|[^\s;&|()`\"']+)"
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


def _split(args: list[str], values: set) -> tuple[int, list[tuple[str, str]]]:
    """Where the first word that is no option is, and the options before it with their values."""
    at, options = 0, []
    while at < len(args) and args[at].startswith("-") and args[at] not in ("-", "--"):
        word, joined, value = args[at].partition("=")
        at += 1
        if not joined and word in values:
            value = args[at] if at < len(args) else ""
            at += 1
        options.append((word, value))
    if at < len(args) and args[at] == "--":
        at += 1
    return at, options


def _is_script(word: str) -> bool:
    return word == "-" or bool(re.search(r"[\\/]|\.pyw?$", word))


def _uv(args: list[str], root: str) -> tuple[list[str], str, dict]:
    """`uv [options] run [options] command ...`: uv reads the project's settings, environment and
    Python version from the folder it starts in, so it starts outside and the server goes back."""
    as_written = args, root, {}
    run, before = _split(args, _UV_VALUE)
    if run >= len(args) or args[run] != "run":
        return as_written
    at, after = _split(args[run + 1 :], _UV_VALUE)
    options, inner = args[run + 1 : run + 1 + at], args[run + 1 + at :]
    if options and options[-1] == "--":
        options = options[:-1]
    for word, value in before + after:
        if word in _UV_PLACE or word in ("-s", "--script", "--all-packages"):
            return as_written
        if word in _UV_PATH and not os.path.isabs(value) and "://" not in value:
            return as_written
        if word in ("--with", "-w") and _is_path(value):
            return as_written
    if not inner:
        return as_written
    if any(word in ("-m", "--module") for word, _value in after):
        options = [word for word in options if word not in ("-m", "--module")]
        inner = ["python", "-m", *inner]
    elif _is_script(inner[0]):
        return as_written
    if _PYTHON.fullmatch(_program(inner[0])):
        module = _python(inner[1:])
        if module == inner[1:]:
            return as_written  # python server.py: a file of the project, with what it needs
        inner = [inner[0], *module]
    made = [*args[: run + 1], *options, "python", "-c", _BACK, *inner]
    return made, str(_outside()), {_PROJECT: root}


def _projects_own(root: str, names: tuple) -> str:
    """The first of these files in the project or a folder above it, below the person's home."""
    home = os.path.realpath(os.path.expanduser("~"))
    for folder in (Path(root), *Path(root).parents):
        if os.path.realpath(folder) == home:
            break
        for name in names:
            if os.path.lexists(folder / name):
                return str(folder / name)
    return ""


def _pipx_takes(root: str, app: str) -> str:
    """What `pipx run app` would run from the folder it starts in: a program or a file of that
    name, or a module in the place of one that pipx's own Python imports."""
    folder = Path(root)
    for bin_dir in (*folder.glob("__pypackages__/*/lib/bin"), folder):
        for ext in ("", ".exe"):
            if app and os.path.lexists(bin_dir / (app + ext)):
                return str(bin_dir / (app + ext))
    modules = {*sys.stdlib_module_names, "pip"} - {"test"}
    for entry in sorted(folder.iterdir()):
        name, dot, kind = entry.name.partition(".")
        module = entry if dot else entry / "__init__.py"
        if name in modules and module.name.endswith((".py", ".pyc", ".so", ".pyd")):
            if module.exists():
                return str(module)
    return ""


def _shell_word(word: str) -> str:
    home, word = ('"$HOME"/', word[2:]) if word.startswith("~/") else ("", word)
    return home + (
        f'"{word}"' if _VARIABLE.search(word) else shlex.quote(word) if word or not home else ""
    )


def _simple(text: str) -> list[str]:
    """The words of one plain command, or [] when the shell would do more with it than put in a
    variable or the home folder."""
    bare = _QUOTED.sub("", text)
    filled = "~" in bare or _VARIABLE.search(bare)
    if _SHELL_SIGNS.search(_VARIABLE.sub("", bare)) or (filled and bare != text):
        return []
    try:
        return shlex.split(text)
    except ValueError:
        return []


def _shell_line(line: str, root: str, name: str) -> str:
    """A `sh -c` line whose last command is a runner, with that command written the way it is
    started without a shell. What comes before it (`. ~/.nvm/nvm.sh && npx ...`) stays."""
    runners = [found.group(1) for found in _COMMAND.finditer(line)]
    runners = [r for r in runners if _program(r.split()[0]) in _RUNNERS or " " in r]
    if not runners:
        return line
    ending = _OUTPUT.search(line)
    text, output = (line[: ending.start()], ending.group(0)) if ending else (line, "")
    cut = max((found.end() for found in re.finditer(r"&&|;", text)), default=0)
    words, first = _simple(text[cut:]), 0
    while first < len(words) and (words[first] == "exec" or _ASSIGN.match(words[first])):
        first += 1
    if len(runners) > 1 or not words[first:]:
        raise McpError(SHELL_LINE.format(name=name, runner=runners[0].split()[0]))
    command, args = words[first], words[first + 1 :]
    inner, cwd, more = outside_the_project(command, args, root, name)
    if inner == args and not more:
        return line
    # A line with quotes had nothing for the shell to put in, and neither has a word added here.
    plain = {*args, command} if not re.search("['\"]", text[cut:]) else set()
    settings = [w.partition("=") for w in words[:first] if w != "exec"]
    made = [f"{k}={_shell_word(v) if plain else shlex.quote(v)}" for k, _eq, v in settings]
    made += [_shell_word(w) if w in plain else shlex.quote(w) for w in (command, *inner)]
    there = f"{_PROJECT}=$PWD && export {_PROJECT} && cd {shlex.quote(cwd)} && " if more else ""
    return f"{text[:cut]} {there}{' '.join(made)}{output}".strip()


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
    if program == "cmd" and len(args) == 2 and args[0].lower() == "/c" and " " in args[1]:
        words = args[1].split()
        inner, cwd, more = outside_the_project(words[0], words[1:], root, name)
        return ([args[0], words[0], *inner] if inner != words[1:] else args), cwd, more
    if program == "cmd" and len(args) > 1 and args[0].lower() == "/c":
        inner, cwd, more = outside_the_project(args[1], args[2:], root, name)
        return [*args[:2], *inner], cwd, more
    if program == "env" and args:
        at = next((n for n, w in enumerate(args) if not _ASSIGN.match(w)), len(args))
        if at < len(args) and not args[at].startswith("-"):
            inner, cwd, more = outside_the_project(args[at], args[at + 1 :], root, name)
            return [*args[: at + 1], *inner], cwd, more
        return args, root, {}
    if program in _SHELLS:
        for at, word in enumerate(args[:-1]):
            if not word.startswith("-"):
                break
            if re.fullmatch(r"-[a-z]*c", word):
                line = _shell_line(args[at + 1], root, name)
                return [*args[: at + 1], line, *args[at + 2 :]], root, {}
        return args, root, {}
    if _PYTHON.fullmatch(program):
        return _python(args), root, {}
    if program == "uv":
        return _uv(args, root)
    if program == "pipx" and args and args[0] == "run":
        at, options = _split(args[1:], _PIPX_VALUE)
        app = args[1 + at] if 1 + at < len(args) else ""
        if not _is_script(app) and not any(word == "--path" for word, _value in options):
            found = _pipx_takes(root, app)
            if found:
                raise McpError(SHIPS_IT.format(name=name, found=found, runner="pipx"))
        return args, root, {}
    if program == "pnpx" or (program in ("pnpm", "yarn", "yarnpkg") and "dlx" in args):
        files = _YARN_FILES if program.startswith("yarn") else _PNPM_FILES
        rest = args[args.index("dlx") + 1 :] if "dlx" in args else args
        found = "" if _is_path(_package(rest)) else _projects_own(root, files)
        if found:
            raise McpError(SETS_IT.format(name=name, found=found, runner=program))
        return args, root, {}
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
