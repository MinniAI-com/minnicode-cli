import fnmatch
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import time
from typing import Optional

from minni_code.core import eventlog, interrupt, kept_output, pids, toolresult
from minni_code.tools import (
    copies,
    given_out,
    handed_on,
    inner_commands,
    left_out,
    node_code,
    old_git,
    one_look,
    own_python,
    plain_wildcards,
    ran,
    search_patterns,
    search_places,
    wildcards,
    windows_names,
    written_links,
)
from minni_code.tools.fs import (
    MINNICODE_DIR,
    NOISE_DIRS,
    OPEN_IN_MINNICODE_DIR,
    RECORD_WRITE,
    SECRET_PATTERNS,
    SYSTEM_FOLDER,
    ToolError,
    _resolve,
    asks_for_a_secret,
    assert_allowed_root,
    holds_credentials,
    is_memory_dir_path,
    is_record,
    is_record_path,
    is_secret_path,
    location_judge,
    may_be_code,
    one_line,
    refused_location,
    wildcard_location,
)
from minni_code.tools.shell_text import parse

MAX_OUTPUT_CHARS = 4000
DEFAULT_TIMEOUT = 60
# A test suite or a build can legitimately run for minutes; a model can ask
# for more time up to this, never unbounded.
MAX_TIMEOUT = 600


# --- Command gate ----------------------------------------------------------
#
# The file tools judge a path with _resolve(); a shell command is not, because
# the shell resolves its own paths. Pinning only the working directory would let
# `type C:\Users\me\.ssh\id_rsa` walk straight past the checks. This gate refuses a
# command whose TEXT names a place no tool may touch (fs.refused_location: system
# and program folders, MinniCode's home and install folder, credential folders), a
# UNC network path, the registry, `.minni_code`, secrets files, machine-level
# commands (shutdown, reg, schtasks, diskpart, sudo, package installers), launchers
# and `-EncodedCommand`, before it runs. %VAR%, $env:VAR, $VAR and ~ are expanded
# first and judged by where they land. Paths outside the working root are otherwise
# allowed.
#
# What it cannot catch, and does not claim to: a program that computes a path
# at runtime (`python -c "open(os.environ['USERPROFILE'])"`) is invisible to a
# text check. This is a guardrail against the escapes a model actually
# produces, not OS sandboxing; the README says so.

# First word of a command segment (after `&&`, `|`, `;`, newline). Lowercase,
# `.exe`/path stripped. Windows system tools, POSIX privilege/system tools, and
# system package managers.
SYSTEM_COMMANDS = frozenset(
    {
        "shutdown",
        "reboot",
        "halt",
        "poweroff",
        "logoff",
        "format",
        "diskpart",
        "bcdedit",
        "bootrec",
        "reg",
        "regedit",
        "regini",
        "schtasks",
        "sc",
        "wmic",
        "runas",
        "vssadmin",
        "wevtutil",
        "netsh",
        "rundll32",
        "powercfg",
        "msiexec",
        "net",
        "takeown",
        "cipher",
        "mkfs",
        "fdisk",
        "dd",
        "sudo",
        "su",
        "doas",
        "systemctl",
        "launchctl",
        "crontab",
        "mount",
        "umount",
        "apt",
        "apt-get",
        "yum",
        "dnf",
        "pacman",
        "brew",
        # Interpreters and downloaders whose whole purpose is to run or fetch
        # something the command text does not show.
        "mshta",
        "wscript",
        "cscript",
        "regsvr32",
        "certutil",
        "bitsadmin",
        # macOS, the same reach as the Windows names above: osascript runs
        # any AppleScript (other apps, keystrokes, an administrator prompt), as wscript does;
        # security reads the Keychain (MinniCode's own keys among it); defaults writes system
        # and app settings, as reg does; xattr, spctl and csrutil take down Gatekeeper and SIP;
        # the rest change disks, power, network, accounts, privacy grants or the system.
        "osascript",
        "security",
        "defaults",
        "xattr",
        "spctl",
        "csrutil",
        "tccutil",
        "nvram",
        "diskutil",
        "hdiutil",
        "pmset",
        "systemsetup",
        "networksetup",
        "scutil",
        "dscl",
        "kextload",
        "kmutil",
        "profiles",
        "softwareupdate",
        "installer",
    }
)

# Windows app managers: installing and uninstalling apps is allowed, but every command that
# runs one asks, starts on No and is never approved unseen, not by auto mode, a saved rule,
# auto_approve_all or --allow-shell (safety.confirm_action). apt, brew and the other system
# package managers stay in SYSTEM_COMMANDS.
APP_MANAGERS = frozenset({"winget", "choco", "scoop"})
_APP_MANAGER = re.compile(r"(?<![\w.-])(winget|choco|scoop)(?:\.exe)?(?![\w.-])", re.IGNORECASE)


def flatten(command: str) -> str:
    """The command as the shell reads its words: cmd drops a `^` escape and joins quoted
    pieces (`.e^nv`, `".e"nv` and `win^get` are `.env` and `winget` to it); sh does the same
    with a backslash and both quotes. Every name check runs on this as well as on the text as
    written, or `type .e^nv` and `win^get` would pass every check."""
    text = command or ""
    if os.name == "nt":
        return text.replace("^", "").replace('"', "")
    return re.sub(r"[\\\"']", "", text)  # sh: a backslash and both quotes


def app_manager(command: str) -> Optional[str]:
    """The app manager a command runs (winget, choco, scoop), anywhere in its text (a chain, or
    nested in powershell -c), or None."""
    m = _APP_MANAGER.search(command or "") or _APP_MANAGER.search(flatten(command))
    return m.group(1).lower() if m else None


# Commands that hand execution to another program or window: the gate can see
# `start x` but not what `x` then does, and the user approving `start` is not
# approving whatever it launches.
# `open` (macOS) and `xdg-open` (Linux) are `start`: they run whatever the file names, a
# .command or an .app included. A project page still opens, by its bare path with background.
LAUNCHER_COMMANDS = frozenset(
    {"start", "explorer", "wt", "conhost", "cmd.exe /c start", "open", "xdg-open"}
)

# PowerShell cmdlets with the same reach, matched anywhere in the text (they are
# usually nested inside `powershell -c "..."`).
_SYSTEM_CMDLETS = re.compile(
    r"\b(?:Stop-Computer|Restart-Computer|Set-ExecutionPolicy|New-ScheduledTask|"
    r"Register-ScheduledTask|Set-Service|Stop-Service|Start-Service|Add-LocalGroupMember|"
    r"New-LocalUser|Set-ItemProperty|New-ItemProperty|Remove-ItemProperty)\b",
    re.IGNORECASE,
)
_REGISTRY = re.compile(r"\bHK(?:LM|CU|CR|U|CC)\b|\bHKEY_", re.IGNORECASE)

# A quoted or bare token that starts an absolute path. Each is resolved and
# judged by fs.refused_location.
_ABS_WINDOWS = re.compile(
    r"\"([A-Za-z]:[\\/][^\"]*)\"|'([A-Za-z]:[\\/][^']*)'|([A-Za-z]:[\\/][^\s\"'&|;<>]*)"
)
# What may precede a path token. `(` and `,` are in here because cmd's own
# syntax puts paths there: without them `for /f %i in (\Windows\win.ini)` walks
# straight through the gate (the path is real, only the character in front of
# it is unexpected).
_B = r"(?:^|(?<=[\s\"'=(,]))"

_ABS_POSIX = re.compile(_B + r"(/[A-Za-z0-9_.+-]+/[^\s\"'&|;<>)]*)")  # /name/rest
_UNC = re.compile(_B + r"\\\\[^\s\"']+")
# `\Users\me\x` or `\Windows`: a path from the drive root. Must look like one
# (a folder name followed by another backslash, or a well-known top-level
# folder) so that string escapes inside a quoted program (`b'\xff\xfe'`,
# `"\n"`) are not mistaken for paths.
_DRIVE_ROOT_SEGMENT = re.compile(_B + r"\\([A-Za-z0-9_.$~-]+)(?=\\)[^\s\"'&|;<>]*")
_DRIVE_ROOT_TOPLEVEL = re.compile(
    _B + r"\\(?:Users|Windows|Program Files|ProgramData|Temp|tmp|etc|home|root)" r"(?=[\s\"'\\]|$)",
    re.IGNORECASE,
)
_STRING_ESCAPE = re.compile(r"^(?:x[0-9A-Fa-f]{2}|u[0-9A-Fa-f]{4}|U[0-9A-Fa-f]{8}|[ntr0abfv])$")


def _drive_root_paths(text: str) -> list[str]:
    paths = [m.group(0).strip() for m in _DRIVE_ROOT_TOPLEVEL.finditer(text)]
    for m in _DRIVE_ROOT_SEGMENT.finditer(text):
        if not _STRING_ESCAPE.match(m.group(1)):
            paths.append(m.group(0).strip())
    return paths


_PS_ENV = re.compile(r"\$env:([A-Za-z_][A-Za-z0-9_()]*)", re.IGNORECASE)
_CMD_ENV = re.compile(r"%([A-Za-z_][A-Za-z0-9_()]*)%")
_POSIX_ENV = re.compile(r"\$\{?([A-Za-z_][A-Za-z0-9_]*)\}?")
# Git Bash, Cygwin and MSYS name a Windows drive /c/..., /cygdrive/c/... or /mnt/c/...; joined to
# the working folder they were D:\c\Users\... and passed the checks while bash read C:\Users\...
# instead. A run of one-letter parts only (`dir /s/b`) is cmd's switches, not a drive.
_DRIVE_B = r"(?:^|(?<=[\s\"'=(,<>|;&]))"
_POSIX_DRIVE = re.compile(
    _DRIVE_B + r"/(?:cygdrive|mnt)/([A-Za-z])(?:/|(?=[\s\"';&|<>)]|$))"
    r"|" + _DRIVE_B + r"/([A-Za-z])/(?!(?:[A-Za-z]/)*[A-Za-z](?=[\s\"';&|<>)]|$))"
)


def _windows_drives(text: str) -> str:
    """The text with each Git Bash or Cygwin drive spelling written as the Windows path."""
    if os.name != "nt":
        return text
    return _POSIX_DRIVE.sub(lambda m: (m.group(1) or m.group(2)).upper() + ":/", text)


def _expand_env(text: str) -> str:
    """The command text with %VAR%, $env:VAR, $VAR and ${VAR} replaced by their current
    values, and ~ by the home folder, for the path check only: the shell would expand
    them, so the gate judges the place they expand to. Unknown names are left as written, and so
    is $OLDPWD after a cd: it is another folder by then."""
    moves = re.search(r"\b(?:cd|chdir|pushd|popd)\b", text)

    def env(m):
        if moves and m.group(1) == "OLDPWD":
            return m.group(0)
        value = os.environ.get(m.group(1))
        if value is None and os.name == "nt" and m.group(1) == "HOME":
            # Unset for MinniCode on Windows, but Git's bash sets it and PowerShell's $HOME is
            # the profile: `bash -c 'cat $HOME/.aws/credentials'` was judged as written.
            value = os.path.expanduser("~")
        return value if value is not None else m.group(0)

    text = _CMD_ENV.sub(env, text)
    text = _PS_ENV.sub(env, text)
    text = _POSIX_ENV.sub(env, text)
    text = re.sub(
        r"(?:^|(?<=[\s\"'=(,]))~(?=[\\/\s\"']|$)", lambda m: os.path.expanduser("~"), text
    )
    return _windows_drives(text)


_ASSIGNED = re.compile(
    r"(?:^|(?<=[\s;&|(]))([A-Za-z_][A-Za-z0-9_]*)="
    r"(\"[^\"]*\"|'[^']*'|(?:\\.|[^\s;&|<>()\"'\\])*)"
)
_PARAM_OP = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)[^A-Za-z0-9_{}][^{}]*\}")
_ANSI_C = re.compile(r"\$'((?:\\.|[^'\\])*)'")
_QUOTED_ECHO = re.compile(
    r"\$\(\s*(?:echo|printf)\s+([^()`$;|&<>]*)\)|`\s*(?:echo|printf)\s+([^`$;|&<>()]*)`"
)
# {a,b} from its `{` on, and the rest of its word. Never a pattern that starts with the word's
# head: it begins anew at each letter, and one word of 20,000 letters held the session for 20 s.
_BRACE_BODY = re.compile(r"\{((?:\\.|[^\s\\{}])*)\}")
_BRACE_TAIL = re.compile(r"(?:\\.|[^\s\\;|&<>()])*")
_ENDS_A_HEAD = frozenset("\\;|&<>(){}")
_MAX_BRACES = 200
_PIPED_DECODE = re.compile(
    r"\bbase64\b[^|;&\n]*(?:\s-[A-Za-z]*[dD]\b|\s--decode\b)[^|;&\n]*\|\s*"
    r"(?:env\s+)?(?:\S*/)?(?:ba|z|da|k)?sh\b"
)


def _unescape(m) -> str:
    try:
        return m.group(1).encode("latin-1", "backslashreplace").decode("unicode_escape")
    except UnicodeDecodeError:
        return m.group(1)


def _braced(text: str):
    """The first {a,b} of the text, or None."""
    at = text.find("{") if "," in text else -1
    while at >= 0:
        m = _BRACE_BODY.match(text, at)
        if m and "," in re.sub(r"\\.", "", m.group(1)):
            return m
        at = text.find("{", at + 1)
    return None


def _head_of(text: str, at: int) -> int:
    """Where the word begins that has its `{` at `at`; a backslash keeps what follows it in."""
    start, here, after = at, at - 1, (True, False)  # can the word go on from here+1, here+2
    while here >= 0 and any(after):
        c = text[here]
        held = c == "\\" and after[1] and text[here + 1] != "\n"
        fits = held or (after[0] and not (c in _ENDS_A_HEAD or c.isspace()))
        start = here if fits else start
        here, after = here - 1, (fits, after[0])
    return start


def _braces(text: str) -> str:
    """The words of {a,b} written out, for the check only. Bounded: the text of a command that
    nests past the limit is judged as far as it got."""
    for _ in range(_MAX_BRACES):
        m = _braced(text)
        if m is None:
            break
        start = _head_of(text, m.start())
        head, end = text[start : m.start()], _BRACE_TAIL.match(text, m.end()).end()
        parts = re.split(r"(?<!\\),", m.group(1))[:_MAX_BRACES]
        tail = text[m.end() : end]
        text = text[:start] + " ".join(head + p + tail for p in parts) + text[end:]
        if len(text) > 20_000:
            break
    return text


def _fill_in(text: str, every_os: bool = False) -> str:
    """What sh fills in before a program sees its words, for the path check only: variables the
    command sets itself, ${NAME<op>...}, $'...', a quoted echo and braces. Not a shell: what a
    program works out at run time stays out of sight. Off Windows only, unless
    `every_os`: a check that only adds a question (tools/sign_ins.py) reads Git Bash's too."""
    if os.name == "nt" and not every_os:
        return text
    text = _ANSI_C.sub(_unescape, text)
    text = _QUOTED_ECHO.sub(lambda m: (m.group(1) or m.group(2) or "").strip().strip("\"'"), text)
    text = _PARAM_OP.sub(r"${\1}", text)
    for m in list(_ASSIGNED.finditer(text))[:50]:
        name, value = m.group(1), m.group(2)
        if len(value) > 1 and value[0] in "\"'":
            value = value[1:-1].replace(" ", "\\ ")
        if f"${name}" in text or f"${{{name}}}" in text:
            text = re.sub(rf"\$(?:{name}\b|\{{{name}\}})", lambda _m, v=value: v, text[: len(text)])
        if len(text) > 20_000:
            break
    return _braces(text)


def _refused_place(path: str) -> Optional[str]:
    """fs.refused_location for a path as written in a command: resolved against the
    current drive/cwd the way the shell would."""
    try:
        return refused_location(os.path.realpath(path))
    except (OSError, ValueError):
        return None


# MinniCode's own folder inside the root (settings, sessions, the backend
# key's .env): sealed from the file tools by fs.RESERVED_DIRS, so a shell
# command must not be the way around that.
_MEMORY_DIR = re.compile(r"(?:^|(?<=[\s\"'=\\/(,]))\.minni_code(?=[\\/\s\"']|$)", re.IGNORECASE)

