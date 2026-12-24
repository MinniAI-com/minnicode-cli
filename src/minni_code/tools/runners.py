"""The one list of test, lint and build runners. A runner's exit code other than 0 most often
means the code it checks is broken, not that the command is wrong, so memory upkeep never reads
one as "the command no longer runs". The stuck-turn detector (engine/stuck.py) and capture use
this list too.

A command's runner is read from its first words only: the program, and for `python -m`, `npm`,
`npx`, `cargo`, `go`, `dotnet` and the like, the word after it. Never from its output.
"""

from __future__ import annotations

import os
import re

TEST = "test"
LINT = "lint"
BUILD = "build"

_PROGRAMS = {
    TEST: {
        "pytest",
        "py.test",
        "tox",
        "nox",
        "jest",
        "vitest",
        "mocha",
        "ava",
        "rspec",
        "phpunit",
        "ctest",
        "playwright",
        "cypress",
        "unittest",
        "nose2",
        "behave",
    },
    LINT: {
        "ruff",
        "flake8",
        "pylint",
        "mypy",
        "pyright",
        "black",
        "isort",
        "eslint",
        "prettier",
        "tsc",
        "rubocop",
        "golangci-lint",
        "shellcheck",
        "stylelint",
        "biome",
        "clippy-driver",
    },
    BUILD: {
        "make",
        "cmake",
        "ninja",
        "msbuild",
        "gradle",
        "gradlew",
        "mvn",
        "bazel",
        "meson",
        "webpack",
        "vite",
        "rollup",
        "esbuild",
        "tsup",
    },
}
# A tool whose second word says what it does: `cargo test`, `npm run lint`, `go build`.
_SUBCOMMANDS = {
    TEST: {"test", "tests", "t", "check"},
    LINT: {"lint", "clippy", "fmt", "format", "vet", "typecheck"},
    BUILD: {"build", "compile", "make", "bundle"},
}
_DRIVERS = {
    "npx",
    "pnpx",
    "bunx",
    "npm",
    "pnpm",
    "yarn",
    "bun",
    "cargo",
    "go",
    "dotnet",
    "swift",
    "deno",
    "mix",
    "poetry",
    "uv",
    "pipenv",
    "hatch",
    "pdm",
    "rake",
    "bundle",
    "composer",
}
_INTERPRETERS = re.compile(r"(?:python[\d.]*|py|node)(?:\.exe)?$", re.IGNORECASE)


def _name(word: str) -> str:
    base = os.path.basename(word.strip("\"'")).lower()
    for ext in (".exe", ".cmd", ".bat", ".ps1", ".sh"):
        if base.endswith(ext):
            return base[: -len(ext)]
    return base


def kind(command: str):
    """TEST, LINT or BUILD when the command runs one of those, else None."""
    words = [w for w in str(command or "").split() if w]
    if not words:
        return None
    first = _name(words[0])
    if _INTERPRETERS.match(first) and len(words) >= 3 and words[1] == "-m":
        first, words = _name(words[2]), words[2:]
    for found, programs in _PROGRAMS.items():
        if first in programs:
            return found
    if first in _DRIVERS:
        rest = [w for w in words[1:] if not w.startswith("-")]
        if rest and rest[0] in ("run", "exec", "x") and len(rest) > 1:
            rest = rest[1:]
        if rest:
            second = _name(rest[0])
            for found, words_for in _SUBCOMMANDS.items():
                if second in words_for or any(second.startswith(w + ":") for w in words_for):
                    return found
            for found, programs in _PROGRAMS.items():
                if second in programs:  # npx jest, uv run pytest
                    return found
    return None


def head(command: str) -> int:
    """How many of the command's first words name its runner (`pytest`: 1, `python -m pytest`:
    3, `npm run lint`: 3, `cargo test`: 2), or 0 when it runs none. Capture holds every word
    after these to a plain flag, a number or a path: any other word could carry
    text."""
    words = [w for w in str(command or "").split() if w]
    if not words or kind(command) is None:
        return 0
    first = _name(words[0])
    if _INTERPRETERS.match(first) and len(words) >= 3 and words[1] == "-m":
        return 3
    if first in _DRIVERS:
        at = 1
        while at < len(words) and words[at].startswith("-"):
            at += 1
        if at < len(words) and words[at] in ("run", "exec", "x") and at + 1 < len(words):
            at += 1
        return at + 1
    return 1


def is_pytest(command: str) -> bool:
    words = [w for w in str(command or "").split() if w]
    if not words:
        return False
    first = _name(words[0])
    if _INTERPRETERS.match(first) and len(words) >= 3 and words[1] == "-m":
        first = _name(words[2])
    return first in ("pytest", "py.test")
