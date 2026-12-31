"""What MinniCode says to the model on its own, for the turn loop (engine/agent.py): the nudge that
ends a turn's unfinished work, the hint that rides on a result, the note under the person's message,
and when each is due. Every nudge sent as a user message is a `*_NUDGE` constant of this module, so
is_own_message knows it for MinniCode's own."""

from __future__ import annotations

import json
import os
import re
from functools import lru_cache
from typing import TYPE_CHECKING, Optional

from rich.console import Console
from rich.markup import escape

from minni_code import extensions
from minni_code.cli import ui
from minni_code.core import config as config_module
from minni_code.core import events, tool_records, toolresult
from minni_code.core.config import Config
from minni_code.custom import skills
from minni_code.engine.compact_timing import _appends_only, _preloaded
from minni_code.engine.turn_record import (
    CHANGES_FILES,
    PARALLEL_SAFE_TOOLS,
    REPEAT_REFUSED,
    _accumulate_usage,
    _first_line,
)
from minni_code.mcp import tools as mcp_tools
from minni_code.memory import delivery as memory_delivery
from minni_code.memory import loader as memory_loader
from minni_code.memory import save_check
from minni_code.safety import OUTSIDE_NOT_ASKED, one_shot_flag, was_declined, was_not_asked
from minni_code.tools import TOOL_SCHEMAS, shell, testing, todo

if TYPE_CHECKING:
    from minni_code.engine.agent import _LoopState

REPEAT_NUDGE = "You are repeating the same call. Stop and report what is blocking you."
# In a run nobody watches, a tool whose calls keep needing a yes is not offered again in this
# message (_withhold_refused): told no, a model sent the same command until the run was stopped,
# or reworded it dozens of times.
UNASKED_BEFORE_WITHHELD = 3
WITHHELD_NUDGE = (
    "Nobody is here to say yes to {tool}, so it is off for the rest of this message. If the task "
    "still needs an edit, make that edit. Write no other file. Then say in your reply what you "
    "did and what you could not check."
)

# Rounds in a row with a single read (a PARALLEL_SAFE_TOOLS call or a run_shell) before the
# hint below rides on that round's result: no extra model call, once a message. A DeepSeek
# session made 33 of 33 rounds one call each, every round resending ~37k tokens, though the
# system prompt asks for independent reads in one reply.
ONE_READ_ROUNDS = 3
BATCH_HINT = (
    "\n\n[MinniCode: your last {n} replies each made one read. Put every read, search and "
    "outline that does not depend on another in the same reply, as several tool calls: each "
    "reply resends the whole conversation.]"
)
# A reply whose only call is update_todos, with steps still open: a whole round for a checklist
# tick (on free Nemotron, 6 of 74 rounds). Rides on that result, once a message.
TODO_ALONE_HINT = (
    "\n\n[MinniCode: that reply only updated the checklist. Send update_todos in the same reply "
    "as the next step's tool calls: each reply resends the whole conversation.]"
)

# File changes since the last update_todos, with items open, before the list is shown again
# on that round's result, and how many times a message.
TODO_STALE_EDITS = 3
TODO_STALE_HINTS = 3
TODO_STALE_HINT = (
    "\n\n[MinniCode: {n} file changes since your todo list was last updated, and the user's "
    "screen still shows:\n{todos}\nIn your next reply, call update_todos alongside your next "
    "tool calls: mark each finished item done and the one you are on in_progress.]"
)

# Rounds in a row where every tool call failed: a nudge after FAILURE_NUDGE_AFTER, a stop
# after FAILURE_STOP_AFTER. Without it, a
# stuck model would be noticed only at the 25-call checkpoint, a large share of a free key's day.
FAILURE_NUDGE_AFTER = 3
FAILURE_STOP_AFTER = 6
FAILURE_NUDGE = (
    "Your last {n} rounds of tool calls all failed. Stop repeating the approach: re-read the "
    "latest error, check the path, the arguments or the command, and try a different way (a "
    "smaller step, another tool). If you are blocked, say in one line what blocks you and ask "
    "the user."
)

# The model ended a message with items of the todo list it changed this message still open.
# Sent once a message.
TODO_NUDGE = (
    "Your todo list still has unfinished items:\n{todos}\n"
    "If the user's request needs more work, continue with the next item now. If the user asked "
    "you to stop here, or an item is already done, blocked or no longer needed, call "
    "update_todos to mark it done or remove it, and say why in one line. If you need the "
    "user's answer before going on, ask in one line and stop."
)

PROBLEMS_NUDGE = (
    "VS Code reports these errors in files you changed this turn. Fix them, or say in one line "
    "why they are expected."
)

# A turn can end on the todo list with nothing said to the user.
CLOSING_NUDGE = (
    "You ended without a reply. In a few lines tell the user what you did, what changed "
    "(path:line) and what you checked."
)
TEST_NUDGE = (
    "You changed files but did not run run_tests. Run the tests now and report the result, "
    "or say in one line why they cannot run."
)

# In a live run the track of a game looked wrong; the model made ten edits to
# colour values, restarted the game and said "should now be much more visible" without one look
# at the window. The bug was a rectangle drawn over the road, plain in any picture of it.
LOOK_NUDGE = (
    "You changed files of a program whose window is open (pid {pid}) and did not look at it. "
    "Call look with that pid now and check that the picture shows what you say, or say in one "
    'line that you did not check how it looks. Never write "should now" for something you '
    "can look at."
)

# Haiku on a scratch game project added a see-through ghost kart, drew a frame off
# screen to prove nothing crashed, and reported "How the ghost looks on screen. I did not open a
# window." It had look with a path and the rule for it, and never saved the frame it drew.
LOOK_FILE_NUDGE = (
    "You changed what a program draws and say you did not look at it. You can: draw one frame to "
    "a PNG with the program's own code, off screen, then call look with path to see it. Do that "
    "now, say what the picture shows and delete the picture, or say in one line why no frame "
    "can be drawn."
)
_NOT_LOOKED = re.compile(
    r"\b(?:did not|didn't|have not|haven't|could not|couldn't|cannot|can't|not)\s+"
    r"(?:\w+ (?:or|and|nor) )?"
    r"(?:look(?:ed)?\b|see(?:n)?\b|open(?:ed)? (?:a|the) window"
    r"|check(?:ed)? how|verif(?:y|ied) how)"
    r"|how [^.\n]{0,40}\blooks? on screen"
    r"|\b(?:not by|without) looking\b",
    re.IGNORECASE,
)

