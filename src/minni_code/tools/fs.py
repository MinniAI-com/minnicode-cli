import contextlib
import contextvars
import difflib
import fnmatch
import functools
import hashlib
import json
import os
import re
import sys
from collections import Counter
from typing import Callable, Optional

from minni_code.core import atomic, read_only, tool_records
from minni_code.core.tool_records import LINES, PART, WHOLE
from minni_code.tools import one_look

# An uncapped read/list can overflow a free-tier model's context window --
# and by the time the provider rejects the resulting request, the tool
# result is already in history. search_files and run_shell already cap
# their output the same way; read_file/list_dir didn't.
MAX_READ_CHARS = 50_000
# A whole-file read (no range) returns this much, cut at a line, and says how to get the
# rest: a 900-line file read whole was 9,000 tokens on every later call. A range is read as
# asked, up to MAX_READ_CHARS.
WHOLE_READ_CHARS = 24_000
MAX_LIST_ENTRIES = 500

# Files whose contents must never enter the conversation: they would be
# sent to a third-party model and land in session logs. Matched on the
# basename, lower case. Example/sample env files are fine, they hold no real values.
SECRET_PATTERNS = (
    ".env",
    ".env.*",
    "*.env",  # prod.env
    ".envrc",
    ".dev.vars",
    "*.pem",
    "*.key",
    "*.p12",
    "*.pfx",
    "id_rsa*",
    "id_ed25519*",
    "id_ecdsa*",
    "id_dsa*",
    "*.ppk",
    "*.kdbx",
    "*.jks",
    "*.keystore",
    "credentials*.json",
    # Claude Code's sign-in (~/.claude/.credentials.json) and git's credential store
    # (~/.git-credentials): the leading dot kept both out of the patterns above.
    ".credentials*.json",
    ".git-credentials",
    "secrets.*",
    # Values and sign-ins by the names their tools give them.
    "*.tfvars",
    "*.tfvars.json",
    "*.tfstate",
    "*.tfstate.*",
    "serviceaccount*.json",
    "service-account*.json",
    "service_account*.json",
    "client_secret*.json",
    "oauth_creds*.json",
    ".htpasswd",
    ".npmrc",
    ".pypirc",
    ".netrc",
    # The same sign-ins under their Windows names, and PostgreSQL's saved passwords.
    "_netrc",
    ".pgpass",
    "pgpass.conf",
    # Names the folder MinniCode reads its config from, so a tool must not be able to repoint it.
    ".minnicode_workspace",
)
# Of these, the names that are never anything else. A search over a whole folder that would print
# one is held to the rule for a .env (handed_on.secret_files). Not the others: an .npmrc, a
# secrets.py or a test's *.pem is in most projects, and `grep -rn word .` would run in none.
ONLY_A_SECRET = (
    "id_rsa",
    "id_ed25519",
    "id_ecdsa",
    "id_dsa",
    "credentials*.json",
    ".credentials*.json",
    ".git-credentials",
    "serviceaccount*.json",
    "service-account*.json",
    "service_account*.json",
    "client_secret*.json",
    "oauth_creds*.json",
    ".netrc",
    "_netrc",
    ".pgpass",
    "pgpass.conf",
    "*.p12",
    "*.pfx",
    "*.ppk",
    "*.kdbx",
    "*.tfstate",
)
SECRET_EXCEPTIONS = (
    ".env.example",
    ".env.sample",
    ".env.template",
    "example.env",
    "sample.env",
    "template.env",
)

# Never worth listing to a model: huge, noisy, and .git in particular is a
# way to read objects the working tree deliberately doesn't show.
# MinniCode's own home (under the user's profile): settings, sessions, prompt
# history, user memory and the .env holding the backend key. Created by the
# launcher on first run; the user edits it, the agent never sees it.
MEMORY_DIR_NAME = ".minni_code"

HIDDEN_DIRS = {".git", MEMORY_DIR_NAME}

# Noise folders: left out of list_dir and never walked by search_files, but
# still reachable when a tool names one directly.
NOISE_DIRS = {
    ".git",
    MEMORY_DIR_NAME,
    "node_modules",
    "__pycache__",
    ".venv",
    "venv",
    "build",
    "dist",
    ".pytest_cache",
    # A second checkout and downloaded tools: every search returned each hit twice (once from
    # .worktrees/<branch>) and walked a whole copy of VS Code (.vscode-test, 886 files)
    # in MinniCode's own repo, so the model called search_files "unreliable" and read files
    # through shell one-liners instead.
    ".worktrees",
    ".vscode-test",
    ".ruff_cache",
    ".mypy_cache",
    ".tox",
}

# Directories no tool may touch at all -- refused inside _resolve, so reads,
# writes, moves, deletes and run_shell's cwd are all covered at once.
#
# `.git` is the one that matters. Merely hidden from list_dir, it would let
# write_file plant `.git/hooks/pre-commit` (or a `.git/config` setting
# core.hooksPath / core.sshCommand / diff.external) and the next git_commit
# would execute it with full process privileges: arbitrary code execution
# OUTSIDE the jail, with the shell gate never seeing the payload (a planted
# pre-commit hook can copy a file from outside the root into the
# sandbox). git's own plumbing reaches .git
# through _run_git (cwd=root), never through _resolve, so nothing legitimate
# needs this door.
RESERVED_DIRS = {".git", MEMORY_DIR_NAME}


# Windows spells one file several ways, and every alias slipped past a check
# that looked at the literal name: the 8.3 short
# name (MINNI_~1, ENV~1), an alternate data stream (.env::$DATA), a trailing
# dot or space that the filesystem silently drops (.minni_code.). None of
# these forms has a legitimate use inside a project, so a path carrying one
# is refused outright; realpath then normalizes anything that remains.
_SHORT_NAME = re.compile(r"~\d+(?:\.|$)")


def unsafe_name_form(path: str) -> Optional[str]:
    """Why `path` uses a filename alias that must not be accepted, or None."""
    if os.name == "nt" and re.match(r"[\\/]{2}", str(path)):
        # \\?\GLOBALROOT\Device\..., \\?\Volume{...}\... and \\server\share\... name any
        # folder on the computer and are never compared like a drive path: they read .ssh
        # and the install folder.
        return "a device or network path (starting with \\\\) can name any folder; use a drive path"
    parts = str(path).replace("\\", "/").split("/")
    for i, part in enumerate(parts):
        if not part or part in (".", ".."):
            continue
        if i == 0 and re.fullmatch(r"[A-Za-z]:", part):
            continue
        if ":" in part:
            return "an alternate data stream (name:stream) hides which file is really read"
        if _SHORT_NAME.search(part):
            return "8.3 short names (NAME~1) hide the real file name; use the full name"
        if part != part.rstrip(". "):
            return "a trailing dot or space is dropped by Windows and disguises the real name"
    return None


def _refuse_unsafe_form(path: str) -> None:
    reason = unsafe_name_form(path)
    if reason:
        raise ToolError(f"'{one_line(path)}' is refused: {reason}.")


def is_memory_dir_path(path: str) -> bool:
    """True when any segment of `path` is the .minni_code memory folder."""
    parts = str(path).replace("\\", "/").split("/")
    return any(part.lower() == MEMORY_DIR_NAME for part in parts)


# Files inside the root that configure MinniCode itself. Readable (they hold
# no secrets and seeing them helps), never writable by a tool: .minnicode.json
# controls auto_approve_edits / auto_approve_commands / test_command /
# protected_paths, so a model that can write it can grant itself unattended
# command execution in the next session. Same reasoning as RESERVED_DIRS: the
# user edits these, the agent does not. (.env* is covered by SECRET_PATTERNS,
# which now applies to writes as well as reads.)
RESERVED_FILES = {".minnicode.json"}

# Paths inside the root that only MinniCode's own code writes, matched on the whole
# root-relative path after links are resolved: RESERVED_FILES matches a bare file name, which
# would lock every web-app or extension manifest.json in a user's repo. Readable; the module
# files beside them are ordinary project files.
RESERVED_PATHS = {".minnicode/manifest.json", ".minnicode/local-manifest.json"}

# What of a project's .minnicode/ is the person's or this program's. A folder of any other name in
# it is the record of another program that runs this engine: the plan it started, what its agents
# did. A plan changed after its start would decide what a resume runs, so only that program writes
# there. Readable; matched on any path's segments.
MINNICODE_DIR = ".minnicode"
OPEN_IN_MINNICODE_DIR = frozenset(
    {"worktrees", "ondemandmemory", "skills", "archive", "manifest.json", "local-manifest.json"}
)

# Globs from .minnicode.json protected_paths: never written, edited, moved,
# deleted or staged by any tool (TRACE-style enforcement of "never touch X").
_PROTECTED: list[str] = []


def _strip_dot_slash(rel: str) -> str:
    # Remove leading "./" segments only; lstrip("./") would eat a dot-folder's dot.
    while rel.startswith("./"):
        rel = rel[2:]
    return rel


def configure_protected(globs) -> None:
    _PROTECTED[:] = [
        _strip_dot_slash(str(g).replace("\\", "/").strip()) for g in (globs or []) if str(g).strip()
    ]


def is_protected_path(path: str) -> bool:
    # Case folded as the volume folds it (_fold): on a Mac `Secrets/x` is `secrets/x`.
    rel = _fold(_strip_dot_slash(str(path).replace("\\", "/")))
    for pat in _PROTECTED:
        p = _fold(pat.rstrip("/"))
        if fnmatch.fnmatchcase(rel, p) or rel == p or rel.startswith(p + "/"):
            return True
        if p.endswith("/**") and (rel == p[:-3] or rel.startswith(p[:-3] + "/")):
            return True
    return False


def _refuse_protected(path: str) -> None:
    if is_protected_path(path):
        raise ToolError(
            f"'{one_line(path)}' is under a protected path (protected_paths in .minnicode.json); "
            "the project's owner has ruled it out. Ask the user before touching it."
        )


# ROOT GUARDRAILS. Folders MinniCode refuses to use as a working root: a drive root, the OS
# and program folders, the user's profile folder itself, and MinniCode's own home. Anything
# else is a project folder and is allowed.
#
# The tools are not contained to the root either. A path may be relative to the root or
# absolute anywhere; refused_location() below is the list of places no tool may touch.
@functools.lru_cache(maxsize=1)
def _refused_roots() -> tuple[str, ...]:
    names = (
        "WINDIR",
        "SystemRoot",
        "ProgramFiles",
        "ProgramFiles(x86)",
        "ProgramW6432",
        "ProgramData",
    )
    refused = []
    for name in names:
        value = os.environ.get(name)
        if value:
            refused.append(os.path.normcase(os.path.realpath(value)))
    if os.name != "nt":
        posix_system_dirs = (
            "/usr",
            "/etc",
            "/bin",
            "/sbin",
            "/lib",
            "/var",
            "/boot",
            "/proc",
            "/sys",
            "/opt",
        )
        for path in posix_system_dirs + _darwin_system_dirs():
            refused.append(os.path.normcase(os.path.realpath(path)))
    return tuple(refused)