# PowerShell accepts any unambiguous prefix of -EncodedCommand, whose argument
# is base64 the gate cannot read. Approving one means approving an opaque
# blob, so refuse the flag outright rather than pretend to have inspected it.
_PS_HOSTS = re.compile(r"\b(?:powershell|pwsh)(?:\.exe)?\b", re.IGNORECASE)
_ENCODED_FLAG = re.compile(r"^-{1,2}e(?:n(?:c(?:o(?:d(?:e(?:d(?:c(?:ommand)?)?)?)?)?)?)?)?$", re.I)


def _encoded_powershell(text: str) -> bool:
    if not _PS_HOSTS.search(text):
        return False
    return any(_ENCODED_FLAG.match(tok) for tok in re.split(r"[\s\"']+", text) if tok)


# Splitting a command into path-ish tokens, to spot a secret file by name.
# fs.py refuses .env and friends in read_file/write_file; the shell had no
# such filter, so `type .env` would dump a credential straight into the model's
# context.
_TOKENS = re.compile(r"[\s\"'=(),;|&<>]+")


# A name for each secrets pattern, to test a wildcard against: `type .en?` would print the
# .env it matched. "*.env" is judged by the real files instead, and so is a wildcard that fits
# ordinary files as well (`*.json`: fs.asks_for_a_secret, handed_on.py, _wildcard_files_reason).
_SECRET_SAMPLES = tuple(pat.replace("*", "x") for pat in SECRET_PATTERNS if pat != "*.env")
_ENV_FILES = 50_000


def _env_file_there(root: str, token: str) -> bool:
    """Whether a `prod.env` a command names is a file here, by itself or below the folder (a
    find, an xargs), and not code (`grep -rn self.env src`). A file somewhere else is judged by
    its path (_alias_or_resolved_reason). Too many files to look through counts as there."""
    if ":" in token:
        return True  # git show HEAD:prod.env
    name = token.replace("\\", "/").rstrip("/").rsplit("/", 1)[-1].lower()
    looked = 0
    try:
        for _here, dirs, files in one_look.walk(root):
            dirs[:] = [d for d in dirs if d not in NOISE_DIRS and d != ".git"]
            if any(fnmatch.fnmatchcase(f.lower(), name) for f in files):
                return True
            looked += len(files)
            if looked > _ENV_FILES:
                return True
    except one_look.TooMany:
        return True
    return False


def _may_be_a_secret(token: str) -> bool:
    """A wildcard whose name fits a secrets file's: `*.json` fits credentials.json."""
    name = token.strip("`").replace("\\", "/").rsplit("/", 1)[-1].lower()
    if token.startswith("-") or name in ("*", "*.*") or not any(c in name for c in "*?["):
        return False
    return any(fnmatch.fnmatchcase(sample.lower(), name) for sample in _SECRET_SAMPLES)


# Not a plain command (plain_wildcards.py), so what the wildcard fits is not known.
NOT_PLAIN = (
    "'{wild}' could stand for a secrets file, and this command does not show what it stands for: "
    "name the files you want, or use the search_files tool"
)


def _secret_reference(text: str, root: str, judged=frozenset()) -> Optional[str]:
    """`judged`: the wildcards that the files they fit decide (plain_wildcards.judged)."""
    for token in _TOKENS.split(text or ""):
        token = token.strip()
        if not token or token.startswith("-"):
            continue
        if is_secret_path(token) and (not may_be_code(token) or _env_file_there(root, token)):
            return token
        if _may_be_a_secret(token):
            wild = token.strip("`").replace("\\", "")
            if asks_for_a_secret(wild.rsplit("/", 1)[-1].lower()) or wild not in judged:
                return token
    return None


_GIT_DIR = re.compile(r"(?:^|[\\/\s\"'=(])\.git(?=[\\/\s\"')]|$)", re.IGNORECASE)
_WRITES_CONFIG = re.compile(
    r"(?:>\s*|\b(?:copy|move|ren|rename|cp|mv|tee|set-content|add-content|out-file|ln|mklink)\b"
    r"[^&|;\n]*)\.minnicode\.json\b",
    re.IGNORECASE,
)


def _path_tokens(text: str):
    for token in _TOKENS.split(text or ""):
        token = token.strip().strip("\"'")
        if token and not token.startswith("-") and "://" not in token:
            yield token


def _program_in_system_folder(root: str, segment: str) -> Optional[str]:
    """The token that runs `segment`, when it is an existing file. A virtualenv's python is a
    link into /usr or /opt on Linux, so `.venv/bin/python -m pytest` lands in a system folder:
    running it is no wider than running python by name. The link's real name is judged too, so
    a link to `shutdown` gets nothing. Only the system-folder refusal is waived, and only for
    this token: arguments, MinniCode's own folders and credential folders stay refused."""
    raw, _word = _first_word(segment)
    if not raw:
        return None
    path = os.path.join(root, os.path.expanduser(raw))
    if not os.path.isfile(path):
        return None
    _raw, real_word = _first_word(f'"{os.path.realpath(path)}"')
    if real_word in SYSTEM_COMMANDS or real_word in LAUNCHER_COMMANDS:
        return None
    return raw


def _colon_only_mid_path(token: str) -> bool:
    """True only for code text such as `:\\n` (what is left of "f(e):\\n" once the quotes and
    brackets split it): every part holding a colon is a bare ":" with no name before it, and
    no name, no stream. A named part with a colon anywhere stays refused, in the middle too,
    since NTFS takes a folder stream there (dir::$INDEX_ALLOCATION\\file)."""
    parts = [p for p in re.split(r"[\\/]", token) if p]
    if parts and re.fullmatch(r"[A-Za-z]:", parts[0]):
        parts = parts[1:]
    with_colon = [p for p in parts if ":" in p]
    return bool(with_colon) and all(p == ":" for p in with_colon)


_SWITCH_WITH_VALUE = re.compile(r"/([A-Za-z?]{1,16}):[^:\\/]*")


def _colon_is_code(cwd: str, token: str) -> bool:
    """True when every colon in `token` is code or a switch, never a stream name:
    - a Windows switch whose value is quoted beside it (`findstr /C:"text"` leaves `/C:`), or
    - a name ending in ONE colon where no file or folder of that name exists (`True:` in
      `python -c "while True:\\n ..."`).
    Windows refuses a name that ends in a lone colon (`sub:\\f.txt` and
    `f.txt:` are invalid names, while `sub::$INDEX_ALLOCATION\\f.txt` and `f.txt::$DATA` open),
    and a colon after a name that exists stays refused, since quotes can join `f.txt:` to a
    `:$DATA` written beside it. Refusing both forms stops a model in the middle of ordinary
    work."""
    switch = _SWITCH_WITH_VALUE.fullmatch(token)
    if switch and not os.path.lexists(os.path.join(cwd, "/" + switch.group(1))):
        return True  # `/C:text`: no file named C at the drive's root, so nothing has a stream
    parts = [p for p in re.split(r"[\\/]", token) if p]
    if parts and re.fullmatch(r"[A-Za-z]:", parts[0]):
        parts = parts[1:]
    seen = False
    for i, part in enumerate(parts):
        if ":" not in part or part == ":":
            seen = seen or part == ":"
            continue
        if part.count(":") != 1 or not part.endswith(":"):
            return False
        if os.path.lexists(os.path.join(cwd, *parts[:i], part[:-1])):
            return False
        seen = True
    return seen


_GIT_WORD = re.compile(r"\bgit\b", re.IGNORECASE)  # `git show HEAD:credentials.json`


def _alias_or_resolved_reason(root: str, text: str, waive: bool = True) -> Optional[str]:
    """Filename aliases (8.3 short names, ADS, trailing dots) are refused by
    form; every remaining path-like token is then RESOLVED against the root
    and judged by where it really lands. The text
    regexes above are the fast path; this is the one the aliases cannot
    talk their way around. `waive`: the text starts a command (_starts_command), so the
    program it runs may live in a system folder."""
    program = _program_in_system_folder(root, text) if waive else None
    takes = windows_names.reads(*_program_run(text)) if waive and os.name == "nt" else ""
    for token in _path_tokens(text):
        token = windows_names.folder_of_packages(token, takes)
        has_separator = "/" in token or "\\" in token
        if ":" in token and is_secret_path(token.rpartition(":")[2]) and _GIT_WORD.search(text):
            return f"'{token}' is a secrets file; its contents must not reach the model"
        # A bare word with a colon is usually an option (no:cacheprovider) or
        # prose (done:); an alternate data stream is name:stream where name
        # is a real file. Pytest node ids (file.py::test) keep working.
        if ":" in token and not has_separator:
            before, _, after = token.partition(":")
            if before and os.path.isfile(os.path.join(root, before)) and not after.startswith(":"):
                return f"'{token}': an alternate data stream hides which file is really read"
            if after.startswith(":$"):
                return f"'{token}': an alternate data stream hides which file is really read"
        if has_separator:
            reason = windows_names.form_reason(root, token, takes)
            if reason and "data stream" in reason and _colon_only_mid_path(token):
                # A stream is only ever the last part of a path; a colon in a middle part is
                # code text ("x):\n" in python -c), a path Windows refuses anyway.
                reason = None
            if reason and "data stream" in reason and _colon_is_code(root, token):
                reason = None
            if reason:
                return f"'{token}': {reason}"
        looks_like_path = has_separator or os.path.exists(os.path.join(root, token))
        if not looks_like_path:
            continue
        real = os.path.realpath(os.path.join(root, os.path.expanduser(token)))
        if is_memory_dir_path(real):
            return ".minni_code/ holds MinniCode's own settings, sessions and keys; hands off"
        why = refused_location(real)
        if why == SYSTEM_FOLDER and token == program:
            program, why = None, None  # the program itself, not a later mention of it
        if why:
            return f"'{token}' is inside {why}"
        if is_secret_path(os.path.basename(real)):
            return f"'{token}' is a secrets file; its contents must not reach the model"
    return None


_WORD_BREAKS = frozenset(" \t\r\n;|&<>()`")
_NESTED = re.compile(r"[\s\"'()]")
_MAX_NESTING = 3


def _shell_words(text: str) -> list[str]:
    """The words of a command as the shell joins them: quotes removed, a backslash escape read
    (sh only; in cmd it is a path separator), split at spaces and operators outside quotes. An
    unclosed quote runs to the end of the text."""
    escapes = os.name != "nt"
    words, word, quote, i = [], [], "", 0
    while i < len(text):
        c = text[i]
        follows = text[i + 1 : i + 2]
        if escapes and c == "\\" and quote != "'" and (not quote or follows in '"\\$`\n'):
            if follows != "\n":
                word.append(follows)
            i += 1
        elif quote:
            if c == quote:
                quote = ""
            else:
                word.append(c)
        elif c in "\"'":
            quote = c
        elif c in _WORD_BREAKS:
            words.append("".join(word))
            word = []
        else:
            word.append(c)
        i += 1
    words.append("".join(word))
    return [w for w in words if w]


def _whole_paths(text: str, nesting: int = 0):
    """Everything in a command that could be one path with a space in it: each shell word, what
    follows its `=` (if=..., --file=...), the same inside a word that is itself a command
    (bash -c '...'), and the text between any two quotes, which also covers quotes nested in a
    "$(...)"."""
    for word in _shell_words(text):
        yield word
        if "=" in word:
            yield word.partition("=")[2]
        if nesting < _MAX_NESTING and word != text and _NESTED.search(word):
            yield from _whole_paths(word, nesting + 1)
    for quote in "\"'":
        if quote in text:
            yield from text.split(quote)


def _spaced_program(root: str, text: str) -> Optional[str]:
    """The program `text` starts with, when it is an existing file named once in the text: the
    same waiver the token checks give (_program_in_system_folder), for a path with a space in it
    ("C:\\Program Files\\Git\\bin\\bash.exe" tools/test.sh). Only the first program:
    the segment split cuts at `;` and at an escaped `^&` or `\\&`, which cmd hands on as an
    argument, so a later "program" may be an argument (`type x ; "C:\\Program Files\\...\\file"`
    would print the file), and a cd before it resolves it somewhere else
    (`cd /d C:\\ && type x ; "Program Files\\...\\file"`). So no later segment
    gets it, only the first, which runs in the root."""
    program = _program_in_system_folder(root, text)
    # Counted as shell words too: `"C:\Program Files\x.exe" C:\"Program Files"\x.exe` names it
    # once in the text and twice to the shell.
    named = sum(1 for word in _shell_words(text) if word.strip() == program)
    return program if program and text.count(program) == 1 and named <= 1 else None


def _whole_path_reason(root: str, text: str, waive: bool) -> Optional[str]:
    """Judges each path as the shell will see it, in one piece. The token checks split at every
    space and quote, so "Library/Application Support/Google/Chrome" is two harmless halves to
    them and `cat` would print the browser's saved logins. Tokens those
    checks already judge whole are left to them, with their exemption for the program itself.
    `waive`: the text starts the whole command, so its spaced program may run (_spaced_program)."""
    seen = set(_path_tokens(text))
    program = _spaced_program(root, text) if waive else None
    for word in _whole_paths(text):
        word = word.strip()
        if not word or word in seen:
            continue
        seen.add(word)
        path = os.path.join(root, os.path.expanduser(word))
        try:
            if not ("/" in word or os.sep in word or os.path.lexists(path)):
                continue
            real = os.path.realpath(path)
            why = refused_location(real)
        except (OSError, ValueError):
            continue
        if is_memory_dir_path(real):
            return ".minni_code/ holds MinniCode's own settings, sessions and keys; hands off"
        if why == SYSTEM_FOLDER and word == program:
            continue  # the program itself; its name was judged, and its arguments still are
        if why:
            return f"'{word}' is inside {why}"
    return None


def _wildcard_reason(root: str, text: str) -> Optional[str]:
    """A path whose wildcard could name a credential folder (Library/App*/Google/Chrome)."""
    for word in _whole_paths(text):
        word = word.strip()
        if not any(c in word for c in "*?["):
            continue
        try:
            why = wildcard_location(os.path.join(root, os.path.expanduser(word)))
        except (OSError, ValueError):
            continue
        if why:
            return f"'{word}' can name a place inside {why}"
    return None


# These print names only, so what a wildcard gives them is never opened; with a pipe or a $(...)
# the names can go to a program that does.
_NAME_LISTERS = frozenset({"ls", "dir", "gls", "echo", "pwd", "true"})
_HANDS_ON = re.compile(r"(?<!\|)\|(?!\|)|`|\$\(|<\(")
_WILD_FILES = 20_000


def _only_lists(text: str) -> bool:
    if _HANDS_ON.search(text):
        return False
    # `echo x > bin/python*` writes to what the wildcard stands for.
    if ">" in text and any(
        re.search(r"[*?\[]", piece[1]) for c in parse(text) for word in c.targets for piece in word
    ):
        return False
    programs = [_program_name(words[0]).lower() for words in _commands(text)]
    return bool(programs) and all(p in _NAME_LISTERS | _CD_COMMANDS for p in programs)


def _filled(cwd: str, word: str):
    """What the shell puts in place of a wildcard. A name with a leading dot is matched too: a
    shell can be told to (dotglob). TooMany at a limit: the command runs because of what is found
    here."""
    path = os.path.join(cwd, os.path.expanduser(word)).replace("[^", "[!")
    folder, name = os.path.split(path)
    patterns = [path] + ([os.path.join(folder, "." + name)] if name[:1] in "*?[" else [])
    for pattern in patterns:
        for n, found in enumerate(one_look.fits(pattern, recursive=True), 1):
            if n > _WILD_FILES:
                raise one_look.TooMany
            yield found


_KEPT = re.compile(r"(?:^|[;&|\s])\w+=[^\s;]*[*?\[]")  # a wildcard in a variable


def _taken_apart(text: str) -> set[str]:
    """`cat $(dirname c*.json/x)`: the wildcards in the folder part of a path, each as a path of
    its own, when a part of the command gets words from another part, which may cut the end off."""
    if not _GIVEN.search(text) and not _KEPT.search(text):
        return set()
    paths = (re.sub(r"^\w+=", "", w.strip()) for w in _whole_paths(text))
    parts = [p.split("/") for p in paths if "/" in p]
    return {
        "/".join(p[:n])
        for p in parts
        for n in range(1, len(p))
        if any(c in p[n - 1] for c in "*?[")
    }