# Nemotron 3 Ultra on a scratch game project: its reports listed what it did and
# "All 24 tests pass", and never what it had not checked. It had drawn a warning on the screen
# and never run the drawing code. Haiku ends with that list unasked.
# Asked that in general words, it answered "Not verified: nothing" after changing the colour
# and size of drawn text that no test and no run touched. So the question carries what
# MinniCode itself saw: the files changed, and the commands run since the last change.
UNVERIFIED_NUDGE = (
    "Before this turn ends: you changed {files}. Since your last change you ran: {runs}. Did "
    "one of those runs execute the lines you changed? Add to your report a short list headed "
    "Not verified, with each change that no run executed (drawing code no test calls, a path "
    'no test takes), one line each, no tool call. Write "Not verified: nothing" only if a '
    "run named above executed every line you changed."
)
UNVERIFIED_SHOWN = 6  # files and runs named in the question
RUN_SHOWN_CHARS = 90


def _unverified_question(stats: dict) -> str:
    files = list(dict.fromkeys(stats.get("changed_paths") or []))
    runs = [r[:RUN_SHOWN_CHARS] for r in stats.get("runs_since_edit") or []][-UNVERIFIED_SHOWN:]
    more = f" and {len(files) - UNVERIFIED_SHOWN} more" if len(files) > UNVERIFIED_SHOWN else ""
    return UNVERIFIED_NUDGE.format(
        files=(", ".join(files[:UNVERIFIED_SHOWN]) + more) or "files",
        runs="; ".join(runs) or "nothing",
    )


_NO_CODE = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".log", ".tmp")


def _note_work(stats: dict, name: str, args: dict) -> None:
    """What the question above names: a change's paths, and the runs since the last change."""
    args = args or {}
    if name == "delete_file" and str(args.get("path")).lower().endswith(_NO_CODE):
        return  # a screenshot cleared away: what ran before it still ran the code
    if name in CHANGES_FILES:
        paths = [args.get("path"), args.get("files")]
        paths += [e.get("path") for e in args.get("edits") or [] if e]
        stats.setdefault("changed_paths", []).extend(str(p) for p in paths if p)
        stats["runs_since_edit"] = []
    elif name == "run_tests":
        stats.setdefault("runs_since_edit", []).append("the tests (run_tests)")
    elif name == "run_shell":
        command = " ".join(str(args.get("command") or "").split())
        stats.setdefault("runs_since_edit", []).append(command)
    elif name == "look":
        # A look is a check too: Nemotron 3 Ultra looked at the frame it fixed
        # twice and then listed every drawn line as not verified, since only runs were named.
        seen = args.get("path") or f"the window of pid {args.get('pid')}"
        stats.setdefault("runs_since_edit", []).append(f"look at {seen}")


_SAYS_UNVERIFIED = re.compile(
    r"not (?:been )?(?:verified|verify|checked|check|tested|test|run|looked)"
    r"|(?:did not|didn't|could not|couldn't|have not|haven't) "
    r"(?:verify|check|test|run|look|open|render|see)"
    r"|unverified|untested|unchecked",
    re.IGNORECASE,
)

# A model can run pytest once per test file in one turn (four runs, each with -v).
ONE_TEST_RUN_HINT = (
    "(a second test file run on its own in this message: one run of the whole suite covers "
    "every file, for example python -m pytest -q)"
)
_ONE_TEST_FILE = re.compile(r"(?<![=\w./\\-])([\w./\\-]+\.py)\b")

LENGTH_TOOL_NUDGE = (
    "Your last reply was cut off by the output limit while requesting {tool}, so nothing "
    "ran. Redo it as a smaller step: edit_file or multi_edit instead of rewriting a whole "
    "file, or write a long new file in parts (write_file the first part, then edit_file to "
    "append the rest). Keep any text before the call to one line."
)

LENGTH_CONTINUE = (
    "Your reply was cut off by the output limit. Continue exactly where you stopped, "
    "without repeating anything, and keep it short."
)


# The same for an answer the connection cut (client.CUT), as often as CUT_NUDGES_MAX in a message.
CUT_CALL_NUDGE = (
    "Your last reply broke off while requesting {tool}: the connection ended before it did, so "
    "nothing ran. Redo it as a smaller step: edit_file or multi_edit instead of rewriting a whole "
    "file, or write a long new file in parts."
)
CUT_TEXT_NUDGE = (
    "Your reply broke off: the connection ended before it did. Continue exactly where it stopped, "
    "without repeating anything."
)
CUT_NUDGES_MAX = 3


def loaded_tools(cfg: Config) -> set:
    """The catalogued tools this session has loaded or called, kept on its Config."""
    found = getattr(cfg, "_loaded_tools", None)
    if found is None:
        found = set()
        cfg._loaded_tools = found
    return found


def _can_look(cfg: Config) -> bool:
    """True when look gives this session's model something it can read: the picture, or a
    vision model's description of it (look_handoff.py)."""
    from minni_code.engine import attachments, look_handoff

    if attachments.model_sees_images(cfg.provider, getattr(cfg, "model", None)):
        return True
    return look_handoff.seer_for(cfg) is not None


SWITCHED_BACK_NOTE = (
    "(MinniCode: the switch to {failed} did not work: it refused its first reply ({how}). This "
    "session is back on {model}, which is answering now; say so if the person asked about the "
    "model.)"
)


