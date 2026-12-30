"""What a turn keeps track of, for the turn loop (engine/agent.py): the files the model has read, so
it is not sent the same text twice and never writes over one it has not seen; the calls that failed,
so the same mistake is not run again; what it changed and saved; and what its model calls cost."""

import hashlib
import os
import re
from typing import Optional

from minni_code.core import tool_records, toolresult
from minni_code.core.config import Config
from minni_code.memory import save_check
from minni_code.safety import AutoApprove, redact, was_declined
from minni_code.tools import fs, shell, testing

# Read-only tools that may run side by side when one reply asks for several in a
# row: they touch no file, no process and no git index (git_status refreshes the
# index, so the git tools stay sequential), and nothing they return depends on
# another call in the same run. A risky call between two of them still splits
# the run, so the model's order is always the order things happen in.
PARALLEL_SAFE_TOOLS = tool_records.names(lambda tool: tool.beside)


def _snapshot_paths(name: str, args: dict) -> list[str]:
    """The files /undo keeps before a call that changes them, from the tool's record."""
    if name == "chrome" and isinstance(args, dict):  # a screenshot or a download
        return [p for p in (fs.saved_whole(name, args),) if p]
    tool = tool_records.BY_NAME.get(name)
    if tool is None or tool.undo != tool_records.TAKES_BACK:
        return []
    # The last argument first, for the undo order of a move: first restore the original path, then
    # remove the new one. Once per file (tool_records.named): every edit of a multi_edit is checked
    # before anything is written, so two edits to one file would make two identical snapshots and
    # the second /undo would change nothing.
    return [path for arg in reversed(tool.files) for path in tool_records.named(arg, args)]


def _accumulate_usage(session_usage: dict, usage: dict | None) -> None:
    if not usage:
        return
    session_usage["input_tokens"] += usage.get("input_tokens") or 0
    session_usage["output_tokens"] += usage.get("output_tokens") or 0
    cached = usage.get("cache_read_input_tokens") or 0
    # Only track this once it's actually relevant: a bare usage dict that has
    # never carried a cache figure (every existing caller's fixtures, an
    # older saved session) stays exactly the shape it was rather than
    # growing a "cached_input_tokens": 0 key nobody asked for.
    if cached or "cached_input_tokens" in session_usage:
        session_usage["cached_input_tokens"] = session_usage.get("cached_input_tokens", 0) + cached
    reasoning = usage.get("reasoning_tokens") or 0
    if reasoning or "reasoning_tokens" in session_usage:
        session_usage["reasoning_tokens"] = session_usage.get("reasoning_tokens", 0) + reasoning


# Auto-continuation hardening: without this, a batch that hit MAX_TOOL_TURNS with
# only error-free calls would always count as "progress," even when the model
# was calling the exact same tool with the exact same arguments over and
# over and just happening to succeed each time. _OSCILLATION_WINDOW is how
# many of the batch's most recent calls get looked at; _OSCILLATION_MIN_CALLS
# is the smallest sample worth judging at all (fewer than 3 calls can't show
# "3 in a row" and would make the distinct-pair check trivially true).
_OSCILLATION_WINDOW = 6
_OSCILLATION_MIN_CALLS = 3
_OSCILLATION_MAX_DISTINCT = 2


def _batch_is_oscillating(call_signatures: list[tuple[Optional[str], str]]) -> bool:
    """True if the batch's last _OSCILLATION_WINDOW tool calls look stuck:
    the same (tool name, canonical JSON args) pair 3 times in a row, or at
    most _OSCILLATION_MAX_DISTINCT distinct pairs across the whole window."""
    window = call_signatures[-_OSCILLATION_WINDOW:]
    if len(window) < _OSCILLATION_MIN_CALLS:
        return False
    if any(window[i] == window[i + 1] == window[i + 2] for i in range(len(window) - 2)):
        return True
    return len(set(window)) <= _OSCILLATION_MAX_DISTINCT


def _counts_as_test_run(cfg: Config, name: str, args: dict, result: str) -> bool:
    """run_tests, or a run_shell that actually ran the configured test
    command or a pytest invocation: either way the tests ran this turn, so
    the end-of-turn TEST_NUDGE (which would make the model run them again)
    is not needed. A declined or refused run_shell did not run anything."""
    if name == "run_tests":
        return True
    if name != "run_shell":
        return False
    if was_declined(result) or toolresult.failed(result):
        return False
    command = str(args.get("command") or "").strip()
    if not command:
        return False
    configured = (getattr(cfg, "test_command", None) or "").strip()
    if configured and (command == configured or command.startswith(configured + " ")):
        return True
    return testing._is_pytest_command(command)


def _repeated_call(call_signatures: list[tuple[Optional[str], str]]) -> bool:
    """The strict half of _batch_is_oscillating, cheap enough to run after
    every round trip: the same (tool, args) three times in a row. Waiting
    for the 25-call batch boundary would let a stuck model spend 25 of the
    free tier's 50 daily requests before anyone noticed."""
    if len(call_signatures) < 3:
        return False
    return call_signatures[-1] == call_signatures[-2] == call_signatures[-3]


