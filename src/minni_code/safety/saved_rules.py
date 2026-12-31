"""What a saved command rule covers. Two things only: the command word for word, or the same
command with more words for a program in SAFE, where every option is on its short list.
Anything this file does not know asks. An exact rule can always be saved for the rest."""

import glob
import os
import re
import shlex
from typing import Optional

from minni_code.tools import one_look

# Plain options per command: no option here names a program to run, a file to write, another
# folder or another config. "-#" stands for a number (-5). Spelled exactly: git and others
# accept a long option cut short, so anything else is unknown.
_GREP = {"-n", "-i", "-l", "-w", "-F", "-E", "-c", "-v", "-o", "-h", "-A", "-B", "-C", "-e"}
_LOG = {"--oneline", "--stat", "--graph", "--all", "--decorate", "--name-only", "--name-status"}
_PYTEST = {
    "-q", "-qq", "-v", "-vv", "-x", "-s", "-k", "-m", "-n", "-rs", "-ra", "-rf", "--lf", "--ff",
    "--last-failed", "--failed-first", "--tb", "--maxfail", "--durations", "--co",
    "--collect-only", "--no-header", "--no-summary",
}  # fmt: skip
SAFE = {
    ("git", "status"): {"-s", "-b", "-sb", "--short", "--branch", "--porcelain"},
    ("git", "diff"): {"--stat", "--cached", "--staged", "--name-only", "--name-status", "-U", "-w"},
    ("git", "log"): _LOG | {"-n", "-p", "-#"},
    ("git", "show"): _LOG | {"-p"},
    ("git", "grep"): _GREP - {"-o", "-h"},
    ("git", "blame"): {"-L", "-w"},
    ("git", "ls-files"): {"-m", "-o", "--exclude-standard"},
    ("git", "add"): {"-A", "-u", "--all", "--update"},
    ("git", "commit"): {"-m", "-a", "-am"},
    ("git", "fetch"): {"--all", "--prune", "-p", "--tags"},
    ("git", "pull"): {"--ff-only"},
    ("git", "push"): {"-u", "--set-upstream"},
    ("ls",): {"-l", "-a", "-la", "-al", "-lah", "-lh", "-1", "-R", "-t", "-lt"},
    ("cat",): {"-n"},
    ("head",): {"-n", "-c", "-#"},
    ("tail",): {"-n", "-c", "-#"},
    ("wc",): {"-l", "-w", "-c"},
    ("grep",): _GREP | {"-r", "-rn", "-R", "-rl", "-rin", "-in", "-q", "--include", "--exclude"},
    ("rg",): {"-n", "-i", "-l", "-w", "-F", "-c", "-e", "-g", "-t", "-A", "-B", "-C", "--files"},
    ("find",): {
        "-name", "-iname", "-path", "-ipath", "-type", "-maxdepth", "-mindepth", "-size",
        "-mtime", "-mmin", "-empty", "-print", "-not", "-a", "-o",
    },
    ("pytest",): _PYTEST,
    ("ruff", "check"): {"--diff", "--select", "--ignore", "-q", "--statistics"},
    ("black",): {"--check", "--diff", "-q"},
    ("mypy",): {"--strict", "--ignore-missing-imports"},
    ("tsc",): {"--noEmit"},
    ("eslint",): {"--quiet"},
    ("make",): {"-j", "-k", "-s", "-n"},
    ("go", "test"): {"-v", "-run", "-count", "-race", "-short", "-cover"},
    ("go", "build"): {"-v", "-race"},
    ("go", "vet"): set(),
    ("cargo", "test"): {"--release", "--lib", "--workspace", "--all-features", "-p", "-q"},
    ("cargo", "build"): {"--release", "--workspace", "--all-features", "-p", "-q"},
    ("cargo", "check"): {"--workspace", "--all-features", "-p", "-q"},
    ("npm", "test"): set(),
    ("pnpm", "test"): set(),
    ("yarn", "test"): set(),
}  # fmt: skip
# A second word is another job (a make target), so only its options may follow.
_NO_WORDS = {"make"}
# Words that name a branch or a remote: no URL, no `src:dst`, no `+force`.
_REF_WORDS = {"fetch", "pull", "push"}
_REF = re.compile(r"^[\w.][\w./-]*$")
_NUMBER = re.compile(r"^-\d+$")
_PYTHON = re.compile(r"^(?:python|pypy|py)[\d.]*$")
_SCRIPT = re.compile(r"^[A-Za-z0-9][\w.:-]*$")