def is_nudge(content: str) -> bool:
    """One of MinniCode's own prompts to the model (a nudge), sent as a user message: not
    something the person said. Session search, an app's history and the capture fields'
    turn count (capture_fields.live_turns) all leave these out."""
    from minni_code.tools import look

    return (
        content in memory_loader.ALL_REMINDERS
        or content.startswith(look.LOOK_PREFIX)
        or content == REPEAT_NUDGE
        or content.startswith(WITHHELD_NUDGE.partition("{")[0])
        or content == save_check.NUDGE
        or content == TEST_NUDGE
        or content == LENGTH_CONTINUE
        or content == CUT_TEXT_NUDGE
        or content.startswith(CUT_CALL_NUDGE.partition("{")[0])
        or content.startswith(LENGTH_TOOL_NUDGE[:40])
        or content.startswith("Your todo list still has unfinished items:")
        or (content.startswith("Your last ") and "rounds of tool calls all failed" in content)
    )


def is_closing_question(content: str) -> bool:
    """What a message is asked after its answer (agent._drive_tool_loop, `asked_after`): to look
    at what it made, to name what it did not verify, to keep what it learned. The answer to the
    person stands after what these bring."""
    from minni_code.memory import project_facts

    asked = (LOOK_NUDGE, LOOK_FILE_NUDGE, UNVERIFIED_NUDGE, project_facts.NUDGE)
    return content.startswith(tuple(text.partition("{")[0] for text in asked))


# The module's own user-role messages beyond its `*_NUDGE` constants (a format string is
# matched by its text before the first field).
_OWN_NOTES = ("SWITCHED_BACK_NOTE",)
_OWN_MIN_PREFIX = 20


@lru_cache(maxsize=1)  # asked for every message of the conversation, three times a step
def _own_prefixes() -> tuple:
    """The start of every message this module sends as a user message that is not the person's:
    each `*_NUDGE` constant here, _OWN_NOTES, project_facts.NUDGE and save_check.NUDGE. Read
    from the module, so
    a new nudge named the usual way is covered with no list to keep
    (tests/engine/test_capture_fields.py walks them)."""
    from minni_code.memory import project_facts

    texts = [project_facts.NUDGE, save_check.NUDGE]
    for name, value in globals().items():
        if isinstance(value, str) and (name.endswith("_NUDGE") or name in _OWN_NOTES):
            texts.append(value)
    prefixes = []
    for text in texts:
        head = text.split("{", 1)[0]
        prefixes.append(head if len(head) >= _OWN_MIN_PREFIX else text)
    return tuple(prefixes)


def is_own_message(content: str) -> bool:
    """A user-role message that MinniCode wrote, not the person: a nudge (is_nudge), any of
    this module's nudges and notes, or the editor's errors sent back mid-turn. Wider than
    is_nudge, which an app's history and session search use and which stays as it was. The
    user's must-hold rules sent as a nudge (custom/checks.py) are their own words in their own
    file and are not recognised here; capture_fields says what the count is for."""
    return (
        is_nudge(content)
        or content.startswith(_own_prefixes())
        or PROBLEMS_NUDGE.split("{", 1)[0] in content
    )


def _look_due(cfg: Config, stats: Optional[dict], reply: dict) -> bool:
    """True when this message changed files while a program this session started still runs
    with a window, the model can see pictures, and it has not looked since its last edit. Never
    in a one-shot run or a child agent, and never while it waits on the person's answer."""
    from minni_code.safety import child_rules
    from minni_code.tools import look as look_tool

    if not stats or not stats.get("files_changed_this_turn") or stats.get("looked_since_edit"):
        return False
    if shell.ONE_SHOT or child_rules.is_child() or _asks_the_user(reply.get("content")):
        return False
    if not _can_look(cfg):
        return False
    running = shell.background_processes()
    return bool(running) and look_tool.has_window(running[-1]["pid"])


# Haiku on scratch copies of a game project, asked for five things in one commit, ended its
# turn on "Still open: the grid frame, the new tests, the suite run,
# and the commit" and, earlier, on a list headed "Not done", with files changed and nothing
# committed. Nobody had asked it to stop, and the person had to type "carry on" each time.
OPEN_WORK_NUDGE = (
    "You ended on a list of work that is still open, and the person asked for all of it. Carry "
    "on now and finish it. Stop only for something you cannot decide or do yourself, and then "
    "ask one clear question."
)
OPEN_WORK_NUDGES_MAX = 2
_LISTS_OPEN_WORK = re.compile(
    r"^[ >*#-]*(?:still open|not done(?: yet)?|still to do|left to do|remaining(?: work)?)"
    r"[*_]*[ ]*[:.]",
    re.IGNORECASE | re.MULTILINE,
)


def _open_work_due(reply: dict) -> bool:
    """True when the reply itself lists work it left open and puts no question to the person.
    Never in a one-shot run or a child agent."""
    from minni_code.safety import child_rules

    text = reply.get("content")
    if not isinstance(text, str) or shell.ONE_SHOT or child_rules.is_child():
        return False
    return bool(_LISTS_OPEN_WORK.search(text)) and not _asks_the_user(text)


# They show, move or keep files and run none of the lines that were changed.
_RUNS_NONE = shell.READERS | frozenset(
    "awk chmod cmp cp diff git jq less mkdir mv nl printf pwd rm sed sort touch true uniq".split()
)


def _ran_something(stats: dict) -> bool:
    """A test, a look or a command that runs a program came after the last change."""
    for run in stats.get("runs_since_edit") or []:
        started = {shell._first_word(part)[1] for part in shell._SEGMENT_SPLIT.split(run)}
        if started - _RUNS_NONE - {""}:
            return True
    return False


def _unverified_due(stats: Optional[dict], reply: dict) -> bool:
    """True when this message changed files, ran nothing after that (the question is one more
    request, and a free key has 50 a day), and its reply names nothing it left unverified.
    Never in a one-shot run or a child agent, and never while it waits on the person."""
    from minni_code.safety import child_rules

    if not stats or not stats.get("files_changed_this_turn") or _ran_something(stats):
        return False
    text = reply.get("content")
    if shell.ONE_SHOT or child_rules.is_child() or _asks_the_user(text):
        return False
    return isinstance(text, str) and bool(text.strip()) and not _SAYS_UNVERIFIED.search(text)


