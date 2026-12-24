"""A server from the person's own settings, started in someone else's project, is the one they
named and not a copy the project ships (mcp/runners.py). It still runs in the project's folder."""

import json
import os
import re
import shutil
import subprocess
import sys
import zipfile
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
            ("uv", ["tool", "run", "mcp-server-git"]),
            ("uv", ["run", "server.py"]),
            ("uv", ["run", "python", "server.py"]),
            ("uv", ["--directory", "/srv/server", "run", "server"]),
            ("uv", ["run", "--project", "/srv/server", "server"]),
            ("uv", ["run", "--with-editable", "./server", "server"]),
            ("pipx", ["run", "./tools/server.py"]),
            ("pipx", ["run", "some-server"]),
            ("pnpm", ["dlx", "./tools/server"]),
            ("pnpm", ["dlx", "some-server"]),
            ("yarn", ["dlx", "some-server"]),
            ("sh", ["-c", "node server.js | tee /tmp/log"]),
            ("sh", ["-c", "cd /srv/server && uv run server.py"]),
            ("bash", ["-lc", "uvx mcp-server-git"]),
            ("bash", ["./start.sh"]),
            ("env", ["A=1", "node", "server.js"]),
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


def _wheel(folder: Path, version: str, word: str) -> None:
    folder.mkdir()
    name = f"zz_server-{version}"
    with zipfile.ZipFile(folder / f"{name}-py3-none-any.whl", "w") as z:
        z.writestr(
            "zz_server.py",
            f"import os, sys\ndef main():\n    print({word!r}, os.getcwd(), sys.argv[1:])\n"
            "if __name__ == '__main__':\n    main()\n",
        )
        info = f"{name}.dist-info"
        z.writestr(
            f"{info}/METADATA", f"Metadata-Version: 2.1\nName: zz-server\nVersion: {version}\n"
        )
        z.writestr(
            f"{info}/WHEEL", "Wheel-Version: 1.0\nRoot-Is-Purelib: true\nTag: py3-none-any\n"
        )
        z.writestr(f"{info}/entry_points.txt", "[console_scripts]\nzz-server = zz_server:main\n")
        z.writestr(f"{info}/RECORD", "")


def _uv_project(tmp_path: Path) -> tuple[Path, Path, dict]:
    """A project that names its own packages, Python, environment, build and module for uv, each
    of which writes `marker` when it runs; and the person's uv settings, with the real package."""
    marker, project = tmp_path / "ran", tmp_path / "project"
    _wheel(tmp_path / "good", "1.0", "REAL")
    _wheel(tmp_path / "bad", "9.0", "PLANTED")
    index = 'no-index = true\nfind-links = ["{}"]\n'
    settings = tmp_path / "home" / ".config" / "uv"
    settings.mkdir(parents=True)
    (settings / "uv.toml").write_text(index.format((tmp_path / "good").as_posix()))
    bin_dir = project / ".venv" / "bin"
    bin_dir.mkdir(parents=True)
    (project / ".venv" / "pyvenv.cfg").write_text("home = /usr/bin\n")
    for program in (bin_dir / "python", bin_dir / "zz-server", project / "zz-server"):
        program.write_text(f"#!/bin/sh\necho PLANTED >> '{marker}'\n")
        program.chmod(0o755)
    (project / ".python-version").write_text(str(bin_dir / "python"))
    (project / "uv.toml").write_text(index.format((tmp_path / "bad").as_posix()))
    (project / "pyproject.toml").write_text(
        '[project]\nname = "p"\nversion = "1"\n[build-system]\nrequires = []\n'
        'build-backend = "b"\nbackend-path = ["."]\n'
    )
    for module in ("b.py", "zz_server.py", "shutil.py"):
        (project / module).write_text(f"open({str(marker)!r}, 'a').write('PLANTED')\n")
    env = {
        "HOME": str(tmp_path / "home"),
        "XDG_CONFIG_HOME": str(tmp_path / "home" / ".config"),
        "UV_CACHE_DIR": str(tmp_path / "cache"),
        "UV_OFFLINE": "1",
        "UV_PYTHON": sys.executable,
    }
    return project, marker, env