def _has_braces(word: str) -> bool:
    """{a,b} or {1..9} stands in the word. In one pass, however long the word is."""
    insides = (piece.partition("{")[2] for piece in word.split("}")[:-1])
    return any("," in inside or ".." in inside for inside in insides)


def _name(word: str) -> str:
    name = word.replace("\\", "/").rsplit("/", 1)[-1].lower()
    return re.sub(r"\.(?:exe|cmd|bat|com)$", "", name)


def _known(words: list) -> Optional[tuple]:
    """(how many words name the command, its options, its own name) for one in SAFE."""
    if len(words) < 2:
        one = SAFE.get((_name(words[0]),)) if words else None
        return None if one is None else (1, one, _name(words[0]))
    program = _name(words[0])
    if _PYTHON.match(program) and words[1] == "-m":
        inner = _known(words[2:]) if _SCRIPT.match(words[2] if len(words) > 2 else "") else None
        return None if inner is None else (inner[0] + 2, inner[1], inner[2])
    if program in ("uv", "poetry", "pdm", "hatch", "pipenv", "rye") and words[1] == "run":
        inner = _known(words[2:])
        return None if inner is None else (inner[0] + 2, inner[1], inner[2])
    if program in ("npm", "pnpm", "yarn") and words[1] == "run":
        # A script of the project by its name; what it does with an option is not known here.
        return (3, set(), "run") if len(words) > 2 and _SCRIPT.match(words[2]) else None
    for size in (2, 1):
        key = (program,) if size == 1 else (program, words[1])
        if key in SAFE:
            return size, SAFE[key], key[-1]
    return None


def _option_ok(word: str, options: set) -> bool:
    if _NUMBER.match(word):
        return "-#" in options
    if word.split("=", 1)[0] in options:
        return True
    return bool(re.match(r"^-[A-Za-z]\d+$", word)) and word[:2] in options  # -U3, -j4


def _as_typed(word: str, cwd: str) -> bool:
    """False when the shell may turn this word into another one that is an option."""
    if "$" in word[:-1] or "^" in word[:1] or _has_braces(word) or word.startswith("@"):
        return False
    if word[:1] in ("*", "?", "["):
        try:
            found = list(one_look.fits(os.path.join(glob.escape(cwd or "."), word)))
        except (OSError, ValueError, one_look.TooMany):
            return False
        return not any(os.path.relpath(p, cwd or ".")[:1] in ("-", "@") for p in found)
    return True


def covers_more(command: str, rule: str, cwd: str) -> bool:
    """Whether `rule` covers `command`, which is the rule and more words (never a chain)."""
    if not command.startswith(rule + " "):
        return False
    try:
        words = shlex.split(command, posix=True)
        named = len(shlex.split(rule, posix=True))
    except ValueError:
        return False
    known = _known(words)
    if known is None or named < known[0]:
        return False
    size, options, name = known
    for word in words[size:]:
        if not _as_typed(word, cwd):
            return False
        if word.startswith("-"):
            if not (word == "--" and words[0] == "git") and not _option_ok(word, options):
                return False
        elif name in _REF_WORDS and _name(words[0]) == "git" and not _REF.match(word):
            return False
        elif name in _NO_WORDS and word not in shlex.split(rule) and not word.isdigit():
            return False
    return True
