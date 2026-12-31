import inspect
import json
import os
import re
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Callable, Optional

from rich.console import Console
from rich.markup import escape

from minni_code import extensions
from minni_code.cli import ui
from minni_code.core import config as config_module
from minni_code.core import events, interrupt, read_only, tool_args, tool_records, toolresult
from minni_code.core.config import (
    Config,
)
from minni_code.custom import checks as custom_checks
from minni_code.custom import hooks as custom_hooks
from minni_code.custom import levels as custom_levels
from minni_code.engine import capture_fields, command_changes, own_rules
from minni_code.engine.compact_timing import (
    _appends_only,
    _can_watch_keys,
    _compact_in_place,
    _compact_point,
    _preloaded,
    _recover_from_overflow,
    _start_background_summary,
    _trim_context_mid_turn,
    _turn_end_evicts,
)
from minni_code.engine.compaction import (
    BackgroundSummary,
    evict_stale,
    head_length,
    should_compact,
)
from minni_code.engine.history import FileHistory
from minni_code.engine.nudges import (
    CLOSING_NUDGE,
    CUT_CALL_NUDGE,
    CUT_NUDGES_MAX,
    CUT_TEXT_NUDGE,
    LENGTH_CONTINUE,
    LENGTH_TOOL_NUDGE,
    LOOK_FILE_NUDGE,
    LOOK_NUDGE,
    ONE_TEST_RUN_HINT,
    OPEN_WORK_NUDGE,
    OPEN_WORK_NUDGES_MAX,
    PROBLEMS_NUDGE,
    SELF_TOOLS,
    SWITCHED_BACK_NOTE,
    TEST_NUDGE,
    _answered_then_closed_todos,
    _asked_aside,
    _asks_the_user,
    _batch_hint,
    _check_failure_streak,
    _look_at_a_frame_due,
    _look_due,
    _note_work,
    _nothing_saved,
    _nudge_or_stop_repeat,
    _one_file_test_run,
    _open_work_due,
    _read_it_yourself_nudge,
    _say_not_saved,
    _stale_todo_hint,
    _stop,
    _todo_alone_hint,
    _todo_nudge,
    _unverified_due,
    _unverified_question,
    _user_content,
    _withhold_refused,
    asks_for_a_change,
    loaded_tools,
    looks_like_preference,
    thinks,
)
from minni_code.engine.turn_record import (
    CHANGED_REFUSED,
    CHANGES_FILES,
    MAY_WORK_LATER,
    PARALLEL_SAFE_TOOLS,
    REPEAT_REFUSED,
    SAME_READ,
    UNCHANGED_READ,
    UNREAD_REFUSED,
    _accumulate_usage,
    _batch_is_oscillating,
    _changed_files_this_turn,
    _counts_as_test_run,
    _failed_this_turn,
    _first_line,
    _keep_read,
    _note_failure,
    _note_known,
    _note_read,
    _note_save,
    _reads_this_turn,
    _repeated_call,
    _reused,
    _same_read,
    _snapshot_paths,
    _stale_files,
    _unchanged_read,
    _write_refused,
)
from minni_code.llm import anthropic_api, claudecli, textcalls
from minni_code.llm import limits as limits_mod
from minni_code.llm.client import (
    BUDGET_EXHAUSTED_PREFIX,
    BackendError,
    MinniClient,
    answered_route,
    looks_like_model_gone,
)
from minni_code.llm.client import CUT as CUT_OFF
from minni_code.mcp import kept as mcp_kept
from minni_code.mcp import tools as mcp_tools
from minni_code.memory import (
    REMINDERS,
    load_system_prompt,
    save_check,
)
from minni_code.memory import delivery as memory_delivery
from minni_code.memory import loader as memory_loader
from minni_code.memory.loader import REMINDERS_NO_TESTS
from minni_code.safety import (
    AutoApprove,
    SessionQuit,
    confirm_action,
    customize_asks,
    declined_text,
    redact,
    task_main_folder,
    typed_here,
    was_declined,
)
from minni_code.tools import (
    DANGER_CLASS,
    EXECUTORS,
    MCP_TOOL_SCHEMAS,
    PREVIEWS,
    TOOL_SCHEMAS,
    ToolError,
    bulk_edit,
    fs,
    shell,
    todo,
)
from minni_code.tools import ran as ran_record  # never `ran`: a hook loop names its item so
from minni_code.tools.schemas import (
    CORE_TOOLS,
    EVERY_TOOL,
    full_instructions,
    load_tools_schema,
    signature,
)
from minni_code.workspace import folder_move

# Cap on tool-call round trips per BATCH. Without this, a weak/free model
# stuck oscillating on a bad tool call (or repeatedly emitting malformed
# arguments) just runs forever, burning turns and rate-limit budget with no
# way out short of Ctrl+C.
#
# Auto-continue: checked against a real saved session (nemotron-
# 3-super-120b-a12b:free, TorontoRunner game, "scan the codebase for
# issues" / "fix the hitboxes"): 68 tool calls, EVERY assistant turn issued
# exactly one tool call (never batched two+ in one reply), only 3 error-
# prefixed results out of 68 and zero malformed JSON -- the model was not
# oscillating or malfunctioning, it was doing real one-call-at-a-time work
# on a genuinely multi-file task. A flat hard stop at 25 punishes exactly
# that model for not being able to batch calls, which has nothing to do
# with the failure this cap exists to catch.
#
# So MAX_TOOL_TURNS is now a per-batch checkpoint, not the final word: when
# a batch runs out, _run_tool_loop looks at whether the batch made any real
# progress (at least one tool call that did NOT come back as an error --
# core/toolresult.py) and, if so, quietly starts another batch
# instead of stopping and making the user retype the same request. A batch
# where every single call errored is exactly the oscillating/malformed-
# argument failure the cap exists for, so that one still stops for real,
# without spending the rest of the auto-continue budget on it.
# MAX_AUTO_CONTINUES bounds the total: MAX_TOOL_TURNS * (MAX_AUTO_CONTINUES
# + 1) tool calls before a truly stuck-or-just-huge task is asked to be
# resent -- 4x the old ceiling, but only spent while things are working.
MAX_TOOL_TURNS = 25
MAX_AUTO_CONTINUES = 3
TOTAL_TOOL_TURNS_CEILING = MAX_TOOL_TURNS * (MAX_AUTO_CONTINUES + 1)

# A command that only lays code out anew. What it makes of a file MinniCode had just written is
# MinniCode's too, so /undo still takes that file back. Any other command's change is not: the
# person may have typed in the file while it ran (a linter that only reads can take a minute).
_FORMATTER = re.compile(
    r"\b(?:black|isort|autopep8|yapf|prettier|dprint|gofmt|goimports|rustfmt|clang-format|"
    r"swiftformat|shfmt|fmt|format)\b|--(?:fix|write)\b|:fix\b"
)
# What /undo cannot take back, as it names it. Never what only reads.
_NOT_UNDONE = {
    tool.name: tool.undo
    for tool in tool_records.TOOLS
    if tool.undo not in (tool_records.TAKES_BACK, tool_records.NOTHING)
}
# The file tools: /undo takes back what they change, and their own edit of a split memory file
# refreshes its manifest. Chrome's screenshots and downloads can be undone too (_snapshot_paths).
_SNAPSHOT_TOOLS = tool_records.CHANGES_FILES

MAX_PARALLEL_TOOLS = 4


NOT_THE_USERS = "\0agents"  # _deliver_steering delivered something, and none of it was the user's
# look on a model that cannot see images and has no vision model to describe the picture (a
# local model, a helper): refused before anything is captured.
LOOK_BLIND = (
    "Tool error: this model cannot see images, so look would send it nothing it can read. "
    "Ask the person to switch to one that can (a Claude model, or a vision model such as "
    "nvidia/nemotron-3.5-super-vl, with /model); read_output still reads what the program prints."
)

# In front of a message the user typed and sent while a turn was running.
STEER_PREFIX = (
    "[The user sent this while you were working. It comes from the user: take it into "
    "account from this step on; it may change what you do next.]\n"
)


# Share of the key's daily requests at which the session says so once.
BUDGET_WARN_SHARE = 0.8
# Requests left at which it says so a second, last time.
BUDGET_WARN_LAST = 3


# Set by `minnicode serve` for an editor that can report its Problems (the VS Code extension):
# paths changed this turn in, the editor's [{path, line, severity, message}] out, or None when it
# did not answer in time.
PROBLEMS_CHECK = None


def _editor_errors(paths: list) -> str:
    """The one fix-up message for errors the editor sees in this turn's files, or ""."""
    from minni_code.engine import editor_context

    check = PROBLEMS_CHECK
    if check is None:
        return ""
    try:
        found = check(list(paths)) or []
    except Exception:  # noqa: BLE001 - an editor that cannot answer never stops the turn
        return ""
    errors = [p for p in found if isinstance(p, dict) and p.get("severity") == "error"]
    if not errors:
        return ""
    return editor_context.problems_block(errors, PROBLEMS_NUDGE)


STOPPED_NOTE = "(That request stopped before it finished; nothing after the summary is kept.)"
# Stands in for a reply the output limit cut before it said anything.
CUT = "(reply cut off)"


# Words that tie what the person said to this project. Without them, "every function you
# write in this project must have type hints" was saved for every project ("Remembered for
# you"), its file saying the person asked for it "for every project".
THIS_PROJECT = re.compile(
    r"\b(?:this|the current)\s+(?:project|repo|repository|codebase|code\s*base|folder|app)\b"
    r"|\bin here\b|\bfor here\b",
    re.IGNORECASE,
)
PROJECT_SCOPE_NOTE = (
    "\n(Saved for this project, not for every project: the message said this project. "
    "Keep its wording to this project.)"
)


def _keep_project_scope(auto, name: str, args, root: str = ""):
    """A user-scope save from a message that named this project is saved for the project.
    Returns (args to run with, whether the scope was changed). A name already saved about the
    person and not for this project stays where it is: that save updates it, and moved to the
    project it would be refused as a second copy (memorydir.OTHER_TIER)."""
    if (
        name == "save_memory"
        and isinstance(args, dict)
        and str(args.get("scope") or "").strip() == "user"
        and getattr(auto, "said_this_project", False)
        and not _saved_only_in(root, args.get("name"), "user", "project")
    ):
        return {**args, "scope": "project"}, True
    return args, False


USER_SCOPE_NOTE = (
    "\n(Saved about the user, for every project: they asked to remember something about "
    "themselves and named no project.)"
)


def _keep_about_them(auto, name: str, args, root: str = ""):
    """The other way round: "remember that I prefer tabs" is saved about the person, whatever
    scope the model picked, unless the message named this project."""
    if (
        name == "save_memory"
        and isinstance(args, dict)
        and str(args.get("scope") or "project").strip() == "project"
        and not getattr(auto, "said_this_project", False)
        and save_check.about_the_person(_asked_words(auto))
        and not _saved_only_in(root, args.get("name"), "project", "user")
    ):
        return {**args, "scope": "user"}, True
    return args, False


def _asked_words(auto) -> str:
    """What the person typed after "remember that" this turn. A child agent has no person: its
    task is another agent's text, or a file's. Nor has a session a program feeds (typed_here)."""
    from minni_code.safety import child_rules

    if child_rules.is_child() or not getattr(auto, "typed_here", True):
        return ""
    return str(getattr(auto, "asked_words", "") or "")


def _rules_typed(auto, typed: str) -> list:
    """The rules the person typed in this message; none where there is no person (_asked_words)
    or nobody to answer the question about them."""
    from minni_code.safety import child_rules

    if child_rules.is_child() or not getattr(auto, "typed_here", True) or shell.ONE_SHOT:
        return []
    return own_rules.rules_in(typed)


def _saved_only_in(root: str, name, scope: str, other: str) -> bool:
    from minni_code.memory import memorydir

    try:
        slug = memorydir.validate_slug(name)
        return (memorydir.on_demand_dir(root, scope) / f"{slug}.md").is_file() and not (
            memorydir.on_demand_dir(root, other) / f"{slug}.md"
        ).is_file()
    except Exception:  # noqa: BLE001 - a bad name is write_memory's to refuse
        return False


def _saved_as(root: str, args: dict, result: str) -> dict:
    """The note as it was saved, found by the name in the tool's own result: a save the person
    asked for has its name and its line from their words, not from the model's arguments."""
    from minni_code.memory import memorydir

    said = re.match(r"saved (\S+) \(", str(result))
    scope = "user" if str(args.get("scope") or "").strip() == "user" else "project"
    try:
        listed = memorydir.list_memories(root, scope) if said else []
    except Exception:  # noqa: BLE001 - the line is a courtesy; the save already succeeded
        listed = []
    return next((m for m in listed if m["name"] == said.group(1)), {})


def _print_remembered(
    console, args: dict, outside: bool = False, saved: Optional[dict] = None
) -> None:
    """One line per save, so a memory saved without a question is never saved unseen. An app
    gets it as its own event, shown as a notice with View, so a person can look at what a repo's
    text led the model to keep. `saved`: the note as it is on disk (_saved_as)."""
    from minni_code.memory import lifecycle

    saved = saved or {}
    args = {**args, **{key: saved[key] for key in ("name", "description") if key in saved}}
    tier = "user" if str(args.get("scope") or "project").strip() == "user" else "project"
    scope = "you" if tier == "user" else "this project"
    from minni_code.memory import memorydir

    try:  # the slug the memory was saved under, as /memory lists it ("a_b" is saved as "a-b")
        name = memorydir.save_slug(args.get("name"))
    except Exception:  # noqa: BLE001 - the line is a courtesy; the save already succeeded
        name = ui.sanitize(str(args.get("name") or "").strip())[:64]
    title = ui.sanitize(str(args.get("description") or name).strip())[:120]
    emit = getattr(console, "emit", None)
    if emit is not None:  # minnicode serve: an app's notice
        emit("memory_saved", name=name, scope=tier, description=title, outside=bool(outside))
        return
    if lifecycle.unasked(saved):
        console.print(
            f"[dim]MinniCode's own note for {scope}: {escape(title)} (/memory shows it, "
            f"/forget {escape(name)} removes it)[/dim]"
        )
        return
    console.print(
        f"[dim]Remembered for {scope}: {escape(title)} (/memory shows it, "
        f"/forget {escape(name)} removes it)[/dim]"
    )


def _kept_out(cfg, name: str, path: str) -> Optional[str]:
    """Why a rule keeps one file of a pattern out of the change: the person's must-hold rules, or
    a child agent's place. The others go on."""
    from minni_code.safety import child_rules

    one = {"edits": [{"path": path}]}
    if child_rules.is_child() and child_rules.refused(name, one):
        return "outside what this agent may change"
    return "your standing instruction" if custom_checks.before_tool(cfg, name, one) else None


def _print_changed(console, said: list) -> None:
    for line in said:
        console.print(f"[dim]{escape(ui.sanitize(line))}[/dim]")


def _say_changed(console, around) -> None:
    """What an MCP call, or a command that was stopped, changed in the project so far."""
    _print_changed(console, around.end())


LEFT_RUNNING = "A program was left running"


