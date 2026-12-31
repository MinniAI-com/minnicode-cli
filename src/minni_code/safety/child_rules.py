"""What a child agent may do. A program can start this engine several times on one plan, one child
agent for each task (core/child_agent.py), so its limits are here. Approving the plan approves
edits inside the child's own worktree. Shell commands run unless they reach outside the
worktree, run inline code, change a Windows app, call `gh` or hand a string to a shell (`bash -c`,
`cmd /c`, `powershell -c`); those ask, through the orchestrator's one queue. Through run_shell and
run_tests a child runs only read-only git (READ_ONLY_GIT) and no publishing command; the git tools
that commit, switch branches or push, pr_create and delegate_task are refused, and so are /spawn
and /mcp. MCP tools only for the servers its agent names from the user's own config, as
Start pinned them (MCP_TOOLS, mcp/session.py). The commands a child runs get an environment with no
credentials (tool_env): git has no credential helper, no prompt, no ssh and no http.extraHeader, gh
has no token and no config, and no ~/.netrc or _netrc is read. The orchestrator commits and merges
the child's work, locally. The parent says so in the child's environment when it starts it
(core/child_agent.py), and every check here reads that.
What runs without a question is the answer of the extension that started the child
(extensions.decide); with none, everything that asks is declined."""

from __future__ import annotations

import os
import re
import shlex
import sys
from typing import Optional

from minni_code import extensions, safety
from minni_code.core import child_agent, own_temp, tool_records

# MinniCode's help is the developer's: a child works one task, the developer's event
# log and records are not its business, and nobody in a child answers "Read my errors" or
# presses a proposal's Apply.
HELP_TOOLS = tool_records.names(lambda tool: tool.child == tool_records.HELP)
HELP_NOTE = "not available to a child agent: MinniCode's help is for the developer's own session"
# The app's own browser is never offered to a child, and refused by name too.
BROWSER_TOOLS = (
    "browser_navigate",
    "browser_snapshot",
    "browser_click",
    "browser_type",
    "browser_press_key",
    "browser_select_option",
    "browser_navigate_back",
    "browser_take_screenshot",
    "browser_console_messages",
    "browser_wait_for",
)
REFUSED_TOOLS = (
    tool_records.names(lambda tool: tool.child in (tool_records.REFUSED, tool_records.HELP))
    | {"mcp_start"}
    | frozenset(BROWSER_TOOLS)
)
REFUSED_COMMANDS = frozenset({"/spawn", "/approve", "/worktree", "/mcp", "/cd"})
# Offered and run only for a child whose agent names a server, for those servers and tools.
MCP_TOOLS = tool_records.names(lambda tool: tool.child == tool_records.BY_GRANT)
NO_MCP_NOTE = "not available to this child agent: its role names no MCP server"
# The git subcommands a child may run through run_shell: they read, or stage in its worktree.
READ_ONLY_GIT = frozenset(
    {"status", "diff", "log", "show", "grep", "blame", "add", "ls-files", "rev-parse"}
)
_GIT_VALUE_OPTIONS = frozenset({"-C", "--git-dir", "--work-tree", "--namespace", "--exec-path"})
# Programs that run the next word as a command (`env X=1 git push`, `xargs git push`).
_WRAPPERS = frozenset(
    {"env", "command", "exec", "nohup", "time", "sudo", "nice", "xargs", "call", "start"}
)
_POSIX_SHELLS = frozenset({"sh", "bash", "zsh", "dash", "ksh", "ash", "fish"})
_POSIX_DASH_C = re.compile(r"^-[A-Za-z]*c[A-Za-z]*$")
_CMD_SWITCHES = frozenset({"/c", "/k", "/r"})
_PS_SWITCHES = frozenset({"-c", "-command", "-e", "-ec", "-enc", "-encodedcommand"})
_PIECES = re.compile(r"\$\(|`|\(|\)")
# A child agent has an agent's words in its context, so the ways code or data leave or arrive
# from the network ask. A script file still runs unasked: a child can write one and its tests run
# it anyway, which only an OS sandbox would stop (README, the shell gate).
_NETWORK = frozenset(
    {
        "curl",
        "wget",
        "iwr",
        "irm",
        "invoke-webrequest",
        "invoke-restmethod",
        "start-bitstransfer",
        "bitsadmin",
        "scp",
        "sftp",
        "ftp",
        "ssh",
        "rsync",
        "nc",
        "ncat",
        "netcat",
        "socat",
        "telnet",
    }
)
_RUNS_PACKAGE = frozenset({"npx", "pnpx", "bunx", "uvx", "pipx"})
_INSTALLERS = {
    "pip": ("install",),
    "pip3": ("install",),
    "npm": ("install", "i", "add"),
    "pnpm": ("install", "i", "add"),
    "yarn": ("install", "add"),
    "bun": ("install", "i", "add"),
    "uv": ("add", "pip"),
    "poetry": ("add", "install"),
    "gem": ("install",),
    "cargo": ("install", "add"),
    "go": ("install", "get"),
}
_PYTHONS = frozenset({"python", "python3", "py"})
_PIPED_TO_RUNNER = re.compile(
    r"\|\s*(?:[\w./\\:-]*[/\\])?"
    r"(?:sh|bash|zsh|dash|ksh|fish|python\d?|py|node|perl|ruby|php|pwsh|powershell|cmd|iex"
    r"|invoke-expression)(?:\.exe)?(?![\w.-])",
    re.IGNORECASE,
)
_ASSIGNMENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
REFUSED_NOTE = "not available to a child agent: MinniCode commits and merges its work"


