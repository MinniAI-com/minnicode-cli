"""Review memories: `/memory review` in the terminal,
Review memories in Desktop's Settings > Memory. The model reads the person's saved memories and
proposes merges, forgets and rewrites, one at a time, through manage_memory
(tools/memory_manage.py): every change is shown in full and made only on the person's yes. The
model never deletes or rewrites on its own; this only starts a turn that asks.
"""

from __future__ import annotations

COMMAND = "/memory review"

OUTSIDE = (
    "This session read outside text (a web page, an MCP answer or MinniCode's records), so a "
    "memory review waits for a session that has not: /clear starts one."
)
UNWATCHED = "A memory review asks you about each change, so it runs only in a chat you are in."

INSTRUCTION = (
    "Review my saved memories. First call manage_memory with action list. Then look for: two "
    "memories that say the same thing (propose an edit that keeps both facts in one, then a "
    "forget of the other), a memory that contradicts another or looks out of date, and one too "
    "vague to help. Propose each change with manage_memory, one at a time, and say in a "
    "sentence why before each; I answer yes or no to each, and a no is final for this review. "
    "Change nothing else, propose nothing about a standing instruction, and do not save new "
    "memories. If nothing needs changing, say so. End with a short list of what changed."
)


def refusal(auto) -> str:
    """Why a review cannot start in this session, or ""."""
    if getattr(auto, "read_outside", False):
        return OUTSIDE
    if getattr(auto, "one_shot", False) or getattr(auto, "non_interactive", False):
        return UNWATCHED
    return ""
