"""When a conversation is made shorter, for the turn loop (engine/agent.py) and between two messages
(handle_input): old tool results leave first, a summary is written in the background and put in at
a step's end, and a request the model refused as too long is cut and sent again. How a conversation
is shortened is engine/compaction.py."""

from __future__ import annotations

import copy
import json
import sys
import time
from typing import TYPE_CHECKING, Optional

from rich.console import Console
from rich.markup import escape

from minni_code.cli import ui
from minni_code.core import eventlog, events, interrupt
from minni_code.core.config import Config
from minni_code.engine import capture_fields
from minni_code.engine import compaction as compaction_mod
from minni_code.engine.compaction import (
    BackgroundSummary,
    compact,
    compact_mid_turn,
    evict_stale,
    head_length,
    mid_turn_cut_ok,
    splice_mid_turn,
    summarize_mid_turn,
)
from minni_code.engine.turn_record import _accumulate_usage
from minni_code.llm import limits as limits_mod
from minni_code.llm.client import BackendError, MinniClient
from minni_code.memory import ensure_environment, load_system_prompt
from minni_code.memory import loader as memory_loader
from minni_code.tools import todo

if TYPE_CHECKING:
    from minni_code.engine.agent import _LoopState
    from minni_code.engine.session_life import SessionState

# Tools whose run calls the model itself: a background summary never overlaps them
# (delegate_task's helper also swaps the claude provider's conversation, agent docs).
_MODEL_CALLING_TOOLS = frozenset({"delegate_task"})

# Inside one message, stale results and write arguments are stubbed only once the last
# call's context passes EVICT_AT_SHARE of the summary point, and then all at once: every
# round but the newest evict_in_turn_after (default 2). Each stub rewrites an old
# message, which ends the provider's cached prefix there. Stubbing a few old rounds at a
# time (rounds older than 12, four at a time) rewrites history every four calls once a
# message passes 12 rounds, so each of those calls keeps only 50 to 65% of its prefix
# cached; and a summary that keeps its last rounds' whole-file reads word for word fires
# again three rounds later (four summaries in 17 calls, measured on free Nemotron). One big
# drop leaves many cached rounds before the next one, and a summary comes only if stubbing
# was not enough.
EVICT_AT_SHARE = 0.5
# ...and only when stubbing removes at least this share of the conversation: a rewrite
# that saved a 3.7k-character read cost the cache of everything after it.
EVICT_MIN_SAVING = 0.25


def _compact_point(cfg: Config, client) -> int:
    """compact_at_tokens, lowered to fit the model's window when MinniCode knows it
    (llm/limits.py); unchanged when it does not."""
    limits = getattr(client, "limits", None)
    window = limits.window(cfg.provider, cfg.model) if limits is not None else None
    return limits_mod.compact_point(cfg.compact_at_tokens, window, cfg.max_tokens)


def _todo_note() -> str:
    """The live checklist, for a summary to carry: todos live outside the
    conversation, so a summary that drops them leaves the model without its plan."""
    if not todo.current_todos():
        return ""
    # Model-written text appended to a user message after the summary was neutralized.
    rendered = memory_loader.neutralize(todo.render_todos())
    return f"\n\nCurrent todo list (kept by MinniCode, not summarized):\n{rendered}"


def _attach_todos(new_messages: list[dict]) -> None:
    """Append the live todo list to the summary message a compaction just wrote."""
    note = _todo_note()
    i = head_length(new_messages)
    if note and i < len(new_messages) and new_messages[i].get("role") == "user":
        new_messages[i] = {**new_messages[i], "content": new_messages[i]["content"] + note}