_GH_DIR: Optional[str] = None
# A child's commands get an empty home and an empty NETRC file: git and curl read ~/.netrc and
# _netrc themselves, and pip, uv and requests read NETRC, so a token kept there would reach them
# although every other way to sign in is blocked.
_EMPTY_HOME: Optional[str] = None
_POSIX = os.name != "nt"
_MAC = sys.platform == "darwin"


def _empty_home() -> str:
    """The child's empty home, made once per process (owner-only, a fresh name) and gone with it.
    Never a fixed name in the shared temp folder, where another account could plant a
    cargo config or a git config first."""
    global _EMPTY_HOME
    if _EMPTY_HOME is None or not os.path.isdir(_EMPTY_HOME):
        _EMPTY_HOME = own_temp.make("minni-child-home-")
    return _EMPTY_HOME


is_child = child_agent.is_child


def received_data() -> bool:
    """A child that was handed data another agent or a GitHub issue wrote. It only narrows, so it
    holds with no extension too: a terminal such a child starts counts as having read outside."""
    return child_agent.told("OUTSIDE") == "1"


# The only settings of the user's own git config a child's git gets. The whole
# file is not passed on: a URL-scoped credential helper, a url.insteadOf address with a token in
# it, a scoped http.extraHeader or an include would all sign the child in.
SAFE_GIT_KEYS = (
    "user.name",
    "user.email",
    "core.autocrlf",
    "core.eol",
    "core.safecrlf",
    "core.filemode",
    "core.longpaths",
    "core.ignorecase",
    "init.defaultBranch",
)


def _safe_gitconfig(env: dict) -> str:
    """A fresh git config in the empty home holding only SAFE_GIT_KEYS, read from the user's
    own global config (whichever file git finds for them), written once per process."""
    path = os.path.join(_empty_home(), "gitconfig")
    if os.path.isfile(path):
        return path
    import subprocess

    with open(path, "w", encoding="utf-8"):
        pass  # empty unless a safe key is found below
    for key in SAFE_GIT_KEYS:
        try:
            got = subprocess.run(
                ["git", "config", "--global", "--get", key],
                env=env,
                capture_output=True,
                text=True,
                timeout=10,
            )
            value = got.stdout.strip() if got.returncode == 0 else ""
            if value and "\n" not in value:
                # git writes it, so a value with quotes or backslashes is kept as it was.
                subprocess.run(
                    ["git", "config", "--file", path, key, value],
                    capture_output=True,
                    timeout=10,
                )
        except (OSError, subprocess.SubprocessError):
            break  # no git here: the config stays empty
    return path


def _cargo_home(real: str) -> str:
    """A cargo home of the child's own that links to the user's download caches only. The real
    ~/.cargo also holds credentials.toml and config.toml, which can carry registry tokens, so
    those are never reachable through CARGO_HOME."""
    own = os.path.join(_empty_home(), "cargo")
    os.makedirs(own, exist_ok=True)
    for name in ("registry", "git"):
        link, target = os.path.join(own, name), os.path.join(real, name)
        if os.path.isdir(target) and not os.path.lexists(link):
            try:
                os.symlink(target, link, target_is_directory=True)
            except OSError:
                pass  # no link: cargo fetches into its own folder instead
    return own


