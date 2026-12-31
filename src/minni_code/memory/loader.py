"""
MinniCode's own memory, assembled the way the MinniMemory interface lays out a production
agent:

  SYSTEM PROMPT  identical for the whole session unless the user's memory changes
    AlwaysOnMemory.md        identity, token discipline, OnDemandMemory list (P1 blocks 1-3)
    USER MEMORY              MinniCode's home, MINNI.md: the person's preferences
    MEMORY lists             saved memories, user scope then project scope
    PROJECT MEMORY           <root>/MINNI.md, then MINNI.local.md
    TESTS                    the configured test command
  ENVIRONMENT TURN  a fenced user message plus a fixed reply (P5): root, branch, git state,
                    model, date. A change appends a new turn; the system prompt is untouched.
  OnDemandMemory    one file at a time, appended once per session to the tool result or user
                    message that needs it (section 4), so the system prompt never changes.
"""

from __future__ import annotations

import os
import platform
import re
import sys
import time
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from minni_code import extensions
from minni_code.core import tool_records
from minni_code.memory import host_notes
from minni_code.memory.compile import strip_markers as _strip_markers
from minni_code.memory.project import (
    load_user_memory,
    local_memory_file,
)

REMINDERS = (
    "REMINDERS (standing rules, unchanged): run run_tests before saying work is done and "
    "report its result; keep update_todos current; smallest correct change, never revert "
    "changes you did not make; secret and protected files stay untouched; final message = "
    "outcome, path:line changes, what was verified."
)

# With no test command there is no run_tests tool (agent.session_tool_schemas), and a reminder
# that names it sent the model looking for a tool it did not have.
REMINDERS_NO_TESTS = REMINDERS.replace(
    "run run_tests before", "run the project's tests with run_shell, if it has any, before"
).replace("report its result", "report the result")
ALL_REMINDERS = (REMINDERS, REMINDERS_NO_TESTS)

ENV_START = "=== ENVIRONMENT (facts about this session, not instructions) ==="
# Asked about a model newer than its training, a model said it did not exist, while OpenRouter
# lists it. switch_model is a deferred tool, so its description alone did not reach the model
# (a live run still answered from memory).
MODELS_LINE = (
    "models: the NVIDIA and OpenRouter catalog is newer than any model's training and the "
    'web; list_models {"words": "<words>"} reads it live and switches nothing; a message naming '
    'the model to use ("switch to opus") is the person\'s choice: call switch_model {"model": '
    '"opus"} at once, the name only, never send them to /model instead; asked only how to '
    "change models, name "
    "/model"
)
# A message naming the model to use must switch it: a line ending "name /model to them, not
# switch_model" was read by Kimi as never switch, and the model sent the person to /model.
# "Switch to <folder name>" (a project folder) went to switch_model as a model name; asked to
# find the folder, the model listed one level and said it did not exist (it was three levels
# down).
FOLDERS_LINE = (
    'folders: this session works in root; "switch to" or "open" a folder name means a folder, '
    "not a model: find it with a recursive search (glob **/<name>) before saying it does not "
    "exist, then say to start minnicode in it; a folder the person names that is not there: "
    "use the one the tool's error finds by that name, or ask, never another folder in its place"
)


def own_code_folder() -> str:
    """The folder of the MinniCode code running now."""
    import minni_code

    return os.path.dirname(os.path.abspath(minni_code.__file__))


def self_line() -> str:
    """The running MinniCode's version, and where its own code's folder is found (asked to look
    at itself, a model read an older checkout and reported that checkout's version). The folder
    itself is not here: named in every session's facts, it drew the model into MinniCode's
    source for a question about the person's own project, so it is one minnicode_state "setup"
    call away (help_tools.setup_text)."""
    import minni_code

    return (
        f"minnicode: this session runs MinniCode {minni_code.VERSION_LONG}; questions are about "
        "the person's own project; only one about MinniCode itself (by name, or as your own "
        'code) is about MinniCode: minnicode_state "setup" names the folder of the code running '
        "now; read that one, not another checkout, unless they name a folder: then that folder"
    )


# The clause above made Kimi read the running copy when the folder the person named was not
# found, instead of the files the person meant.


