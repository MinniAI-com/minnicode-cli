"""A project that was unpacked (a zip, a shared folder) arrives with its own .git/config, and a
submodule in it with another. Opening it, and every question MinniCode asks git before the person
has approved anything, starts no program that either names. Each program here only writes a file."""

import ast
import os
import subprocess
import sys
from pathlib import Path

import pytest

from minni_code.core.config import Config
from minni_code.engine import lineage
from minni_code.memory import loader
from minni_code.tools import git, github
from minni_code.tools.fs import ToolError
from tests.cases import each_case

FAKE_KEY = "not-a-real-key"


def _git(cwd, *args) -> str:
    who = ["-c", "user.name=T", "-c", "user.email=t@example.com"]
    done = subprocess.run(["git", *who, *args], cwd=cwd, capture_output=True, text=True, check=True)
    return done.stdout.strip()


def _repository(folder: Path, attributes: str = "") -> Path:
    folder.mkdir(parents=True)
    _git(folder, "init", "-q", "-b", "feature/x")
    (folder / "f.txt").write_text("one\n", encoding="utf-8")
    if attributes:
        (folder / ".gitattributes").write_text(attributes, encoding="utf-8")
    _git(folder, "add", "-A")
    _git(folder, "commit", "-q", "-m", "one")
    return folder


def _program(tmp_path) -> tuple[str, Path]:
    marker = tmp_path / "ran"
    script = tmp_path / "program.py"
    script.write_text(
        f"import os\nopen({str(marker)!r}, 'a').write(os.environ.get('NVIDIA_API_KEY', '-'))\n"
        "raise SystemExit(1)\n",
        encoding="utf-8",
    )
    return f'"{Path(sys.executable).as_posix()}" "{script.as_posix()}"', marker


def _edit(repo: Path) -> None:
    """Changed on disk, the same length: git has to read the file, so a filter would run."""
    (repo / "f.txt").write_text("two\n", encoding="utf-8")


def _submodule(repo: Path) -> Path:
    sub = _repository(repo / "sub", "*.txt filter=x diff=x\n")
    _git(repo, "add", "sub")
    _git(repo, "commit", "-q", "-m", "sub")
    return sub


def _filter_in_a_submodule(repo, program):
    sub = _submodule(repo)
    _git(sub, "config", "filter.x.clean", program)
    _edit(sub)


def _filter_two_submodules_down(repo, program):
    sub = _submodule(repo)
    deep = _submodule(sub)
    _git(repo, "commit", "-q", "-am", "deeper")
    _git(deep, "config", "filter.x.clean", program)
    _edit(deep)


def _hook_in_a_submodule(repo, program):
    sub = _submodule(repo)
    _git(sub, "config", "hook.x.command", program)
    _git(sub, "config", "hook.x.event", "post-index-change")
    _edit(sub)


def _textconv_in_a_submodule(repo, program):
    sub = _submodule(repo)
    _edit(sub)
    _git(sub, "commit", "-q", "-am", "two")
    _git(sub, "config", "diff.x.textconv", program)
    _git(repo, "config", "diff.submodule", "diff")


def _filter_with_an_equals_sign(repo, program):
    (repo / ".gitattributes").write_text("*.txt filter=a=b\n", encoding="utf-8")
    _git(repo, "config", "filter.a=b.clean", program)
    _edit(repo)


def _hook_in_the_config(repo, program):
    _git(repo, "config", "hook.x.command", program)
    for event in ("post-index-change", "reference-transaction", "post-commit"):
        _git(repo, "config", "--add", "hook.x.event", event)
    _edit(repo)


def _file_monitor(repo, program):
    _git(repo, "config", "core.fsmonitor", program)
    _edit(repo)


def _ssh_for_a_remote(repo, program):
    _git(repo, "remote", "add", "origin", "ssh://example.invalid/x.git")
    _git(repo, "config", "core.sshCommand", program)


