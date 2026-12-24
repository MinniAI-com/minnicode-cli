"""
run_tests: run the project's configured test command and hand the model
only what it needs, the summary line and the failures with their assertion
lines, instead of the whole raw log. A free model fixing a failing test
reads a few hundred tokens instead of a few thousand, every iteration.

The command comes from .minnicode.json (test_command); the model may pass
its own `command` only if it is the configured one or is listed in
auto_approve_commands. That is what makes this tool safe to run without an
approval prompt: it can only ever run commands the project owner wrote down.
"""

import json
import os
import re
import shlex
import subprocess
from pathlib import Path
from typing import Optional

from minni_code.tools import shell
from minni_code.tools.fs import ToolError, _refuse_secret, _resolve, assert_allowed_root

_TEST_COMMAND: str | None = None
_ALLOWED: list[str] = []

MAX_FAILURE_LINES = 60
MAX_CHARS = 6000

# The last line of a run: "===== 3 passed in 0.01s =====", or with -q the bare
# "3 passed in 0.01s" (unrecognised, -q output would fall back to the tail).
_PYTEST_SUMMARY = re.compile(
    r"^(=+ )?(\d+ (passed|failed|errors?|skipped|xfailed|xpassed|warnings?)\b.*|no tests ran.*)"
    r"( =+)?$"
)
_PYTEST_FAILED = re.compile(r"^(FAILED|ERROR) ")
_PYTEST_LOCATION = re.compile(r"^\S+\.py:\d+: ")


def configure(test_command: str | None, allowed_commands=None) -> None:
    global _TEST_COMMAND, _ALLOWED
    _TEST_COMMAND = (test_command or "").strip() or None
    _ALLOWED = [c.strip() for c in (allowed_commands or []) if c and c.strip()]


def _command_permitted(command: str, root: Optional[str] = None) -> bool:
    """Exactly the command the project owner wrote down, or that command plus
    arguments. A prefix match extends to ARGUMENTS only: everything after a
    shell operator is a second command nobody approved, and run_tests never
    prompts, so `python -m pytest & echo pwned > x` would run unattended
    purely because it starts with the approved prefix. Nor does a prefix
    cover what destroys work, as for run_shell (safety.rule_covers: a saved
    `git push` must not let run_tests run `git push --force origin main`)."""
    from minni_code import safety

    cmd = command.strip()
    if _TEST_COMMAND and cmd == _TEST_COMMAND:
        return True
    return safety.rule_covers(cmd, _ALLOWED, root)


def summarize_output(output: str, exit_code: int) -> str:
    """pytest-aware condensation; other runners fall back to the tail."""
    lines = output.splitlines()
    summary = next((ln for ln in reversed(lines) if _PYTEST_SUMMARY.match(ln.strip())), None)
    if summary is None:
        tail = "\n".join(lines[-30:]).strip()
        return f"exit code: {exit_code}\n{tail}" if tail else f"exit code: {exit_code}\n(no output)"

    picked: list[str] = []
    for ln in lines:
        s = ln.rstrip()
        if (
            _PYTEST_FAILED.match(s)
            or s.startswith("E   ")
            or _PYTEST_LOCATION.match(s)
            or s.startswith("___")
            or s.startswith(">")
        ):
            picked.append(s)
        if len(picked) >= MAX_FAILURE_LINES:
            picked.append(f"[...failure detail capped at {MAX_FAILURE_LINES} lines...]")
            break
    body = "\n".join(picked)
    result = f"exit code: {exit_code}\n{summary.strip()}"
    if body:
        result += f"\n{body}"
    if len(result) > MAX_CHARS:
        result = result[:MAX_CHARS] + "\n[...truncated...]"
    return result


def detect_command(root: str) -> Optional[str]:
    """The test command this project's own files point to, or None: package.json's test
    script (not npm's placeholder), pytest for Python tests, cargo, go. Reads only files at
    the top of the project, so /test need not ask for one by hand."""
    top = Path(root)
    try:
        package = json.loads((top / "package.json").read_text(encoding="utf-8"))
        script = str(((package or {}).get("scripts") or {}).get("test") or "")
        if script and "no test specified" not in script:
            return "npm test"
    except (OSError, ValueError, AttributeError):
        pass
    if _has_python_tests(top):
        return "python -m pytest -q"
    if (top / "Cargo.toml").is_file():
        return "cargo test"
    if (top / "go.mod").is_file():
        return "go test ./..."
    return None


