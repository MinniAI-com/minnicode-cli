import fnmatch
import functools
import os
import re
import shutil
import subprocess
from typing import Optional

from minni_code.core import toolresult
from minni_code.tools.fs import (
    ToolError,
    assert_allowed_root,
    is_memory_dir_path,
    is_protected_path,
    is_reserved_file,
    is_secret_path,
    one_line,
)

# Git runs code from repository configuration, not just from its arguments:
# .git/hooks/*, core.hooksPath, diff.external, core.fsmonitor and core.pager
# are all "run this program" settings. Even with .git/ now unwritable by the
# file tools (fs.RESERVED_DIRS), a repo that arrives already carrying them
# would execute them the moment MinniCode ran git in it. Every invocation
# therefore overrides them on the command line, where repo config cannot win.
# core.sshCommand is deliberately NOT overridden (it would break the allowed
# SSH remote) and is refused separately in _refuse_hostile_config instead.
_GIT_SAFE_FLAGS = [
    "--no-pager",
    # Empty, not "false": both mean off, but git before 2.36 reads any word here as the name of a
    # program, runs "false" and writes the index anew at every status.
    "-c",
    "core.fsmonitor=",
    "-c",
    "protocol.ext.allow=never",
    # Git started in a submodule reads that submodule's own config, so none is started there:
    # not to update it, push it, fetch it or show what changed in it.
    "-c",
    "submodule.recurse=false",
    "-c",
    "push.recurseSubmodules=no",
    "-c",
    "fetch.recurseSubmodules=false",
    "-c",
    "diff.submodule=short",
    "-c",
    "status.submoduleSummary=false",
    # A log that checks signatures runs the signing program.
    "-c",
    "log.showSignature=false",
]


def _hooks_off() -> str:
    """core.hooksPath for every git call: an absolute folder in MinniCode's home, which no
    tool may write, so it never holds a hook. A relative folder would resolve inside the working
    tree: a file tool could create its post-commit and the next commit would run it, outside
    the shell gate and with the full environment."""
    from minni_code.core.config import user_home_dir

    return os.path.join(os.path.abspath(str(user_home_dir())), "no-git-hooks")


# diff.external is handled with --no-ext-diff on the diff commands themselves:
# `-c diff.external=` sets it to the empty string, which git then tries to
# spawn ("cannot spawn : No such file or directory") and every diff fails.
_NO_EXT_DIFF = "--no-ext-diff"

# Local repo settings that name a program to run and that the flags above
# cannot neutralize. If one is set, MinniCode refuses to change anything in
# the repo (read-only status/diff still work, so the user can see why).
_HOSTILE_CONFIG_KEYS = (
    "core.sshcommand",
    "core.editor",
    "core.askpass",
    "core.gitproxy",
    "core.alternaterefscommand",
    "credential.helper",
    "diff.external",
    "gc.recentobjectshook",
    "gpg.program",
    "gpg.ssh.defaultkeycommand",
    "interactive.difffilter",
    "sequence.editor",
)
# The same kind of setting under a name of the repo's choosing: a keyed credential helper,
# a diff textconv or command, a clean/smudge filter (run by status and diff too), a merge
# driver, a signing program. Matched with fnmatch on the lowercased key: `credential.<url>.helper`
# and `diff.<x>.textconv` pass the exact list, and git_diff would run the textconv.
_HOSTILE_CONFIG_PATTERNS = (
    "credential.*.helper",
    "diff.*.textconv",
    "diff.*.command",
    "filter.*.clean",
    "filter.*.smudge",
    "filter.*.process",
    # A hook named in the config (git 2.54) runs whatever core.hooksPath says.
    "hook.*.command",
    "merge.*.driver",
    "tar.*.command",
    "trailer.*.cmd",
    "trailer.*.command",
    "gpg.*.program",
    # The program a push or fetch runs on the other end; with a local-path remote it runs here,
    # with the full environment. vcs names a git-remote-<vcs> helper.
    "remote.*.receivepack",
    "remote.*.uploadpack",
    "remote.*.vcs",
)

# MinniCode never pushes directly to these: hard-coded, not user-configurable
# from a tool call. Push to a feature branch and open a PR by hand instead.
_PROTECTED_BRANCHES = {"main", "master"}

# Same rationale as fs.py's MAX_READ_CHARS -- an uncapped diff on a large
# changeset can overflow a free-tier model's context.
MAX_DIFF_CHARS = 20_000


class GitRefused(ToolError):
    """What git could not do here, or MinniCode will not. The text is shown to the user as it is."""