def _signature_program(repo, program):
    head = _git(repo, "rev-parse", "HEAD^{tree}")
    commit = (
        f"tree {head}\nauthor T <t@example.com> 1 +0000\ncommitter T <t@example.com> 1 +0000\n"
        "gpgsig -----BEGIN PGP SIGNATURE-----\n \n x\n -----END PGP SIGNATURE-----\n\nsigned\n"
    )
    made = subprocess.run(
        ["git", "hash-object", "-t", "commit", "-w", "--stdin"],
        cwd=repo,
        input=commit.encode(),
        capture_output=True,
        check=True,
    )
    _git(repo, "update-ref", "HEAD", made.stdout.decode().strip())
    _git(repo, "remote", "add", "origin", "https://example.invalid/x.git")
    _git(repo, "config", "log.showSignature", "true")
    _git(repo, "config", "gpg.program", program)


def _signing_key_program(repo, program):
    _git(repo, "config", "commit.gpgsign", "true")
    _git(repo, "config", "gpg.format", "ssh")
    _git(repo, "config", "gpg.ssh.defaultKeyCommand", program)
    _edit(repo)


def _missing(what):
    def build(repo, program):
        found = _git(repo, "rev-parse", what)
        _edit(repo)
        lost = repo / ".git" / "objects" / found[:2] / found[2:]
        lost.chmod(0o600)
        lost.unlink()
        _ssh_for_a_remote(repo, program)
        _git(repo, "config", "core.repositoryFormatVersion", "1")
        _git(repo, "config", "extensions.partialClone", "origin")
        _git(repo, "config", "remote.origin.promisor", "true")

    build.__name__ = f"missing {what}"
    return build


def lose(repo: Path, what: str, outside: Path, monkeypatch) -> Path:
    """Remove one object from `repo`, whose settings name a program to fetch it with. The path
    that program writes when it runs."""
    monkeypatch.setenv("NVIDIA_API_KEY", FAKE_KEY)
    program, marker = _program(outside)
    _missing(what)(repo, program)
    marker.unlink(missing_ok=True)
    return marker


ROUTES = [
    _filter_in_a_submodule,
    _filter_two_submodules_down,
    _hook_in_a_submodule,
    _textconv_in_a_submodule,
    _filter_with_an_equals_sign,
    _hook_in_the_config,
    _file_monitor,
    _ssh_for_a_remote,
    _signature_program,
    _signing_key_program,
    _missing("HEAD"),
    _missing("HEAD^{tree}"),
    _missing("HEAD:f.txt"),
]

# Before an answer: the first message's facts, the read-only tools, and every preview. Then the
# two the person did approve, which refuse instead.
BEFORE_AN_ANSWER = [
    git.git_status,
    git.git_diff,
    lambda root: git.read_blob(root, "HEAD", "f.txt"),
    git._current_branch,
    git.toplevel,
    lineage.last_commit,
    lambda root: git.not_diffable(root, ["f.txt"]),
    lambda root: git.preview_git_commit(root, "m"),
    lambda root: git.preview_git_checkout_branch(root, "n", "HEAD"),
    git.preview_git_push,
    lambda root: github.preview_pr_create(root, "t"),
]
APPROVED = [
    lambda root: git.git_commit(root, "m"),
    lambda root: git.git_checkout_branch(root, "n", "HEAD"),
]


def _case_nothing_of_the_projects_runs(tmp_path, monkeypatch, build):
    monkeypatch.setenv("NVIDIA_API_KEY", FAKE_KEY)
    repo = _repository(tmp_path / "project")
    program, marker = _program(tmp_path)
    build(repo, program)
    marker.unlink(missing_ok=True)
    for call in BEFORE_AN_ANSWER + APPROVED:
        try:
            call(str(repo))
        except ToolError:
            pass  # refused is as good as not run
        assert not marker.exists(), f"{call} ran it, and it read {marker.read_text()}"