def _compact_in_place(
    console: Console,
    cfg: Config,
    client: MinniClient,
    messages: list[dict],
    session_usage: dict,
    stats: Optional[dict],
    loaded: Optional[set] = None,
) -> None:
    """Same compaction _maybe_compact() runs at a normal turn boundary
    (message-count trigger, never forced), called instead at an
    auto-continuation boundary so a long unattended run can't blow past the
    context window between batches. Mutates messages in place (slice
    assignment) since the caller's list identity, not just its contents,
    has to stay the one _run_tool_loop keeps working with."""
    try:
        new_messages, compaction_usage = compact(
            client, messages, provider=cfg.provider, model=cfg.model
        )
    except BackendError as e:
        ui.print_error(console, f"Compaction skipped: {e}")
        return
    except Exception as e:
        # Same guard _maybe_compact's own docstring notes: an unexpected
        # fault here must not kill the loop.
        ui.print_error(console, f"Compaction skipped after an unexpected error: {e}")
        return
    _accumulate_usage(session_usage, compaction_usage)
    if len(new_messages) < len(messages):
        ui.print_compaction(console, len(messages), len(new_messages))
        new_messages[0] = {"role": "system", "content": load_system_prompt(cfg)}
        _attach_todos(new_messages)
        capture_fields.of(stats).replaced(messages, new_messages)
        messages[:] = new_messages
        _after_compaction(messages, cfg, loaded, refresh=False)
        if stats is not None:
            stats["context_tokens"] = 0  # unknown until the next call


def _after_compaction(messages: list[dict], cfg: Config, loaded: Optional[set], refresh: bool):
    """A summary may have swallowed the ENVIRONMENT turn or a delivered OnDemandMemory file:
    put the first back and re-arm the second. Mid-turn
    (refresh=False) a stale ENVIRONMENT turn is left alone, since history there ends on a
    tool result, not on a reply."""
    ensure_environment(messages, cfg, refresh=refresh)
    if loaded is not None:
        memory_loader.sync_delivered(loaded, messages)


def _appends_only(cfg: Config) -> bool:
    """True when the provider's prompt cache holds the whole conversation (the `claude`
    provider resumes one Claude conversation; on an Anthropic key the cache follows the
    conversation, and a rewrite is paid at more than the input price). There an earlier message
    rewritten, by eviction, ends the cached prefix at that message: the next
    step starts a new conversation and writes everything again at the 1-hour cache-write rate
    (one turn-end eviction cost a 12,068-token rewrite, more than 40 cached steps of that
    session). History then only grows; compaction stays the one rewrite. NVIDIA and
    OpenRouter cache the prefix too, so elsewhere stubbing is kept rare:
    _evict_in_turn runs only past half the summary point and only when it saves
    EVICT_MIN_SAVING of the conversation."""
    return getattr(cfg, "provider", None) in ("claude", "anthropic")


# A turn's big tool results are stubbed when the turn ends only once the conversation is this
# large. Below it they stay: stubbed, a 35k-token conversation on a 1.05M-token model began
# each turn with "[elided to save context: read_file track.py ...]", so the model fixed a file
# from 30-line slices or read it again. Above it they are stubbed (on DeepSeek, unstubbed,
# 150 calls carried a 50,000-character result). A higher bar (60,000) let a short session's
# whole-file reads ride on every call for many messages before anything was cleared.
TURN_EVICT_OVER = 40_000
# Inside one message the summary point of a model with a large window is far away (half of
# 600,000), so clearing also starts at this size, in the same one batch.
IN_TURN_EVICT_OVER = 80_000


def _turn_end_evicts(stats: Optional[dict]) -> bool:
    context = (stats or {}).get("context_tokens")
    return not context or context >= TURN_EVICT_OVER  # unknown size: evict


def _preloaded(cfg: Config) -> tuple:
    """MinniCode memory files this provider already holds in its system prompt, so they are
    never delivered again mid-conversation (memory.loader.PRELOADED_ON_CLAUDE)."""
    return memory_loader.PRELOADED_ON_CLAUDE if _appends_only(cfg) else ()


# Mid-message compaction keeps this many of the newest tool rounds verbatim,
# and only runs once a message has at least MID_COMPACT_KEEP_ROUNDS +
# MID_COMPACT_GAP rounds, so a summary plus the kept rounds that still sit
# over the limit cannot trigger a summarization call on every round.
MID_COMPACT_KEEP_ROUNDS = 4
MID_COMPACT_GAP = 3


def _round_starts(messages: list[dict], anchor: dict) -> list[int]:
    """Indexes of the assistant tool-call messages after `anchor` (the turn's
    own user message, or the mid-turn summary that replaced it), found by
    identity so deleted reminder pairs never leave a stale index behind.
    Called at a round boundary, when every one of these has its results."""
    start = 0
    for i in range(len(messages) - 1, -1, -1):
        if messages[i] is anchor:
            start = i
            break
    return [
        i
        for i in range(start + 1, len(messages))
        if messages[i].get("role") == "assistant" and messages[i].get("tool_calls")
    ]