def tool_homes(home: str, posix: bool, mac: bool, env: dict) -> dict:
    """Where a child's caches and version managers live when the user has not set them: the
    places they would find under the real home if HOME were not empty, so cargo, go, pip, npm
    and uv keep their caches and nvm, pyenv and volta keep their shims. Only on macOS and
    Linux: on Windows these tools find their folders through USERPROFILE and LOCALAPPDATA,
    which a child keeps, so nothing is set there."""
    if not posix or not home:
        return {}
    j = os.path.join
    cache = env.get("XDG_CACHE_HOME") or j(home, ".cache")
    gopath = env.get("GOPATH") or j(home, "go")
    found = {
        "CARGO_HOME": _cargo_home(j(home, ".cargo")),
        "RUSTUP_HOME": j(home, ".rustup"),
        "GOPATH": gopath,
        "GOMODCACHE": j(gopath.split(os.pathsep)[0], "pkg", "mod"),
        "XDG_CACHE_HOME": cache,
        "npm_config_cache": j(home, ".npm"),
        "PIP_CACHE_DIR": j(home, "Library", "Caches", "pip") if mac else j(cache, "pip"),
        "UV_CACHE_DIR": j(cache, "uv"),
        "NVM_DIR": j(home, ".nvm"),
        "PYENV_ROOT": j(home, ".pyenv"),
        "VOLTA_HOME": j(home, ".volta"),
    }
    return {k: v for k, v in found.items() if not env.get(k)}


def tool_env(env: dict) -> dict:
    """The environment a child's own commands get (tools/shell.child_env): no way to sign in,
    however a command is spelled. git has no credential helper, no terminal prompt, no askpass,
    no ssh and no http.extraHeader; gh has no token and an empty config folder; HOME and
    CURL_HOME are an empty folder and NETRC an empty file, so no ~/.netrc or _netrc is read,
    while GIT_CONFIG_GLOBAL keeps the user's own git settings (line endings, name)."""
    global _GH_DIR
    if _GH_DIR is None or not os.path.isdir(_GH_DIR):
        _GH_DIR = own_temp.make("minni-child-gh-")
    _empty_home()
    netrc = os.path.join(_EMPTY_HOME, "empty-netrc")
    if not os.path.isfile(netrc) or os.path.getsize(netrc):
        with open(netrc, "w", encoding="utf-8"):
            pass
    env = dict(env)
    config_home = os.path.join(_EMPTY_HOME, ".config")
    os.makedirs(config_home, exist_ok=True)
    env.update(
        tool_homes(
            env.get("HOME") or os.path.expanduser("~"),
            _POSIX,
            _MAC,
            env,
        )
    )
    env.update(
        {
            "GIT_CONFIG_GLOBAL": _safe_gitconfig(env),
            "HOME": _EMPTY_HOME,
            "CURL_HOME": _EMPTY_HOME,
            "XDG_CONFIG_HOME": config_home,
            "NETRC": netrc,
        }
    )
    env.pop("GIT_SSH", None)
    env.update(
        {
            "GIT_TERMINAL_PROMPT": "0",
            "GIT_CONFIG_COUNT": "4",
            "GIT_CONFIG_KEY_0": "credential.helper",
            "GIT_CONFIG_VALUE_0": "",
            "GIT_CONFIG_KEY_1": "core.sshCommand",
            "GIT_CONFIG_VALUE_1": "false",
            "GIT_CONFIG_KEY_2": "http.extraHeader",
            "GIT_CONFIG_VALUE_2": "",
            "GIT_CONFIG_KEY_3": "safe.bareRepository",
            "GIT_CONFIG_VALUE_3": "explicit",
            "GIT_SSH_COMMAND": "false",
            "GIT_ASKPASS": "",
            "SSH_ASKPASS": "",
            "GH_TOKEN": "",
            "GITHUB_TOKEN": "",
            "GH_ENTERPRISE_TOKEN": "",
            "GITHUB_ENTERPRISE_TOKEN": "",
            "GH_CONFIG_DIR": _GH_DIR,
        }
    )
    env.update(child_agent.marks())  # shell.child_env takes out every MINNI_ variable
    return env


def _name(token: str) -> str:
    name = token.replace("\\", "/").rsplit("/", 1)[-1].lower()
    return name[:-4] if name.endswith(".exe") else name


def _commands(command: str):
    """Each command in the text as (program name, its arguments), as two readers see it: what
    either one finds is judged. The first splits at every sign, the second reads the text as the
    shell does, so it also sees what an `if`, a loop, `{ }`, a function, `nice -n 5`, find's
    -exec and `eval` run."""
    yield from _split_up(command)
    yield from _as_run(command)