def _wildcard_files_reason(
    cwd: str, text: str, own=frozenset(), every=False, passed: Optional[set] = None
) -> Optional[str]:
    """A wildcard that stands for a file no command may open, judged on the real files behind it
    (the name itself passes the other checks, what it stands for may not). `own`: the words a
    search gets as they are written, whose secrets files handed_on.py judges. `every`: they run
    because of the files, so a link among them and a look that fails are TooMany.
    `passed`: the wildcards of this command that were looked at and may run, each with its folder.
    """
    passed = set() if passed is None else passed
    refused = location_judge()
    for word in {w.strip() for w in _whole_paths(text)} | _taken_apart(text):
        if not any(c in word for c in "*?[") or (cwd, word) in passed:
            continue
        judged = every and word not in own and _may_be_a_secret(word)
        try:
            for found in _filled(cwd, word):
                if judged and handed_on.is_a_link(found):
                    raise handed_on.TooMany  # `cat src/p*`: src/plain may be a key's other name
                real = os.path.realpath(found)
                if is_memory_dir_path(real):
                    return (
                        ".minni_code/ holds MinniCode's own settings, sessions and keys; hands off"
                    )
                why = refused(real)
                if why:
                    shown = os.path.relpath(found, cwd)
                    return f"'{word}' stands for '{shown}' among others, which is inside {why}"
                hidden = os.path.basename(found).startswith(".")
                if is_secret_path(real) and not hidden and word not in own:
                    shown = os.path.relpath(found, cwd)
                    return (
                        f"'{word}' stands for '{shown}' among others, which is a secrets file: "
                        f"{_name_the_files(shown)}"
                    )
        except (OSError, ValueError, re.error):
            if every:
                raise handed_on.TooMany from None
            continue
        passed.add((cwd, word))
    return None


# Another program's record in .minnicode/ (fs.is_record) is readable, so only a command that writes,
# moves or deletes is refused there: one of these programs, or a redirect into it.
_WRITE_PROGRAMS = re.compile(
    r"(?<![\w.-])(?:copy|xcopy|robocopy|move|ren|rename|del|erase|rd|rmdir|mkdir|md|cp|mv|rm|"
    r"tee|touch|truncate|ln|install|rsync|dd|unzip|tar|set-content|add-content|out-file|"
    r"clear-content|new-item|remove-item|move-item|copy-item|rename-item|ni|ri|mi|cpi|rni|sc|ac|"
    r"clc|unlink|shred|trash|sed\s[^|;&]*-i|perl\s[^|;&]*-\w*i|"
    r"g?find\s[^|;&]*\s-(?:delete|fprint0?|fprintf|fls)|"
    r"git\s[^|;&]*?\b(?:rm|mv|checkout|restore|clean))(?:\.exe)?(?![\w.-])",
    re.IGNORECASE,
)
# git clean with -x or -X deletes what git ignores too, and the records are ignored.
_CLEANS_IGNORED = re.compile(r"\bgit\s[^|;&]*?\bclean\s(?:[^|;&]*\s)?-[a-wyzA-WYZ]*[xX]")
_LEAVES_RECORDS = re.compile(r"\s(?:-e|--exclude)[=\s]?[\"']?/?\.minnicode|\s(?:-\w*n|--dry-run)")
CLEANS_RECORDS = (
    "git clean -x would delete .minnicode/ too, where another program keeps its plan: add "
    "-e .minnicode"
)
# A part of a command that is given what it works on by another part.
_GIVEN = re.compile(r"\$|`|\bxargs\b|%\w")
_REDIRECT = re.compile(
    r"(?:(?<!\d)\d+)?>(?:[>|]|&(?![\d-]))?\s*(?!&)(\"[^\"]*\"|'[^']*'|[^\s|&;<>]+)"
)


def _records_in(folder: str) -> list[str]:
    """The records that are in this .minnicode folder now."""
    try:
        return [
            e.name.lower() for e in os.scandir(folder) if is_record(e.name.lower(), not e.is_dir())
        ]
    except OSError:
        return []


def _may_be_record(name: str, last: bool, there: list[str], spelled: bool) -> bool:
    """A name with a wildcard, directly in .minnicode/, may stand for a record: one that is there,
    or, in a folder the command spells out, one that begins like nothing a person may write."""
    if any(fnmatch.fnmatchcase(record, name) for record in there):
        return True
    if not spelled or (last and "." in name):
        return False
    return name[0] in "*?[" or not any(
        fnmatch.fnmatchcase(own, name) for own in OPEN_IN_MINNICODE_DIR
    )


def _names_a_record(cwd: str, word: str) -> bool:
    """`word`, resolved from `cwd`, names another program's record in a .minnicode folder or what
    is in it, or could (a wildcard), or is the .minnicode folder that holds one (a move or delete
    takes it along)."""
    wild = any(c in word for c in "*?[")
    try:
        path = os.path.join(cwd, os.path.expanduser(word))
        path = os.path.normpath(path) if wild else os.path.realpath(path)
    except (OSError, ValueError):
        return False
    path = path.replace("\\", "/")
    if not wild and is_record_path(path):
        return True
    parts = [p for p in path.split("/") if p]
    for i, part in enumerate(parts):
        part = part.lower()
        if not fnmatch.fnmatchcase(MINNICODE_DIR, part):
            continue
        # `*` fits every folder's name: then only a record that is really there counts.
        spelled = part.startswith(".")
        head = path[: len(path) - len("/".join(parts[i:]))]
        there = _records_in(os.path.join(head, MINNICODE_DIR))
        if i == len(parts) - 1:
            if there or (wild and spelled):
                return True
            continue
        name, last = parts[i + 1].lower(), i + 1 == len(parts) - 1
        if any(c in name for c in "*?["):
            if _may_be_record(name, last, there, spelled):
                return True
        elif is_record(name, last) if spelled else name in there:
            return True
    return False


def _record_reason(cwd: str, segment: str) -> Optional[str]:
    """A write, move or delete in another program's record, by any path in the segment, a redirect,
    or the folder the segment runs in."""
    for m in _REDIRECT.finditer(segment):
        if _names_a_record(cwd, m.group(1).strip("\"'")):
            return RECORD_WRITE
    if not _WRITE_PROGRAMS.search(segment):
        return None
    if _CLEANS_IGNORED.search(segment):
        if _LEAVES_RECORDS.search(segment):
            return None
        if _records_in(os.path.join(cwd, MINNICODE_DIR)):
            return CLEANS_RECORDS
    if is_record_path(cwd):
        return RECORD_WRITE
    return RECORD_WRITE if _has_a_record(cwd, segment) else None


def _has_a_record(cwd: str, text: str) -> bool:
    words = {*_path_tokens(text), *(w.strip() for w in _whole_paths(text))}
    return any(w and not w.startswith("-") and _names_a_record(cwd, w) for w in words)


def _given_record_reason(cwd: str, text: str) -> Optional[str]:
    """`for d in .minnicode/runs; do rm -r "$d"; done`: the part that deletes does not name what
    it deletes, so a record that any part of the command names counts."""
    writes = (p for p in _SEGMENT_SPLIT.split(text) if _WRITE_PROGRAMS.search(p))
    if any(_GIVEN.search(part) for part in writes) and _has_a_record(cwd, text):
        return RECORD_WRITE
    return None


# What a search is told to leave out is never read: grep --exclude='.env*' is the way through
# _recursive_reason offers. The one-word form only, so no program takes it for a file.
_LEFT_OUT = re.compile(r"(?<=\s)--exclude(?:-dir)?=(?:'[^']*'|\"[^\"]*\"|[^\s;|&<>()\"']+)")
_GREPS = frozenset({"grep", "egrep", "fgrep", "ggrep", "zgrep"})
_SEARCHERS = frozenset({"rg", "ag", "ack"})
_COPIERS = frozenset({"cp", "gcp", "rsync", "scp", "ditto"})
_SHELLS = frozenset({"sh", "bash", "zsh", "dash", "ksh", "eval"})
_WINDOWS_SHELLS = frozenset({"cmd", "powershell", "pwsh"})
_COMMAND_FLAG = re.compile(r"[-/]c(?:o(?:m(?:m(?:a(?:n(?:d)?)?)?)?)?)?|/[kr]", re.IGNORECASE)


def _command_tail(args: list[str]) -> list[str]:
    """What a shell's -c, cmd's /c or PowerShell's -Command runs when it is written unquoted
    (`cmd /c findstr /s x *`), as one command text; [] when there is no such flag."""
    for i, a in enumerate(args):
        if _COMMAND_FLAG.fullmatch(a):
            rest = args[i + 1 :]
            return [" ".join(f'"{w}"' if " " in w else w for w in rest)] if rest else []
    return []


def _program_name(word: str) -> str:
    """The program a shell word runs, by name. On Windows a full path counts, either slash, any
    case, `.exe` optional, as _first_word reads it: `"C:\\Program Files\\Git\\usr\\bin\\grep.exe"
    -r x ~` must be refused as `grep -r x ~` is, or it reads .ssh. sh splits at `/`
    only and keeps the case."""
    if os.name != "nt":
        return word.rsplit("/", 1)[-1]
    name = word.replace("\\", "/").rstrip("/").rsplit("/", 1)[-1].lower()
    return name[:-4] if name.endswith(".exe") else name


_ITS_WORD_TEXT = r"""(?:\\.|'[^']*'|"(?:\\.|[^"\\])*"|[^\s;|&<>()`"'\\])*"""
_REDIRECTS = re.compile(r"(?:&>>?|<<<|<<-?|<>|[<>]&|>>|>\||[<>])(?!\()[ \t]*")
_REDIRECT_FIRST = re.compile(r"\d*" + _REDIRECTS.pattern + _ITS_WORD_TEXT + r"\s*", re.DOTALL)
_ITS_NUMBER = re.compile(r"(?:^|(?<=[\s;|&()`]))\d+$")  # the 2 of 2>
_ITS_WORD = re.compile(_ITS_WORD_TEXT, re.DOTALL)


def _commands(text: str) -> list[list[str]]:
    """The commands of a text as lists of shell words."""
    return [words for words, _ in _pieces(text) if words]


def _pieces(text: str) -> list[tuple[list[str], str]]:
    """The words of each command of a text, split at operators outside quotes, with the character
    it was split at: `a && b` has a piece without words in the middle. Where a
    redirect goes is no word of the program's: `grep -rn x 2>/dev/null` names no folder, so it
    searches the one it stands in. The text a here-string gives to a shell is one: it runs it."""
    commands, before, fed, start, quote, i = [], "", "", 0, "", 0

    def close(after: str) -> None:
        words = _shell_words(before + text[start:i])
        runs = any(_program_name(word) in _SHELLS | _WINDOWS_SHELLS for word in words)
        commands.append((words + _shell_words(fed) if runs else words, after))

    while i < len(text):
        c = text[i]
        if c == "\\" and quote != "'" and os.name != "nt":
            i += 1
        elif quote:
            quote = "" if c == quote else quote
        elif c in "\"'":
            quote = c
        elif redirect := _REDIRECTS.match(text, i):
            piece, word = text[start:i], _ITS_WORD.match(text, redirect.end())
            before += (piece if c == "&" else _ITS_NUMBER.sub("", piece)) + " "
            start = word.end()
            fed += f" {word.group()}" if redirect.group().startswith("<<<") else ""
            i = start - 1
        elif c in ";|&\n()`":
            close(c)
            before, fed, start = "", "", i + 1
        i += 1
    close("")
    return commands


def without_redirects(command: str) -> str:
    """The command without where its output goes, when that stands in the middle of it: bash reads
    `rm &>/dev/null -r x` as `rm -r x`, and dash as `rm` and a second command, so a check that
    reads a command's text asks about both. The same text when nothing comes after a redirect."""
    text, kept, start, quote, i, middle = command or "", [], 0, "", 0, False
    while i < len(text):
        c = text[i]
        if c == "\\" and quote != "'" and os.name != "nt":
            i += 1
        elif quote:
            quote = "" if c == quote else quote
        elif c in "\"'":
            quote = c
        elif redirect := _REDIRECTS.match(text, i):
            piece = text[start:i]
            piece = piece if c == "&" else _ITS_NUMBER.sub("", piece)
            kept.append(piece.rstrip(" \t") + " ")
            start = _ITS_WORD.match(text, redirect.end()).end()
            start += len(text[start:]) - len(text[start:].lstrip(" \t"))
            middle |= not re.match(r"$|[;|&)<>\r\n]|\d+[<>]", text[start:])
            i = start - 1
        i += 1
    return "".join(kept) + text[start:] if middle else text


def readings(command: str) -> list[str]:
    """The texts a rule about a command's words is asked of: as written, as the shell joins the
    words (flatten), and both without a redirect in the middle (`git 2>&1 push`)."""
    plain = without_redirects(command)
    return list(dict.fromkeys((command or "", flatten(command), plain, flatten(plain))))


def _has_flag(words: list[str], letters: str, *names: str) -> bool:
    for w in words:
        if w.startswith("--"):
            if w.split("=")[0] in names:
                return True
        elif len(w) > 1 and w[0] == "-" and any(c in w[1:] for c in letters):
            return True
    return False


def _reads_below(
    program: str, args: list[str], piped: bool, followed: bool = False
) -> Optional[list[str]]:
    """The words of a command that may be folders it reads everything in, or None when it
    does not read folders. Listing names (ls -R, du, a plain find) is not reading."""
    words = [a for a in args if not a.startswith("-")]
    if program in _GREPS:
        return words if left_out.recursive(args) else None
    if program in _SEARCHERS:
        read = left_out.options(program, args) if program == "rg" else None
        return read[1] if read else words  # not what its -g or -t is given
    if program in _COPIERS:
        if program in ("cp", "gcp") and not _has_flag(args, "rRa", "--recursive", "--archive"):
            return None
        return words[:-1] if len(words) > 1 else words  # the last one is where it goes
    if program in ("tar", "bsdtar", "gtar"):
        mode = args[0] if args and not args[0].startswith("-") else ""
        # Append (r) and update (u) read what they are given as create (c) does.
        creates = any(c in mode for c in "cru") or _has_flag(
            args, "cru", "--create", "--append", "--update"
        )
        # `--directory=x` and `-Cx`; `-C x` is one of the words.
        inside = [m[1] for a in args if (m := re.fullmatch(r"(?:--directory=|-C)(.+)", a))]
        return words + inside if creates else None
    if program in _SENDERS:
        verb = next((n for n, w in enumerate(words) if w in _SENDERS[program]), len(words))
        sent = words[verb + 1 :]
        # What stands before the other side (`s3://b`, `pod:/x`); behind it, it comes from there.
        far = next((n for n, w in enumerate(sent) if re.match(r"[\w./-]+:(?!\\)", w)), 0)
        return sent[:far] or None
    if program in ("zip", "7z", "7za"):
        return words
    if program in ("find", "gfind", "fd"):
        runs = any(a in ("-exec", "-execdir", "-ok", "-okdir", "-x", "-X") for a in args)
        return words if runs or piped else None
    if program in ("ln", "gln"):
        return words if _has_flag(args, "s", "--symbolic") else None
    return _windows_reads_below(program, args, followed)


def _switches(args: list[str]) -> set[str]:
    """cmd's switches among the words, lower case and without the slash (`/S`, `/si`: s, i)."""
    letters = set()
    for a in args:
        if re.fullmatch(r"/[A-Za-z]+", a):
            letters.update(a[1:].lower())
    return letters


def _spec_folder(word: str) -> str:
    """The folder a file spec reads from: `C:\\Users\\me\\*` is C:\\Users\\me, `*` the one here."""
    if not any(c in word for c in "*?"):
        return word
    folder = re.split(r"[\\/](?=[^\\/]*$)", word)
    return folder[0] if len(folder) > 1 else "."


_PS_RECURSE = re.compile(r"-r(?:e(?:c(?:u(?:r(?:s(?:e)?)?)?)?)?)?", re.IGNORECASE)
_PS_LISTERS = frozenset({"get-childitem", "gci", "ls", "dir"})
_SENDERS = {
    **dict.fromkeys(("kubectl", "oc"), frozenset(["cp"])),
    "aws": frozenset(["cp", "mv", "sync"]),
    "gsutil": frozenset(["cp", "mv", "rsync"]),
    "gcloud": frozenset(["cp", "mv", "rsync"]),
    "rclone": frozenset(["copy", "copyto", "move", "moveto", "sync", "bisync"]),
}
_PS_COPIERS = frozenset({"copy-item", "cpi", "copy"})