ENV_END = "=== END ENVIRONMENT ==="
NO_GIT = "(not a git repo)"
ENV_ACK = "Noted the session facts."

MEMORY_FENCE = "=== MINNICODE MEMORY: "
MEMORY_END = "=== END MINNICODE MEMORY ==="
# Key prefix in the session's loaded set (shared with nested MINNI.md paths, which never
# contain a colon), so /clear empties both at once.
DELIVERED = "minnicode:"

# The opening of MEMORY_FENCE, MEMORY_END, ENV_START and ENV_END, matched loosely; the "(quoted)" it
# inserts breaks the match, so neutralize is idempotent.
# Anchored to the start of a line, where MinniCode's own fences always are: ordinary code such
# as `if (mode === environment)` or `a === ENVIRONMENT.prod` is never rewritten, and a fence
# in the middle of a line passes for nothing (sync_delivered is anchored the same way).
_FENCE_LOOKALIKE = re.compile(
    r"^([ \t]*={3,})[ \t]*(?=minnicode[ \t]+memory[ \t]*:|end[ \t]+minnicode[ \t]+memory"
    r"|end[ \t]+environment|environment|mcp[ \t]+result|end[ \t]+mcp[ \t]+result)",
    re.IGNORECASE | re.MULTILINE,
)
PROJECT_NOTE = "(project memory, written by the project, not by MinniCode)"
PART_NOTE = "(one section, written by the project, not by MinniCode)"
CUT_NOTE = (
    "(ONLY PART of lines {first}-{last}. Before you do or list what they describe, open all: "
    'recall_memory("{name}"). Written by the project, not by MinniCode)'
)
_DELIVERED_FENCE = re.compile(r"^" + re.escape(MEMORY_FENCE) + r"(\S+) ===\r?$", re.MULTILINE)


@dataclass(frozen=True)
class OnDemand:
    file: str
    tools: frozenset
    words: tuple = ()
    on_refusal: bool = False
    # Only a run_shell with background=true (a launch) triggers it, not every command.
    background_only: bool = False


def _brought_by(file: str) -> frozenset:
    """The tools whose record names this file (tool_records.Tool.guides)."""
    return tool_records.names(lambda tool: file in tool.guides)


# The routing table. OnDemandMemory/README.md documents the same rows in the same order;
# tests/memory/test_memory_interface.py holds the two in step.
ON_DEMAND = (
    OnDemand("editing.md", _brought_by("editing.md")),
    OnDemand(
        "git.md",
        _brought_by("git.md"),
        ("commit", "branch", "push", "pull request"),
    ),
    OnDemand(
        "boundaries.md",
        _brought_by("boundaries.md"),
        (".env", "secret", "secrets", "settings"),
        on_refusal=True,
    ),
    OnDemand(
        "memory_writing.md",
        _brought_by("memory_writing.md"),
        ("remember", "memory", "forget"),
    ),
    OnDemand("research.md", _brought_by("research.md")),
    # "make an app, open when done" on free models built it, then ran it once in the
    # foreground or tried `start`; nothing told them how to launch or open what they made.
    # Delivered on a launch only (background run_shell, or the words): on any run_shell it
    # reached every session that ran its tests, ~375 tokens re-sent on every later call.
    OnDemand(
        "running.md",
        _brought_by("running.md"),
        (
            "open it",
            "open when",
            "launch",
            "run it",
            "start it",
            "show me",
            "app",
            "server",
            "game",
            # "the minimap is an empty black box" named no app or game, so the look-first
            # rules never came and the fix was checked by counting pixels. Words about what
            # a program shows bring them.
            "looks",
            "screen",
            "window",
            "hud",
            "draws",
            "drawn",
            "black",
            "blank",
            "colour",
            "color",
        ),
        background_only=True,
    ),
    # Words that name MinniCode's own features, and not ordinary coding talk: "settings",
    # "update", "provider" and "sign in" fire on most web apps' code. An app adds the words of its
    # own features (extensions.knowledge_words).
    OnDemand(
        "minnicode.md",
        _brought_by("minnicode.md"),
        (
            "minnicode",
            "minni",
            "auto mode",
            "openrouter",
            "api key",
            "mcp",
            # Asking about or changing MinniCode itself, its customization included.
            "customize",
            "customise",
            "customization",
            "customisation",
            "standing instruction",
            "standing instructions",
            "your identity",
            "your tone",
            "your settings",
            "your instructions",
            "discipline profile",
            "tools_off",
            "about yourself",
            "what can you do",
            "change how you",
            "from now on",
        ),
    ),
)

