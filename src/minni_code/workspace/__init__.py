"""The workspace: the one folder that holds every project and all of MinniCode's state.
The root stays one project inside it, so nothing
in the loop, the tools or the safety model knows about the workspace. This module imports no
other MinniCode module at load time: config.py reads the home from it while it loads."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import time
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Optional

ENV = "MINNICODE_WORKSPACE"
ANY_ROOT_ENV = "MINNICODE_ANY_ROOT"  # rigs that drive a real session in a scratch folder
HOME_NAME = ".minni_code"
REGISTRY = "projects.json"
# The workspace setting cannot live in config.json: that file is inside the folder it would
# name. One line, a path, in the profile.
POINTER_NAME = ".minnicode_workspace"
# Every workspace this computer has used, beside the pointer: Desktop's Settings offers to
# remove MinniCode's files from one that was left. The list never deletes anything.
PAST_NAME = ".minnicode_workspaces"
# How far below the workspace a repo is found (a repo in a folder of a folder is 2 down).
MAX_DEPTH = 3
_NOT_PROJECTS = {"node_modules", "__pycache__", "venv", "site-packages"}

_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._ -]{0,62}[A-Za-z0-9_-]$|^[A-Za-z0-9]$")
_DEVICE = re.compile(r"^(con|prn|aux|nul|com[1-9]|lpt[1-9])(\..*)?$", re.IGNORECASE)
_GIT_URL = re.compile(r"^(https://|ssh://|git@[A-Za-z0-9.-]+:|file://)", re.IGNORECASE)


class WorkspaceError(Exception):
    """A workspace action that cannot go ahead; the message is the user's. `suggest`: a folder
    that would pass every check of `choose` now, offered instead (None when there is none).
    `confirm`: set only on a warning the person may go past (a folder in a git repo):
    the folder `choose(confirm, anyway=True)` would make the workspace."""

    def __init__(
        self, message: str, suggest: Optional[Path] = None, confirm: Optional[Path] = None
    ):
        super().__init__(message)
        self.suggest = suggest
        self.confirm = confirm


@dataclass(frozen=True)
class Project:
    name: str
    path: Path
    origin: str  # new, moved, copied, cloned, found
    opened: str  # ISO date of the last open, "" when never


def _named_home() -> str:
    """MINNI_CODE_HOME: a scratch or portable home (tests, rigs). It keeps its own workspace and
    its own pointer, so it never reaches the real workspace, its projects.json or the profile's
    pointer (so `minnicode new demo` with only a scratch home never makes C:\\MinniCode\\demo)."""
    return os.environ.get("MINNI_CODE_HOME") or ""


def _pointer() -> Path:
    named = _named_home()
    return Path(named) / POINTER_NAME if named else Path.home() / POINTER_NAME


def default_path() -> Path:
    if os.name == "nt":
        return Path((os.environ.get("SystemDrive") or "C:") + "\\MinniCode")
    return Path.home() / "MinniCode"


def path() -> Path:
    """The workspace: MINNICODE_WORKSPACE, else the pointer file, else the default, which for a
    home named by MINNI_CODE_HOME is `workspace` inside it (`_named_home`). Touches nothing on
    disk."""
    named = os.environ.get(ENV)
    if named:
        return Path(named)
    try:
        saved = _pointer().read_text(encoding="utf-8").strip()
    except OSError:
        saved = ""
    if saved:
        return Path(saved)
    home = _named_home()
    return Path(home) / "workspace" if home else default_path()


def _windows_owned(path: str) -> bool:
    """Whether the current account (or Administrators or SYSTEM) owns `path`. Any error says
    yes: a filesystem with no owners must not lock its user out."""
    import ctypes
    from ctypes import wintypes

    advapi = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.GetCurrentProcess.restype = wintypes.HANDLE
    kernel.LocalFree.argtypes = [wintypes.HLOCAL]
    advapi.OpenProcessToken.argtypes = [
        wintypes.HANDLE,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.HANDLE),
    ]
    advapi.GetTokenInformation.argtypes = [
        wintypes.HANDLE,
        ctypes.c_int,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
    ]
    advapi.ConvertSidToStringSidW.argtypes = [
        ctypes.c_void_p,
        ctypes.POINTER(wintypes.LPWSTR),
    ]
    advapi.GetNamedSecurityInfoW.argtypes = [
        wintypes.LPCWSTR,
        ctypes.c_int,
        wintypes.DWORD,
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.POINTER(ctypes.c_void_p),
    ]
    advapi.GetNamedSecurityInfoW.restype = wintypes.DWORD

    def text(sid) -> str:
        out = wintypes.LPWSTR()
        if not advapi.ConvertSidToStringSidW(sid, ctypes.byref(out)):
            return ""
        found = out.value or ""
        kernel.LocalFree(ctypes.cast(out, wintypes.HLOCAL))
        return found

    owner, descriptor = ctypes.c_void_p(), ctypes.c_void_p()
    failed = advapi.GetNamedSecurityInfoW(
        path, 1, 1, ctypes.byref(owner), None, None, None, ctypes.byref(descriptor)
    )  # SE_FILE_OBJECT, OWNER_SECURITY_INFORMATION
    if failed:
        return True
    try:
        found = text(owner)
    finally:
        kernel.LocalFree(ctypes.cast(descriptor, wintypes.HLOCAL))
    token = wintypes.HANDLE()
    if not advapi.OpenProcessToken(kernel.GetCurrentProcess(), 8, ctypes.byref(token)):
        return True  # TOKEN_QUERY
    buffer = ctypes.create_string_buffer(256)
    size = wintypes.DWORD()
    if not advapi.GetTokenInformation(token, 1, buffer, 256, ctypes.byref(size)):
        return True  # TokenUser
    mine = text(ctypes.cast(buffer, ctypes.POINTER(ctypes.c_void_p)).contents)
    return not found or not mine or found in (mine, "S-1-5-32-544", "S-1-5-18")


@lru_cache(maxsize=16)
def _owned(path: str) -> bool:
    if os.name == "nt":
        try:
            return _windows_owned(path)
        except (OSError, AttributeError, ValueError):
            return True
    try:
        return os.stat(path).st_uid in (os.getuid(), 0)
    except OSError:
        return True


def owned(path) -> bool:
    """False for a folder another local account made. Any account may create a folder at the
    top of C:, so one could make C:\\MinniCode first, with a config that runs its programs as
    you. `lru_cache` keeps this to one look per folder per process."""
    return _owned(str(path))


def legacy_home() -> Path:
    return Path.home() / HOME_NAME


def home_dir() -> Path:
    """MinniCode's home with no MINNI_CODE_HOME set: under the workspace, or the old folder in
    the profile until it has been moved."""
    new = path() / HOME_NAME
    if new.is_dir():
        # Read while MinniCode loads, .env included, so a folder someone else made is passed over
        # here and not only refused later (workspace_cli.enter).
        return new if owned(new) else legacy_home()
    legacy = legacy_home()
    return legacy if legacy.is_dir() else new


def exempt() -> bool:
    """A process the workspace rule does not apply to: a fleet or run child (its root is a
    worktree), and a test rig or portable install, which sets its own home or says so."""
    return any(
        os.environ.get(name)
        for name in ("MINNI_CODE_HOME", ANY_ROOT_ENV, "MINNI_FLEET_CHILD", "MINNI_RUN_PARENT")
    )


def ensure() -> tuple[Path, bool]:
    """Create the workspace. Returns (path, fell_back): when the default cannot be created the
    profile's MinniCode folder is used and remembered in the pointer file. A workspace the user
    named is never replaced: that failure is reported."""
    target = path()
    made_here = _empty_or_missing(target)
    try:
        target.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        if os.environ.get(ENV) or target != default_path():
            raise WorkspaceError(f"Could not create the workspace {target}: {e}") from e
        fallback = Path.home() / "MinniCode"
        fallback.mkdir(parents=True, exist_ok=True)
        _pointer().write_text(str(fallback) + "\n", encoding="utf-8")
        _private(fallback)
        return fallback, True
    if not owned(target):
        raise WorkspaceError(
            f"{target} belongs to another account on this computer, so MinniCode will not use "
            f"it: its files could run programs as you. Delete it, or set {ENV} to another folder."
        )
    if not (target / HOME_NAME).exists() and made_here:
        # Before the first key lands here. A folder the user chose that already held their own
        # work (C:\Apps) keeps its permissions: only the home in it is made owner-only, where
        # it is created (choose, move_legacy_home, config.ensure_user_home).
        _private(target)
    return target, False


def _empty_or_missing(folder: Path) -> bool:
    try:
        return not any(folder.iterdir())
    except FileNotFoundError:
        return True
    except OSError:
        return False


def _private(folder: Path) -> None:
    """C: lets every local account read what is under it and change it. The workspace holds keys
    and code, so it gets the owner-only permissions the home has always had."""
    from minni_code.core import config

    config.harden_acl(folder)


def set_path(target: str) -> Path:
    """Remember a workspace the user chose."""
    chosen = Path(target).expanduser().resolve()
    _pointer().write_text(str(chosen) + "\n", encoding="utf-8")
    return chosen


ALREADY = "That folder is already your workspace."
ENV_SET = (
    f"{ENV} is set, and that variable sets the workspace. Start MinniCode without it to choose "
    "one."
)
NETWORK = "MinniCode works only in folders on this computer, not a network or device path."


def _mine() -> Path:
    return Path.home() / "MinniCode"


def _refusal(chosen: Path) -> Optional[tuple[str, list]]:
    """Why `chosen` (a resolved path) can never be the workspace, in plain words, and the
    folders to offer instead, best first; None when it may be. Touches nothing on disk."""
    from minni_code.tools import fs

    real = os.path.realpath(str(chosen))
    if os.name == "nt" and real.startswith("\\\\"):
        return NETWORK, []
    if os.path.dirname(real) == real:
        return (
            "it is a whole drive, and MinniCode needs a folder on it.",
            [Path(chosen.anchor) / "MinniCode", _mine()],
        )
    if _same(real, os.path.expanduser("~")):
        return "it is your profile folder, which holds your app data and keys.", [_mine()]
    where = fs.refused_location(real)
    if where is None:
        if chosen.name.startswith("."):
            return (
                "hidden settings folders (a name starting with a dot) are not a workspace.",
                [chosen.parent],
            )
        return None
    if where == "a device or network path":
        return NETWORK, []
    if where == fs.SYSTEM_FOLDER:
        return "MinniCode never works in Windows or program folders.", [default_path(), _mine()]
    if where.startswith("your "):
        return f"it is {where}, which holds your keys.", [_mine()]
    return "it is MinniCode's own folder, with its settings.", [default_path(), _mine()]


def could_be(folder: Path) -> bool:
    """Whether `choose(folder)` would work right now, judged without making anything: no
    refusal, not the workspace already, and an owned folder or one that can be made."""
    try:
        folder = Path(folder).expanduser().resolve()
    except (OSError, RuntimeError):
        return False
    if os.environ.get(ENV) or _refusal(folder) is not None or _same(folder, path()):
        return False
    if folder.exists():
        return folder.is_dir() and owned(folder)
    parent = folder.parent
    while not parent.exists():
        if parent.parent == parent:
            return False  # no such drive
        parent = parent.parent
    return parent.is_dir() and os.access(parent, os.W_OK)


def _refuse(chosen: Path, why: str, options: list) -> WorkspaceError:
    offered = next((o for o in options if could_be(o)), None)
    return WorkspaceError(
        f"{chosen} cannot be the workspace: {why}",
        Path(offered).expanduser().resolve() if offered is not None else None,
    )


def _could_not_make(chosen: Path, e: OSError) -> str:
    """The cause in plain words, never a raw WinError."""
    if not Path(chosen.anchor or os.sep).exists():
        return f"there is no drive {chosen.drive or chosen.anchor} on this computer."
    if isinstance(e, PermissionError):
        return "you do not have permission to make a folder there."
    cause = (e.strerror or "").strip().rstrip(".")
    return f"MinniCode could not make it ({cause})." if cause else "MinniCode could not make it."


def _outermost_repo(folder: Path) -> Optional[Path]:
    """The top of the outermost git repo holding `folder` (itself included), or None: a `.git`
    file or folder on the way up, read from the disk alone, as `_is_repo`. The outermost, so a
    submodule inside a repo counts as that repo."""
    found = None
    for here in (folder, *folder.parents):
        if _is_repo(here):
            found = here
    return found


IN_A_REPO = (
    "{what}, so it can't hold the workspace: its own folders would become projects and "
    "MinniCode's files would sit inside it."
)


def _repo_warning(chosen: Path) -> Optional[WorkspaceError]:
    """A folder that is a git repo's top, or inside one, half works as the workspace: its
    folders are not seen as git repos, the repo itself cannot be opened, and MinniCode's home
    lands where `git clean -fdx` would wipe it. It is a warning, not a refusal, so the person
    may still pick it. The folder that holds the outermost repo is offered when it would work
    now, else `_refusal`'s usual fallback, to move or import the repo into."""
    repo = _outermost_repo(chosen)
    if repo is None:
        return None
    name = repo.name or str(repo)
    if _same(repo, chosen):
        what = f"{name} is a git repo"
    else:
        what = f"{chosen.relative_to(repo)} is inside the git repo {name}"
    text = IN_A_REPO.format(what=what)
    holder = repo.parent
    offered: Optional[Path] = None
    if holder != repo and _same(holder, path()):
        text += f" {holder} is your workspace already, where it opens as a project."
    elif holder != repo and could_be(holder):
        offered = holder.resolve()
        text += f" Use {offered} instead, where it opens as a project."
    else:
        for option in (Path(repo.anchor) / "MinniCode", _mine()):
            if could_be(option) and _outermost_repo(option.resolve()) is None:
                offered = option.resolve()
                break
        if offered is not None:
            text += f" Use {offered} instead, then move or import the repo into it."
        else:
            text += " Pick a folder outside it."
    return WorkspaceError(text, offered, confirm=chosen)


