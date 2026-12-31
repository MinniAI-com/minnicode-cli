"""Words of a command that look like one of Windows' second names for a file and are none.

fs.unsafe_name_form refuses `name:stream`, `NAME~1` and a dot at the end of a name: each opens a
file whose real name no check has seen. In a command that reads, tests or builds, four everyday
forms look the same and hide nothing:

- git's `main:src/a.py`, a file as it was in that version, and `origin/main..`, what came since;
- `./...` for Go's tools, every package below this folder;
- `localhost:8000/health` for curl;
- `tests/test_x.py::TestA::test_b` for pytest.

Some that change something use such a word for what is no file here: `go fmt ./...`, the address in
`git clone git@github.com:org/repo.git`, the branch in `git push origin HEAD:feature/x`, and the
folder in `docker run -v ./data:/data`, which given_out.py judges. The image in `docker run
org/app:1.0` and in `docker build -t org/app:1.0 .` is no file either, where it stands as one.

Any other program is judged as before: `echo x > feature/x:a.md` writes a hidden stream, and
`rd /s ./...` removes the folder it stands in. **Add one only when it writes to no word it gets.**
"""

from __future__ import annotations

import os
import re
from typing import Optional

from minni_code.tools.fs import RESERVED_DIRS, is_secret_path, unsafe_name_form

VERSIONS, PACKAGES, ADDRESS, TESTS = "versions", "packages", "address", "tests"
CLONED, PUSHED, MOUNTED = "cloned", "pushed", "mounted"
IMAGE, MOUNTED_IMAGE = "image", "mounted, image"

_GIT_READS = frozenset(
    "blame cat-file cherry diff log ls-tree range-diff rev-list rev-parse shortlog show".split()
)
_GO_READS = {
    "go": frozenset("build fmt list test vet".split()),
    "golangci-lint": frozenset(["run"]),
    **dict.fromkeys(("errcheck", "gosec", "gotestsum", "govulncheck", "staticcheck"), frozenset()),
}
_CURL_READS = re.compile(r"-[fikLsSvI]+|--(?:fail|head|include|location|show-error|silent|verbose)")
_PYTEST = re.compile(r"(?:^|\s)(?:-m|run)\s+pytest(?=\s)")
_RUNS_PYTEST = re.compile(r"py|python[\d.]*w?|uv|poetry|pipenv|coverage")
# An option that names a place to write or a program to run, and a variable, which may hold one.
_MORE_THAN_READS = re.compile(
    r"(?:^|\s)[\"']?(?:-\w*[oO]|-w|--?(?:out|fix|write|no-index|basetemp|junit|vettool|\w*exec"
    r"|\w*profile|\w+file)[\w-]*)(?=[\s=\"':]|$)|[%$!`]"
)
# After a `>`: `> feature/x:a.md` and `> notes.md.` name the place it writes to.
_A_SECOND_NAME = re.compile(r":(?![\\/])|\.(?=[\s\"']|$)")

_CLONES = frozenset(
    "-b --branch --depth --single-branch -q --quiet --recursive --recurse-submodules --no-tags "
    "--filter --progress -v --verbose".split()
)
_PUSHES = frozenset("-u --set-upstream -q --quiet -v --verbose --progress".split())
_CONTAINERS = frozenset(["docker", "podman", "nerdctl", "docker-compose"])

# `x:/y`: Windows opens no name with a lone colon before a separator. `D:/x:y` is a stream of D:/x.
_HOW = "ro|rw|z|Z|U|cached|delegated|consistent|nocopy|r?shared|r?slave|r?private"
_MOUNT = re.compile(
    rf"(?P<name>[A-Za-z]:[\\/][^:]*|(?![A-Za-z]:)[^:]*):/[^:]*(?::(?:{_HOW})(?:,(?:{_HOW}))*)?"
)
# `org/app:1.0`, `ghcr.io/org/app:latest`, `localhost:5000/org/app:1.0`
_IMAGE = re.compile(r"(?P<name>(?:[a-z0-9][\w.-]*(?::\d+)?/)+[a-z0-9][\w.-]*):\w[\w.-]*")
_INSIDE = re.compile(r"\w[\w.-]*/[\w./-]*:\w")
_ENDS_HOW = re.compile(rf":(?:{_HOW})(?:,(?:{_HOW}))*$")
# `docker run --rm org/app:1.0`: an option with nothing behind it that belongs to it.
_ALONE = re.compile(
    r"-[ditP]+|--(?:detach|init|interactive|privileged|publish-all|read-only|rm|tty|no-healthcheck)"
)
_TAG = re.compile(r"-t|--tag")
_REMOTE = re.compile(r"(?P<name>[\w.-]+@[\w.-]+):[\w./~-]+")
_VERSION_AND_PATH = re.compile(r"(?P<name>[\w@][\w./@~^-]*):(?P<path>[\w.][\w./@+#~-]*)")
_SINCE = re.compile(r"[\w@][\w./@~^-]*[\w@~^](?=\.\.\.?$)")
_HOST = re.compile(r"(?P<name>[A-Za-z0-9][\w.-]+):\d{1,5}/[\w./?&%+@~-]*")
_FORMS = {
    VERSIONS: _VERSION_AND_PATH,
    PUSHED: _VERSION_AND_PATH,
    ADDRESS: _HOST,
    CLONED: _REMOTE,
    MOUNTED: _MOUNT,
    IMAGE: _IMAGE,
}
_ALL_BELOW = re.compile(r"(?:^|(?<=[\\/]))\.\.\.$")
# After two colons Windows takes a kind of stream, and the name of each kind starts with a `$`.
_ONE_TEST = re.compile(r"[^:]+::[^:$%!^`{}]+")
_A_TEST = re.compile(r"[^:]+\.py(?:::[^:$%!^`{}]+)+")