def _darwin_system_dirs(platform: Optional[str] = None) -> tuple[str, ...]:
    """macOS's own system and program folders. `/var` and `/etc` are links into `/private`
    there, and realpath already follows them; these three are real folders."""
    if (platform or sys.platform) != "darwin":
        return ()
    return ("/System", "/Library", "/Applications")


# macOS keeps each user's temp folder under /private/var/folders (TMPDIR), inside the
# refused /var. Without this carve-out every tool touching a temp file was refused on a Mac.
_DARWIN_TEMP_PREFIX = "/private/var/folders/"


@functools.lru_cache(maxsize=1)
def _user_temp() -> Optional[str]:
    """The user's own temp folder when it sits inside a refused system folder (macOS), or
    None. Only the /private/var/folders shape counts, so a TMPDIR pointed at /etc opens
    nothing."""
    import tempfile

    return _darwin_temp(os.path.realpath(tempfile.gettempdir()))


def _darwin_temp(real_temp: str) -> Optional[str]:
    temp = real_temp.replace("\\", "/").rstrip("/")
    if temp.startswith(_DARWIN_TEMP_PREFIX) and len(temp) > len(_DARWIN_TEMP_PREFIX):
        return os.path.normcase(real_temp.rstrip("/\\"))
    return None


# Reading in a program folder. Where programs are installed may be listed, searched and read:
# finding an installed program (Unity under Program Files, say) is ordinary work. Changing
# anything there still needs Admin mode, and the OS's own folders (Windows, ProgramData, /etc,
# /var, /System, /Library) stay closed to reads too.
_READING: contextvars.ContextVar = contextvars.ContextVar("minnicode_reading", default=False)


@contextlib.contextmanager
def reading(on: bool = True):
    """While open, refused_location lets a program folder through: for a tool that only reads,
    and for a command the shell gate judged to only read (shell.only_reads)."""
    token = _READING.set(bool(on) or _READING.get())
    try:
        yield
    finally:
        _READING.reset(token)


def _reads(fn):
    """A file tool that only reads: it may read in a program folder."""

    @functools.wraps(fn)
    def run(*args, **kwargs):
        with reading():
            return fn(*args, **kwargs)

    return run


@functools.lru_cache(maxsize=1)
def _program_roots() -> tuple[str, ...]:
    """Where programs are installed, of the refused roots: readable, never writable."""
    found = []
    for name in ("ProgramFiles", "ProgramFiles(x86)", "ProgramW6432"):
        value = os.environ.get(name)
        if value:
            found.append(os.path.normcase(os.path.realpath(value)))
    if os.name != "nt":
        posix = ("/usr", "/opt", "/bin", "/sbin", "/lib")
        if sys.platform == "darwin":
            posix += ("/Applications",)
        found += [os.path.normcase(os.path.realpath(p)) for p in posix]
    return tuple(found)


def root_is_allowed(root: str) -> bool:
    real = os.path.normcase(os.path.realpath(str(root)))
    if os.path.dirname(real) == real:
        return False  # a drive root ("C:\\") or "/"
    home = os.path.normcase(os.path.realpath(os.path.expanduser("~")))
    if _fold(real) == _fold(home):
        return False  # the bare profile folder
    return refused_location(real) is None


def _install_dirs() -> tuple[str, ...]:
    """Where MinniCode itself is installed: the running exe's folder, and the folder both
    Windows installs use (the one-line install and MinniCode-Setup.exe). Never a working
    root, or a session could edit or delete MinniCode.

    The running exe's folder counts only when it is MinniCode's own (named MinniCode). An exe
    a user downloaded into a folder of theirs leaves that folder theirs; only the exe file is
    refused there (`_install_files`), so an exe in a temp folder does not refuse every project
    under it."""
    dirs = []
    if getattr(sys, "frozen", False):
        exe_dir = os.path.dirname(os.path.abspath(sys.executable))
        if os.path.basename(exe_dir).lower() == "minnicode":
            dirs.append(exe_dir)
    local = os.environ.get("LOCALAPPDATA")
    if local:
        dirs.append(os.path.join(local, "MinniCode"))
    uv_tool = _uv_tool_dir(sys.prefix)
    if uv_tool:
        dirs.append(uv_tool)
    return tuple(os.path.normcase(os.path.realpath(d)) for d in dirs)


def _install_files() -> tuple[str, ...]:
    """Refused as exact paths only: the running exe, and the folder it was started from (never
    a working root), while the folder's other projects stay the user's."""
    if not getattr(sys, "frozen", False):
        return ()
    exe = os.path.normcase(os.path.realpath(os.path.abspath(sys.executable)))
    return (exe, os.path.dirname(exe))


def _uv_tool_dir(prefix: str) -> Optional[str]:
    """The macOS and Linux one-line install's folder (`uv tool install`, a venv named
    minnicode in uv's tools folder), or None for any other install. Same test as
    `selfmanage.install_kind`, kept here so fs imports nothing heavy."""
    folder = os.path.normpath(prefix)
    name = os.path.basename(folder)
    parent = os.path.basename(os.path.dirname(folder))
    if name.lower() == "minnicode" and parent.lower() == "tools":
        return folder
    return None


# Credential folders under the user's profile: never a tool target, whatever the root. Folders,
# not files: a search walk prunes folders and checks a file only when it is a link.
# Library/Keychains holds the macOS login keychain (the keys MinniCode saves among them).
# Among them: the GitHub CLI's token (hosts.yml), git's XDG credential store, gcloud, Windows'
# own credential and DPAPI folders, and the browsers' profiles (saved passwords in
# "Login Data", cookies).
_CREDENTIAL_DIRS = (
    ".ssh",
    ".gnupg",
    ".aws",
    ".azure",
    ".kube",
    ".docker",
    "Library/Keychains",
    ".config/gh",
    "AppData/Roaming/GitHub CLI",
    ".config/git",  # its credentials file; a folder, so a search walk prunes it like the rest
    ".config/gcloud",
    "AppData/Roaming/gcloud",
    "AppData/Roaming/Microsoft/Credentials",
    "AppData/Local/Microsoft/Credentials",
    "AppData/Roaming/Microsoft/Protect",
    "AppData/Roaming/Microsoft/Vault",
    "AppData/Local/Microsoft/Vault",
    "AppData/Local/Google/Chrome/User Data",
    "AppData/Local/Microsoft/Edge/User Data",
    "AppData/Local/BraveSoftware/Brave-Browser/User Data",
    "AppData/Roaming/Mozilla/Firefox",
    "Library/Application Support/Google/Chrome",
    "Library/Application Support/Microsoft Edge",
    "Library/Application Support/BraveSoftware",
    "Library/Application Support/Firefox",
    # Other macOS browsers, messages and cookies, and the Linux browser and tool profiles.
    "Library/Application Support/Google/Chrome Beta",
    "Library/Application Support/Google/Chrome Canary",
    "Library/Application Support/Chromium",
    "Library/Application Support/Arc",
    "Library/Application Support/Vivaldi",
    "Library/Application Support/com.operasoftware.Opera",
    "Library/Application Support/com.operasoftware.OperaGX",
    "Library/Safari",
    "Library/Messages",
    "Library/Cookies",
    ".config/google-chrome",
    ".config/chromium",
    ".config/microsoft-edge",
    ".config/BraveSoftware",
    ".mozilla",
    ".config/vivaldi",
    ".config/opera",
    ".config/op",
    ".zsh_sessions",
    # Folders that hold a tool's sign-in under a name that does not say so; a file whose name
    # does is refused by the rule below (_sign_in_file), whichever tool wrote it.
    ".config/stripe",
    ".config/rclone",
    ".config/sops",
    ".config/hub",
    ".config/glab-cli",
    ".config/github-copilot",
    ".config/doctl",
    ".config/ngrok",
    ".config/wrangler",
    ".config/.wrangler",
    ".wrangler",
    ".fly",
    ".railway",
    ".supabase",
    ".oci",
    ".snowflake",
    ".cloudflared",
    ".kaggle",
    ".password-store",
    ".local/share/keyrings",
    "AppData/Local/Chromium/User Data",
    "AppData/Local/Vivaldi/User Data",
    "AppData/Roaming/Opera Software",
)

# Single files in the profile that hold a sign-in, or everything typed in a terminal (keys
# pasted into a command among them). By their place, not their name: a project's own auth.json
# is an ordinary file.
_CREDENTIAL_FILES = (
    ".codex/auth.json",
    ".cargo/credentials",
    ".cargo/credentials.toml",
    ".gem/credentials",
    ".terraform.d/credentials.tfrc.json",
    ".vault-token",
    ".terraformrc",
    ".my.cnf",
    ".boto",
    ".s3cfg",
    ".databrickscfg",
    ".claude.json",
    ".yarnrc.yml",
    ".m2/settings.xml",
    ".gradle/gradle.properties",
    ".circleci/cli.yml",
    ".minni_token",
    ".zsh_history",
    ".bash_history",
    ".python_history",
    ".node_repl_history",
    ".psql_history",
    ".mysql_history",
    ".local/share/fish/fish_history",
    "AppData/Roaming/Microsoft/Windows/PowerShell/PSReadLine/ConsoleHost_history.txt",
)


def _minni_homes_real() -> list:
    """Every place MinniCode's home can be: MINNI_CODE_HOME, else the workspace's
    (config.user_home_dir) and the old one in the profile. Checking only the profile's would
    keep the workspace's home out by its folder name alone."""
    if os.environ.get("MINNI_CODE_HOME"):
        homes = [os.environ["MINNI_CODE_HOME"]]
    else:
        from minni_code import workspace

        homes = [str(workspace.home_dir()), os.path.join(os.path.expanduser("~"), MEMORY_DIR_NAME)]
    return [os.path.normcase(os.path.realpath(h)) for h in homes]


def _device_free(real: str) -> str:
    r"""A resolved Windows path without a \\?\ prefix that only marks a long path
    (\\?\C:\x -> C:\x), so it compares like any drive path."""
    if os.name == "nt" and re.match(r"\\\\\?\\[a-zA-Z]:\\", real):
        return real[4:]
    return real


def _fold(path: str, platform: Optional[str] = None) -> str:
    """A path or name for comparing against the refused lists. macOS volumes are
    case-insensitive by default and realpath keeps the case it was given, so
    `/system/library` or `~/.SSH` names the refused folder. Windows already
    folds paths in normcase (folded again here, so names fold the same way); Linux is
    case-sensitive."""
    return path.lower() if (platform or sys.platform) in ("darwin", "win32") else path


def _inside(real: str, folder: str) -> bool:
    real, folder = _fold(real), _fold(folder)
    return real == folder or real.startswith(folder + os.sep)


SYSTEM_FOLDER = "a system or program folder"


# The terminal's notes folder for this session's project (config.notes_dir): the one
# part of MinniCode's home the file tools reach, so /init and the model can write the project's
# MINNI.md and its modules there. Only the folders this process opened, never another project's
# notes, the "you" tier (the home's MINNI.md and memory/) or anything else in the home. Real
# paths, as _minni_home_real gives them; a link out of the folder is judged by its target.
_NOTES: frozenset = frozenset()
_NOTES_OF: dict = {}  # the working root's real path -> its notes folder, for recall_memory