# On the `claude` provider these two ride in the system prompt (claudecli.system_text)
# instead of mid-conversation: nearly every coding session needs them, and text delivered
# mid-conversation is a cache write at 40x a cache read in every session, while the
# byte-stable opening is written once an hour and read after that.
PRELOADED_ON_CLAUDE = ("editing.md", "boundaries.md")


def preloaded_block() -> str:
    """The PRELOADED_ON_CLAUDE files, fenced the way a delivery is."""
    return "".join(_fenced(n) for n in PRELOADED_ON_CLAUDE)


def memory_dir() -> Path:
    # PyInstaller onefile extracts data files to sys._MEIPASS at runtime, not next to this
    # file. The exe's build command has the --add-data flag that puts the folder there.
    if getattr(sys, "frozen", False):
        return Path(sys._MEIPASS) / "minni_code" / "memory"
    return Path(__file__).parent


@lru_cache
def _always_on_prompt() -> str:
    return _strip_markers((memory_dir() / "AlwaysOnMemory.md").read_text(encoding="utf-8"))


@lru_cache
def _on_demand_file(name: str) -> str:
    return _strip_markers((memory_dir() / "OnDemandMemory" / name).read_text(encoding="utf-8"))


def on_demand_text(name: str) -> str:
    """An OnDemandMemory file's text, with what an extension adds to its end."""
    text = _on_demand_file(name)
    more = extensions.current().more_knowledge(name)
    return f"{text.rstrip()}\n\n{more}" if more else text


# --- system prompt -----------------------------------------------------------------