def _one_file_test_run(stats: Optional[dict], name: Optional[str], args: Optional[dict]) -> bool:
    """True for the first run_shell of a message that runs pytest on one named file after
    another file was run that way: a sweep file by file. The same file again is not one."""
    if stats is None or name != "run_shell":
        return False
    command = str((args or {}).get("command") or "").split("&&")[-1]
    found = _ONE_TEST_FILE.findall(command) if testing._is_pytest_command(command) else []
    if len(found) != 1:
        return False
    seen = stats.setdefault("one_test_files", [])
    if found[0] in seen:
        return False
    seen.append(found[0])
    return len(seen) == 2


def _look_at_a_frame_due(cfg: Config, stats: Optional[dict], reply: dict) -> bool:
    """True when this message changed files, no window of this session is open to look at, and
    the reply itself says the model did not look at what it made. Same exclusions as _look_due."""
    from minni_code.safety import child_rules
    from minni_code.tools import look as look_tool

    if not stats or not stats.get("files_changed_this_turn") or stats.get("looked_since_edit"):
        return False
    text = reply.get("content")
    if shell.ONE_SHOT or child_rules.is_child() or _asks_the_user(text):
        return False
    if not isinstance(text, str) or not _NOT_LOOKED.search(text):
        return False
    if not _can_look(cfg):
        return False
    running = shell.background_processes()
    return not (running and look_tool.has_window(running[-1]["pid"]))


def thinks(cfg, st: _LoopState) -> bool:
    """Whether this step's call asks the model to think (the `thinking` setting): always when
    on; when auto, the first step of a message, where the work is planned, and the step after a
    round whose tools all failed, where the next try is chosen."""
    choice = getattr(cfg, "thinking", "off")
    if choice == "on":
        return True
    return choice == "auto" and (st.steps <= 1 or st.failure_streak > 0)


def _batch_hint(messages: list[dict], st: _LoopState, tool_calls: list[dict]) -> None:
    """After ONE_READ_ROUNDS rounds in a row of a single read, BATCH_HINT is added to that
    round's result, once a message. Riding on the result costs no model call; a nudge
    message would cost one."""
    names = [((tc.get("function") or {}).get("name")) for tc in tool_calls]
    one_read = len(names) == 1 and (names[0] in PARALLEL_SAFE_TOOLS or names[0] == "run_shell")
    st.one_read_rounds = st.one_read_rounds + 1 if one_read else 0
    if st.batch_hinted or st.one_read_rounds < ONE_READ_ROUNDS:
        return
    last = messages[-1] if messages else {}
    if last.get("role") != "tool" or not isinstance(last.get("content"), str):
        return
    st.batch_hinted = True
    last["content"] += BATCH_HINT.format(n=st.one_read_rounds)
    events.emit(events.Nudged("batch"))


def _todo_alone_hint(messages: list[dict], st: _LoopState, tool_calls: list[dict]) -> None:
    """A reply that only called update_todos while steps are still open gets TODO_ALONE_HINT
    on its result, once a message. Closing the list (every step done) is left alone."""
    names = {((tc.get("function") or {}).get("name")) for tc in tool_calls}
    if st.todo_alone_hinted or names != {"update_todos"}:
        return
    if all(i.get("status") == "done" for i in todo.current_todos()):
        return
    last = messages[-1] if messages else {}
    if last.get("role") != "tool" or not isinstance(last.get("content"), str):
        return
    if toolresult.message_failed(last):
        return
    st.todo_alone_hinted = True
    last["content"] += TODO_ALONE_HINT
    events.emit(events.Nudged("todo_alone"))


def _stale_todo_hint(messages: list[dict], st: _LoopState, stats: Optional[dict]) -> None:
    """After TODO_STALE_EDITS file changes with no update_todos while items are open, the
    round's result gets TODO_STALE_HINT with the list as it stands, at most TODO_STALE_HINTS
    times a message. Without it a model can make 12 edits and then tick 5 of 6 items at once,
    while the list on the person's screen says nothing was done."""
    if stats is None or stats.get("edits_since_todos", 0) < TODO_STALE_EDITS:
        return
    if st.stale_todo_hints >= TODO_STALE_HINTS:
        return
    items = todo.current_todos()
    if not items or all(i.get("status") == "done" for i in items):
        return
    last = messages[-1] if messages else {}
    if last.get("role") != "tool" or not isinstance(last.get("content"), str):
        return
    st.stale_todo_hints += 1
    last["content"] += TODO_STALE_HINT.format(
        n=stats["edits_since_todos"], todos=memory_loader.neutralize(todo.render_todos())
    )
    stats["edits_since_todos"] = 0
    events.emit(events.Nudged("todo_stale"))


def _stop(console: Console, st: _LoopState, reason: str) -> None:
    """MinniCode ends this turn before the model did: the reason on screen, and kept for the
    JSON output ("stopped")."""
    st.stopped = reason
    ui.print_error(console, reason)


def _go_on() -> str:
    """The end of a stop's reason: what the person can do next, where there is a next message."""
    return "" if shell.ONE_SHOT else " Send another message to go on. The conversation is kept."


def _error_for_a_person(result) -> str:
    """The error of a failed call as one sentence: without MinniCode's own wrapper, and without
    the advice to the model that follows it."""
    text = _first_line(result, 400)
    before = REPEAT_REFUSED.partition("{error}")[0]
    if text.startswith(before):
        text = text[len(before) :]
    text = re.sub(r"^Tool error: ", "", text)
    return _first_line(re.split(r"(?<=[.!?])\s|;", text, maxsplit=1)[0], 200).rstrip(".") + "."