def _trim_context_mid_turn(
    console: Console,
    cfg: Config,
    client: MinniClient,
    messages: list[dict],
    session_usage: dict,
    stats: Optional[dict],
    anchor: dict,
    current_request: str,
    loaded: Optional[set] = None,
    st: Optional["_LoopState"] = None,
) -> dict:
    """Runs after every tool round inside one message, so a long batch cannot
    resend every old result on every call (up to 100 calls a message):
    past half the summary point, big results of all but the newest
    evict_in_turn_after rounds become stubs (_evict_in_turn), and once the
    last call's context still passes compact_at_tokens the older rounds are
    summarized at a round boundary. A summary already started in the
    background while the round's tools ran (_start_background_summary) is
    adopted here instead of making a second call. Returns the anchor to use
    from now on."""
    _evict_in_turn(cfg, client, messages, stats, anchor)

    background = st.background if st is not None else None
    before = len(messages)
    if background is not None:
        # Esc while waiting raises Interrupted; the loop's own guard cancels the summary.
        _wait_for_summary(console, background, "[dim]summarizing earlier steps...[/dim]")
        st.background, cut_msg, st.background_cut = None, st.background_cut, None
        cut = next((i for i, m in enumerate(messages) if m is cut_msg), None)
        try:
            outcome = background.result()
        except Exception as e:  # noqa: BLE001 - never let a summary failure kill a task
            events.emit(events.CompactionFinished("mid_turn", True, False, before, before))
            ui.print_error(console, f"Compaction skipped: {e}")
            return anchor
        if outcome is None or cut is None or not mid_turn_cut_ok(messages, cut):
            events.emit(events.CompactionFinished("mid_turn", True, False, before, before))
            return anchor
        summary, usage = outcome
        _accumulate_usage(session_usage, usage)
        new_messages = splice_mid_turn(messages, cut, summary)
        events.emit(events.CompactionFinished("mid_turn", True, True, before, len(new_messages)))
    else:
        cut = _mid_turn_cut(cfg, client, messages, stats, anchor)
        if cut is None:
            return anchor
        events.emit(events.CompactionStarted("mid_turn", False))
        try:
            new_messages, usage = compact_mid_turn(
                client, messages, cut, current_request, provider=cfg.provider, model=cfg.model
            )
        except BackendError as e:
            events.emit(events.CompactionFinished("mid_turn", False, False, before, before))
            ui.print_error(console, f"Compaction skipped: {e}")
            return anchor
        except Exception as e:  # never let a summary failure kill a running task
            events.emit(events.CompactionFinished("mid_turn", False, False, before, before))
            ui.print_error(console, f"Compaction skipped after an unexpected error: {e}")
            return anchor
        _accumulate_usage(session_usage, usage)
        events.emit(events.CompactionFinished("mid_turn", False, True, before, len(new_messages)))
    if len(new_messages) >= len(messages):
        return anchor
    ui.print_compaction(console, len(messages), len(new_messages))
    new_messages[0] = {"role": "system", "content": load_system_prompt(cfg)}
    _attach_todos(new_messages)
    summary = new_messages[head_length(new_messages)]
    capture_fields.of(stats).replaced(messages, new_messages)
    messages[:] = new_messages
    _after_compaction(messages, cfg, loaded, refresh=False)
    if stats is not None:
        stats["context_tokens"] = 0  # unknown until the next call
    return summary