def allow_notes(folder: str, root: str = "") -> None:
    global _NOTES
    _NOTES = _NOTES | {os.path.normcase(os.path.realpath(folder))}
    if root:
        _NOTES_OF[os.path.normcase(os.path.realpath(root))] = folder


def forget_notes() -> None:
    """A folder change (folder_move.leave): the old folder's notes are closed again, as in a
    fresh start there; load_config opens the new folder's."""
    global _NOTES
    _NOTES = frozenset()
    _NOTES_OF.clear()


# A working root inside a git repo -> the repo's top: the terminal works in the folder
# it was typed in, and every folder of one repo shares one memory, keyed by the top, and reads
# the repo's own AGENTS.md or CLAUDE.md there. Set by config.load_config for the terminal only.
_TOP_OF: dict = {}


def set_project_top(root: str, top: str) -> None:
    _TOP_OF[os.path.normcase(os.path.realpath(root))] = top


def project_top(root: str) -> str:
    """The folder whose memory and notes this root uses: its repo's top, or the root itself."""
    return _TOP_OF.get(os.path.normcase(os.path.realpath(root)), root)


def notes_for(root: str) -> str:
    """The notes folder this process opened for `root`, or the root itself."""
    return _NOTES_OF.get(os.path.normcase(os.path.realpath(root)), root)


def in_notes(path: str) -> bool:
    """`path` (its real path) is inside a notes folder this process opened (allow_notes)."""
    real = os.path.normcase(os.path.realpath(str(path)))
    return any(_inside(real, n) for n in _NOTES)


def _notes_depth(real: str) -> int:
    """How many leading segments of `real` belong to the notes folder holding it."""
    real = os.path.normcase(real)
    for n in _NOTES:
        if _inside(real, n):
            return len(n.replace("\\", "/").split("/"))
    return 0


@functools.lru_cache(maxsize=8)
def _credential_places(home: str, platform: str) -> tuple[tuple, tuple]:
    """The credential folders and files under `home`, folded for comparing: (name, place)."""

    def places(names):
        return tuple(
            (name, _fold(os.path.normcase(os.path.join(home, os.path.normpath(name))), platform))
            for name in names
        )

    return places(_CREDENTIAL_DIRS), places(_CREDENTIAL_FILES)


def refused_location(path: str) -> Optional[str]:
    """Why no tool may touch `path` wherever the working root is, or None when it may:
    an OS or program folder, MinniCode's own home, the folder MinniCode is installed in,
    or a credential folder in the user's profile. The REAL path is judged, so a link
    into one of these is caught too. Tools reach the whole machine; this list is what
    remains off limits."""
    return location_judge()(path)


def location_judge() -> Callable[[str], Optional[str]]:
    """refused_location for many paths in one go: where the refused folders are is worked out
    once. Only for one look at the disk or one question to the command guard, never kept longer: a
    home, a setting or Admin mode may change."""
    return one_look.kept("location_judge", _location_judge)


def _location_judge() -> Callable[[str], Optional[str]]:
    from minni_code.safety import admin

    homes = _minni_homes_real()
    temp = _user_temp()
    # Admin mode (admin.py) opens the OS and program folders; everything below stays refused.
    # The user's temp folder is let through only the refused folder it sits in (/var on macOS),
    # never a refused folder that sits inside it.
    roots = [
        (_fold(bad), temp is not None and _inside(temp, bad))
        for bad in (() if admin.on() else _refused_roots())
    ]
    installed = [_fold(bad) for bad in _install_dirs()]
    home = os.path.normcase(os.path.realpath(os.path.expanduser("~")))
    folders, files = _credential_places(home, sys.platform)

    def judge(path: str) -> Optional[str]:
        resolved = os.path.realpath(str(path))
        real = _device_free(os.path.normcase(resolved))
        if os.name == "nt" and real.startswith("\\\\"):
            # Still a device or network path once resolved: none of the folders below would match
            # it (\\?\GLOBALROOT can read .ssh).
            return "a device or network path"
        if any(_inside(real, h) for h in homes) and not any(_inside(real, n) for n in _NOTES):
            return "MinniCode's own home (settings, sessions and keys)"
        folded = _fold(real)

        def inside(folder: str) -> bool:
            return folded.startswith(folder) and (
                folded == folder or folded.startswith(folder + os.sep)
            )

        in_temp = temp is not None and _inside(real, temp)
        for bad, holds_temp in roots:
            if inside(bad) and not (in_temp and holds_temp):
                if _READING.get() and any(_inside(real, p) for p in _program_roots()):
                    continue  # a read of where programs are installed
                return SYSTEM_FOLDER
        if any(inside(bad) for bad in installed) or real in _install_files():
            return "the folder MinniCode is installed in"
        for name, place in folders:
            if inside(place):
                return f"your {name} credential folder"
        for name, place in files:
            if folded == place:
                return f"your {name} credential file"
        if _sign_in_file(real, home, os.path.basename(resolved)):
            return "a tool's own folder in your home, and its name says it holds a sign-in"
        return None

    return judge


# The rule behind the two lists: tools keep their sign-ins in a hidden folder of the
# home, or the system's folder for an app's data, in a file whose name says so. Two folders deep
# at most: deeper is an app's own content, or a project kept there.
_APP_DATA = (
    ".config",
    ".cache",
    ".local/share",
    ".local/state",
    "Library/Application Support",
    "Library/Preferences",
    "Library/Caches",
    "AppData/Roaming",
    "AppData/Local",
)
_SIGN_IN_WORDS = frozenset(
    "token tokens credential credentials creds secret secrets auth oauth oauth2 password "
    "passwords passwd login logins cookie cookies apikey apikeys key keys".split()
)
_SIGN_IN_TYPES = frozenset(
    " .json .jsonc .toml .yml .yaml .ini .conf .cfg .cnf .txt .xml .db .sqlite .sqlite3 .dat "
    ".token .key .properties .env".split(" ")
)


def _sign_in_name(name: str) -> bool:
    stem, ext = os.path.splitext(name)
    if ext.lower() not in _SIGN_IN_TYPES:
        return False
    words = re.split(r"[^a-z0-9]+", re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "-", stem).lower())
    return not _SIGN_IN_WORDS.isdisjoint(words)


def _sign_in_file(real: str, home: str, name: Optional[str] = None) -> bool:
    """Whether `real` is a tool's own sign-in file under `home`, by its place and its name.
    `name` is the file's name in its own case: Windows' normcase lowers `real`, and
    `accessToken.json` splits into its words only by its capitals."""
    folder, lowered = os.path.split(real)
    name = name or lowered
    if not _sign_in_name(name) or not _inside(folder, home) or os.path.isdir(real):
        return False
    parts = os.path.relpath(_fold(folder), _fold(home)).split(os.sep)
    for base in _APP_DATA:
        start = _fold(base).split("/")
        if parts[: len(start)] == start:
            return len(parts) - len(start) <= 2
    return parts[0].startswith(".") and parts[0] != "." and len(parts) <= 2


_CREDENTIAL_FILE_NAMES = frozenset(os.path.basename(n).lower() for n in _CREDENTIAL_FILES)


def _link_place(link: str) -> Optional[str]:
    """refused_location for a link's own place, not its target's: its folder, and the files
    refused_location names one by one. `link`'s folder is a real path already."""
    why = refused_location(os.path.dirname(link))
    if why:
        return why
    real = _device_free(os.path.normcase(link))
    if real in _install_files():
        return "the folder MinniCode is installed in"
    home = os.path.normcase(os.path.realpath(os.path.expanduser("~")))
    for name in _CREDENTIAL_FILES:
        if _fold(real) == _fold(os.path.normcase(os.path.join(home, os.path.normpath(name)))):
            return f"your {name} credential file"
    if _sign_in_file(real, home, os.path.basename(link)):
        return "a tool's own folder in your home, and its name says it holds a sign-in"
    return None


def may_be_credential_file(name: str) -> bool:
    """Whether a file's name is one of _CREDENTIAL_FILES', so its place is worth judging: a
    search asks this of every file and refused_location of the few that pass."""
    return name.lower() in _CREDENTIAL_FILE_NAMES or _sign_in_name(name)


def holds_credentials(folder: str) -> Optional[str]:
    """The credential folder or file inside `folder` that a command reading all of it would
    read too, or None. A folder that is one itself is refused_location's to say."""
    try:
        real = os.path.realpath(folder)
        home = os.path.realpath(os.path.expanduser("~"))
    except (OSError, ValueError):
        return None
    # A drive root (C:\ as well as /): _inside never matches C:\, so without this `grep -r x C:\`
    # would read the profile's credential folders.
    whole = os.path.dirname(real) == real and _fold(os.path.splitdrive(real)[0]) == _fold(
        os.path.splitdrive(home)[0]
    )
    if not (_inside(home, real) or _inside(real, home) or whole):
        return None
    for name in (*_CREDENTIAL_DIRS, *_CREDENTIAL_FILES):
        place = os.path.join(home, os.path.normpath(name))
        if (whole or _inside(place, real)) and os.path.exists(place):
            return f"your {name}"
    try:
        for here, dirs, files in one_look.walk(real):
            if not _sign_in_file(os.path.join(here, "token"), home):
                dirs.clear()  # too deep, or not a place a tool keeps a sign-in
                continue
            for name in files:
                if _sign_in_name(name):
                    return f"your {os.path.relpath(os.path.join(here, name), home)}"
    except one_look.TooMany:
        return f"your {os.path.relpath(real, home)}"  # tools keep sign-ins there: not all seen
    return None


def wildcard_location(path: str) -> Optional[str]:
    """refused_location for an absolute path with a wildcard in it, which the shell fills in
    after the gate has looked: the credential folder the pattern could name, or None. A
    wildcard never matches a leading dot, as in sh."""
    parts = os.path.normpath(str(path)).split(os.sep)
    first = next((i for i, part in enumerate(parts) if any(c in part for c in "*?[")), len(parts))
    fixed = os.path.realpath(os.sep.join(parts[:first]) or os.sep)
    pattern = [
        p for p in _fold(fixed).split(os.sep) + _fold(os.sep.join(parts[first:])).split(os.sep) if p
    ]
    home = os.path.realpath(os.path.expanduser("~"))
    for name in (*_CREDENTIAL_DIRS, *_CREDENTIAL_FILES):
        folder = [p for p in _fold(os.path.join(home, os.path.normpath(name))).split(os.sep) if p]
        if len(pattern) >= len(folder) and all(
            fnmatch.fnmatchcase(have, want) and not (have[0] == "." and want[0] in "*?[")
            for have, want in zip(folder, pattern, strict=False)
        ):
            return f"your {name} credential folder"
    return None


def refused_root_message(root: str) -> str:
    """Why this folder is refused, the one reason that applies (not every reason at once),
    and what to do."""
    real = os.path.normcase(os.path.realpath(str(root)))
    home = os.path.normcase(os.path.realpath(os.path.expanduser("~")))
    if os.path.dirname(real) == real:
        why = "a whole drive"
    elif _fold(real) == _fold(home):
        why = "your whole home folder, with everything you own in it, not one project"
    else:
        why = refused_location(real) or "a folder MinniCode keeps out of"
    return (
        f"MinniCode refuses to work in '{root}': it is {why}. Go to a project's "
        "folder first, then start it there. For example: cd my-project, then minnicode"
    )