def _why_repeated(messages: list[dict], st: _LoopState) -> str:
    """Why the repeated-call rule ended the turn, in the words of the transcript: the step, how
    often it was asked for, and what came back."""
    calls = st.batch_call_signatures
    name, raw = calls[-1]
    times = 0
    while times < len(calls) and calls[-1 - times] == calls[-1]:
        times += 1
    if times < 3:
        return "Stopped: the model kept going round the same few steps and got no further."
    try:
        args = json.loads(raw)
    except (TypeError, ValueError):
        args = {}
    step = ui.tool_label(str(name or "a tool"), args)
    last = next((m for m in reversed(messages) if m.get("role") == "tool"), {})
    answer = last.get("content")
    said = f"Stopped: the model asked {times} times in a row for the same step, {step}."
    if was_not_asked(answer):
        flag = one_shot_flag(str(name or ""), args, outside=answer == OUTSIDE_NOT_ASKED)
        how = f" Add {flag} to allow it." if flag else ""
        return f"{said} This run may not do that without your yes, and it cannot ask.{how}"
    if was_declined(answer):
        return f"{said} You said no to it."
    if toolresult.message_failed(last):
        return f"{said} It failed each time: {_error_for_a_person(answer)}"
    return f"{said} It got the same answer each time."


def _nudge_or_stop_repeat(console: Console, messages: list[dict], st: _LoopState) -> bool:
    """A repeated call gets one nudge per message; a second repeat stops the
    loop. Returns True when the loop should stop."""
    if not st.repeat_nudged:
        st.repeat_nudged = True
        messages.append({"role": "user", "content": REPEAT_NUDGE})
        events.emit(events.Nudged("repeat"))
        console.print("[dim](repeated tool call detected -- nudging the model)[/dim]")
        return False
    _stop(console, st, _why_repeated(messages, st) + _go_on())
    return True


def _withhold_refused(
    console: Console, messages: list[dict], st: _LoopState, round_start: int, tool_calls: list
) -> bool:
    """After a round: a tool refused UNASKED_BEFORE_WITHHELD times in a row because nobody was
    there to ask leaves this message's tools, and the model is told once to finish without it.
    The approval rules stay as they are: a call sent anyway is refused as before."""
    names = {tc.get("id"): (tc.get("function") or {}).get("name") for tc in tool_calls}
    off = []
    for m in messages[round_start:]:
        name = names.get(m.get("tool_call_id")) if m.get("role") == "tool" else None
        if not name:
            continue
        st.unasked[name] = st.unasked.get(name, 0) + 1 if was_not_asked(m.get("content")) else 0
        if st.unasked[name] >= UNASKED_BEFORE_WITHHELD and name not in st.withheld:
            st.withheld.add(name)
            off.append(name)
    if not off:
        return False
    tool = " or ".join(off)
    messages.append({"role": "user", "content": WITHHELD_NUDGE.format(tool=tool)})
    events.emit(events.Nudged("withheld"))
    console.print(f"[dim](nobody can say yes to {escape(tool)} here -- finishing without it)[/dim]")
    return True


def _check_failure_streak(
    console: Console, messages: list[dict], st: _LoopState, round_start: int
) -> Optional[bool]:
    """After a round: count it toward the failure streak (every result failed) or reset it.
    Returns True to stop the message, False when a nudge was added, None otherwise."""
    results = [m for m in messages[round_start:] if m.get("role") == "tool"]
    if results and all(toolresult.message_failed(m) for m in results):
        st.failure_streak += 1
    else:
        st.failure_streak = 0
        return None
    if st.failure_nudged and st.failure_streak >= FAILURE_STOP_AFTER:
        last = _error_for_a_person(results[-1].get("content") or "")
        _stop(
            console,
            st,
            f"Stopped: the last {st.failure_streak} steps all failed. The last error: "
            f"{last}{_go_on()}",
        )
        return True
    if not st.failure_nudged and st.failure_streak >= FAILURE_NUDGE_AFTER:
        st.failure_nudged = True
        messages.append({"role": "user", "content": FAILURE_NUDGE.format(n=st.failure_streak)})
        console.print("[dim](several failed tool calls in a row -- nudging the model)[/dim]")
        events.emit(events.Nudged("failures"))
        return False
    return None


ASK_TAIL_LINES = 6
_PUTS_A_CHOICE = re.compile(
    r"\b(?:which (?:do|would|should|one)|do you want|would you like|should I|shall I|"
    r"want me to|your call|[A-Z1-9] or [A-Z1-9]\b)",
    re.IGNORECASE,
)


def _asks_the_user(text: Optional[str]) -> bool:
    """Whether a reply ends by asking the user something: its last non-empty line ends in '?'
    (markdown emphasis around it ignored), or one of its last few lines puts a choice to the
    person. A reply such as "Which do you want, A or B?" followed by one more paragraph is
    waiting on the person, and gets no end-of-turn requests."""
    lines = [ln.strip().rstrip("*_` ") for ln in str(text or "").splitlines() if ln.strip()]
    if not lines:
        return False
    if lines[-1].endswith("?"):
        return True
    return any(ln.endswith("?") and _PUTS_A_CHOICE.search(ln) for ln in lines[-ASK_TAIL_LINES:])


# A small local model often ends a reply asking the user for code it can read itself, or
# saying what it will do next without doing it. Measured on qwen2.5-coder 7b in a
# real terminal ("The add function in app.py is wrong. Fix it."): 2 of 3 runs answered
# "Please provide the relevant code snippet" with no tool call; nudged, it read the file and
# then ended on "I'll fix this". Local only, at most READ_NUDGES_MAX a message.
_ASKS_FOR_CODE = re.compile(
    r"\b(?:provide|paste|share|send|show)\b[^.?!\n]{0,60}\b(?:code|snippet|file|path|"
    r"contents?|function)\b",
    re.IGNORECASE,
)
_ANNOUNCES_A_STEP = re.compile(
    r"\b(?:I'll|I will|I'm going to|I am going to|I need to|let me|let's)\s+(?:now\s+)?"
    r"(?:need to\s+)?(?:read|see|look at|check|open|review|fix|update|edit|change|correct|"
    r"modify|write|create|add|run|test|apply|make)\b"
    r"|\b(?:start|begin)\s+by\s+\w+ing\b",
    re.IGNORECASE,
)
READ_NUDGES_MAX = 3
READ_IT_YOURSELF_NUDGE = (
    "You have tools: do not ask the user for code, file contents or paths, and do not stop at "
    "saying what you will do. Do it now with your tools (read_file, list_dir, search_files, "
    "edit_file, write_file, run_shell), then carry on with the user's request until it is done."
)


