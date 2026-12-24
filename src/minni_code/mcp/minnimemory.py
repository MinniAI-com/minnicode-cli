"""MinniMemoryMCP as an optional add-on, in one step: /mcp add minnimemory.

It is a separate npm package under its own licence. MinniCode holds none of its files: the
entry runs the published package with npx, like any other MCP server, and nothing is downloaded
until the person adds it and starts it. MinniCode's own memory does not need it.

Its tools write no memory file. `apply` and `undo` hand back a command, which runs through the
usual shell approval. In a project whose AGENTS.md or CLAUDE.md is MinniCode's own memory file,
those two tools are refused (`clash`), so only one of the two ever writes that file.
"""

import os
import re
import shutil
import subprocess

NAME = "minnimemory"
LICENSE_URL = "https://github.com/MinniAI-com/minnimemory-plugin/blob/main/LICENSE"
NODE_URL = "https://nodejs.org/en/download"
NODE_MIN = (18, 3)
NODE_TIMEOUT_S = 10
# The files it compiles. MINNI.md is not one of them.
HOSTS = ("agents.md", "claude.md", "gemini.md")
WRITERS = ("apply", "undo")

ENTRY = {
    "command": "npx",
    "args": ["-y", NAME],
    "description": (
        "MinniMemoryMCP: audits this project's AGENTS.md or CLAUDE.md and splits it into a short "
        "file plus parts read on demand. Call init first, with target . and loaded.files set to "
        "that file's full path. Not for MINNI.md or MinniCode's own memories"
    ),
    "triggers": [NAME, "minnimemorymcp"],
}

NOTE = (
    "MinniMemoryMCP is a separate package from npm, under its own licence. It is free for "
    "personal use. Use at work needs an agreement with Minni AI Corp.\n"
    f"Licence: {LICENSE_URL}\n"
    "It works on a project's AGENTS.md or CLAUDE.md. MinniCode's own memory stays as it is. It "
    "keeps one small record of its own in ~/.claude/minnimemory."
)
NO_NODE = (
    "MinniMemoryMCP needs Node.js 18.3 or later, and {found}. Install it from "
    f"{NODE_URL}, open a new terminal, then type /mcp add minnimemory again. MinniCode works "
    "the same without it."
)
OWN_SETUP = "MinniMemoryMCP has its own setup: ask the user to type /mcp add minnimemory"
CLASH = (
    "{file} is MinniCode's own memory file in this project, so MinniMemoryMCP does not change "
    "it here. MinniCode's memory stays in charge."
)
REMOVED = (
    "Files it already split stay as they are. To put a project's originals back, run "
    "npx -y minnimemory undo in that project."
)

_PACKAGE = re.compile(r"(?:^|[/\\])minnimemory(?:@[^/\\]*)?(?:$|[/\\])", re.IGNORECASE)


def is_it(command: str, args=()) -> bool:
    """Whether a server's command line runs the minnimemory package, by npx, a global install
    or a path to its files."""
    return any(_PACKAGE.search(str(word)) for word in (command or "", *(args or ())))


def node_problem() -> str:
    """Why the package cannot run on this computer, in one line; "" when it can."""
    node = shutil.which("node")
    if not node or not shutil.which("npx"):
        return NO_NODE.format(found="it was not found on this computer")
    try:
        out = subprocess.run(
            [node, "--version"],
            capture_output=True,
            text=True,
            timeout=NODE_TIMEOUT_S,
            stdin=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        ).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return NO_NODE.format(found="the one here did not run")
    version = re.match(r"v(\d+)\.(\d+)", out)
    if version and tuple(map(int, version.groups())) < NODE_MIN:
        return NO_NODE.format(found=f"this computer has {out}")
    return ""


def clash(cfg) -> str:
    """What to say when MinniCode's own memory file here is one the package would rewrite;
    "" when the two never touch the same file."""
    name = os.path.basename(str(getattr(cfg, "memory_file", "") or ""))
    return CLASH.format(file=name) if name.lower() in HOSTS else ""