def _recover_from_overflow(
    console: Console,
    cfg: Config,
    client: MinniClient,
    messages: list[dict],
    session_usage: dict,
    stats: Optional[dict],
    anchor: dict,
    current_request: str,
    loaded: Optional[set] = None,
) -> Optional[dict]:
    """The model refused the request as too long: summarize older history once, forced, so
    the same call can be retried. Inside a message with tool rounds the newest rounds and the
    request are kept verbatim (compact_mid_turn); otherwise earlier turns are summarized.
    Returns the anchor to continue from, or None when nothing could be made smaller."""
    model = cfg.model or limits_mod.default_model(cfg.provider)
    console.print(
        f"[dim](the conversation is too long for {escape(model)}; compacting it and retrying "
        "once)[/dim]"
    )
    rounds = _round_starts(messages, anchor)
    before = len(messages)

    def shrink():
        if len(rounds) >= 2:
            keep = min(MID_COMPACT_KEEP_ROUNDS, len(rounds) - 1)
            return compact_mid_turn(
                client,
                messages,
                rounds[-keep],
                current_request,
                provider=cfg.provider,
                model=cfg.model,
            )
        return compact(client, messages, provider=cfg.provider, model=cfg.model, force=True)

    try:
        # On a worker thread, so Esc can leave a summary call that hangs.
        new_messages, usage = next(interrupt.iterate(lambda: [shrink()]))
    except BackendError as e:
        ui.print_error(console, f"Compaction skipped: {e}")
        return None
    except interrupt.Interrupted:
        raise
    except Exception as e:  # noqa: BLE001 - a summary failure must not kill the turn
        ui.print_error(console, f"Compaction skipped after an unexpected error: {e}")
        return None
    _accumulate_usage(session_usage, usage)
    if len(new_messages) >= before:
        eventlog.record("overflow", "nothing older to summarize", model=model, recovered=False)
        return None
    eventlog.record("overflow", "summarized and retried", model=model, recovered=True)
    ui.print_compaction(console, before, len(new_messages))
    new_messages[0] = {"role": "system", "content": load_system_prompt(cfg)}
    _attach_todos(new_messages)
    capture_fields.of(stats).replaced(messages, new_messages)
    messages[:] = new_messages
    _after_compaction(messages, cfg, loaded, refresh=False)
    if stats is not None:
        stats["context_tokens"] = 0  # unknown until the next call
    if len(rounds) >= 2:
        return messages[head_length(messages)]  # the summary stands in for the request
    return anchor


# The trim alone is enough when it gets the history under this share of the compact point.
TRIM_TARGET_SHARE = 0.6


def _mid_turn_cut(
    cfg: Config, client, messages: list[dict], stats: Optional[dict], anchor: dict
) -> Optional[int]:
    """Where a mid-message summary cuts (the oldest kept round's start), or None when the
    last call's context is under the summary point or the message has too few rounds."""
    context = (stats or {}).get("context_tokens") or 0
    point = _compact_point(cfg, client)
    if not (point and context >= point):
        return None
    rounds = _round_starts(messages, anchor)
    if len(rounds) < MID_COMPACT_KEEP_ROUNDS + MID_COMPACT_GAP:
        return None
    return rounds[-MID_COMPACT_KEEP_ROUNDS]


def _evict_in_turn(
    cfg: Config, client, messages: list[dict], stats: Optional[dict], anchor: dict
) -> int:
    """When the last call's context passed EVICT_AT_SHARE of the summary point, stub the big
    results and write arguments of all but the newest evict_in_turn_after rounds, and scale
    the context estimate by what that removed, so _mid_turn_cut summarizes only when
    stubbing was not enough. Never on a provider that caches the whole conversation."""
    keep = getattr(cfg, "evict_in_turn_after", 0) or 0
    if stats is None or keep <= 0 or _appends_only(cfg):
        return 0
    context = stats.get("context_tokens") or 0
    point = _compact_point(cfg, client) or Config.compact_at_tokens
    if context < min(point * EVICT_AT_SHARE, IN_TURN_EVICT_OVER):
        return 0
    rounds = _round_starts(messages, anchor)
    if len(rounds) <= keep:
        return 0
    before = len(json.dumps(messages, default=str))
    trial = copy.deepcopy(messages)
    if not evict_stale(trial, rounds[-keep], cfg.evict_tool_results_over):
        return 0
    after = len(json.dumps(trial, default=str))
    if before - after < before * EVICT_MIN_SAVING:
        return 0  # not worth ending the cached prefix for
    evicted = evict_stale(messages, rounds[-keep], cfg.evict_tool_results_over)
    stats["context_tokens"] = int(context * after / max(before, 1))
    events.emit(events.Evicted("pressure", evicted))
    return evicted


