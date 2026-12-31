"""tools/windows_names.py: which words of a command are no second name for a file on Windows, on
every system: the module sees os.name "nt" and this system's real folder."""

import os
from types import SimpleNamespace

import pytest

from minni_code.tools import windows_names
from minni_code.tools.windows_names import (
    ADDRESS,
    CLONED,
    IMAGE,
    MOUNTED,
    MOUNTED_IMAGE,
    PACKAGES,
    PUSHED,
    TESTS,
    VERSIONS,
)

TAKES = [  # the program, what it is given, the form it takes
    ("git", "show main:src/a.py", VERSIONS),
    ("git", "--no-pager log origin/main..", VERSIONS),
    ("git", "-C ../other diff a:b/c d:b/c", VERSIONS),
    ("git", "show main:src/a.py > old.py", VERSIONS),
    ("go", "test ./... -run TestA", PACKAGES),
    ("golangci-lint", "run ./...", PACKAGES),
    ("staticcheck", "./...", PACKAGES),
    ("curl", "-sf localhost:8000/health", ADDRESS),
    ("pytest", "tests/test_x.py::A::b", TESTS),
    ("python", "-m pytest tests/test_x.py::A::b", TESTS),
    ("uv", "run pytest tests/test_x.py::A::b", TESTS),
    ("go", "fmt ./...", PACKAGES),
    ("git", "clone --depth 1 git@github.com:o/r.git", CLONED),
    ("git", "push -u origin HEAD:feature/x", PUSHED),
    ("docker", "run --rm -v ./data:/data app", MOUNTED),
    ("docker", "compose run -v ./src:/app web", MOUNTED),
    ("docker", "run --rm -v ./data:/data org/app:1.0 npm test", MOUNTED_IMAGE),
    ("podman", "run --name web -p 80:80 localhost:5000/org/app:1.0", MOUNTED_IMAGE),
    ("docker", "build -t org/app:1.0 -f docker/Dockerfile .", IMAGE),
    ("docker", "build --tag=ghcr.io/org/app:latest .", IMAGE),
    # What writes to such a word, or may run another program, takes none.
    ("git", "worktree add src/new..", ""),
    ("git", "archive -o a/b:c HEAD", ""),
    ("git", "show --output=a/b:c HEAD", ""),
    ("git", "diff --no-index a/b:c d", ""),
    ("git", "-c alias.x=!rm show main:src/a.py", ""),
    ("git", "show %X% main:src/a.py", ""),
    ("git", "show main:src/a.py > a/b:c", ""),
    ("git", "log origin/main.. >src/new..", ""),
    ("git", "push --force origin HEAD:feature/x", ""),
    ("git", "push --receive-pack=x origin HEAD:feature/x", ""),
    ("git", "clone -c core.sshCommand=x git@github.com:o/r.git", ""),
    ("git", "clone -u x git@github.com:o/r.git", ""),
    ("git", "remote add origin git@github.com:o/r.git", ""),
    ("go", "generate ./...", ""),
    ("go", "build -o ./... ./...", ""),
    ("go", 'test -exec "rd /s" ./...', ""),
    ("golangci-lint", "run --fix ./...", ""),
    ("gotestsum", "tool slowest ./...", ""),
    ("curl", "-o a/b:c localhost:8000/f", ""),
    ("curl", "-X DELETE localhost:8000/f", ""),
    ("python", "x.py pytest src/a.py::A::b", ""),
    ("pytest", "--basetemp=src tests/test_x.py::A::b", ""),
    ("rd", "/s /q ./...", ""),
    ("docker", "cp web:/x a/b:c", ""),
    ("docker", "run -v ./src:/x app > a/b:c", ""),
    ("docker", "run --env-file a/b:c org/app:1.0", MOUNTED),
    ("docker", "run --env-file=a/b:c org/app:1.0", MOUNTED),
    ("docker", "run -v a/b:c org/app:1.0", MOUNTED),
    ("docker", "run --mount type=bind,src=a/b:c,dst=/x org/app:1.0", MOUNTED),
    ("docker", "build -f a/b:c -t org/app:1.0 .", ""),
    ("docker", "build --secret id=x,src=a/b:c -t org/app:1.0 .", ""),
    ("docker", "build -t org/app:1.0 . > a/b:c", ""),
    ("docker", "push org/app:1.0", ""),
    ("", "", ""),
]
FREE = [
    ("feature/x:README.md", VERSIONS),
    ("HEAD:src/a.py", VERSIONS),
    ("HEAD~1:src/a.py", VERSIONS),
    ("origin/main..", VERSIONS),
    ("feature/x~2...", VERSIONS),
    ("localhost:8000/health", ADDRESS),
    ("127.0.0.1:8000/a?b", ADDRESS),
    ("tests/test_x.py::TestA::test_b", TESTS),
    ("git@github.com:org/repo.git", CLONED),
    ("HEAD:feature/x", PUSHED),
    ("./src:/app", MOUNTED),
    ("C:/x/src:/app:ro", MOUNTED),
    ("C:/x/src:/app", MOUNTED),
    ("./src:/app:ro,z", MOUNTED),
    ("org/app:1.0", MOUNTED_IMAGE),
    ("./src:/app", MOUNTED_IMAGE),
    ("localhost:5000/org/app:1.0", IMAGE),
    ("tests/test_x.py::test_b", ""),
    ("feature/x~2", ""),
]
# Another name for a file or a folder, or for something that must stay closed.
HIDES = [
    ("src/a.py:hidden", VERSIONS),
    ("src/a.py::$DATA", VERSIONS),
    ("src/a.py::$DATA", TESTS),
    ("src/a.py::$DATA", ""),
    ("src/a.py::", TESTS),
    ("src/a.py::%KIND%", TESTS),
    ("src:$I30:$INDEX_ALLOCATION/a.py", VERSIONS),
    ("certs/server.pem::$DATA", ""),
    ("certs/server.pem:x/y", VERSIONS),
    (".git:x/y", VERSIONS),
    ("x/.minni_code:x/y", VERSIONS),
    ("D:src/a.py", VERSIONS),
    ("HEAD:src/ENV~1", VERSIONS),
    ("HEAD:src/a.py.", VERSIONS),
    ("src/a.py..", VERSIONS),
    ("certs/server.pem..", VERSIONS),
    ("src/new.", VERSIONS),
    ("src/...", VERSIONS),
    ("src:80/x", ADDRESS),
    ("a/b:c", CLONED),
    ("src/a.py:hidden", PUSHED),
    ("certs/server.pem:x/y", PUSHED),
    ("src/a.py:hidden", MOUNTED),
    ("src/a.py:hidden:/x", MOUNTED),
    ("D:/x/a.py:hidden", MOUNTED),
    ("./src:/app:hidden", MOUNTED),
    ("src/ENV~1:/x", MOUNTED),
    ("src/.env.:/x", MOUNTED),
    ("src/a.py:hidden", IMAGE),
    ("src/a.py:hidden", MOUNTED_IMAGE),
    ("D:/x/a.py:hidden", MOUNTED_IMAGE),
    ("org/app:1.0", MOUNTED),
    ("./src:/app", ""),
    ("feature/x:README.md", ""),
    ("localhost:8000/health", ""),
    ("origin/main..", ""),
    ("tests/test_x.py::TestA::test_b", ""),
    ("./...", ""),
]


@pytest.fixture
def project(tmp_path, monkeypatch):
    (tmp_path / "src").mkdir()
    for name in ("a.py", "ENV~1"):
        (tmp_path / "src" / name).write_text("x\n", encoding="utf-8")
    monkeypatch.setattr(windows_names, "os", SimpleNamespace(name="nt", path=os.path, sep=os.sep))
    return str(tmp_path)


def test_only_what_reads_takes_a_form():
    wrong = [row for row in TAKES if windows_names.reads(*row[:2]) != row[2]]
    assert wrong == []


def test_a_word_that_hides_no_file_passes(project):
    assert [row for row in FREE if windows_names.form_reason(project, *row)] == []


def test_a_second_name_for_a_file_is_refused(project):
    assert [row for row in HIDES if not windows_names.form_reason(project, *row)] == []


def test_all_packages_below_is_the_folder_itself():
    folder = windows_names.folder_of_packages
    wanted = {"./...": ".", "...": ".", "cmd/...": "cmd", "a.py": "a.py", "/...": os.sep}
    assert {token: folder(token, PACKAGES) for token in wanted} == wanted
    assert folder("./...", "") == "./..."