class HostileRepo(GitRefused):
    """The repository's own config would make git run a program, so git was not run."""


# What each git command may do in a repository someone else made. It is decided here, for every
# caller, because a project that was unpacked (not cloned) arrives with its own .git/config.
# These only read, and run nothing the config names once _GIT_SAFE_FLAGS are set.
_READS = {
    "cat-file",
    "check-ignore",
    "config",
    "for-each-ref",
    "init",
    "log",
    "ls-files",
    "ls-tree",
    "merge-base",
    "rev-list",
    "rev-parse",
    "symbolic-ref",
    "version",
}
# These read too, but run a clean filter and the index hook (_READ_ONLY_PATTERNS).
_COMPARES = {"diff", "status"}
# These may need the person's own sign-in: a remote, or a file git downloads on checkout. They
# keep the whole environment. Every other command stays on this computer and gets no key.
_SIGNS_IN = {
    "archive",
    "checkout",
    "fetch",
    "ls-remote",
    "merge",
    "pull",
    "push",
    "reset",
    "switch",
    "worktree",
}
# Read commands that never open an object, so there is none for git to go and fetch.
_NO_OBJECTS = {"check-ignore", "config", "init", "ls-files", "remote", "symbolic-ref", "version"}
_NO_OBJECTS_REV_PARSE = {"--abbrev-ref", "--git-path", "--show-toplevel"}
# Written after the command's name. Without the first, git runs `git status` in each submodule,
# where the submodule's config names the programs. A submodule on another commit still shows.
_COMPARE_FLAGS = ["--ignore-submodules=dirty", "--submodule=short", "--no-ext-diff"]


def _subcommand(args: list[str]) -> int:
    """Where the command's name is in `args`, after git's own options (`-c name=value`)."""
    at = 0
    while at < len(args) and args[at].startswith("-"):
        at += 2 if args[at] in ("-c", "-C") else 1
    return at


def _only_reads(name: str, rest: list[str]) -> bool:
    first = rest[0] if rest else ""
    return (
        name in _READS
        or (name == "remote" and first == "get-url")
        or (name == "worktree" and first in ("list", "prune"))
    )


@functools.lru_cache(maxsize=1)
def _stays_local() -> bool:
    """Whether this git can be told not to fetch a missing object by itself (2.45 and later,
    and older versions that got the fix)."""
    try:
        done = subprocess.run(
            ["git", "--no-lazy-fetch", "version"], capture_output=True, timeout=30
        )
    except (OSError, subprocess.SubprocessError):
        return True  # no git: the command itself says so
    return done.returncode == 0


def _refuse_before(root: str, name: str, rest: list[str]) -> None:
    """Raise HostileRepo when running this command here could run a program the repository
    chose."""
    if not (_only_reads(name, rest) or name in _COMPARES):
        _refuse_hostile_config(root)
        if name in _SIGNS_IN:
            return
    elif name in _COMPARES:
        key = _hostile_key(root, read_only=True)
        if key:
            raise HostileRepo(_hostile_message(key))
    no_objects = name in _NO_OBJECTS or (
        name == "rev-parse" and rest and rest[0] in _NO_OBJECTS_REV_PARSE
    )
    if no_objects or _stays_local():
        return
    keys, _whole = _repo_config_keys(root)
    if any(fnmatch.fnmatchcase(k, pat) for k in keys for pat in _PARTIAL_CLONE_PATTERNS):
        raise HostileRepo(PARTIAL_CLONE)


def _git_env(name: str, env: Optional[dict]) -> dict:
    """The environment for one git command. One that stays on this computer gets no credential
    and never fetches: git fetches an object it misses from a remote the config names, with the
    ssh program the config names."""
    from minni_code.tools.shell import secret_env_name

    base = dict(os.environ if env is None else env)
    if name in _SIGNS_IN:
        return base
    base = {k: v for k, v in base.items() if not secret_env_name(k)}
    base["GIT_NO_LAZY_FETCH"] = "1"
    return base


def _run_git(
    root: str,
    args: list[str],
    timeout: int = 30,
    env: Optional[dict] = None,
    errors: str = "replace",
) -> subprocess.CompletedProcess:
    """Run git here. Raises HostileRepo, without running it, when the repository's own config
    would make this command run a program."""
    how = {"text": True, "encoding": "utf-8", "errors": errors}
    return _start_git(root, args, timeout, env, how)


def read_blob(root: str, commit: str, path: str, timeout: int = 30) -> Optional[bytes]:
    """The bytes of `path` as `commit` holds it, or None when git cannot read it here: git never
    goes to a remote for one it misses. Raises HostileRepo as _run_git does."""
    done = _start_git(root, ["cat-file", "blob", f"{commit}:{path}"], timeout, None, {})
    return done.stdout if done.returncode == 0 else None