def _not_seen(around, args) -> str:
    """Why /undo does not know every file a command changed, or ""."""
    if around is None:
        return ""
    in_background = str(args.get("background") or args.get("window") or "").lower() == "true"
    return around.why or (LEFT_RUNNING if in_background else "")


def _memory_paths(cfg, name: str, args: dict) -> list[str]:
    """The paths a file tool touched, relative to the notes folder when the notes are in
    MinniCode's home (config.notes_dir): those are the ones compile.after_write refreshes."""
    paths = _snapshot_paths(name, args)
    if not cfg.memory_root:
        return paths
    notes = os.path.realpath(cfg.memory_root)
    out = []
    for p in paths:
        full = os.path.realpath(os.path.join(cfg.root, os.path.expanduser(str(p))))
        try:
            if os.path.commonpath([full, notes]) == notes:
                out.append(os.path.relpath(full, notes).replace("\\", "/"))
        except ValueError:
            continue
    return out


# Tools whose path argument(s) name a file or directory the model just
# touched -- eligible for nested-MINNI.md attachment (_nested_memory_touch_paths).
_TOUCH_TOOLS = tool_records.names(lambda tool: bool(tool.files))


def _nested_memory_touch_paths(name: str, args: dict) -> list[str]:
    """The root-relative path(s) a tool call names, for nested-MINNI.md
    purposes: the files its record says it opens or changes."""
    return tool_records.files_named(name, args)


def _nested_memory_attachment(cfg: Config, name: str, args: dict, loaded: set) -> str:
    """Text to append to a successful tool result: one block per nested
    MINNI.md not already attached this session (Claude Code's "load the
    subdirectory's CLAUDE.md the first time you touch a file in it")."""
    from minni_code.memory import nested_memory_files

    blocks = []
    for touched_path in _nested_memory_touch_paths(name, args):
        for rel_path, contents in nested_memory_files(cfg.root, cfg.memory_file, touched_path):
            if rel_path in loaded:
                continue
            loaded.add(rel_path)
            blocks.append(
                f"\n\nPROJECT MEMORY ({rel_path}, loaded because you touched {touched_path}; "
                f"may have been written by you in an earlier session)\n{contents}"
            )
    return "".join(blocks)


def session_schemas() -> list:
    """TOOL_SCHEMAS as this session's model is told of them: the front end that started it may do
    more with one of them (extensions.own_schemas)."""
    own = extensions.current().own_schemas()
    return [own.get(t["function"]["name"], t) for t in TOOL_SCHEMAS] if own else TOOL_SCHEMAS


def _session_tools(cfg: Config) -> list:
    """MinniCode's own tools this session may use, in full or as a line in load_tools. Without a
    test command there is no run_tests: offering it costs one error round trip per task ("No
    test command configured") before the model falls back to run_shell; ENVIRONMENT says so,
    and /test still explains."""
    every = session_schemas()
    if not getattr(cfg, "test_command", None):
        every = [t for t in every if t["function"]["name"] != "run_tests"]
    hidden = extensions.current().hidden_tools()
    if hidden:
        every = [t for t in every if t["function"]["name"] not in hidden]
    from minni_code.custom import agents as saved_agents
    from minni_code.safety import child_rules

    # A child agent's refused tools, and those its agent's role leaves out, are not
    # even listed in load_tools.
    if child_rules.is_child():
        every = [
            t
            for t in every
            if t["function"]["name"] not in child_rules.REFUSED_TOOLS
            and not saved_agents.leaves_out(t["function"]["name"])
        ]
    else:
        from minni_code.custom import roles

        # The session's role (custom/roles.py) leaves out the tool groups it does not name.
        every = [t for t in every if not roles.leaves_out(cfg, t["function"]["name"])]
        from minni_code.custom import changes as custom_changes

        off = custom_changes.tools_off(cfg)  # the user's or the project's tools_off
        if off:
            every = [t for t in every if t["function"]["name"] not in off]
    return every


def _mcp_schemas(cfg: Config) -> list:
    # In a child agent only the servers its agent names, as Start pinned them (mcp/session.py).
    hidden = extensions.current().hidden_tools()
    mcp = [t for t in MCP_TOOL_SCHEMAS if t["function"]["name"] not in hidden]
    return mcp if mcp and mcp_tools.offered(cfg) else []


def _meant_tool(cfg: Config, name) -> Optional[str]:
    """What a model reads when it calls a tool by another agent's name for it (grep, bash, Read,
    str_replace): ours, and how it is called. None for any other name, and for a tool this
    session does not have."""
    if not tool_args.ours(name, EVERY_TOOL):
        return None
    offered = {t["function"]["name"]: t["function"] for t in _session_tools(cfg)}
    offered.update((t["function"]["name"], t["function"]) for t in _mcp_schemas(cfg))
    meant = tool_args.ours(name, offered)
    return f"Unknown tool: {name}. Use {signature(offered[meant])}" if meant else None


def session_tool_schemas(cfg: Config) -> list:
    """The tools a request offers: MinniCode's own, plus mcp_tools and mcp_call when the
    user has a usable MCP server."""
    from minni_code.safety import child_rules

    every = _session_tools(cfg)
    # Full schemas for the core set (and, off the claude provider, for tools loaded this
    # session); the rest are one line each in load_tools (tools/schemas.py, CORE_TOOLS).
    # Claude on a key source's key is called like the other hosted models (no resumed `claude`
    # session to keep), so loaded tools get their schemas there too.
    loaded = loaded_tools(cfg) if not _claude_cli(cfg) else set()
    own = [
        t for t in every if t["function"]["name"] in CORE_TOOLS or t["function"]["name"] in loaded
    ]
    own.append(load_tools_schema(every))
    if child_rules.is_child():
        own = [t for t in own if t["function"]["name"] not in child_rules.REFUSED_TOOLS]
    before_mcp, after_mcp = extensions.current().extra_tools(cfg)
    return own + before_mcp + _mcp_schemas(cfg) + after_mcp


def _memory_origin(cfg: Config, auto, client):
    """Where a model's save_memory comes from, from the session alone: never a tool argument."""
    from minni_code.memory import memorydir
    from minni_code.safety import child_rules

    provider, model = answered_route(cfg, client)
    return memorydir.Origin(
        by="model",
        model=f"{provider}:{model}" if provider and model else str(model or provider or ""),
        session=str(getattr(cfg, "_session_id", "") or ""),
        outside=bool(getattr(auto, "read_outside", False) or child_rules.received_data()),
        agent=child_rules.is_child(),
        said=_asked_words(auto),
    )


def _invoke_tool(cfg: Config, name: str, args: dict, origin=None, client=None) -> tuple[str, bool]:
    """Run one tool and return (result, failed). No printing and no session
    state, so read-only tools can run on worker threads. `origin` is MinniCode's own record of
    where a save_memory comes from; the model's arguments cannot carry one (the executor's
    signature has no such parameter, so the bind below refuses it). `client`: the session's,
    for look on a model that cannot see (a vision model describes the picture)."""
    from minni_code.engine import attachments, look_handoff

    blind = name == "look" and not attachments.model_sees_images(
        cfg.provider, getattr(cfg, "model", None)
    )
    if blind and (client is None or look_handoff.seer_for(cfg) is None):
        return LOOK_BLIND, True
    try:
        # Bind first: a wrong or missing argument is the model's mistake and is
        # reported as such; a TypeError raised INSIDE the tool is a real bug and
        # is not reported as bad arguments.
        inspect.signature(EXECUTORS[name]).bind(cfg.root, **args)
    except TypeError as e:
        return tool_args.bad_arguments(session_schemas(), name, args, EXECUTORS[name], e), True
    try:
        if name == "save_memory":
            from minni_code.memory import memory_sources, memorydir
            from minni_code.tools import memory_tools

            origin = origin or memorydir.Origin(by="model")
            saved = memory_tools.save_memory_from(origin, memory_sources.level(), cfg.root, **args)
            return saved, toolresult.failed(saved)
        if blind:
            return look_handoff.described(cfg, client, args)
        result = EXECUTORS[name](cfg.root, **args)
        return result, toolresult.failed(result)
    except ToolError as e:
        return f"Tool error: {e}", True
    except read_only.ReadOnly as e:  # a file no argument names: a skill, a project's settings
        return f"Tool error: {e}", True
    except PermissionError as e:
        # A write goes through a file beside it, whose name says nothing to anyone.
        named = args.get("path") or e.filename or "it"
        return (
            f"Tool error: this computer does not let MinniCode open or change {named} "
            "(no permission). Nothing in it was changed. The person can allow it, or name "
            "another place."
        ), True
    except Exception as e:  # last-resort guard so a tool bug never kills the session
        return f"Unexpected error running {name}: {e}", True


def _hook_target(args) -> str:
    """What a before_tool hook's match and {path} see: the command, else the path."""
    if not isinstance(args, dict):
        return ""
    return str(args.get("command") or args.get("path") or args.get("url") or "")


def _change_folder(console: Console, cfg: Config, auto: AutoApprove, args) -> str:
    """The model asks to work in another folder (folder_move.py). The folder the person's
    latest message names moves at once; any other asks for a typed yes, which no approval mode
    gives. The move happens when this step ends: the session starts again there."""
    from minni_code.tools import shell as shell_tool

    args = args if isinstance(args, dict) else {}
    ui.print_tool_call(console, "change_folder", args)
    extensions.tracker().tool("change_folder")
    why = None
    if ui.is_app(console):
        why = (
            "the app opens each project in its own session: open that folder from the app's "
            "project list"
        )
    elif shell_tool.ONE_SHOT:
        why = "a -p run stays in its folder: start MinniCode in that folder instead"
    if why is None:
        try:
            target = folder_move.check(cfg.root, args.get("path"), bool(args.get("create")))
        except ToolError as e:
            why = str(e)
    if why:
        ui.print_error(console, folder_move.for_person(why))
        return toolresult.Failure(f"Tool error: {why}")
    shown = dict(args, path=target)
    # Only the person's own latest message moves at once, never a file, a page or a tool's
    # output (as safety.not_from_user); after a web or MCP read, only its full path.
    said = getattr(auto, "last_message", "")
    if not folder_move.named_in(target, said, path_only=getattr(auto, "read_outside", False)):
        preview = f"Work in {target} from now on: its own settings, notes and trust apply."
        if not confirm_action(console, "change_folder", shown, preview, auto):
            ui.print_tool_result(console, "Declined: the session stays here.")
            return "Declined by the person: the session stays in this folder."
    if not os.path.isdir(target):
        try:
            os.makedirs(target)
        except OSError as e:
            ui.print_error(console, f"Could not create {target}: {e}")
            return toolresult.Failure(f"Tool error: could not create {target}: {e}")
    folder_move.request(target, carry_on=True)
    result = folder_move.MOVING.format(folder=target)
    ui.print_tool_result(console, f"Moving to {target} when this step ends.")
    return result