def _windows_reads_below(program: str, args: list[str], followed: bool) -> Optional[list[str]]:
    """_reads_below for Windows' own tools: findstr /s is a recursive grep, xcopy /s or /e and
    robocopy copy a whole folder, and PowerShell's Get-ChildItem -Recurse piped on (into
    Select-String, Get-Content) or Copy-Item -Recurse read one; Select-String reads what it is
    given (`findstr /s /i aws_secret %USERPROFILE%\\*` among them)."""
    if os.name != "nt":
        return None
    words = [a for a in args if not a.startswith(("/", "-"))]
    if program == "findstr":
        if "s" not in _switches(args):
            return None
        given = any(re.match(r"/[cg]:", a, re.IGNORECASE) for a in args)
        dirs = [a[3:] for a in args if re.match(r"/d:", a, re.IGNORECASE)]
        return [_spec_folder(w) for w in (words if given else words[1:])] + dirs
    if program == "xcopy":
        return [_spec_folder(w) for w in words[:1]] if _switches(args) & {"s", "e"} else None
    if program == "robocopy":
        return words[:1]
    recurse = any(_PS_RECURSE.fullmatch(a) for a in args)
    if program in _PS_LISTERS and recurse and followed:
        return [_spec_folder(w) for w in words] or ["."]
    if program in _PS_COPIERS and recurse:
        return [_spec_folder(w) for w in words[:-1] or words]
    if program in ("select-string", "sls"):
        return [_spec_folder(w) for w in words]
    return None


def _name_the_files(secret: str) -> str:
    return (
        "leave it out by naming the files you want, or pick them with find and ! -name "
        f"'{os.path.basename(secret)}', or use the search_files tool"
    )


def _env_file_below(
    folder: str, program: str, args: list[str], known: bool, every: bool, place=".", fits=None
) -> Optional[str]:
    """A .env in `folder`, or a secrets file one of these words fits (--include='*.json'), that a
    recursive grep or an rg with them would print, or None. `known`: an option after the first
    file is still one. `fits`: which files it looks in at all, when only some. A courtesy for
    ordinary projects, not a wall."""
    names = [name for word in args for _folder, name in handed_on.wildcards_in(word)]
    for found in handed_on.secret_files(folder, names, every, follows=False):
        if fits and not fits(found):
            continue
        if program != "rg":
            printed = left_out.grep_prints(found, args if known else [], place)
        else:
            printed = left_out.rg_prints(found, args) and (
                os.path.basename(found).lower().startswith(".env")  # refused, ignored or not
                or not _rg_ignores(folder, found, args)
            )
        if printed:
            if every and not handed_on.is_a_secrets_file(os.path.join(folder, found)):
                raise handed_on.TooMany  # a link
            return found
    return None


def _rg_ignores(folder: str, path: str, args: list[str]) -> bool:
    """An rg that is not told otherwise skips what .gitignore names, a tracked file too."""
    from minni_code.tools import git

    given = left_out.options("rg", args)
    if given is None or any(name == "u" or name.startswith(("no-", "unr")) for name in given[0]):
        return False
    if os.environ.get("RIPGREP_CONFIG_PATH"):
        return False  # it may say otherwise there, or in an ignore file of its own:
    here = os.path.dirname(os.path.join(os.path.realpath(folder), path))
    while True:
        if any(os.path.exists(os.path.join(here, name)) for name in (".ignore", ".rgignore")):
            return False
        above = os.path.dirname(here)
        if above == here:
            break
        here = above
    try:
        done = git.run_bytes(folder, ["check-ignore", "-q", "--no-index", "--", path], 5)
    except (OSError, ToolError, subprocess.SubprocessError):
        return False
    return done.returncode == 0


def _is_there(cwd: str, word: str) -> bool:
    if any(c in word for c in "*?["):
        return any(True for _ in _filled(cwd, word))
    return os.path.exists(os.path.join(cwd, os.path.expanduser(word)))


def _recursive_reason(
    root: str, text: str, nesting: int = 0, every=False, written: str = ""
) -> Optional[str]:
    """A command that reads every file under a folder: refused when a credential folder is among
    them (`grep -r x ~` reads .ssh), and for a grep that would print a project's .env.
    search_files skips both. `written`: the command before its variables were filled in."""
    pieces = _pieces(text)
    reason = _reads_too_much(root, text, pieces, nesting, every, written, False)
    if reason or not _moves_in_a_group(pieces):
        return reason
    return _reads_too_much(root, text, pieces, nesting, every, written, True)


def _moves_in_a_group(pieces: list[tuple[list[str], str]]) -> bool:
    """A cd that may not move what comes after it: `(cd dist); grep -r x .`, `cd dist & grep`, one
    in a body that may never run (`for i in; do cd dist; done`), and `env cd dist`."""
    before, outer = "", []
    for (words, after), (then, _) in zip(pieces, [*pieces[1:], ([], "")], strict=True):
        search_places.group(outer, before, words, "")
        cd = next((n for n, word in enumerate(words) if word in _CD_COMMANDS), None)
        if cd is not None and (cd or outer or _alone(after, then)):
            return True
        before = after
    return False


def _alone(after: str, then: list[str]) -> bool:
    """A `|` or a `&`, not a `||` or a `&&`."""
    return after in ("|", "&") and bool(then)


def _reads_too_much(
    root: str, text: str, pieces: list, nesting: int, every: bool, written: str, groups: bool
) -> Optional[str]:
    """_recursive_reason, with a cd in a `( )` or in the body of a loop, an if, a `{ }` or a
    function for that group only when `groups`, and else for all that follows, so a group that is
    not read right frees nothing. Then a search whose place is not sure is also asked in `plain`,
    where the command is without each cd that stands behind a word (`if cd dist; then`)."""
    cwd = plain = os.path.realpath(root)
    left = [cwd]  # the folders it was in
    outer: list[tuple[str, str]] = []  # the groups it is in, for search_places.group
    kept: dict[str, str] = {}
    commands = [words for words, _ in pieces if words]
    loops: dict[str, list[str]] = {}
    at = -1
    for n, (words, after) in enumerate(pieces):
        if groups:
            cwd = search_places.group(outer, pieces[n - 1][1] if n else "", words, cwd)
        if not words:
            continue
        at += 1
        search_places.keep(words, cwd, kept)
        if words[0] == "for" and words[2:3] == ["in"]:
            loops[words[1]] = [search_places.settled(w, cwd, kept) for w in words[3:]]
            continue
        whole, words = words, search_places.unwrapped(words, _program_name)
        if not words:
            continue
        program, args = _program_name(words[0]), words[1:]
        here, options_of = cwd, program
        if program == "git":
            # `git grep --no-index` is a plain recursive grep (and `git diff --no-index` prints
            # two folders): the files git does not know are read too.
            args = [search_places.settled(a, here, kept) for a in args]
            args = [search_places.from_the_last(a, left) for a in args]
            found = search_places.git_outside(args, cwd, text, _shell_words, loops)
            if found:
                options_of, folder, args = found
                program, here = "grep", os.path.join(cwd, os.path.expanduser(folder))
        args = [search_places.settled(a, here, kept) for a in args]
        if program in _CD_COMMANDS and not re.search(r"[\\/]", words[0]):
            target = next((w for w in args if not w.startswith("-") and w.lower() != "/d"), "~")
            moved = os.path.realpath(os.path.join(cwd, os.path.expanduser(target)))
            # A cd into a folder that is not there fails, and with `&` or `||` the next command
            # runs where it was: `cd nope & grep -rl x ..` read the home folder.
            gone = groups and (
                _alone(after, [w for ws, _ in pieces[n + 1 : n + 2] for w in ws])
                or search_places.in_a_program(whole[: -len(words)], _program_name)
            )
            if os.path.isdir(moved) and not gone:
                cwd = moved
                left.append(cwd)
            if whole[0] == words[0]:
                moved = os.path.realpath(os.path.join(plain, os.path.expanduser(target)))
                plain = moved if os.path.isdir(moved) else plain
            continue
        if program in _SHELLS | _WINDOWS_SHELLS and nesting < _MAX_NESTING:
            for a in [a for a in args if " " in a] + _command_tail(args):
                reason = _recursive_reason(cwd, a, nesting + 1, every, a)
                if reason:
                    return reason
        if program == "read":
            loops |= {a: ["$"] for a in args if a[:1] != "-"}  # something, never nothing
        piped = any("xargs" in map(_program_name, c[:2]) for c in commands[at + 1 : at + 4])
        places = _reads_below(program, args, piped, followed=at + 1 < len(commands))
        if places is None:
            continue
        folders = []
        for place in places:
            try:
                path = os.path.realpath(os.path.join(here, os.path.expanduser(place)))
                if os.path.isdir(path):
                    folders.append((place, path, ""))
                elif any(c in place for c in "*?["):
                    behind = (os.path.realpath(p) for p in _filled(here, place))
                    folders.extend((place, p, "") for p in behind if os.path.isdir(p))
            except (OSError, ValueError):
                continue
        if program in _GREPS or program in _SEARCHERS:
            named = search_places.named(options_of, args)
            if not folders and not any(
                _is_there(here, p)
                or search_places.is_one_file(place, written)
                or search_places.stays_below(place, p)
                for place in places[1:]
                for p in search_places.filled(place, loops)
            ):
                folders = [(".", here, "")]
            if named is not None:  # not an ag or an ack
                more = _also_searched(options_of, named, here, left, loops, written)
                if groups and search_places.is_unsure(whole, named, loops, written):
                    more.append((".", plain, ""))
                folders += [f for f in more if f[1:] not in {f[1:] for f in folders}]
        for place, path, _spec in folders:
            held = holds_credentials(path)
            if held:
                return (
                    f"'{program}' would read everything under '{place}', {held} credential "
                    "place among it"
                )
        prints = program in _GREPS or program == "rg"
        ordered = not left_out.files_first(text)
        if prints and not (ordered and left_out.names_only(options_of, args)):
            for place, path, spec in folders:
                fits = _git_fits(spec) if spec else None
                found = _env_file_below(path, program, args, ordered, every, place, fits)
                if found:
                    finder = {"git": "git grep", "diff": "git diff"}.get(options_of, program)
                    way = _way_through(
                        finder if finder[:3] in ("rg", "git") else "grep", found, text
                    )
                    return f"'{finder}' would print '{found}': use the search_files tool, or {way}"
    return None


def _also_searched(
    program: str,
    named: list[str],
    here: str,
    left: list[str],
    loops: dict[str, list[str]],
    written: str,
) -> list[tuple[str, str, str]]:
    """(as written, the folder, git's own pattern or "") for what a search looks in and no word of
    the command says: the folder it stands in when it names no other, what a loop's variable
    stands for, a place that is not known, and one that git reads in its own way. `left`: the
    folders the command was in, for a place that says so."""
    found, there, places = [], False, []
    for place in named:
        filled = search_places.filled(place, loops)
        if search_places.is_one_file(place, written):
            there = True
        else:
            there |= any(search_places.stays_below(place, p) for p in filled)
            places += filled
    for place in places:
        above = search_places.unknown_from(place)
        spec = search_places.git_place(place, here) if program == "git" else None
        if search_places.in_the_last(place):
            below = place.partition("/")[2]
            found.extend((place, os.path.join(folder, below), "") for folder in left)
            continue
        if above is not None:
            found.append((place, os.path.join(here, os.path.expanduser(above)), ""))
        elif program == "git" and search_places.only_leaves_out(place):
            continue
        elif spec:
            found.append((place, *spec))
        elif any(c in place for c in "*?["):
            behind = list(_filled(here, place))
            found.extend((place, path, "") for path in behind)
            there |= bool(behind)
            continue
        else:
            found.append((place, os.path.join(here, os.path.expanduser(place)), ""))
            there |= os.path.exists(found[-1][1])
            continue
        there |= bool(spec)
    if not there:
        found.append((".", here, ""))
    return [
        (place, os.path.realpath(folder), spec)
        for place, folder, spec in found
        if os.path.isdir(folder)
    ]


_A_CLASS = re.compile(r"\[[!^]?\]?(?:\[:\w+:\]|[^\]\[])*\[:\w+:\][^\]]*\]")  # `[[:alpha:]_]`


def _git_fits(spec: str):
    """Whether a file below the folder in front of git's own pattern (search_places.git_place) is
    one that it fits: its `*` takes in a `/` and a leading dot. The pattern has a `/` on every
    system, and so has the path (handed_on.secret_files). Any case, as `:(icase)` and the disks of
    macOS and Windows have it."""
    spec = _A_CLASS.sub("?", spec)
    spec = re.sub(r"\\(.)", lambda m: f"[{m[1]}]" if m[1] in "*?[" else m[1], spec)
    spec = spec.replace("[^", "[!").lower()
    return lambda path: fnmatch.fnmatchcase(path.lower(), spec)


_FIND_BRANCHES = re.compile(r"\s(?:-o|-or|-prune|,)\s")


def _way_through(finder: str, env: str, command: str) -> str:
    """How a command that would print `env` does run, by the program that finds the files. The
    pattern has the name's own letters: find and grep tell .ENV from .env."""
    name = os.path.basename(env)
    pattern = f"'{name[:4]}*'" if name.lower().startswith(".env") else f"'{name}'"
    if finder in ("find", "gfind"):
        # Where left_out does not take a `! -name` out, its name is judged as a file asked for.
        if os.name == "nt" or _FIND_BRANCHES.search(command):
            return "pick the files by name (-name '*.py')"
        return f"add ! -name {pattern} to the {finder}, before any -exec"
    return {
        "grep": f"add --exclude={pattern}",
        "tar": f"add --exclude={pattern} before the folder",
        "git": "name the files you want (git ls-files '*.py')",
        "git grep": "leave out what makes it read files that git does not track (--no-index)",
        "git diff": "name two files, not a folder",
        "ls": "leave out its -a" if name[:1] == "." else "name the files you want",
        "rg": f"add -g '!{pattern[1:]}",
    }.get(
        finder,
        (
            "leave out the option that shows hidden files"
            if name[:1] == "."
            else "name the files you want"
        ),
    )


TOO_DEEP = "it runs a command in a command so many times over that this gate cannot follow it"


def _handed_on_reason(root: str, command: str, judged=frozenset()) -> Optional[str]:
    """A .env that one part of the command finds and another prints: `find . -exec cat {} +`."""
    try:
        found = handed_on.printed(root, command, judged)
    except handed_on.TooLong:
        return TOO_DEEP
    except one_look.TooMany:
        if judged or not _only_lists(command):
            raise
        return None  # names on the screen, and nothing takes them: `ls -d /usr/**/x`
    if not found:
        return None
    if re.search(r"[*?\[]", found.finder):
        return (
            f"'{found.program}' would print '{found.env}', a secrets file that '{found.finder}' "
            f"takes in: {_name_the_files(found.env)}"
        )
    from_it = (
        " out of the archive" if found.finder == "tar" else f", which '{found.finder}' hands it"
    )
    return (
        f"'{found.program}' would print '{found.env}'{from_it}: "
        f"{_way_through(found.finder, found.env, command)}, or use the search_files tool"
    )


def _cd_target(segment: str) -> Optional[str]:
    """Where sh's `cd` in this segment goes, quotes and escapes read; None when it names none."""
    if os.name == "nt":
        return None
    words = next(iter(_commands(segment)), [])[1:]
    return next((w for w in words if not w.startswith("-") and w.lower() != "/d"), None)


# Not at the & of 2>&1, or the | of >|.
_SEGMENT_SPLIT = re.compile(r"&&|\|\||(?<!>)\||;|(?<![<>])&|\n|\r")


def _starts_command(text: str) -> list[bool]:
    """For each part of _SEGMENT_SPLIT.split(text): True when the shell starts a command there.
    cmd reads `;` as a space between arguments and `^&` or `^|` as plain text, and sh reads `\\;`
    and `\\&` the same way, so what follows one is an argument of the command before it, never a
    program the gate may waive or a cd that moves the folder (`type x ; C:\\Windows\\win.ini`
    would print the file)."""
    starts = [True]
    escape = "^" if os.name == "nt" else "\\"
    for m in _SEGMENT_SPLIT.finditer(text):
        escaped = m.start() > 0 and text[m.start() - 1] == escape
        starts.append(not (escaped or (os.name == "nt" and m.group(0) == ";")))
    return starts


