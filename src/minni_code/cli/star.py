"""Asking the person to star MinniCode's public repo on GitHub, and /star.

MinniCode only opens the page: the person clicks Star there. It never stars for them, calls GitHub
or sends anything, and since it cannot know whether they starred, no text says it does. Opening
the page, or being given its address where no browser can open, counts as done for good.

When it is asked, in a terminal a person reads: on its own card as a new person's setup ends; once
after the first finished task; then at the start of every 10th session. What was asked is in
star.json in MinniCode's home."""

import json
import os
import sys
from pathlib import Path
from typing import Optional

from minni_code.core import atomic, filelock, interrupt, notices

REPO_URL = "https://github.com/MinniAI-com/minnicode-cli"
EVERY = 10  # sessions

ASK = "MinniCode is open source. Star it on GitHub?"
STAR, SKIP, NEVER = "star", "skip", "never"
ROWS = [(STAR, "Star on GitHub"), (SKIP, "Skip"), (NEVER, "Don't ask again")]
FIRST_ROWS = ROWS[:2]
OPENED = "{url} is open in your browser. Click Star at the top of the page."
ADDRESS = "No browser opened here. Open this address and click Star at the top of the page:\n{url}"
NOT_AGAIN = "Not asked again. /star opens the page any time."


def _path() -> Path:
    from minni_code.core.config import user_home_dir

    return user_home_dir() / "star.json"


def _load() -> Optional[dict]:
    """What was asked so far; {} before anything was. None when the file cannot be read, and then
    nothing is asked: it may hold a "Don't ask again"."""
    try:
        data = json.loads(_path().read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _save(**fields) -> bool:
    """Whether it was kept. A question whose asking cannot be kept is not asked: it would come
    back every time."""
    try:
        with filelock.locked(_path()):
            data = _load()
            if data is None:
                return False
            atomic.write_text(_path(), json.dumps({**data, **fields}, indent=2) + "\n")
    except OSError:
        return False
    return True


def _someone_reads() -> bool:
    """A person at a real terminal: no pipe on either side, not a fleet or run child, not a rig."""
    from minni_code.safety import child_rules

    if child_rules.is_child() or os.environ.get("MINNI_RUN_PARENT"):
        return False
    if os.environ.get(notices.NO_NOTICES_ENV):
        return False
    try:
        return sys.stdin.isatty() and sys.stdout.isatty()
    except (AttributeError, ValueError, OSError):
        return False


def _browser_here() -> bool:
    """False where a browser would open out of the person's sight (another computer, over SSH) or
    inside this terminal (a Linux server's text browser). BROWSER names one that does work, as an
    editor's remote window sets it."""
    if os.environ.get(notices.NO_NOTICES_ENV):
        return False  # tests and rigs never open a window
    if os.environ.get("BROWSER"):
        return True
    if any(os.environ.get(name) for name in ("SSH_CONNECTION", "SSH_CLIENT", "SSH_TTY")):
        return False
    if sys.platform.startswith("linux"):
        return bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))
    return True


def open_page(console) -> None:
    """/star, and the Star on GitHub answer."""
    from minni_code import account

    _save(done="opened")
    text = OPENED if _browser_here() and account._open_browser(REPO_URL) else ADDRESS
    console.print(text.format(url=REPO_URL), markup=False, highlight=False)


def _answer(console, picked) -> None:
    if picked == STAR:
        open_page(console)
    elif picked == NEVER:
        _save(done="never")
        console.print(f"[dim]{NOT_AGAIN}[/dim]")


def mark_new() -> None:
    """MinniCode's home was just made: this person's first start gets the card. Kept in the file,
    so a setup left halfway still ends on it next time."""
    _save(new=True)


def ask_at_first_start(console, choose=None) -> None:
    """The card right after a new person's setup, before the session."""
    data = _load()
    if not data or not data.get("new") or data.get("done") or not _someone_reads():
        return
    if not _save(new=False):
        return
    if choose is None:
        from minni_code.cli import settings

        choose, _ = settings.pick_drivers(console)
    _answer(console, choose(ASK, "", FIRST_ROWS, STAR))


def _task_is_over(state) -> bool:
    """The last message ran to its end and nothing of it is still open: no plan waiting for /go, no
    open step on the todo list, no question back to the person, nothing typed meanwhile."""
    from minni_code.engine import run_blocks
    from minni_code.tools import todo
    from minni_code.workspace import folder_move

    if not state.finished or state.last_plan or folder_move.pending():
        return False
    if any(item.get("status") != "done" for item in todo.current_todos()):
        return False
    if interrupt.WATCHER.queued_count() or interrupt.WATCHER.draft().strip():
        return False
    return not (run_blocks.last_reply(state.messages) or "").rstrip(" \n*_`").endswith("?")


def offer(state, reader, when: str) -> None:
    """The question inside a session: `when` is "start", which also counts the session, or "task",
    after a message was worked on."""
    if not _someone_reads():
        return
    data = _load()
    if data is None or data.get("done"):
        return
    if when == "start":
        count = data.get("sessions")
        count = (count if isinstance(count, int) else 0) + 1
        if not _save(sessions=count) or count % EVERY or not data.get("task_asked"):
            return
    elif data.get("task_asked") or not _task_is_over(state) or not _save(task_asked=True):
        return
    from minni_code.cli.commands import _styled_header

    # A blank line first: after a task it opens right under the reply.
    header = "\n" + _styled_header(state.console, ASK, "").rstrip() + "\n"
    # guard: it opens on its own, so a key meant for the next message is not an answer.
    _answer(state.console, reader.choose(ROWS, default=STAR, header=header, guard=True))