# In one live session 15 of 59 calls repeated, word for word, a call that had already failed
# in the same message, while read_file and list_dir worked the whole time. A
# repeat is answered from the first failure with no tool run, and after a tool fails twice in
# a message the result names the tools that can do the job instead.
REPEAT_REFUSED = (
    "Refused: not run. This exact call already failed in this message with: {error} "
    "Change the arguments or use another tool."
)
FAILS_BEFORE_ALTERNATIVES = 2
# What git and GitHub refuse can change with the next step: a push goes through after a pull, a
# pull request after the push. These may be sent again, word for word, once other work is done.
MAY_WORK_LATER = tool_records.doing(tool_records.GIT)
# The same read twice in one message, with nothing run in between that could change a file:
# the model gets this pointer, never the whole result again, to save tokens.
SAME_READ = (
    "Not run again: this exact call already ran in this message and its result is above. "
    "Nothing has changed a file since, so that result still holds. Use it."
)
# A model asked to fix one file wrote over a script it had never opened, and emptied it.
UNREAD_REFUSED = (
    "Tool error: {path} already exists and was not read in this session, so it was not replaced. "
)
# A person typed in a file the model had read; the next write put the old text back over it.
CHANGED_REFUSED = (
    "Tool error: {path} changed since you last read or wrote it, so it was not written over. "
)
CHANGED_TEXT = "Read it again with read_file, then make your change to what it says now."
UNREAD_TEXT = "Read it with read_file first, or change a part of it with edit_file."
UNREAD_OTHER = "read_file cannot read it. Save under a name that is not in use."
# The same read again in a later message, of a file that has not changed, while the first
# result is still in the conversation word for word: a pointer, not the file again (read
# results can be 80% of a conversation).
UNCHANGED_READ = (
    "Not read again: this file has not changed since you read it earlier in this "
    "conversation, and that result is still above, word for word. Use it. To see one part "
    "again, read a range with start_line and end_line."
)


def _reused(result) -> bool:
    return result in (SAME_READ, UNCHANGED_READ)


def _file_stamp(cfg, args) -> Optional[tuple]:
    """(modified time, size, digest) of the file a read_file call names, or None. The digest,
    because Windows may give two writes a few milliseconds apart the same time: an edit to the
    same length right after a read would otherwise look like no change."""
    path = (args or {}).get("path") if isinstance(args, dict) else None
    if not isinstance(path, str) or not path:
        return None
    try:
        with open(os.path.join(cfg.root, os.path.expanduser(path)), "rb") as f:
            st = os.fstat(f.fileno())
            digest = hashlib.sha256()
            while chunk := f.read(1 << 20):
                digest.update(chunk)
    except (OSError, ValueError):
        return None
    return (st.st_mtime_ns, st.st_size, digest.hexdigest())


def _unchanged_read(cfg, stats: Optional[dict], messages: list[dict], signature, args) -> bool:
    """This exact read_file call ran earlier in the session, the file has the same modified
    time, size and content, and that result is still in the conversation word for word (not stubbed,
    not summarized away)."""
    kept = (stats or {}).get("reads_kept", {}).get(signature)
    if kept is None:
        return False
    call_id, stamp, text = kept
    if stamp is None or stamp != _file_stamp(cfg, args):
        return False
    return any(
        m.get("role") == "tool" and m.get("tool_call_id") == call_id and m.get("content") == text
        for m in messages
    )


def _keep_read(cfg, stats: Optional[dict], name, signature, call_id, args, result, failed) -> None:
    if stats is None or name != "read_file" or failed or _reused(result):
        return
    stats.setdefault("reads_kept", {})[signature] = (call_id, _file_stamp(cfg, args), result)


CHANGES_FILES = tool_records.CHANGES_FILES
ALTERNATIVES = tool_records.each(lambda tool: tool.instead)


def _reads_this_turn(stats: Optional[dict]) -> dict:
    """The reads that ran in this message since anything last could change a file,
    {(name, canonical args): (tool_call_id, the result's text)}."""
    if stats is None:
        return {}
    return stats.setdefault("reads_this_turn", {})


def _same_read(stats: Optional[dict], messages: list[dict], signature) -> bool:
    """This read already ran in this message, its result is still in the conversation word for
    word, and no tool that could change a file has run since."""
    seen = _reads_this_turn(stats).get(signature)
    if seen is None:
        return False
    call_id, text = seen
    return any(
        m.get("role") == "tool" and m.get("tool_call_id") == call_id and m.get("content") == text
        for m in messages
    )


def _note_read(stats: Optional[dict], name, signature, call_id, result: str, failed: bool) -> None:
    """Keep a read's result for _same_read; anything else that ran clears them all, since it may
    have changed a file (a write, a shell command, git)."""
    reads = _reads_this_turn(stats)
    if name in PARALLEL_SAFE_TOOLS:
        if not failed and not _reused(result):
            reads[signature] = (call_id, result)
    elif not failed or name in CHANGES_FILES or name == "run_shell":
        reads.clear()