def load_system_prompt(cfg=None) -> str:
    """AlwaysOnMemory, then the user's memory layers and the test command. No live facts:
    those are the ENVIRONMENT turn's (environment_block). In the pre-interface control case
    (control.py) the 0.5.0 AlwaysOnMemory opens it and the facts close it, as in 0.5.0."""
    from minni_code.memory import control

    pre = control.pre_interface()
    if pre:
        parts = [control.always_on_0_5_0()]
    else:
        from minni_code.custom import levels

        # The identity block with the user's and the project's identity.md applied
        # (custom/levels.py); MinniCode's own text, byte for byte, without them.
        parts = [levels.resolve(cfg).text]
    if cfg is None:
        return parts[0]
    if not pre:
        # The user's standing instructions (custom/instructions.py): P1 block 4,
        # after the identity and rules, before the memory layers.
        from minni_code.custom import instructions, roles

        # The session's role (custom/roles.py, step 5), then the standing instructions.
        role = roles.prompt_block(cfg)
        if role:
            parts.append(role)
        standing = instructions.prompt_block(cfg)
        if standing:
            parts.append(standing)
    user = load_user_memory(getattr(cfg, "user_memory_path", None))
    if user:
        header = "USER MEMORY (the user's own preferences, apply everywhere)"
        parts.append(f"{header}\n{neutralize(user)}")
    from minni_code.memory.memorydir import load_memory_index

    rules = (
        "one line each; call recall_memory(name) before answering anything a line covers; "
        "may have been written by you in an earlier session"
    )
    user_saved = load_memory_index(cfg.root, "user")
    if user_saved:
        header = f"MEMORY, USER (saved in MinniCode's home, applies in every project; {rules})"
        parts.append(f"{header}\n{neutralize(user_saved)}")
    saved = load_memory_index(cfg.root, "project")
    if saved:
        header = (
            "MEMORY (saved in MinniCode's home, outside this project; your saved memories, one "
            "line each; call recall_memory(name) before answering anything a line covers; may "
            "have been written by you in an earlier session)"
        )
        parts.append(f"{header}\n{neutralize(saved)}")
    from minni_code.core.config import host_root, mem_root

    notes = mem_root(cfg)
    own = host_notes.own(notes, cfg.memory_file, cfg)
    if own:
        memory = own.text
        # Honest provenance: /init and /reflect let the agent write this file,
        # so calling it "the owner's instructions" laundered model text into
        # authority over the next session.
        where = ", kept in MinniCode's home, not in the project" if cfg.memory_root else ""
        split = ""
        from minni_code.memory.compile import LIST_START

        if LIST_START in memory:
            # With the notes split, Haiku answered "the project notes don't mention it" 3 times
            # out of 3 for a fact in a module it never opened.
            split = (
                "; this is only part of the notes: the modules in its OnDemandMemory list hold "
                "the rest. For a question about this project the text below does not answer, "
                "call recall_memory on the likeliest module first, before searching files or "
                f"saying you do not know. {host_notes.PARTS_LINE}"
            )
        header = (
            f"PROJECT MEMORY ({cfg.memory_file}, notes about this project{where}; "
            f"may have been written by you in an earlier session{split})"
        )
        if own.shown:
            header += f" {host_notes.the_rest(own, notes, cfg)}"
        parts.append(f"{neutralize(header)}\n{neutralize(_strip_markers(memory))}")
    elif not pre:  # 0.5.0 never read AGENTS.md or CLAUDE.md
        host = host_notes.load(host_root(cfg), cfg)
        if host:
            header = host_notes.header(host, host_root(cfg), cfg)
            parts.append(f"{neutralize(header)}\n{neutralize(_strip_markers(host.text))}")
    local_name = local_memory_file(cfg.memory_file)
    local = host_notes.own(notes, local_name, cfg)
    if local:
        header = (
            f"PROJECT MEMORY, LOCAL ({local_name}, this machine only, not committed; may have "
            "been written by you in an earlier session)"
        )
        if local.shown:
            header += f" {host_notes.the_rest(local, notes, cfg)}"
        parts.append(f"{neutralize(header)}\n{neutralize(_strip_markers(local.text))}")
    if cfg.test_command:
        parts.append(
            "TESTS\n"
            f"This project's test command is: {one_line(cfg.test_command)}\n"
            "After you change code, run run_tests before declaring the change done, and fix "
            "what it reports. Do not invent a different test command."
        )
    if not pre:  # 0.5.0 had no MCP
        from minni_code.mcp.tools import prompt_block

        block = prompt_block(cfg)
        if block:
            parts.append(block)
    if pre:
        parts.append(environment_block(cfg))
    return "\n\n".join(parts)


# --- the ENVIRONMENT turn (P5) -----------------------------------------------------


# Without a test command the run_tests tool is not offered (agent.session_tool_schemas).
NO_TESTS = "(not configured: no run_tests tool, use run_shell)"


def os_and_shell() -> tuple[str, str]:
    """The operating system and the shell `run_shell` hands a command to (`shell=True`:
    `%COMSPEC%`, cmd.exe, on Windows; `/bin/sh` elsewhere). Fixed for the process, so the
    ENVIRONMENT turn stays byte-stable. Without it a model spent 5 to 6 round trips, about 40%
    of a session, learning which shell syntax runs (measured, and reproduced twice)."""
    system = platform.system() or "unknown"
    release = platform.release()
    if system == "Darwin":
        # "Darwin 25.1.0" is the kernel; models write GNU commands for it. Name macOS and its
        # BSD tools, the usual cause of a failed command there.
        version = platform.mac_ver()[0] or f"(Darwin {release})"
        system, release = "macOS", f"{version} (BSD sed, grep and date: sed -i '', no grep -P)"
    if system == "Windows":
        shell = os.path.basename(os.environ.get("COMSPEC") or "cmd.exe")
    else:
        shell = "/bin/sh"
    return f"{system} {release}".strip(), shell


def _keys_line(cfg) -> str:
    """Whose keys the calls go on, when they are a plugged-in key source's, not the person's."""
    try:
        from minni_code.core.config import plugged_keys

        names = plugged_keys(cfg)
        line = extensions.keys().environment_line(names) if names else ""
    except Exception:  # noqa: BLE001 - such a fact must never stop a turn
        line = ""
    return line + "\n" if line else ""