def _start_background_summary(
    cfg: Config,
    client,
    messages: list[dict],
    stats: Optional[dict],
    anchor: dict,
    current_request: str,
    tool_calls: list[dict],
    st: _LoopState,
) -> None:
    """Right after a model step: when the next boundary would summarize the older rounds, start
    that summary now, while this step's tools run, and adopt it at the boundary
    (_trim_context_mid_turn). Never alongside a tool that calls the model itself."""
    if st.background is not None:
        return
    names = {((tc.get("function") or {}).get("name")) for tc in tool_calls}
    if names & _MODEL_CALLING_TOOLS:
        return
    _evict_in_turn(cfg, client, messages, stats, anchor)
    cut = _mid_turn_cut(cfg, client, messages, stats, anchor)
    if cut is None or not mid_turn_cut_ok(messages, cut):
        return
    snapshot = messages[:cut]  # the list is copied; the worker never sees later appends
    provider, model = cfg.provider, cfg.model
    st.background = BackgroundSummary(
        lambda: summarize_mid_turn(client, snapshot, cut, current_request, provider, model),
        messages,
        head_length(messages),
        cut,
    )
    st.background_cut = messages[cut]
    events.emit(events.CompactionStarted("mid_turn", True))


def _wait_for_summary(
    console: Console, bg: BackgroundSummary, text, deadline: Optional[float] = None
) -> None:
    """Wait for a background summary, a spinner showing why; Esc raises Interrupted. `text`
    may be a callable, read again on every poll (the line counts the seconds). With
    `deadline` (a time.monotonic() value) the wait ends then, done or not."""
    if bg.done():
        return
    status = None
    line = text if callable(text) else (lambda: text)
    if console.is_terminal:
        status = ui.note_status(console, line())
        status.start()
    try:
        while not bg.wait(interrupt.POLL_S):
            interrupt.check()
            if deadline is not None and time.monotonic() >= deadline:
                return
            if status is not None:
                ui.set_note(status, line())
    finally:
        if status is not None:
            status.stop()


def _can_watch_keys(console: Console) -> bool:
    """Esc is watched only in a live terminal session, never for pipes or tests. A remote
    front end (`minnicode serve`) has no keyboard but is always watched: its messages stand in."""
    if interrupt.remote():
        return True
    try:
        return bool(console.is_terminal) and sys.stdin.isatty()
    except (AttributeError, ValueError):
        return False


def _compaction_due(state: SessionState) -> Optional[bool]:
    """None when no summary is due after this turn, else whether it is forced (by size).

    Size-driven: the last call's measured context size against
    compact_at_tokens. A message count would compact short, token-light
    sessions purely because they had many small turns, which the size
    trigger would never ask for."""
    # No measured size (the last call reported no usage, or was stopped): the history's
    # estimated size, never its message count, which would compact a 153-message conversation
    # of about 30k tokens.
    context = state.stats.get("context_tokens") or compaction_mod.estimated_tokens(state.messages)
    point = _compact_point(state.cfg, state.client)
    if not point or context < point:
        return None
    return True


def _trim_target(state: SessionState) -> int:
    """How small the trim must get the history (by its estimate) for no summary to be asked
    for: well under the compact point, so the next message does not compact again at once.
    A measured size also holds what the history's estimate does not (the tool list, the
    provider's own framing), so that difference is taken off first."""
    measured = state.stats.get("context_tokens") or 0
    extra = max(0, measured - compaction_mod.estimated_tokens(state.messages))
    return max(0, int(_compact_point(state.cfg, state.client) * TRIM_TARGET_SHARE) - extra)


def _start_background_compact(state: SessionState) -> None:
    """At a turn's end in an interactive session: when a summary is due, start it in the
    background and give the prompt back at once; _finish_background_compact adopts it before
    the next model call. The conversation
    is idle meanwhile, so no other model call runs alongside it."""
    force = _compaction_due(state)
    if force is None or state.pending_summary is not None:
        return
    client, cfg, snapshot = state.client, state.cfg, list(state.messages)
    target = _trim_target(state)
    state.pending_summary = BackgroundSummary(
        lambda: compact(
            client,
            snapshot,
            provider=cfg.provider,
            model=cfg.model,
            force=force,
            target_tokens=target,
        ),
        state.messages,
        0,
        len(state.messages),
    )
    events.emit(events.CompactionStarted("between_turns", True))


