"""The quick check for a pull request: the tests a change can break, in about two minutes.

usage: python scripts/quick_tests.py [--base origin/main] [--list] [--slow]

The full set takes too long to run on every PR. This picks the test files that can see the
change and runs them with pytest -n 4 (slow tests skipped unless --slow), then ruff, black and
the help and report-words checks. The full set (`pytest -n 4 -m ""`) still runs once on main
after merges, before a release and in CI.

Picked: every changed test file; every test file whose name holds a changed module's name
(test_keys.py for keys.py); every test file that imports a changed module, by any
spelling, and names one of the functions, classes or constants the change touched (all of them
when the change is outside any of those); and every safety file (tests/slow_rules.SAFETY), so
the jail, key, credential, report and approval checks run on every change; and every test file that
takes a helper from a changed test file. A change to a shared test file (EVERYTHING),
pyproject.toml or the requirements runs the whole set instead. A touched function also counts as
touching everything in its file that reaches it, so a change deep in the turn loop picks the tests
that call run_turn; such a change prints FULL_SET_NOTE, because it gets the full set before its PR.
A change outside src/ and tests/ (docs) runs only the safety files and the
checks after them; the docs the help is rendered from are covered by the help check.
"""

from __future__ import annotations

import argparse
import ast
import functools
import pathlib
import re
import subprocess
import sys
import time
import warnings

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "src"))

from tests.slow_rules import is_safety  # noqa: E402

# The packages under src/.
PACKAGES = ("minni_code",)
# A change to any of these can change every test: run them all.
EVERYTHING = {
    "tests/conftest.py",
    "tests/cases.py",
    "tests/slow_rules.py",
    "tests/slow_tests.txt",
    "pyproject.toml",
    "requirements.lock",
    "requirements-dev.txt",
}
# A test file: one folder per package folder under tests/.
TEST_FILE = re.compile(r"tests/\w+/test_\w+\.py$")
CHECKS = [
    ["-m", "ruff", "check", "src/", "tests/", "scripts/"],
    ["-m", "black", "--check", "-q", "src/", "tests/", "scripts/"],
    ["scripts/render/render_help.py", "--check"],
    ["scripts/render/render_report_words.py", "--check"],
]
# The turn loop: a change inside it is reached through these, whatever a test calls, so a PR
# that touches one also gets the full set (FULL_SET_NOTE).
LOOP_ENTRIES = {"run_turn", "_run_tool_loop", "_drive_tool_loop", "handle_input", "run_session"}
# The files the turn loop is made of, each after the ones it uses.
LOOP_FILES = [
    f"src/minni_code/engine/{name}.py"
    for name in ("turn_record", "compact_timing", "nudges", "agent", "session_life")
]
FULL_SET_NOTE = (
    "This change is inside the turn loop (src/minni_code/engine/agent.py and what it is made of): "
    "tests script it call by call, so run the full set once before the PR: "
    'pytest -n 4 -m ""'
)


NO_BASE = (
    "quick_tests compares your work with {base}, and git cannot find it here. Run git fetch "
    "origin, or name the branch you started from: python scripts/quick_tests.py --base main"
)


def _git(*args) -> list:
    done = subprocess.run(
        ["git", *args],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=True,
    )
    return [line.strip() for line in done.stdout.splitlines() if line.strip()]


def changed(base: str) -> list:
    """Files changed since `base` (the branch's fork point), committed or not."""
    point = _git("merge-base", base, "HEAD")[0]
    files = set(_git("diff", "--name-only", point))
    files |= set(_git("ls-files", "--others", "--exclude-standard"))
    return sorted(f.replace("\\", "/") for f in files)


def module_of(path: str):
    """'src/minni_code/llm/plan.py' -> 'minni_code.llm.plan'; an __init__ is its package."""
    if not (path.startswith("src/") and path.endswith(".py")):
        return None
    parts = path[len("src/") : -len(".py")].split("/")
    if parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts)