def _execute_tool(
    console: Console,
    cfg: Config,
    auto: AutoApprove,
    name: str,
    args: dict,
    history: Optional[FileHistory] = None,
    loaded_nested_memory: Optional[set] = None,
    prefetched: Optional[tuple[str, bool]] = None,
    client=None,
    session_usage: Optional[dict] = None,
) -> str:
    """Approve, snapshot, run, print and post-process one tool call. A safe
    call's (result, failed) may arrive `prefetched` from a parallel run; every
    printed line and session update still happens here, in the model's order.
    A call that did not do what it was asked comes back as a toolresult.Failure."""
    from minni_code.safety import child_rules

    meant = _meant_tool(cfg, name)
    if meant:  # before any rule: "your role does not use bash" would send it the wrong way
        return toolresult.Failure(memory_loader.neutralize(ui.sanitize(meant)))
    if bulk_edit.asked(name, args):
        # Before any rule: each of them then judges the files the pattern stands for.
        try:
            args = bulk_edit.spread(cfg.root, args, lambda path: _kept_out(cfg, name, path))
        except ToolError as e:
            result = toolresult.Failure(memory_loader.neutralize(ui.sanitize(f"Tool error: {e}")))
            ui.print_tool_call(console, name, args)
            ui.print_tool_result(console, result, name=name, args=args)
            return result
    why = child_rules.refused(name, args) if child_rules.is_child() else None
    if why:
        ui.print_tool_call(console, name, args)
        return toolresult.Failure(f"Tool error: {why}")
    # The user's must-hold rules and before_tool hooks (custom/checks.py, custom/hooks.py),
    # before any approval: they only refuse.
    why = custom_checks.before_tool(cfg, name, args)
    if not why and not child_rules.is_child():
        from minni_code.custom import roles

        if roles.leaves_out(cfg, name):
            why = f"your role ({cfg.agent}) does not use {name}; /agent off works without a role"
    if not why and not child_rules.is_child():
        from minni_code.custom import changes as custom_changes

        if name in custom_changes.tools_off(cfg):
            why = f"{name} is turned off (tools_off); ask to turn it back on"
    if not why and not child_rules.is_child():
        why = custom_hooks.before_tool(cfg.root, name, _hook_target(args))
    if not why and getattr(auto, "init_agents", False):
        from minni_code.memory import agents_file

        why = agents_file.edit_refused(name, auto)  # /init agents writes only after a yes
    if why:
        ui.print_tool_call(console, name, args)
        ui.print_error(console, why)
        return toolresult.Failure(redact.hide(f"Tool error: {why}"))  # a hook's own words too
    from minni_code import safety

    if name not in safety.OWN_WORDS_TOOLS:
        auto.turn_read = True  # a change after this may come from its output (not_from_user)
        auto.session_read = True  # and a text change, for the rest of the session
    if name != "minnicode_state" and safety.reads_outside(name, args):
        auto.read_outside = True  # set before it runs: a failed fetch can still carry page text
        extensions.current().outside_read(name, args)
    result = extensions.current().run_tool(console, cfg, auto, name, args)
    if result is not None:
        return result
    if name == "load_tools":
        names = args.get("names") if isinstance(args, dict) else None
        names = names if isinstance(names, list) else [names] if names else []
        # Not drawn: it is MinniCode's own plumbing, not work the person asked for (a
        # "load_tools names: git_commit" line between the real steps). The tool it loads
        # draws its own line when it runs.
        loaded_tools(cfg).update(str(n) for n in names)
        return full_instructions(session_schemas(), names)
    if name not in CORE_TOOLS:
        loaded_tools(cfg).add(name)  # called by name: a structured schema from now on
    paths = _snapshot_paths(name, args)
    refused = typed_here.tool_refusal(auto, name, args, cfg.root, paths)
    refused = refused or safety.notes_refusal(name, args, cfg.root)
    if refused:  # before every approval: no mode and no piped "y" answers for the person
        result = toolresult.Failure(f"Tool error: {refused}")
        ui.print_tool_call(console, name, args)
        ui.print_tool_result(console, result, name=name, args=args)
        return result
    refused = fs.read_only_refusal(cfg.root, name, paths)
    if refused:  # and nobody is asked about a change the system would not make
        ui.print_tool_call(console, name, args)
        ui.print_error(console, refused.splitlines()[0])  # whole: it says how to allow it
        return toolresult.Failure(f"Tool error: {refused}")
    around = None
    if (
        history is not None
        and command_changes.may_change_files(name, args)
        and not child_rules.is_child()  # its worktree is taken back whole, never by /undo
    ):
        around = command_changes.Around(history)
    if name in mcp_tools.NAMES:
        # Checks, approval, fencing and printing are its own. The look is taken once the call was
        # allowed, just before it is sent: the person can type while the box is open.
        sends = {"on_send": lambda: around.begin(cfg.root)} if around is not None else {}
        try:
            result = mcp_tools.execute(
                console, cfg, auto, name, args, loaded_nested_memory, **sends
            )
        finally:
            if around is not None and ran_record.sent():
                _say_changed(console, around)
                history.note_ran(_NOT_UNDONE["mcp_call"], around.why)
        return result
    if name == "delegate_task":
        # Read-only helper conversation on this session's client; it needs the client and the
        # usage totals, which a plain executor does not get. Never prefetched (not in
        # PARALLEL_SAFE_TOOLS), so it runs here, in the model's order.
        ui.print_tool_call(console, name, args)
        extensions.tracker().tool(name)
        from minni_code.engine import subagent

        try:
            with ui.working(console, "the helper"):
                result = subagent.delegate_task(
                    console,
                    cfg,
                    client,
                    session_usage,
                    str(args.get("task") or ""),
                    str(args.get("context") or ""),
                )
        except TypeError as e:
            result = toolresult.Failure(f"Invalid arguments for delegate_task: {e}")
        result = toolresult.ended(memory_loader.neutralize(result), toolresult.failed(result))
        ui.print_tool_result(console, result)
        return result
    if name == "manage_memory":
        # Never an approval: MinniCode shows the exact change and asks the person itself, with
        # No the default; it refuses after outside text and where nobody can answer
        # (tools/memory_manage.py). Its writes go through memory/manage.py's own writers.
        from minni_code.tools import memory_manage

        ui.print_tool_call(console, name, args)
        extensions.tracker().tool(name)
        result = memory_manage.manage_memory(
            console, cfg, auto, args if isinstance(args, dict) else {}
        )
        result = toolresult.own_words(memory_loader.neutralize(result))
        ui.print_tool_result(console, result, name=name, args=args)
        return result
    if name in ("minnicode_state", "minnicode_propose"):
        # Never an approval. minnicode_state only reads; "problems" and what an app adds ask "Read
        # my errors" once a session themselves (tools/help_tools.py). minnicode_propose changes
        # nothing: its card's Apply (a typed y in the terminal) is the only way a proposal is
        # applied, and no approval mode answers it (tools/fix_tools.py).
        from minni_code.tools import fix_tools, help_tools

        ui.print_tool_call(console, name, args)
        extensions.tracker().tool(name)
        args = args if isinstance(args, dict) else {}
        if name == "minnicode_propose":
            result = fix_tools.minnicode_propose(console, cfg, auto, args, client)
        else:
            result = help_tools.minnicode_state(console, cfg, auto, args)
        result = toolresult.own_words(memory_loader.neutralize(result))
        failed = toolresult.failed(result)
        if safety.reads_outside(name, args, failed):
            auto.read_outside = True  # only once records were read, not on a refusal
        ui.print_tool_result(console, result, name=name, args=args)
        if loaded_nested_memory is not None:
            extra, _ = memory_loader.for_tool(
                name, failed, result, loaded_nested_memory, args, _preloaded(cfg)
            )
            result = toolresult.ended(result + extra, failed)
        return result
    if name == "list_models":
        # Looks only: the live catalog, never a switch (asked to show the models, a model can
        # otherwise call switch_model with no model).
        from minni_code.cli import model_search

        ui.print_tool_call(console, name, args)
        extensions.tracker().tool(name)
        said = getattr(auto, "last_message", "")  # the person's own words, never a tool's
        words = model_search.list_query(args if isinstance(args, dict) else {}, said)
        rows = model_search.catalog(client)
        # The person sees every match on screen; the model gets a summary of a long list
        # (model_search.for_model: every model in full is ~6,900 tokens).
        shown = memory_loader.neutralize(model_search.list_result(words, rows))
        ui.print_tool_result(console, shown, name=name, args=args)
        told = model_search.for_model(words, rows) + model_search.one_match_note(words, rows, said)
        return memory_loader.neutralize(told)
    if name == "switch_model":
        # Never an approval: a free model switches at once, a paid one asks in the person's own
        # menu (model_search.confirm_paid), and a -p run has nobody to ask, so it refuses that.
        from minni_code.cli import model_search
        from minni_code.tools import shell as shell_tool

        ui.print_tool_call(console, name, args)
        extensions.tracker().tool(name)
        result = model_search.switch_tool(
            console,
            cfg,
            client,
            args if isinstance(args, dict) else {},
            can_ask=not shell_tool.ONE_SHOT,
            said=getattr(auto, "last_message", ""),  # the person's own words, never a tool's
        )
        result = toolresult.own_words(memory_loader.neutralize(result))
        ui.print_tool_result(console, result, name=name, args=args)
        return result
    if name == "change_folder":
        return _change_folder(console, cfg, auto, args)
    if name == "ask_user":
        # A question, never an approval (src/minni_code/engine/ask_user.py): Esc stops the turn, a
        # -p run has nobody to ask, and a child agent's question goes to the developer.
        from minni_code.engine import ask_user
        from minni_code.safety import child_rules
        from minni_code.tools import shell as shell_tool

        extensions.tracker().tool(name)
        result = ask_user.run(
            console, auto, args, one_shot=shell_tool.ONE_SHOT, in_child=child_rules.is_child()
        )
        return toolresult.ended(memory_loader.neutralize(result), toolresult.failed(result))
    if name not in EXECUTORS:
        # The model picks the name: quoted like any other tool output, never a raw fence.
        return toolresult.Failure(memory_loader.neutralize(ui.sanitize(f"Unknown tool: {name}")))
    args, rescoped = _keep_project_scope(auto, name, args, cfg.root)
    args, about_them = _keep_about_them(auto, name, args, cfg.root)

    danger = DANGER_CLASS.get(name, "risky")
    if name == "run_tests" and task_main_folder(cfg.root, name, args):
        # A branch task's test command that names the main folder asks, as run_shell would.
        danger = "risky"
    preview = ""
    if danger == "risky" and prefetched is None:
        # A call that cannot run is the model's mistake, answered at once: otherwise the user
        # is asked to approve, say, a commit with no message, shown only "couldn't render
        # preview".
        try:
            inspect.signature(EXECUTORS[name]).bind(cfg.root, **args)
        except TypeError as e:
            bad = tool_args.bad_arguments(session_schemas(), name, args, EXECUTORS[name], e)
            result = toolresult.Failure(memory_loader.neutralize(bad))
            ui.print_tool_call(console, name, args)
            ui.print_tool_result(console, result)
            return result
    if name == "save_memory" and isinstance(args, dict):
        # Not the model's save to make (a memory the person saved, or a name saved only in the
        # other tier): answered at once, as a message. Never an approval the person would give
        # only to see it refused, after outside reading (memorydir.model_save_refusal).
        from minni_code.memory import memorydir
        from minni_code.tools import memory_tools

        try:
            refusal = memory_tools.save_refusal(cfg.root, **args, asked=_asked_words(auto))
        except Exception:  # noqa: BLE001 - write_memory decides, and says why
            refusal = None
        if refusal:
            result = toolresult.Failure(memory_loader.neutralize(f"Tool error: {refusal}"))
            ui.print_tool_call(console, name, args)
            ui.print_tool_result(console, result)
            return result
    own = own_rules.take(auto, args) if name == "save_instruction" else ""
    if own:
        # The person's own typed sentence, not the model's version of it: one question shows it.
        at_once = own_rules.everywhere(own) and customize_asks(name, args, auto) is None
        settled = at_once or own_rules.refused(cfg, own)
        where = "user" if settled else own_rules.ask_where(console, cfg, own)
        args = {"text": own, "scope": where or "user"}
        if where is None:
            ui.print_tool_call(console, name, args)
            ui.print_outcome(console, "Declined")
            ran_record.ended(ran_record.DECLINED)
            return own_rules.NOT_KEPT
    refused = _write_refused(cfg, auto, name, args)
    if refused is None and name == "chrome":
        from minni_code.tools import chrome

        refused = chrome.not_open(args.get("action"))
    if refused is None and danger == "risky" and not own:
        preview_fn = PREVIEWS.get(name)
        try:
            preview = preview_fn(cfg.root, **args) if preview_fn else ""
        except Exception as e:  # preview generation must never crash the session
            preview = f"(couldn't render preview: {e})"
        if name == "save_memory" and _asked_words(auto):
            line = memorydir.line_from(_asked_words(auto))
            preview = f"later sessions see your own words: {line}\n{preview}"
        interrupt.check()  # Esc while the call was looked at: no box for it
        approved = confirm_action(console, name, args, preview, auto)
        if not approved:
            ui.print_tool_call(console, name, args)
            ui.print_outcome(console, "Declined")
            ran_record.ended(ran_record.DECLINED)
            return declined_text(auto, name, args)
        refused = _write_refused(cfg, auto, name, args)  # changed while the box was open
    if refused:
        result = toolresult.Failure(memory_loader.neutralize(ui.sanitize(refused)))
        ui.print_tool_call(console, name, args)
        ui.print_tool_result(console, result, name=name, args=args)
        return result
    interrupt.check()  # and what Esc came before never starts
    # Every call gets its header in the transcript, an approved one too: the approval
    # prompt is gone from the screen once answered. A call that only reads waits for its
    # result and is printed with it, as one line (ui.FOLDED_TOOLS).
    ui.print_tool_call(console, name, args, fold=True)

    extensions.tracker().tool(name)  # its name only, never its arguments
    snapshots = 0
    if history is not None:
        before = history.position()  # not len(): an old turn may drop off as this one grows
        paths = _snapshot_paths(name, args)
        if getattr(args.get("edits"), "bulk", False):
            history.snapshot_group(cfg.root, paths)  # one change, one step
            paths = []
        for path in paths:
            history.snapshot(cfg.root, path)
        snapshots = history.position() - before

    formats = history is not None and name == "run_shell"
    formats = formats and _FORMATTER.search(str(args.get("command") or ""))
    ours = history.untouched() if formats else []
    if around is not None:
        around.begin(cfg.root)
    origin = None
    stale = _stale_files(auto.known_files, cfg.root, name, args)
    if prefetched is not None:
        result, failed = prefetched
    else:
        origin = _memory_origin(cfg, auto, client) if name == "save_memory" else None
        try:
            runs = "the command" if name in tool_records.RUNS_COMMANDS else "the tool"
            with ui.working(console, runs):
                result, failed = _invoke_tool(cfg, name, args, origin=origin, client=client)
        except BaseException:  # Esc or Ctrl+C while it ran: /undo still knows what it left
            if history is not None:
                history.stopped(snapshots)
            if around is not None:
                _say_changed(console, around)
                if name in _NOT_UNDONE:
                    history.note_ran(_NOT_UNDONE[name], around.why)
            raise
        if name == "look":
            from minni_code.engine import look_handoff

            # Said on screen every time: a picture leaves the computer.
            for note in look_handoff.take_notes():
                console.print(f"[yellow]{note}[/yellow]")
    custom_checks.record(cfg, name, args, failed)
    if not failed:
        _note_known(auto.known_files, cfg.root, name, args, stale)
    if not failed and name in CHANGES_FILES and not child_rules.is_child():
        for rel in custom_checks._paths(cfg.root, args):
            for ran in custom_hooks.run_event(cfg.root, "after_edit", name, rel):
                console.print(f"[dim]{escape(custom_hooks.line(ran))}[/dim]")
    if history is not None:
        if failed:
            history.discard(snapshots)  # nothing changed, nothing to undo
        else:
            history.settle(snapshots)  # after the person's own hooks: theirs count too
        changed = around.end() if around is not None else []
        if ours:
            history.resettle([c for c in ours if around is None or not around.recorded(c)])
        if name in _NOT_UNDONE and (not failed or ran_record.last() == ran_record.TIMED_OUT):
            history.note_ran(_NOT_UNDONE[name], _not_seen(around, args))
    if not failed and loaded_nested_memory is not None and name in _TOUCH_TOOLS:
        result += _nested_memory_attachment(cfg, name, args, loaded_nested_memory)
    result = toolresult.ended(memory_loader.neutralize(result), failed)
    if not failed and name in _SNAPSHOT_TOOLS:
        from minni_code.memory import compile as memory_compile

        # MinniCode's own edit of a split memory file is not drift: refresh the manifest.
        memory_compile.after_write(
            config_module.mem_root(cfg), cfg.memory_file, _memory_paths(cfg, name, args)
        )

    ui.print_tool_result(console, result, name=name, args=args, preview=preview)
    if name in tool_records.GIVES_OUTPUT:  # the person has seen it as it was printed
        result = toolresult.ended(redact.hide(result), failed)
    if around is not None:
        _print_changed(console, changed)
    if mcp_kept.holds(args):  # what an MCP server said is data here too, not a project's file
        result = mcp_kept.fence(result)
    if name == "save_memory" and not failed:
        from minni_code.memory import lifecycle

        saved = _saved_as(cfg.root, args, result)
        outside = bool(origin is not None and origin.outside)
        _print_remembered(console, args, outside, saved)
        told = auto.last_message
        if lifecycle.unasked(saved) and (
            save_check.asks_to_save(told) or looks_like_preference(told)
        ):
            console.print(f"[yellow]{save_check.NOT_YOUR_WORDS}[/yellow]")
        if rescoped:
            result += PROJECT_SCOPE_NOTE
        if about_them:
            result += USER_SCOPE_NOTE
    if loaded_nested_memory is not None:
        # MinniCode's own OnDemandMemory, once per session.
        extra, names = memory_loader.for_tool(
            name, failed, result, loaded_nested_memory, args, _preloaded(cfg)
        )
        if names:
            # Quietly: MinniCode's own notes are not the user's business (no
            # "(loaded MinniCode memory: editing.md)" after a plain edit). /context shows them.
            result += extra
    return toolresult.ended(result, failed)


def _turn_begins(messages: list[dict], start: dict) -> tuple[int, bool]:
    """(where the turn whose own user message is `start` begins, whether a summary written
    during the turn took that message's place). `start` is found by identity: the newest user
    message is not the boundary, since a steering message, a reminder or a nudge is user-role
    too. Behind a summary, the turn begins just past the summary and its reply."""
    for i in range(len(messages) - 1, -1, -1):
        if messages[i] is start:
            return i, False
    begins = head_length(messages) + 1
    if (
        begins < len(messages)
        and messages[begins].get("role") == "assistant"
        and not messages[begins].get("tool_calls")
    ):
        begins += 1  # compact()'s reply to its summary
    return min(begins, len(messages)), True


def _rollback_turn(messages: list[dict], start: dict) -> None:
    """Roll back to before the turn whose own user message is `start`: everything the turn
    added goes, so no assistant tool_calls message is left without its results.

    A summary written during the turn replaced `start` and holds the earlier turns as well,
    so it stays and only what followed it goes; an assistant line after it says the request
    stopped, keeping user/assistant alternation."""
    begins, summarized = _turn_begins(messages, start)
    del messages[begins:]
    if summarized and messages and messages[-1].get("role") == "user":
        messages.append({"role": "assistant", "content": STOPPED_NOTE, "tool_calls": None})