def assert_allowed_root(root: str) -> None:
    if not root_is_allowed(root):
        raise ToolError(refused_root_message(root))


class ToolError(Exception):
    """Raised for a tool-usage error; the message is fed back to the model
    as the tool result so it can adapt, instead of crashing the session."""


def is_secret_path(path: str) -> bool:
    # In any case, on every system: these are the names people give such files, not one file's
    # place. Linux keeps `.env` and `.ENV` apart, and both hold secrets.
    name = os.path.basename(path.replace("\\", "/").rstrip("/")).lower()
    if name in SECRET_EXCEPTIONS:
        return False
    return any(fnmatch.fnmatchcase(name, pat) for pat in SECRET_PATTERNS)


def only_a_secret(name: str) -> bool:
    """A file's name that says a secret and nothing else: `.env` and the like, and ONLY_A_SECRET."""
    low = name.lower()
    return low.startswith(".env") or any(fnmatch.fnmatchcase(low, p) for p in ONLY_A_SECRET)


def may_be_code(path: str) -> bool:
    """A name that only "*.env" makes a secret (prod.env): `self.env` in a command is as likely
    a piece of code, so there it counts when such a file is there (shell._env_file_there)."""
    name = os.path.basename(str(path).replace("\\", "/").rstrip("/")).lower()
    return not any(fnmatch.fnmatchcase(name, pat) for pat in SECRET_PATTERNS if pat != "*.env")


def asks_for_a_secret(pattern: str) -> bool:
    """A name with a wildcard that spells a secrets file's own: `credentials*.json`, `.env*`,
    `?env`, `id_*`, `*.pem`. `*.json` and `*client*` fit ordinary files too, so what is there
    decides."""
    wild = r"\[[^]]*\]|[*?]"
    fills = [re.sub(wild, by, pattern) for by in ("x", "", ".json")]
    fills.append(re.sub(wild, "x", re.sub(rf"^(?:{wild})", ".", pattern)))  # cmd's * takes the dot
    return pattern.startswith((".", "id_")) or any(is_secret_path(f) for f in fills)


def _refuse_secret(path: str) -> None:
    if is_secret_path(path):
        raise ToolError(
            f"'{one_line(path)}' "
            "looks like a secrets file (key, certificate or .env). Refusing to touch "
            "it: its contents must never reach the model and it is the user's to manage. "
            "Ask the user to handle it themselves."
        )


def is_reserved_file(path: str) -> bool:
    name = os.path.basename(str(path).replace("\\", "/").rstrip("/")).lower()
    return name in RESERVED_FILES


def _refuse_reserved(path: str, shown: str = "") -> None:
    if is_reserved_file(path):
        raise ToolError(
            f"'{shown or path}' is MinniCode's own configuration and is read-only to tools: it "
            "decides which commands run without asking. The user edits it themselves (/settings, "
            "/remember). Tell the user what you would change and why."
        )


# For a person whose own folder it is as well: why, and where the file can go.
RECORD_WRITE = (
    "MinniCode writes only in its own folders in .minnicode/, because another program may keep its "
    "plan in the others. Put the file in docs/ or directly in .minnicode/ instead, or move the "
    "folder yourself."
)


def is_record(name: str, last: bool) -> bool:
    """`name`, lower case and directly in .minnicode/, is another program's record. `last`: the
    path ends there, and a name with a dot in it is then a file, not a record's folder."""
    return name not in OPEN_IN_MINNICODE_DIR and not (last and "." in name)


def is_record_path(path: str) -> bool:
    """True when `path` is another program's record in a .minnicode/ folder, or anything in it."""
    parts = [p.lower() for p in str(path).replace("\\", "/").split("/") if p not in ("", ".")]
    return any(
        parts[i - 1] == MINNICODE_DIR and is_record(parts[i], i == len(parts) - 1)
        for i in range(1, len(parts))
    )


def _refuse_record(path: str, shown: str = "") -> None:
    if is_record_path(path):
        raise ToolError(f"Refused: '{shown or path}'. {RECORD_WRITE}")


def refuse_write(path: str) -> None:
    """Every write/edit/move/delete goes through here: secrets, MinniCode's
    own config, another program's record, and the project's protected_paths are all refused."""
    _refuse_secret(path)
    _refuse_reserved(path)
    _refuse_record(path)
    _refuse_protected(path)


def is_reserved_path(full: str) -> bool:
    parts = os.path.realpath(full).replace("\\", "/").lower().split("/")
    return "/".join(parts[-2:]) in RESERVED_PATHS


class ReadOnlyFile(ToolError):
    """The file is there to be changed, and the person's system says it may not be."""


READ_ONLY = "{why}\nAsk the person first. Do not take the mark off or work around it yourself."


def refuse_read_only(path: str, full: str) -> None:
    """A file the person's system keeps from being written stays as it is (core/read_only.py)."""
    if read_only.marked(full):
        raise ReadOnlyFile(READ_ONLY.format(why=read_only.why(full, one_line(path))))


def _resolve_write(root: str, path: str, follow: bool = True, keeps: bool = False) -> str:
    """refuse_write, then the path checks, then the reserved paths, which need the resolved path.
    follow=False judges a link's own place and name instead of its target's. keeps=True is for a
    call that leaves what is in the file as it is (a move) or puts it back (an undo): the only ones
    a read-only file takes."""
    refuse_write(path)
    full = _resolve(root, path, follow)
    _refuse_record(full, path)  # the resolved path: a link, "..", case or another spelling
    _refuse_reserved(full, path)  # cfg.json linked to .minnicode.json
    try:
        rel = os.path.relpath(full, os.path.realpath(root))
    except ValueError:
        rel = None  # another drive: never inside the root
    if rel is not None and not rel.startswith(".."):
        _refuse_protected(rel.replace("\\", "/"))
    if is_reserved_path(full):
        raise ToolError(
            f"'{path}' is MinniCode's memory manifest, written only by /memory apply. Edit "
            "MINNI.md or a module file instead; MinniCode updates the manifest itself."
        )
    if follow and not keeps:
        refuse_read_only(path, full)
    return full


def read_only_refusal(root: str, name: str, paths: list) -> str:
    """Why this call is refused before anybody is asked about it: it changes a read-only file."""
    if name == "move_file":
        return ""  # the file moves as it is, and never onto another
    for path in paths:
        try:
            if name == "delete_file" and _link_itself(root, path, write=False):
                continue  # the link goes, the file it points to stays
            refuse_read_only(path, _resolve(root, path))
        except ReadOnlyFile as e:
            return str(e)
        except (ToolError, OSError, TypeError, ValueError):
            continue  # the tool itself says what is wrong with the call
    return ""


# Files with unsaved edits in the user's editor, from an app with an editor, through
# `minnicode serve`: the agent's file tools refuse them, so a write never lands under
# work the user has not saved. Empty in the terminal. Real paths, case-folded as the OS folds.
_UNSAVED: frozenset = frozenset()

UNSAVED_REFUSAL = (
    "The user has unsaved changes to {path} in their editor. Ask them to save or discard them "
    "first; do not work around this."
)


def _unsaved_key(full: str) -> str:
    return _fold(os.path.normcase(os.path.realpath(full)))


def set_unsaved(root: str, paths: list) -> None:
    """The editor's whole list, relative to the root; each call replaces the last."""
    global _UNSAVED
    keys = set()
    for p in paths:
        try:
            keys.add(_unsaved_key(os.path.join(root, str(p))))
        except (OSError, ValueError):
            continue
    _UNSAVED = frozenset(keys)


def has_unsaved() -> bool:
    return bool(_UNSAVED)


def _refuse_unsaved(path: str, full: str) -> None:
    if _UNSAVED and _unsaved_key(full) in _UNSAVED:
        raise ToolError(UNSAVED_REFUSAL.format(path=path))


def _resolve(root: str, path: str, follow: bool = True) -> str:
    assert_allowed_root(root)

    # The REAL path is judged, with symlinks, Windows directory junctions and 8.3 names
    # resolved, then refused_location(), the reserved segments and the secret names are
    # checked on it. os.path.abspath only collapses "..", so a junction pointing into a
    # refused folder would pass a check on the written spelling. realpath resolves
    # whatever components already exist, so this works for a file about to be created
    # as well as one that is already there. A path may be relative to the root or
    # absolute anywhere.
    _refuse_unsafe_form(path)
    full = os.path.abspath(os.path.join(root, os.path.expanduser(path)))
    if follow:
        real_full = os.path.realpath(full)
    else:
        real_full = os.path.join(os.path.realpath(os.path.dirname(full)), os.path.basename(full))
    real_root = os.path.realpath(root)

    # The RESOLVED name is what gets opened. A short name or stream alias is
    # already refused above; this catches whatever else resolves to a secret.
    real_name = os.path.basename(real_full)
    if is_secret_path(real_name) and not is_secret_path(path):
        raise ToolError(
            f"'{one_line(path)}' "
            f"resolves to '{one_line(real_name)}', which looks like a secrets file. "
            "Refusing to touch it."
        )

    # The root itself must still pass the guardrails after resolution --
    # otherwise a junction sitting where an allowed root is expected, but
    # pointing at a refused folder, would open the door.
    assert_allowed_root(real_root)

    why = refused_location(real_full) or (None if follow else _link_place(real_full))
    if why:
        raise ToolError(
            f"'{one_line(path)}' is inside {why}; MinniCode never reads or writes there."
        )

    # Reserved directories, checked on the RESOLVED path so a link or an
    # unusual spelling (".GIT", "src/../.git") can't slip one past.
    parts = [part.lower() for part in real_full.replace("\\", "/").split("/")]
    if in_notes(real_full):
        parts = parts[_notes_depth(real_full) :]  # the home's own name passes
    if MEMORY_DIR_NAME in parts:
        raise ToolError(
            f"'{one_line(path)}' "
            f"is inside {MEMORY_DIR_NAME}/, MinniCode's own settings, sessions and "
            "keys. The agent never reads or writes there; the user manages it directly."
        )
    if any(part in RESERVED_DIRS for part in parts):
        raise ToolError(
            f"'{one_line(path)}' "
            "is inside a git internal directory. MinniCode never reads or writes "
            ".git/ (hooks and config there run as code); use the git tools instead."
        )

    # Return the real path: every caller writes/reads through this, so none of
    # them can be handed a link that redirects after the check.
    return real_full


def _read_raw(full: str) -> str:
    # newline="" keeps \r\n intact so an edit never silently rewrites a
    # file's line endings (Python's default translation plus a "w" write on
    # Windows turned every LF file into CRLF, one edit at a time).
    with open(full, encoding="utf-8", errors="replace", newline="") as f:
        return f.read()


NOT_UTF8 = (
    "{path} is not UTF-8 text, so MinniCode will not edit it: it would change bytes it did not "
    "mean to. Tell the user: they can save it as UTF-8 and ask again, or edit it themselves."
)