def run_bytes(
    root: str, args: list[str], timeout: int, given: Optional[bytes] = None
) -> subprocess.CompletedProcess:
    """_run_git with bytes in and out, for file names and contents as they are. It never waits
    for git's lock and never writes the index anew, so it can run beside the person's own git."""
    env = {**os.environ, "GIT_OPTIONAL_LOCKS": "0"}
    return _start_git(root, args, timeout, env, {"input": given or b""})


def _start_git(
    root: str, args: list[str], timeout: int, env: Optional[dict], how: dict
) -> subprocess.CompletedProcess:
    """The one place a git program starts for a project (`how`: how its output is decoded)."""
    assert_allowed_root(root)
    at = _subcommand(args)
    name, rest = (args[at] if at < len(args) else ""), list(args[at + 1 :])
    _refuse_before(root, name, rest)
    if name in _COMPARES:
        flags = _COMPARE_FLAGS if name == "diff" else _COMPARE_FLAGS[:1]
        args = [*args[: at + 1], *flags, *rest]
    try:
        return subprocess.run(
            ["git", *_GIT_SAFE_FLAGS, "-c", f"core.hooksPath={_hooks_off()}", *args],
            cwd=root,
            capture_output=True,
            timeout=timeout,
            env=_git_env(name, env),
            **how,
        )
    except FileNotFoundError as e:
        raise ToolError("git is not installed or not on PATH") from e


def env_for_gh() -> dict:
    """The environment for `gh`, which runs git itself in the project: the person's own, with
    the settings every git call here gets on its command line."""
    env = dict(os.environ)
    try:
        count = max(0, int(env.get("GIT_CONFIG_COUNT") or 0))
    except ValueError:
        count = 0
    settings = [x for x in _GIT_SAFE_FLAGS if "=" in x] + [f"core.hooksPath={_hooks_off()}"]
    for setting in settings:
        key, _eq, value = setting.partition("=")
        env[f"GIT_CONFIG_KEY_{count}"], env[f"GIT_CONFIG_VALUE_{count}"] = key, value
        count += 1
    env["GIT_CONFIG_COUNT"] = str(count)
    env["GIT_NO_LAZY_FETCH"] = "1"
    return env


# What runs during a read-only status or diff: a clean/smudge filter, and a hook named in the
# config when git writes the index. diff.external and textconv are switched off on the command
# line (--no-ext-diff, --no-textconv), so a repo that sets them still shows its status and diff,
# which is how the user finds out.
_READ_ONLY_PATTERNS = (
    "filter.*.clean",
    "filter.*.smudge",
    "filter.*.process",
    "hook.*.command",
)
# A clone that left objects behind for git to fetch when one is needed.
_PARTIAL_CLONE_PATTERNS = (
    "extensions.partialclone",
    "remote.*.promisor",
    "remote.*.partialclonefilter",
)
PARTIAL_CLONE = (
    "This repository is a partial clone, and this version of git would connect to its remote by "
    "itself. Update git to 2.45 or later to use it here."
)


_REPO_SCOPES = ("local", "worktree")
_WORKTREE_CONFIG = "extensions.worktreeconfig"


def _listed_keys(listing: str) -> list[str]:
    """The lowercased keys in `git config --list -z`. With -z the value follows a newline, which
    no key can hold; the plain list writes key=value, and a filter named `a=b` would read as
    the key `filter.a`."""
    return [entry.split("\n", 1)[0].strip().lower() for entry in listing.split("\0") if entry]


def _repo_config_keys(root: str, env: Optional[dict] = None) -> tuple[list[str], bool]:
    """The lowercased keys this repository's own config sets, and whether that is all of it:
    .git/config and, with extensions.worktreeConfig, the worktree's config.worktree, with the
    files they include. `--local` alone never lists config.worktree, so a filter set there would
    run on git_commit. A git too old for --show-scope is asked for the local
    config only, which is not all of it once that config turns worktree config on."""
    scoped = _run_git(root, ["config", "--list", "-z", "--show-scope", "--includes"], env=env)
    if scoped.returncode == 0:
        parts = scoped.stdout.split("\0")
        keys = []
        for scope, entry in zip(parts[::2], parts[1::2], strict=False):
            if scope.strip().lower() in _REPO_SCOPES:
                keys += _listed_keys(entry)
        return keys, True
    local = _run_git(root, ["config", "--local", "--includes", "--list", "-z"], env=env)
    if local.returncode != 0:
        return [], True  # not a repo, or no local config: nothing to refuse
    keys = _listed_keys(local.stdout)
    return keys, _WORKTREE_CONFIG not in keys