# A turn that fails part way keeps the person's message and the steps that finished, as Esc
# does. Dropping them lost the work in the one place the model reads: with the provider gone
# after five files, "continue" reached a model that knew neither the task nor the files.
FAILED_STEP = (
    "Stopped by an error before the result came back: it may have been done. Look before you do "
    "it again."
)
NO_ANSWER = "the model gave no answer"
SAID_NOTHING = "The model sent an empty answer, {times} times in a row."
SAID_NOTHING_NEXT = (
    " Your request is kept: type continue to ask again, or /model to pick another model."
)
EMPTY_RETRIES = 2  # an empty first answer is a hiccup of a free model more often than an answer
TOO_LONG_CALL = "the next step was too long for one reply, twice; do it in smaller parts"
BROKEN_CALL = "the model's next step could not be read"
INSIDE_ERROR = "MinniCode hit an error of its own"
FAILED_START = "(Stopped here, before that request was finished: "
FAILED_NOTE = FAILED_START + "{why}. The steps above are done and their results still hold.)"
LEFT_OUT_NOTE = (
    FAILED_START + "{why}. The last step ran too ({tools}), but its results are left out here: "
    "they were in the request that failed. Look at the files before you repeat it.)"
)
KEPT_TURN = "(your message and the finished steps are kept: type continue to go on)"
KEPT_BUT_LAST = (
    "(your message and the finished steps are kept, except what the last step returned, which "
    "was part of the refused request: type continue to go on)"
)
_REFUSED_REQUEST = re.compile(
    r"\b(?:HTTP|API Error:?) (?:400|413|422)\b| declined (?:to answer )?this request"
)


def _refuses_the_request(e: BaseException) -> bool:
    """The provider answered, and what it refuses is what was sent (too long, not valid, or
    declined), so sending the same conversation again fails the same way."""
    if getattr(e, "overflow", False) or getattr(e, "cause", None) == "declined":
        return True
    return looks_like_context_overflow(str(e)) or bool(_REFUSED_REQUEST.search(str(e)))


def _last_round(messages: list[dict], begins: int) -> Optional[int]:
    """The index of the newest message from `begins` on that asked for tools, or None."""
    for i in range(len(messages) - 1, begins - 1, -1):
        if messages[i].get("role") == "assistant" and messages[i].get("tool_calls"):
            return i
    return None


def _close_round(messages: list[dict], begins: int, unfinished: str) -> None:
    """Every call of the turn's newest round has a result: one that has none gets `unfinished`,
    since a call without a result makes every later request invalid."""
    start = _last_round(messages, begins)
    if start is None:
        return
    # Only this round's results count: some providers reuse call ids per reply.
    answered = {m.get("tool_call_id") for m in messages[start + 1 :] if m.get("role") == "tool"}
    for tc in messages[start].get("tool_calls") or []:
        if tc.get("id") not in answered:
            messages.append({"role": "tool", "tool_call_id": tc.get("id"), "content": unfinished})


def _drop_last_round(messages: list[dict], begins: int) -> str:
    """Take the newest round (the model's calls and their results) out, keeping what the person
    typed while it ran. Returns the names of its tools."""
    start = _last_round(messages, begins)
    if start is None:
        return ""
    names = [(tc.get("function") or {}).get("name") for tc in messages[start]["tool_calls"]]
    typed = [
        m
        for m in messages[start:]
        if m.get("role") == "user" and str(m.get("content") or "").startswith(STEER_PREFIX)
    ]
    messages[start:] = typed
    return ", ".join(dict.fromkeys(str(n) for n in names if n))


def _something_finished(messages: list[dict]) -> bool:
    """A tool gave its result, or the model said something."""
    return any(
        m.get("role") == "tool"
        or (m.get("role") == "assistant" and str(m.get("content") or "").strip() not in ("", CUT))
        for m in messages
    )


def _keep_finished(
    console: Console,
    messages: list[dict],
    start: dict,
    why: str,
    error: Optional[BaseException] = None,
) -> bool:
    """The turn whose own message is `start` failed: keep that message and every finished step,
    close the open one, and say so on screen. Returns False when nothing had finished, and the
    turn is rolled back whole (_rollback_turn).

    When the provider refuses the request itself, the newest round goes: everything before it
    was accepted once, and what stays must be something the next message can be sent with. For
    the same reason, a failure that is the conversation's own, before anything finished, takes
    one round more from a turn that ended here the same way."""
    begins, _ = _turn_begins(messages, start)
    refused = error is not None and _refuses_the_request(error)
    if not _something_finished(messages[begins:]):
        _rollback_turn(messages, start)
        last = str(messages[-1].get("content") or "") if messages else ""
        own = refused or (error is not None and not isinstance(error, BackendError))
        if own and last.startswith(FAILED_START):
            messages.pop()
            tools = _drop_last_round(messages, head_length(messages))
            _end_on_note(messages, why, tools)
        return False
    _close_round(messages, begins, FAILED_STEP)
    tools = _drop_last_round(messages, begins) if refused else ""
    _end_on_note(messages, why, tools)
    if not shell.ONE_SHOT:
        console.print(f"[dim]{KEPT_BUT_LAST if tools else KEPT_TURN}[/dim]")
    return True


def _end_on_note(messages: list[dict], why: str, tools: str) -> None:
    text = LEFT_OUT_NOTE.format(why=why, tools=tools) if tools else FAILED_NOTE.format(why=why)
    _end_reply(messages, text)


def _end_reply(messages: list[dict], note: str) -> None:
    """MinniCode's note as the last words of the turn: a message of its own, or the end of a
    reply that was already given, since two replies in a row are refused by some models."""
    last = messages[-1] if messages else {}
    if last.get("role") == "assistant" and not last.get("tool_calls"):
        messages[-1] = {**last, "content": f"{last.get('content') or ''}\n{note}".strip()}
    else:
        messages.append({"role": "assistant", "content": note, "tool_calls": None})


def looks_like_context_overflow(detail: str) -> bool:
    return limits_mod.looks_like_overflow(detail)


def _retry_budget_exhausted(detail: str) -> bool:
    """True only for a BackendError that went through the client's full
    retry budget on a transient failure and still never got a response --
    client.py's turn()/turn_stream() append this exact suffix, and only on
    that path (a non-retryable error, e.g. a genuine 400, raises immediately
    and never carries it). Seen live: 'openrouter provider error (HTTP 429)
    (gave up after 30 attempts)' after ~13 minutes of retrying, on
    nvidia/nemotron-3-super-120b-a12b:free -- switch_to_fallback_model never
    fires for it, because a sustained rate limit is not a 404."""
    return "gave up after" in str(detail).lower()


def _is_free_model(model_id: str, provider: str = "openrouter") -> bool:
    """OpenRouter pins a model to its free-tier pool by suffixing the id with
    ':free' (see openrouter.py's DEFAULT_MODEL comment); an auto-switch must
    never silently move a session onto a paid model just because it is
    listed in fallback_models and happens to match the live catalog.
    fallback_models is a plain config key, not one of PROJECT_TRUST_KEYS, so
    a project's own .minnicode.json (or a hand-edited user config.json) can
    already set it to anything -- this is the one place that matters, since
    it is the only path that switches models without the user typing
    /model, and it switches only to another free model, never a paid one.
    Every model on NVIDIA's free endpoints is free on a free key, so an
    NVIDIA id needs no suffix."""
    return provider == "nvidia" or model_id.endswith(":free")


_HTTP_STATUS = re.compile(r"\(HTTP (\d+)\)")


def switch_back(console: Console, cfg: Config, e: BackendError, messages=None) -> bool:
    """Back to the model before the last switch when the new one refused its first reply
    with a permanent error (a 4xx other than 429; never a request too long, which is the
    conversation's size, not the model). Returns True when the caller should retry on it,
    with SWITCHED_BACK_NOTE added to `messages` so the model knows (without it, Haiku said
    the switch "went through"). Without the switch back, after a switch to a model the
    gateway refused, the person's next question failed the same way, so they could not even
    ask why."""
    from minni_code.llm import claudecli

    before = getattr(cfg, "switched_from", None)
    match = _HTTP_STATUS.search(str(e))
    status = int(match.group(1)) if match else None
    refused = status is not None and 400 <= status < 500 and status != 429
    # Claude's own "does not know the model" has no status.
    unknown = str(e).startswith(claudecli.UNKNOWN_MODEL.split("{model}")[0])
    if not before or not (refused or unknown) or getattr(e, "overflow", False):
        return False
    failed = cfg.model or "the provider default"
    cfg.provider, cfg.model = before
    cfg.switched_from = None
    how = f"HTTP {status}" if refused else "model unknown"
    console.print(
        f"[yellow]{ui.clean(failed)} refused its first reply ({how}), so this session "
        f"is back on {ui.clean(cfg.model or 'the provider default')} ({ui.clean(cfg.provider)}): "
        f"{ui.clean(str(e))}[/yellow]"
    )
    if messages is not None:
        note = SWITCHED_BACK_NOTE.format(
            failed=memory_loader.one_line(failed),
            how=how,
            model=memory_loader.one_line(cfg.model or "the provider default"),
        )
        messages.append({"role": "user", "content": note})
    return True


def switch_to_fallback_model(console: Console, cfg: Config, client, e: BackendError) -> bool:
    """Move this session to the first FREE fallback of its own provider that the
    live catalog still lists, when the model is confirmed gone (404). Once per
    session, so a broken catalog cannot loop. Never switches to a candidate that
    isn't free (see _is_free_model). Returns True when the caller should retry.

    404 only: an exhausted retry budget does not switch, because the backend
    already walks every model of both providers before a request fails, so a
    switch would only add a second ~13-minute retry round on the same key."""
    detail = str(e)
    gone = looks_like_model_gone(detail)
    if not gone or getattr(cfg, "_fallback_done", False):
        return False
    cfg._fallback_done = True
    dead = cfg.model or "the provider default"
    try:
        catalog = client.list_models(cfg.provider)
    except Exception:  # the catalog itself is unreachable: fall back blind
        catalog = {}
    live = set()
    providers = catalog.get("providers") if isinstance(catalog, dict) else None
    if isinstance(providers, dict):
        live = set((providers.get(cfg.provider) or {}).get("models") or [])
    reason = f"'{dead}' is not answering ({cfg.provider} no longer has it)"
    from minni_code.core.config import NVIDIA_FALLBACK_MODELS

    if cfg.provider in ("local", "pro", "anthropic"):
        # A cloud model id means nothing to the user's own server, and the plan says the fix.
        # On their Anthropic key every model is paid: only the one they picked.
        # MinniCode Pro runs only the model the person picked of its three: no other one stands in.
        candidates = []
    elif cfg.provider == "nvidia":
        candidates = NVIDIA_FALLBACK_MODELS
    else:
        candidates = cfg.fallback_models
    for candidate in candidates:
        if candidate == cfg.model:
            continue
        if not _is_free_model(candidate, cfg.provider):
            continue
        if live and candidate not in live:
            continue
        cfg.model = candidate
        ui.print_hint(
            console,
            f"{reason}; switched this session to {candidate}. /model default goes back once "
            "it is restored.",
        )
        return True
    return False


def _note_router_fallback(console: Console, cfg: Config, result: dict) -> None:
    """The plan's per-request fallback chain (llm/plan.py) can
    silently answer with a different free model than the one requested, when
    the requested one is failing. Separate from switch_to_fallback_model
    above: this never changes cfg.model, it is a router-level decision for
    this one request only, so it is worth a one-line note the first time it
    happens each session rather than repeating on every turn that stays on
    the fallback."""
    actual = result.get("model")
    cfg._standing_in = None
    if not actual or actual == cfg.model:
        return
    if getattr(cfg, "provider", None) == "claude" and result.get("provider") == "claude":
        # Claude on a key source's key answers under its full id: "haiku" is claude-haiku-5-5,
        # the same model (else the note says "haiku was unavailable, answered by
        # claude-haiku-5-5"). Another model that stood in is still said.
        if actual == claudecli.full_id(cfg.model):
            return
    if getattr(cfg, "provider", None) == "anthropic" and actual == anthropic_api.full_id(cfg.model):
        return  # "sonnet" is claude-sonnet-5-6
    why = result.get("passed_over") or "was unavailable"  # llm/plan.py's reason, when known
    if cfg.model:
        # Kept for the status line and the next message: when the chosen model is busy on
        # every call, the note shows once, and without this the stand-in claims to be the
        # chosen model ("Already on moonshotai/kimi-k3.1-pro").
        cfg._standing_in = {
            "chosen": (getattr(cfg, "provider", None), cfg.model),
            "provider": result.get("provider") or cfg.provider,
            "model": actual,
            "why": why,
        }
    pair = (cfg.model, actual)
    if getattr(cfg, "_router_fallback_hinted_pair", None) == pair:
        return
    cfg._router_fallback_hinted_pair = pair
    requested_label = cfg.model or "the provider default"
    on = f" on {result['provider']}" if result.get("provider") else ""
    console.print(f"[dim]({requested_label} {why}, answered by {actual}{on})[/dim]")


def standing_in(cfg: Config) -> Optional[dict]:
    """The model answering in place of the chosen one, from the session's latest reply, or None.
    Only while the chosen model is still the one set: a switch ends it."""
    seen = getattr(cfg, "_standing_in", None)
    if seen and seen["chosen"] == (cfg.provider, cfg.model):
        return seen
    return None


def standing_in_label(cfg: Config) -> str:
    """'Kimi K3.1 Pro busy' for the status line while another model answers for it, else ''."""
    seen = standing_in(cfg)
    if not seen:
        return ""
    name = ui.model_status(*seen["chosen"]).split(" · ")[0]
    return f"{name} {'busy' if 'busy' in seen['why'] else 'unavailable'}"


STAND_IN_NOTE = (
    "\n\n(MinniCode: the chosen model {chosen} {why}, so your replies come from {actual}, "
    "standing in. Do not say you are {chosen}; if asked which model answers, say {actual}.)"
)


# The note as a pattern, from its own template, so a resumed transcript and a session's title
# leave it out (transcript.user_text): MinniCode wrote it, the person did not. Only at the very
# end of the message, and each value on one line, so words the person typed that look like it
# stay (a DOTALL ".+?" could hide typed text).
_STAND_IN_RE = re.compile(
    "[^\n]+?".join(re.escape(part) for part in re.split(r"\{\w+\}", STAND_IN_NOTE)) + r"\s*\Z"
)


def without_stand_in_note(text: str) -> str:
    """`text` without the stand-in line MinniCode added to it."""
    return _STAND_IN_RE.sub("", text)


def _stand_in_note(cfg: Config) -> str:
    """The line the next message carries while another model stands in, so the stand-in does
    not claim the chosen model's name."""
    seen = standing_in(cfg)
    if not seen:
        return ""
    return STAND_IN_NOTE.format(chosen=cfg.model, why=seen["why"], actual=seen["model"])


