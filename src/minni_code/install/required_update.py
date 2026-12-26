"""A newer release must be installed before MinniCode can be used.

At every launch of an installed release, one bare GET of the latest tag from minniai.com
(selfmanage.latest_tag: no key, only the User-Agent), `CHECK_TIMEOUT_S` at most. A newer tag
runs the same update as `minnicode update`, and the new version starts at once in the same
terminal, with the same arguments: the old version never opens a session. On
Windows a uv install cannot be replaced while it runs, so the new version starts from a side
folder (winuv.update_and_run_here) and the install itself finishes once this window closes.
When the check cannot be made (offline, the service down), MinniCode starts as before:
an offline computer is not locked out. When the update itself fails, the launch stops with the
install line.

Never in a development build (`IS_RELEASE` False), a checkout, a test, a child agent or a run,
`minnicode serve` (an app updates its own engine) or with MINNICODE_NO_NOTICES (rigs).
"""

import os
import sys
from typing import Callable, Optional

from minni_code import IS_RELEASE, __version__
from minni_code.core import child_agent

CHECK_TIMEOUT_S = 3
RUN_CHILD_ENV = "MINNI_RUN_PARENT"
NEEDED = (
    "MinniCode {latest} is out, and this version ({current}) has to update before it can be used."
)
AFTER_UPDATE = "Updated. Run minnicode again to start {latest}."
STARTING = "Updated. Starting MinniCode {latest} here."
# Set in the new version's environment: it never checks again (no loop if the tag still looks
# newer, a cache in between for one).
JUST_UPDATED_ENV = "MINNICODE_JUST_UPDATED"
FAILED = "The update did not finish, so MinniCode will not start. Install the new version with:"


def applies(release: bool = IS_RELEASE, kind: Optional[str] = None) -> bool:
    """Whether this process checks: an installed release, run by a person or a script."""
    if not release or os.environ.get("PYTEST_CURRENT_TEST") or os.environ.get(JUST_UPDATED_ENV):
        return False
    if os.environ.get("MINNICODE_NO_NOTICES"):
        return False
    if child_agent.is_child() or os.environ.get(RUN_CHILD_ENV):
        return False  # the program that started it updates it
    from minni_code.install import selfmanage

    return (kind or selfmanage.install_kind()) != "source"


def newer_release(http=None) -> Optional[str]:
    """The latest tag when it is newer than this MinniCode, else None (None too when the
    check cannot be made: that never stops a launch)."""
    import httpx

    from minni_code.install import selfmanage

    client = http or httpx.Client(timeout=CHECK_TIMEOUT_S)
    try:
        tag = selfmanage.latest_tag(client)
    except Exception:
        return None
    finally:
        if http is None:
            client.close()
    latest, current = selfmanage.parse_tag(tag), selfmanage.parse_tag(__version__)
    return tag if latest and current and latest > current else None


def check_at_launch(
    http=None,
    out: Callable[[str], None] = print,
    update: Optional[Callable[..., int]] = None,
    release: bool = IS_RELEASE,
    kind: Optional[str] = None,
    argv: Optional[list] = None,
    relaunch: Optional[Callable[..., int]] = None,
    run_here: Optional[Callable[..., int]] = None,
) -> Optional[int]:
    """None when this launch carries on; else the exit code it stops with (the new version's
    own, when it ran here)."""
    if not applies(release, kind):
        return None
    tag = newer_release(http)
    if tag is None:
        return None
    from minni_code.install import selfmanage, winuv

    kind = kind or selfmanage.install_kind()
    argv = list(sys.argv[1:] if argv is None else argv)
    latest = tag.rsplit("-v", 1)[-1].lstrip("v")
    out(NEEDED.format(latest=latest, current=__version__))
    if sys.platform == "win32" and kind == "uv":
        return (run_here or winuv.update_and_run_here)(http, latest, out, argv)
    run = update or selfmanage.update
    try:
        code = run(http=http, out=out, app="skip", kind=kind)
    except Exception as e:
        out(f"({e})")
        code = 1
    if code != 0:
        out(FAILED)
        out(f"  {selfmanage.install_line(sys.platform == 'win32')}")
        return code or 1
    return (relaunch or start_new)(kind, latest, argv, out)


def new_environment() -> dict:
    return {**os.environ, JUST_UPDATED_ENV: "1"}


def run_child(command: list, call=None) -> int:
    """Run the new version in this console and wait for it. Ctrl+C reaches every process on a
    console, so this one ignores it meanwhile: the new MinniCode handles it, and this one never
    exits under it and hands the prompt back to the shell mid-session."""
    import signal
    import subprocess

    old = signal.signal(signal.SIGINT, signal.SIG_IGN)
    try:
        return (call or subprocess.call)(command, env=new_environment())
    finally:
        signal.signal(signal.SIGINT, old)


def start_new(kind: str, latest: str, argv: list, out, call=None, execve=None, which=None) -> int:
    """Start the version just installed in this terminal. macOS and Linux replace this process
    (exec), so the terminal is the new MinniCode's; Windows runs it and waits, as it has no
    exec. When the new command cannot be found, the old line asks to run it again."""
    import shutil

    if kind == "exe":
        program = sys.executable  # the swapped-in exe is at the same path
    else:
        program = (which or shutil.which)("minnicode") or str(
            os.path.expanduser("~/.local/bin/minnicode")
        )
    if not os.path.exists(program):
        out(AFTER_UPDATE.format(latest=latest))
        return 0
    out(STARTING.format(latest=latest))
    try:
        sys.stdout.flush()
        if sys.platform == "win32":
            return run_child([program, *argv], call)
        (execve or os.execve)(program, [program, *argv], new_environment())
    except OSError:
        pass
    out(AFTER_UPDATE.format(latest=latest))
    return 0