def reads(program: str, rest: str) -> str:
    """Which of the forms the command `program` `rest` takes, or "" when it takes none."""
    words = rest.split()
    written = rest.partition(">")[2]
    if program in _CONTAINERS and {"run", "create"} & {*words[:6]}:
        if _A_SECOND_NAME.search(written):
            return ""
        return MOUNTED_IMAGE if _names_images(words, _ALONE) else MOUNTED
    if program in _CONTAINERS and words[:1] in (["build"], ["buildx"]):
        words = rest.replace("--tag=", "--tag ").split()
        plain = not _A_SECOND_NAME.search(written)
        return IMAGE if plain and _names_images(words, _TAG, after=True) else ""
    if not words or _MORE_THAN_READS.search(rest) or _A_SECOND_NAME.search(written):
        return ""
    if program == "git":
        while words[0] in ("-C", "--no-pager") and len(words) > 2:
            words = words[2 if words[0] == "-C" else 1 :]
        options = {w.partition("=")[0] for w in words if w[:1] == "-"}
        if words[0] == "clone" and options <= _CLONES:
            return CLONED
        if words[0] == "push" and options <= _PUSHES:
            return PUSHED
        return VERSIONS if words[0] in _GIT_READS else ""
    if program in _GO_READS:
        does = _GO_READS[program]
        return PACKAGES if (words[0] in does if does else words[0][0] in "-.") else ""
    if program == "curl":
        flags = [w for w in words if w[0] in "-\"'" and w.strip("\"'")[:1] == "-"]
        return ADDRESS if all(_CURL_READS.fullmatch(f) for f in flags) else ""
    if program == "pytest" or _RUNS_PYTEST.fullmatch(program) and _PYTEST.search(rest):
        return TESTS
    return ""


def _names_images(words: list, options: re.Pattern, after=False) -> bool:
    """There is a word like `org/app:1.0`, and each one stands where the program takes an image:
    behind one of these options, or, but for `after`, behind a word that is no option."""
    words = [w.strip("\"'") for w in words]
    found = False
    for before, word in zip(words, words[1:], strict=False):
        if _IMAGE.fullmatch(word):
            if not (options.fullmatch(before) or not after and before[:1] != "-"):
                return False
            found = True
        elif _INSIDE.search(_ENDS_HOW.sub("", word)):
            return False  # `--env-file=conf/a:x`
    return found


def _closed(cwd: str, name: str) -> bool:
    """A name that is there, or one that no command may open wherever it is."""
    parts = re.split(r"[\\/]", name)
    return (
        any(is_secret_path(p) or p.rstrip(". ").lower() in RESERVED_DIRS for p in parts)
        or (len(name) == 1 and name.isalpha())  # `D:src/a.py`, on another drive
        or os.path.lexists(os.path.join(cwd, name))
    )


def form_reason(cwd: str, token: str, takes: str = "") -> Optional[str]:
    """fs.unsafe_name_form for a word of a command that takes this form (reads)."""
    reason = unsafe_name_form(token)
    if reason is None:
        return None
    if "8.3" in reason:  # git's HEAD~1 style refs are not files
        return reason if os.path.exists(os.path.join(cwd, token)) else None
    if os.name != "nt":
        # A colon is an ordinary character there (`try:` inside python3 -c), and only Windows
        # drops a dot at the end (`sed 's|^\\./||'` is no path at all).
        return None
    if _ONE_TEST.fullmatch(token) or takes == TESTS and _A_TEST.fullmatch(token):
        return None
    if takes == MOUNTED_IMAGE:
        takes = IMAGE if _IMAGE.fullmatch(token) else MOUNTED
    form = _FORMS.get(takes)
    said = form and form.fullmatch(token)
    if said and (takes == MOUNTED or not _closed(cwd, said["name"])):
        # What the name and the path are is judged like any other: `main:src/ENV~1`.
        pieces = [p for p in said.groupdict().values() if takes not in (ADDRESS, CLONED, IMAGE)]
        return next((r for p in pieces if (r := form_reason(cwd, p))), None)
    since = _SINCE.match(token) if takes == VERSIONS else None
    return None if since and not _closed(cwd, since.group()) else reason


def folder_of_packages(token: str, takes: str) -> str:
    """The folder that `cmd/...` stands for when the program takes it for all packages below it,
    else `token` as it is."""
    if takes != PACKAGES or not _ALL_BELOW.search(token):
        return token
    return token[:-3].rstrip("\\/") or (os.sep if len(token) > 3 else ".")