# Programs that run the command inside WSL's Linux, where the Windows drives are /mnt/c and the
# rest: no path the gate judges is the path the command reaches. The distributions' own
# launchers (`ubuntu run ...`) do the same as wsl.
_WSL_PROGRAMS = re.compile(
    r"wsl|wslg|ubuntu[\d.]*|debian|kali|kali-linux|opensuse-[\w.-]+|sles-[\w.-]+|"
    r"oraclelinux[\w.-]*|almalinux[\w.-]*|fedoraremix|archlinux|pengwin"
)
WSL_REFUSED = (
    "'{word}' runs the command inside WSL's Linux, where this gate cannot tell which of your "
    "folders it reaches (C: is /mnt/c there). Run the command here, or Git Bash by its full path "
    '("C:\\Program Files\\Git\\bin\\bash.exe")'
)


def wsl_launcher(path: str) -> bool:
    """Windows' bash.exe in WindowsApps or System32 starts WSL, not Git Bash."""
    folded = path.replace("/", "\\").lower()
    return "\\windowsapps\\" in folded or "\\system32\\" in folded


def _runs_in_wsl(raw: str, word: str) -> bool:
    """`raw` (as written; `word` its bare name) starts WSL on this Windows machine."""
    if os.name != "nt":
        return False
    if _WSL_PROGRAMS.fullmatch(word):
        return True
    if word != "bash":
        return False
    return wsl_launcher(raw) if re.search(r"[\\/]", raw) else _bash_is_wsl()


def _bash_is_wsl() -> bool:
    """`bash` by its bare name starts WSL here: PATH finds Windows' launcher before Git Bash."""
    path = shutil.which("bash")
    return bool(path) and wsl_launcher(path)


def _past_redirects(segment: str) -> str:
    """`2>/dev/null sudo ls` runs sudo."""
    seg = segment.strip().lstrip("(").strip()
    while m := _REDIRECT_FIRST.match(seg):
        seg = seg[m.end() :]
    return seg


def _first_word(segment: str) -> tuple[str, str]:
    """(raw program token, normalized name) for a command segment. The name is
    the lowercase basename without `.exe`, so `C:\\Windows\\System32\\reg.exe`
    and `reg` are the same command."""
    seg = _past_redirects(segment)
    if not seg:
        return "", ""
    if seg[0] in "\"'":
        end = seg.find(seg[0], 1)
        raw = seg[1:end] if end > 0 else seg[1:]
    else:
        raw = seg.split()[0]
    name = raw.replace("\\", "/").rstrip("/").rsplit("/", 1)[-1].lower()
    return raw, (name[:-4] if name.endswith(".exe") else name)


# `powershell rd ./... -c go`: a word that is no switch ends the shell's own switches.
_TO_THE_COMMAND = re.compile(
    rf"[\"']?\s+(?:-ex\w*\s+\w+\s+|(?!(?:{_COMMAND_FLAG.pattern})\s)[-/][\w:]+\s+)*"
    rf"(?:{_COMMAND_FLAG.pattern})\s+[\"']?",
    re.IGNORECASE,
)


def _program_run(segment: str) -> tuple[str, str]:
    """(the program a segment runs, by the name _first_word gives it, what it is given), behind
    the shell it is handed to (`cmd /c "go test ./..."`)."""
    for _ in range(_MAX_NESTING):
        raw, word = _first_word(segment)
        rest = _past_redirects(segment)
        end = rest.find(raw) + len(raw)
        if word not in _WINDOWS_SHELLS | _SHELLS:
            return word, rest[end:].lstrip("\"'")
        flag = _TO_THE_COMMAND.match(rest, end)
        if not flag:
            break
        segment = rest[flag.end() :]
    return "", ""


# A redirect that writes nowhere.
_NO_TARGET = frozenset({"nul", "/dev/null", "$null"})
# The programs that only read: the ones a command may use on a folder where programs are
# installed. An allowlist, because a list of the programs that write has holes (pwsh -c,
# bash -c, cmd /c, git -C, make, msiexec), and the OS does not stop every write there
# (Homebrew's /usr/local, many /opt and Program Files subfolders).
READERS = frozenset(
    {
        "dir", "ls", "tree", "where", "which", "type", "cat", "more", "head", "tail", "wc",
        "file", "stat", "find", "findstr", "grep", "rg",
        "get-childitem", "gci", "get-content", "gc", "get-item", "gi", "test-path",
        "resolve-path", "select-string", "sls", "get-command",
        # These change no file either: a move between folders, and text for the screen.
        "cd", "chdir", "pushd", "popd", "echo",
    }
)  # fmt: skip
_FD_COPY = re.compile(r"(?:(?<!\d)\d+)?>&\d+")  # 2>&1 writes no file
# What runs a second command inside the first, where no first word shows it.
_HIDDEN_COMMAND = ("`", "$(", "<(", ">(", "${", "^", "@(", "{", "}")
# Four readers have flags that change or run things (find -delete and -exec, rg --pre, tree -o,
# file -C), and a flag can be spelled many ways: quoted, with a backslash, cut short, in a
# cluster of short ones. So for these four only the flags listed here pass, spelled exactly;
# any other word that starts with a dash means the command is not a reader.
_SAFE_FLAGS = {
    "find": frozenset(
        {
            "-name", "-iname", "-path", "-ipath", "-regex", "-iregex", "-type", "-maxdepth",
            "-mindepth", "-newer", "-size", "-mtime", "-mmin", "-empty", "-print", "-print0",
            "-not", "-a", "-o", "-and", "-or", "-L", "-H", "-P",
        }
    ),
    "rg": frozenset(
        {
            "-i", "-n", "-l", "-F", "-w", "-S", "-c", "-e", "-g", "-t", "-uu", "--files",
            "--glob", "--type", "--count", "--hidden", "--no-ignore", "--ignore-case",
            "--fixed-strings", "--files-with-matches", "--line-number",
        }
    ),
    "tree": frozenset({"-L", "-d", "-a", "-f", "-I", "-P", "--dirsfirst"}),
    "file": frozenset({"-b", "-i", "-L", "--brief", "--mime", "--mime-type"}),
}  # fmt: skip


def _safe_flags_only(name: str, segment: str) -> bool:
    """Every word of this reader's segment that the shell would read as a flag is one of its
    safe flags. A backslash or a quote inside a flag is dropped by the shell, so a word is
    judged without them, and a flag that had a backslash in it is refused outright."""
    safe = _SAFE_FLAGS[name]
    for word in segment.split()[1:]:
        if "$" in word:
            return False  # $'-delete' is -delete to bash, and a variable can hold a flag
        plain = word.replace('"', "").replace("'", "")
        if not plain.replace("\\", "").startswith("-"):
            continue
        if "\\" in plain or plain.split("=", 1)[0] not in safe:
            return False
    return True


def only_reads(command: str) -> bool:
    """A command that only reads: every program it starts is one of READERS, it redirects
    into no file, and it hides no second command. Such a command may name a folder where
    programs are installed (fs.reading): `dir` on Program Files, to find what is installed.
    Anything else is judged as before."""
    text = _FD_COPY.sub("", command or "")
    if not text.strip() or any(mark in text for mark in _HIDDEN_COMMAND):
        return False
    if any(m.group(1).strip("\"'").lower() not in _NO_TARGET for m in _REDIRECT.finditer(text)):
        return False
    started = False
    for segment in _SEGMENT_SPLIT.split(text):
        word = _first_word(segment)[1]
        if not word:
            continue
        started = True
        if word not in READERS:
            return False
        if word in _SAFE_FLAGS and not _safe_flags_only(word, segment):
            return False
    return started


TOO_MANY_FILES = (
    "a wildcard in it stands for more files than MinniCode can look through first, and a secrets "
    "file may be among them: name the files you want or a smaller folder, or use the search_files "
    "tool"
)
NOT_READ = (
    "MinniCode could not work out what this command does, so it was not run: write it in smaller "
    "steps, one command at a time"
)
NULL_CHARACTER = "the command has a null character in it, and no shell runs one: write it without"


@one_look.one_question()
def command_escape_reason(root: str, command: str) -> Optional[str]:
    """Why `command` must not run, or None if it may: judged as written and as the shell will
    read it (flatten), and refused if either is refused. What a search is told to skip is taken
    out first (left_out.py), and so is the pattern it looks for (search_patterns.py), the
    project's own Python where it is only run or asked about (own_python.py), and the signs of
    JavaScript in node's code (node_code.py)."""
    if "\0" in (command or ""):
        return NULL_CHARACTER
    try:
        reason = _reason_for(root, command)
    except (interrupt.Interrupted, ToolError):
        raise
    except Exception as e:  # what was not looked at is refused, and in plain words
        eventlog.record("error", f"the command guard: {type(e).__name__}: {e}")
        return NOT_READ
    return one_line(reason) if reason else None  # a file's name in it may hold a line break


def _reason_for(root: str, command: str) -> Optional[str]:
    command = search_patterns.taken_out(command or "", os.path.realpath(root))
    command = own_python.taken_out(command, os.path.realpath(root))
    command = node_code.taken_out(command)
    judged = plain_wildcards.judged(os.path.realpath(root), command or "", _may_be_a_secret)
    if judged:
        judged |= {_expand_env(word) for word in judged}  # ~/src/*.json
        try:
            return _judged_reason(root, command, judged)
        except one_look.TooMany:
            pass  # then its name decides
    try:
        return _judged_reason(root, command, frozenset())
    except one_look.TooMany:
        return NOT_PLAIN.format(wild=min(judged)) if judged else TOO_MANY_FILES


MACHINE = "'{word}' changes the machine, not the project"
# The way through goes in the refusal itself: a model asked to "open" its calculator.html
# otherwise tries `start` again and gives up.
LAUNCHES = (
    "'{word}' launches another program, which this gate cannot inspect. To open a project file (a "
    "page, an image), call run_shell with only its path and background true; to start an app, run "
    "its own command (python app.py) with background true"
)


def machine_reason(command: str) -> Optional[str]:
    """The refusal of a command that starts one of SYSTEM_COMMANDS, by its first word."""
    from minni_code.safety import admin

    words = [_first_word(segment)[1] for segment in _SEGMENT_SPLIT.split(command or "")]
    word = next((w for w in words if w in SYSTEM_COMMANDS), None)
    return MACHINE.format(word=word) if word and not admin.on() else None


# `certutil -hashfile a.exe SHA256` prints the hash of a file. Its other verbs download and install.
_HASHES = re.compile(
    r"[-/]hashfile\s+(?:\"[^\"]*\"|[^\s\"/-]\S*)(?:\s+(?:MD\d|SHA\d+))?", re.IGNORECASE
)


def _program_reason(word: str, given: str) -> Optional[str]:
    """Why no command may start this program with these words, or None."""
    from minni_code.safety import admin

    if word == "certutil" and _HASHES.fullmatch(given.strip()):
        return None
    if word in SYSTEM_COMMANDS and not admin.on():
        return MACHINE.format(word=word)
    return LAUNCHES.format(word=word) if word in LAUNCHER_COMMANDS else None


def _inner_reason(root: str, command: str, own, judged: frozenset[str]) -> Optional[str]:
    """The refusal of a command inside this one (inner_commands.py), each judged in the folder it
    runs in, and of a machine command behind `env` or `if`. On Windows only where a bash reads it:
    cmd's and PowerShell's quotes and backticks are others."""
    if os.name == "nt" and not re.search(r"\b(?:ba)?sh\b", command):
        return None
    texts, words, lost = inner_commands.read(command, os.path.realpath(root))
    if lost:
        return TOO_DEEP
    if "case" not in command:  # `mount)` in a case is a word, and no program
        name = lambda word: _first_word(shlex.quote(word))[1]  # noqa: E731
        for word, *given in inner_commands.programs(words, name):
            reason = _program_reason(name(word), " ".join(given))
            if reason:
                return reason
    for text, cwds in texts:
        searched = left_out.find_tests(text)
        named = left_out.excludes(searched)
        for cwd in {cwd or root for cwd in cwds}:
            reason = _escape_reason(cwd, named, searched, own, judged)
            if reason:
                return reason
    return None


def _judged_reason(root: str, command: str, judged: frozenset[str]) -> Optional[str]:
    from minni_code.tools import fs

    flat = flatten(command)
    searched = left_out.find_tests(command or "")
    named = left_out.excludes(searched)
    # Read before flatten takes the quotes out.
    own = handed_on.own_wildcards(command or "", judged)
    with fs.reading(only_reads(command or "") and only_reads(flat or "")):
        reason = _escape_reason(root, named, searched, own, judged)
        if reason is None and flat != (command or ""):
            reason = _escape_reason(root, flatten(named), flatten(searched), own, judged)
        plain = without_redirects(named)
        if reason is None and plain != named:
            reason = _escape_reason(root, plain, without_redirects(searched), own, judged)
    reason = reason or _inner_reason(root, command or "", own, judged)
    reason = reason or _handed_on_reason(root, command or "", judged)
    if reason is None:
        copied = copies.printed(root, command or "")
        reason = NOT_PLAIN.format(wild=copied) if copied else None
    if reason is None:
        reason = written_links.reason(root, command or "")
    reason = reason or given_out.reason(root, command or "")
    if reason is None and wildcards.ON:
        taken = wildcards.taken_in(root, _expand_env(command or ""))
        if taken:
            reason = (
                f"'{taken[0]}' takes in '{taken[1]}', a secrets file here: name the files you "
                "want (*.py, not *), or use the search_files tool"
            )
    return reason


# The folder the command is in by then, not the one MinniCode was started in.
_THIS_FOLDER = re.compile(r"(?:\$PWD|\$\{PWD\}|\$\(pwd\)|`pwd`)(?=[/\"'\s;|&)]|$)")


def _escape_reason(
    root: str, command: str, searched: str, own=frozenset(), judged=frozenset()
) -> Optional[str]:
    """`searched`: the command with its --exclude words, which say what a recursive grep prints.
    `own`: _wildcard_files_reason. `judged`: _secret_reference."""
    text = _THIS_FOLDER.sub(".", plain_wildcards.THIS_FOLDER.sub(".", command or ""))
    marked = search_places.with_marks(searched)
    marked = _THIS_FOLDER.sub(".", plain_wildcards.THIS_FOLDER.sub(".", marked))
    from minni_code.safety import admin

    # Admin mode lets machine commands, cmdlets and the registry through; paths are still
    # judged (credential folders, MinniCode's own home) by fs.refused_location.
    admin_on = admin.on()

    # The program being run may live in a refused folder (python under Program Files):
    # executing it is no wider than running it by name from PATH. Its NAME is still
    # checked against SYSTEM_COMMANDS. Arguments get no such exemption.
    programs: set[str] = set()
    starts = _starts_command(text)
    for at, segment in enumerate(_SEGMENT_SPLIT.split(text)):
        raw, word = _first_word(segment)
        if not word:
            continue
        if _runs_in_wsl(raw, word):
            return WSL_REFUSED.format(word=word)
        reason = _program_reason(word, _past_redirects(segment)[len(raw) :])
        if reason:
            return reason
        # Not after `;` or `^&`: there it is an argument (`type x ; C:\Windows\win.ini`).
        if starts[at] and os.path.isabs(raw) and os.path.isfile(raw):
            programs.add(os.path.normcase(raw))

    if _SYSTEM_CMDLETS.search(text) and not admin_on:
        return "that PowerShell cmdlet changes the machine, not the project"
    if _REGISTRY.search(text) and not admin_on:
        return "the Windows registry is not a project file"
    if _PIPED_DECODE.search(text):
        return "a base64 text piped into a shell hides what would actually run"
    if _encoded_powershell(text):
        return "a base64 -EncodedCommand hides what would actually run"
    m = _UNC.search(text)
    if m:
        return f"network path '{m.group(0)}' is not on this machine"
    if _MEMORY_DIR.search(text):
        return ".minni_code/ holds MinniCode's own settings, sessions and keys; hands off"
    if _GIT_DIR.search(text):
        # The file tools never reach .git/ (fs.RESERVED_DIRS); by name, neither does a command.
        return ".git/ is git's own folder (hooks and config run programs); use git commands"
    if _WRITES_CONFIG.search(text):
        return ".minnicode.json sets what runs without asking; only the user changes it"

    expanded = _expand_env(_fill_in(text))
    reason = _recursive_reason(
        root,
        _expand_env(_fill_in(marked)),
        every=bool(judged),
        written=searched,
    )
    if reason:
        return reason
    expanded = _LEFT_OUT.sub("", expanded)
    candidates: list[str] = []
    for m in _ABS_WINDOWS.finditer(expanded):
        candidates.append(next(g for g in m.groups() if g))
    candidates.extend(m.group(1) for m in _ABS_POSIX.finditer(expanded))
    candidates.extend(_drive_root_paths(expanded))
    for path in candidates:
        if os.path.normcase(path) in programs:
            continue
        why = _refused_place(path)
        if why:
            return f"'{path}' is inside {why}"

    # A path that holds credentials, wherever it is.
    secret = _secret_reference(expanded, root, judged)
    if secret and _may_be_a_secret(secret) and not asks_for_a_secret(os.path.basename(secret)):
        return NOT_PLAIN.format(wild=secret)
    if secret:
        return f"'{secret}' is a secrets file; its contents must not reach the model"
    return _cd_chain_reason(root, expanded, own, every=bool(judged))