def _finish_background_compact(state: SessionState) -> bool:
    """Before the next model call: wait for the summary started at the last turn's end (Esc
    skips it) and adopt it, unless the history changed meanwhile (an /undo, a /clear, ...),
    in which case it is dropped and the next turn's end decides again. Returns True when a
    summary was adopted."""
    pending, state.pending_summary = state.pending_summary, None
    if pending is None:
        return False
    console = state.console
    before = len(state.messages)
    if not pending.still_matches(state.messages):
        pending.cancel()
        events.emit(events.CompactionFinished("between_turns", True, False, before, before))
        return False
    try:
        with interrupt.watching(_can_watch_keys(console)):
            _wait_for_summary(
                console,
                pending,
                lambda: ui.compaction_status_text(
                    interrupt.WATCHER.running, time.monotonic() - pending.started
                ),
                deadline=pending.started + compaction_mod.SUMMARY_TIMEOUT_S,
            )
        if pending.done():
            outcome = pending.adopt(state.messages)
        else:
            # The summary took too long: the trim, made here with no model call, stands in.
            pending.cancel()
            outcome = (compaction_mod.trimmed(state.messages), None)
            eventlog.record("compaction", "summary timed out; trimmed instead", recovered=True)
    except (KeyboardInterrupt, interrupt.Interrupted):
        pending.cancel()
        events.emit(events.CompactionFinished("between_turns", True, False, before, before))
        console.print(
            "[dim](compaction skipped; the conversation is unchanged and is summarized after a "
            "later turn)[/dim]"
        )
        return False
    except Exception as e:  # noqa: BLE001 - a failed summary never stops the next turn
        events.emit(events.CompactionFinished("between_turns", True, False, before, before))
        ui.print_error(console, f"Compaction skipped: {e}")
        return False
    if outcome is None:
        events.emit(events.CompactionFinished("between_turns", True, False, before, before))
        return False
    new_messages, usage = outcome
    _apply_compaction(state, new_messages, usage, time.monotonic() - pending.started)
    events.emit(events.CompactionFinished("between_turns", True, True, before, len(state.messages)))
    return True


def _apply_compaction(
    state: SessionState, new_messages: list[dict], usage, seconds: Optional[float] = None
) -> None:
    _accumulate_usage(state.session_usage, usage)
    # A trim may keep the count and still shrink the history: compare the list itself.
    if new_messages is not state.messages:
        ui.print_compaction(state.console, len(state.messages), len(new_messages), seconds)
        state.stats["context_tokens"] = 0  # unknown until the next call
        # Re-inject memory and the ENVIRONMENT turn: the summary must never be the
        # only place the standing rules and the project facts survive.
        new_messages[0] = {"role": "system", "content": load_system_prompt(state.cfg)}
        _attach_todos(new_messages)
        _after_compaction(new_messages, state.cfg, state.loaded_nested_memory, refresh=True)
        # The turns the summary took out are gone (capture_fields), counted before the swap.
        capture_fields.of(state.stats).replaced(state.messages, new_messages)
    state.messages = new_messages


def _maybe_compact(state: SessionState) -> None:
    """The summary between turns, in the foreground (a session without a live terminal, and
    the fallback). See _compaction_due for when it runs."""
    force = _compaction_due(state)
    if force is None:
        return
    by_size = force
    console = state.console
    started = time.monotonic()
    target = _trim_target(state)
    try:
        # One model call that can take minutes on a busy provider, after the reply was
        # already shown: a spinner says it is running, and it runs on interrupt.iterate's
        # worker thread so Esc can walk away from the network read. Esc or Ctrl+C skips the
        # summary only, never the whole session.
        with interrupt.watching(_can_watch_keys(console)):
            status = None
            if console.is_terminal:
                status = ui.note_status(
                    console, ui.compaction_status_text(interrupt.WATCHER.running)
                )
                status.start()
            try:
                new_messages, compaction_usage = next(
                    interrupt.iterate(
                        lambda: [
                            compact(
                                state.client,
                                state.messages,
                                provider=state.cfg.provider,
                                model=state.cfg.model,
                                force=bool(by_size),
                                target_tokens=target,
                                timeout=compaction_mod.SUMMARY_TIMEOUT_S,
                            )
                        ]
                    )
                )
            finally:
                if status is not None:
                    status.stop()
    except (KeyboardInterrupt, interrupt.Interrupted):
        console.print(
            "[dim](compaction skipped; the conversation is unchanged and is summarized after a "
            "later turn)[/dim]"
        )
        return
    except BackendError as e:
        ui.print_error(state.console, f"Compaction skipped: {e}")
        return
    except Exception as e:
        # Compaction runs between turns, outside run_turn's guard: an
        # unexpected fault here would end the session.
        ui.print_error(state.console, f"Compaction skipped after an unexpected error: {e}")
        return
    _apply_compaction(state, new_messages, compaction_usage, time.monotonic() - started)