def _report_backend_error(console: Console, cfg: Config, e: BackendError) -> None:
    ui.print_error(console, str(e))
    if (
        "(HTTP 429)" in str(e)
        or _retry_budget_exhausted(str(e))
        or str(e).startswith(BUDGET_EXHAUSTED_PREFIX)
    ):
        extensions.tracker().quota()  # the provider refused for lack of requests or credit
    if "your local model server" in str(e).lower():
        return  # llm/plan.py's local messages already say the fix; a cloud hint would mislead
    if "rejected your key" in str(e) or "no NVIDIA key" in str(e):
        # The error already says where to change the key; a hint would say it twice.
        return
    if (
        "your own OpenRouter key" in str(e)
        or "your own NVIDIA or OpenRouter key" in str(e)
        or "no OpenRouter key" in str(e)
    ):
        ui.print_hint(console, "Open /settings and pick OpenRouter key to add or replace it.")
        return
    if looks_like_context_overflow(str(e)):
        ui.print_hint(
            console,
            "The conversation no longer fits the model's context window. Run /compact to "
            "summarize older turns (or /clear to start over), then resend.",
        )
        return
    if looks_like_model_gone(str(e)):
        ui.print_hint(
            console,
            f"'{cfg.model or 'the provider default'}' may have been retired from "
            f"{cfg.provider}'s free catalog. Run /models to see what's live, then "
            "/model <id> (or /model default) and resend.",
        )


def _daily_budget(stats: Optional[dict], client) -> Optional[dict]:
    """{"day_used", "day_limit"} for this key: the backend's own count when it
    caps the key (the shared key), else MinniCode's local count of the user's
    OpenRouter key (requests_today). None when nothing caps the day, which
    includes a user with an NVIDIA key: NVIDIA has no daily cap and the backend
    moves to it when OpenRouter's day runs out, so there is no wall to stop at."""
    backend = (stats or {}).get("budget")
    if backend and backend.get("day_limit"):
        return backend
    if getattr(client, "has_nvidia_key", False):
        return None
    if not _on_free_model(client):
        return None  # a paid OpenRouter model has no daily cap: no count, no stop
    counter = getattr(client, "counter", None)
    return counter.snapshot() if counter is not None else None


def _on_free_model(client) -> bool:
    """Whether the session's OpenRouter model is a ":free" one, the only kind OpenRouter caps
    by the day: the model that last answered, else the one asked for, else the session's."""
    answered = getattr(client, "answered", None) or {}
    asked = answered.get("asked") or (None, None)
    model = str(answered.get("model") or asked[1] or getattr(client, "model", "") or "")
    return not model or model.endswith(":free")


def _claude_cli(cfg) -> bool:
    """A claude session on the person's own `claude` sign-in; False when a key source runs Claude
    on its own key (extensions.KeySource.claude_key)."""
    return getattr(cfg, "provider", None) == "claude" and not extensions.keys().claude_key()


def _warn_budget_once(
    console: Console, stats: Optional[dict], client, provider: str = "", one_shot: bool = False
) -> None:
    """Once per session each: the OpenRouter day nearly spent, and a Claude plan window
    nearly spent. Each says how to keep working. A one-shot run (`-p`) has no status line and
    no next message, so it gets the share and a flag instead."""
    if stats is None:
        return
    if provider == "claude":
        info = claudecli.LAST_LIMIT
        share = claudecli.limit_share(info)
        # Claude's own warning counts only when no share came with it: with "25% used" beside
        # it the line would say "close to your limit".
        close = bool(info) and (
            share >= 0.8 if share is not None else info.get("status") == "allowed_warning"
        )
        if close and not stats.get("claude_limit_warned"):
            stats["claude_limit_warned"] = True
            # The status line says only "Claude Subscription", so this one
            # warning carries the share; the window and its reset are in /status.
            console.print()
            kind = claudecli.limit_kind(info)
            used = f" ({round(share * 100)}% used)" if share is not None else ""
            if one_shot:
                console.print(
                    f"[yellow]You are close to your Claude {kind} limit{used}. --provider "
                    "nvidia or --provider openrouter keeps you working when it runs out.[/yellow]"
                )
                return
            console.print(
                f"[yellow]You are close to your Claude {kind} limit{used}; /status shows when "
                "it resets. /provider nvidia or /provider openrouter keeps you working when it "
                "runs out.[/yellow]"
            )
        return
    budget = _daily_budget(stats, client)
    if not budget or stats.get("budget_warned_last"):
        return
    used, limit = budget.get("day_used"), budget.get("day_limit")
    if limit and used is not None and limit - used <= BUDGET_WARN_LAST:
        stats["budget_warned"] = stats["budget_warned_last"] = True
        left = max(0, limit - used)
        console.print(
            f"[yellow]Only {left} model requests are left today on this key. Add a free "
            "NVIDIA key in /settings to keep working.[/yellow]"
        )
        return
    if stats.get("budget_warned"):
        return
    if limit and used is not None and used / limit >= BUDGET_WARN_SHARE:
        stats["budget_warned"] = True
        # requests_today: "a new UTC day starts from zero" (OpenRouter's day is UTC).
        if getattr(client, "has_nvidia_key", False):
            hint = " Switch with /provider nvidia to keep going."
        else:
            hint = " It resets at midnight UTC; a free NVIDIA key (/settings) keeps you working."
        console.print(
            f"[yellow]{used} of today's {limit} model requests on this key are used."
            f"{hint}[/yellow]"
        )


def _parse_call(tc: dict) -> tuple[Optional[str], str, Optional[dict], Optional[str]]:
    """(name, raw arguments, parsed args or None, error text or None)."""
    func = tc.get("function") or {}
    name = func.get("name")
    raw_args = func.get("arguments") or "{}"
    if not name:
        return name, raw_args, None, "Malformed tool call from the model: missing function name."
    try:
        args = json.loads(raw_args) if raw_args != "null" else {}
    except json.JSONDecodeError as bad:
        e = bad
        args = tool_args.closed_once_too_often(raw_args)
    if args is None:
        near = raw_args[max(0, e.pos - 60) : e.pos + 20]
        return (
            name,
            raw_args,
            None,
            f"Invalid JSON arguments from model: {e}. Nothing ran. Near: {near!r}. Inside a JSON "
            'string every double quote is written \\" and every backslash \\\\, also at the '
            "string's end. Send the whole call again.",
        )
    if not isinstance(args, dict):
        return name, raw_args, {}, None
    args = tool_args.without_its_own_name(TOOL_SCHEMAS, name, args)
    if name not in EXECUTORS:
        # One of the call's own values in the name's place: the tool its arguments fit.
        name = tool_args.misnamed(TOOL_SCHEMAS, name, args) or name
    args = _unquoted(name, args)
    return name, raw_args, tool_args.unglued(TOOL_SCHEMAS, name, args, EXECUTORS.get(name)), None


def _unquoted(name: str, args: dict) -> dict:
    """The arguments with a list or object the model sent as JSON text made one again, where the
    tool's schema asks for one (without it, update_todos can be refused for a list sent as
    text)."""
    schema = next((t["function"] for t in TOOL_SCHEMAS if t["function"]["name"] == name), None)
    properties = ((schema or {}).get("parameters") or {}).get("properties") or {}
    kinds = {"array": list, "object": dict}
    for key, value in args.items():
        declared = (properties.get(key) or {}).get("type")
        if isinstance(value, str) and declared in ("integer", "boolean"):
            # A model may send read_file's start_line as "1", which otherwise fails
            # with "unsupported operand type(s) for -: 'str' and 'int'".
            text = value.strip().lower()
            if declared == "integer" and re.fullmatch(r"[+-]?\d+", text):
                args = {**args, key: int(text)}
            elif declared == "boolean" and text in ("true", "false"):
                args = {**args, key: text == "true"}
            continue
        kind = kinds.get(declared)
        if kind is None or not isinstance(value, str):
            continue
        try:
            parsed = json.loads(value)
        except ValueError:
            continue
        if isinstance(parsed, kind):
            args = {**args, key: parsed}
    return args


KEPT_REPLY = "(the reply above stands; only the step after it failed)"


def _turn_failed(
    console: Console, messages: list[dict], start: dict, st, why: str, error=None
) -> None:
    """The turn cannot go on. When it had already given its reply and nothing finished after it
    (the call was only a follow-up step's: save what was learned, look at the window), the turn
    is kept up to that reply; otherwise its message and finished steps stay (_keep_finished).

    Without this, a refactor done, tested, committed and reported would be dropped from the
    conversation whole when only the later request to save what was learned failed."""
    answered = getattr(st, "answered", None)
    if answered is not None:
        for i in range(len(messages) - 1, -1, -1):
            if messages[i] is answered:
                if any(m.get("role") == "tool" for m in messages[i + 1 :]):
                    break  # the follow-up did some work of its own
                del messages[i + 1 :]
                console.print(f"[dim]{KEPT_REPLY}[/dim]")
                return
    _keep_finished(console, messages, start, why, error)


def _prefetch_run(cfg: Config, parsed: list, start: int) -> dict:
    """Results for the run of PARALLEL_SAFE_TOOLS calls starting at `start`,
    run side by side, keyed by index. Empty when the run is a single call."""

    def eligible(i):
        name, _, _, error = parsed[i]
        return error is None and name in PARALLEL_SAFE_TOOLS and name in EXECUTORS

    end = start
    while end < len(parsed) and eligible(end):
        end += 1
    if end - start < 2:
        return {}
    with ThreadPoolExecutor(max_workers=min(MAX_PARALLEL_TOOLS, end - start)) as pool:
        futures = {
            i: pool.submit(_invoke_tool, cfg, parsed[i][0], parsed[i][2]) for i in range(start, end)
        }
    return {i: f.result() for i, f in futures.items()}


# An answer that stays a part of one, after it was asked for whole and for its rest.
BROKE_OFF = (
    "The answer above is not whole: the connection to the model ended before it did. Type "
    "continue to get the rest."
)
CUT_AT_LIMIT = (
    "The answer above is not whole: it reached the reply limit (max_tokens). Type continue to get "
    "the rest."
)
NOT_WHOLE_NOTE = "(This answer broke off here.)"


def _calls_are_whole(tool_calls: list) -> bool:
    """Every call's arguments are readable, so a cut answer's calls can run as they are."""
    try:
        return all(
            tc.get("id") and isinstance(json.loads(tc["function"]["arguments"] or "{}"), dict)
            for tc in tool_calls
        )
    except (KeyError, TypeError, ValueError):
        return False


# For the step the person stopped at (q or Esc) and the calls after it in the same reply. The
# session goes on, so the model must not read that it ended.
STOPPED_HERE = "Not done: the user stopped the turn here."


def _run_tool_calls(
    console: Console,
    cfg: Config,
    auto: AutoApprove,
    messages: list[dict],
    tool_calls: list[dict],
    history: Optional[FileHistory],
    stats: Optional[dict],
    loaded_nested_memory: Optional[set],
    batch_call_signatures: list,
    client=None,
    session_usage: Optional[dict] = None,
) -> bool:
    """Run one round's tool calls in order, appending each result. Returns True
    if the user quit the session at an approval prompt. Esc between or during
    calls raises interrupt.Interrupted; the caller closes the round. Several
    read-only calls in a row run side by side (_prefetch_run); their results
    are still printed and appended in the model's order."""
    quit_requested = False
    parsed = [_parse_call(tc) for tc in tool_calls]
    prefetched: dict = {}
    for i, tc in enumerate(tool_calls):
        interrupt.check()
        name, raw_args, args, error = parsed[i]
        call_id = str(tc.get("id") or "")
        started = time.monotonic()
        events.emit(events.ToolCallStarted(call_id, str(name or "")))

        signature = (name, raw_args if error is not None else json.dumps(args, sort_keys=True))
        failed_before = _failed_this_turn(stats).get(signature)
        ended = None  # how its command ended, from the code that ran it (tools/ran.py)
        if quit_requested:
            tool_result = STOPPED_HERE
        elif folder_move.pending():
            tool_result = folder_move.NOT_RUN.format(folder=folder_move.pending())
        elif failed_before is not None:
            tool_result = toolresult.Failure(
                REPEAT_REFUSED.format(error=_first_line(failed_before, 200))
            )
            batch_call_signatures.append(signature)
            if stats is not None:
                stats["repeats_refused"] = stats.get("repeats_refused", 0) + 1
        elif name in PARALLEL_SAFE_TOOLS and _same_read(stats, messages, signature):
            tool_result = SAME_READ
            batch_call_signatures.append(signature)  # still a repeat to the loop's checks
            ui.print_tool_call(console, name, args)
            console.print("[dim](same as above; not sent again)[/dim]")
            if stats is not None:
                stats["reads_reused"] = stats.get("reads_reused", 0) + 1
        elif name == "read_file" and _unchanged_read(cfg, stats, messages, signature, args):
            tool_result = UNCHANGED_READ
            _note_known(auto.known_files, cfg.root, name, args, frozenset())
            ui.print_tool_call(console, name, args)
            console.print("[dim](unchanged since it was read; not sent again)[/dim]")
            if stats is not None:
                stats["reads_reused"] = stats.get("reads_reused", 0) + 1
        elif error is not None:
            tool_result = toolresult.Failure(error)
            batch_call_signatures.append((name, raw_args))
            if stats is not None:
                stats["malformed_tool_calls"] = stats.get("malformed_tool_calls", 0) + 1
        else:
            # Canonical (name, sorted-key JSON) pair for oscillation detection:
            # every call, whether it succeeds or errors, since a model stuck
            # repeating a failing call is the same failure as repeating a
            # succeeding one.
            batch_call_signatures.append((name, json.dumps(args, sort_keys=True)))
            if stats is not None:
                stats["tool_calls"] = stats.get("tool_calls", 0) + 1
            if i not in prefetched:
                with ui.working(console):
                    prefetched = _prefetch_run(cfg, parsed, i)
            ran_record.clear()
            try:
                tool_result = _execute_tool(
                    console,
                    cfg,
                    auto,
                    name,
                    args,
                    history,
                    loaded_nested_memory,
                    prefetched.get(i),
                    client,
                    session_usage,
                )
                ended = ran_record.last()
            except SessionQuit:
                quit_requested = True
                tool_result = STOPPED_HERE
            except interrupt.Interrupted:
                # The started call still gets its end, so an observer never holds an open call.
                capture_fields.of(stats).tool_finished(name, args, True, None, stopped=True)
                elapsed = round(time.monotonic() - started, 3)
                events.emit(events.ToolCallFinished(call_id, str(name or ""), False, elapsed, 0))
                raise
            if stats is not None and _counts_as_test_run(cfg, name, args, tool_result):
                stats["tests_run_this_turn"] = True
                if _one_file_test_run(stats, name, args):
                    hinted = f"{tool_result}{chr(10)}{ONE_TEST_RUN_HINT}"
                    tool_result = toolresult.ended(hinted, toolresult.failed(tool_result))

        failed = toolresult.failed(tool_result)
        if failed and stats is not None:
            stats["failed_tool_calls"] = stats.get("failed_tool_calls", 0) + 1
        if not failed and name not in PARALLEL_SAFE_TOOLS:
            refused_calls = _failed_this_turn(stats)
            for later in [s for s in refused_calls if s[0] in MAY_WORK_LATER]:
                del refused_calls[later]
        if not failed and stats is not None and name == "look":
            stats["looked_since_edit"] = True
        if not failed and stats is not None and not _reused(tool_result):
            _note_work(stats, str(name or ""), args if isinstance(args, dict) else {})
        if not failed and stats is not None and name in CHANGES_FILES:
            stats["files_changed_this_turn"] = True
            stats["looked_since_edit"] = False
            stats["edits_since_todos"] = stats.get("edits_since_todos", 0) + 1
        if not failed and stats is not None and name == "update_todos":
            stats["edits_since_todos"] = 0
        if not quit_requested:
            _note_save(cfg, stats, str(name or ""), args, tool_result, failed)
        # A write refused until the file is read is not kept as a failed call: the same one may
        # go through after that.
        waits = failed and any(
            text.partition("{path}")[2] in str(tool_result)
            for text in (UNREAD_REFUSED, CHANGED_REFUSED)
        )
        if waits:
            _reads_this_turn(stats).clear()  # the read it asks for is a new one
        noted = failed and failed_before is None and not waits
        if noted and not quit_requested and stats is not None:
            tool_result = toolresult.Failure(
                _note_failure(stats, signature, str(name or ""), str(tool_result))
            )
        capture_fields.of(stats).tool_finished(name, args, failed, tool_result, ended=ended)
        messages.append(toolresult.message(tc.get("id"), tool_result))
        events.emit(  # after the result is in the conversation, which is saved on this event
            events.ToolCallFinished(
                call_id,
                str(name or ""),
                ok=not failed,
                seconds=round(time.monotonic() - started, 3),
                result_chars=len(str(tool_result or "")),
            )
        )
        if error is None and not quit_requested:
            _note_read(stats, name, signature, tc.get("id"), tool_result, failed)
            _keep_read(cfg, stats, name, signature, tc.get("id"), args, tool_result, failed)
        if (
            (name == "mcp_add" and str(tool_result).startswith("Added MCP server"))
            or (name == "github_token" and "Set up GitHub" in str(tool_result))
            or (name in SELF_TOOLS and not failed and not was_declined(tool_result))
        ):
            if name in SELF_TOOLS:
                # The user asked for this change: in force from the next request. The tool's
                # result, shown under its call, says what changed, where, and how to undo it.
                custom_levels.unpin()
            # The MCP SERVERS block of the system prompt now holds the new server.
            messages[0] = {"role": "system", "content": load_system_prompt(cfg)}
    # A shell command stopped by Esc returns its partial output as a normal
    # result; this is where the round actually stops.
    interrupt.check()
    return quit_requested


