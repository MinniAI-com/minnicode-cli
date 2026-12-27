"""A saved conversation's messages as the person would know them: what they typed, without what
MinniCode wrote around it, and the title a session gets from its first one. The saved sessions'
list and search (sessions.py), memory capture and an app's transcript read them."""

from __future__ import annotations

import re

from minni_code.cli import ui

SUMMARY = re.compile(r"^\[(\d+) earlier messages summarized")


def user_text(content) -> str:
    """What the person typed in a saved message, without what MinniCode put around it."""
    from minni_code.memory import loader

    if not isinstance(content, str):
        return ""
    from minni_code.engine import agent, attachments

    content = agent.without_stand_in_note(content)  # MinniCode's line, not the person's words
    return attachments.for_display(attachments.strip_note(loader.without_blocks(content)).strip())


def user_title(content, most: int = 60) -> str:
    """The sidebar title of a saved session: its first real user message, cut to 60 characters.
    "" for a message that is not the person's."""
    from minni_code.engine import agent, nudges, session_life
    from minni_code.memory import loader

    if not isinstance(content, str):
        return ""
    if loader.is_environment_turn({"role": "user", "content": content}):
        return ""
    if nudges.is_own_message(content) or SUMMARY.match(content):
        return ""
    if content.startswith(agent.STEER_PREFIX):
        return ""
    # MinniCode's own instructions behind /init, /review and /go are not what the user typed;
    # /plan's is, after its lead-in.
    own = (
        session_life.INIT_INSTRUCTION.split("{")[0],
        session_life.REVIEW_INSTRUCTION,
        session_life.GO_INSTRUCTION,
    )
    if content.startswith(own):
        return ""
    if content.startswith(session_life.PLAN_INSTRUCTION):
        content = content[len(session_life.PLAN_INSTRUCTION) :]
    return " ".join(ui.sanitize(user_text(content)).split())[:most]