# Blank padding and a stand-in tag where a tool call belonged. Haiku through MinniCode on a
# scratch game project: "I'll start by mapping the game and finding the current item
# code." then 250 spaces and "<br>", no tool call, and the turn ended with nothing done.
_STAND_IN_TAIL = re.compile(r"(?:\s|<br\s*/?>|</?[a-z_]{1,16}>)+$", re.IGNORECASE)
ANNOUNCE_ONLY_CHARS = 400


def _stops_short(text: str) -> bool:
    """A reply that asks for code, or whose last lines announce a step it did not take."""
    tail = _STAND_IN_TAIL.sub("", text)[-300:]
    return bool(_ASKS_FOR_CODE.search(text) or _ANNOUNCES_A_STEP.search(tail))


def _only_announces(text: str) -> bool:
    """A short reply that is nothing but the announcement of a step, with no question to the
    person: the model meant to call a tool and wrote none."""
    said = _STAND_IN_TAIL.sub("", str(text or ""))
    if not said or len(said) > ANNOUNCE_ONLY_CHARS or _asks_the_user(said):
        return False
    return bool(_ANNOUNCES_A_STEP.search(said))


def _read_it_yourself_nudge(
    console: Console, cfg: Config, messages: list[dict], st: _LoopState, reply: dict
) -> bool:
    """At most READ_NUDGES_MAX a message. A local model: the reply ran no tool and asks for
    code or announces a step. The claude provider, whose tools go as text: the reply is only a
    short announcement. Never on a message that is only a rule: "Understood, I'll use tabs" is
    the whole answer to it. Returns True when the nudge was added (the loop goes on)."""
    if st.read_nudges >= READ_NUDGES_MAX or st.only_rules:
        return False
    text = str(reply.get("content") or "")
    if cfg.provider == "local":
        short = _stops_short(text)
    else:
        short = cfg.provider == "claude" and _only_announces(text)
    if not short:
        return False
    st.read_nudges += 1
    st.show_reply()
    messages.append({"role": "user", "content": READ_IT_YOURSELF_NUDGE})
    console.print("[dim](the model stopped before doing the work -- nudging it)[/dim]")
    events.emit(events.Nudged("read"))
    return True


# How long the text before a closing update_todos must be to count as the answer
# (claudecli.CLOSING_MIN, the same rule for text after the call).
CLOSING_MIN = 80


def _answered_then_closed_todos(msg: dict, calls: list, messages: list, since: int) -> bool:
    """The message gave its answer and then only closed the todo list: every call is
    update_todos, it worked, and every item is now done. Another model call would only say "All
    four steps are done" again, a full round trip each time."""
    if not calls or any((c.get("function") or {}).get("name") != "update_todos" for c in calls):
        return False
    if len((msg.get("content") or "").strip()) < CLOSING_MIN:
        return False
    results = [m for m in messages[since + 1 :] if m.get("role") == "tool"]
    if not results or any(toolresult.message_failed(m) for m in results):
        return False
    items = todo.current_todos()
    return bool(items) and all(i.get("status") == "done" for i in items)


# MinniCode's own questions at the end of a turn (what was not verified, what to keep about
# the project) are asked aside: the system prompt, a short record of the turn, and the
# question. Asked with the whole conversation behind them, in a measured 8-call session the
# last 3 calls were 136,474 of 320,882 input tokens for 722 tokens of answer. The question and
# its answer still join the conversation, as a few lines. On the person's own `claude`
# sign-in the conversation is one resumed, cached session, so there the question is asked in
# it.
FOLLOW_UP_DIGEST_CHARS = 8_000
FOLLOW_UP_REQUEST_CHARS = 1_500
FOLLOW_UP_HEAD = (
    "Below is a short record of the turn you just finished in a longer conversation: the "
    "request, your tool calls with their arguments cut short, the start of each result, and "
    "your final answer. Answer the question under it from this record."
)


def _turn_digest(messages: list[dict], turn_from: int, limit: int = FOLLOW_UP_DIGEST_CHARS) -> str:
    """This turn in a few thousand characters: the request whole (up to a cap), then the calls,
    the start of each result and the model's own text, the end of the turn kept when it is
    too long."""
    lines = []
    for m in messages[max(turn_from - 1, 0) :]:
        content = m.get("content")
        content = content if isinstance(content, str) else ""
        role = m.get("role")
        if role == "user":
            lines.append("REQUEST: " + content[:FOLLOW_UP_REQUEST_CHARS])
        elif role == "assistant":
            if content.strip():
                lines.append("YOU SAID: " + content[:FOLLOW_UP_REQUEST_CHARS])
            for tc in m.get("tool_calls") or []:
                fn = tc.get("function") or {}
                lines.append(f"YOU CALLED {fn.get('name')}: {str(fn.get('arguments'))[:600]}")
        elif role == "tool":
            lines.append("RESULT: " + content[:400])
    text = "\n".join(lines)
    if len(text) <= limit:
        return text
    head = text[:FOLLOW_UP_REQUEST_CHARS]
    return head + "\n(...the middle of the turn is left out...)\n" + text[-(limit - len(head)) :]


def _asked_aside(
    cfg: Config,
    client,
    messages: list[dict],
    turn_from: int,
    question: str,
    session_usage: Optional[dict] = None,
    tools: Optional[list] = None,
) -> Optional[dict]:
    """The model's reply to one of MinniCode's end-of-turn questions, asked with a record of
    the turn instead of the whole conversation, or None when it cannot be asked that way (the
    `claude` sign-in, a client with no plain turn, a failed call): the caller then asks in
    the conversation, as before."""
    turn = getattr(client, "turn", None)
    if turn is None or _appends_only(cfg):
        return None
    request = [m for m in messages[:1] if m.get("role") == "system"]
    record = _turn_digest(messages, turn_from)
    request.append({"role": "user", "content": f"{FOLLOW_UP_HEAD}\n\n{record}\n\n{question}"})
    try:
        body = turn(
            request,
            tools=tools,
            provider=cfg.provider,
            model=cfg.model,
            max_tokens=cfg.max_tokens,
        )
    except Exception:  # noqa: BLE001 - any failure: ask in the conversation instead
        return None
    reply = body.get("message") if isinstance(body, dict) else None
    if not isinstance(reply, dict):
        return None
    _accumulate_usage(session_usage, body.get("usage"))
    return reply