INTERRUPTED_NOTE = "(interrupted by the user)"
STOPPED_BY_CTRL_C = (
    "(stopped with Ctrl+C: your message and the finished steps are kept. Type continue to go on, "
    "or say what to do instead)"
)


CANCELLED = (
    "(cancelled: your message and the finished steps are kept. Type continue to go on, or say what "
    "to do instead)"
)


def _interrupted_text(e: Exception) -> str:
    partial = (getattr(e, "partial", "") or "").strip()
    return f"{partial}\n{INTERRUPTED_NOTE}" if partial else INTERRUPTED_NOTE


def _close_interrupted_round(messages: list[dict]) -> None:
    """Esc or Ctrl+C stopped a turn, perhaps part way through a tool round. Every
    call the model asked for must still get a result, or history is invalid for every
    later request: the finished ones keep theirs, the rest are marked, and a short
    assistant note keeps user/assistant alternation for the user's next message."""
    _close_round(messages, 0, "Interrupted by the user before this finished.")
    _end_reply(messages, INTERRUPTED_NOTE)


@dataclass
class _LoopState:
    """One message's loop bookkeeping, in one place instead of eight loose flags."""

    turns: int = 0
    continues_used: int = 0
    batch_made_progress: bool = False
    batch_call_signatures: list = field(default_factory=list)
    test_nudged: bool = False
    # The one closing question of a message was asked: run the tests, look at it, say what is not
    # verified, or save what was learned (_ask_after).
    asked_after: str = ""
    held: Optional[ui.HeldReply] = None  # the answer, printed after what that question brings
    open_work_nudges: int = 0
    problems_nudged: bool = False
    malformed_retried: bool = False
    empty_answers: int = 0  # before anything was done for the message
    length_nudged: bool = False
    cut_nudges: int = 0  # the same for answers the connection cut
    repeat_nudged: bool = False
    unasked: dict = field(default_factory=dict)  # tool: calls in a row nobody could say yes to
    withheld: set = field(default_factory=set)  # tools not offered again (_withhold_refused)
    overflow_compacted: bool = False
    steps: int = 0
    todo_nudged: bool = False
    closing_nudged: bool = False
    # The turn's reply, once a nudge after it kept the loop going (_turn_failed).
    answered: Optional[dict] = None
    checks_nudged: int = 0  # the user's must-hold rules (custom/checks.py), MAX_NUDGES a turn
    finish_hooked: bool = False  # the user's finish hooks ran (custom/hooks.py)
    # The person asked for something to be remembered, in the message or while it ran.
    asked_to_save: bool = False
    preference: bool = False  # the message reads like a lasting preference
    only_rules: bool = False  # the message is a rule for later and orders no work now
    save_nudged: bool = False
    not_saved_said: bool = False
    stopped: str = ""  # why MinniCode ended the turn early, as the person read it (_stop)
    # The answer a reply brought after closing the todo list: shown once its call has run.
    closing: str = ""
    extension_nudged: bool = False
    read_nudges: int = 0
    one_read_rounds: int = 0
    batch_hinted: bool = False
    todo_alone_hinted: bool = False
    stale_todo_hints: int = 0
    todos_at_start: list = field(default_factory=list)
    failure_streak: int = 0
    failure_nudged: bool = False
    background: Optional[BackgroundSummary] = None
    background_cut: Optional[dict] = None  # the message the background summary cuts at

    def show_reply(self) -> None:
        held, self.held = self.held, None
        if held is not None:
            held.show()

    def reply_stays(self) -> None:
        held, self.held = self.held, None
        if held is not None:
            held.stays()

    def pause_reply(self) -> None:
        if self.held is not None:
            self.held.pause()

    def new_batch(self) -> None:
        self.continues_used += 1
        self.turns = 1
        self.batch_made_progress = False
        self.batch_call_signatures = []


def _may_ask_after(st: _LoopState) -> bool:
    """A closing question may follow this reply."""
    from minni_code.safety import child_rules

    return not (st.asked_after or shell.ONE_SHOT or child_rules.is_child())


def _only_saves(st: _LoopState, calls: Optional[list]) -> bool:
    """No call, or only what the question about saving asked for."""
    names = {(c.get("function") or {}).get("name") for c in calls or []}
    return not names or (st.asked_after == "facts" and names == {"save_memory"})


def _may_ask_for_the_rest(st: _LoopState, was_cut: bool) -> bool:
    """Counts one more request for the rest of a reply; False when it was asked for enough."""
    if was_cut:
        st.cut_nudges += 1
        return st.cut_nudges <= CUT_NUDGES_MAX
    asked, st.length_nudged = st.length_nudged, True
    return not asked


def _facts_aside(
    console: Console,
    cfg: Config,
    auto: AutoApprove,
    client,
    messages: list[dict],
    turn_from: int,
    session_usage: Optional[dict],
) -> bool:
    """The project facts step asked aside: the model gets the record of the turn and
    save_memory alone, its saves run as any save does, and the turn ends there with no
    further call. False when it could not be asked aside."""
    from minni_code.memory import project_facts

    schema = [t for t in TOOL_SCHEMAS if t["function"]["name"] == "save_memory"]
    reply = _asked_aside(
        cfg, client, messages, turn_from, project_facts.NUDGE, session_usage, tools=schema
    )
    if reply is None:
        return False
    calls = [
        tc
        for tc in reply.get("tool_calls") or []
        if (tc.get("function") or {}).get("name") == "save_memory"
    ][: project_facts.MAX_SAVES]
    messages.append({"role": "user", "content": project_facts.NUDGE})
    if not calls:
        text = (reply.get("content") or "").strip() or "Nothing to save."
        messages.append({"role": "assistant", "content": text, "tool_calls": None})
        return True
    messages.append({"role": "assistant", "content": None, "tool_calls": calls})
    for tc in calls:
        raw = (tc.get("function") or {}).get("arguments")
        try:
            args = json.loads(raw) if isinstance(raw, str) else dict(raw or {})
        except (ValueError, TypeError):
            args = None
        if not isinstance(args, dict):
            result = toolresult.Failure(
                "Tool error: the arguments were not a JSON object. Nothing was saved."
            )
        else:
            result = _execute_tool(
                console, cfg, auto, "save_memory", args, client=client, session_usage=session_usage
            )
        messages.append(toolresult.message(tc.get("id"), result))
    messages.append({"role": "assistant", "content": "Saved.", "tool_calls": None})
    return True


def _facts_due(
    cfg: Config,
    auto: AutoApprove,
    messages: list[dict],
    stats: Optional[dict],
    reply: dict,
    turn_from: int,
    calls_before: int,
) -> bool:
    """Once a session: a turn that did real work in a project with almost nothing saved ends
    with one request to save what the model found out (project_facts.py). Never in a one-shot run
    or a child agent, never while the model waits on the person's answer, and never after the
    session read outside text, when a save would ask."""
    from minni_code.memory import project_facts
    from minni_code.safety import child_rules
    from minni_code.tools.fs import root_is_allowed

    if stats is None or shell.ONE_SHOT or child_rules.is_child():
        return False
    if _asks_the_user(reply.get("content")) or not root_is_allowed(cfg.root):
        return False
    calls = stats.get("tool_calls", 0) - calls_before
    outside = bool(getattr(auto, "read_outside", False))
    return project_facts.due(cfg.root, stats, messages[turn_from:], calls, outside)


def _facts_nudge(
    console: Console,
    cfg: Config,
    auto: AutoApprove,
    messages: list[dict],
    stats: dict,
    turn_from: int,
    client=None,
    session_usage: Optional[dict] = None,
) -> bool:
    """Ask for what _facts_due found due. True when the question went into the conversation (the
    loop goes on)."""
    from minni_code.memory import project_facts

    stats["facts_nudged"] = True
    console.print(f"[dim]{project_facts.SAID}[/dim]")
    events.emit(events.Nudged("facts"))
    if client is not None and _facts_aside(
        console, cfg, auto, client, messages, turn_from, session_usage
    ):
        return False  # asked aside and saved: the turn ends here
    messages.append({"role": "user", "content": project_facts.NUDGE})
    return True


def _save_nudge(
    console: Console,
    cfg: Config,
    messages: list[dict],
    st: _LoopState,
    stats: Optional[dict],
    reply: dict,
) -> bool:
    """Once a message: it asked for something to be remembered, or the reply says it was, and
    nothing was saved. Returns True when the nudge was added (the loop goes on). Never after
    the person said no to the save, and never in a child agent."""
    from minni_code.safety import child_rules

    if st.save_nudged or child_rules.is_child():
        return False
    if save_check.DECLINED in save_check.outcomes(stats):
        return False
    if not _nothing_saved(st, stats, str(reply.get("content") or "")):
        return False
    if not any(t["function"]["name"] == "save_memory" for t in session_tool_schemas(cfg)):
        return False  # the person turned the tool off
    st.save_nudged = True
    messages.append({"role": "user", "content": save_check.NUDGE})
    console.print(f"[dim]{save_check.SAID}[/dim]")
    events.emit(events.Nudged("save"))
    return True


def _deliver_looks(console: Console, messages: list[dict], since: int) -> int:
    """At a step boundary: the pictures look took this step go to the model as one message
    of MinniCode's own (a tool result carries text only), joined to a user message already
    added at this boundary. Returns how many went."""
    from minni_code.tools import look

    markers = look.take_pending()
    if not markers:
        return 0
    for marker in markers:
        # Said on screen every time: a picture of a window leaves the computer.
        console.print(f"[yellow]{look.sent_note(marker)}[/yellow]")
    content = look.LOOK_PREFIX + "\n" + "\n".join(markers)
    last = messages[-1] if messages else {}
    if len(messages) - 1 >= since and last.get("role") == "user":
        messages[-1] = {**last, "content": f"{last.get('content') or ''}\n\n{content}"}
    else:
        messages.append({"role": "user", "content": content})
    return len(markers)


def _deliver_steering(
    console: Console, cfg: Config, messages: list[dict], loaded: Optional[set], since: int
) -> str:
    """At a step boundary: the messages the user sent while the turn ran (Enter while it
    worked, interrupt.take_steering) go into the history as one user message, at the end, so
    no earlier message is rewritten and a cached prefix stays valid. A nudge added at this same
    boundary (index >= since) is joined rather than followed by a second user message, for
    chat templates that insist on alternation. Returns the delivered text ('' for none)."""
    texts = interrupt.take_steering()
    if not texts:
        return ""
    agents, own = extensions.current().split_messages(texts)
    joined = "\n\n".join(own)
    attach = STEER_ATTACH
    if own and attach is not None:
        joined = attach(joined)
    console.print()  # set off from the tool result above, as a typed message is
    for text in texts:
        # On the same band as a typed prompt, so it reads as the person's.
        console.print(ui.sent_prompt(f"{text}  (sent while working)", ui._line_width()))
    parts = [STEER_PREFIX + _user_content(console, cfg, joined, loaded)] if own else []
    if agents:
        # Never through _user_content: another agent's words must not fire a memory or a skill.
        parts.append(agents)
    content = "\n\n".join(parts)
    last = messages[-1] if messages else {}
    if len(messages) - 1 >= since and last.get("role") == "user":
        messages[-1] = {**last, "content": f"{last.get('content') or ''}\n\n{content}"}
    else:
        messages.append({"role": "user", "content": content})
    events.emit(events.SteeringDelivered(len(texts)))
    return joined or NOT_THE_USERS


def _batch_checkpoint(
    console: Console,
    cfg: Config,
    client: MinniClient,
    messages: list[dict],
    session_usage: dict,
    stats: Optional[dict],
    loaded_nested_memory: Optional[set],
    st: _LoopState,
) -> bool:
    """Every MAX_TOOL_TURNS calls: start another batch if this one made real
    progress (see MAX_TOOL_TURNS's comment), else stop. Returns True to stop."""
    if st.continues_used >= MAX_AUTO_CONTINUES:
        _stop(
            console,
            st,
            f"Hit the {TOTAL_TOOL_TURNS_CEILING}-tool-call ceiling for this message "
            "without finishing -- stopping here rather than looping forever. Send "
            "another message to continue (the conversation so far is kept).",
        )
        return True
    # Oscillation only overrides a batch the error-based check alone would have
    # called "progress": a model repeating the same successful call is the gap
    # this closes. A batch that failed on pure error grounds stops at once.
    if st.batch_made_progress and _batch_is_oscillating(st.batch_call_signatures):
        if _nudge_or_stop_repeat(console, messages, st):
            return True
    elif not st.batch_made_progress:
        _stop(
            console,
            st,
            f"The last {MAX_TOOL_TURNS} tool calls all came back as errors or "
            "refusals, so this is stopping instead of continuing automatically. "
            "Send another message to continue (the conversation so far is kept).",
        )
        return True

    budget = _daily_budget(stats, client)
    if budget:
        day_used, day_limit = budget.get("day_used"), budget.get("day_limit")
        if day_limit and day_used is not None and day_used / day_limit >= 0.9:
            _stop(
                console,
                st,
                f"stopping: close to today's free-tier limit ({day_used}/{day_limit} "
                "requests used). Send another message to continue (the conversation "
                "so far is kept).",
            )
            return True

    if should_compact(messages, _compact_point(cfg, client)):
        _compact_in_place(
            console, cfg, client, messages, session_usage, stats, loaded_nested_memory
        )
    st.new_batch()
    console.print("[dim]Still working...[/dim]")  # no "round 3 of 4"
    return False