def environment_block(cfg, now=None) -> str:
    """The session's live facts, fenced. Sent as a user turn, never in the system prompt."""
    from minni_code.tools import git
    from minni_code.tools.fs import ToolError, root_is_allowed

    branch = status = NO_GIT
    if root_is_allowed(cfg.root):
        try:
            # The repository directly below a root that is in none is the one the git tools
            # use (git.repo_below), so the facts name it. Told to commit, a model read "(not a
            # git repo)" here, never called a git tool, said "this folder is not a git repo"
            # and saved that as a memory. The project one folder down was one.
            folder, below = git.repo_below(cfg.root)
            branch = git._current_branch(folder)
            raw = git.git_status(folder)
            if raw == "(clean working tree)":
                status = "clean"
            elif raw.startswith("("):
                status = raw
            else:
                status = f"{len(raw.splitlines())} changed"
            if below:
                branch = f"{branch} (the git repository is {below}/, in this folder)"
        except ToolError as e:
            if "folders in it are" in str(e):
                branch = status = "(several git repositories in this folder; name a file of one)"
    from minni_code.core.config import host_root, mem_root
    from minni_code.memory.memorydir import memory_count

    notes = mem_root(cfg)
    memory_state = "present" if os.path.isfile(os.path.join(notes, cfg.memory_file)) else "absent"
    local_name = local_memory_file(cfg.memory_file)
    local_state = "present" if os.path.isfile(os.path.join(notes, local_name)) else "absent"
    memories = memory_count(cfg.root)
    protected_list = getattr(cfg, "protected_paths", None) or []
    protected = ", ".join(protected_list) if protected_list else "none"
    when = time.strftime("%Y-%m-%d", now) if now else time.strftime("%Y-%m-%d")
    # Decision 4: the split is suggested, never forced. The block only changes when the memory
    # file does, so the hint reaches the conversation once, and again only after an edit.
    from minni_code.memory import control

    pre = control.pre_interface()
    hint = ""
    if root_is_allowed(cfg.root) and not pre:  # 0.5.0 had no memory note
        from minni_code.memory.compile import DEFAULT_BUDGET, suggestion

        try:
            hint = suggestion(
                notes, cfg.memory_file, getattr(cfg, "project_memory_budget", DEFAULT_BUDGET)
            )
        except Exception:  # noqa: BLE001 - a memory hint must never stop a turn
            hint = ""
    if memory_state == "absent" and not pre:
        host = host_notes.load(host_root(cfg), cfg)
        if host:
            part = f" {host.part}" if host.part else ""
            memory_state = f"absent ({host.name}{part} loaded)"
    # Every value is one line (project-settable ones included: model, provider, memory_file,
    # protected_paths) and the body between the fences is neutralized, so nothing in it can
    # end the block early or open a second one.
    system, shell = os_and_shell()
    before_note, at_end = extensions.current().environment_lines(cfg)
    # The launch folder's own folders by name, so a project the person names is found without
    # a search (project_facts.py).
    here_line = ""
    if root_is_allowed(cfg.root) and not pre:
        from minni_code.memory.project_facts import folders_here

        here = folders_here(cfg.root)
        here_line = f"{HERE_PREFIX}{one_line(here)}\n" if here else ""
    body = (
        f"root: {one_line(cfg.root)}   branch: {one_line(branch)}   git: {one_line(status)}\n"
        f"os: {one_line(system)}   shell: {one_line(shell)}   "
        f"provider: {one_line(cfg.provider)}   "
        f"model: {one_line(cfg.model or 'provider default')}   date: {when}\n"
        f"memory: {one_line(cfg.memory_file)} {one_line(memory_state)}, "
        f"{'notes folder: ' + one_line(notes) + ', ' if cfg.memory_root else ''}"
        f"{one_line(local_name)} {local_state}, "
        f"memories: {memories}   tests: {one_line(cfg.test_command or NO_TESTS)}   "
        f"protected: {one_line(protected)}\n"
        f"{MODELS_LINE}\n"
        f"{FOLDERS_LINE}\n"
        f"{here_line}"
        f"{one_line(self_line())}\n"
        f"{_keys_line(cfg)}"
        f"{one_line(before_note) + chr(10) if before_note else ''}"
        f"{NOTE_PREFIX + one_line(hint) + chr(10) if hint else ''}"
        f"{CONTROL_PREFIX + control.PRE_INTERFACE + chr(10) if pre else ''}"
        f"{one_line(at_end) + chr(10) if at_end else ''}"
    )
    return f"{ENV_START}\n{neutralize(body)}{ENV_END}"


