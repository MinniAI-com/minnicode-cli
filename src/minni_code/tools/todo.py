"""
update_todos: a checklist the model keeps for multi-step work, the same
idea as Claude Code's todo list. Purely presentational (printed to the
terminal, echoed back to the model); it never touches files. Kept per
session so /status can show where a long task stands.
"""

import re

from minni_code.tools.fs import ToolError

_STATUSES = ("pending", "in_progress", "done")
# A stand-in word in place of a task ("_todos_placeholder", as Haiku has written).
_STAND_IN = re.compile(r"_*(?:[a-z]+_+)*placeholder_*", re.IGNORECASE)
_MARK = {"pending": "[ ]", "in_progress": "[>]", "done": "[x]"}

# Session-scoped state; reset by clear_todos() when a session starts or /clear runs.
_TODOS: list[dict] = []


# Listeners called after every change (the Desktop app's `todos` event).
_LISTENERS: list = []


def on_change(fn):
    """Call fn() after every change to the list. Returns the function that unsubscribes."""
    _LISTENERS.append(fn)

    def unsubscribe() -> None:
        if fn in _LISTENERS:
            _LISTENERS.remove(fn)

    return unsubscribe


def _notify() -> None:
    for fn in list(_LISTENERS):
        try:
            fn()
        except Exception:  # noqa: BLE001 - an observer must never break a tool call
            pass


def clear_todos() -> None:
    _TODOS.clear()
    _notify()


def current_todos() -> list[dict]:
    return list(_TODOS)


# The list as the current message found it (agent._run_tool_loop sets it). Under the spinner
# the list shows only once this message has changed it, so one left open by an earlier,
# dropped task does not hang under an unrelated message.
# None: no message running, so the whole list shows.
_AT_MESSAGE_START: list[dict] | None = None


def mark_message_start(items: list[dict] | None) -> None:
    global _AT_MESSAGE_START
    _AT_MESSAGE_START = None if items is None else [dict(i) for i in items]


def live_todos() -> list[dict]:
    """The list to show while a message runs: empty while it is the one the message started
    with, untouched."""
    items = current_todos()
    if _AT_MESSAGE_START is not None and items == _AT_MESSAGE_START:
        return []
    return items


def render_todos(items: list[dict] | None = None) -> str:
    items = _TODOS if items is None else items
    if not items:
        return "(no todos)"
    return "\n".join(f"{_MARK[i['status']]} {i['text']}" for i in items)


def update_todos(root: str, items: list) -> str:
    if not isinstance(items, list):
        raise ToolError("items must be a list of {text, status}")
    cleaned = []
    for i, item in enumerate(items, start=1):
        if not isinstance(item, dict) or not str(item.get("text", "")).strip():
            raise ToolError(f"item #{i} needs a non-empty 'text'")
        status = str(item.get("status", "pending")).lower()
        if status not in _STATUSES:
            raise ToolError(f"item #{i}: status must be one of {', '.join(_STATUSES)}")
        text = str(item["text"]).strip()
        if _STAND_IN.fullmatch(text):
            raise ToolError(f"item #{i}: '{text}' is a stand-in word, not a task; write the task")
        # Todo text is rendered into tool results and into the post-compaction summary: one
        # line of plain text, so it can never forge a line of MinniCode's own.
        from minni_code.memory.memorydir import unsafe_text_reason

        reason = unsafe_text_reason(text)
        if reason:
            raise ToolError(f"item #{i}: the text must be one line of plain text and {reason}")
        cleaned.append({"text": text, "status": status})
    _TODOS[:] = cleaned
    _notify()
    done = sum(1 for i in cleaned if i["status"] == "done")
    return f"Todos updated ({done}/{len(cleaned)} done):\n{render_todos(cleaned)}"