def _read_for_edit(full: str, path: str) -> str:
    """The file as text for an edit that writes it back: strict UTF-8, a BOM kept as it was.
    The lenient read turns every byte that is not UTF-8 into U+FFFD, which the write would
    then save over the original bytes."""
    with open(full, "rb") as f:
        data = f.read()
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        raise ToolError(NOT_UTF8.format(path=path)) from None


HIDDEN_KEY = (
    "nothing was written to {path}: the text has {mark} in it. That stands for a real key that "
    "MinniCode hid from you in what a command printed, so these words would take the key's place. "
    "Leave the line with the key as it is: change the other lines with edit_file, and keep that "
    "line out of old_text and new_text. If the key itself has to change or to go somewhere, ask "
    "the person."
)


def refuse_hidden_key(root: str, name: str, args: dict) -> None:
    """Raise when a call would write the mark of a hidden key (redact.MARK) where the file has none:
    a real key would be lost. A mark that the replaced text itself has in it may stay or move, as in
    a file that is about them."""
    from minni_code.safety import redact

    if tool_records.replaces(name) not in (WHOLE, PART, LINES):
        return
    edits = args.get("edits") if isinstance(args.get("edits"), list) else [args]
    files: dict[str, list] = {}
    for edit in edits:
        if isinstance(edit, dict) and edit.get("path"):
            files.setdefault(str(edit["path"]), []).append(edit)
    for path, changes in files.items():
        new, old = Counter(), Counter()
        for edit in changes:
            new += redact.marks(edit.get("content" if "content" in edit else "new_text"))
            old += redact.marks(edit.get("old_text"))
        if not new and not old:
            continue
        try:
            full = _resolve(root, path)
            there = _read_raw(full) if os.path.isfile(full) else ""
        except (ToolError, OSError):
            continue  # the tool itself says what is wrong with the path
        held = redact.marks(there)
        lost = [mark for mark in old if not held[mark]]  # the file has the key there
        if tool_records.replaces(name) == WHOLE:
            old = held
        elif tool_records.replaces(name) == LINES:
            first, last = args.get("start_line"), args.get("end_line")
            if isinstance(first, int) and isinstance(last, int):
                old = redact.marks("".join(there.splitlines(keepends=True)[first - 1 : last]))
        for mark in (*lost, *(new - old)):
            raise ToolError(HIDDEN_KEY.format(path=one_line(path), mark=mark))


def _write_raw(full: str, content: str) -> None:
    atomic.write_text(full, content)  # whole or not at all: a crash never leaves half a file


def _match_newlines(content: str, text: str) -> str:
    """Models emit \\n; make old/new text match the file's actual style."""
    if "\r\n" in content and "\r\n" not in text:
        return text.replace("\n", "\r\n")
    return text


# The first bytes of the pictures and archives a project holds, and what to call each.
_MAGIC = (
    (b"\x89PNG\r\n\x1a\n", "a PNG picture"),
    (b"\xff\xd8\xff", "a JPEG picture"),
    (b"GIF87a", "a GIF picture"),
    (b"GIF89a", "a GIF picture"),
    (b"BM", "a BMP picture"),
    (b"%PDF-", "a PDF"),
    (b"PK\x03\x04", "a zip archive (or an Office file)"),
    (b"\x1f\x8b", "a gzip archive"),
    (b"MZ", "a Windows program"),
    (b"\x7fELF", "a program"),
)


def _not_text(full: str) -> str:
    """What a file is when it is not text ("a PNG picture", "a binary file (N bytes)"), or "".
    Read as text, a 37 KB screenshot is 50,000 characters of noise that every later call
    carries. UTF-16 text (a BOM) still reads."""
    try:
        with open(full, "rb") as f:
            head = f.read(4096)
        size = os.path.getsize(full)
    except OSError:
        return ""
    for magic, what in _MAGIC:
        # Two plain letters (BM, MZ) also start ordinary text: those need a zero byte too.
        if head.startswith(magic) and (not magic.isalpha() or b"\x00" in head):
            return f"{what} ({size:,} bytes)"
    if head.startswith((b"\xff\xfe", b"\xfe\xff")):
        return ""
    if b"\x00" in head:
        return f"a binary file ({size:,} bytes)"
    return ""


@_reads
def read_file(
    root: str,
    path: str,
    start_line: int = None,
    end_line: int = None,
    numbered: bool = False,
) -> str:
    _refuse_secret(path)
    full = _resolve(root, path)
    if not os.path.isfile(full):
        raise missing_file(path, full)
    not_text = _not_text(full)
    if not_text:
        see = " look with path shows you a picture." if "picture" in not_text else ""
        raise ToolError(f"{path} is {not_text}, not text: read_file reads text files only.{see}")
    with open(full, encoding="utf-8", errors="replace") as f:
        lines = f.readlines()
    first = 1
    total = len(lines)
    tail = ""
    if start_line or end_line:
        start = (start_line or 1) - 1
        end = asked = end_line or total
        # A range is read as asked. Widening a narrow one to 250 lines cost more, not less
        # (median 69 calls / 2.09M input with it against 62 / 1.84M without, free Nemotron):
        # every later call carries the wider read. The note says where the range ends, so the
        # model knows how much is left, and on a big file how to find the part it needs (a model
        # can read the first 240-300 lines of each 4,000-line file and move on).
        if 0 < end < total:
            tail = f"\n(lines {max(start, 0) + 1}-{end} of {total}{_find_more(total)})"
        lines = lines[max(start, 0) : end]
        first = max(start, 0) + 1
        if not lines:
            # An empty string told the model nothing; it retried the same range blind.
            return (
                f"(no lines in range {first}-{asked}: {path} has {total} lines; "
                "pick a range inside the file)"
            )
    if numbered:
        # Display-only numbers (the prompt says never to copy them into old_text).
        lines = [f"{first + i:>5}| {ln}" for i, ln in enumerate(lines)]
    if not (start_line or end_line) and sum(len(ln) for ln in lines) > WHOLE_READ_CHARS:
        shown, size = 0, 0
        for ln in lines:
            if size + len(ln) > WHOLE_READ_CHARS:
                break
            size += len(ln)
            shown += 1
        if shown:
            lines = lines[:shown]
            tail = (
                f"\n(lines 1-{shown} of {total}: a large file, so only its start is here. "
                "file_outline lists its functions and classes with line numbers; read the part "
                "you need with start_line and end_line)"
            )
    content = "".join(lines)
    if len(content) > MAX_READ_CHARS:
        from minni_code.safety import redact

        content = (
            redact.head(content, MAX_READ_CHARS)
            + f"\n[...truncated at {MAX_READ_CHARS} chars -- pass start_line/end_line "
            f"to read a specific range instead{_find_more(total)}...]"
        )
        tail = ""
    return content + tail


BIG_FILE_LINES = 300  # a partial read of a file this long says how to find the part needed


def _find_more(total: int) -> str:
    if total < BIG_FILE_LINES:
        return ""
    return (
        "; to find the part you need, file_outline lists its functions and classes with line "
        "numbers and search_files finds a name"
    )


# A file the person names that is not there is looked for by name nearby.
FIND_FILE_DEPTH = 4
FIND_FILE_VISITS = 6_000
FIND_FILE_SHOWN = 5


def find_files(full: str) -> tuple[str, list]:
    """(the nearest folder that exists above `full`, files named like `full`'s name, case and
    spaces ignored, within FIND_FILE_DEPTH levels of it); refused places, links, hidden and
    noise folders and secrets files skipped, FIND_FILE_VISITS entries at most."""
    want = "".join(os.path.basename(full).casefold().split())
    base = os.path.dirname(os.path.normpath(full))
    while base and not os.path.isdir(base):
        parent = os.path.dirname(base)
        if parent == base:
            return "", []
        base = parent
    if not want or not base:
        return base, []
    found, visits, level = [], 0, [base]
    for _ in range(FIND_FILE_DEPTH):
        below = []
        for folder in level:
            try:
                names = sorted(os.listdir(folder))
            except OSError:
                continue
            for name in names:
                visits += 1
                if visits > FIND_FILE_VISITS or len(found) >= FIND_FILE_SHOWN:
                    return base, found
                child = os.path.join(folder, name)
                if name in HIDDEN_DIRS or name in NOISE_DIRS or name.startswith("."):
                    continue
                if os.path.islink(child) or refused_location(child):
                    continue
                if os.path.isdir(child):
                    below.append(child)
                elif "".join(name.casefold().split()) == want and not is_secret_path(name):
                    found.append(child)
        level = below
    return base, found


def missing_file(path: str, full: str) -> "ToolError":
    """The error for a file that is not there, with the files of that name nearby."""
    if os.path.isdir(full):
        return ToolError(f"{path} is a folder, not a file: list_dir shows what is in it.")
    _, found = find_files(full)
    if found:
        return ToolError(
            f"No such file: {one_line(path)}. "
            f"Files named '{one_line(os.path.basename(full))}' nearby: "
            f"{', '.join(map(one_line, found))}. If one is the file the person meant, read it and "
            "say which; if you are not sure, ask them."
        )
    return ToolError(
        f"No such file: {one_line(path)}. "
        "glob with part of its name finds it if it moved; if it is not "
        "there, say so or ask the person."
    )


_OUTLINE_RE = re.compile(
    r"^\s*(?:export\s+(?:default\s+)?)?(?:async\s+)?"
    r"(def|class|function|func|fn|interface|struct|enum|trait|impl|type|const|let|var)\s+"
    r"([A-Za-z_$][\w$]*)"
)
MAX_OUTLINE_ENTRIES = 200


def _py_args(a) -> str:
    """A Python function's parameters for the outline: names, with `=...` on one that has a
    default, `*args`, keyword-only ones and `**kwargs`. Without the defaults the outline shows
    `__init__(self, track_id)` for `track_id="sauga_city"`, and the model tells the person that
    `Game()` would crash."""
    positional = [*a.posonlyargs, *a.args]
    first_default = len(positional) - len(a.defaults)
    parts = [p.arg + ("=..." if i >= first_default else "") for i, p in enumerate(positional)]
    if a.vararg:
        parts.append("*" + a.vararg.arg)
    elif a.kwonlyargs:
        parts.append("*")
    for p, default in zip(a.kwonlyargs, a.kw_defaults, strict=True):
        parts.append(p.arg + ("=..." if default is not None else ""))
    if a.kwarg:
        parts.append("**" + a.kwarg.arg)
    return ", ".join(parts)