def _ranges(source: str) -> list:
    """(first line, last line, name) for each top-level def, class and assignment, and each
    method (named both "Class" and "method")."""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        try:
            tree = ast.parse(source)
        except SyntaxError:
            return []
    out = []
    if (
        tree.body
        and isinstance(tree.body[0], ast.Expr)
        and isinstance(getattr(tree.body[0], "value", None), ast.Constant)
    ):
        first = tree.body[0]
        out.append((first.lineno, first.end_lineno, ""))  # the module docstring: no name
    for node in tree.body:
        end = getattr(node, "end_lineno", node.lineno)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            out.append((node.lineno, end, node.name))
            if isinstance(node, ast.ClassDef):
                for item in node.body:
                    if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        out.append((item.lineno, item.end_lineno, item.name))
        elif isinstance(node, (ast.Assign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            for t in targets:
                if isinstance(t, ast.Name):
                    out.append((node.lineno, end, t.id))
    return out


def with_callers(source: str, names: set) -> set:
    """`names` plus every top-level function, class or method of the same file that reaches one
    of them, however many calls away: a test names run_turn, not the step the change is in, so
    without this a change to the loop's end would pick no test of the loop."""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        try:
            tree = ast.parse(source)
        except SyntaxError:
            return set(names)
    uses = {}
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            seen = set()
            for n in ast.walk(node):
                if isinstance(n, ast.Name):
                    seen.add(n.id)
                elif isinstance(n, ast.Attribute):
                    seen.add(n.attr)
            uses[node.name] = seen - {node.name}
    found = set(names)
    grew = True
    while grew:
        grew = False
        for name, seen in uses.items():
            if name not in found and seen & found:
                found.add(name)
                grew = True
    return found


_HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


def touched(point: str, path: str):
    """The names a change to `path` touched, old side and new side, or None when a changed line
    is outside every def, class and assignment (an import, a module docstring): then every name."""
    diff = subprocess.run(
        ["git", "diff", "-U0", point, "--", path],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    ).stdout
    try:
        new = (ROOT / path).read_text(encoding="utf-8")
    except OSError:
        new = ""
    old = subprocess.run(
        ["git", "show", f"{point}:{path}"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    ).stdout
    sides = ((_ranges(old), old.splitlines(), 0), (_ranges(new), new.splitlines(), 2))
    names = set()
    for line in diff.splitlines():
        m = _HUNK.match(line)
        if not m:
            continue
        for ranges, lines, i in sides:
            start = int(m.group(i + 1))
            count = 1 if m.group(i + 2) is None else int(m.group(i + 2))
            for n in range(start, start + count):
                text = lines[n - 1].strip() if 0 < n <= len(lines) else ""
                if not text or text.startswith("#"):
                    continue  # a blank line or a comment changes no test
                hit = [name for a, b, name in ranges if a <= n <= b]
                if not hit:
                    return None
                names.update(h for h in hit if h)
    return with_callers(new, names)


@functools.lru_cache(maxsize=None)
def imports(path: pathlib.Path) -> set:
    """Every module of ours a file names in an import, at any depth in the file:
    `import minni_code.x.y`, `from minni_code.x import y` (both minni_code.x and minni_code.x.y)
    and `from minni_code import x`."""
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            tree = ast.parse(path.read_text(encoding="utf-8"))
    except (OSError, SyntaxError, UnicodeDecodeError):
        return set()
    found = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found |= {a.name for a in node.names if a.name.startswith(PACKAGES)}
        elif isinstance(node, ast.ImportFrom) and (node.module or "").startswith(PACKAGES):
            found.add(node.module)
            found |= {f"{node.module}.{a.name}" for a in node.names}
    return found


# The package's layers: every change to it.
LAYERS_TESTS = {"tests/repo/test_layers.py"}


def test_files() -> list:
    """Every test file TEST_FILE names."""
    found = ROOT.glob("tests/**/test_*.py")
    return sorted(t for t in found if TEST_FILE.fullmatch(t.relative_to(ROOT).as_posix()))


def pick(files: list, point: str = ""):
    """(test files to run, or None for all of them; why, one line per reason)."""
    if any(f in EVERYTHING for f in files):
        return None, ["a shared test file or the dependencies changed: every test"]
    tests = test_files()
    chosen, why = set(), []
    for f in files:
        if TEST_FILE.match(f) and (ROOT / f).exists():
            chosen.add(f)
    if chosen:
        why.append(f"{len(chosen)} changed test files")
        # A test file may take its helpers from another one.
        names = "|".join(re.escape(f[: -len(".py")].replace("/", ".")) for f in chosen)
        takes = re.compile(rf"\b(?:{names})\b")
        chosen |= {
            t.relative_to(ROOT).as_posix()
            for t in tests
            if takes.search(t.read_text(encoding="utf-8", errors="replace"))
        }
    modules = {module_of(f): f for f in files if module_of(f)}
    if modules:
        names = {m: (touched(point, f) if point else None) for m, f in modules.items()}
        stems = {m.rsplit(".", 1)[-1] for m in modules if "." in m}
        loop = {module_of(f) for f in LOOP_FILES}
        if loop & set(modules):  # a change to one of its files is tested through the others too
            names.update(dict.fromkeys(loop, in_loop(files, point) if point else None))
        hit = set()
        for t in tests:
            name = t.name[len("test_") : -len(".py")]
            if any(name == s or name.startswith(s + "_") for s in stems):
                hit.add(t.relative_to(ROOT).as_posix())
                continue
            seen = imports(t) & set(names)
            if not seen:
                continue
            text = t.read_text(encoding="utf-8", errors="replace")
            for m in seen:
                used = names[m]
                if used is None or any(re.search(rf"\b{re.escape(n)}\b", text) for n in used):
                    hit.add(t.relative_to(ROOT).as_posix())
                    break
        why.append(f"{len(hit)} test files that use what changed in {len(modules)} modules")
        chosen |= hit
        # It reads the package's imports and imports none of them, so "uses what changed" never
        # picks it, and an upward import would otherwise be caught only by the full set.
        chosen |= LAYERS_TESTS
    safety = {t.relative_to(ROOT).as_posix() for t in tests if is_safety(t.name)}
    why.append(f"{len(safety)} safety files, always")
    return sorted(chosen | safety), why


def in_loop(files: list, point: str):
    """Every name a change reaches in the turn loop's files, from the one it is in to the ones that
    use it, or None for every name (`touched`)."""
    names = set()
    for path in LOOP_FILES:
        if path in files:
            here = touched(point, path)
            if here is None:
                return None
            names |= here
        names = with_callers((ROOT / path).read_text(encoding="utf-8"), names)
    return names


def in_the_loop(files: list, point: str) -> bool:
    """The change touches the turn loop: something one of LOOP_ENTRIES reaches in its files."""
    if not set(files) & set(LOOP_FILES):
        return False
    names = in_loop(files, point)
    return names is None or bool(names & LOOP_ENTRIES)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--base", default="origin/main")
    ap.add_argument("--list", action="store_true", help="print the picked files and stop")
    ap.add_argument("--slow", action="store_true", help="run the slow tests of those files too")
    args = ap.parse_args(argv)
    # A failure's output can hold characters a Windows console's cp1252 cannot print, which
    # would crash the report itself.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    try:
        files = changed(args.base)
        point = _git("merge-base", args.base, "HEAD")[0]
    except (OSError, subprocess.CalledProcessError, IndexError):
        print(NO_BASE.format(base=args.base), file=sys.stderr)
        return 2
    picked, why = pick(files, point)
    print(f"{len(files)} files changed since {args.base}; " + "; ".join(why))
    if in_the_loop(files, point):
        print(FULL_SET_NOTE)
    if args.list:
        print("\n".join(picked or ["(every test)"]))
        return 0
    py = sys.executable
    pytest = [py, "-m", "pytest", "-n", "4", "-q", "-p", "no:cacheprovider"]
    if args.slow:
        pytest += ["-m", ""]
    steps = [("pytest", pytest + (picked or []))] + [
        (c[1] if c[0] == "-m" else pathlib.Path(c[0]).stem, [py, *c]) for c in CHECKS
    ]
    failed, began = [], time.monotonic()
    for name, cmd in steps:
        t = time.monotonic()
        done = subprocess.run(
            cmd, cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace"
        )
        tail = (done.stdout + done.stderr).strip().splitlines()[-1:] or [""]
        print(f"{name} exit {done.returncode} ({time.monotonic() - t:.0f} s) {tail[0][:120]}")
        if done.returncode:
            failed.append(name)
            print((done.stdout + done.stderr)[-3000:])
    print(
        f"quick checks {'failed: ' + ', '.join(failed) if failed else 'passed'} in "
        f"{time.monotonic() - began:.0f} s"
    )
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