def _nothing_saved(st: _LoopState, stats: Optional[dict], reply: str) -> bool:
    """The person asked for something to be remembered, or the reply says it was, and no save
    worked in this turn. The tools' own results say so, never the reply."""
    if stats is None or save_check.SAVED in save_check.outcomes(stats):
        return False
    if save_check.asks_about_saving(reply):
        return False  # the save waits on the person's answer
    return st.asked_to_save or save_check.claims_a_save(reply, st.preference)


def _say_not_saved(console: Console, st: _LoopState, stats: Optional[dict], reply: dict) -> None:
    """One line for the person when the turn ends with nothing saved after all, whatever the
    reply says."""
    from minni_code.safety import child_rules

    if st.not_saved_said or child_rules.is_child():
        return
    asked_in_vain = st.save_nudged and save_check.SAVED not in save_check.outcomes(stats)
    if not (asked_in_vain or _nothing_saved(st, stats, str(reply.get("content") or ""))):
        return
    st.not_saved_said = True
    more = "" if shell.ONE_SHOT or ui.is_app(console) else f" {save_check.SAVE_IT_YOURSELF}"
    console.print(f"[yellow]{save_check.NOT_SAVED}{more}[/yellow]")


def _todo_nudge(console: Console, messages: list[dict], st: _LoopState, reply: dict) -> bool:
    """Once a message: the model ended it while items of a todo list it changed this message
    are still open. Returns True when the nudge was added (the loop goes on)."""
    if st.todo_nudged:
        return False
    from minni_code.safety import child_rules

    if shell.ONE_SHOT and not child_rules.is_child():
        # `minnicode -p`: nobody is there to answer, and the nudge was most of the extra calls
        # in one-shot runs (measured A/B). A child agent keeps it: its parent reads the list.
        return False
    items = todo.current_todos()
    if not items or items == st.todos_at_start:
        return False  # no list, or a list this message never touched
    if all(i.get("status") == "done" for i in items):
        return False
    if _asks_the_user(reply.get("content")):
        return False  # waiting on the user's answer: a nudge would only hear that again
    if [i.get("status") for i in items] == ["done"] * (len(items) - 1) + ["in_progress"]:
        # Only the last step is open and the answer is here: the answer ends it. Asking for one
        # more update_todos was a model call of its own in 2 of 4 app builds.
        todo.update_todos("", [{**i, "status": "done"} for i in items])
        return False
    st.todo_nudged = True
    st.show_reply()
    messages.append({"role": "user", "content": TODO_NUDGE.format(todos=todo.render_todos())})
    console.print("[dim](unfinished todos -- asking the model to finish or update them)[/dim]")
    events.emit(events.Nudged("todos"))
    return True


# "I always want short replies with no bullet points." got "Understood." and nothing saved,
# on Nemotron; the rule in AlwaysOnMemory alone is not enough. A
# message that reads like a lasting preference carries this note, so the model saves it before
# it replies; whether it is one stays the model's call.
_PREFERENCE = re.compile(
    r"\b(from now on|going forward|in (?:the )?future|remember (?:that|this|to)|"
    r"my preference|i(?: would|'d)? (?:prefer|rather)|"
    r"i (?:always|never|usually) (?:want|like|use|prefer|need)|"
    r"(?:please )?(?:always|never) (?:use|add|write|reply|answer|give|keep|put|run|make|"
    r"include|do|ask|commit|explain)|don'?t ever|do not ever|stop (?:using|adding|writing))\b",
    re.IGNORECASE,
)
PREFERENCE_NOTE = (
    "\n\n[MinniCode note, not from the user: this message reads like a lasting preference or "
    "correction. If it is a rule for how you work (always, never, from now on), keep it with "
    "save_instruction; a change to a setting or to MinniCode itself, with customize; a fact "
    "about the user, with save_memory in scope user. Then reply.]"
)


SELF_TOOLS = tool_records.doing(tool_records.CUSTOMIZES)
# A request to change MinniCode itself or one of its settings (without the note, "change
# your tone to be very terse" got "Understood." and no change; "compact at 90000 tokens" got an
# explanation of the setting).
_SELF_CHANGE = re.compile(
    r"\b(your (?:tone|style|voice|identity|personality|settings?|discipline|rules|"
    r"instructions|defaults?)|change (?:your|how you)|(?:turn|switch) (?:off|on) (?:your|the "
    r"web|web|shell|auto|fetch|search)|(?:save|add|make|create|write) (?:a|my|me a) "
    r"(?:skill|hook|model profile)\b|compact (?:the conversation|at)|discipline profile|"
    r"(?:turn|switch) (?:on|off) auto ?mode|tools?_off)",
    re.IGNORECASE,
)
SELF_CHANGE_NOTE = (
    "\n\n[MinniCode note, not from the user: this message may ask to change MinniCode itself or "
    "one of its settings. If it does, make the change with customize (or save_instruction for "
    "a rule), scope user unless they said this project, and say it is done only after the "
    "tool's result says so.]"
)


def asks_to_change_minnicode(text: str) -> bool:
    return bool(_SELF_CHANGE.search(text or ""))


_UNDO_ASK = re.compile(r"\b(?:undo|put (?:it|that) back|revert)\b", re.IGNORECASE)
_CHANGE_WORD = re.compile(
    r"\b(?:set|change|turn|switch|make|use|enable|disable|raise|lower|increase|decrease|reset|"
    r"put|update|add|remove|drop|bump|cut)\b",
    re.IGNORECASE,
)