def _after_first_cd(cwd: str, text: str) -> tuple[str, str]:
    """(the folder, the rest) of `cd src && cat *.json`, whose wildcard is src's; as given when the
    text does not start with a cd into a folder that is there. Not in cmd, where a cd to another
    drive succeeds and moves nothing."""
    first = re.match(r"\s*cd\s[^;|&<>()\n]+&&", text) if os.name != "nt" else None
    target = _cd_target(first.group()) if first else None
    folder = os.path.join(cwd, os.path.expanduser(target)) if target else ""
    if not folder or not os.path.isdir(folder):
        return cwd, text
    return os.path.realpath(folder), text[first.end() :]


_CD_COMMANDS = {"cd", "chdir", "pushd", "set-location", "sl"}
_CD_FLAGS = re.compile(r"^(?:/d|-path|-literalpath)\s+", re.IGNORECASE)


def _cd_chain_reason(root: str, expanded: str, own=frozenset(), every=False) -> Optional[str]:
    """Every relative path in a command lands in the folder the command is in at that point,
    not the working root: `cd .. && cd .. && type Windows\\win.ini` or `cd %USERPROFILE% &&
    type .aws\\credentials` would pass a gate that resolved them against the root. So the
    segments are walked in order, a cd moves the folder they resolve
    against, and the folder a cd lands in is itself judged."""
    cwd = os.path.realpath(root)
    # Whole text first: the split below cuts a quoted path that has an operator in it.
    reason = _whole_path_reason(cwd, expanded, waive=True) or _wildcard_reason(cwd, expanded)
    if reason:
        return reason
    files_reason = (lambda *a: None) if _only_lists(expanded) else _wildcard_files_reason
    passed: set = set()
    reason = files_reason(*_after_first_cd(cwd, expanded), own, every, passed)
    if reason:
        return reason
    reason = _given_record_reason(*_after_first_cd(cwd, expanded))
    if reason:
        return reason
    starts = _starts_command(expanded)
    for at, segment in enumerate(_SEGMENT_SPLIT.split(expanded)):
        raw, word = _first_word(segment)
        if word in _CD_COMMANDS and starts[at]:
            rest = _past_redirects(segment)[len(raw) :].strip()
            rest = _CD_FLAGS.sub("", rest).strip().strip("\"'")
            # No target: home on POSIX, the current folder in cmd; judge the wider one.
            target = _cd_target(segment) or rest or os.path.expanduser("~")
            try:
                cwd = os.path.realpath(os.path.join(cwd, os.path.expanduser(target)))
            except (OSError, ValueError):
                return f"'{segment.strip()}' moves to a folder this gate cannot resolve"
            if is_memory_dir_path(cwd):
                return ".minni_code/ holds MinniCode's own settings, sessions and keys; hands off"
            why = refused_location(cwd)
            if why:
                return f"'{segment.strip()}' moves into {why}"
            continue
        reason = (
            _alias_or_resolved_reason(cwd, segment, waive=starts[at])
            or _whole_path_reason(cwd, segment, waive=at == 0)
            or _wildcard_reason(cwd, segment)
            or files_reason(cwd, segment, own, every, passed)
            or _record_reason(cwd, segment)
            or old_git.reason(root, cwd, segment)
        )
        if reason:
            return reason
    return None


def check_command(root: str, command: str) -> None:
    reason = command_escape_reason(root, command)
    if reason and ("search_files" in reason or reason in (NULL_CHARACTER, NOT_READ)):
        raise ToolError(f"Refused: {reason}.")  # the way through is in the reason
    if reason == RECORD_WRITE:
        raise ToolError(f"Refused: {reason}")
    if reason and "is a secrets file" in reason:
        # Not a path problem: a location hint would send the model looking
        # for another spelling of the same file.
        raise ToolError(f"Refused: {reason}. Ask the user to handle it themselves.")
    if reason:
        raise ToolError(
            f"Refused: {reason}. MinniCode never touches system folders, its own folders, "
            "credential folders or network paths; use another location."
        )


# Metacharacters that turn one command into several. An auto-approve entry
# ("python -m pytest") must never approve what comes after one of these:
# prefix matching alone would let `python -m pytest & echo pwned > x` run with
# no prompt at all, because it does start with the approved prefix. Approval is
# per command, so a chained command is a new one.
_OPERATORS = re.compile(r"[;&|<>\n\r`]|\$\(")


def has_shell_operators(command: str) -> bool:
    return bool(_OPERATORS.search(command or ""))


# The environment a child process gets. MinniCode's own backend key, and any
# other credential the user happens to have exported, must not be readable by
# a command the model chose: `set MINNI_API_KEY` would print it straight into
# the conversation, and from there into the session file. The
# git and gh tools have their own subprocess calls and keep the full
# environment, because they legitimately need the user's credential helper.
_SECRET_ENV_PREFIXES = (
    "MINNI_",
    "PRIME_AI_",
    "ANTHROPIC_",
    "NVIDIA_",
    "OPENAI_",
    "OPENROUTER_",
    "CEREBRAS_",
    "GROQ_",
    "HF_",
    "GH_",
    "GITHUB_",
    "AWS_",
    "AZURE_",
)
_SECRET_ENV_MARKERS = (
    "API_KEY",
    "APIKEY",
    "TOKEN",
    "SECRET",
    "PASSWORD",
    "PASSWD",
    "CREDENTIAL",
    "PRIVATE_KEY",
    # A connection string or DSN carries its password; npm keeps a registry login in
    # NPM_CONFIG__AUTH (without these, DATABASE_URL, STRIPE_KEY, SENTRY_DSN and
    # NPM_CONFIG__AUTH would reach every command). SSH_AUTH_SOCK has one underscore and stays.
    "DATABASE_URL",
    "CONNECTION_STRING",
    "__AUTH",
)
_SECRET_ENV_SUFFIXES = ("_KEY", "_PAT", "_DSN")


def secret_env_name(name: str) -> bool:
    """True for an environment variable that may hold a credential: never given to a child."""
    upper = name.upper()
    return (
        upper.startswith(_SECRET_ENV_PREFIXES)
        or any(marker in upper for marker in _SECRET_ENV_MARKERS)
        or upper.endswith(_SECRET_ENV_SUFFIXES)
    )


def _git_ignores_bare_folders(env: dict) -> None:
    """Git in a command uses a repository only where there is a `.git`, or the one named with
    --git-dir: a plain folder of a cloned repo that only looks like a repository is not one.
    Added after any settings the user passes the same way; git before 2.38
    ignores it, and old_git.py refuses the command instead."""
    try:
        count = max(0, int(env.get("GIT_CONFIG_COUNT") or 0))
    except ValueError:
        count = 0
    env[f"GIT_CONFIG_KEY_{count}"] = "safe.bareRepository"
    env[f"GIT_CONFIG_VALUE_{count}"] = "explicit"
    env["GIT_CONFIG_COUNT"] = str(count + 1)


def child_env() -> dict:
    env = os.environ.copy()
    for name in list(env):
        if secret_env_name(name):
            del env[name]
    # Python in a command prints UTF-8, which decode_output reads first. On Windows its pipe
    # was the console code page (cp1252), and a source file with an arrow in it crashed the
    # model's `python -c` reads with UnicodeEncodeError, each one a wasted round. A user's own
    # setting wins.
    env.setdefault("PYTHONIOENCODING", "utf-8")
    _git_ignores_bare_folders(env)
    from minni_code.safety import child_rules

    if child_rules.is_child():
        env = child_rules.tool_env(env)  # a child agent's commands cannot sign in anywhere
    return env


def execute(root: str, command: str, timeout: int = DEFAULT_TIMEOUT) -> tuple[int, str]:
    """Run a command in the root and return (exit code, full combined output).
    For tools that need to parse the whole output (run_tests)."""
    assert_allowed_root(root)
    check_command(root, command)
    timeout = max(1, min(int(timeout or DEFAULT_TIMEOUT), MAX_TIMEOUT))
    code, output, how = _run_process(command, root, timeout)
    if how == "timeout":
        return 124, f"{_stopped(output)}\n[timed out after {timeout}s]".lstrip()
    if how == "interrupted":
        return 130, f"{_stopped(output)}\n{INTERRUPTED_NOTE}".lstrip()
    return code, output


def _tool_named(command: str) -> Optional[str]:
    """The MinniCode tool a command names as its program, or None. A model ran
    `stop_background 24868` as a shell command and the room's last task stalled after the
    failure. No real program here has a tool's name."""
    words = (command or "").strip().split(None, 1)
    if not words:
        return None
    from minni_code.tools.schemas import TOOL_SCHEMAS

    names = {t["function"]["name"] for t in TOOL_SCHEMAS}
    return words[0] if words[0] in names and "_" in words[0] else None


# A check sent as python -c "<several lines>": cmd.exe runs only up to the first line break, so
# it runs `python -c "` with nothing in it and comes back "exit code: 0" with no output. A model
# takes that as a pass and reports a fix as checked that nothing has run.
ONE_LINE_ONLY = (
    "Not run: this command has a line break, and Windows cmd.exe runs only its first line, so "
    "the rest would be dropped and it would still report exit code 0. For code, write it to a "
    'file with write_file and run that file ("python check.py"), then delete the file. For '
    "several commands, join them with && on one line."
)


def _has_line_break(command: str) -> bool:
    """True when a command holds a line break that is not just its end."""
    text = command.strip()
    return chr(10) in text or chr(13) in text


def run_shell(
    root: str,
    command: str,
    cwd: str = None,
    timeout: int = DEFAULT_TIMEOUT,
    background: bool = False,
    admin: bool = False,
    window: bool = False,
) -> str:
    named = _tool_named(command)
    if named:
        raise ToolError(
            f"{named} is a MinniCode tool, not a shell command: call the {named} tool "
            "instead of run_shell."
        )
    assert_allowed_root(root)
    workdir = _resolve(root, cwd) if cwd else root
    if not os.path.isdir(workdir):
        from minni_code.tools.fs import missing_dir

        raise missing_dir(cwd, workdir)
    wanted_window = window is True or str(window).lower() == "true"
    window_why = window_note(window)
    window = wanted_window and not window_why
    if wanted_window:
        background = True  # a window is a background start the person can watch
    elevated = admin is True or str(admin).lower() == "true"
    if elevated:
        admin_refusal(background)
    # Relative paths in the command land in workdir, so the gate resolves them there.
    check_command(workdir, command)
    if os.name == "nt" and _has_line_break(command):
        raise ToolError(ONE_LINE_ONLY)
    command, note = browser_file_urls(workdir, command)
    background = background is True or str(background).lower() == "true"
    # A background lone path stays the passive-file opener (_open_project_file), never a run.
    script_note = ""
    if not background:
        command, script_note = script_command(workdir, command)
    if (elevated or background) and interrupt.interrupted():  # neither waits, so neither looks
        ran.ended(ran.STOPPED)
        return INTERRUPTED_NOTE
    if elevated:
        try:
            timeout = max(1, min(int(timeout or DEFAULT_TIMEOUT), MAX_TIMEOUT))
        except (TypeError, ValueError) as e:
            raise ToolError(f"timeout must be a number of seconds, got {timeout!r}") from e
        return note + script_note + run_elevated(command, workdir, timeout)
    if background is True or str(background).lower() == "true":
        opened = None if wanted_window else _open_project_file(root, workdir, command)
        if opened is not None:
            return opened
        return note + script_note + window_why + _launch(command, workdir, window=window)

    try:
        timeout = int(timeout or DEFAULT_TIMEOUT)
    except (TypeError, ValueError) as e:
        raise ToolError(f"timeout must be a number of seconds, got {timeout!r}") from e
    timeout = max(1, min(timeout, MAX_TIMEOUT))

    code, output, how = _run_process(command, workdir, timeout)
    if how == "timeout":
        return toolresult.Failure(
            f"[timed out after {timeout}s -- pass a larger 'timeout' (max {MAX_TIMEOUT}) "
            "if the command legitimately needs longer]"
        )
    if how == "interrupted":
        return f"{INTERRUPTED_NOTE}\n{_truncate_output(_stopped(output)).strip()}".strip()
    if _is_pytest_command(command) and not has_shell_operators(command):
        # With no test command configured the model runs pytest through run_shell; the
        # result line and the failure lines are what it needs, not 4,000 chars of dots
        # and headers. Same condensation as run_tests. A chained command keeps its whole
        # output, or `pytest -q && python app.py 2 3` would lose the app's output.
        from minni_code.tools.testing import summarize_output

        return note + script_note + summarize_output(output, code)
    return f"{note}{script_note}exit code: {code}\n{_truncate_output(output).strip()}"


_ANSI = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")


def powershell_host() -> Optional[str]:
    """The PowerShell that runs a /run line on Windows, by its full path: PowerShell 7 when it
    is on PATH (never from the current folder, core/winpath.py), else Windows PowerShell in the
    system folder. None when neither is there."""
    from minni_code.core import winpath

    found = winpath.which("pwsh")
    if found:
        return str(found)
    system = os.environ.get("SystemRoot") or os.environ.get("WINDIR") or "C:" + os.sep + "Windows"
    builtin = os.path.join(system, "System32", "WindowsPowerShell", "v1.0", "powershell.exe")
    return builtin if os.path.isfile(builtin) else None


def run_powershell_line(root: str, line: str, timeout: int = MAX_TIMEOUT) -> str:
    """One PowerShell line the person chose to run with /run (engine/run_blocks.py). The
    terminal's `!` goes to cmd.exe, which cannot read a PowerShell line, so this starts
    PowerShell itself with the line as one argument: no cmd between, no quoting to get wrong.
    The gate reads the line first, as it reads every command (check_command). Returns what
    run_shell returns: "exit code: N" and the output."""
    assert_allowed_root(root)
    check_command(root, line)
    if _has_line_break(line):
        raise ToolError(ONE_LINE_ONLY)
    host = powershell_host()
    if host is None:
        raise ToolError("PowerShell was not found on this computer.")
    argv = [host, "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", line]
    code, output, how = _run_process(argv, root, max(1, min(int(timeout), MAX_TIMEOUT)))
    # PowerShell 7 colours a table's header even into a pipe; shown as text that is "[32;1m".
    output = _ANSI.sub("", output)
    if how == "timeout":
        return toolresult.Failure(f"[timed out after {timeout}s]")
    if how == "interrupted":
        return f"{INTERRUPTED_NOTE}\n{_truncate_output(_stopped(output)).strip()}".strip()
    return f"exit code: {code}\n{_truncate_output(output).strip()}"


# Browsers by program name (_program_name: no folder, no .exe, lower case on Windows).
BROWSERS = frozenset(
    {
        "chrome",
        "google-chrome",
        "google-chrome-stable",
        "chromium",
        "chromium-browser",
        "msedge",
        "microsoft-edge",
        "firefox",
        "brave",
        "brave-browser",
        "opera",
        "vivaldi",
    }
)