# `function f {` opens a body as `{` does, and ${X:+git push} puts in the words of a command.
_FUNCTION = re.compile(r"\bfunction\s+[\w.-]+\s*(?:\(\s*\)\s*)?(?=\{)")
_PUT_IN = re.compile(r"\$\{\w+:?[-+=]([^{}]*)\}")


# These run the words behind them as a command.
_START_ANOTHER = _WRAPPERS | frozenset(
    "arch builtin busybox caffeinate coproc doas gtimeout ionice parallel setsid stdbuf timeout "
    "unbuffer xcrun".split()
)


def _as_run(command: str):
    from minni_code.tools.command_parts import Reader

    text = _FUNCTION.sub("", command or "")
    lines = [text, *_PUT_IN.findall(text)]
    if "^" in text:  # cmd takes g^it for git
        lines.append(text.replace("^", ""))
    for line in lines:
        reader = Reader(line, os.getcwd())
        for words in [part.words for part in reader.parts] + reader.written:
            yield from _programs([word.text for word in words])


def _programs(words: list):
    """The words of one command as (program name, its arguments), past what only starts another.
    A word right after an option may be the option's value or the program (`timeout -s KILL 5 git`,
    `time -p git`), so both are given."""
    if words and " " in words[0].strip():  # env -S "git push", or V="git push"; $V
        words = words[0].split() + words[1:]
    if not words:
        return
    name = _name(words[0])
    if name == "if":  # cmd's, with its command right behind: if not exist a.txt git ...
        rest = [w for w in words[1:4] if w.lower() not in ("/i", "not")] + words[4:]
        known = rest and rest[0].lower() in ("exist", "defined", "errorlevel")
        yield from _programs(rest[3 if rest[1:2] == ["=="] else 2 if known else 1 :])
    if name not in _START_ANOTHER and not _ASSIGNMENT.match(words[0]):
        yield name, words[1:]
        return
    after_option = False
    for i, word in enumerate(words[1:], 1):
        if word.startswith("-") or name == "start" and word[:1] in ("", "/"):  # start "" /b git
            after_option = True
        elif not word[:1].isdigit():
            yield from _programs(words[i:])
            if not after_option:
                return
            after_option = False


def _split_up(command: str):
    """Split at every shell operator and at $( ), backticks and parentheses, and read past `env`,
    `xargs` and the like and past NAME=value. Conservative: a split inside quotes only makes more
    commands."""
    for segment in safety._SEGMENTS.split(command or ""):
        for piece in _PIECES.split(segment):
            try:
                tokens = shlex.split(piece, posix=True)
            except ValueError:
                tokens = [t.strip("\"'") for t in piece.split()]
            i = 0
            while i < len(tokens):
                name = _name(tokens[i])
                if _ASSIGNMENT.match(tokens[i]):
                    i += 1
                elif name in _WRAPPERS:
                    i += 1
                    while i < len(tokens) and tokens[i].startswith("-"):
                        i += 1
                elif name == "timeout":
                    i += 2  # timeout 10 git push
                else:
                    yield name, tokens[i + 1 :]
                    break


def _git_refusal(args: list) -> Optional[str]:
    i = 0
    while i < len(args):
        token = args[i]
        if token in _GIT_VALUE_OPTIONS:
            i += 2
            continue
        if token.startswith("-c") or token.startswith("--config-env"):
            return "a git config override (-c) can run any program"
        if token.startswith("-"):
            i += 1
            continue
        sub = token.lower()
        if not sub.isprintable():  # a part only the shell can fill in (command_parts.UNKNOWN)
            return "what this git command does cannot be told before it runs"
        if sub not in READ_ONLY_GIT:
            return f"git {sub} is not read-only"
        if sub == "grep" and any(
            a.startswith("-O") or a.startswith("--open-files-in-pager") for a in args[i + 1 :]
        ):
            return "git grep -O runs a program"
        return None
    return None


HIDDEN_IN_COMMAND = (
    "a command holding a hidden or control character does not run in a child agent: the "
    "developer would approve text that is not what runs"
)


MARKS_STAY = (
    "a child agent may start MinniCode only as a plain `minnicode ...`, with its MINNI_ variables "
    "and the rest of its environment left as they are"
)


def _shell_refusal(command: str) -> Optional[str]:
    return _asked_of_both(_refusal_of, command)


def _asked_of_both(rule, command: str) -> Optional[str]:
    """The rule's answer for the command as written, and without a redirect in the middle: bash
    reads `git &>/dev/null push` as a push."""
    from minni_code.tools import shell

    plain = shell.without_redirects(command)
    return rule(command) or (rule(plain) if plain != command else None)