def asks_for_a_change(text: str) -> bool:
    """Whether the user's own message asks to change MinniCode: a self-change, a preference, an
    undo, or a setting or tool named by its key with a word that changes it
    (safety.not_from_user)."""
    text = text or ""
    if asks_to_change_minnicode(text) or looks_like_preference(text) or _UNDO_ASK.search(text):
        return True
    from minni_code.custom import changes as custom_changes

    # A setting or tool named with a word that changes it ("set compact_at_tokens to 90000",
    # "turn off web_search"); naming one alone ("what is compact_at_tokens?") asks for nothing.
    if not _CHANGE_WORD.search(text):
        return False
    words = set(re.findall(r"[a-z_]+", text.lower()))
    tools = {t["function"]["name"] for t in TOOL_SCHEMAS if "_" in t["function"]["name"]}
    return bool(words & (set(custom_changes.setting_names()) | tools))


def looks_like_preference(text: str) -> bool:
    return bool(_PREFERENCE.search(text or ""))


def _user_content(
    console: Console, cfg: Config, text: str, loaded: Optional[set], skill=None
) -> str:
    """A message from the user as it goes into the history: its text, quoted where it looks
    like one of MinniCode's fences (a pasted file, a /review diff), so the only fences in a
    user message are the ones appended here and sync_delivered can trust them; then the
    OnDemandMemory, project memory, MCP tool lists and skills its words call for."""
    content = memory_loader.neutralize(text)
    agents, _own = extensions.current().split_messages([text])
    if agents:
        # A question that wakes an on-call agent is a new turn, not steering, and the same rule
        # holds: another agent's words are not the user's and fire no memory or skill.
        return memory_loader.neutralize(agents)
    if loaded is None:
        return content
    extra, names = memory_loader.for_message(text, loaded, _preloaded(cfg))
    if names:
        content += extra  # quietly, as after a tool
    self_change = asks_to_change_minnicode(text)
    if "minnicode.md" in names or self_change or looks_like_preference(text):
        # The tools that make the change come with the knowledge of it, as full schemas: a
        # one-line catalogue entry left "change your tone" answered "Done." with no call.
        loaded_tools(cfg).update(SELF_TOOLS)
    if looks_like_preference(text):
        content += PREFERENCE_NOTE
    elif self_change:
        content += SELF_CHANGE_NOTE
    try:
        extra, labels = memory_loader.for_project_message(
            config_module.mem_root(cfg),
            cfg.memory_file,
            text,
            loaded,
            host_root=config_module.host_root(cfg),
        )
    except Exception as e:  # noqa: BLE001 - project data must never stop a turn
        extra, labels = "", []
        console.print(f"[dim](project memory not loaded: {escape(str(e))})[/dim]")
    if labels:
        content += extra
        console.print(f"[dim](loaded project memory: {escape(', '.join(labels))})[/dim]")
    extra, labels = mcp_tools.for_message(cfg, text, loaded)
    if labels:
        content += extra
        console.print(f"[dim](loaded MCP tool lists: {escape(', '.join(labels))})[/dim]")
    try:
        from minni_code.custom import instructions as custom_instructions

        extra, labels = custom_instructions.for_message(cfg, text, loaded)
    except Exception as e:  # noqa: BLE001 - an instruction file must never stop a turn
        extra, labels = "", []
        console.print(f"[dim](standing instructions not loaded: {escape(str(e))})[/dim]")
    if labels:
        content += extra
        console.print(f"[dim](loaded standing instruction: {escape(', '.join(labels))})[/dim]")
    try:
        extra, labels = skills.for_message(cfg.root, text, loaded, typed=skill)
    except Exception as e:  # noqa: BLE001 - a skill file must never stop a turn
        extra, labels = "", []
        console.print(f"[dim](skills not loaded: {escape(str(e))})[/dim]")
    if labels:
        content += extra
        console.print(f"[dim](loaded skill: {escape(', '.join(labels))})[/dim]")
    # The correction first: a memory it names is not delivered with this message.
    note, named = _correction_note(console, cfg, text, loaded)
    content += note
    # Last, so nothing after it can raise: the memories it picks are pending until the turn
    # ends (run_turn's finally), and an exception between would leave them stuck.
    content += _deliver_memories(console, cfg, text, loaded, named)
    return content


_DELIVERY_NOTED = "memory-delivery-noted"  # in the delivered set: the unknown-value line was shown


def _deliver_memories(
    console: Console, cfg: Config, text: str, loaded: set, named: tuple = ()
) -> str:
    """The saved memories this message's words bring up (memory/delivery.py): the person's own,
    fenced as data, each once a session, none the message's correction named (`named`).
    Pending until the turn ends (run_turn's finally)."""
    try:
        unknown = memory_delivery.unknown_value()
        if unknown is not None and _DELIVERY_NOTED not in loaded:
            loaded.add(_DELIVERY_NOTED)
            said = memory_loader.one_line(str(unknown))[:40]
            console.print(
                f"[dim](memory_delivery is set to {escape(said)!r}, which this version does not "
                "know: read as mine. /settings, Memory delivery, sets it.)[/dim]"
            )
        picked = memory_delivery.pick(cfg.root, text, loaded, named)
    except Exception as e:  # noqa: BLE001 - a memory file must never stop a turn
        console.print(f"[dim](saved memories not delivered: {escape(str(e))})[/dim]")
        return ""
    if not picked:
        return ""
    names = ", ".join(p.slug for p in picked)
    console.print(f"[dim](delivered memory: {escape(names)})[/dim]")
    return memory_delivery.attach(picked)


def _correction_note(console: Console, cfg: Config, text: str, loaded: set) -> tuple:
    """A correction from the person (memory/correction.py) that shares
    words with a saved memory names it, so the model saves it again (or, for one the person
    saved, tells them). Never in a child agent or a /spawn run: their messages are not the person's.
    (the note, the names it names)."""
    from minni_code.custom import learning as custom_learning
    from minni_code.memory import correction as memory_correction
    from minni_code.safety import child_rules

    if not custom_learning.is_correction(text):
        return "", ()
    if child_rules.is_child() or os.environ.get("MINNI_RUN_PARENT"):
        return "", ()
    try:
        extra, names = memory_correction.for_message(cfg.root, text, custom_learning.words, loaded)
    except Exception:  # noqa: BLE001 - a memory folder must never stop a turn
        return "", ()
    if names:
        said = escape(", ".join(names))
        console.print(f"[dim](a saved memory may be out of date: {said})[/dim]")
    return extra, tuple(names)