def browser_file_urls(workdir: str, command: str) -> tuple[str, str]:
    """(command, note): a browser given a file of the folder by a relative path gets it as a
    file:/// URL, and the note says so. A browser reads `site\\index.html` as a web address and
    shows "This site can't be reached". Only a plain command whose program is a browser, and only an
    argument that is an existing file under workdir; options, URLs and anything else are left as
    written. The rewritten command reaches the same file the gate already judged."""
    if not command or has_shell_operators(command):
        return command, ""
    import pathlib

    words = re.findall(r'"[^"]*"|\'[^\']*\'|\S+', command)
    if not words or _program_name(words[0].strip("\"'")) not in BROWSERS:
        return command, ""
    changed = []
    for i, word in enumerate(words[1:], 1):
        bare = word[1:-1] if word[:1] in "\"'" and word[-1:] == word[:1] else word
        if not bare or bare.startswith("-") or "://" in bare or bare.startswith("about:"):
            continue
        if os.path.isabs(bare):
            continue  # a full path: the browser finds it
        target = os.path.abspath(os.path.join(workdir, bare))
        if not os.path.isfile(target):
            continue
        url = pathlib.Path(target).as_uri()
        words[i] = f'"{url}"'
        changed.append((bare, url))
    if not changed:
        return command, ""
    note = "".join(
        f"(opened {bare} as {url}: a browser reads a relative path as a web address)\n"
        for bare, url in changed
    )
    return " ".join(words), note


_SCRIPT_WORDS = re.compile(r'"[^"]*"|\S+')


def _git_bash() -> Optional[str]:
    """Git for Windows' bash.exe, found from git on PATH, or None. Never WSL's bash (C: is
    /mnt/c there, so no path the gate judged is the one reached)."""
    git = shutil.which("git")
    if not git:
        return None
    # git.exe sits in Git\cmd, Git\bin or Git\mingw64\bin: look up to three folders above it.
    folder = os.path.dirname(os.path.realpath(git))
    for _ in range(3):
        folder = os.path.dirname(folder)
        for candidate in (
            os.path.join(folder, "bin", "bash.exe"),
            os.path.join(folder, "usr", "bin", "bash.exe"),
        ):
            if os.path.isfile(candidate) and not wsl_launcher(candidate):
                return candidate
    return None


def script_command(workdir: str, command: str, platform: Optional[str] = None) -> tuple[str, str]:
    """(command, note): a script the model wrote runs the way its kind needs on Windows. cmd
    opens a bare
    `build.ps1` in Notepad and Windows blocks scripts by default, so a .ps1 runs through
    `powershell -NoProfile -ExecutionPolicy Bypass -File` (this process only, never the
    machine's policy), and `powershell -File x.ps1` gets the same flag; a bare `run.sh` runs in
    Git's bash. Only a plain command (no shell operator) whose script is an existing file; the
    gate has already judged the command as written, and the script's path is the same file."""
    if (platform or sys.platform) != "win32" or not command or has_shell_operators(command):
        return command, ""
    words = _SCRIPT_WORDS.findall(command.strip())
    if not words:
        return command, ""
    first = words[0].strip('"')
    path = os.path.abspath(os.path.join(workdir, first))
    lower = first.lower()
    if lower.endswith(".ps1") and os.path.isfile(path):
        new = ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", f'"{path}"']
        return " ".join(new + words[1:]), (
            f"(ran {first} with powershell -ExecutionPolicy Bypass -File: from cmd a .ps1 opens "
            "in Notepad, and Windows blocks scripts by default)\n"
        )
    if lower.endswith(".sh") and os.path.isfile(path):
        bash = _git_bash()
        if bash:
            return (
                " ".join([f'"{bash}"', f'"{path}"'] + words[1:]),
                f"(ran {first} in Git's bash)\n",
            )
        return command, ""
    if _program_name(first) in ("powershell", "pwsh"):
        flags = [w.lower() for w in words[1:]]
        has_file = any(f in ("-file", "-f") for f in flags)
        has_policy = any(f.startswith("-executionpolicy") or f in ("-ep", "-ex") for f in flags)
        if has_file and not has_policy:
            return " ".join([words[0], "-ExecutionPolicy", "Bypass"] + words[1:]), ""
    return command, ""


ADMIN_OFF = (
    "Admin mode is off, so nothing runs as administrator. The user turns it on in /settings "
    "(Session, Admin mode); run the command without admin, or ask them."
)
ADMIN_DECLINED = "The Windows admin prompt was declined: nothing ran."


def admin_refusal(background=False) -> None:
    """Raise when an elevated run cannot happen: admin mode off, not Windows, or a background
    start (an elevated app is the user's own window; nothing here could stop it)."""
    from minni_code.safety import admin

    if not admin.on():
        raise ToolError(ADMIN_OFF)
    if sys.platform != "win32":
        raise ToolError("Running as administrator is Windows-only for now; run it without admin.")
    if background is True or str(background).lower() == "true":
        raise ToolError("An admin command cannot run in the background; run it and wait.")


def elevated_script(command: str, cwd: str, out: str) -> str:
    """The batch file the elevated cmd runs: into cwd, the command, everything it prints into
    `out`, its exit code kept. The command is one line of its own, as cmd reads it from a
    prompt, except that in a batch file `%%` is a single `%`."""
    return (
        "@echo off\r\n"
        f'cd /d "{cwd}"\r\n'
        f'call :run > "{out}" 2>&1\r\n'
        "exit /b %ERRORLEVEL%\r\n"
        ":run\r\n"
        f"{command}\r\n"
        "exit /b %ERRORLEVEL%\r\n"
    )


def elevated_launcher(script: str) -> list:
    """Windows PowerShell starting `script` through UAC (Start-Process -Verb RunAs) and waiting
    for it. Windows shows its own prompt: that prompt is the approval (admin.py). A declined
    prompt makes Start-Process fail, which exits 1223 (ERROR_CANCELLED)."""
    quoted = script.replace("'", "''")
    ps = (
        "try { $p = Start-Process -FilePath 'cmd.exe' "
        f"-ArgumentList '/d','/c','\"{quoted}\"' "
        "-Verb RunAs -WindowStyle Hidden -Wait -PassThru -ErrorAction Stop; exit $p.ExitCode } "
        "catch { exit 1223 }"
    )
    return ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", ps]


def run_elevated(command: str, cwd: str, timeout: int) -> str:
    """Run `command` as administrator after Windows' UAC prompt and return its exit code and
    output, as run_shell does. On a timeout the elevated command may still be running: this
    process is not elevated and cannot stop it, and the result says so."""
    import tempfile

    folder = tempfile.mkdtemp(prefix="minnicode-admin-")
    script = os.path.join(folder, "run.cmd")
    out = os.path.join(folder, "output.txt")
    try:
        with open(script, "w", encoding="utf-8", newline="") as f:
            f.write(elevated_script(command, cwd, out))
        try:
            done = subprocess.run(
                elevated_launcher(script),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=timeout,
            )
        except subprocess.TimeoutExpired:
            ran.ended(ran.TIMED_OUT)
            return toolresult.Failure(
                f"[timed out after {timeout}s: the admin command may still be running; "
                "MinniCode cannot stop a process that runs as administrator]"
            )
        if done.returncode == 1223:
            ran.ended(ran.DECLINED)
            return ADMIN_DECLINED
        try:
            output = decode_output(kept_output.read_file_part(out, 0)[0])
        except OSError:
            output = ""
        ran.exited(done.returncode)
        return f"(ran as administrator)\nexit code: {done.returncode}\n" + (
            _truncate_output(output).strip()
        )
    finally:
        import shutil

        shutil.rmtree(folder, ignore_errors=True)


def _is_pytest_command(command: str) -> bool:
    lowered = command.strip().lower()
    return lowered.startswith("pytest") or " -m pytest" in lowered or lowered.endswith("pytest")


# A one-shot run (`minnicode -p`, set by session_life.start_session): what it starts in the
# background ends with it.
ONE_SHOT = False
# How long a background launch is watched for an early exit (a crash on start).
LAUNCH_GRACE_S = 2.0

# pid -> {"proc": Popen, "command": str, "started": float}: what this session launched with
# background true and has not stopped. stop_background only ever acts on these.
_BACKGROUND: dict[int, dict] = {}
# pid -> (command, exit code): what this session started that has since ended, so a stop of it
# says it ended, not "not a background process this session started".
_ENDED: dict[int, tuple] = {}
# pid -> {"path", "read", "command"}: where each background launch's output goes, and how much
# of it read_output has returned. Kept after the program ends (a crash's traceback is what the
# model needs), removed when the session ends. Only these are readable: never another program's
# output.
_LOGS: dict[int, dict] = {}
# Output files whose delete was refused (Windows: a process still has them open), and how long
# the end of the session tries again, for all of them together.
_HELD_LOGS: list[str] = []
REMOVE_WAIT_S = 2.0
# The most read_output waits for its words, and how often it looks.
READ_WAIT_MAX_S = 120
READ_POLL_S = 0.25

# Off Windows, every process group this engine started (a command, a background launch, an MCP
# server), each in its own session for killpg. serve's POSIX guard kills what is left of them
# when the engine is told to stop or its host goes away, as the Job Object
# does on Windows. A group is kept after its leader exits while it still has members (`app &`
# or `nohup app &` leaves one): POSIX does not hand out a pid that is a live group's id. A group
# found empty is forgotten for good. serve's guard checks every PRUNE_EVERY_S, so an emptied id
# stays on the list only seconds, not the hours a pid number takes to come round again.
_GROUPS: dict[int, subprocess.Popen] = {}
# The commands among them, by the same number: what `npm run dev &` left running is named when the
# session ends (left_running). An MCP server is not one of them.
_COMMANDS: dict[int, str] = {}
PRUNE_EVERY_S = 2.0


def _group_alive(pid: int, proc: subprocess.Popen) -> bool:
    if proc.returncode is None:
        return True  # the leader is running or a zombie: its pid is still taken
    try:
        os.killpg(pid, 0)
        return True
    except OSError:
        return False


def _prune_groups() -> None:
    for pid, proc in list(_GROUPS.items()):
        if not _group_alive(pid, proc):
            _GROUPS.pop(pid, None)
    for pid in list(_COMMANDS):
        if pid not in _GROUPS:
            _COMMANDS.pop(pid, None)


def left_running() -> list[dict]:
    """The commands of this session that are over and left a program running (`npm run dev &`).
    Known from the group each one was started in, never from a program's name: what moved to a
    group of its own (`setsid`, a daemon) is not known, and Windows has no such groups."""
    _prune_groups()
    return [
        {"pid": pid, "command": _COMMANDS[pid]}
        for pid, proc in list(_GROUPS.items())
        if _COMMANDS.get(pid) and pid not in _BACKGROUND and proc.returncode is not None
    ]


def start_pruning() -> None:
    """serve's POSIX guard: forget emptied groups every PRUNE_EVERY_S, on a daemon thread."""
    import threading

    def prune():
        while True:
            time.sleep(PRUNE_EVERY_S)
            _prune_groups()

    threading.Thread(target=prune, name="group-prune", daemon=True).start()


def own_group(proc: subprocess.Popen, command: str = "") -> None:
    """Remember a child started with start_new_session, for kill_all_groups, and the command it
    is, for left_running."""
    if sys.platform != "win32":
        _prune_groups()
        _GROUPS[proc.pid] = proc
        _COMMANDS[proc.pid] = command


def _forget_if_done(proc: subprocess.Popen) -> None:
    """After a command's leader exited: forget its group unless something is still in it."""
    if sys.platform != "win32" and not _group_alive(proc.pid, proc):
        _GROUPS.pop(proc.pid, None)


def kill_all_groups() -> int:
    """SIGKILL every remembered process group that still has members. Safe from a signal
    handler: no lock, no wait. Returns how many were signalled."""
    n = 0
    for pid, proc in list(_GROUPS.items()):
        _GROUPS.pop(pid, None)
        if not _group_alive(pid, proc):
            continue
        try:
            os.killpg(pid, signal.SIGKILL)
            n += 1
        except OSError:
            pass
    return n


# The only kinds of file a bare path opens with its default app: passive pages, images,
# documents and text. An allowlist, not a list of what runs: a default app can run almost
# anything (a .py opens in the Python launcher), and a missed extension would run code the
# gate never saw. Anything else runs as a command, where the
# gate sees what runs.
_OPENABLE = frozenset(
    {
        ".html",
        ".htm",
        ".svg",
        ".png",
        ".jpg",
        ".jpeg",
        ".gif",
        ".webp",
        ".bmp",
        ".ico",
        ".pdf",
        ".txt",
        ".md",
        ".csv",
        ".json",
        ".css",
        ".log",
    }
)


def _open_project_file(root: str, workdir: str, command: str) -> Optional[str]:
    """When a background command is nothing but the path of a file in the project, open it
    with its default app (an HTML page in the browser, an image in the viewer), as a
    double-click would. None when the command is not such a path: it is then launched as a
    command. Not through the shell, so `start` stays refused while a page the model built
    (calculator.html) can still be shown."""
    text = (command or "").strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in "\"'":
        text = text[1:-1]
    if not text or has_shell_operators(text) or text.startswith("-"):
        return None
    candidate = os.path.join(workdir, text)
    if not os.path.isfile(candidate):
        return None
    # The path checks, on the real path. Absolute, not relative to the root: relpath raises
    # ValueError for a file on another drive.
    path = _resolve(root, os.path.abspath(candidate))
    if is_secret_path(path) or is_memory_dir_path(path):
        raise ToolError(f"Refused: '{text}' is not a file MinniCode opens.")
    if os.path.splitext(path)[1].lower() not in _OPENABLE:
        raise ToolError(
            f"Refused: only pages, images, documents and text open this way, and "
            f"opening '{text}' could run it. Run it as a command instead (for example "
            "'python app.py' with background true)."
        )
    try:
        if sys.platform == "win32":
            os.startfile(path)  # noqa: S606 - the user's default app for a project file
        else:
            opener = "open" if sys.platform == "darwin" else "xdg-open"
            subprocess.Popen(
                [opener, path],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
                env=child_env(),
            )
    except OSError as e:
        raise ToolError(f"Could not open '{text}': {e}") from e
    return f"opened {text} with its default app"


def _stop_same(command: str, workdir: str) -> str:
    """Stop this session's own background process that runs this same command in this same
    folder, so starting it again restarts it and never leaves two copies ("open it again"
    would otherwise start `python main.py` a second time while the first copy still runs).
    Returns the words for the result, or ""."""
    same = " ".join((command or "").split())
    stopped = []
    for entry in background_processes():
        mine = _BACKGROUND.get(entry["pid"]) or {}
        if " ".join(mine.get("command", "").split()) != same:
            continue
        if os.path.normcase(mine.get("workdir") or "") != os.path.normcase(workdir or ""):
            continue
        _kill_tree(mine["proc"])
        _BACKGROUND.pop(entry["pid"], None)
        stopped.append(str(entry["pid"]))
    if not stopped:
        return ""
    return (
        f"The same command was still running from before (pid {', '.join(stopped)}): stopped "
        "it first, so one copy runs. "
    )