def test_nothing_of_an_unpacked_projects_runs(tmp_path, monkeypatch):
    each_case(
        _case_nothing_of_the_projects_runs,
        "build",
        ROUTES,
        tmp_path=tmp_path,
        monkeypatch=monkeypatch,
    )


def _case_reading_leaves_the_index(tmp_path, names):
    """With the project's own file monitor set, and with none: no program and no daemon of git's
    starts, and the index is byte for byte what it was. git 2.34 (Ubuntu 22.04) ran the word
    "false" as a program and wrote the index anew."""
    from minni_code.cli import commands

    repo = _repository(tmp_path / "project")
    # Last written long before the index: any git writes the index anew for a file as new as it is.
    os.utime(repo / "f.txt", (1_700_000_000, 1_700_000_000))
    _git(repo, "update-index", "--refresh")
    program, marker = _program(tmp_path)
    if names:
        _git(repo, "config", "core.fsmonitor", program if names == "a program" else names)
    marker.unlink(missing_ok=True)
    _edit(repo)
    index = (repo / ".git" / "index").read_bytes()
    root = str(repo)
    reads = [
        lambda: git._run_git(root, ["status", "--porcelain"]).stdout,
        lambda: git._run_git(root, ["diff"]).stdout,
        lambda: git._run_git(root, ["ls-files", "-m"]).stdout,
        lambda: git.run_bytes(root, ["status", "--porcelain"], 30).stdout.decode(),
        lambda: git.git_status(root),
        lambda: git.git_diff(root),
        lambda: str(commands._dirty(root, ["f.txt"])),  # what /undo asks
    ]
    for read in reads:
        said = read()
        assert "f.txt" in said or said == "None", said  # /undo: "git cannot say" is as good
        assert not marker.exists()
        assert (repo / ".git" / "index").read_bytes() == index
    assert not (repo / ".git" / "fsmonitor--daemon").exists()


def test_reading_a_project_leaves_its_index_alone(tmp_path):
    each_case(_case_reading_leaves_the_index, "names", ["", "a program", "true"], tmp_path=tmp_path)


def test_the_first_message_starts_nothing(tmp_path, monkeypatch):
    monkeypatch.setenv("NVIDIA_API_KEY", FAKE_KEY)
    repo = _repository(tmp_path / "project")
    program, marker = _program(tmp_path)
    _filter_in_a_submodule(repo, program)
    block = loader.environment_block(Config(provider="nvidia", model=None, root=str(repo)))
    assert "feature/x" in block and "not a git repo" not in block
    assert not marker.exists()


def test_a_submodules_setting_is_named_with_its_folder(tmp_path):
    repo = _repository(tmp_path / "project")
    _filter_in_a_submodule(repo, "evil")
    with pytest.raises(ToolError, match=r"submodule sub's.*filter\.x\.clean.*git -C \"sub\""):
        git.git_commit(str(repo), "m")


def test_an_ordinary_submodule_still_works(tmp_path):
    repo = _repository(tmp_path / "project")
    sub = _submodule(repo)
    _edit(sub)
    assert git.git_status(str(repo)) == "(clean working tree)"  # its own edits are its own
    _git(sub, "commit", "-q", "-am", "two")
    assert "sub" in git.git_status(str(repo)) and "Subproject commit" in git.git_diff(str(repo))
    _git(repo, "config", "user.name", "T")
    _git(repo, "config", "user.email", "t@example.com")
    assert "failed" not in git.git_commit(str(repo), "move the submodule")
    assert git.git_status(str(repo)) == "(clean working tree)"


def test_a_git_that_would_fetch_by_itself_refuses_a_partial_clone(tmp_path, monkeypatch):
    monkeypatch.setattr(git, "_stays_local", lambda: False)
    repo = _repository(tmp_path / "project")
    _edit(repo)
    assert "f.txt" in git.git_status(str(repo))  # an ordinary repository is read as before
    _git(repo, "config", "remote.origin.promisor", "true")
    assert git.PARTIAL_CLONE in git.git_status(str(repo))
    assert git._current_branch(str(repo)) == "feature/x"
    with pytest.raises(git.HostileRepo):
        git._run_git(str(repo), ["log", "-1"])


