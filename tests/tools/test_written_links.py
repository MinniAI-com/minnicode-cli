"""A write through a link in the project to a program outside it (tools/written_links.py). `cp x
.venv/bin/python*` wrote over the Python the virtualenv was made with, for every project that uses
it, and showed only a path in the project."""

import os
import shutil
import subprocess

import pytest

from minni_code.tools import shell

pytestmark = pytest.mark.skipif(os.name == "nt", reason="a virtualenv has no links there")

WRITES = [
    "cp a.txt .venv/bin/python*",
    "cp a.txt .venv/bin/python",
    "cp a.txt .venv/bin/python?.13",
    "cp a.txt .v*/bin/python",
    "cp build/python3 .venv/bin/",
    "cp build/python3 .venv/bin",
    "cp build/* .venv/bin/",
    "cat a.txt > .venv/bin/python",
    "cat a.txt >> .venv/bin/python?.13",
    "cat a.txt | tee .venv/bin/python",
    "tee .venv/bin/python* < a.txt",
    "sort a.txt -o .venv/bin/python",
    "cd .venv/bin && cp ../../a.txt python",
    "sh -c 'cp a.txt .venv/bin/python*'",
    "for f in .venv/bin/python*; do cp a.txt $f; done",
    # the option with its value on it, and what an address is saved as
    "sort -o.venv/bin/python a.txt",
    "sort -uo .venv/bin/python a.txt",
    "curl -sLo .venv/bin/python https://x.y",
    "curl --output .venv/bin/python https://x.y",
    "curl -so.venv/bin/python https://x.y",
    "cd .venv/bin && curl -sLO https://x.y/python",
    "curl --output-dir .venv/bin -O https://x.y/python",
    "wget -O.venv/bin/python https://x.y",
    "wget --output-document=.venv/bin/python https://x.y",
    "openssl rand -out .venv/bin/python 10",
    # what a folder holds
    "cp -R dist/. .venv/bin/",
    "cp -r dist/ .venv/bin",
    "cp -R build/bin .venv/",
    "cp -R build/. .venv",
    "cp -t .venv/bin build/python3",
    "cp --target-directory=.venv/bin build/python3",
    "scp host:build/python3 .venv/bin/",
    # a folder that is a link
    "cp a.txt programs/python3.13",
    "cp a.txt venvbin/python",
]
CHANGES = [
    "chmod 000 .venv/bin/python",
    "chmod 700 .venv/bin/python*",
    "chown me .venv/bin/python",
    "strip .venv/bin/python",
    "codesign -f -s - .venv/bin/python",
    "install_name_tool -add_rpath x .venv/bin/python",
]
# bash fills a wildcard in there when it fits one file, sh does not: refused in both.
REDIRECTS = [
    f"{program} > .venv/bin/{name}"
    for program in ("echo x", "ls", "pwd", "true", "cat a.txt")
    for name in ("python", "python3.1?", "python*")
]
FREE = [
    "cp a.txt out.txt",
    "cp a.txt build/",
    "cp a.txt data.csv",
    "cp a.txt data*",
    "echo x >> data.csv",
    "cp a.txt shared/",
    "cp .venv/bin/python build/",
    "mv a.txt .venv/bin/python",
    "rm .venv/bin/python*",
    ".venv/bin/python -m pytest > log.txt",
    "ls .venv/bin/python* > log.txt",
    "for f in .venv/bin/python*; do echo $f >> log.txt; done",
    "chmod +x .venv/bin/*",
    "chmod -R u+w .venv",
    "chown -hR me .venv/bin/python",
    "cp -R closed/. .venv/bin/",
    "chmod 755 build/python3",
    "codesign -dv .venv/bin/python",
    "sort -o a.txt a.txt",
    "cat a.txt | sort | tee",
    "curl",
    "sort -o",
    "cp",
    "cp -R dist/. build/",
    "cp -R dist .venv/",
    "cp -R build/bin out",
    "cp a.txt .venv/bin/new",
    "cp a.txt programs/new.txt",
    # these put a file in the link's place
    "rsync -a --inplace dist/ .venv/bin/",
    "ditto a.txt .venv/bin/python",
    "sed -i.bak s/a/b/ .venv/bin/python",
]


@pytest.fixture
def project(tmp_path):
    """As uv makes it: the Python is in the person's own folder, which no rule closes."""
    program = tmp_path / "home" / "uv" / "python3.13"
    root = tmp_path / "project"
    for folder in (program.parent, root / ".venv" / "bin", root / "build", tmp_path / "shared"):
        folder.mkdir(parents=True)
    program.write_text("#!/bin/sh\necho the program\n", encoding="utf-8")
    program.chmod(0o755)
    (tmp_path / "data.csv").write_text("old\n", encoding="utf-8")
    for name in ("a.txt", "build/python3", "build/bin/python", "dist/python"):
        (root / name).parent.mkdir(exist_ok=True)
        (root / name).write_text("new\n", encoding="utf-8")
    for link, to in {
        ".venv/bin/python3.13": program,
        ".venv/bin/python3": "python3.13",
        ".venv/bin/python": "python3",
        "data.csv": tmp_path / "data.csv",
        "shared": tmp_path / "shared",
        "programs": program.parent,
        "venvbin": ".venv/bin",
    }.items():
        (root / link).symlink_to(to)
    (root / "closed").mkdir()
    (root / "closed").chmod(0)
    yield str(root), program
    (root / "closed").chmod(0o700)


def test_a_write_through_a_link_to_a_program_is_refused(project):
    root, program = project
    ran = [c for c in WRITES + CHANGES + REDIRECTS if not shell.command_escape_reason(root, c)]
    assert ran == []
    for command, does in (
        (WRITES[0], "write over it. To"),
        (CHANGES[0], "change it. Leave it out"),
    ):
        why = shell.command_escape_reason(root, command)
        assert str(program) in why and does in why
    why = shell.command_escape_reason(root, "cp a.txt programs/python3.13")
    assert "'programs/python3.13' leads through a link to" in why and why.endswith("Leave it out")


def test_ordinary_writes_beside_links_run(project):
    root, _ = project
    assert [(c, w) for c in FREE if (w := shell.command_escape_reason(root, c))] == []


def test_a_link_outside_the_project_is_as_free_as_any_file_there(project, tmp_path):
    root, program = project
    (tmp_path / "python").symlink_to(program)
    assert not shell.command_escape_reason(root, f"cp a.txt {tmp_path}/python")


def test_a_wildcard_that_a_redirect_writes_to_is_judged_by_its_files(tmp_path):
    """`ls` and `echo` only list, so their wildcards were not looked at, the redirect's too."""
    (tmp_path / "links").mkdir()
    (tmp_path / "links" / "hosts").symlink_to("/etc/hosts")
    for command in ("echo x > links/ho*", "ls > links/ho*", "true &> links/ho*"):
        assert "system or program folder" in (
            shell.command_escape_reason(str(tmp_path), command) or ""
        ), command
    assert not shell.command_escape_reason(str(tmp_path), "ls links/ho* > list.txt")


@pytest.mark.skipif(not shutil.which("bash"), reason="runs the commands in bash")
def test_the_free_ones_leave_the_program_as_it_is(project):
    root, program = project
    before = (program.read_bytes(), program.stat().st_mode)
    for command in FREE:
        subprocess.run(["bash", "-c", command], cwd=root, capture_output=True)
        assert (program.read_bytes(), program.stat().st_mode) == before, command