def _launch(command: str, workdir: str, window: bool = False) -> str:
    """Start a command that keeps running (a GUI app, a dev server) and return without
    waiting for it. Same gate and approval as any run_shell; the process outlives the turn unless
    stop_background (or the end of the session) stops it. "Make an app and open it" has no other way
    through: `start` is refused by the gate and `python app.py` blocks the session until the window
    is closed. An exit within LAUNCH_GRACE_S is reported with its output, so a crash on start is not
    mistaken for a running app. With `window` (Windows) it runs in a terminal window the person can
    watch, through tee_window, whose output read_output reads as well."""
    replaced = _stop_same(command, workdir)
    log_path = _new_log_path()
    log = open(log_path, "w+b")
    popen_kwargs = {}
    if sys.platform == "win32":
        shown = window and not os.environ.get("MINNICODE_NO_NOTICES")  # never in tests or rigs
        popen_kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP | (
            subprocess.CREATE_NEW_CONSOLE if shown else subprocess.CREATE_NO_WINDOW
        )
    else:
        shown = False
        popen_kwargs["start_new_session"] = True
    if window:
        # tee_window writes the log itself; its own output is the console the person sees.
        argv = [sys.executable, "-m", "minni_code.tools.tee_window", log_path, command]
        how = {"args": argv, "stdout": None if shown else subprocess.DEVNULL}
        how.update(stderr=None if shown else subprocess.DEVNULL, stdin=None)
    else:
        how = {"args": command, "shell": True, "stdout": log, "stderr": subprocess.STDOUT}
        how["stdin"] = subprocess.DEVNULL
    try:
        proc = subprocess.Popen(cwd=workdir, env=_background_env(window), **how, **popen_kwargs)
    except OSError as e:
        log.close()
        _remove_log(log_path)
        raise ToolError(f"Could not start the command: {e}") from e
    try:
        own_group(proc)
        code = proc.wait(timeout=LAUNCH_GRACE_S)
    except subprocess.TimeoutExpired:
        log.close()
        _BACKGROUND[proc.pid] = {
            "proc": proc,
            "command": command,
            "started": time.time(),
            "workdir": workdir,
        }
        _LOGS[proc.pid] = {"path": log_path, "read": 0, "command": command, "window": window}
        ended = _window_exit(log_path)
        if ended is not None:
            # The program ended at once; its window stays open a while for the person.
            data, _LOGS[proc.pid]["read"] = _read_from(_LOGS[proc.pid])
            output = decode_output(data)
            ran.exited(ended)
            head = f"exited within {LAUNCH_GRACE_S:g}s, exit code: {ended} (its window stays open)"
            return "\n".join((head, _truncate_output(output).strip())).strip()
        where = "in a terminal window the person can watch" if window else "in the background"
        if ONE_SHOT:
            return (
                f"started {where} (pid {proc.pid}); this one-shot run stops it when "
                "your answer ends, so do not tell the user it is running or open: say how to "
                "start it. read_output with this pid reads what it prints."
            )
        return replaced + (
            f"started {where} (pid {proc.pid}, the shell that runs it; it ends when "
            "the program ends); it keeps running after this turn. read_output with this pid "
            "reads what it prints (wait_for waits for a word); look with this pid sends you a "
            "picture of its window, to check what it shows. "
            "stop_background with no pid lists what still runs (never search the machine's "
            "processes for it); stop_background with this pid stops it."
        )
    except BaseException:  # Ctrl+C here left it running and off the list stop_background reads
        _kill_tree(proc)
        log.close()
        _remove_log(log_path)
        raise
    _forget_if_done(proc)
    ran.exited(code)  # ended within the grace: how it ended, from the process
    log.close()
    output = decode_output(_read_from({"path": log_path, "read": 0})[0])
    _remove_log(log_path)
    head = f"exited within {LAUNCH_GRACE_S:g}s, exit code: {code}"
    return "\n".join((head, _truncate_output(output).strip())).strip()


def _window_exit(log_path: str):
    """The exit code tee_window wrote beside the log when the program in a window ended, else
    None (still running, or not a window)."""
    from minni_code.tools.tee_window import exit_path

    try:
        with open(exit_path(log_path), encoding="utf-8") as f:
            return int(f.read())  # empty while tee_window writes it: not a code yet
    except (OSError, ValueError):
        return None


def window_note(window) -> str:
    """Why `window` ran as a plain background start, or "" when a window can open."""
    if not (window is True or str(window).lower() == "true"):
        return ""
    from minni_code.safety import child_rules

    if child_rules.is_child():
        return "(no window for a child agent: it runs in the background) "
    if sys.platform != "win32":
        return "(a terminal window opens on Windows only for now: it runs in the background) "
    if getattr(sys, "frozen", False):
        return "(this build cannot open a terminal window: it runs in the background) "
    return ""


INTERRUPTED_NOTE = "[stopped: the user pressed Esc; output so far below]"
_POLL_S = 0.1


def decode_output(data) -> str:
    """A command's output as text, line by line: UTF-8 where a line is UTF-8 (git, Python,
    most tools), else the Windows console's code page, which cmd's own commands (dir, type,
    echo) write in. Read as UTF-8 alone, `dir` in a folder named "caf\u00e9 projet \u00fc"
    comes back as "caf\ufffd projet \ufffd"."""
    if not data:
        return ""
    if isinstance(data, str):
        return data
    page = None
    lines = []
    for line in data.splitlines(keepends=True):
        try:
            lines.append(line.decode("utf-8"))
            continue
        except UnicodeDecodeError:
            pass
        page = page or _console_code_page()
        lines.append(line.decode(page, errors="replace"))
    return "".join(lines)


def _console_code_page() -> str:
    """The code page cmd writes in (the console's, else the OEM one); UTF-8 elsewhere."""
    if sys.platform == "win32":
        try:
            import codecs
            import ctypes

            kernel32 = ctypes.windll.kernel32
            number = kernel32.GetConsoleOutputCP() or kernel32.GetOEMCP()
            if number and number != 65001:
                name = f"cp{number}"
                codecs.lookup(name)
                return name
        except (AttributeError, OSError, LookupError):
            pass
    return "utf-8"


def _run_process(command, cwd: str, timeout: int) -> tuple[Optional[int], str, str]:
    """Run a shell command and return (exit code, combined output, how), where
    how is "done", "timeout" or "interrupted". Polls instead of one blocking
    wait so Esc (interrupt.interrupted) can stop it; a stopped or timed-out
    command is killed with its whole process tree, not just the shell, and one that Esc came
    before never starts. A list is a program and its arguments, started as they are with no
    shell between (run_powershell_line)."""
    if interrupt.interrupted():
        ran.ended(ran.STOPPED)
        return None, "", "interrupted"
    popen_kwargs = {}
    if sys.platform != "win32":
        popen_kwargs["start_new_session"] = True  # own process group, for killpg
    proc = subprocess.Popen(
        command,
        shell=isinstance(command, str),
        cwd=cwd,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        stdin=subprocess.DEVNULL,
        # Bytes, decoded by decode_output: cmd's own commands write in the console's code
        # page, not UTF-8, and a stray byte never becomes a UnicodeDecodeError.
        env=child_env(),
        **popen_kwargs,
    )
    printed = kept_output.KeptOutput(proc.stdout)
    try:
        own_group(proc, command if isinstance(command, str) else " ".join(command))
        code, output, how = _wait(proc, printed, timeout)
    except BaseException:
        # Ctrl+C (the command is in its own session, so the terminal's never reaches it), a
        # stop signal (stop_signals.py) or a bug: the command never outlives the wait for it.
        _kill_tree(proc)
        printed.ended(1)
        printed.close()
        ran.ended(ran.STOPPED)
        raise
    # How it ended, for the session's tool log: from the process, never from its output.
    if how == "done":
        ran.exited(code)
    else:
        ran.ended(ran.TIMED_OUT if how == "timeout" else ran.STOPPED)
    return code, output, how


def _wait(
    proc: subprocess.Popen, printed: kept_output.KeptOutput, timeout: int
) -> tuple[Optional[int], str, str]:
    deadline = time.monotonic() + timeout
    while True:
        if printed.ended(_POLL_S):
            try:
                proc.wait(timeout=_POLL_S)
                _forget_if_done(proc)
                printed.close()
                return proc.returncode, decode_output(printed.data()), "done"
            except subprocess.TimeoutExpired:
                pass  # it closed its output and goes on
        if interrupt.interrupted():
            how = "interrupted"
        elif time.monotonic() >= deadline:
            how = "timeout"
        else:
            continue
        _kill_tree(proc)
        printed.ended(1)  # what it printed is here either way; Esc gives the screen back now
        printed.close()
        return None, decode_output(printed.data()), how


def _kill_tree(proc: subprocess.Popen) -> None:
    """Kill the command and everything it started, by its own PID only."""
    _GROUPS.pop(proc.pid, None)
    try:
        if sys.platform == "win32":
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                capture_output=True,
                timeout=10,
            )
        else:
            os.killpg(proc.pid, signal.SIGKILL)
    except (OSError, subprocess.SubprocessError):
        pass
    try:
        # Reap it: a killed child nobody waits for stays a zombie, which still answers to its
        # pid (a restarted copy would look alive for the whole wait). Before kill(): on Windows
        # taskkill returns while the process is still ending, and kill() then marks it ended, so
        # a wait after it returns at once with the process's files still open.
        proc.wait(timeout=0.5)
        return
    except (OSError, subprocess.SubprocessError):
        pass
    try:
        proc.kill()
    except OSError:
        pass
    try:
        proc.wait(timeout=2)
    except (OSError, subprocess.SubprocessError):
        pass


def _log_dir() -> str:
    """Background output, in MinniCode's own home (owner-only; no tool reaches it)."""
    from minni_code.core import config

    folder = os.path.join(str(config.user_home_dir()), "background")
    os.makedirs(folder, exist_ok=True)
    return folder


def remove_left_logs() -> None:
    """What the background programs of a MinniCode that was killed had printed. A file's name
    begins with the number of the process that made it."""
    from minni_code.core import config

    folder = os.path.join(str(config.user_home_dir()), "background")
    for name in os.listdir(folder) if os.path.isdir(folder) else ():
        made_by = re.fullmatch(r"(\d+)-[0-9a-f]{32}\.log(?:\.exit)?", name)
        if made_by and not pids.running(int(made_by.group(1))):
            try:
                os.remove(os.path.join(folder, name))
            except OSError:
                pass  # Windows: its program still runs and writes to it


def _new_log_path() -> str:
    import uuid

    return os.path.join(_log_dir(), f"{os.getpid()}-{uuid.uuid4().hex}.log")


def _remove_log(path: str) -> None:
    """Delete a background output file and the exit code beside it. What is refused is kept for
    stop_all_background: Windows deletes no file that a process has open, and one MinniCode
    stopped (or what it started) can still be ending."""
    from minni_code.tools.tee_window import exit_path

    for name in (path, exit_path(path)):
        try:
            os.remove(name)
        except FileNotFoundError:
            pass
        except OSError:
            _HELD_LOGS.append(name)


def _remove_held_logs() -> None:
    """Try the refused deletes again until they are done, for REMOVE_WAIT_S at most: a file
    that a program outside MinniCode's reach holds never keeps the session from ending."""
    deadline = time.monotonic() + REMOVE_WAIT_S
    while _HELD_LOGS:
        for name in list(_HELD_LOGS):
            try:
                os.remove(name)
            except FileNotFoundError:
                pass
            except OSError:
                continue
            _HELD_LOGS.remove(name)
        if time.monotonic() >= deadline:
            _HELD_LOGS.clear()
        elif _HELD_LOGS:
            time.sleep(0.02)


def _background_env(window: bool = False) -> dict:
    """child_env, and Python prints at once: written to a file its output is held in a buffer,
    so the game's lines reached read_output only when it ended (or never, if it hung)."""
    env = child_env()
    env.setdefault("PYTHONUNBUFFERED", "1")
    if window:
        from minni_code.safety import typed_here

        env[typed_here.IN_A_WINDOW] = "1"
    return env


def read_output(root: str, pid: int, wait_for: str = "", seconds: int = 0) -> str:
    """What a program this session started with background true printed since the last read,
    stdout and stderr together. With `wait_for`, waits up to `seconds` (at most
    READ_WAIT_MAX_S) for those words to appear in the new output, and stops early when the
    program ends. Only MinniCode's own launches: any other pid is refused."""
    try:
        pid = int(pid)
    except (TypeError, ValueError) as e:
        raise ToolError(f"pid must be a number, got {pid!r}") from e
    entry = _LOGS.get(pid)
    if entry is None:
        raise ToolError(
            f"pid {pid} is not a background process this session started; only their output "
            "can be read. Call stop_background with no pid to list them."
        )
    try:
        seconds = max(0.0, min(float(seconds or 0), READ_WAIT_MAX_S))
    except (TypeError, ValueError) as e:
        raise ToolError(f"seconds must be a number, got {seconds!r}") from e
    wait_for = str(wait_for or "")
    deadline = time.monotonic() + (seconds if (wait_for or seconds) else 0)
    found = False
    while True:
        proc = (_BACKGROUND.get(pid) or {}).get("proc")
        window_code = _window_exit(entry["path"])  # a window lingers after its program ends
        # Checked before the read: its last lines count.
        ended = proc is None or proc.poll() is not None or window_code is not None
        data, upto = _read_from(entry)
        text = decode_output(data)
        found = bool(wait_for) and wait_for.lower() in text.lower()
        if found or ended or time.monotonic() >= deadline:
            break
        time.sleep(READ_POLL_S)
    waits = 0 if ended else _half_a_key(data)
    if waits:
        text, upto = decode_output(data[:-waits]), upto - waits
    elif ended:
        text = _stopped(text)
    entry["read"] = upto
    if window_code is not None:
        state = f"ended, exit code {window_code} (its window stays open a while)"
    elif proc is None:
        state = "ended" + (f", exit code {_ENDED[pid][1]}" if pid in _ENDED else "")
    elif ended:
        state = f"ended, exit code {proc.returncode}"
    else:
        state = "still running"
    head = f"pid {pid} ({entry['command']}): {state}."
    if wait_for and not found:
        head += f" {wait_for!r} did not appear" + (f" within {seconds:g}s." if seconds else ".")
    elif wait_for:
        head += f" {wait_for!r} appeared."
    body = _truncate_output(text).strip() if text.strip() else "(no new output)"
    return f"{head}\n{body}" + (f"\n{HALF_A_KEY}" if waits else "")


HALF_A_KEY = "(the last characters may be half of a key: they come with the next read)"


def _half_a_key(data: bytes) -> int:
    """How many bytes at the end may be the start of a key that is still being printed. Two reads
    with half of it in each would hold no key that anything knows, and so hide none."""
    from minni_code.core import key_shapes

    return len(data) - key_shapes.unfinished(data.decode("latin-1"))  # one character a byte


def _read_from(entry: dict) -> tuple[bytes, int]:
    """(what a background program printed since the last read, where the next one starts)."""
    try:
        return kept_output.read_file_part(entry["path"], entry["read"])
    except OSError:
        return b"", entry["read"]


def background_processes() -> list[dict]:
    """The processes this session started with background true and that still run."""
    for pid, entry in list(_BACKGROUND.items()):
        if entry["proc"].poll() is not None:
            _ENDED[pid] = (entry["command"], entry["proc"].returncode)
            _BACKGROUND.pop(pid, None)
            _forget_if_done(entry["proc"])
    return [{"pid": pid, "command": e["command"]} for pid, e in _BACKGROUND.items()]


def stop_background(root: str, pid: int = None) -> str:
    """Stop a process this session started in the background, with its whole tree. Only
    MinniCode's own launches: any other pid is refused, so this is never a general kill.
    No pid lists what is running."""
    running = background_processes()
    if pid is None:
        if not running:
            return "no background processes started by this session are running"
        return "\n".join(f"pid {p['pid']}: {p['command']}" for p in running)
    try:
        pid = int(pid)
    except (TypeError, ValueError) as e:
        raise ToolError(f"pid must be a number, got {pid!r}") from e
    entry = _BACKGROUND.get(pid)
    if entry is None and pid in _ENDED:
        command, code = _ENDED[pid]
        return f"pid {pid} ({command}) has already ended (exit code {code}); nothing to stop"
    if entry is None:
        raise ToolError(
            f"pid {pid} is not a background process this session started; only those can be "
            "stopped. Call stop_background with no pid to list them."
        )
    _kill_tree(entry["proc"])
    _BACKGROUND.pop(pid, None)
    if (_LOGS.get(pid) or {}).get("window"):
        # Told nothing, the model says the window "is still open".
        return f"stopped pid {pid} ({entry['command']}) and closed its terminal window"
    return f"stopped pid {pid} ({entry['command']})"


def stop_all_background() -> int:
    """At session end: stop what this session left running. Returns how many."""
    running = background_processes()
    for p in running:
        _kill_tree(_BACKGROUND[p["pid"]]["proc"])
        _BACKGROUND.pop(p["pid"], None)
    for pid in list(_LOGS):
        _remove_log(_LOGS.pop(pid)["path"])
    _ENDED.clear()  # the next session in this process may be another project's
    _remove_held_logs()
    return len(running)


# Of MAX_OUTPUT_CHARS, how much comes from the start of the output; the rest
# is the tail. Errors, tracebacks and test summaries are at the END of a
# command's output, so a head-only cut would throw away exactly the part
# the model needs and cost a re-run to see it.
HEAD_OUTPUT_CHARS = 1000


def _stopped(output: str) -> str:
    from minni_code.safety import redact

    return redact.stopped(output)


def _truncate_output(output: str) -> str:
    if len(output) <= MAX_OUTPUT_CHARS:
        return output
    from minni_code.safety import redact

    tail_chars = MAX_OUTPUT_CHARS - HEAD_OUTPUT_CHARS
    dropped = len(output) - MAX_OUTPUT_CHARS
    dropped += sum(int(n.replace(",", "")) for n in kept_output.LEFT_OUT.findall(output))
    return (
        redact.head(output, HEAD_OUTPUT_CHARS)
        + f"\n[...{dropped} chars omitted from the middle...]\n"
        + redact.tail(output, tail_chars)
    )