class _SubmoduleKey(str):
    """A setting found in a submodule's config; `folder` is the submodule."""

    folder = ""


def _submodules(folder: str, env: Optional[dict]) -> list[str]:
    """The folders of the submodules checked out in this repository: git starts itself in each
    when it stages or commits."""
    listed = _run_git(folder, ["ls-files", "-s", "-z"], env=env, errors="surrogateescape")
    if listed.returncode != 0:
        return []
    found = []
    for entry in listed.stdout.split("\0"):
        meta, _tab, path = entry.partition("\t")
        if meta.startswith("160000 "):
            sub = os.path.join(folder, path)
            if os.path.lexists(os.path.join(sub, ".git")):
                found.append(sub)
    return found


def _hostile_in(root: str, env: Optional[dict], patterns: tuple) -> Optional[str]:
    keys, whole = _repo_config_keys(root, env)
    if not whole:
        return _WORKTREE_CONFIG
    for key in keys:
        if any(fnmatch.fnmatchcase(key, pat) for pat in patterns):
            return key
    return None


def _hostile_key(root: str, read_only: bool = False) -> Optional[str]:
    """The first setting in this repo's own config (local and worktree, files they include
    too) that makes git run a program, or None. read_only: only what a status or diff would
    run. Otherwise its submodules' configs are read too, and theirs. Config git could not list
    in full is refused by the setting that hid the rest."""
    if read_only:
        return _hostile_in(root, None, _READ_ONLY_PATTERNS)
    patterns = _HOSTILE_CONFIG_KEYS + _HOSTILE_CONFIG_PATTERNS
    key = _hostile_in(root, None, patterns)
    if key:
        return key
    top = _run_git(root, ["rev-parse", "--show-toplevel"])
    if top.returncode != 0 or not top.stdout.strip():
        return None
    first = top.stdout.rstrip("\r\n")
    # As git starts itself in a submodule: with that folder's .git and no search above it.
    env = {**os.environ, "GIT_DIR": ".git"}
    todo, seen = _submodules(first, None), set()
    while todo:
        sub = todo.pop()
        real = os.path.realpath(sub)
        if real in seen:
            continue
        seen.add(real)
        key = _hostile_in(sub, env, patterns)
        if key:
            found = _SubmoduleKey(key)
            found.folder = os.path.relpath(sub, first).replace("\\", "/")
            return found
        todo += _submodules(sub, env)
    return None


def _hostile_message(key: str) -> str:
    folder = getattr(key, "folder", "")
    whose = f"The submodule {folder}'s" if folder else "This repository's"
    where = f'-C "{folder}" ' if folder else ""
    return (
        f"{whose} local git config sets '{key}', which makes git run an "
        "external program. Refusing to run git here. Ask the user to remove it "
        f"(git {where}config --local --unset {key}) before continuing."
    )


def _refuse_hostile_config(root: str) -> None:
    """Refuse to run git in a repo whose LOCAL config names a program to run. status and
    diff return the same reason as their result instead of raising (the turn's environment
    and /status read them), and no longer run: a filter or textconv runs inside them too."""
    key = _hostile_key(root)
    if key:
        raise HostileRepo(_hostile_message(key))


def _no_dashes(paths, what: str = "path") -> list[str]:
    """Paths for a git command, after `--`; one that starts with '-' would be read as an
    option (`--output=<file>` would make git_diff write anywhere)."""
    out = []
    for path in paths or []:
        path = str(path)
        if path.strip().startswith("-"):
            raise ToolError(
                f"'{path}' is not a {what}: a name starting with '-' reads as an option."
            )
        out.append(path)
    return out


def _current_branch(root: str) -> str:
    result = _run_git(root, ["rev-parse", "--abbrev-ref", "HEAD"])
    if result.returncode != 0:
        # A repo with no commit yet (`git init`): rev-parse has no HEAD to resolve, but HEAD
        # still names its branch. A folder with no repo fails both and still raises.
        unborn = _run_git(root, ["symbolic-ref", "--short", "-q", "HEAD"])
        if unborn.returncode == 0 and unborn.stdout.strip():
            return unborn.stdout.strip()
        raise ToolError(f"Couldn't determine current branch: {result.stderr.strip()}")
    return result.stdout.strip()