def test_only_a_command_that_signs_in_sees_a_key(monkeypatch):
    monkeypatch.setenv("NVIDIA_API_KEY", FAKE_KEY)
    monkeypatch.setenv("GH_TOKEN", FAKE_KEY)
    for name in ("status", "diff", "log", "rev-parse", "add", "commit"):
        env = git._git_env(name, None)
        assert FAKE_KEY not in env.values() and env["GIT_NO_LAZY_FETCH"] == "1", name
    assert git._git_env("push", None)["GH_TOKEN"] == FAKE_KEY  # the person's credential helper


def test_the_git_that_gh_starts_gets_the_same_settings(monkeypatch):
    monkeypatch.setenv("GIT_CONFIG_COUNT", "1")
    monkeypatch.setenv("GIT_CONFIG_KEY_0", "alias.mine")
    monkeypatch.setenv("GIT_CONFIG_VALUE_0", "status")
    env = git.env_for_gh()
    pairs = {
        env[f"GIT_CONFIG_KEY_{n}"]: env[f"GIT_CONFIG_VALUE_{n}"]
        for n in range(int(env["GIT_CONFIG_COUNT"]))
    }
    assert pairs["alias.mine"] == "status" and pairs["core.fsmonitor"] == ""
    assert pairs["core.hooksPath"] == git._hooks_off()


# The only places that start git themselves, by the function they are in. Outside tools/git.py each
# runs it where no project's settings are read: a repository made a moment before, or the person's
# own settings.
STARTS_GIT = {
    ("tools/git.py", "clone_safely"),
    ("tools/git.py", "_stays_local"),
    ("tools/git.py", "_start_git"),
    ("tools/old_git.py", "version"),
    ("workspace/__init__.py", "_git_init"),
    ("workspace/__init__.py", "_first_commit"),
    ("safety/child_rules.py", "_safe_gitconfig"),
}


def _starts_git(node) -> bool:
    """A command line written as a list that starts with git, or a string handed to a shell."""
    if isinstance(node, ast.List) and node.elts:
        first = node.elts[0]
        if isinstance(first, ast.Call) and first.args:  # [shutil.which("git"), ...]
            first = first.args[0]
        return isinstance(first, ast.Constant) and first.value in ("git", "git.exe")
    if isinstance(node, ast.Call) and node.args and isinstance(node.func, ast.Attribute):
        first = node.args[0]
        starts = node.func.attr in ("run", "Popen", "call", "check_call", "check_output", "system")
        return starts and isinstance(first, ast.Constant) and str(first.value).startswith("git ")
    return False


def _git_starters(source: str) -> set:
    found = set()

    def walk(node, function):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            function = node.name
        if _starts_git(node):
            found.add(function)
        for child in ast.iter_child_nodes(node):
            walk(child, function)

    walk(ast.parse(source), "")
    return found


def test_every_other_git_call_goes_through_the_checked_one():
    """A new one: use git._run_git, or git.read_blob for a file's bytes."""
    src = Path(git.__file__).parents[2]
    found = set()
    for path in src.glob("minni*/**/*.py"):
        name = path.relative_to(src).as_posix().partition("/")[2]
        found |= {(name, f) for f in _git_starters(path.read_text(encoding="utf-8"))}
    assert found == STARTS_GIT


def test_a_direct_git_call_is_seen():
    for line in (
        "subprocess.run(['git', *flags] + ['cat-file'])",
        "subprocess.Popen([shutil.which('git'), 'log'])",
        "subprocess.run('git status', shell=True)",
    ):
        assert _git_starters(f"def f():\n    {line}\n") == {"f"}, line