# The kinds of test a project's own files name:
# offered beside a fleet's test command and a step's own check, each run only once picked and
# shown before Start.
TEST_KINDS = ("unit", "integration", "e2e", "all")
_NPM_KINDS = {
    "test:unit": "unit",
    "unit": "unit",
    "test:integration": "integration",
    "test:int": "integration",
    "integration": "integration",
    "test:e2e": "e2e",
    "e2e": "e2e",
}


def detect_kinds(root: str) -> list[tuple[str, str]]:
    """(kind, command) for each kind of test the project's top-level files point to: npm
    scripts by name, pytest's tests/integration and tests/e2e folders or an `integration`
    marker, cargo's unit tests, and the whole set as "all". Ordered by TEST_KINDS."""
    top = Path(root)
    found: dict[str, str] = {}
    try:
        package = json.loads((top / "package.json").read_text(encoding="utf-8"))
        scripts = (package or {}).get("scripts") or {}
        for name, kind in _NPM_KINDS.items():
            if kind not in found and isinstance(scripts.get(name), str):
                found[kind] = f"npm run {name}"
    except (OSError, ValueError, AttributeError):
        pass
    if _has_python_tests(top):
        base = "python -m pytest -q"
        folders = [k for k in ("integration", "e2e") if (top / "tests" / k).is_dir()]
        for kind in folders:
            found.setdefault(kind, f"{base} tests/{kind}")
        if folders:
            found.setdefault("unit", base + "".join(f" --ignore=tests/{k}" for k in folders))
        elif _pytest_marker(top, "integration"):
            found.setdefault("integration", f"{base} -m integration")
            found.setdefault("unit", f'{base} -m "not integration"')
    elif (top / "Cargo.toml").is_file():
        found.setdefault("unit", "cargo test --lib")
    whole = detect_command(root)
    if whole:
        found["all"] = whole
    out: list[tuple[str, str]] = []
    for kind in TEST_KINDS:
        if kind in found and found[kind] not in (c for _, c in out):
            out.append((kind, found[kind]))
    return out


def _pytest_marker(top: Path, marker: str) -> bool:
    for name in ("pytest.ini", "pyproject.toml", "setup.cfg", "tox.ini"):
        try:
            text = (top / name).read_text(encoding="utf-8")
        except (OSError, ValueError):
            continue
        if re.search(rf"(?m)^\s*[\"']?{marker}\b\s*[:\"']", text) and "markers" in text:
            return True
    return False


def _has_python_tests(top: Path) -> bool:
    if (top / "pytest.ini").is_file() or (top / "conftest.py").is_file():
        return True
    try:
        if "[tool.pytest" in (top / "pyproject.toml").read_text(encoding="utf-8"):
            return True
    except (OSError, ValueError):
        pass
    for folder in (top, top / "tests", top / "test"):
        try:
            if any(p.name.startswith("test_") for p in folder.glob("*.py")):
                return True
        except OSError:
            continue
    return False


def _is_pytest_command(cmd: str) -> bool:
    lowered = cmd.strip().lower()
    return lowered.startswith("pytest") or " -m pytest" in lowered or lowered.endswith("pytest")


def run_tests(root: str, command: str | None = None, paths: list | None = None) -> str:
    assert_allowed_root(root)
    cmd = (command or "").strip() or _TEST_COMMAND
    if not cmd:
        raise ToolError(
            'No test command configured. Add {"test_command": "python -m pytest -q"} to '
            ".minnicode.json, or ask the user which command runs the tests."
        )
    if not _command_permitted(cmd, root):
        raise ToolError(
            f"'{cmd}' is not the configured test command and is not in auto_approve_commands; "
            "use run_shell for it (that asks the user)."
        )
    if paths:
        if not _is_pytest_command(cmd):
            raise ToolError(f"'{cmd}' does not take paths; paths only works with a pytest command.")
        args = []
        for p in paths:
            p = str(p)
            if shell.has_shell_operators(p):
                raise ToolError(f"'{p}' contains a shell operator character; refusing.")
            _refuse_secret(p)
            # A pytest node id (tests/x.py::test_a) names a test in the file; the file alone is
            # resolved, or `::` reads as an alternate data stream.
            file, sep, node = p.partition("::")
            resolved = _resolve(root, file)
            rel = os.path.relpath(resolved, root).replace(os.sep, "/") + sep + node
            # cmd keeps single quotes as part of the word; it reads double ones.
            args.append(subprocess.list2cmdline([rel]) if os.name == "nt" else shlex.quote(rel))
        cmd = cmd + " " + " ".join(args)
    code, output = shell.execute(root, cmd, timeout=shell.MAX_TIMEOUT)
    return summarize_output(output, code)