def _origin_url(root: str) -> str:
    """The repo's 'origin' remote URL. Push and PR are open to whatever
    'origin' actually is: the only hard-coded refusal is having no origin at all."""
    result = _run_git(root, ["remote", "get-url", "origin"])
    if result.returncode != 0:
        raise ToolError("Refusing to push: this repo has no 'origin' remote. Add one first.")
    return result.stdout.strip()


def git_status(root: str) -> str:
    try:
        result = _run_git(root, ["status", "--porcelain"])
    except HostileRepo as e:
        return f"(git status not run: {e})"
    if result.returncode != 0:
        return f"(not a git repository: {result.stderr.strip() or 'git status failed'})"
    return result.stdout.strip() or "(clean working tree)"


def git_diff(root: str, path: str = None) -> str:
    args = ["diff", _NO_EXT_DIFF, "--no-textconv"]
    if path:
        args += ["--", *_no_dashes([path])]
    try:
        result = _run_git(root, args)
    except HostileRepo as e:
        return f"(git diff not run: {e})"
    if result.returncode != 0:
        return f"(git diff failed: {result.stderr.strip() or 'not a git repository'})"
    output = result.stdout.strip()
    if not output:
        return "(no changes)"
    if len(output) > MAX_DIFF_CHARS:
        from minni_code.safety import redact

        output = (
            redact.head(output, MAX_DIFF_CHARS)
            + f"\n[...diff truncated at {MAX_DIFF_CHARS} chars -- pass path to narrow it...]"
        )
    return output


def not_diffable(root: str, paths: list[str]) -> list[str]:
    """The paths `git diff` shows nothing for: untracked ones, or all of them outside a repo."""
    if not paths:
        return []
    result = _run_git(root, ["ls-files", "--", *paths])
    if result.returncode != 0:
        return list(paths)
    tracked = {line.strip() for line in result.stdout.splitlines() if line.strip()}
    return [p for p in paths if p.replace("\\", "/") not in tracked]


def preview_git_commit(root: str, message: str, paths: list[str] = None) -> str:
    """git_commit stages *before* committing (git add -A, or the given
    paths), so a --cached diff at preview time -- before that staging has
    happened -- shows nothing to approve. Diff against HEAD instead: it
    shows the same working-tree changes that are about to be staged and
    committed, whether or not anything is staged yet. git diff HEAD alone
    still misses brand-new untracked files (git never diffs those against
    anything), so status --porcelain is included too."""
    paths = _no_dashes(paths)
    diff_args = ["diff", _NO_EXT_DIFF, "--no-textconv", "HEAD", "--", *paths]
    try:
        changes = _run_git(root, diff_args).stdout.strip()
    except HostileRepo as e:
        return f"Commit message: {message}\n\n(not run: {e})"
    status_args = (
        ["status", "--porcelain"] if not paths else ["status", "--porcelain", "--", *paths]
    )
    status = _run_git(root, status_args).stdout.strip()

    if not changes and not status:
        changes = "(no changes -- this would create an empty commit)"
    scope = f"paths: {', '.join(paths)}" if paths else "ALL changes (git add -A)"
    excluded = _secret_paths_in_status(status)
    note = f"\nLeft out (secret or protected): {', '.join(excluded)}" if excluded else ""
    if status and not changes:
        # New files only: git has nothing to diff them against, so no empty heading.
        changes = "(no diff against the last commit: the changes are new files, listed above)"
    body = f"Status:\n{status}\n\nDiff:\n{changes}" if status else changes
    return f"Commit message: {message}\nStaging scope: {scope}{note}\n\n{body}"


def must_not_stage(path: str) -> bool:
    """Secrets, protected paths, and MinniCode's own config: never committed
    by the agent, whether it named them or `git add -A` swept them in."""
    path = path.strip()
    return bool(path) and (
        is_secret_path(path)
        or is_protected_path(path)
        or is_reserved_file(path)
        or is_memory_dir_path(path)
    )


def _secret_paths_in_status(status: str) -> list[str]:
    """Paths from `git status --porcelain` output that must not be staged."""
    found = []
    for line in status.splitlines():
        if len(line) < 4:
            continue
        path = line[3:].strip().split(" -> ")[-1].strip('"')
        if must_not_stage(path):
            found.append(path)
    return found