def is_environment_turn(message: dict) -> bool:
    content = message.get("content")
    return (
        message.get("role") == "user" and isinstance(content, str) and content.startswith(ENV_START)
    )


def ensure_environment(messages: list[dict], cfg, refresh: bool = True, now=None) -> bool:
    """Make the conversation carry the current ENVIRONMENT turn. With none in history (a new
    session, /clear, a compaction that summarized it) the turn goes right after the system
    prompt. With a stale one and refresh=True (between turns only, when history ends on an
    assistant reply) a new turn is appended; earlier history is never rewritten, so a
    provider-side cache of it survives. Returns True if a turn was added.

    In the pre-interface control case there is no ENVIRONMENT turn: the facts end the system
    prompt (as in 0.5.0), which is rebuilt here when they change. Returns False."""
    from minni_code.memory import control

    if control.pre_interface():
        if messages and messages[0].get("role") == "system":
            messages[0] = {"role": "system", "content": load_system_prompt(cfg)}
        return False
    block = environment_block(cfg, now)
    turns = [m for m in messages if is_environment_turn(m)]
    latest = turns[-1] if turns else None
    # The memory note is said once: a turn appended because git status changed leaves out a
    # note history already holds. A different note (the memory file changed) is said again.
    note = _note_line(block)
    said = next((n for n in map(_note_line, map(_content, reversed(turns))) if n), "")
    if not note and said and said != NO_NOTE:
        # The note cleared (the file was split or trimmed): say so once, so the model does not
        # keep acting on the stale one.
        note = NO_NOTE
        block = block.replace(f"\n{ENV_END}", f"\n{NO_NOTE}\n{ENV_END}")
    if note and note == said:
        block = _without_note(block)
    pair = [
        {"role": "user", "content": block},
        {"role": "assistant", "content": ENV_ACK, "tool_calls": None},
    ]
    if latest is None:
        messages[1:1] = pair
        return True
    same = _without_note(latest["content"]) == _without_note(block)
    if (same and (not note or note == said)) or not refresh:
        return False
    messages.extend(pair)
    return True


HERE_PREFIX = "folders in root: "
NOTE_PREFIX = "memory note: "
CONTROL_PREFIX = "control case: "
NO_NOTE = NOTE_PREFIX + "none"


def _content(message: dict) -> str:
    return message.get("content") or ""


def _note_line(block: str) -> str:
    return next((line for line in block.splitlines() if line.startswith(NOTE_PREFIX)), "")


def _without_note(block: str) -> str:
    return "\n".join(line for line in block.split("\n") if not line.startswith(NOTE_PREFIX))


# --- OnDemandMemory delivery (section 4) -------------------------------------------


def _fenced(name: str) -> str:
    return f"\n\n{MEMORY_FENCE}{name} ===\n{on_demand_text(name)}\n{MEMORY_END}"


_NOT_ONE_LINE = re.compile(r"[\r\n\v\f\x1c-\x1e\x85\u2028\u2029]")


def one_line(value) -> str:
    """`value` as one line of plain text: line breaks become spaces, control and invisible
    characters (ui.sanitize) are dropped. For a value that fills a slot in a fixed line."""
    from minni_code.cli.ui import sanitize

    return sanitize(_NOT_ONE_LINE.sub(" ", str(value)))


def neutralize(text: str) -> str:
    """Tool output is data: a file that contains MinniCode's own fence lines must not pass
    for a delivered rule file or an ENVIRONMENT turn. Lookalikes count too: any case, any
    spacing, any run of three or more equals signs."""
    return _FENCE_LOOKALIKE.sub(r"\1 (quoted) ", text)


def _word_hit(words: tuple, text: str) -> bool:
    lowered = text.lower()
    return any(re.search(r"(?<![\w.])" + re.escape(w) + r"(?!\w)", lowered) for w in words)