def _run_tool_loop(
    console: Console,
    cfg: Config,
    client: MinniClient,
    auto: AutoApprove,
    messages: list[dict],
    session_usage: dict,
    history: Optional[FileHistory] = None,
    stats: Optional[dict] = None,
    loaded_nested_memory: Optional[set] = None,
    nudge_tests: bool = True,
    todos_from_host: bool = False,
) -> bool:
    """The tool loop of one message (_drive_tool_loop), with a background summary that is
    still running when the loop ends, however it ends, dropped. todos_from_host: the todo
    list was set for this message by MinniCode (/go), so its items count as this message's
    for the todo nudge."""
    # A list finished in an earlier message is over: kept, it would show, crossed out, under the
    # spinner of every later one. One with open items stays.
    items = todo.current_todos()
    if items and not todos_from_host and all(i.get("status") == "done" for i in items):
        todo.clear_todos()
    st = _LoopState()
    st.todos_at_start = [] if todos_from_host else todo.current_todos()
    todo.mark_message_start(st.todos_at_start)
    try:
        return _drive_tool_loop(
            console,
            cfg,
            client,
            auto,
            messages,
            session_usage,
            history,
            stats,
            loaded_nested_memory,
            nudge_tests,
            st,
        )
    finally:
        st.show_reply()
        if stats is not None:
            stats["stopped"] = st.stopped
        if st.background is not None:
            st.background.cancel()
            st.background = None
            n = len(messages)
            events.emit(events.CompactionFinished("mid_turn", True, False, n, n))


def _drive_tool_loop(
    console: Console,
    cfg: Config,
    client: MinniClient,
    auto: AutoApprove,
    messages: list[dict],
    session_usage: dict,
    history: Optional[FileHistory],
    stats: Optional[dict],
    loaded_nested_memory: Optional[set],
    nudge_tests: bool,
    st: _LoopState,
) -> bool:
    """Keeps calling the backend and executing whatever tools it asks for,
    feeding results back, until the model stops requesting tools, the user
    quits mid-turn, a backend call fails, or the turn-cap ceiling is hit.
    session_usage is accumulated in place on every successful backend call,
    even if the loop later hits the cap or gets cancelled -- tokens already
    spent still count. `stats` (optional) receives the last call's input
    size as "context_tokens". When nudge_tests is set and the turn would
    otherwise end having changed files, run tests_command being set, and no
    run_tests call this turn, one nudge message is appended instead and the
    loop continues (counts toward the cap). Returns True if the turn
    completed normally.

    Every MAX_TOOL_TURNS calls is a checkpoint, not a stop (_batch_checkpoint).

    At each step boundary, messages the user sent while the turn ran are delivered
    (_deliver_steering); a message the model would end with something queued goes on instead.
    Rounds that all fail are counted (_check_failure_streak), and a message ending with an
    open todo list it changed gets one nudge (_todo_nudge)."""
    loop_start = history.position() if history is not None else 0
    turn_from = len(messages)  # for the project facts nudge: this turn's own messages
    calls_before = (stats or {}).get("tool_calls", 0)
    custom_checks.start_turn()
    st.asked_to_save = save_check.asks_to_save(getattr(auto, "last_message", ""))
    st.preference = looks_like_preference(getattr(auto, "last_message", ""))
    st.only_rules = own_rules.only_rules(getattr(auto, "last_message", ""))
    # The message that started this turn, kept by identity for
    # _trim_context_mid_turn; its text survives a mid-turn summary verbatim.
    anchor = messages[-1] if messages else {}
    turn_msg = anchor  # where a failed turn begins (_turn_failed); anchor moves on
    current_request = str(anchor.get("content") or "") if anchor.get("role") == "user" else ""
    # A delivered OnDemandMemory file is not part of the request: a mid-turn summary drops it
    # and sync_delivered re-arms it.
    current_request = memory_loader.without_blocks(current_request)

    def end_nudged(msg: dict) -> bool:
        """At the end of a message: one of the nudges went in, so the loop goes on."""
        if not st.extension_nudged:
            more = extensions.current().before_finish()
            if more:
                st.extension_nudged = True
                st.show_reply()
                messages.append({"role": "user", "content": more})
                return True
        if _read_it_yourself_nudge(console, cfg, messages, st, msg):
            return True
        if _save_nudge(console, cfg, messages, st, stats, msg):
            return True
        if _todo_nudge(console, messages, st, msg):
            return True
        if (
            nudge_tests
            and not (st.test_nudged or st.asked_after)
            and history is not None
            and _changed_files_this_turn(stats)
            and getattr(cfg, "test_command", None)
            and stats is not None
            and not stats.get("tests_run_this_turn")
        ):
            st.test_nudged, st.asked_after = True, "tests"
            st.show_reply()
            messages.append({"role": "user", "content": TEST_NUDGE})
            events.emit(events.Nudged("tests"))
            return True
        if nudge_tests and not st.asked_after and _look_due(cfg, stats, msg):
            st.asked_after = "look"
            st.pause_reply()
            pid = shell.background_processes()[-1]["pid"]
            messages.append({"role": "user", "content": LOOK_NUDGE.format(pid=pid)})
            console.print("[dim](asking the model to look at the window before it says so)[/dim]")
            events.emit(events.Nudged("look"))
            return True
        if nudge_tests and not st.asked_after and _look_at_a_frame_due(cfg, stats, msg):
            st.asked_after = "look"
            st.pause_reply()
            messages.append({"role": "user", "content": LOOK_FILE_NUDGE})
            console.print("[dim](asking the model to look at a frame of what it changed)[/dim]")
            events.emit(events.Nudged("look"))
            return True
        if (
            nudge_tests
            and PROBLEMS_CHECK is not None
            and not st.problems_nudged
            and history is not None
            and history.paths_since_position(loop_start)
        ):
            st.problems_nudged = True
            errors = _editor_errors(history.paths_since_position(loop_start))
            if errors:
                st.show_reply()
                messages.append({"role": "user", "content": errors})
                events.emit(events.Nudged("problems"))
                return True
        if st.checks_nudged < custom_checks.MAX_NUDGES:
            unmet = custom_checks.unmet(cfg)
            if unmet:
                # The user's must-hold rules (custom/checks.py): the turn goes on until they
                # are met or the model says why not, at most MAX_NUDGES times.
                st.checks_nudged += 1
                st.show_reply()
                custom_checks.REMINDED.extend(rule.name for rule, _ in unmet)
                names = ", ".join(sorted({rule.name for rule, _ in unmet}))
                console.print(
                    f"[dim](your standing instruction asks for more: {escape(names)})[/dim]"
                )
                nudge = "\n".join(m for _, m in unmet)
                messages.append({"role": "user", "content": nudge})
                events.emit(events.Nudged("instructions"))
                return True
        if not st.closing_nudged and st.turns > 1 and not (msg.get("content") or "").strip():
            st.closing_nudged = True
            messages.append({"role": "user", "content": CLOSING_NUDGE})
            return True
        from minni_code.safety import child_rules

        if nudge_tests and st.open_work_nudges < OPEN_WORK_NUDGES_MAX and _open_work_due(msg):
            st.open_work_nudges += 1
            st.show_reply()
            messages.append({"role": "user", "content": OPEN_WORK_NUDGE})
            console.print("[dim](the model listed work still open -- asking it to carry on)[/dim]")
            events.emit(events.Nudged("open_work"))
            return True
        facts = not st.asked_after and _facts_due(
            cfg, auto, messages, stats, msg, turn_from, calls_before
        )
        # One question a message: what was learned waits for the next one, and goes first there.
        ahead = facts and stats is not None and stats.get("facts_waited")
        if nudge_tests and not st.asked_after and not ahead and _unverified_due(stats, msg):
            st.asked_after = "unverified"
            if facts:
                facts, stats["facts_waited"] = False, True
            question = _unverified_question(stats)
            console.print("[dim](asking the model what it did not verify)[/dim]")
            events.emit(events.Nudged("unverified"))
            if st.held is not None:
                st.held.wait()
            aside = _asked_aside(cfg, client, messages, turn_from, question, session_usage)
            st.pause_reply()
            said = ((aside or {}).get("content") or "").strip()
            messages.append({"role": "user", "content": question})
            if not said:
                return True  # asked in the conversation, as before
            messages.append({"role": "assistant", "content": said, "tool_calls": None})
            ui.show_closing(console, said, cfg.provider)
        if not facts:
            st.show_reply()
        _say_not_saved(console, st, stats, msg)
        if facts:
            st.asked_after = "facts"
            st.pause_reply()
            if _facts_nudge(console, cfg, auto, messages, stats, turn_from, client, session_usage):
                return True
            st.show_reply()
        if not st.finish_hooked and not child_rules.is_child():
            st.finish_hooked = True
            ours = history.untouched() if history is not None else []
            for ran in custom_hooks.run_event(cfg.root, "finish"):
                console.print(f"[dim]{escape(custom_hooks.line(ran))}[/dim]")
            if ours:
                history.resettle(ours)
        return False

    while True:
        # Each round: an MCP server added mid-turn (mcp_add) brings mcp_tools and mcp_call.
        schemas = [t for t in session_tool_schemas(cfg) if t["function"]["name"] not in st.withheld]
        st.turns += 1
        if st.turns > MAX_TOOL_TURNS and _batch_checkpoint(
            console, cfg, client, messages, session_usage, stats, loaded_nested_memory, st
        ):
            return False

        # A run tracker's limits apply at each tool round; one set to stop ends the session
        # cleanly.
        limit_reached = extensions.tracker().limit(
            session_usage, lambda text: console.print(f"[yellow]{text}[/yellow]")
        )
        if limit_reached:
            _stop(console, st, limit_reached)
            return False
        extensions.tracker().model(session_usage, cfg.model)
        st.steps += 1
        events.emit(events.StepStarted(st.steps, str(cfg.model or "")))
        try:
            closing, st.closing = st.closing, ""
            worked = _changed_files_this_turn(stats) or (stats or {}).get("tool_calls", 0) > (
                calls_before
            )
            # Only where a closing question may follow: it is printed after what that brings.
            hold = {"hold": True} if worked and _may_ask_after(st) else {}
            if closing:  # the answer came with the last round (claudecli._closing_text)
                result = ui.show_closing(console, closing, cfg.provider, **hold)
            else:
                result = ui.stream_assistant(
                    console,
                    client,
                    messages,
                    schemas,
                    cfg.provider,
                    cfg.model,
                    cfg.max_tokens,
                    # Only when on: a stand-in screen (tests, rigs) need not know the switch.
                    **({"thinking": True} if thinks(cfg, st) else {}),
                    **hold,
                )
            st.held = (result or {}).get("held") or st.held
        except interrupt.Interrupted as e:
            # Keep whatever text arrived; a half-streamed tool call is dropped.
            messages.append(
                {"role": "assistant", "content": _interrupted_text(e), "tool_calls": None}
            )
            raise
        except BackendError as e:
            if getattr(e, "overflow", False) and not st.overflow_compacted:
                st.overflow_compacted = True  # once per message: never a compaction loop
                recovered = _recover_from_overflow(
                    console,
                    cfg,
                    client,
                    messages,
                    session_usage,
                    stats,
                    anchor,
                    current_request,
                    loaded_nested_memory,
                )
                if recovered is not None:
                    anchor = recovered
                    continue
            if switch_back(console, cfg, e, messages):
                continue
            if switch_to_fallback_model(console, cfg, client, e):
                continue
            _report_backend_error(console, cfg, e)
            st.stopped = str(e)
            _turn_failed(console, messages, turn_msg, st, NO_ANSWER, e)
            return False

        if result is None:  # shouldn't happen -- the backend always sends "done" or "error"
            _stop(console, st, "Stream ended without a response.")
            _turn_failed(console, messages, turn_msg, st, NO_ANSWER)
            return False

        _note_router_fallback(console, cfg, result)
        cfg.switched_from = None  # the model answered: a later failure is not the switch's

        _accumulate_usage(session_usage, result.get("usage"))
        if stats is not None and result.get("usage"):
            stats["context_tokens"] = result["usage"].get("input_tokens") or 0
        if stats is not None and not closing:
            stats["tool_turns"] = stats.get("tool_turns", 0) + 1
            # LLMService's registry attaches this on every successful turn; /status
            # and _daily_budget read the most recent value. None (an older backend)
            # means nothing is shown and the backend half of the check is skipped.
            stats["budget"] = result.get("budget")

        msg = result["message"]
        finish_reason = result["finish_reason"]
        writes_calls = cfg.provider in textcalls.PROVIDERS
        if writes_calls and not msg.get("tool_calls") and finish_reason != "length":
            # A small local model often writes its call as JSON in the reply (llm/textcalls.py).
            left, written = textcalls.lift(msg.get("content") or "", EXECUTORS)
            if written:
                msg = {**msg, "content": left or None, "tool_calls": written}
        if st.held is not None and not _only_saves(st, msg.get("tool_calls")):
            st.reply_stays()  # a step of its own: the answer stands above it
        usage = result.get("usage") or {}
        events.emit(
            events.StepFinished(
                st.steps,
                str(finish_reason or ""),
                len(msg.get("tool_calls") or []),
                int(usage.get("input_tokens") or 0),
                int(usage.get("output_tokens") or 0),
            )
        )

        was_cut = finish_reason == CUT_OFF
        if was_cut and msg.get("tool_calls") and _calls_are_whole(msg["tool_calls"]):
            was_cut, finish_reason = False, "tool_calls"
        # A response truncated by max_tokens (or by the connection) while mid tool-call is unusable
        # (the arguments JSON is incomplete) and, worse, appending it would
        # leave an assistant tool_calls message with no tool results ever
        # following it -- the same unrecoverable state _close_round
        # exists to prevent. Discard it before it ever enters history.
        if (finish_reason == "length" or was_cut) and msg.get("tool_calls"):
            if _may_ask_for_the_rest(st, was_cut):
                # One chance to redo it smaller. The cut reply itself never
                # enters history (its arguments JSON is incomplete); a plain
                # assistant line stands in for it so the nudge keeps
                # user/assistant alternation for strict chat templates.
                first = (msg.get("tool_calls") or [{}])[0]
                tool = ((first.get("function") or {}).get("name")) or "a tool"
                messages.append(
                    {
                        "role": "assistant",
                        "content": msg.get("content") or CUT,
                        "tool_calls": None,
                    }
                )
                nudge = CUT_CALL_NUDGE if was_cut else LENGTH_TOOL_NUDGE
                messages.append({"role": "user", "content": nudge.format(tool=tool)})
                events.emit(events.Nudged("length"))
                by = "connection" if was_cut else "output limit"
                console.print(
                    f"[dim](reply cut off by the {by} mid tool call -- asking the model "
                    "to redo it as a smaller step)[/dim]"
                )
                continue
            _stop(
                console,
                st,
                f"Response was cut off by the {'connection' if was_cut else 'token limit'} while "
                "requesting a tool call "
                "-- discarding it rather than leaving a broken tool call in the "
                "conversation. Try asking for a smaller change.",
            )
            _turn_failed(console, messages, turn_msg, st, TOO_LONG_CALL)
            return False

        if finish_reason == "length" or was_cut:
            # A text reply that ran out of output budget: keep what arrived
            # and ask once for the rest, instead of ending the turn on a
            # half sentence.
            messages.append(
                {
                    "role": "assistant",
                    "content": msg.get("content") or CUT,
                    "tool_calls": None,
                }
            )
            if not _may_ask_for_the_rest(st, was_cut):
                # Said, and no closing question after it: a half answer must not look whole.
                _end_reply(messages, NOT_WHOLE_NOTE)
                _stop(console, st, BROKE_OFF if was_cut else CUT_AT_LIMIT)
                return False
            rest = CUT_TEXT_NUDGE if was_cut else LENGTH_CONTINUE
            messages.append({"role": "user", "content": rest})
            events.emit(events.Nudged("length"))
            by = "connection" if was_cut else "output limit"
            console.print(f"[dim](reply cut off by the {by} -- asking it to continue)[/dim]")
            continue

        nothing = not msg.get("tool_calls") and not str(msg.get("content") or "").strip()
        if nothing and finish_reason != "tool_calls" and st.turns == st.empty_answers + 1:
            # The first answer to the message, and there is nothing in it. After a step it is
            # asked for a closing line instead (CLOSING_NUDGE).
            st.empty_answers += 1
            if st.empty_answers <= EMPTY_RETRIES:
                console.print("[dim](the model sent an empty answer -- asking again)[/dim]")
                continue
            more = "" if shell.ONE_SHOT else SAID_NOTHING_NEXT
            _stop(console, st, SAID_NOTHING.format(times=st.empty_answers) + more)
            _end_on_note(messages, NO_ANSWER, "")
            return False

        pre_attempt_len = len(messages)
        messages.append(
            {
                "role": "assistant",
                "content": msg.get("content"),
                "tool_calls": msg.get("tool_calls"),
            }
        )
        events.emit(events.ReplyKept(st.steps))

        # Branch on the tool calls themselves, not on finish_reason: a reply
        # with tool_calls attached but finish_reason "stop" would otherwise be
        # stored and never executed, leaving an assistant tool_calls message with
        # no tool result behind it, which poisons every later turn.
        tool_calls = msg.get("tool_calls") or []
        if finish_reason != "tool_calls" and not tool_calls:
            # Something the user sent while this step ran: the turn goes on with it, and the
            # nudges wait (the user's words come first).
            if interrupt.queued():
                st.show_reply()
            added = _deliver_steering(
                console, cfg, messages, loaded_nested_memory, since=pre_attempt_len + 1
            )
            if added:
                if added != NOT_THE_USERS:
                    st.asked_to_save = st.asked_to_save or save_check.asks_to_save(added)
                    auto.asked_words = save_check.request_in(added) or auto.asked_words
                    auto.own_rules = _rules_typed(auto, added) + auto.own_rules
                    st.only_rules = st.only_rules and own_rules.only_rules(added)
                    current_request += f"\n\nAdded by the user while working:\n{added}"
                continue
            stored = messages[-1]
            if end_nudged(msg):
                if stored.get("role") == "assistant" and not stored.get("tool_calls"):
                    st.answered = stored  # what a failure of the nudge's request keeps
                continue
            if not msg.get("content"):
                console.print("[dim](no response)[/dim]")
            return True

        # Two malformed shapes -- finish_reason said "tool_calls" but sent
        # none, or a call with no id (providers pair results to calls by id,
        # so there is no safe id to answer under) -- are checked before ANY
        # call in the round runs, so a retry never leaves earlier calls' side
        # effects behind. One malformed reply is often a transient free-model
        # hiccup, so the backend call is retried once before rolling back.
        no_calls_sent = not tool_calls
        missing_id = any(not tc.get("id") for tc in tool_calls)
        if no_calls_sent or missing_id:
            if not st.malformed_retried:
                st.malformed_retried = True
                del messages[pre_attempt_len:]
                console.print(
                    "[dim](malformed tool call from the model -- retrying the backend call "
                    "once)[/dim]"
                )
                continue
            if no_calls_sent:
                _stop(console, st, "Model signalled a tool call but sent none.")
            else:
                _stop(console, st, "Received a malformed tool call with no id -- discarding.")
            del messages[pre_attempt_len:]
            _turn_failed(console, messages, turn_msg, st, BROKEN_CALL)
            return False
        st.malformed_retried = False
        _start_background_summary(
            cfg, client, messages, stats, anchor, current_request, tool_calls, st
        )

        try:
            quit_requested = _run_tool_calls(
                console,
                cfg,
                auto,
                messages,
                tool_calls,
                history,
                stats,
                loaded_nested_memory,
                st.batch_call_signatures,
                client,
                session_usage,
            )
        except interrupt.Interrupted:
            _close_interrupted_round(messages)
            raise
        if any(
            not toolresult.message_failed(m)
            for m in messages[pre_attempt_len + 1 :]
            if m.get("role") == "tool"
        ):
            st.batch_made_progress = True

        if quit_requested:
            st.stopped = "Stopped at a step that needed your yes."
            return False  # the approval printed "Stopped" (safety._stopped)
        if folder_move.pending():
            return True  # the session moves now (change_folder); it starts again there
        _batch_hint(messages, st, tool_calls)
        _todo_alone_hint(messages, st, tool_calls)
        _stale_todo_hint(messages, st, stats)
        open_items = [i for i in todo.current_todos() if i.get("status") != "done"]
        st.closing = "" if open_items else str(result.get("closing") or "")
        failing = _check_failure_streak(console, messages, st, pre_attempt_len + 1)
        if failing:
            return False
        if failing is None and _withhold_refused(
            console, messages, st, pre_attempt_len + 1, tool_calls
        ):
            failing = False  # its message is this round's nudge, and the repeat nudge too
        if (
            failing is None
            and _repeated_call(st.batch_call_signatures)
            and _nudge_or_stop_repeat(console, messages, st)
        ):
            return False
        if failing is False and _repeated_call(st.batch_call_signatures):
            # The nudge that just went in also says stop repeating: it is this
            # message's repeat nudge too, so a next repeat stops instead of nudging again.
            st.repeat_nudged = True
        # Adherence decays within a session (about 5.6% per generated step in a
        # 1,650-session study); a short standing-rules reminder every N tool turns
        # is the cheapest counter. A user-role message keeps the history well
        # formed and gives compaction a clean boundary.
        every = getattr(cfg, "reminder_every", 0) or 0
        # Only in a message that changed files: in a
        # read-only review its "run run_tests before saying work is done" asked for calls the
        # message did not need.
        if (
            stats is not None
            and every
            and stats.get("tool_turns", 0) % every == 0
            and _changed_files_this_turn(stats)
            # It says to run the tests: never with a tool that was just refused.
            and not st.unasked.get(
                "run_tests" if getattr(cfg, "test_command", None) else "run_shell"
            )
        ):
            # An earlier pair stays where it is: deleting it from the middle ends the
            # provider's cached prefix there, on every provider, not only claude. A pair is
            # a few hundred characters.
            reminder = REMINDERS if getattr(cfg, "test_command", None) else REMINDERS_NO_TESTS
            messages.append({"role": "user", "content": reminder})
            messages.append({"role": "assistant", "content": "Noted.", "tool_calls": None})
        anchor = _trim_context_mid_turn(
            console,
            cfg,
            client,
            messages,
            session_usage,
            stats,
            anchor,
            current_request,
            loaded_nested_memory,
            st,
        )
        added = _deliver_steering(
            console, cfg, messages, loaded_nested_memory, since=pre_attempt_len + 1
        )
        _deliver_looks(console, messages, since=pre_attempt_len + 1)
        if added and added != NOT_THE_USERS:
            st.asked_to_save = st.asked_to_save or save_check.asks_to_save(added)
            auto.asked_words = save_check.request_in(added) or auto.asked_words
            auto.own_rules = _rules_typed(auto, added) + auto.own_rules
            st.only_rules = st.only_rules and own_rules.only_rules(added)
            current_request += f"\n\nAdded by the user while working:\n{added}"
        elif (
            not added
            and not st.closing  # an answer after the call is shown by the next round
            and _answered_then_closed_todos(msg, tool_calls, messages, pre_attempt_len)
        ):
            # The answer came first and the call only closed the list: it is the turn's end.
            if end_nudged(msg):
                continue
            return True
        # otherwise loop again: feed tool results back to the model