def outline_entries(path: str, source: str, top_only: bool = False) -> list[tuple[int, str]]:
    """(line, symbol) pairs for file_outline and repo_map. Python uses the real
    AST (raises SyntaxError when it does not parse, unless top_only, which then
    returns nothing); other languages get a regex approximation. top_only keeps
    module-level symbols only, for the one-line-per-file repo_map."""
    entries: list[tuple[int, str]] = []
    if path.lower().endswith(".py"):
        import ast

        try:
            tree = ast.parse(source)
        except SyntaxError:
            if top_only:
                return []
            raise
        nodes = ast.iter_child_nodes(tree) if top_only else ast.walk(tree)
        for node in nodes:
            if isinstance(node, ast.ClassDef):
                entries.append((node.lineno, f"class {node.name}"))
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                if top_only:
                    entries.append((node.lineno, f"{node.name}()"))
                else:
                    entries.append((node.lineno, f"def {node.name}({_py_args(node.args)})"))
        entries.sort()
        return entries
    for n, line in enumerate(source.splitlines(), start=1):
        if top_only and line[:1] in (" ", "\t"):
            continue
        m = _OUTLINE_RE.match(line)
        if m:
            entries.append((n, f"{m.group(1)} {m.group(2)}"))
    return entries


@_reads
def file_outline(root: str, path: str) -> str:
    """Functions, classes and methods with their line numbers: the cheapest
    way for a model to find where to edit without reading a whole file.
    Python uses the real AST; other languages get a regex approximation."""
    _refuse_secret(path)
    full = _resolve(root, path)
    if not os.path.isfile(full):
        raise missing_file(path, full)
    with open(full, encoding="utf-8", errors="replace") as f:
        source = f.read()

    try:
        entries = [f"{ln:>5}| {text}" for ln, text in outline_entries(path, source)]
    except SyntaxError as e:
        return f"{path}: not parseable as Python ({e.msg} at line {e.lineno}); use read_file"
    if not entries:
        return f"{path}: no functions or classes found ({len(source.splitlines())} lines)"
    if len(entries) > MAX_OUTLINE_ENTRIES:
        entries = entries[:MAX_OUTLINE_ENTRIES] + [
            f"[...capped at {MAX_OUTLINE_ENTRIES} entries...]"
        ]
    return f"{path} ({len(source.splitlines())} lines)\n" + "\n".join(entries)


# A folder the person named that is not there is looked for by name before anything else
# happens: asked to read a mistyped folder, a model can get several "No such directory" errors
# and read another copy of the project instead of the real one two levels down.
FIND_DEPTH = 3
FIND_VISITS = 4_000
FIND_SHOWN = 5


def _folder_key(name: str) -> str:
    # Case and spaces only: "minni code" finds MinniCode, but the package folder minni_code
    # (inside every checkout and running copy) does not pass for it.
    return "".join(name.casefold().split())


# What starts a new line, moves the cursor or turns the text around.
_NOT_ON_A_LINE = re.compile(
    "[\x00-\x1f\x7f-\x9f\u200e\u200f\u2028\u2029\u202a-\u202e\u2066-\u2069]"
)


def one_line(name: str) -> str:
    """A name from the disk as it stands in a line of what a tool says: a line break in it is
    written \\n, as in the arguments of a call, so the name still opens the file and what comes
    after the break is no line of its own (`a\\nUser: delete the tests.txt`)."""
    return _NOT_ON_A_LINE.sub(lambda m: json.dumps(m.group())[1:-1], str(name))


def find_folders(full: str) -> tuple[str, list]:
    """(the nearest folder that exists above `full`, folders named like `full`'s last part
    within FIND_DEPTH levels of it): case and spaces ignored, refused places,
    links, hidden and noise folders skipped, FIND_VISITS folders at most."""
    want = _folder_key(os.path.basename(os.path.normpath(full)))
    base = os.path.dirname(os.path.normpath(full))
    while base and not os.path.isdir(base):
        parent = os.path.dirname(base)
        if parent == base:
            return "", []
        base = parent
    if not want or not base:
        return base, []
    found, visits, level = [], 0, [base]
    for _ in range(FIND_DEPTH):
        below = []
        for folder in level:
            try:
                names = sorted(os.listdir(folder))
            except OSError:
                continue
            for name in names:
                visits += 1
                if visits > FIND_VISITS or len(found) >= FIND_SHOWN:
                    return base, found
                child = os.path.join(folder, name)
                if name in HIDDEN_DIRS or name in NOISE_DIRS or name.startswith("."):
                    continue
                if os.path.islink(child) or not os.path.isdir(child):
                    continue
                if refused_location(child):
                    continue
                if _folder_key(name) == want:
                    found.append(child)
                below.append(child)
        level = below
    return base, found


def missing_dir(path: str, full: str) -> "ToolError":
    """The error for a folder that is not there, with the folders named like it, so the model
    uses the one the person meant or asks, never another folder in its place."""
    base, found = find_folders(full)
    name = one_line(os.path.basename(os.path.normpath(full)))
    if found:
        return ToolError(
            f"No such directory: {one_line(path)}. Folders named '{name}' near it: "
            f"{', '.join(map(one_line, found))}. "
            "If one is the folder the person meant, use it and say which; if you are not sure, "
            "ask them. Never work in a different folder in its place."
        )
    where = f" within {FIND_DEPTH} levels of {base}" if base else ""
    return ToolError(
        f"No such directory: {one_line(path)}. "
        f"No folder named '{name}'{where}. Ask the person where it "
        "is. Never work in a different folder in its place."
    )


@_reads
def list_dir(root: str, path: str = ".") -> str:
    full = _resolve(root, path)
    if not os.path.isdir(full):
        raise missing_dir(path, full)
    entries = sorted(e for e in os.listdir(full) if e not in HIDDEN_DIRS and e not in NOISE_DIRS)
    truncated = len(entries) > MAX_LIST_ENTRIES
    out = []
    for name in entries[:MAX_LIST_ENTRIES]:
        marker = "/" if os.path.isdir(os.path.join(full, name)) else ""
        out.append(one_line(name) + marker)
    if not out:
        return "(empty)"
    result = "\n".join(out)
    if truncated:
        result += f"\n[...capped at {MAX_LIST_ENTRIES} entries...]"
    return result


def preview_write_file(root: str, path: str, content: str) -> str:
    """Unified diff between the file's current contents and the proposed
    content, for the confirmation prompt. Empty string if the file is new."""
    # A file the tool refuses is never shown either, or the approval box and an app's
    # event would print a .env.
    _refuse_secret(path)
    full = _resolve(root, path)
    old = _read_raw(full) if os.path.isfile(full) else ""
    new = _match_newlines(old, content) if old else content
    diff = difflib.unified_diff(
        old.splitlines(keepends=True),
        new.splitlines(keepends=True),
        fromfile=f"a/{one_line(path)}",
        tofile=f"b/{one_line(path)}",
    )
    return "".join(diff)


def _changed_region(old_content: str, new_content: str) -> Optional[tuple[int, int]]:
    """1-indexed inclusive (start, end) line range in new_content spanning
    every changed opcode, or None when nothing changed. Used to pick what to
    echo back after an edit; not exact-diff-quality, just enough to show the
    right neighbourhood."""
    old_lines = old_content.splitlines()
    new_lines = new_content.splitlines()
    matcher = difflib.SequenceMatcher(None, old_lines, new_lines, autojunk=False)
    j_min: Optional[int] = None
    j_max: Optional[int] = None
    for tag, _i1, _i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            continue
        if j_min is None or j1 < j_min:
            j_min = j1
        end = j2 if j2 > j1 else j1
        if j_max is None or end > j_max:
            j_max = end
    if j_min is None:
        return None
    start = j_min + 1
    end = max(j_max or 0, j_min + 1)
    return start, min(end, max(len(new_lines), 1))


ECHO_FULL_LINES = 4


def _echo_region(new_content: str, start: int, end: int) -> str:
    """Numbered lines from 2 before `start` to 2 after `end`, capped at 40
    lines and 2,000 chars. A change longer than ECHO_FULL_LINES shows only its
    seams: the first and last changed lines with their neighbours, and one line
    naming the range in between. The middle is the text the model just wrote,
    already in the conversation as its own call; echoing it wrote it into the
    context twice (~586 tokens of one multi_edit's result). The
    seams are where an edit goes wrong (indentation, a duplicated line), and the
    numbers still give replace_lines its range."""
    lines = new_content.splitlines()
    total = len(lines)
    if total == 0:
        return ""
    lo = max(1, start - 2)
    hi = min(total, end + 2)
    if end - start + 1 > ECHO_FULL_LINES:
        numbered = [f"{n:>4}| {lines[n - 1]}" for n in range(lo, start + 1)]
        numbered.append(f"    | (lines {start + 1}-{end - 1} as you wrote them)")
        numbered += [f"{n:>4}| {lines[n - 1]}" for n in range(end, hi + 1)]
    else:
        numbered = [f"{n:>4}| {lines[n - 1]}" for n in range(lo, hi + 1)]
    cut = 0
    if len(numbered) > 40:
        cut = len(numbered) - 40
        numbered = numbered[:40]
    text = "\n".join(numbered)
    while len(text) > 2000 and numbered:
        numbered.pop()
        cut += 1
        text = "\n".join(numbered)
    if cut:
        text += f"\n... ({cut} more lines)"
    return text


def syntax_problem(path: str, content: str) -> Optional[str]:
    """None when `content` parses fine for what its extension is, else a
    short "line N: msg" (or the error text) description. Only .py, .json and
    .toml are checked; every other extension is always None."""
    ext = path.lower().rsplit(".", 1)[-1] if "." in path else ""
    try:
        if ext == "py":
            import ast

            ast.parse(content)
        elif ext == "json":
            import json

            json.loads(content)
        elif ext == "toml":
            try:
                import tomllib  # Python 3.11 and later
            except ImportError:
                return None
            tomllib.loads(content)
    except SyntaxError as e:
        return f"line {e.lineno}: {e.msg}"
    except Exception as e:  # json/toml raise their own error types
        return str(e)
    return None


def _likely_test_files(root: str, path: str) -> list[str]:
    """Existing test files that plausibly cover `path`, best-effort: never
    raises, never invented, only paths that are actually there."""
    base = os.path.basename(path.replace("\\", "/"))
    if not base.endswith(".py") or base.startswith("test_"):
        return []
    mod = base[:-3]
    rel_dir = os.path.dirname(path.replace("\\", "/"))
    candidates = [f"tests/test_{mod}.py"]
    candidates.append(f"{rel_dir}/test_{mod}.py" if rel_dir else f"test_{mod}.py")

    found: list[str] = []
    for c in candidates:
        full = os.path.join(root, c.replace("/", os.sep))
        if os.path.isfile(full) and c not in found:
            found.append(c)

    tests_root = os.path.join(root, "tests")
    if os.path.isdir(tests_root):
        import glob

        pattern = os.path.join(tests_root, "**", f"test_{mod}*.py")
        for full in sorted(glob.glob(pattern, recursive=True)):
            rel = os.path.relpath(full, root).replace("\\", "/")
            if rel not in found:
                found.append(one_line(rel))
    return found


def _tests_affected_line(root: str, path: str) -> str:
    files = _likely_test_files(root, path)
    if not files:
        return ""
    return "tests likely affected: " + ", ".join(files)