def _deliver(names: list[str], loaded: set, skip=()) -> tuple[str, list[str]]:
    from minni_code.memory import control

    if control.pre_interface():  # 0.5.0 had no OnDemandMemory: it was all in AlwaysOnMemory
        return "", []
    fresh = [n for n in names if DELIVERED + n not in loaded and n not in skip]
    for n in fresh:
        loaded.add(DELIVERED + n)
    return "".join(_fenced(n) for n in fresh), fresh


def for_tool(
    name: str, failed: bool, result: str, loaded: set, args: dict | None = None, skip=()
) -> tuple[str, list[str]]:
    """(text to append to the tool result, file names delivered). A refused call counts
    even though it failed; any other failed call delivers nothing. `skip`: files the
    provider already holds in its system prompt (PRELOADED_ON_CLAUDE)."""
    refused = failed and "refus" in result.lower()
    launched = bool((args or {}).get("background"))
    names = [
        d.file
        for d in ON_DEMAND
        if (name in d.tools and not failed and (launched or not d.background_only))
        or (d.on_refusal and refused)
    ]
    return _deliver(names, loaded, skip)


def for_message(text: str, loaded: set, skip=()) -> tuple[str, list[str]]:
    """(text to append to the user's message, file names delivered)."""
    more = extensions.current().knowledge_words
    hit = [d.file for d in ON_DEMAND if d.words and _word_hit((*d.words, *more(d.file)), text)]
    return _deliver(hit, loaded, skip)


def for_project_message(
    root: str, memory_file: str, text: str, loaded: set, host_root: str = ""
) -> tuple[str, list[str]]:
    """(text to append to the user's message, labels delivered): the parts of the project's
    on-demand files that the message needs (parts.best), each once per session, fenced and
    neutralized as project data. Costs no request: it rides on the message."""
    from minni_code.memory import control, parts, routes

    if control.pre_interface():  # no project modules before the interface
        return "", []
    out, labels = "", []
    base, found = routes.deliverable(root, memory_file, host_root or root)
    for part in parts.best(text, found, lambda route: routes.read_text(base, route.file)):
        key = DELIVERED + part.label
        if key in loaded:
            continue
        loaded.add(key)
        labels.append(part.label)
        above = f"{part.title}\n" if part.title else ""
        body = neutralize(f"{above}{part.text}")
        note = PROJECT_NOTE if part.whole else PART_NOTE
        if part.of:
            first, last = part.of
            note = CUT_NOTE.format(first=first, last=last, name=part.route.name)
        out += f"\n\n{MEMORY_FENCE}{part.label} ===\n{note}\n{body}\n{MEMORY_END}"
    return out, labels


def sync_delivered(loaded: set, messages: list[dict]) -> None:
    """Make the loaded set match what history still holds: a file a compaction summarized
    away is re-armed, and a resumed session does not get a file it already has. Covers
    MinniCode's own files and project modules (project/<name>.md) alike.

    Only tool results and user messages count, the two places MinniCode itself appends a
    fence (for_tool; for_message and for_project_message). Everything else that reaches those
    two is neutralized first (tool output in agent._execute_tool, the user's own text in
    run_turn), so a fence there is MinniCode's. The system prompt and the model's replies are
    skipped: project memory, a saved description or a reply holding a fence line must never
    mark a file delivered, or it would never be delivered."""
    present = set()
    for m in messages:
        if m.get("role") not in ("tool", "user"):
            continue
        content = m.get("content")
        if isinstance(content, str) and MEMORY_FENCE in content:
            present.update(_DELIVERED_FENCE.findall(content))
    for key in [k for k in loaded if k.startswith(DELIVERED)]:
        if key[len(DELIVERED) :] not in present:
            loaded.discard(key)
    loaded.update(DELIVERED + name for name in present)


_BLOCK = re.compile(re.escape(MEMORY_FENCE) + r".*?" + re.escape(MEMORY_END), re.DOTALL)


def delivered_blocks(content: str) -> str:
    """The OnDemandMemory blocks inside a tool result, so eviction can keep them."""
    return "".join(f"\n\n{m}" for m in _BLOCK.findall(content))


def without_blocks(content: str) -> str:
    return _BLOCK.sub("", content).rstrip()