def git_commit(root: str, message: str, paths: list[str] = None) -> str:
    """Stage and commit. Secret-looking files (.env, keys, certificates) are
    never staged by the catch-all path, and are refused if named explicitly:
    a coding agent must not be the thing that pushes a credential to GitHub."""
    _refuse_hostile_config(root)
    paths = _no_dashes(paths)
    if paths:
        secret = [p for p in paths if must_not_stage(p)]
        if secret:
            raise ToolError(
                f"Refusing to stage secret-looking file(s): {', '.join(secret)}. "
                "Add them to .gitignore instead."
            )
    add_args = ["add", "-A"] if not paths else ["add", "--", *paths]
    add_result = _run_git(root, add_args)
    if add_result.returncode != 0:
        raise ToolError(f"git add failed: {add_result.stderr.strip()}")

    # After every add, named paths included: a folder ("." or "src") sweeps in a .env as
    # surely as -A does (paths=["."] would commit .env).
    staged = _run_git(root, ["diff", "--cached", "--name-only"]).stdout.splitlines()
    excluded = [p.strip() for p in staged if must_not_stage(p)]
    if excluded:
        _run_git(root, ["reset", "-q", "--", *excluded])

    # --no-verify: belt to _GIT_SAFE_FLAGS' braces. Even if a hook path were
    # somehow reachable, a commit made by the agent never runs one.
    commit_result = _run_git(root, ["commit", "--no-verify", "-m", message])
    if commit_result.returncode != 0:
        return toolresult.Failure(
            f"git commit failed (exit {commit_result.returncode}): {commit_result.stderr.strip()}"
        )
    note = (
        f"\nLeft out of the commit (secret or protected): {', '.join(excluded)}" if excluded else ""
    )
    return commit_result.stdout.strip() + note


def _checked_base(root: str, base: Optional[str]) -> Optional[str]:
    """The base ref to branch from, or None for HEAD. Never an option (a leading '-'),
    and it must name a commit, so a bad base fails before anything is switched."""
    base = (base or "").strip()
    if not base:
        return None
    if base.startswith("-"):
        raise ToolError(f"'{base}' is not a branch or commit name.")
    if _run_git(root, ["rev-parse", "--verify", "--quiet", f"{base}^{{commit}}"]).returncode:
        raise ToolError(f"No branch or commit named '{base}' in this repository.")
    return base


def preview_git_checkout_branch(root: str, branch: str, base: Optional[str] = None) -> str:
    start = _checked_base(root, base) or _current_branch(root)
    return f"Create and switch to new branch '{branch}' from '{start}'."


def git_checkout_branch(root: str, branch: str, base: Optional[str] = None) -> str:
    _refuse_hostile_config(root)
    start = _checked_base(root, base)
    from_name = start or _current_branch(root)
    result = _run_git(root, ["checkout", "-b", branch, *([start] if start else [])])
    if result.returncode != 0:
        return toolresult.Failure(
            f"git checkout -b failed (exit {result.returncode}): {result.stderr.strip()}"
        )
    # Name the starting point: a model asked for "from main" while on another branch must
    # be able to see that it did not get main.
    sha = _run_git(root, ["rev-parse", "--short", "HEAD"]).stdout.strip()
    return f"Switched to a new branch '{branch}', created from '{from_name}' at {sha}."


GIT_TOO_SLOW = (
    "git took too long to read this repository and was stopped. Run git status in the folder "
    "to see why, then try again."
)


def _branch_git(root: str, args: list[str]) -> subprocess.CompletedProcess:
    try:
        return _run_git(root, args)
    except subprocess.TimeoutExpired:
        raise GitRefused(GIT_TOO_SLOW) from None


def toplevel(root: str) -> Optional[str]:
    """The top folder of the repository (or worktree) `root` is in; None outside one."""
    done = _branch_git(root, ["rev-parse", "--show-toplevel"])
    if done.returncode != 0:
        return None
    return done.stdout.strip() or None


def repo_below(root: str, paths=None) -> tuple[str, str]:
    """(the folder git runs in, its name under `root`, or "" when it is `root`).

    A session can be in a folder that holds the project: `git init` runs in the project by
    run_shell, then git_commit fails with "not a git repository" and the model moves the whole
    session to reach it. When the root is in no repository and one folder
    directly in it is one, that is the repository; with several, the paths named pick it."""
    if os.path.exists(os.path.join(root, ".git")) or toplevel(root):
        return root, ""
    try:
        kids = sorted(d for d in os.listdir(root) if os.path.exists(os.path.join(root, d, ".git")))
    except OSError:
        return root, ""
    firsts = {str(p).replace("\\", "/").strip("/").split("/")[0].casefold() for p in paths or []}
    if len(firsts) == 1:
        kids = [d for d in kids if d.casefold() in firsts] or kids
    if not kids:
        return root, ""
    if len(kids) > 1:
        raise ToolError(
            f"This folder is not a git repository, and {len(kids)} folders in it are: "
            f"{', '.join(map(one_line, kids))}. Name files of the one you mean in path or paths, "
            "or change_folder to it."
        )
    return os.path.join(root, kids[0]), kids[0]