def _refusal_of(command: str) -> Optional[str]:
    from minni_code.cli import ui
    from minni_code.safety import child_marks
    from minni_code.tools import shell

    # An approval shows the command cleaned (ui.sanitize); one that cleaning would change is
    # refused, so what anyone approves, or a task list's ticked command matches, is what runs.
    if ui._CONTROL_CHARS.search(command):
        return HIDDEN_IN_COMMAND
    if safety._PUBLISH.search(command) or safety._PR_OR_MERGE.search(command):
        return f"publishing, pull requests and merges are {REFUSED_NOTE}"
    if child_marks.taken_off(command):
        return shell.machine_reason(command) or MARKS_STAY  # sudo is refused to everyone
    for name, args in _commands(command):
        if name == "git":
            why = _git_refusal(args)
            if why:
                return f"{why}; only read-only git runs in a child ({REFUSED_NOTE})"
    return None


def _shell_asks(command: str) -> Optional[str]:
    return _asked_of_both(_question_of, command)


def _question_of(command: str) -> Optional[str]:
    """Why a child's command asks whatever the plan approved: gh, or a string handed to a
    shell, which no check here can read."""
    if _PIPED_TO_RUNNER.search(command):
        return "text piped into a program that runs it, which no check can read"
    for name, args in _commands(command):
        lowered = [a.lower() for a in args]
        if name == "gh":
            return "gh reaches GitHub"
        if name in _NETWORK:
            return f"{name} reaches the network"
        if name in _RUNS_PACKAGE:
            return f"{name} runs a package from the network"
        if name in ("iex", "invoke-expression"):
            return f"{name} runs a string no check can read"
        if lowered[:1] and lowered[0] in _INSTALLERS.get(name, ()):
            return f"{name} {lowered[0]} installs code from the network"
        if name in _PYTHONS and lowered[:3] == ["-m", "pip", "install"]:
            return "pip install installs code from the network"
        if name in _POSIX_SHELLS and any(_POSIX_DASH_C.match(a) for a in args):
            return f"{name} -c runs a string no check can read"
        if name == "cmd" and any(a in _CMD_SWITCHES for a in lowered):
            return "cmd /c runs a string no check can read"
        if name in ("powershell", "pwsh") and any(a in _PS_SWITCHES for a in lowered):
            return f"{name} -c runs a string no check can read"
    return None


def _test_command(args) -> str:
    from minni_code.tools import testing

    given = str(args.get("command") or "").strip() if isinstance(args, dict) else ""
    return given or (testing._TEST_COMMAND or "")


USE_RUN_TESTS = "run the project's tests with run_tests"


def refused(tool_name: str, args) -> Optional[str]:
    """Why a child may never make this call, or None."""
    why = extensions.current().refuse(tool_name, args)  # what started the child narrows further
    if why:
        return why
    if tool_name in HELP_TOOLS:
        return f"{tool_name} is {HELP_NOTE}"
    if tool_name in REFUSED_TOOLS:
        return f"{tool_name} is {REFUSED_NOTE}, and nothing leaves the machine"
    if tool_name in MCP_TOOLS:
        from minni_code.mcp import session as mcp_session

        if mcp_session.grant() is None:
            return f"{tool_name} is {NO_MCP_NOTE}"
    from minni_code.custom import agents

    if agents.leaves_out(tool_name):  # an agent only narrows what every child has
        # A tester refused run_shell is pointed at run_tests, so it does not keep retrying.
        if tool_name == "run_shell" and "run_tests" in (agents.allowed_tools() or ()):
            return f"{tool_name} is not one of the tools your role may use; {USE_RUN_TESTS}"
        return f"{tool_name} is not one of the tools your role may use"
    if tool_name == "run_shell" and isinstance(args, dict):
        return _shell_refusal(str(args.get("command") or ""))
    if tool_name == "run_tests":
        # run_tests never asks, so a test command that would ask is refused: run_shell asks.
        from minni_code.tools.shell import app_manager
        from minni_code.tools.sign_ins import prints_sign_in

        command = _test_command(args)
        why = _shell_refusal(command)
        if why:
            return why
        ask = _shell_asks(command)
        if not ask and any(map(safety._INLINE_CODE.search, safety.shell_readings(command))):
            ask = "inline code"
        if not ask and app_manager(command):
            ask = "an app manager"
        if not ask and prints_sign_in(command):
            ask = "it can print a saved sign-in"
        if ask:
            return f"a child agent's run_tests does not run this ({ask}); run_shell asks for it"
    return None