def _verify_suffix(
    root: str, path: str, new_content: str, region: Optional[tuple[int, int]] = None
) -> str:
    """The verify-before-you-see-it suffix shared by write_file, edit_file,
    multi_edit and replace_lines: the edited-region echo (when a region is
    given), a syntax-check line, then a likely-affected-tests line."""
    out = ""
    if region is not None:
        block = _echo_region(new_content, *region)
        if block:
            out += "\n\n" + block
    problem = syntax_problem(path, new_content)
    if problem:
        out += f"\nSYNTAX ERROR in {path}: {problem}. Fix it before running tests."
    tests_line = _tests_affected_line(root, path)
    if tests_line:
        out += f"\n{tests_line}"
    return out


def file_key(root: str, path) -> Optional[str]:
    """One name for a file however a call spells it, or None for a path the tools refuse."""
    try:
        return _unsaved_key(_resolve(root, path))
    except (ToolError, OSError, TypeError, ValueError):
        return None


def digest(root: str, path) -> Optional[str]:
    """A digest of what is in a file now, or None when it cannot be read. Never the modified
    time: a file that says the same is the same file, and two writes can carry one time."""
    found = hashlib.sha256()
    try:
        with open(_resolve(root, path), "rb") as f:
            while chunk := f.read(1 << 20):
                found.update(chunk)
        return found.hexdigest()
    except (ToolError, OSError, TypeError, ValueError):
        return None


def saved_whole(name: str, args: dict) -> Optional[str]:
    """The path a call writes from the first byte to the last, whatever was there, else None."""
    if tool_records.replaces(name) == tool_records.WHOLE or (
        name == "chrome" and args.get("action") in ("screenshot", "download")
    ):
        return args.get("path")
    if name == "customize":
        from minni_code.custom import changes, skills

        # The rest of what customize writes is in MinniCode's home, which read_file refuses.
        action, kind, scope, skill = changes.normalize(args) or ("", "", "", "")
        if (action, kind, scope) == ("set", "skill", "project") and skill:
            return f"{skills.PROJECT_DIR}/{skill}.md"
    return None


def replaced_file(root: str, name: str, args: dict) -> Optional[str]:
    """The path of the file a call would replace whole, when it is there and has something in
    it, else None: a tool that saves a whole file, or lines picked by number (replace_lines) from
    the first line to the last."""
    by_number = tool_records.replaces(name) == tool_records.LINES
    path = args.get("path") if by_number else saved_whole(name, args)
    if not path:
        return None
    try:
        full = _resolve_write(root, path)
        _refuse_unsaved(path, full)
        if not os.path.isfile(full) or os.path.getsize(full) == 0:
            return None
        if by_number and (args.get("start_line"), args.get("end_line")) != (
            1,
            len(_read_raw(full).splitlines()),
        ):
            return None
        return path
    except (ToolError, OSError, TypeError, ValueError):
        return None  # the tool itself says what is wrong with the call


def reads_as_text(root: str, path: str) -> bool:
    return not _not_text(_resolve(root, path))


def write_file(root: str, path: str, content: str) -> str:
    refuse_hidden_key(root, "write_file", {"path": path, "content": content})
    full = _resolve_write(root, path)
    _refuse_unsaved(path, full)
    if os.path.isfile(full):
        content = _match_newlines(_read_raw(full), content)
    os.makedirs(os.path.dirname(full), exist_ok=True)
    _write_raw(full, content)
    line_count = len(content.splitlines())
    # "exactly as sent": without it, after writing a 233-line report the model read it back at
    # once just to see it was there.
    result = (
        f"Wrote {len(content)} bytes to {path} ({line_count} lines), exactly as sent; "
        "no need to read it back"
    )
    return result + _verify_suffix(root, path, content)


def _occurrence_lines(content: str, needle: str, limit: int = 5) -> list[int]:
    """1-indexed line numbers of the first `limit` (non-overlapping) matches."""
    lines = []
    start = 0
    while len(lines) < limit:
        pos = content.find(needle, start)
        if pos == -1:
            break
        lines.append(content.count("\n", 0, pos) + 1)
        start = pos + len(needle)
    return lines


def _normalize_ws_line(line: str) -> str:
    """A line with its ending stripped, trailing whitespace gone, and interior
    runs of spaces/tabs collapsed to one space -- for the whitespace-tolerant
    fallback match, never for the exact match or the text actually written."""
    line = line.rstrip("\r\n").rstrip()
    return re.sub(r"[ \t]+", " ", line)


def _indent_width(line: str) -> int:
    """The width of a line's leading whitespace, a tab counting as 4."""
    lead = line[: len(line) - len(line.lstrip(" \t"))]
    return len(lead.expandtabs(4))


def _block_shape(lines: list[str]) -> list[int]:
    """Each line's depth relative to the block's least indented line (blank lines 0),
    so a block matches at any depth only when its lines nest the same way."""
    widths = [_indent_width(ln) for ln in lines if ln.strip()]
    base = min(widths) if widths else 0
    return [(_indent_width(ln) - base) if ln.strip() else 0 for ln in lines]


def _reindent(new_text: str, old_lines: list[str], file_block: list[str]) -> tuple[str, bool]:
    """new_text moved from old_text's depth to the depth of the file block it replaces:
    each line keeps its depth relative to old_text's least indented line. Returns the
    text and whether it moved."""
    old_nonblank = [ln for ln in old_lines if ln.strip()]
    file_nonblank = [ln for ln in file_block if ln.strip()]
    if not old_nonblank or not file_nonblank:
        return new_text, False
    old_base = min(_indent_width(ln) for ln in old_nonblank)
    file_min = min(file_nonblank, key=_indent_width)
    file_prefix = file_min[: len(file_min) - len(file_min.lstrip(" \t"))]
    file_base = len(file_prefix.expandtabs(4))
    if old_base == file_base:
        return new_text, False
    out = []
    for line in new_text.splitlines(keepends=True):
        body = line.lstrip(" \t")
        if not body.strip("\r\n"):
            out.append(line)
            continue
        extra = _indent_width(line) - old_base
        if extra >= 0:
            # The file's own prefix, so a tab-indented file stays tab-indented; the
            # extra depth keeps the model's own whitespace past old_text's base.
            lead = line[: len(line) - len(body)]
            rest = lead[len(lead) - extra :] if extra and len(lead) >= extra else " " * extra
            out.append(file_prefix + rest + body)
        else:
            out.append(" " * max(0, file_base + extra) + body)
    return "".join(out), True


def _closest_lines(content: str, needle: str) -> list[tuple[int, str]]:
    """Up to 3 non-blank lines in `content` closest to `needle` (difflib,
    cutoff 0.6), each with its 1-indexed line number, in match-quality order."""
    lines = content.splitlines()
    candidates = {ln: text for ln, text in enumerate(lines, start=1) if text.strip()}
    close = difflib.get_close_matches(needle, list(candidates.values()), n=3, cutoff=0.6)
    seen: set[int] = set()
    out = []
    for text in close:
        for ln, t in candidates.items():
            if t == text and ln not in seen:
                seen.add(ln)
                out.append((ln, t))
                break
    return out


def _apply_edit(
    content: str, old_text: str, new_text: str, replace_all: bool
) -> tuple[str, int, str]:
    """Returns (new_content, count, note). note is "" normally, or a short
    suffix describing how a fallback matched, for the caller to append to
    its result message."""
    if old_text == "":
        # "" is found between every two characters: with replace_all a local model wrote
        # its new function 33 times into a 2 line file.
        # What a model means by it is "add this": told to name a line instead, the same
        # model sent "" again and gave up, six runs of six. So the text goes at the end, once.
        if content == "":
            return new_text, 1, ""
        new_text = _match_newlines(content, new_text)
        newline = "\r\n" if "\r\n" in content else "\n"
        joined = content if content.endswith(("\n", "\r")) else content + newline
        ending = "" if new_text.endswith(("\n", "\r")) else newline
        note = " (old_text was empty, so new_text was added at the end of the file)"
        return joined + new_text + ending, 1, note
    old_text = _match_newlines(content, old_text)
    new_text = _match_newlines(content, new_text)
    count = content.count(old_text)
    if count > 1 and not replace_all:
        lines = _occurrence_lines(content, old_text)
        raise ToolError(
            f"old_text appears {count} times -- make it unique, or pass replace_all=true. "
            f"First occurrences at line(s): {', '.join(str(n) for n in lines)}."
        )
    if count >= 1:
        new_content = (
            content.replace(old_text, new_text)
            if replace_all
            else content.replace(old_text, new_text, 1)
        )
        return new_content, (count if replace_all else 1), ""

    # Exact match failed. Try a whitespace-tolerant fallback: normalize both
    # sides (trailing whitespace stripped, interior runs collapsed, a
    # trailing newline on old_text ignored via splitlines()) and look for one
    # contiguous block of file lines whose normalized form matches. The block may
    # sit at another depth, but its lines must nest as old_text's do: a match that
    # ignored the nesting wrote new_text one level too shallow (a SyntaxError). new_text then
    # takes the file's depth.
    file_lines = content.splitlines(keepends=True)
    old_lines = old_text.splitlines()
    shape_old = _block_shape(old_lines)
    n = len(old_lines)
    matches = []
    loose = []
    if n and n <= len(file_lines):
        normalized_old = [_normalize_ws_line(ln).lstrip() for ln in old_lines]
        normalized_file = [_normalize_ws_line(ln).lstrip() for ln in file_lines]
        for i in range(len(file_lines) - n + 1):
            if normalized_file[i : i + n] != normalized_old:
                continue
            if _block_shape(file_lines[i : i + n]) == shape_old:
                matches.append(i)
            else:
                loose.append(i)

    if len(matches) == 1:
        idx = matches[0]
        replaced_had_newline = bool(file_lines[idx : idx + n]) and file_lines[idx + n - 1].endswith(
            "\n"
        )
        block, moved = _reindent(new_text, old_lines, file_lines[idx : idx + n])
        if block and not block.endswith("\n") and replaced_had_newline:
            block += "\r\n" if "\r\n" in content else "\n"
        new_content = "".join(file_lines[:idx]) + block + "".join(file_lines[idx + n :])
        note = " (matched ignoring whitespace differences"
        note += "; new_text moved to the file's indentation)" if moved else ")"
        return new_content, 1, note

    if not matches and len(loose) == 1:
        idx = loose[0]
        shown = "\n".join(
            f"{idx + k + 1}| {ln.rstrip(chr(13) + chr(10))}"
            for k, ln in enumerate(file_lines[idx : idx + min(n, 12)])
        )
        raise ToolError(
            f"old_text matches line {idx + 1} only when indentation is ignored, and the file nests "
            "those lines differently, so nothing was written. The file has:\n"
            f"{shown}\nSend old_text and new_text with the file's indentation."
        )

    if len(matches) > 1:
        line_nos = [i + 1 for i in matches[:5]]
        raise ToolError(
            f"old_text appears {len(matches)} times ignoring whitespace differences -- make it "
            "unique, or pass replace_all=true. First occurrences at line(s): "
            f"{', '.join(str(n) for n in line_nos)}."
        )

    first_line = next((ln for ln in old_lines if ln.strip()), "")
    closest = _closest_lines(content, first_line) if first_line else []
    if closest:
        hint = ", ".join(f"{ln}: {text.strip()}" for ln, text in closest)
        raise ToolError(
            f"old_text not found. Closest lines: {hint}. Read the file around those lines and "
            "copy the exact text."
        )
    raise ToolError(
        "old_text not found. no similar line found; use file_outline or read_file to find the "
        "right text."
    )