def run_turn(
    console: Console,
    cfg: Config,
    client: MinniClient,
    auto: AutoApprove,
    messages: list[dict],
    session_usage: dict,
    user_input: str,
    history: Optional[FileHistory] = None,
    stats: Optional[dict] = None,
    loaded_nested_memory: Optional[set] = None,
    nudge_tests: bool = True,
    skill=None,
    todos_from_host: bool = False,
    typed: str = "",
) -> bool:
    """One user message, start to finish: append it, drive the tool loop,
    report usage and the files that changed. Ctrl+C mid-turn stops just
    this turn, as Esc does, instead of killing the whole session; any other
    unexpected exception is contained too, and what had finished is kept.
    Every backend call resends the whole history, so once this turn is
    over (successfully, rolled back, or cancelled), any large tool result or
    file text the model wrote from BEFORE this turn started is stale resend
    cost -- evicted down to a stub via evict_stale, never anything from this
    turn itself.
    `typed` is what the person typed for it, when they did: a "remember that ..." counts as
    theirs only from there, never from `user_input`, which may be MinniCode's own text.
    nudge_tests (off for /init, /reflect, /review) asks the model to run the
    tests if it changed files without running any this turn. Returns True if
    the turn completed normally."""
    turn_start = len(messages)
    started = time.monotonic()
    auto.said_this_project = bool(THIS_PROJECT.search(user_input or ""))
    auto.change_asked = asks_for_a_change(user_input)
    auto.turn_read = False
    auto.questions_asked = 0  # ask_user's cap is per turn (ask_user.MAX_PER_TURN)
    auto.last_message = user_input or ""  # a folder it names may be moved to (change_folder)
    auto.asked_words = save_check.request_in(typed)
    auto.own_rules = _rules_typed(auto, typed)
    before = dict(stats or {})
    stand_in = _stand_in_note(cfg)  # before _user_content, which marks memories pending
    request = {
        "role": "user",
        "content": _user_content(console, cfg, user_input, loaded_nested_memory, skill) + stand_in,
    }
    messages.append(request)
    events.emit(events.TurnStarted(len(user_input)))
    if stats is not None:
        stats["tests_run_this_turn"] = False
        stats["failed_calls_this_turn"] = {}
        stats["reads_this_turn"] = {}
        stats["failures_by_tool_this_turn"] = {}
        stats["files_changed_this_turn"] = False
        stats["looked_since_edit"] = False
        stats["edits_since_todos"] = 0
        stats["one_test_files"] = []
        stats["changed_paths"] = []
        stats["runs_since_edit"] = []
        stats["saves_this_turn"] = []
        stats["stopped"] = ""
    ok = False
    outcome = "stopped"
    try:
        with interrupt.watching(_can_watch_keys(console)):
            ok = _run_tool_loop(
                console,
                cfg,
                client,
                auto,
                messages,
                session_usage,
                history,
                stats,
                loaded_nested_memory,
                nudge_tests,
                todos_from_host,
            )
        outcome = "done" if ok else "stopped"
    except interrupt.Interrupted:
        if stats is not None:
            stats["stopped"] = "Stopped with Esc."
        if interrupt.cancel_requested():
            # Only a remote front end asks for this: an app's Cancel. As Ctrl+C, it stops the
            # work, not the conversation about it.
            outcome = "cancelled"
            _close_interrupted_round(messages)
            console.print(f"\n[dim]{CANCELLED}[/dim]")
        else:
            # Nothing is rolled back: finished work and its results
            # stay, and the history already ends on a note saying where it stopped.
            outcome = "interrupted"
            if interrupt.exit_pending():
                console.print("\n[dim](stopped for /exit)[/dim]")
            else:
                console.print("\n[dim](interrupted: tell MinniCode what to do instead)[/dim]")
    except KeyboardInterrupt:
        # As Esc: the person stopped the work, not the conversation about it.
        outcome = "interrupted"
        if stats is not None:
            stats["stopped"] = "Stopped with Ctrl+C."
        _close_interrupted_round(messages)
        console.print(f"\n[dim]{STOPPED_BY_CTRL_C}[/dim]")
    except Exception as e:  # last-resort guard: a bug here shouldn't kill the whole CLI
        outcome = "error"
        ui.print_error(console, f"Unexpected error, this turn stopped: {e}")
        if stats is not None:
            stats["stopped"] = f"Unexpected error, this turn stopped: {e}"
        _keep_finished(console, messages, request, INSIDE_ERROR, e)
    finally:
        after = stats or {}
        events.emit(
            events.TurnEnded(
                outcome,
                steps=after.get("tool_turns", 0) - before.get("tool_turns", 0),
                tool_calls=after.get("tool_calls", 0) - before.get("tool_calls", 0),
                seconds=round(time.monotonic() - started, 3),
            )
        )
        if not _appends_only(cfg) and _turn_end_evicts(stats):
            evict_stale(messages, turn_start, cfg.evict_tool_results_over)
        if loaded_nested_memory is not None:
            # A rolled-back turn takes its delivered OnDemandMemory files with it: re-arm them.
            memory_loader.sync_delivered(loaded_nested_memory, messages)
            # A saved memory delivered this turn counts when its message stayed: the turn
            # finished, was stopped with Esc (nothing is rolled back), or the request is
            # still there. A rolled-back turn gives it back (memory/delivery.py).
            kept = outcome in ("done", "interrupted") or any(m is request for m in messages)
            memory_delivery.turn_ended(cfg.root, loaded_nested_memory, kept)
    extensions.tracker().turn_end(session_usage)
    # No footer after each reply: the context size is on the status line and the changed
    # files are in the transcript above. A limit warning, once per
    # session, comes here, after the reply, not between the message and the spinner.
    _warn_budget_once(console, stats, client, cfg.provider, getattr(auto, "one_shot", False))
    return ok


# Set by the terminal session: a message sent while a turn ran takes the images pasted into it
# (take_attachments), as a typed message does. None in serve and in tests that do not set it.
STEER_ATTACH: Optional[Callable[[str], str]] = None
