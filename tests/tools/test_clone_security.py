"""git.clone_safely: someone else's repository arrives with nothing in it able to run: no git
hooks, submodules or symlinks in a clone made by workspace.import_url."""

import os
import subprocess
from pathlib import Path

import pytest

from minni_code import workspace
from minni_code.tools import git
from minni_code.tools.fs import ToolError
from tests.cases import each_case


def _git(cwd, *args) -> str:
    done = subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True)
    return done.stdout.strip()


def _url(path: Path) -> str:
    return "file:///" + str(path).replace("\\", "/").lstrip("/")


def _source(tmp_path: Path) -> Path:
    """A repo holding a.txt, a symlink to the person's ssh key and a submodule, each written
    straight into the index so no symlink privilege is needed on Windows."""
    src = tmp_path / "source"
    src.mkdir()
    (src / "a.txt").write_text("a\n", encoding="utf-8")
    _git(src, "init", "-q")
    _git(src, "add", "a.txt")
    target = subprocess.run(
        ["git", "hash-object", "-w", "--stdin"],
        cwd=src,
        input="../../.ssh/id_rsa",
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    _git(src, "update-index", "--add", "--cacheinfo", f"120000,{target},link")
    sub = tmp_path / "sub"
    sub.mkdir()
    (sub / "s.txt").write_text("s\n", encoding="utf-8")
    _git(sub, "init", "-q")
    _git(sub, "add", "s.txt")
    _git(sub, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "s")
    (src / ".gitmodules").write_text(
        f'[submodule "sub"]\n\tpath = sub\n\turl = {_url(sub)}\n', encoding="utf-8"
    )
    _git(src, "add", ".gitmodules")
    _git(
        src, "update-index", "--add", "--cacheinfo", f"160000,{_git(sub, 'rev-parse', 'HEAD')},sub"
    )
    _git(src, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "first")
    return src


@pytest.fixture
def global_hook(tmp_path, monkeypatch):
    """The person's own global config: a hooks folder with a post-checkout hook, and
    submodule.recurse on. Returns the file the hook writes when it runs."""
    hooks = tmp_path / "global-hooks"
    hooks.mkdir()
    marker = tmp_path / "hook-ran"
    hook = hooks / "post-checkout"
    hook.write_text(f"#!/bin/sh\necho x > '{marker.as_posix()}'\n", encoding="utf-8", newline="\n")
    hook.chmod(0o755)
    config = tmp_path / "global.gitconfig"
    config.write_text(
        f"[core]\n\thooksPath = {hooks.as_posix()}\n[submodule]\n\trecurse = true\n"
        '[protocol "file"]\n\tallow = always\n',
        encoding="utf-8",
    )
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(config))
    return marker


def test_no_hook_runs_while_cloning(tmp_path, global_hook):
    src = _source(tmp_path)
    subprocess.run(["git", "clone", "-q", _url(src), str(tmp_path / "plain")], check=True)
    assert global_hook.exists(), "the control: a plain clone runs the hook"
    global_hook.unlink()
    git.clone_safely(_url(src), str(tmp_path / "safe"), local_ok=True)
    assert (tmp_path / "safe" / "a.txt").is_file()
    assert not global_hook.exists()


def test_a_symlink_arrives_as_a_plain_file_and_stays_one(tmp_path, global_hook):
    src = _source(tmp_path)
    dest = tmp_path / "safe"
    git.clone_safely(_url(src), str(dest), local_ok=True)
    link = dest / "link"
    assert not link.is_symlink() and link.is_file()
    assert link.read_text(encoding="utf-8") == "../../.ssh/id_rsa"
    assert _git(dest, "config", "--local", "--get-all", "core.symlinks") == "false"
    _git(dest, "config", "core.symlinks", "true")  # the person's way back, as SUPPORT.md says


def test_no_submodule_is_pulled_in(tmp_path, global_hook):
    src = _source(tmp_path)
    dest = tmp_path / "safe"
    git.clone_safely(_url(src), str(dest), local_ok=True)
    assert not (dest / "sub" / "s.txt").exists()
    assert _git(dest, "config", "--local", "submodule.recurse") == "false"


def _case_test_other_forms_are_refused_and_leave_nothing(tmp_path, url):
    dest = tmp_path / "x"
    with pytest.raises(ToolError, match="not a git address"):
        git.clone_safely(url, str(dest))
    assert not dest.exists()


def test_other_forms_are_refused_and_leave_nothing(tmp_path):
    each_case(
        _case_test_other_forms_are_refused_and_leave_nothing,
        "url",
        ["ext::sh -c id", "--upload-pack=x", "http://x/y", "/a/b", "file:///a/b", "git@host"],
        tmp_path=tmp_path,
    )


def test_a_failed_clone_leaves_no_folder(tmp_path):
    dest = tmp_path / "x"
    with pytest.raises(ToolError, match="clone failed"):
        git.clone_safely(_url(tmp_path / "missing"), str(dest), local_ok=True)
    assert not dest.exists()


def test_an_existing_folder_is_never_cloned_into(tmp_path):
    (tmp_path / "x").mkdir()
    with pytest.raises(ToolError, match="already exists"):
        git.clone_safely("https://example.com/x.git", str(tmp_path / "x"))


def test_the_workspace_import_goes_through_it(tmp_path, monkeypatch, global_hook):
    ws = tmp_path / "ws"
    ws.mkdir()
    monkeypatch.setattr(workspace, "_lay_memory", lambda root: "laid")
    monkeypatch.setattr(workspace, "_register", lambda *a: None)
    src = _source(tmp_path)
    root, _note = workspace.import_url(_url(src), name="App", ws=ws)
    assert (root / "a.txt").is_file() and not (root / "link").is_symlink()
    assert not global_hook.exists()
    assert os.path.isdir(root / ".git")