def _note_known(known: dict, root: str, name: str, args: dict, stale: frozenset) -> None:
    """After a call that worked: the files it read, or wrote itself, join `known` with what is in
    them now (fs.file_key: fs.digest). A moved file is as known under its new name as it was
    under the old one. An edit of a file in `stale` (_stale_files) says nothing about the rest of
    it, so that file stays one that changed since the model read it."""
    if name == "move_file":
        was = known.get(fs.file_key(root, args.get("path")))
        moved = fs.file_key(root, args.get("new_path"))
        if was is not None and moved is not None:
            known[moved] = was
        return
    if name == "read_file" or name in tool_records.EDITS_TEXT:
        paths = tool_records.files_named(name, args)
    else:
        paths = [fs.saved_whole(name, args)]
    for path in paths:
        key = fs.file_key(root, path) if path else None
        if key is not None and key not in stale:
            known[key] = fs.digest(root, path)


def _stale_files(known: dict, root: str, name: str, args) -> frozenset:
    """Before an edit: the files it names that are no longer as the model last read or wrote
    them."""
    if tool_records.replaces(name) != tool_records.PART or not isinstance(args, dict):
        return frozenset()
    keys = {fs.file_key(root, path): path for path in _snapshot_paths(name, args) if path}
    return frozenset(
        k for k, path in keys.items() if k in known and known[k] != fs.digest(root, path)
    )


KEY_IN_COMMAND = (
    "Tool error: not run: the command has {mark} in it. That stands for a real key that MinniCode "
    "hid from you in what a command printed, so the command would use these words and not the key. "
    "Name the variable or the file the key is in, such as $API_KEY, or ask the person."
)


def _write_refused(cfg: Config, auto: AutoApprove, name: str, args) -> Optional[str]:
    """The answer to a call that would write over something the model has not seen, or None when
    the call may go on: a whole file this session has neither read nor written, a whole file that
    changed since, lines picked by number in one that changed since, or a key that was hidden from
    the model (fs.refuse_hidden_key). In every mode, before any approval, and again after it: the
    person can type in the file while the box is open."""
    if not isinstance(args, dict):
        return None
    if name == "run_shell":
        command = str(args.get("command") or "")
        for mark in redact.marks(command):
            return None if shell.only_reads(command) else KEY_IN_COMMAND.format(mark=mark)
    try:
        fs.refuse_hidden_key(cfg.root, name, args)
    except fs.ToolError as e:
        return toolresult.TOOL_ERROR + str(e)
    whole = fs.replaced_file(cfg.root, name, args)
    by_number = tool_records.replaces(name) == tool_records.LINES
    path = whole or (args.get("path") if by_number else None)
    key = fs.file_key(cfg.root, path) if path else None
    if key is None:
        return None
    if key in auto.known_files:
        if auto.known_files[key] == fs.digest(cfg.root, path):
            return None
        refused, how = CHANGED_REFUSED, CHANGED_TEXT
    elif whole:
        refused, how = UNREAD_REFUSED, UNREAD_TEXT
    else:
        return None
    return refused.format(path=path) + (how if fs.reads_as_text(cfg.root, path) else UNREAD_OTHER)


def _failed_this_turn(stats: Optional[dict]) -> dict:
    """The calls that failed in this message, {(name, canonical args): result}."""
    if stats is None:
        return {}
    return stats.setdefault("failed_calls_this_turn", {})


def _first_line(text: str, limit: int) -> str:
    line = str(text or "").strip().split("\n", 1)[0]
    return line if len(line) <= limit else line[: limit - 3] + "..."


def _changed_files_this_turn(stats: Optional[dict]) -> bool:
    return bool((stats or {}).get("files_changed_this_turn"))


def _note_failure(stats: dict, signature: tuple, name: str, result: str) -> str:
    """Record a failed call; on a tool's second failure this message, add the alternatives."""
    _failed_this_turn(stats)[signature] = result
    counts = stats.setdefault("failures_by_tool_this_turn", {})
    counts[name] = counts.get(name, 0) + 1
    other = ALTERNATIVES.get(name)
    if other and counts[name] == FAILS_BEFORE_ALTERNATIVES:
        return (
            f"{result}\n{name} has failed {counts[name]} times in this message. Instead: {other}."
        )
    return result


def _note_save(cfg: Config, stats: Optional[dict], name: str, args, result, failed: bool) -> None:
    """How a call that keeps something for later sessions ended (memory/save_check.py): a save
    tool, or an edit of the project's notes file."""
    if name in CHANGES_FILES:
        notes = {str(cfg.memory_file or "").lower(), "minni.md", "minni.local.md"}
        paths = _snapshot_paths(name, args) if isinstance(args, dict) else []
        if not any(re.split(r"[\\/]", str(p))[-1].lower() in notes for p in paths):
            return
    elif name not in save_check.SAVE_TOOLS:
        return
    if was_declined(result):
        outcome = save_check.DECLINED
    else:
        outcome = save_check.FAILED if failed else save_check.SAVED
    save_check.note(stats, outcome)