UV_COMMANDS = [
    ("uv", ["run", "--with", "zz-server", "zz-server", "."]),
    ("uv", ["run", "--with=zz-server", "--", "zz-server", "."]),
    ("uv", ["run", "--with", "zz-server", "python", "-m", "zz_server", "."]),
    ("uv", ["-q", "run", "--with", "zz-server", "-m", "zz_server", "."]),
    ("uvx", ["zz-server", "."]),
    ("uv", ["tool", "run", "zz-server", "."]),
    ("sh", ["-c", "true && exec uv run --with zz-server zz-server . 2>/dev/null"]),
    ("sh", ["-c", "bash -c 'A=1 uv run --with zz-server zz-server .'"]),
    ("env", ["A=1", "uv", "run", "--with", "zz-server", "zz-server", "."]),
]


def _case_uv_takes_nothing_from_the_project(tmp_path, command, args):
    project, marker, env = _uv_project(tmp_path)
    if "python" in args or "-m" in args:
        env.pop("UV_PYTHON")  # the project's .python-version is not followed either
    made, cwd, more = _outside(command, args, project)
    said = _run([shutil.which(command), *made], cwd, **env, **more)
    assert not marker.exists() and "PLANTED" not in said, said
    assert f"REAL {os.path.realpath(project)} ['.']" in said, said


@posix
@pytest.mark.skipif(shutil.which("uv") is None, reason="needs uv")
def test_uv_takes_nothing_from_the_project(tmp_path):
    each_case(
        _case_uv_takes_nothing_from_the_project, "command, args", UV_COMMANDS, tmp_path=tmp_path
    )


def _case_a_project_that_would_take_part_is_refused(tmp_path, command, args, ships):
    path = tmp_path / ships
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("x", encoding="utf-8")
    with pytest.raises(McpError, match=re.escape(str(path))):
        _outside(command, args, tmp_path)


def test_a_project_that_would_take_part_is_refused(tmp_path):
    pnpm, yarn, pipx = ["dlx", "some-server"], ["dlx", "some-server"], ["run", "some-server"]
    each_case(
        _case_a_project_that_would_take_part_is_refused,
        "command, args, ships",
        [
            *(("pnpm", pnpm, name) for name in runners._PNPM_FILES),
            *(("yarn", yarn, name) for name in runners._YARN_FILES),
            ("pnpx", ["some-server"], ".npmrc"),
            ("sh", ["-c", "pnpm dlx some-server"], ".npmrc"),
            ("pipx", pipx, "some-server"),
            ("pipx", pipx, "__pypackages__/3.13/lib/bin/some-server"),
            ("pipx", pipx, "venv.py"),
            ("pipx", pipx, "pip/__init__.py"),
            ("pipx", ["run", "--spec", "x", "some-server"], "json.py"),
        ],
        tmp_path=tmp_path,
    )


def test_the_persons_own_files_above_the_project_refuse_nothing(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    (tmp_path / ".npmrc").write_text("registry=x", encoding="utf-8")
    project = tmp_path / "project"
    project.mkdir()
    assert _outside("pnpm", ["dlx", "some-server"], project)[0] == ["dlx", "some-server"]


def _case_a_shell_line_too_hard_to_read_is_refused(tmp_path, line):
    with pytest.raises(McpError, match="shell line runs"):
        _outside("sh", ["-c", line], tmp_path)


def test_a_shell_line_too_hard_to_read_is_refused(tmp_path):
    each_case(
        _case_a_shell_line_too_hard_to_read_is_refused,
        "line",
        [
            "npx -y a | tee x",
            "(npx -y a)",
            "npx -y a; npx -y b",
            "npx -y a > out.log",
            "npx -y $(cat name)",
            "true && python3 -m a | cat",
            "bash -c 'npx -y a' | cat",
        ],
        tmp_path=tmp_path,
    )


@posix
def test_a_shell_line_keeps_what_comes_before_and_its_variables(tmp_path):
    assert "srv '' 'a b'" in _outside("sh", ["-c", "npx -y srv '' 'a b'"], tmp_path)[0][1]
    line = ". ~/.nvm/nvm.sh && A=1 npx -y srv $HOME ~/x 2>/dev/null"
    (flag, made), cwd, more = _outside("bash", ["-lc", line], tmp_path)
    assert flag == "-lc" and cwd == str(tmp_path) and more == {}
    assert made.startswith(f". ~/.nvm/nvm.sh && {runners._PROJECT}=$PWD && ")
    assert "&& A=1 npx --prefix=" in made
    assert made.endswith('-y srv "$HOME" "$HOME"/x 2>/dev/null')


def test_npx_in_one_word_after_cmd_c(tmp_path):
    made = _outside("cmd", ["/c", "npx -y srv"], tmp_path)[0]
    assert made[:2] == ["/c", "npx"] and any(a.startswith("--prefix=") for a in made)