def choose(target: str, anyway: bool = False) -> tuple[Path, str]:
    """Make a folder the user picked the workspace. Every repo in it, up to MAX_DEPTH down,
    becomes a project where it is: nothing moves. MinniCode's home is copied in when the folder
    has none, so settings and sessions come along; the old one stays. Returns (path, note); the
    note is ALREADY when nothing changed. A refusal says its own reason and, in `suggest`, a
    folder that would work now. A folder in a git repo is a warning (`confirm` set, nothing
    written) until `anyway`, which skips that warning alone. The home is read when MinniCode
    loads, so the caller restarts."""
    if os.environ.get(ENV):
        raise WorkspaceError(ENV_SET)
    raw = str(target).strip()
    if os.name == "nt" and raw[:2] in ("\\\\", "//"):
        raise WorkspaceError(f"{raw} cannot be the workspace: {NETWORK}")
    chosen = Path(raw).expanduser().resolve()
    refused = _refusal(chosen)
    if refused is not None:
        raise _refuse(chosen, *refused)
    if _same(chosen, path()):
        return chosen, ALREADY
    theirs = "another account on this computer made it, and its files could run programs as you."
    if chosen.is_dir() and not owned(chosen):
        raise _refuse(chosen, theirs, [_mine()])  # before the warning: no going past this one
    if not anyway:
        warning = _repo_warning(chosen)
        if warning is not None:
            raise warning
    made_here = _empty_or_missing(chosen)
    try:
        chosen.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        raise _refuse(chosen, _could_not_make(chosen, e), [_mine()]) from e
    if not owned(chosen):
        raise _refuse(chosen, theirs, [_mine()])
    if made_here:
        _private(chosen)
    note = ""
    from minni_code.core import config

    old_home, new_home = Path(config.USER_CONFIG_DIR), chosen / HOME_NAME
    if old_home.is_dir() and not new_home.exists():
        note = _copy_home(old_home, new_home)
    left = path()
    set_path(str(chosen))
    _remember([left, chosen])
    return chosen, note


