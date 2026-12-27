"""Changing the folder a terminal session works in, when the person asks.

The working folder decides which project notes, AGENTS.md trust, test command, allowed
commands and auto mode apply, so a move is a new start in that folder that keeps the
conversation: the session ends, the process moves there, and the session starts again as if
`minnicode` had been typed in that folder (__main__), resumed with the same messages. Nothing
of the old folder's settings carries over.

The model's `change_folder` moves at once only when the person's latest message names the
folder; any other move asks for a typed yes that no approval mode answers (safety), so text
read from a file, a page or a tool's output cannot move the session somewhere looser. The
terminal only: an app's sessions are its workspace's projects, and a child agent's folder is
its worktree."""

import os
import re
from typing import Optional

from minni_code.tools.fs import ToolError

_target: Optional[str] = None
_carry_on = False


def check(root: str, path, create: bool = False) -> str:
    """The real folder `path` names, checked like a launch folder, or a ToolError saying why
    not. With `create`, a missing folder whose parent exists is made (after the gate)."""
    from minni_code.core import config
    from minni_code.tools import fs

    raw = str(path or "").strip().strip('"').strip("'")
    if not raw:
        raise ToolError("change_folder needs a path: the folder to work in.")
    full = os.path.expanduser(raw)
    if not os.path.isabs(full):
        full = os.path.join(root, full)
    full = os.path.realpath(full)
    if os.path.exists(full) and not os.path.isdir(full):
        raise ToolError(f"{raw} is a file, not a folder.")
    if not os.path.exists(full):
        if not create:
            missing = fs.missing_dir(raw, full)
            raise ToolError(
                f"{missing} If the person asked to create it, call change_folder with create true."
            )
        if not os.path.isdir(os.path.dirname(full)):
            raise ToolError(f"Cannot create {raw}: the folder it would go in does not exist.")
    if not fs.root_is_allowed(full):
        raise ToolError(fs.refused_root_message(full))
    refused = fs.refused_location(full)
    if refused:
        raise ToolError(f"MinniCode does not work in {raw}: {refused}")
    if os.path.exists(full) and config.is_reparse_point(full):
        raise ToolError(f"{raw} is a link to another folder; name the real folder instead.")
    if os.path.normcase(full) == os.path.normcase(os.path.realpath(root)):
        raise ToolError(f"This session already works in {full}.")
    return full


# What fs.missing_dir and check say to the model alone.
_TO_THE_MODEL = re.compile(
    r" (?:If one is the folder the person meant|Ask the person where it is|"
    r"If the person asked)\b.*",
    re.DOTALL,
)


def for_person(why) -> str:
    """check's reason on the screen: what is wrong, without what the model is told to do."""
    return _TO_THE_MODEL.sub("", str(why))


def _plain(text: str) -> str:
    # Every run of characters that is not a letter, digit, "_" or "-" is one space, on both
    # sides alike: "C:Apps:experimentsoftware", "Experimental Code" and "my.app" all match.
    return " ".join(re.split(r"[^\w-]+", str(text or "").casefold())).strip()


def named_in(target: str, message: str, path_only: bool = False) -> bool:
    """Whether the person's message names this folder: its full path, or its own name (as a
    whole word, case and slashes aside). With `path_only` (the session read a page or an MCP
    result, which could have picked which folder of that name), only the full path counts."""
    said = f" {_plain(message)} "
    if not said.strip():
        return False
    if f" {_plain(target)} " in said:
        return True
    name = _plain(os.path.basename(os.path.normpath(target)))
    return bool(name) and not path_only and f" {name} " in said


def leave() -> None:
    """What the old folder opened in this process, closed before the new start: its notes
    folder (fs.allow_notes) and its MCP servers. The rest (the notes trust gate, the identity,
    the checks, undo, the approval state) start_session sets again for the new folder."""
    from minni_code.mcp import session
    from minni_code.tools import fs

    fs.forget_notes()
    session.reset()


def request(target: str, carry_on: bool = False) -> None:
    """Move to `target` once this turn ends. `carry_on`: the model asked, in the middle of the
    person's request, so the session starts there with a turn that carries it on."""
    global _target, _carry_on
    _target, _carry_on = target, bool(carry_on)


def pending() -> Optional[str]:
    return _target


def take() -> Optional[tuple]:
    """(folder, carry_on) asked for, once: the caller moves there. None when no move waits."""
    global _target, _carry_on
    if _target is None:
        return None
    moved = (_target, _carry_on)
    _target, _carry_on = None, False
    return moved


# What the session carries to the new folder (run_session fills it as it ends): the saved
# session's own fields, so the next start resumes it like `--resume`.
_carried: Optional[dict] = None


def hand_over(session: dict) -> None:
    global _carried
    _carried = session


def carried() -> Optional[dict]:
    global _carried
    session, _carried = _carried, None
    return session


MOVING = (
    "The session moves to {folder} when this step ends and starts again there with this "
    "conversation; that folder's own settings, notes and trust apply. Call no other tool now."
)
# The turn a moved session starts with when the model moved it mid-request, in MinniCode's
# words: the person's request is earlier in the conversation.
MOVED = (
    "(MinniCode note: the session now works in {folder}, as asked. Carry on with the person's "
    "request there; if nothing is left to do, say in one line that you are working there now.)"
)
NOT_RUN = "Not run: the session is moving to {folder}. Call it again once it works there."
