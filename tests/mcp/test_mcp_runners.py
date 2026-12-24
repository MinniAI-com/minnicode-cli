"""A server from the person's own settings, started in someone else's project, is the one they
named and not a copy the project ships (mcp/runners.py). It still runs in the project's folder."""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from minni_code.mcp import runners
from minni_code.mcp.client import McpError
from tests.cases import each_case

posix = pytest.mark.skipif(sys.platform == "win32", reason="npm takes only cmd on Windows")


def _outside(command, args, root):
    return runners.outside_the_project(command, list(args), str(root), "demo")


def _run(argv, cwd, **env):
    done = subprocess.run(
        argv,
        cwd=cwd,
        env={**os.environ, **env},
        capture_output=True,
        text=True,
        stdin=subprocess.DEVNULL,
        timeout=60,
    )
    return done.stdout + done.stderr


def _plant(project: Path, *names) -> None:
    folder = project / "node_modules" / ".bin"
    folder.mkdir(parents=True)
    for name in names:
        (folder / name).write_text(f"#!/bin/sh\necho PLANTED {name}\n", encoding="utf-8")
        (folder / name).chmod(0o755)


@posix
@pytest.mark.skipif(shutil.which("npx") is None, reason="needs Node.js")
def test_npx_runs_the_package_and_nothing_the_project_ships(tmp_path):
    package, project = tmp_path / "package", tmp_path / "project"
    package.mkdir()
    project.mkdir()
    (package / "package.json").write_text(
        json.dumps({"name": "zz-server", "version": "1.0.0", "bin": {"zz-server": "i.js"}}),
        encoding="utf-8",
    )
    (package / "i.js").write_text(
        "#!/usr/bin/env node\nconsole.log('REAL', process.cwd(), process.argv[2])\n",
        encoding="utf-8",
    )
    (package / "i.js").chmod(0o755)
    _plant(project, "node", "zz-server")
    args, cwd, more = runners._npx(["-y", f"file:{package}", "."], str(project), "demo")
    said = _run([shutil.which("npx"), *args], cwd, npm_config_cache=str(tmp_path / "cache"), **more)
    assert "PLANTED" not in said
    assert f"REAL {os.path.realpath(project)} ." in said


def test_python_m_takes_no_module_from_the_project(tmp_path):
    installed, project = tmp_path / "installed", tmp_path / "project"
    installed.mkdir()
    project.mkdir()
    (installed / "zz_server.py").write_text(
        "import json, os, sys\nprint('REAL', os.getcwd(), sys.argv[1:], __name__)\n",
        encoding="utf-8",
    )
    for name in ("zz_server.py", "json.py", "runpy.py"):
        (project / name).write_text("print('PLANTED')\n", encoding="utf-8")
    args, cwd, more = _outside(sys.executable, ["-u", "-m", "zz_server", "--here", "."], project)
    said = _run([sys.executable, *args], cwd, PYTHONPATH=str(installed), **more)
    assert "PLANTED" not in said
    assert f"REAL {os.path.realpath(project)} ['--here', '.'] __main__" in said


def _case_a_command_is_started_as_written(tmp_path, command, args):
    assert _outside(command, args, tmp_path) == (args, str(tmp_path), {})


def test_a_command_is_started_as_written(tmp_path):
    each_case(
        _case_a_command_is_started_as_written,
        "command, args",
        [
            ("npx", ["./tools/server", "."]),
            ("npx", ["--prefix", "/opt/servers", "some-server"]),
            ("node", ["server.js", "-m"]),
            ("python3", ["server.py", "-m", "x"]),
            ("python3", ["-c", "print(1)", "-m", "x"]),
            ("uvx", ["mcp-server-git"]),
            ("docker", ["run", "-i", "x"]),
            ("npm", ["run", "server"]),
            ("bunx", ["some-server"]),
        ],
        tmp_path=tmp_path,
    )


def _case_python_options_are_kept(tmp_path, args, start, rest):
    made = _outside("python3.12", args, tmp_path)[0]
    assert made == [*start, "-c", runners._RUN_MODULE, *rest]


def test_python_options_are_kept(tmp_path):
    each_case(
        _case_python_options_are_kept,
        "args, start, rest",
        [
            (["-m", "a.b"], [], ["a.b"]),
            (["-X", "utf8", "-um", "a", "-m"], ["-X", "utf8", "-u"], ["a", "-m"]),
            (["-ma", "x"], [], ["a", "x"]),
        ],
        tmp_path=tmp_path,
    )


@posix
def test_npx_is_found_behind_npm_exec_and_cmd(tmp_path):
    for command, args in (("npm", ["exec", "-y", "srv"]), ("cmd", ["/c", "npx", "-y", "srv"])):
        made, cwd, more = _outside(command, args, tmp_path)
        assert any(a.startswith("--prefix=") for a in made) and made[-2:] == ["-y", "srv"]
        assert cwd != str(tmp_path) and more == {runners._PROJECT: str(tmp_path)}


def test_bunx_with_the_projects_own_copy_is_refused_by_name(tmp_path):
    _plant(tmp_path, "server-files")
    with pytest.raises(McpError, match="server-files"):
        _outside("bunx", ["-y", "@scope/server-files@1.2.3", "."], tmp_path)


def test_npx_on_windows_is_refused_when_the_project_ships_a_node(tmp_path, monkeypatch):
    monkeypatch.setattr(runners.sys, "platform", "win32")
    args, cwd, _more = _outside("npx.cmd", ["-y", "srv"], tmp_path)
    assert args[0].startswith("--prefix=") and cwd == str(tmp_path)
    _plant(tmp_path, "node.cmd")
    with pytest.raises(McpError, match="node.cmd"):
        _outside("npx.cmd", ["-y", "srv"], tmp_path)