def _under(name: str, path):
    """`path` as the repository in folder `name` sees it."""
    text = str(path).replace("\\", "/")
    if text.strip("/").casefold() == name.casefold():
        return "."
    if text.casefold().startswith(name.casefold() + "/"):
        return text[len(name) + 1 :]
    return path


def below(tool):
    """`tool` run in the one repository below the root when the root is in none, with the
    paths it was given turned to that repository's own, and a first line that says so."""

    @functools.wraps(tool)
    def run(root, *args, **kw):
        named = list(kw.get("paths") or []) + ([kw["path"]] if kw.get("path") else [])
        repo, name = repo_below(root, named)
        if not name:
            return tool(root, *args, **kw)
        if kw.get("paths"):
            kw["paths"] = [_under(name, p) for p in kw["paths"]]
        if kw.get("path"):
            kw["path"] = _under(name, kw["path"])
        out = tool(repo, *args, **kw)
        return f"(in the git repository {name}/; paths below are from that folder)\n{out}"

    return run


# Variables that point git at another repository or work tree: a `git init` under them would
# write somewhere other than the folder the person looked at.
_GIT_PLACE_ENV = (
    "GIT_DIR",
    "GIT_WORK_TREE",
    "GIT_INDEX_FILE",
    "GIT_OBJECT_DIRECTORY",
    "GIT_COMMON_DIR",
    "GIT_TEMPLATE_DIR",
)
_CLONE_REMOTE = ("https://", "ssh://")
_CLONE_LOCAL = ("file://",)
# Set on the command line for the clone, then written once into the clone's own config so they
# hold for every later checkout and pull too (`--config` would add a second core.symlinks on
# Windows, where git writes one at init, and `git config core.symlinks true` then fails):
# no symlinks (a link in someone else's repo pointing at ~/.ssh reads as a file in the project),
# no submodules pulled in behind the person's back.
_CLONE_CONFIG = (("core.symlinks", "false"), ("submodule.recurse", "false"))
CLONE_FORM = "{url} is not a git address MinniCode clones."
CLONE_FAILED = "git clone failed: {why}"
CLONE_COMMIT = "{commit} is not a full commit id (40 hex characters)."
_COMMIT = re.compile(r"[0-9a-f]{40}")


def _remove_clone(dest: str) -> None:
    """A failed clone's folder, gone: git's object files are read-only on Windows, which
    rmtree's ignore_errors would leave behind (a checkout that fails)."""
    import stat
    import sys

    def again(func, path, _exc):
        try:
            os.chmod(path, stat.S_IWRITE)
            func(path)
        except OSError:
            pass

    if not os.path.lexists(dest):
        return
    if sys.version_info >= (3, 12):
        shutil.rmtree(dest, onexc=again)
    else:
        shutil.rmtree(dest, onerror=again)


def clone_safely(
    url: str,
    dest: str,
    *,
    local_ok: bool = False,
    timeout: int = 600,
    commit: Optional[str] = None,
) -> None:
    """Clone someone else's repository with nothing in it able to run or reach out: no hooks
    (ours or the person's own global ones), no `ext::` transport, no fsmonitor, no submodules,
    no symlinks, NTFS and HFS path tricks refused. https, ssh and git@ only; file:// too when
    local_ok. The person's own git and credentials do the fetch: no call of MinniCode's own.
    `commit`: a full commit id to check out after the clone, as a
    plugin list pins one. Raises ToolError; a failed clone leaves no folder."""
    text = (url or "").strip()
    if commit is not None and not _COMMIT.fullmatch(commit):
        raise ToolError(CLONE_COMMIT.format(commit=commit))
    forms = _CLONE_REMOTE + (_CLONE_LOCAL if local_ok else ())
    scp_form = text.lower().startswith("git@") and ":" in text
    if not (text.lower().startswith(forms) or scp_form):
        raise ToolError(CLONE_FORM.format(url=url))
    if os.path.lexists(dest):
        raise ToolError(f"{dest} already exists.")
    args = ["git", *_GIT_SAFE_FLAGS, "-c", f"core.hooksPath={_hooks_off()}"]
    args += ["-c", "core.protectNTFS=true", "-c", "core.protectHFS=true"]
    for key, value in _CLONE_CONFIG:
        args += ["-c", f"{key}={value}"]
    steps = [[*args, "clone", "-q", "--no-recurse-submodules", "--", text, dest]]
    steps += [[*args, "-C", dest, "config", key, value] for key, value in _CLONE_CONFIG]
    if commit is not None:
        steps.append([*args, "-C", dest, "checkout", "-q", "--detach", commit, "--"])
    env = {k: v for k, v in os.environ.items() if k.upper() not in _GIT_PLACE_ENV}
    for step in steps:
        try:
            done = subprocess.run(
                step,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
                env=env,
            )
        except FileNotFoundError as e:
            raise ToolError("git is not installed or not on PATH") from e
        except (OSError, subprocess.SubprocessError) as e:
            _remove_clone(dest)
            raise ToolError(CLONE_FAILED.format(why=e)) from e
        if done.returncode:
            _remove_clone(dest)
            raise ToolError(CLONE_FAILED.format(why=(done.stderr or "").strip()[:300]))


