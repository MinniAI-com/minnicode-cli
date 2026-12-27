"""
The turn loop's lifecycle as typed events.

agent.py emits one event per step of a turn: a model step starting and finishing, each tool call
starting and finishing, a steering message delivered, a nudge, a summary, the turn's end. Nothing
subscribes by default, so the terminal is unchanged; tests subscribe to check the loop's order,
and an app's serve protocol is the intended consumer.

Names, counts and timings only: never a prompt, a reply, a tool argument or a result's text.
Emitted from the main thread only.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

_SUBSCRIBERS: list[Callable[[object], None]] = []


@dataclass(frozen=True)
class TurnStarted:
    request_chars: int


@dataclass(frozen=True)
class StepStarted:
    step: int
    model: str


@dataclass(frozen=True)
class StepFinished:
    step: int
    finish_reason: str
    tool_calls: int
    input_tokens: int
    output_tokens: int


@dataclass(frozen=True)
class ReplyKept:
    """The step's reply is in the conversation, before any call in it runs."""

    step: int


@dataclass(frozen=True)
class ToolCallStarted:
    call_id: str
    name: str


@dataclass(frozen=True)
class ToolCallFinished:
    call_id: str
    name: str
    ok: bool
    seconds: float
    result_chars: int


@dataclass(frozen=True)
class SteeringDelivered:
    messages: int


@dataclass(frozen=True)
class Nudged:
    reason: str  # "todos", "tests", "problems", "failures", "repeat", "room", "length", "read",
    # "batch", "todo_alone", "todo_stale",
    # "instructions" (the user's must-hold rules, custom/checks.py)
    # "facts" (once a session: save what was learned about the project, project_facts.py)
    # "save" (the person asked for a save, or the reply claims one, and none worked)
    # "withheld" (a tool nobody could say yes to left the message's tools)
    # "look" (files of an open program changed and the model did not look at its window)
    # "unverified" (files changed and the reply names nothing it left unverified)
    # "open_work" (the reply ends on a list of work it left open, with no question)


@dataclass(frozen=True)
class Evicted:
    why: str  # "pressure": past the summary point, old big results stubbed first
    count: int


@dataclass(frozen=True)
class CompactionStarted:
    where: str  # "between_turns" or "mid_turn"
    background: bool


@dataclass(frozen=True)
class CompactionFinished:
    where: str
    background: bool
    adopted: bool
    before: int
    after: int


@dataclass(frozen=True)
class TurnEnded:
    outcome: str  # "done", "stopped", "interrupted", "cancelled" or "error"
    steps: int
    tool_calls: int
    seconds: float


def subscribe(fn: Callable[[object], None]) -> Callable[[], None]:
    """Call fn(event) for every event from now on. Returns the function that unsubscribes."""
    _SUBSCRIBERS.append(fn)

    def unsubscribe() -> None:
        if fn in _SUBSCRIBERS:
            _SUBSCRIBERS.remove(fn)

    return unsubscribe


def emit(event: object) -> None:
    for fn in list(_SUBSCRIBERS):
        try:
            fn(event)
        except Exception:  # noqa: BLE001 - an observer must never break a turn
            pass