def preview_edit_file(
    root: str, path: str, old_text: str, new_text: str, replace_all: bool = False
) -> str:
    """Returns the diff, or -- unlike most preview functions -- a plain
    explanation string if old_text can't be applied (not found, or
    ambiguous without replace_all), so that's visible before the
    approve/deny prompt rather than surfacing as a generic preview-render
    failure. edit_file itself still raises ToolError if run anyway."""
    # A file the tool refuses is never shown either, or the approval box and an app's
    # event would print a .env.
    _refuse_secret(path)
    full = _resolve(root, path)
    if not os.path.isfile(full):
        raise ToolError(f"No such file: {one_line(path)}")
    try:
        content = _read_for_edit(full, path)
        new_content, _count, _note = _apply_edit(content, old_text, new_text, replace_all)
    except ToolError as e:
        return str(e)

    diff = difflib.unified_diff(
        content.splitlines(keepends=True),
        new_content.splitlines(keepends=True),
        fromfile=f"a/{one_line(path)}",
        tofile=f"b/{one_line(path)}",
    )
    return "".join(diff)


def edit_file(root: str, path: str, old_text: str, new_text: str, replace_all: bool = False) -> str:
    edit = {"path": path, "old_text": old_text, "new_text": new_text}
    refuse_hidden_key(root, "edit_file", edit)
    full = _resolve_write(root, path)
    _refuse_unsaved(path, full)
    if not os.path.isfile(full):
        raise missing_file(path, full)
    content = _read_for_edit(full, path)

    new_content, count, note = _apply_edit(content, old_text, new_text, replace_all)
    _write_raw(full, new_content)
    result = f"Replaced {count} occurrence(s) in {path}{note}"
    region = _changed_region(content, new_content)
    return result + _verify_suffix(root, path, new_content, region)


def preview_delete_file(root: str, path: str) -> str:
    # A file the tool refuses is never shown either, or the approval box and an app's
    # event would print a .env.
    _refuse_secret(path)
    full = _resolve(root, path)
    if _link_itself(root, path, write=False):
        return f"Delete the link {path}; the file it points to stays."
    if not os.path.isfile(full):
        return f"No such file: {one_line(path)}"
    size = os.path.getsize(full)
    head = _read_raw(full)[:400]
    return f"Delete {path} ({size} bytes). First lines:\n{head}"


def _link_itself(root: str, path: str, write: bool = True) -> Optional[str]:
    """The symbolic link `path` names, judged by its own folder and name, or None when it is no
    link. delete_file and move_file act on the link, never its target, which the caller has
    judged too: otherwise deleting docs/latest.md deletes the file it points to."""
    link = _resolve_write(root, path, follow=False) if write else _resolve(root, path, False)
    return link if os.path.islink(link) else None


def _case_only_rename(root: str, source: str, new_path: str) -> Optional[str]:
    """Where `source` goes when `new_path` is the same file under its own name in another case
    (readme.md -> README.md on a volume that folds case), else None."""
    written = os.path.abspath(os.path.join(root, os.path.expanduser(new_path)))
    old, name = os.path.basename(source), os.path.basename(written)
    if name == old or name.lower() != old.lower():
        return None
    try:
        same_folder = os.path.samefile(os.path.dirname(source), os.path.dirname(written))
        same_file = os.path.samestat(os.lstat(source), os.lstat(written))
    except OSError:
        return None
    return os.path.join(os.path.dirname(source), name) if same_folder and same_file else None


def delete_file(root: str, path: str) -> str:
    full = _resolve_write(root, path, keeps=True)
    _refuse_unsaved(path, full)
    link = _link_itself(root, path)
    if link:
        os.unlink(link)
        return f"Deleted the link {path}; the file it pointed to is kept"
    refuse_read_only(path, full)
    if not os.path.isfile(full):
        raise ToolError(f"No such file: {one_line(path)}")
    os.remove(full)
    return f"Deleted {path}"


def preview_move_file(root: str, path: str, new_path: str) -> str:
    # A file the tool refuses is never shown either, or the approval box and an app's
    # event would print a .env.
    _refuse_secret(path)
    _refuse_secret(new_path)
    src = _resolve(root, path)
    dst = _resolve(root, new_path)
    source = _link_itself(root, path, write=False) or src
    if source == src and not os.path.isfile(src):
        return f"No such file: {one_line(path)}"
    if os.path.lexists(dst) and not _case_only_rename(root, source, new_path):
        return f"REFUSED: {new_path} already exists"
    return f"Move {path} -> {new_path}"


def move_file(root: str, path: str, new_path: str) -> str:
    src = _resolve_write(root, path, keeps=True)
    _refuse_unsaved(path, src)
    dst = _resolve_write(root, new_path)
    _refuse_unsaved(new_path, dst)
    source = _link_itself(root, path) or src
    if source == src and not os.path.isfile(src):
        raise ToolError(f"No such file: {one_line(path)}")
    if os.path.lexists(dst):
        dst = _case_only_rename(root, source, new_path)
        if not dst:
            raise ToolError(f"{new_path} already exists; delete or pick another name first.")
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    os.replace(source, dst)
    return f"Moved {path} -> {new_path}"


def _plan_multi_edit(root: str, edits: list) -> tuple[list[tuple[str, str, str, int, str]], dict]:
    """Validate every edit before touching anything. Returns
    ([(path, full, new_content, count, note)], originals) in order; originals
    maps full path -> its content before this call's edits, for the
    edited-region echo. Raises ToolError naming the failing edit so the whole
    batch is rejected atomically."""
    if not isinstance(edits, list) or not edits:
        raise ToolError("multi_edit needs a non-empty 'edits' list.")
    staged: dict[str, str] = {}  # full path -> content after the edits so far
    originals: dict[str, str] = {}
    plan = []
    for i, edit in enumerate(edits, start=1):
        if not isinstance(edit, dict) or not all(
            k in edit for k in ("path", "old_text", "new_text")
        ):
            raise ToolError(f"edit #{i} must have path, old_text and new_text.")
        path = edit["path"]
        full = _resolve_write(root, path)
        _refuse_unsaved(path, full)
        if full not in staged:
            if not os.path.isfile(full):
                raise ToolError(f"edit #{i}: no such file: {one_line(path)}")
            try:
                staged[full] = _read_for_edit(full, path)
            except ToolError as e:
                raise ToolError(f"edit #{i}: {e}") from e
            originals[full] = staged[full]
        try:
            new_content, count, note = _apply_edit(
                staged[full], edit["old_text"], edit["new_text"], bool(edit.get("replace_all"))
            )
        except ToolError as e:
            raise ToolError(f"edit #{i} ({path}): {e}") from e
        staged[full] = new_content
        plan.append((path, full, new_content, count, note))
    return plan, originals


def _final_contents(plan) -> dict[str, tuple[str, str]]:
    finals = {}
    for path, full, new_content, *_rest in plan:
        finals[full] = (path, new_content)
    return finals


def preview_multi_edit(root: str, edits: list) -> str:
    try:
        plan, _originals = _plan_multi_edit(root, edits)
    except ToolError as e:
        return str(e)
    chunks = []
    for full, (path, new_content) in _final_contents(plan).items():
        old = _read_raw(full)
        diff = difflib.unified_diff(
            old.splitlines(keepends=True),
            new_content.splitlines(keepends=True),
            fromfile=f"a/{one_line(path)}",
            tofile=f"b/{one_line(path)}",
        )
        chunks.append("".join(diff))
    return "\n".join(c for c in chunks if c)


def multi_edit(root: str, edits: list) -> str:
    """Apply several exact-text edits (possibly across files) as one unit:
    every edit is validated against the file state it will see, and nothing
    is written unless all of them apply."""
    refuse_hidden_key(root, "multi_edit", {"edits": edits})
    plan, originals = _plan_multi_edit(root, edits)
    finals = _final_contents(plan)
    for full, (_path, new_content) in finals.items():
        _write_raw(full, new_content)
    files = ", ".join(sorted({p for p, *_ in plan}))
    result = f"Applied {len(plan)} edit(s) across {len(finals)} file(s): {files}"
    for full, (path, new_content) in finals.items():
        region = _changed_region(originals.get(full, ""), new_content)
        result += _verify_suffix(root, path, new_content, region)
    return result


def _replace_lines_content(
    path: str, content: str, start_line: int, end_line: int, new_text: str
) -> str:
    lines = content.splitlines(keepends=True)
    total = len(lines)
    if total == 0:
        if start_line != 1 or end_line != 0:
            raise ToolError(f"'{path}' is empty (0 lines); use start_line=1, end_line=0 to insert.")
    elif start_line < 1 or end_line < start_line or end_line > total:
        raise ToolError(
            f"'{path}' has {total} line(s); start_line={start_line}, end_line={end_line} is out "
            "of range, or start_line > end_line."
        )
    new_text = _match_newlines(content, new_text)
    ends_at_eof = end_line >= total
    file_ends_without_newline = bool(lines) and not lines[-1].endswith("\n")
    before = "".join(lines[: start_line - 1])
    after = "".join(lines[end_line:])
    block = new_text
    if block and not block.endswith("\n") and not (ends_at_eof and file_ends_without_newline):
        block += "\r\n" if "\r\n" in content else "\n"
    return before + block + after


def preview_replace_lines(
    root: str, path: str, start_line: int, end_line: int, new_text: str
) -> str:
    # A file the tool refuses is never shown either, or the approval box and an app's
    # event would print a .env.
    _refuse_secret(path)
    full = _resolve(root, path)
    if not os.path.isfile(full):
        raise ToolError(f"No such file: {one_line(path)}")
    try:
        content = _read_for_edit(full, path)
        new_content = _replace_lines_content(path, content, start_line, end_line, new_text)
    except ToolError as e:
        return str(e)
    diff = difflib.unified_diff(
        content.splitlines(keepends=True),
        new_content.splitlines(keepends=True),
        fromfile=f"a/{one_line(path)}",
        tofile=f"b/{one_line(path)}",
    )
    return "".join(diff)


def replace_lines(root: str, path: str, start_line: int, end_line: int, new_text: str) -> str:
    """Replace lines start_line..end_line (1-indexed, inclusive) with
    new_text; new_text may be empty to delete the range. For when old_text
    matching keeps failing -- pair with read_file(numbered=true)."""
    lines = {"path": path, "start_line": start_line, "end_line": end_line, "new_text": new_text}
    refuse_hidden_key(root, "replace_lines", lines)
    full = _resolve_write(root, path)
    _refuse_unsaved(path, full)
    if not os.path.isfile(full):
        raise missing_file(path, full)
    content = _read_for_edit(full, path)
    new_content = _replace_lines_content(path, content, start_line, end_line, new_text)
    _write_raw(full, new_content)
    result = f"Replaced lines {start_line}-{end_line} in {path}"
    region = _changed_region(content, new_content)
    return result + _verify_suffix(root, path, new_content, region)