# --- the workspaces this computer has used ---------------------------------------------------


def _past_file() -> Path:
    return _pointer().with_name(PAST_NAME)


def _read_past() -> list[str]:
    try:
        data = json.loads(_past_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    found = data.get("workspaces") if isinstance(data, dict) else None
    return [f for f in found if isinstance(f, str) and f] if isinstance(found, list) else []


def _write_past(folders: list[str]) -> None:
    from minni_code.core import atomic

    text = json.dumps({"version": 1, "workspaces": folders}, indent=2)
    atomic.write_text(_past_file(), text + "\n")


def _key(folder) -> str:
    return os.path.normcase(os.path.realpath(str(folder)))


def _remember(folders: list) -> None:
    """Add folders to the list. The list is only a help, so a failure here stops nothing."""
    known = _read_past()
    seen = {_key(f) for f in known}
    fresh = [str(f) for f in folders if _key(f) not in seen]
    if not fresh:
        return
    try:
        _write_past(known + list(dict.fromkeys(fresh)))
    except OSError:
        pass


def _holds_home(folder: Path) -> bool:
    home = folder / HOME_NAME
    return home.is_dir() and not home.is_symlink()


def _seeds() -> list[Path]:
    """Where MinniCode's home may sit from before the list existed: the default workspace and the
    profile, whose `.minni_code` is the old home. None for a home named by MINNI_CODE_HOME (a
    portable copy or a rig keeps its own list and never reaches the profile's)."""
    if _named_home():
        return []
    return [default_path(), Path.home()]


@dataclass(frozen=True)
class PastWorkspace:
    path: Path
    home: Path
    owned: bool


def past() -> list[PastWorkspace]:
    """The workspaces this computer has used, not the current one, that still hold MinniCode's
    home (a real folder, not a link) and whose home is not the one in use: what Desktop's
    Settings offers to clear. Reads only."""
    from minni_code.core import config

    in_use = [Path(config.USER_CONFIG_DIR), home_dir()]
    if _named_home():
        in_use.append(Path(_named_home()))
    found: list[PastWorkspace] = []
    seen: set[str] = set()
    for text in [*_read_past(), *map(str, _seeds())]:
        folder = Path(text)
        if _key(folder) in seen or _same(folder, path()) or not _holds_home(folder):
            continue
        seen.add(_key(folder))
        home = folder / HOME_NAME
        if not any(_same(home, used) for used in in_use):
            found.append(PastWorkspace(folder, home, owned(home)))
    return found


def forget(folder: str) -> bool:
    """Take a past workspace off the list once its `.minni_code` is gone (Desktop moved it to
    the bin). One that still holds it stays listed: the list never hides one by itself."""
    if not folder or _holds_home(Path(folder)):
        return False
    known = _read_past()
    kept = [f for f in known if _key(f) != _key(folder)]
    if len(kept) == len(known):
        return False
    _write_past(kept)
    return True


# Desktop's own Chromium profile in the home. The
# running app holds some of its files open (Network\Cookies), so a workspace chosen from Desktop
# cannot copy them (WinError 32). Its caches are rebuilt, so they are not copied.
BROWSER_PROFILE = ("desktop", "electron")
_REBUILT = frozenset(
    {
        "Cache",
        "Code Cache",
        "GPUCache",
        "GrShaderCache",
        "ShaderCache",
        "GPUPersistentCache",
        "DawnGraphiteCache",
        "DawnWebGPUCache",
        "Shared Dictionary",
        "Crashpad",
        "lockfile",
        "DevToolsActivePort",
        "LOCK",
    }
)
LEFT_BEHIND = (
    "Desktop's browser had {n} of its files open, and those stay behind (cookies and the "
    "like): MinniCode's browser may ask you to sign in to a site again."
)


def _copy_file(src, dst):
    """copytree's copy function, a name of its own so a test can make a file busy."""
    return shutil.copy2(src, dst)


def _copy_home(old_home: Path, new_home: Path) -> str:
    """Copy MinniCode's home into a chosen workspace; the note says what was copied. Lock files
    (`<name>.lock`, held by filelock.py) and the browser profile's caches are made again where
    they are needed, so they stay behind. A file of the browser profile the running app holds
    open stays behind with a note; any other file that cannot be copied undoes the copy, since
    settings and keys must arrive whole."""
    profile = old_home.joinpath(*BROWSER_PROFILE)

    def skip(folder: str, names: list) -> set:
        left = {n for n in names if n.endswith(".lock")}
        if Path(folder) == profile or _inside(folder, profile):
            left |= {n for n in names if n in _REBUILT}
        return left

    try:
        new_home.mkdir()
        _private(new_home)  # first: the copy holds keys, and each file inherits from here
        shutil.copytree(
            old_home,
            new_home,
            symlinks=True,
            dirs_exist_ok=True,
            ignore=skip,
            copy_function=_copy_file,
        )
        left = 0
    except shutil.Error as e:
        failed = [entry for entry in e.args[0] if isinstance(entry, tuple) and entry]
        stuck = [src for src, *_ in failed if not _inside(src, profile)]
        if stuck or not failed:
            shutil.rmtree(new_home, ignore_errors=True)
            raise WorkspaceError(_copy_failed(old_home, new_home, stuck, failed)) from e
        left = len(failed)
    except OSError as e:
        shutil.rmtree(new_home, ignore_errors=True)
        cause = e.strerror or e
        raise WorkspaceError(
            f"Could not copy MinniCode's settings to {new_home}: {cause}. Nothing changed."
        ) from e
    note = f"Settings and sessions were copied from {old_home}, which stays as it was."
    return f"{note} {LEFT_BEHIND.format(n=left)}" if left else note


def _copy_failed(old_home: Path, new_home: Path, stuck: list, failed: list) -> str:
    """One plain line for a copy that was undone: the first file that would not copy and why."""
    head = f"Could not copy MinniCode's settings to {new_home}"
    if not failed:
        return f"{head}. Nothing changed."
    src = stuck[0] if stuck else failed[0][0]
    why = str(next((entry[2] for entry in failed if entry[0] == src), ""))
    try:
        name = str(Path(src).relative_to(old_home))
    except ValueError:
        name = str(src)
    if "WinError 32" in why or "WinError 33" in why:
        cause = "it is open in another program. Close that program and try again"
    else:
        cause = "MinniCode could not read or write it"
    more = f" ({len(stuck) - 1} more files too)" if len(stuck) > 1 else ""
    return f"{head}: {name}{more} could not be copied, because {cause}. Nothing changed."


def _inside(child, parent) -> bool:
    folded = os.path.normcase(os.path.realpath(str(parent)))
    return os.path.normcase(os.path.realpath(str(child))).startswith(folded + os.sep)


def _same(a, b) -> bool:
    return os.path.normcase(os.path.realpath(str(a))) == os.path.normcase(os.path.realpath(str(b)))


WORKSPACE_ITSELF = (
    "That folder is the workspace itself, which holds your projects and MinniCode's own files. "
    "Pick a project inside it, or start a new one."
)


def is_workspace_itself(folder: str, ws: Optional[Path] = None) -> bool:
    """The workspace folder, or one of its dot folders: never a project, so Desktop's folder
    check refuses it before a session would refuse to start there. Same as
    shared/workspace.ts isWorkspaceItself."""
    top = os.path.normcase(os.path.realpath(str(ws or path())))
    here = os.path.normcase(os.path.realpath(str(folder)))
    if here == top:
        return True
    return here.startswith(top + os.sep) and here[len(top) + 1 :].startswith(".")


def _is_repo(folder: Path) -> bool:
    return (folder / ".git").exists()


def _on_disk(parent: Path, folded: str) -> Optional[Path]:
    """The child of `parent` whose case-folded name is `folded`, spelled as it is on disk."""
    try:
        for entry in parent.iterdir():
            if os.path.normcase(entry.name) == folded:
                return entry
    except OSError:
        pass
    return None


def project_for(cwd: str, ws: Optional[Path] = None) -> Optional[Path]:
    """The workspace project that holds `cwd`, or None: outside the workspace, the workspace
    itself, or one of its dot folders. A workspace the user chose may group repos in folders
    (C:\\Apps\\Org\\Repo), so the project is the outermost git repo holding `cwd` up to
    MAX_DEPTH below the workspace. With no repo there (so a plain folder beside repos can still
    be opened), it is the shallowest folder on the way that holds no repo, else the folder
    opened itself (the deepest, within MAX_DEPTH). So every non-dot folder in the workspace is
    in a project, as shared/workspace.ts inWorkspace says."""
    top_path = Path(ws or path())
    top = os.path.normcase(os.path.realpath(str(top_path)))
    here = os.path.normcase(os.path.realpath(str(cwd)))
    if not here.startswith(top + os.sep):
        return None
    parts = here[len(top) + 1 :].split(os.sep)
    if parts[0].startswith("."):
        return None
    chain: list[Path] = []
    folder = top_path
    for part in parts[:MAX_DEPTH]:
        entry = _on_disk(folder, part)
        if entry is None or part.startswith("."):
            break
        chain.append(entry)
        folder = entry
    if not chain:
        return None
    # The outermost repo: a repo's own subfolders (and a repo vendored inside it) are that repo.
    repo = next((entry for entry in chain if _is_repo(entry)), None)
    if repo is not None:
        return repo
    # A folder holding repos is not the project of a plain folder below it: those repos are
    # projects of their own. The list (projects) still shows only the repos, and the same reach
    # counts here: repos up to MAX_DEPTH below the workspace.
    plain = next(
        (entry for depth, entry in enumerate(chain, 1) if not _repos_in(entry, MAX_DEPTH - depth)),
        None,
    )
    return plain if plain is not None else chain[-1]


def holds_repos(folder) -> bool:
    """Whether a folder that is not a repo groups repos below it, MAX_DEPTH down at most (as a
    folder of an organisation's repos does). Its own AGENTS.md is never its memory file
    (config.py)."""
    folder = Path(folder)
    return not _is_repo(folder) and bool(_repos_in(folder, MAX_DEPTH))


def _read_registry(ws: Path) -> dict:
    try:
        data = json.loads((ws / REGISTRY).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    entries = data.get("projects") if isinstance(data, dict) else None
    return entries if isinstance(entries, dict) else {}


def _write_registry(ws: Path, entries: dict) -> None:
    from minni_code.core import atomic

    text = json.dumps({"version": 1, "projects": entries}, indent=2, sort_keys=True)
    atomic.write_text(ws / REGISTRY, text + "\n")


def _register(ws: Path, name: str, origin: str, source: str = "") -> None:
    entries = _read_registry(ws)
    entries[name] = {
        "origin": origin,
        "source": source,
        "created": time.strftime("%Y-%m-%d"),
        "opened": time.strftime("%Y-%m-%d"),
    }
    _write_registry(ws, entries)


def touch(project: Path, ws: Optional[Path] = None) -> None:
    """Record an open. The list's order is a convenience: a failure here stops nothing."""
    top = Path(ws or path())
    try:
        entries = _read_registry(top)
        entry = entries.setdefault(project.name, {"origin": "found"})
        if entry.get("opened") != time.strftime("%Y-%m-%d"):
            entry["opened"] = time.strftime("%Y-%m-%d")
            _write_registry(top, entries)
    except OSError:
        pass


def _subfolders(folder: Path) -> list[Path]:
    try:
        return sorted(
            (
                e
                for e in folder.iterdir()
                if e.is_dir()
                and not e.is_symlink()
                and not e.name.startswith(".")
                and e.name not in _NOT_PROJECTS
            ),
            key=lambda e: e.name.lower(),
        )
    except OSError:
        return []


def _repos_in(folder: Path, depth: int) -> list[Path]:
    """The git repos under a folder that is not one itself, `depth` levels down at most."""
    if depth <= 0:
        return []
    found: list[Path] = []
    for entry in _subfolders(folder):
        if _is_repo(entry):
            found.append(entry)
        else:
            found.extend(_repos_in(entry, depth - 1))
    return found


def projects(ws: Optional[Path] = None) -> list[Project]:
    """Every project in the workspace, last opened first. A top folder is a project, unless it
    is not a repo and holds repos (a chosen workspace like C:\\Apps groups them): then each repo
    in it, up to MAX_DEPTH below the workspace, is one, named by its path ("MinniAI/MinniCode").
    A folder that is not in the registry (made by hand, or by the Setup's C:\\MinniCode) is
    still a project."""
    top = Path(ws or path())
    entries = _read_registry(top)
    found = []
    names = []
    for entry in _subfolders(top):
        inner = [] if _is_repo(entry) else _repos_in(entry, MAX_DEPTH - 1)
        if not inner:
            names.append(entry.name)
        names.extend(repo.relative_to(top).as_posix() for repo in inner)
    for name in names:
        entry = entries.get(name)
        entry = entry if isinstance(entry, dict) else {}
        found.append(
            Project(name, top / name, str(entry.get("origin") or "found"), entry.get("opened", ""))
        )
    # Last opened first, then A to Z (a chosen workspace starts with dozens never opened).
    found.sort(key=lambda p: p.name.lower())
    found.sort(key=lambda p: p.opened or "", reverse=True)
    return found


def find(name: str, ws: Optional[Path] = None) -> Optional[Project]:
    """By its listed name ("MinniAI/MinniCode"), or by its folder's own name when only one
    project has it ("MinniCode")."""
    wanted = name.replace("\\", "/").strip("/").casefold()
    found = projects(ws)
    exact = next((p for p in found if p.name.casefold() == wanted), None)
    if exact is not None:
        return exact
    same = [p for p in found if p.path.name.casefold() == wanted]
    return same[0] if len(same) == 1 else None


def check_name(name: str, ws: Path) -> Path:
    if not _NAME.match(name or "") or _DEVICE.match(name):
        raise WorkspaceError(
            f"'{name}' cannot be a project name: use letters, numbers, spaces, dots, dashes "
            "and underscores, up to 64 characters."
        )
    if find(name, ws) is not None or (ws / name).exists():
        raise WorkspaceError(f"{ws / name} already exists.")
    return ws / name


def _git_init(root: Path) -> None:
    subprocess.run(
        ["git", "init", "-q"],
        cwd=root,
        capture_output=True,
        text=True,
        check=True,
        timeout=30,
    )


def _lay_memory(root: Path) -> str:
    from minni_code.memory import engine_layout

    return engine_layout.adopt(str(root))


def new(name: str, ws: Optional[Path] = None) -> Path:
    """A new project: a git repo with the memory structure in place."""
    top = Path(ws or path())
    root = check_name(name, top)
    root.mkdir(parents=True)
    try:
        _git_init(root)
    except (OSError, subprocess.SubprocessError) as e:
        shutil.rmtree(root, ignore_errors=True)
        raise WorkspaceError(f"Could not start a git repo in {root}: {e}") from e
    _lay_memory(root)
    _first_commit(root)
    _register(top, root.name, "new")
    return root


def _first_commit(root: Path) -> None:
    """A fleet starts from a commit on a clean tree, so a new project starts with one. Named for
    MinniCode so it works before the person has set up git; a failure only means no commit yet."""
    who = ["-c", "user.name=MinniCode", "-c", "user.email=minnicode@localhost"]
    for args in (["add", "-A"], [*who, "commit", "-q", "--no-verify", "-m", "Start"]):
        try:
            subprocess.run(["git", *args], cwd=root, capture_output=True, check=True, timeout=30)
        except (OSError, subprocess.SubprocessError):
            return


def new_numbered(base: str, ws: Optional[Path] = None) -> Path:
    """A fresh project named `base 1`, `base 2` and so on: the first number not taken."""
    top = Path(ws or path())
    number = 1
    while (top / f"{base} {number}").exists() or find(f"{base} {number}", top) is not None:
        number += 1
    return new(f"{base} {number}", top)


def new_room(ws: Optional[Path] = None) -> Path:
    """A fresh project for a Safe Room with no project of its own: Safe Room 1, 2 and so on."""
    return new_numbered("Safe Room", ws)


def new_untitled(ws: Optional[Path] = None) -> Path:
    """Desktop's New session: a fresh project, Project 1, 2 and so on."""
    return new_numbered("Project", ws)


def _check_source(source: Path, top: Path) -> None:
    from minni_code.tools.fs import root_is_allowed

    if not source.is_dir():
        raise WorkspaceError(f"{source} is not a folder.")
    if project_for(str(source), top) is not None or _same(source, top):
        raise WorkspaceError(f"{source} is already in the workspace.")
    inside = os.path.normcase(os.path.realpath(str(top))).startswith(
        os.path.normcase(os.path.realpath(str(source))) + os.sep
    )
    if inside or not root_is_allowed(str(source)):
        raise WorkspaceError(f"{source} cannot be imported: it is not a project folder.")


def import_folder(source: str, name: str = "", ws: Optional[Path] = None) -> tuple[Path, str, str]:
    """Bring a local folder in. Returns (root, how, memory note); `how` is "moved", or "copied"
    when it could not be moved (another drive, or a program, such as the terminal this was typed
    in, is inside it). A copy leaves the original where it is."""
    top = Path(ws or path())
    src = Path(source).expanduser().resolve()
    _check_source(src, top)
    root = check_name(name or src.name, top)
    if _same(os.getcwd(), src) or _inside(os.getcwd(), src):
        os.chdir(top)  # this process must not be the one holding the folder open
    how = "moved"
    try:
        os.rename(src, root)
    except OSError:
        how = "copied"
        try:
            shutil.copytree(src, root, symlinks=True)
        except (OSError, shutil.Error) as e:
            shutil.rmtree(root, ignore_errors=True)
            raise WorkspaceError(f"Could not copy {src}: {e}") from e
    if not (root / ".git").exists():
        try:
            _git_init(root)
        except (OSError, subprocess.SubprocessError) as e:
            raise WorkspaceError(f"{root} is here, but git could not start in it: {e}") from e
    note = _lay_memory(root)
    _register(top, root.name, how, str(src))
    return root, how, note


def is_url(text: str) -> bool:
    return bool(_GIT_URL.match(text or ""))


def _name_from_url(url: str) -> str:
    tail = re.split(r"[/:]", url.rstrip("/"))[-1]
    return tail[:-4] if tail.lower().endswith(".git") else tail


def import_url(url: str, name: str = "", ws: Optional[Path] = None) -> tuple[Path, str]:
    """Clone a repository in, through `git.clone_safely`: no hooks, submodules, symlinks or
    `ext::` transport. Only the https, ssh, git@ and file forms."""
    from minni_code.tools import git as git_tools
    from minni_code.tools.fs import ToolError

    if not is_url(url):
        raise WorkspaceError(f"{url} is not a git address MinniCode clones.")
    top = Path(ws or path())
    root = check_name(name or _name_from_url(url), top)
    try:
        git_tools.clone_safely(url, str(root), local_ok=True)
    except ToolError as e:
        raise WorkspaceError(str(e)) from e
    note = _lay_memory(root)
    _register(top, root.name, "cloned", url)
    return root, note


def remove(name: str, ws: Optional[Path] = None) -> Path:
    """Take a project off the list. Its files are never deleted; a folder that still exists
    reappears as found, so this only clears what the registry knows."""
    top = Path(ws or path())
    project = find(name, top)
    if project is None:
        raise WorkspaceError(f"No project named '{name}' in {top}.")
    entries = _read_registry(top)
    entries.pop(project.name, None)
    _write_registry(top, entries)
    return project.path


def move_legacy_home() -> str:
    """Move the old home under the workspace. Returns "moved", "copied" or a failure message's
    empty string. A copy leaves the old folder; the new one is used from now on."""
    legacy = legacy_home()
    target = path() / HOME_NAME
    try:
        os.rename(legacy, target)
        return "moved"
    except OSError:
        pass
    try:
        target.mkdir()
        _private(target)  # first: the copy holds keys, and each file inherits from here
        shutil.copytree(legacy, target, symlinks=True, dirs_exist_ok=True)
        return "copied"
    except (OSError, shutil.Error):
        shutil.rmtree(target, ignore_errors=True)
        return ""
