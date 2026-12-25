"""Whether a tool did what it was asked, said by the code that ran it.

A tool's result is text for the model. Its first word says nothing: `errors/log.py` opens a list
of files, "error: 404" opens a page, and read as failures they ended a turn that was going well
("the last 6 steps all failed"). So a tool that did not do its work raises, or returns a Failure,
and every place that asks (the loop's checks, the screen, compaction, Desktop) reads that.

A message keeps the answer beside its text (FAILED), so it holds through a save and a resume.
It is MinniCode's own note: `sent` takes it out of what goes to a model.
"""

from __future__ import annotations

FAILED = "failed"
TOOL_ERROR = "Tool error: "


class Failure(str):
    """The result of a tool that did not do what it was asked. Any other str is a success. Text
    made from one (joined, cut, cleaned) is a plain str again: `ended` says it anew."""

    __slots__ = ()


def ended(text, failed: bool) -> str:
    """`text` as a tool's result, a Failure when `failed`."""
    return Failure(text) if failed else str(text)


def failed(result) -> bool:
    return isinstance(result, Failure)


def own_words(text: str) -> str:
    """The result of a tool whose every answer is written by MinniCode itself (its settings, its
    memories, its rooms; never a file's, a program's or a server's text): the ones that did not
    work open with TOOL_ERROR."""
    return ended(text, failed(text) or str(text).startswith(TOOL_ERROR))


def message(call_id, result) -> dict:
    """The conversation's message for a tool's result."""
    said = {"role": "tool", "tool_call_id": call_id, "content": str(result)}
    return {**said, FAILED: True} if failed(result) else said


def message_failed(message: dict) -> bool:
    return message.get(FAILED) is True


def sent(messages: list) -> list:
    """The messages as a model's provider may see them: without MinniCode's own note, which some
    refuse as a field they do not know."""
    if not any(FAILED in m for m in messages):
        return messages
    return [{k: v for k, v in m.items() if k != FAILED} for m in messages]
