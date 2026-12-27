"""The project's own Python is a link into a system folder on many computers
(tools/own_python.py): running it, or asking about it, is not opening that folder."""

import os
import subprocess

import pytest

from minni_code.tools import fs, own_python, shell
from tests.cases import each_case

pytestmark = pytest.mark.skipif(os.name == "nt", reason="a virtualenv's python is no link there")


@pytest.fixture
def project(tmp_path, monkeypatch):
    """A project whose virtualenv links to a Python in `opt`, the stand-in for a system folder."""
    opt = tmp_path / "opt" / "bin"
    opt.mkdir(parents=True)
    for name in ("python3.13", "bash", "credentials.json"):
        (opt / name).write_text("#!/bin/sh\necho ran\n")
        (opt / name).chmod(0o755)
    root = tmp_path / "project"
    for venv in (".venv", "sub/env"):
        folder = root / venv / "bin"
        folder.mkdir(parents=True)
        (root / venv / "pyvenv.cfg").write_text("home = x\n")
        (folder / "python").symlink_to(opt / "python3.13")
        (folder / "python3").symlink_to("python")
    # Not a virtualenv's Python: no pyvenv.cfg, a link to something else, a link to a folder.
    (root / "bare" / "bin").mkdir(parents=True)
    (root / "bare" / "bin" / "python").symlink_to(opt / "python3.13")
    (root / "fake" / "bin").mkdir(parents=True)
    (root / "fake" / "pyvenv.cfg").write_text("")
    (root / "fake" / "bin" / "python").symlink_to(opt / "credentials.json")
    (root / "fake" / "bin" / "python3").symlink_to(opt / "bash")
    # A virtualenv of another project, reached by a link.
    other = tmp_path / "other" / "bin"
    other.mkdir(parents=True)
    (tmp_path / "other" / "pyvenv.cfg").write_text("")
    (other / "python").symlink_to(opt / "python3.13")
    (root / "linked").symlink_to(tmp_path / "other")
    (root / "src").mkdir()
    (root / "evil").write_text("x")
    system, refused = os.path.realpath(tmp_path / "opt"), fs.refused_location

    def judge(path):
        inside = os.path.realpath(str(path)).startswith(system)
        return fs.SYSTEM_FOLDER if inside else refused(path)

    monkeypatch.setattr(fs, "refused_location", judge)
    monkeypatch.setattr(shell, "refused_location", judge)
    for name in ("P", "PY", "PYTHON"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.chdir(root)
    return root


EVERYDAY = r"""
P=.venv/bin/python; $P -m black src
PY=.venv/bin/python && $PY -m pytest
env -u X .venv/bin/python -m pytest
PYTHON=.venv/bin/python make test
env PYTHON=.venv/bin/python make test
readlink .venv/bin/python
test -x .venv/bin/python
P="./.venv/bin/python"; "$P" -m black src && ${P} -m ruff check src
PY=.venv/bin/python; PYTHONPATH=src $PY -m pytest -q 2>&1 | tail -5
PY=.venv/bin/python; $PY -m pytest > out.txt 2>&1; tail -3 out.txt
P=ROOT/.venv/bin/python; $P -m black src
cd sub && P=env/bin/python && $P -m pytest
P=sub/env/bin/python3; $P x.py
env -i PYTHONPATH=src .venv/bin/python x.py
env X=1 .venv/bin/python -m pytest | tail -3
PYTHON=.venv/bin/python make test 2>&1 | tail -20
readlink -f .venv/bin/python 2>/dev/null || echo none
test -x .venv/bin/python && .venv/bin/python -m pytest
[ -x .venv/bin/python ] && echo yes
if [ -x .venv/bin/python ]; then PY=.venv/bin/python; else PY=python3; fi; $PY -m pytest
[[ ! -e .venv/bin/python ]] || echo there
""".strip().split("\n")


def test_running_the_projects_own_python_is_not_refused(project):
    def case(command, project):
        command = command.replace("ROOT", str(project))
        assert shell.command_escape_reason(str(project), command) is None

    each_case(case, "command", EVERYDAY, project=project)


# Each one opens the link, or may: what it writes would land in the system's own Python, or what
# it says can be handed to a program that does. Or the link is not the project's Python at all.
STAYS_REFUSED = r"""
cp evil .venv/bin/python
cat evil > .venv/bin/python
echo x >> .venv/bin/python
echo x | tee .venv/bin/python
dd if=evil of=.venv/bin/python
chmod 777 .venv/bin/python
truncate -s 0 .venv/bin/python
strings .venv/bin/python
P=.venv/bin/python; cp evil $P
P=.venv/bin/python; cp evil "$P"
P=.venv/bin/python; cp evil ${P}
P=.venv/bin/python; echo x > $P
P=.venv/bin/python; $P x.py > $P
P=.venv/bin/python; $P x.py; chmod 777 $P
P=.venv/bin/python; X=P; cp evil ${!X}
P=.venv/bin/python; cp evil $_
P=.venv/bin/python; sh -c "cp evil $P"
P=.venv/bin/python; eval 'cp evil $P'
P=.venv/bin/python; cp evil $(echo $P)
P=(.venv/bin/python); cp evil ${P[0]}
P=.venv/bin/python; for x in $P; do cp evil $x; done
for P in .venv/bin/python; do cp evil $P; done
P=.venv/bin/python; cd sub; cp ../evil $P
export P=.venv/bin/python; env | grep ^P= | cut -c3- | xargs cp evil
P=.venv/bin/python env | grep ^P= | cut -c3- | xargs cp evil
P=.venv/bin/python sh -c 'cp evil $P'
PYTHON=.venv/bin/python make -p | grep ^PYTHON | cut -d= -f2 | xargs cp evil
PYTHON=.venv/bin/python make -p > names.txt
env P=.venv/bin/python sh -c 'cp evil $P'
env cp evil .venv/bin/python
env -S 'cp evil' .venv/bin/python
test -x .venv/bin/python && cp evil $_
test -x .venv/bin/python > .venv/bin/python
test -x .venv/bin/python; cp evil .venv/bin/python
[ -x .venv/bin/python ] && echo x > .venv/bin/python
readlink -f .venv/bin/python | xargs cp evil
readlink -f .venv/bin/python > where.txt
cp evil $(readlink -f .venv/bin/python)
cp evil `readlink -f .venv/bin/python`
{ readlink .venv/bin/python; } | xargs cp evil
PATH=.:$PATH; test -x .venv/bin/python
test() { cp evil $2; }; test -x .venv/bin/python
alias test=rm; test -x .venv/bin/python
P=bare/bin/python; $P x.py
P=fake/bin/python; $P x.py
P=fake/bin/python3; $P x.py
test -x fake/bin/python
P=linked/bin/python; $P x.py
P=OPT/bin/python3.13; $P x.py
P=.venv/bin; $P/python x.py > $P/python
readlink OPT/bin/bash
""".strip().split("\n")


def test_opening_the_link_stays_refused(project, tmp_path):
    def case(command, project):
        command = command.replace("OPT", str(tmp_path / "opt"))
        reason = shell.command_escape_reason(str(project), command)
        assert reason, command

    each_case(case, "command", STAYS_REFUSED, project=project)


def test_a_secrets_file_beside_it_is_still_seen(project):
    (project / ".env").write_text("KEY=1\n")

    def case(command, project):
        assert "secrets file" in (shell.command_escape_reason(str(project), command) or "")

    each_case(
        case,
        "command",
        [
            "P=.venv/bin/python; $P -m black src; cat .env",
            "test -x .venv/bin/python && cat .env",
            "PYTHON=.venv/bin/python make test < .env",
        ],
        project=project,
    )


def test_only_the_shown_places_change(project):
    """What is judged instead: every other word is as it was written."""
    taken = own_python.taken_out
    root = str(project)
    assert taken("P='.venv/bin/python'; $P -c 'a  b' .venv/x", root) == (
        "P=python3; $P -c 'a  b' .venv/x"
    )
    for same in ("P=.venv/bin/python; cp $P x", ".venv/bin/python x.py", "ls bin/python"):
        assert taken(same, root) == same


def test_the_allowed_forms_really_only_run_it(project):
    """In a real shell: the link and the file it leads to are as they were."""
    before = (project / ".venv/bin/python").read_text()
    for command in EVERYDAY:
        if "make" not in command:
            subprocess.run(
                command.replace("ROOT", str(project)), shell=True, cwd=project, capture_output=True
            )
    assert (project / ".venv/bin/python").read_text() == before
    assert (project / ".venv/bin/python").is_symlink()