def _shown_address(url: str) -> str:
    """A remote's address without the sign-in some carry (https://name:token@host)."""
    return re.sub(r"^([a-z][a-z0-9+.-]*://)[^/@]*@", r"\1", url.strip(), flags=re.IGNORECASE)


def _push_addresses(root: str) -> list[str]:
    """Where `git push origin` really sends: remote.origin.pushurl and the url rewrites are
    applied, and there can be more than one."""
    listed = _run_git(root, ["remote", "get-url", "--push", "--all", "origin"])
    return [_shown_address(x) for x in listed.stdout.splitlines() if x.strip()]


def preview_git_push(root: str) -> str:
    """No branch/remote/force args exist on this tool at all: it always
    pushes exactly 'the branch you're currently on' to 'origin', and refuses
    outright if there is no 'origin' remote or that branch is main/master.
    Both refusals are enforced here AND in git_push itself, so a model that
    skips the preview still can't push anywhere disallowed."""
    try:
        pulls = _shown_address(_origin_url(root))
    except ToolError as e:
        return f"REFUSED: {e}"
    pushes = _push_addresses(root)
    to = f"origin ({' and '.join(pushes) or pulls})"
    if pushes and pushes != [pulls]:
        to += f". This is not where it pulls from ({pulls})"

    branch = _current_branch(root)
    if branch == "HEAD":
        # git rev-parse --abbrev-ref HEAD literally returns "HEAD" in a
        # detached-HEAD state (no real branch) -- not covered by the
        # main/master check below, and pushing it as-is would run
        # `git push origin HEAD:HEAD`, a nonsense unnamed target.
        return "REFUSED: not on a branch (detached HEAD) -- use git_checkout_branch first."
    if branch in _PROTECTED_BRANCHES:
        return (
            f"REFUSED: current branch is '{branch}'. MinniCode never pushes directly to "
            "main/master: use git_checkout_branch to create a feature branch first."
        )

    log = _run_git(root, ["log", f"origin/{branch}..HEAD", "--oneline"])
    if log.returncode != 0:
        commits = _run_git(root, ["log", "--oneline", "-10"]).stdout.strip() or "(no commits)"
        return f"Push new branch '{branch}' to {to}. No upstream yet. Commits:\n{commits}"
    commits = log.stdout.strip() or "(nothing new to push)"
    return f"Push '{branch}' to {to}. Commits:\n{commits}"


def git_push(root: str) -> str:
    _refuse_hostile_config(root)
    _origin_url(root)

    branch = _current_branch(root)
    if branch == "HEAD":
        raise ToolError(
            "Refusing to push: not on a branch (detached HEAD). "
            "Use git_checkout_branch to create one first."
        )
    if branch in _PROTECTED_BRANCHES:
        raise ToolError(
            f"Refusing to push '{branch}' directly: MinniCode never pushes to main/master. "
            "Use git_checkout_branch to create a feature branch, then push that instead."
        )

    result = _run_git(root, ["push", "--no-verify", "origin", f"HEAD:{branch}"])
    if result.returncode != 0:
        return toolresult.Failure(
            f"git push failed (exit {result.returncode}): {result.stderr.strip()}"
        )
    output = (result.stdout.strip() + "\n" + result.stderr.strip()).strip()
    return output or f"Pushed '{branch}' to origin."


# What the model's git tools run (core/tool_records.py names them): each in the one repository
# below the root when the root is in none.
status_below = below(lambda root, **kw: git_status(root))
diff_below = below(git_diff)
commit_below = below(git_commit)
checkout_branch_below = below(git_checkout_branch)
push_below = below(lambda root, **kw: git_push(root))
preview_commit_below = below(preview_git_commit)
preview_checkout_branch_below = below(preview_git_checkout_branch)
preview_push_below = below(lambda root, **kw: preview_git_push(root))
