"""
Slash commands for the interactive session. Everything here acts on the
session state directly and never goes through the model.
"""

import json
import os
import re
from dataclasses import dataclass, field
from typing import Optional

from rich.console import Console

from minni_code import extensions
from minni_code.cli import ui
from minni_code.cli.ui import clean
from minni_code.core import atomic, filelock, interrupt
from minni_code.core import config as config_module
from minni_code.core.config import approved_commands
from minni_code.engine import capture_fields, sessions
from minni_code.engine.compaction import compact
from minni_code.engine.history import FileHistory
from minni_code.llm.client import BackendError, answered_route
from minni_code.mcp import minnimemory
from minni_code.safety import AutoApprove, confirm_action
from minni_code.tools import git, shell
from minni_code.tools.fs import ToolError

SHORT_HELP = """\
Type what you want done in plain words. MinniCode reads, edits and runs things in this
folder, and asks before an edit or a command (in auto mode, only before a pull request or a
merge).

  /status        where you are: folder, branch, model, what asks first
  /undo          put back the files MinniCode changed in its last turn
  /diff          what changed since the last commit
  /plan <task>   a plan first, nothing runs; /go then does it
  /remember      save a note; /memory shows what MinniCode remembers
  /settings      keys, model, theme and more
  /model         switch model;  /clear  start the conversation over
  /exit          quit; minnicode --continue picks the session up

Esc stops a reply and keeps what is done. Up/Down goes through what you typed.
Type / for every command, or /help all for the full list.
"""

HELP = """\
Commands:
  /help                 this list
  /status               root, branch, git status, provider/model, session usage
  /diff [path]          unstaged git diff
  /run [n]              run the one-line command from the last reply yourself (the nth
                        when it has several); nothing runs until you type it
  /undo                 put back every file the agent changed in its last turn (no git needed);
                        a file that changed since stays as it is, and /undo force puts that
                        one back too, after keeping a copy of it
  /test                 run the project's configured test_command (.minnicode.json)
  /plan <task>          ask for a numbered plan only (no tools run); then /go executes it
  /go                   execute the last plan
  /init                 explore the project and write the MINNI.md memory file
  /init agents          draft the repo's AGENTS.md for other agents; written after your yes
  /review               review the uncommitted diff, new files this session made included (no edits)
  /memory [name]        show the project memory files and the saved-memory index; a name
                        shows that one saved memory
  /memory apply [--write]  split MINNI.md into a short always-loaded core plus modules under
                        .minnicode/OnDemandMemory/ that load when a task needs them; a dry run
                        unless --write (asks first, archives the original, /undo reverts)
  /memory restore       put back the newest archived MINNI.md from before a split
  /memory doctor        audit the project memory (budget, volatile text, drift, secrets)
  /memory archived      the saved memories put away as unused or about deleted files
  /memory keep <name>   bring a put-away memory back, or keep a saved one, for good
  /memory triggers <name> [words, words | --derived]
                        show the words that bring a saved memory up in your message, or set
                        them (commas between triggers); --derived goes back to the ones
                        MinniCode works out from its name and description. Two real words a
                        trigger: CI, UI and DB do not count ('ci setup pipeline', not 'ci setup')
  /memory proposed [accept|drop <name>]
                        memory capture's proposals (trial): list them, accept one into this
                        project's memory, or drop it (not proposed again for 30 days)
  /memory undo-capture  withdraw the last batch of proposals still open
  /memory review        the model proposes merges, forgets and rewrites; each asks you
  /memory forgotten [clear]  what capture will not propose again, and for how long
  /trust               enable the execution keys this project's .minnicode.json asks for
  /auto [on|off]        auto mode for this folder: edits, deletes, shell commands, git push and
                        fetches run without asking; pull requests, merges and a few risky
                        steps still ask (remembered; /settings too)
  /attach <path>        attach a file or image to your next message (a file goes as its path;
                        an image needs a model that can see)
  /paste                attach the image on the clipboard (a screenshot; Windows and macOS)
  /remember [kind] <text>  plain text, or kind = note: save a memory (recalled by the model
                        with recall_memory); kind = gotcha, rule, next, command: append to a
                        section of the project memory file, and enforce it via .minnicode.json
                        when the text has an enforceable shape ("never touch legacy/", "always
                        run pytest -q"); kind = local: save to MINNI.local.md, this machine
                        only, never committed, never enforced; kind = user: save a memory that
                        applies in every project. A saved memory can name its own
                        slug: /remember my-slug: <text>.
  /forget <name>        delete a saved memory (a put-away one too) and rebuild the index
  /reflect              ask the model for one reusable note about the task just finished
  !<command>            run a shell command yourself (no model, no prompt)
  /clear                forget the conversation, keep the session open
  /compact              summarize older turns now instead of waiting for the threshold
  /cost                 token usage so far this session
  /usage                tokens this session and your plan or key limits
  /topup                open minniai.com/account to buy MinniCode Pro top-up credit
  /star                 open MinniCode's GitHub page, where you can star it
  /context              what the next model call carries, by kind, in tokens
  /worktree <name>      a new branch in its own folder, for a second agent at the same time
  /cd <folder>          work in another folder from now on, with this conversation; that
                        folder's own settings and notes apply (or just ask: "work in ...")
  /settings             menu: models and keys, compaction, reminders, test command, session
                        saving (Up/Down, Enter, Esc; saved to MinniCode's home config.json)
  /models               the Models screen: your keys, a local model, each with its
                        status, and where sessions start; /models list prints the live catalog
  /model <id|default>   switch model for the next turn
  /provider <name>      nvidia (Nemotron 3.5 Super VL, free key), openrouter (50 a day free),
                        anthropic (Claude on your own API key, paid per use) or local
                        (the model server on this computer set up in /settings)
  /sessions             recent saved sessions (resume with: minnicode --resume <id>)
  /mcp                  the MCP servers you connected, where they are configured, and each
                        one's state, and your other AI tools'; /mcp start|stop|tools <server>;
                        /mcp add github adds GitHub (your gh login or a token);
                        /mcp add minnimemory adds MinniMemoryMCP (optional, needs Node.js);
                        /mcp add <name> <command> or --url <url> adds any other;
                        /mcp add <name> --description "<text>" sets the line the
                        model sees about one of your servers ("" removes it);
                        /mcp remove <server> removes one and its saved sign-in;
                        /mcp login|logout <server> signs in through the browser;
                        /mcp import <name> (or <tool>:<name>) copies one from Claude Code,
                        Claude Desktop, Cursor, VS Code, Windsurf, Gemini CLI or Codex;
                        /mcp --help and /mcp add --help show every form
  /skills               your skills and the project's: Markdown playbooks in
                        ~/.minni_code/skills/ or .minnicode/skills/; /<name> [task] uses one
  /plugins              the plugins you use in Claude Code and the ones you add, each with the
                        skills it would add, its MCP servers and what is never used (hooks,
                        scripts); /plugins on|off <name> uses one after your yes, or stops;
                        /plugins add <git address | folder | name@list>, update, remove,
                        copy (its agents into your library); /plugins browse [list] and
                        /plugins list add|remove for the lists of plugins
  /instructions         what shapes MinniCode here: each part of its identity (identity.md)
                        and whose text it is, your standing instructions, the always-loaded
                        cost, this repo's text waiting for your yes;
                        /instructions add [--here] [--when w1,w2] <rule> keeps a rule;
                        /instructions remove <name> drops one;
                        /instructions check shows what was enforced this session
  /agent [name|off]      work as one of your agents (a role: its instructions, tools, skills
                        and check), or list them; minnicode --agent <name> starts as one
  /update               install the latest MinniCode release (same as minnicode update);
                        restart MinniCode afterwards to use it
  /report [feedback]    send Minni a scrubbed report of this computer's recent errors and your
                        feedback: shown in full first, sent only when you choose Send
                        (/settings, Send reports to Minni; nothing is ever sent on its own)
  /exit                 quit (the session is saved after every turn)
Input: Up/Down history, / lists commands and skills, Alt+Enter or a trailing \\ continues a line.
Approval prompt keys: y = once, a = auto-approve file edits for the session,
s = always allow a shell command in this folder, q = quit.
While it works: Esc or Ctrl+C stops it and keeps what is done."""


@dataclass
class SessionState:
    console: Console
    cfg: object
    client: object
    auto: object
    messages: list
    session_usage: dict
    history: FileHistory = field(default_factory=FileHistory)
    session_id: str = ""
    last_plan: Optional[str] = None
    stats: dict = field(default_factory=dict)
    save_sessions: bool = True
    # Nested MINNI.md rel paths already attached to a tool result this
    # session (memory.nested_memory_files); cleared on /clear same as
    # everything else scoped to the conversation.
    loaded_nested_memory: set = field(default_factory=set)
    # The session's MCP servers (src/minni_code/mcp/servers.Registry), made on first use.
    mcp: Optional[object] = None
    # 'Connect GitHub?' asked this session: at start, and once more on a GitHub task.
    github_asked: set = field(default_factory=set)
    # The repo notes auto mode asked about this session (settle_notes): Esc is not asked again.
    # None until looked at; looked at again when auto mode is turned on.
    notes_asked: Optional[dict] = None
    # A between-turns summary running in the background (compact_timing._start_background_compact),
    # adopted before the next model call or dropped if the history changed meanwhile.
    pending_summary: Optional[object] = None
    # Numbered inputs this process handled, and how long the undo stack was when each began
    # (the Desktop app's checkpoints).
    turn: int = 0
    turn_marks: dict = field(default_factory=dict)
    # Paths for the next model message (/attach, /paste, the Desktop app's attachments).
    pending_attachments: list = field(default_factory=list)
    # The per-step save's unsubscribe (session_life.start_session), called at end_session.
    step_saver: Optional[object] = None
    # The saved memories memory upkeep put away as this session started (memory/upkeep.py).
    put_away: list = field(default_factory=list)
    # The saved memories the index left out as changed outside MinniCode (memorydir.left_out).
    left_out: list = field(default_factory=list)
    # What memory capture proposed as this session started (memory/proposals.py).
    proposed: list = field(default_factory=list)
    # The last message to the model ran to its end (cli/star.py asks only after one that did).
    finished: bool = False


def context_line(cfg, client, context_tokens: int) -> str:
    """/status: how full the conversation is, the model's window when known, and where it is
    compacted (llm/limits.py)."""
    from minni_code.llm import limits as limits_mod

    limits = getattr(client, "limits", None)
    window = limits.window(cfg.provider, cfg.model) if limits is not None else None
    point = limits_mod.compact_point(cfg.compact_at_tokens, window, cfg.max_tokens)
    when = f"compacts at {point:,}" if point else "size compaction off"
    if window:
        return f"context:  {context_tokens:,} of {window:,} tokens ({when})"
    # No window learned yet: no word of it ("window unknown" reads as a fault for Claude's
    # models).
    return f"context:  {context_tokens:,} tokens ({when})"


def _dirty(root: str, paths: list) -> Optional[set]:
    """The paths git shows as changed from the last commit, or None when git cannot say (no
    repository, a refused config). Read only, hooks off."""
    try:
        if git._hostile_key(root, read_only=True):
            return None
        result = git._run_git(root, ["status", "--porcelain", "--", *paths])
    except (ToolError, OSError, ValueError):
        return None
    if result.returncode != 0:
        return None
    return {line[3:].strip().strip('"') for line in result.stdout.splitlines() if line[3:]}


_NAMED = 20  # files put back that /undo names before "and 144 more"


def _named(paths: list, most: Optional[int] = None) -> str:
    more = len(paths) - (most or len(paths))
    return ", ".join(str(p) for p in paths[:most]) + (f" and {more} more" if more > 0 else "")


def _count(ran: dict) -> str:
    """'2 commands and 1 MCP call'"""
    parts = [f"{n} {what}{'' if n == 1 else 's'}" for what, n in ran.items() if n]
    return " and ".join([", ".join(parts[:-1]), parts[-1]] if len(parts) > 1 else parts)


def _what_stays(done) -> str:
    """What the turn ran, and how far /undo reaches into it. A command that ran where git shows
    what changes had its files put back; a git step, a command nobody could follow and a program
    left running did not."""
    one = sum(done.ran.values()) == 1
    nothing = not (done.back or done.left or done.failed)
    ran = f"The last turn {'' if nothing else 'also '}ran {_count(done.ran)}"
    if done.unseen or done.ran.get("git step"):
        unknown = f"so what {'it' if one else 'they'} changed is not known"
        why = "".join(f" {reason}, {unknown}." for reason in done.unseen)
        if nothing:
            that = "that" if one else "those"
            return f"{ran}, and MinniCode cannot undo {that}. No file was put back.{why}"
        return f"{ran}. MinniCode cannot undo {'that' if one else 'those'}.{why}"
    if nothing:
        return f"{ran}, and no file changed here that MinniCode can put back."
    return (
        f"{ran}. What {'it' if one else 'they'} changed outside this folder, or in files git "
        "ignores, stays."
    )


def undo_last_turn(state, force: bool = False) -> str:
    """/undo: every file change of the newest turn, whole (never one edit of a two-file change
    undone and the other kept). Says which file it left alone because it changed since, what the
    turn ran that no undo takes back, and when a file put back was in the last commit, since git
    now shows it changed again. `force` (/undo force) also puts back a file that changed since,
    and says where the copy of it is."""
    history, root = state.history, state.cfg.root
    paths = history.last_paths()
    before = _dirty(root, paths) if paths else None
    done = history.undo(force)
    said = []
    if done.back:
        many = len(done.back) > 1
        what = f"the last changes to {len(done.back)} files:" if many else "the last change to"
        said.append(f"Undid {what} {_named(done.back, _NAMED)}.")
    if done.left:
        one = len(done.left) == 1
        said.append(
            f"{_named(done.left)} {'stays as it is: it' if one else 'stay as they are: they'} "
            f"changed after MinniCode's last edit. /undo force puts the old version back and "
            f"keeps a copy of {'this one' if one else 'these'}."
        )
    for path, why in done.failed:
        said.append(f"{path} could not be put back: {why}. /undo force tries it again.")
    for path, copy in done.copies.items():
        said.append(f"What {path} said until now is kept in {copy}")
    said += done.about_commands()
    if done.ran:
        said.append(_what_stays(done))
        if not (done.back or done.left or done.failed) and history.more_to_undo():
            said[-1] += " /undo once more takes back the turn before."
    after = _dirty(root, done.back) if done.back and before is not None else None
    committed = sorted((after or set()) - (before or set()))
    if committed:
        said.append(
            f"{_named(committed)} had been committed since, so git now shows "
            f"{'it' if len(committed) == 1 else 'them'} as changed."
        )
    return "\n".join(said)


def _screen_here(console) -> bool:
    """Whether /models can draw the Models screen: a real terminal with the full-screen boxes.
    A pipe, a test or the Desktop app gets the catalog."""
    from minni_code.cli import settings

    if interrupt.remote():
        return False
    return settings.pick_drivers(console)[0] is settings.dialog_choose


def _signed_in() -> bool:
    """A minniai.com sign-in is saved: MinniCode Pro's calls go with it (llm/pro.py)."""
    from minni_code import account

    return bool(account.saved())


CLAUDE_OFF = (
    "Claude is off: your Claude plan is turned off in MinniCode. Turn it on in Settings, "
    "Provider, Claude plan."
)


def _claude_ready(console: Console, cfg=None) -> bool:
    """True when the user's own `claude` is installed and signed in, or a plugged-in key source
    runs Claude on its own key (extensions.KeySource); else says what to do. Where the front
    end runs Claude only while its switch is on (cfg.claude_switch_only), off refuses first."""
    from minni_code.llm import claudecli

    if not config_module.CLAUDE_PLAN:
        source = extensions.keys()
        source.fetch()
        if not source.claude_key():
            ui.print_error(console, config_module.CLAUDE_PLAN_OFF)
            return False
    if getattr(cfg, "claude_switch_only", False) and not getattr(cfg, "use_claude", False):
        ui.print_error(console, CLAUDE_OFF)
        return False
    source = extensions.keys()
    source.fetch()  # at most once a process
    if source.claude_key():
        console.print(f"[dim]{source.claude_note}[/dim]")
        return True

    ok, detail = claudecli.login_status()
    if not ok:
        ui.print_error(console, detail)
        return False
    console.print(
        f"[dim]{claudecli.billing_note()}[/dim]"
        if claudecli.billing_note()
        else "[dim]claude runs through your own Claude Code login and counts against your "
        "Claude plan's usage limits.[/dim]"
    )
    return True


def _refresh_environment(state: SessionState) -> None:
    """Append a fresh ENVIRONMENT turn (provider, model, and the other live
    facts in memory.environment_block) when they no longer match state.cfg.
    Without this, /settings, /model and /provider update cfg (and the real
    API calls use the new model) but the model keeps believing whichever
    provider/model was active when the session started (after a switch to
    deepseek/deepseek-v4-flash, "is this deepseek?" gets a confident no).
    The system prompt is rebuilt from the same inputs and so stays identical."""
    from minni_code.memory import ensure_environment, load_system_prompt

    state.messages[0] = {"role": "system", "content": load_system_prompt(state.cfg)}
    ensure_environment(state.messages, state.cfg)


def reset_messages(state: SessionState) -> None:
    state.messages[:] = state.messages[:1]  # keep only the system prompt
    # A fresh ENVIRONMENT turn too: a /clear after switching models must not
    # keep telling the model it is still the old one.
    _refresh_environment(state)


def _usage_extras(usage: dict) -> str:
    """ ", N cached, M reasoning" for the figures that are only worth showing
    when non-zero. Reasoning tokens are hidden output billed inside "out" and
    counted against max_tokens, so a large share here explains a cut-off
    reply."""
    parts = []
    cached = usage.get("cached_input_tokens", 0)
    if cached:
        parts.append(f"{cached:,} cached")
    reasoning = usage.get("reasoning_tokens", 0)
    if reasoning:
        parts.append(f"{reasoning:,} hidden reasoning")
    return "".join(f", {p}" for p in parts)


HELP_SKILLS_SHOWN = 8


def _skill_lines(found, width: int) -> list:
    """/help's skills: one line each, the description cut to the terminal's width (a long
    description would wrap over five lines at a panel's 72 columns), at most
    HELP_SKILLS_SHOWN of them; /skills has the rest in full."""
    found = list(found)
    name_w = min(max((len(s.name) for s in found), default=0) + 1, 24)
    room = max(width - name_w - 5, 10)
    lines = []
    for skill in found[:HELP_SKILLS_SHOWN]:
        text = " ".join(str(skill.description or "").split())
        if len(text) > room:
            text = text[: room - 1].rstrip() + "…"
        lines.append(f"  /{skill.name:<{name_w}} {text}".rstrip())
    if len(found) > HELP_SKILLS_SHOWN:
        lines.append(f"  and {len(found) - HELP_SKILLS_SHOWN} more: /skills lists them all")
    return lines


def offer_run(state: SessionState) -> None:
    """After a reply: one dim line per command in it that /run would run. The terminal's Run
    button (engine/run_blocks.py); it only prints."""
    from rich.markup import escape

    from minni_code.engine import run_blocks

    commands = run_blocks.commands_in(run_blocks.last_reply(state.messages))
    lead = f"  {ui.RUN_MARK} "
    # One column spare: a line that fills the last column wraps in some terminals.
    width = (getattr(state.console, "width", 80) or 80) - len(lead) - 1
    lines = run_blocks.hint_lines(commands, width)
    if lines:
        state.console.print()
    for line in lines:
        state.console.print(f"[dim]{lead}{escape(line)}[/dim]", no_wrap=True, overflow="ellipsis")


def _run_from_reply(state: SessionState, arg: str) -> None:
    """/run [n]: run the last reply's command yourself, as `!` runs what you type: no model, no
    approval prompt (typing /run is the yes), the same refusals. A PowerShell line goes to
    PowerShell; `!` alone would hand it to cmd.exe."""
    from minni_code.engine import run_blocks, session_life

    commands = run_blocks.commands_in(run_blocks.last_reply(state.messages))
    command, why = run_blocks.pick(commands, arg)
    if command is None:
        ui.print_error(state.console, why)
        return
    runner = shell.run_powershell_line if command.kind == run_blocks.POWERSHELL else None
    session_life._shell_escape(state, command.line, runner=runner)


def handle_command(text: str, state: SessionState) -> bool:
    """Returns True if `text` was a slash command (handled here), False if
    it should go to the model. /exit is the caller's to handle."""
    if not text.startswith("/"):
        return False
    cmd, _, arg = text.partition(" ")
    arg = arg.strip()
    console = state.console
    from minni_code.safety import child_rules as fleet_rules

    if fleet_rules.is_child() and cmd in fleet_rules.REFUSED_COMMANDS:
        ui.print_error(console, f"{cmd} is {fleet_rules.REFUSED_NOTE}.")
        return True

    if cmd == "/help":
        # markup=False: the help text contains literal [kind] and [Y/n] which
        # Rich would otherwise swallow as style tags. The short list first (fifty lines of
        # commands is too much for a first look); /help all has every command.
        console.print(_help_text() if arg.strip() == "all" else SHORT_HELP, markup=False)
        from minni_code.custom import skills

        mine = skills.active(state.cfg.root)
        if mine:
            console.print("Your skills (/skills for details):", markup=False)
            for line in _skill_lines(mine.values(), console.width):
                console.print(line, markup=False, overflow="ignore", crop=False)
    elif cmd == "/skills":
        from minni_code.custom import skills

        for line in skills.listing(state.cfg.root, state.loaded_nested_memory):
            console.print(line, markup=False)
    elif cmd == "/plugins":
        _plugins(state, arg)
    elif cmd == "/instructions":
        _instructions(state, arg)
    elif cmd == "/agent":
        _agent(state, arg)
    elif cmd == "/trust":
        _trust(state)
    elif cmd == "/update":
        _update(state, arg)
    elif cmd == "/cd":
        _cd(state, arg)
    elif cmd == "/report":
        _report(state, arg)
    elif cmd == "/auto":
        _auto_mode(state, arg)
    elif cmd == "/attach":
        _attach(state, arg)
    elif cmd == "/paste":
        _paste_image(state)
    elif cmd == "/status":
        _status(state)
    elif cmd == "/run":
        _run_from_reply(state, arg)
    elif cmd == "/diff":
        try:
            console.print(clean(_session_diff(state, arg or None)))
        except ToolError as e:
            ui.print_error(console, str(e))
    elif cmd == "/undo":
        if arg and arg.strip().lower() != "force":
            ui.print_error(console, "usage: /undo, or /undo force")
            return True
        try:
            console.print(undo_last_turn(state, bool(arg)), markup=False, highlight=False)
        except ToolError as e:
            if str(e).startswith("Nothing to undo"):
                # An answer, not a failure (no "Error:").
                console.print(str(e), style="dim", markup=False)
            else:
                ui.print_error(console, str(e))
    elif cmd == "/test":
        _run_tests(state)
    elif cmd == "/memory":
        sub, _, rest = arg.partition(" ")
        if sub == "apply":
            _memory_apply(state, rest.strip())
        elif sub == "restore":
            _memory_restore(state)
        elif sub == "doctor":
            _memory_doctor(state)
        elif sub == "archived":
            _memory_archived(state)
        elif sub == "keep":
            _memory_keep(state, rest.strip())
        elif sub == "triggers":
            _memory_triggers(state, rest.strip())
        elif sub == "proposed":
            _memory_proposed(state, rest.strip())
        elif sub == "undo-capture":
            _memory_undo_capture(state)
        elif sub == "forgotten":
            _memory_forgotten(state, rest.strip())
        else:
            _show_memory(state, arg)
    elif cmd == "/remember":
        _remember(state, arg)
    elif cmd == "/forget":
        _forget(state, arg)
    elif cmd == "/clear":
        dropped = len(state.messages) - 1
        # The dropped turns are gone, as after a compaction: the session's turn count does not
        # fall, and read_outside stays true (engine/capture_fields.py).
        capture_fields.of(state.stats).replaced(state.messages, [])
        reset_messages(state)
        state.loaded_nested_memory.clear()
        from minni_code.custom import levels as custom_levels
        from minni_code.memory import load_system_prompt

        custom_levels.unpin()  # a changed identity.md applies from here (custom/levels.py)
        state.messages[0] = {"role": "system", "content": load_system_prompt(state.cfg)}
        from minni_code.tools import fix_tools, todo

        todo.clear_todos()
        fix_tools.drop()  # the report on its proposals was about this conversation
        from minni_code.mcp import kept

        kept.clear()  # the long MCP results it could read on from
        if state.auto is not None:
            state.auto.read_outside = False  # the pages are gone with the conversation
            state.auto.session_read = False  # and every file and output read in it
            state.auto.known_files = {}
        if state.stats is not None:
            state.stats["context_tokens"] = 0  # unknown until the next call, as after compaction
        console.print(f"[dim](conversation cleared: {dropped} messages dropped)[/dim]")
    elif cmd == "/compact":
        _compact_now(state)
    elif cmd == "/cost":
        u = state.session_usage
        console.print(
            f"session tokens: {u['input_tokens']:,} in / {u['output_tokens']:,} out"
            f"{_usage_extras(u)} ({len(state.messages) - 1} messages in context)"
        )
    elif cmd == "/usage":
        _usage(state)
    elif cmd == "/topup":
        _topup(state)
    elif cmd == "/star":
        from minni_code.cli import star

        star.open_page(console)
    elif cmd == "/worktree":
        from minni_code.workspace import worktrees

        if not arg:
            console.print("Usage: /worktree <task name>  (a new branch in its own folder)")
            return True
        try:
            path, branch = worktrees.create(state.cfg.root, arg)
        except (worktrees.WorktreeError, ToolError) as e:
            ui.print_error(console, str(e))
            return True
        console.print(
            f"Made {branch} in {path}. Start a second MinniCode there (this one keeps working "
            f'here): open a new terminal and run  cd "{path}"  then  minnicode',
            markup=False,
            highlight=False,
        )
    elif cmd == "/context":
        from minni_code.cli import contextview
        from minni_code.engine import agent, compact_timing

        lines = contextview.render(
            state.messages,
            agent.session_tool_schemas(state.cfg),
            state.cfg.provider,
            measured=int(state.stats.get("context_tokens") or 0),
            compact_at=int(compact_timing._compact_point(state.cfg, state.client) or 0),
        )
        for line in lines:
            console.print(line, markup=False, highlight=False)
    elif cmd == "/settings":
        from minni_code.cli.settings import run_settings

        run_settings(state)
        # /settings can change provider/model (and other ENVIRONMENT facts);
        # settings.py itself has no reason to know about the system prompt, so
        # the refresh happens once here after the whole menu session returns.
        _refresh_environment(state)
    elif cmd == "/models" and arg != "list" and _screen_here(console):
        from minni_code.cli import models_screen

        models_screen.run(console, state.cfg, state=state)
        _refresh_environment(state)
    elif cmd == "/models":
        try:
            ui.print_models(console, state.client.list_models(), state.cfg)
        except BackendError as e:
            ui.print_error(console, str(e))
    elif cmd == "/model" and not arg:
        # Typed alone it changes nothing (it does not reset the model to the default).
        from minni_code.llm.client import answered_route

        now = ui.model_status(*answered_route(state.cfg, state.client))
        console.print(
            f"Model: {clean(now)}. /model <name> switches, /models list shows them, "
            "/model default goes back."
        )
    elif cmd == "/model":
        # A word is a search ("/model DeepSeek" shows every available DeepSeek model); an exact
        # or full id is taken as it is (model_search).
        from minni_code.cli import model_search

        picked = None if arg == "default" else model_search.pick(state, arg)
        if arg == "default":
            state.cfg.model = None
        elif not picked or not model_search.apply(state, *picked):
            picked = None
        if arg == "default" or picked:
            console.print(
                f"[dim]model set to {clean(state.cfg.model or 'provider default')} "
                f"({clean(state.cfg.provider)})[/dim]"
            )
            other = model_search.also_on(
                model_search.cached(state.client), state.cfg.provider, state.cfg.model
            )
            if other:
                # The free copy is taken first; say the other exists and how to reach it.
                console.print(
                    f"[dim]{clean(other)} For that copy: /model <provider> "
                    f"{clean(state.cfg.model)}[/dim]"
                )
            _refresh_environment(state)
    elif cmd == "/provider":
        from minni_code.core.config import DEFAULT_MODELS, PROVIDERS

        if not arg:
            # Typed alone: where the session runs and how to switch, not a usage error (/model
            # alone does the same).
            console.print(
                f"Provider: {clean(state.cfg.provider)}. /provider "
                f"{'|'.join(config_module.offered_providers())} switches; /models has the keys."
            )
        elif arg not in PROVIDERS:
            ui.print_error(
                console, f"usage: /provider {'|'.join(config_module.offered_providers())}"
            )
        elif arg == "claude" and not _claude_ready(console, state.cfg):
            pass
        elif arg == "local" and not (state.cfg.local_port and state.cfg.local_model):
            ui.print_error(console, "No local model is set up yet: /models, This computer.")
        elif arg == "pro" and not _signed_in():
            from minni_code.llm import pro

            ui.print_error(console, pro.SIGN_IN)
        elif (
            arg in config_module.KEY_PROVIDERS
            and not config_module.ready_key(state.cfg, state.client, arg)
            and not interrupt.remote()  # Desktop's Start on lists only what is set up
        ):
            name = model_search.PROVIDER_NAMES[arg]
            ui.print_error(console, f"No {name} key yet: /models adds one.")
        else:
            # A model id belongs to one provider, so switching starts on that
            # provider's default model.
            state.cfg.provider = arg
            state.cfg.model = state.cfg.local_model if arg == "local" else DEFAULT_MODELS[arg]
            console.print(
                f"[dim]provider set to {clean(arg)}, model {clean(state.cfg.model)}[/dim]"
            )
            _refresh_environment(state)
    elif cmd in ("/sessions", "/resume", "/continue"):
        # /resume and /continue are what a Claude Code user types, so they get an answer, not
        # "Unknown command". A session is picked up at launch.
        entries = sessions.list_sessions()
        if not entries:
            console.print("[dim](no saved sessions)[/dim]")
        elif not interrupt.remote():
            console.print(
                "[dim]To pick one up, /exit, then type minnicode --resume <id>, or "
                "minnicode --continue for the newest one in this folder.[/dim]"
            )
        for s in entries:
            marker = " [cyan]<- this session[/cyan]" if s["id"] == state.session_id else ""
            # Every field here comes from a file on disk, not from this
            # session: render it as data, never as markup.
            console.print(
                f"{clean(s['id'])}  {clean(s.get('updated'))}  {clean(s.get('turns'))} turn(s)  "
                f"{clean(s.get('provider'))}/{clean(s.get('model') or 'default')}  "
                f"{clean(s.get('root'))}{marker}"
            )
    elif cmd in ("/spawn", "/approve"):
        _run_command(state, cmd, arg)
    elif cmd == "/fleet":
        console.print(fleet_rules.DESKTOP_ONLY)
    elif cmd == "/mcp":
        _mcp(state, arg)
    else:
        ui.print_error(console, f"Unknown command {cmd}. Type /help.")
    return True


def _help_text() -> str:
    """/help all, with a plugged-in run tracker's commands where the slash menu has them."""
    before, mcp, after = HELP.partition("  /mcp  ")
    return before + extensions.tracker().help_text() + mcp + after


SPAWN_NOT_ON = (
    "/spawn is for teams with Minni run tracking, which is not on here. For a "
    "helper in this session, just ask: MinniCode can hand a read-only search to a "
    "helper."
)


def _run_command(state: SessionState, cmd: str, arg: str) -> None:
    """/spawn and /approve: a plugged-in run tracker's (extensions.RunTracker.command)."""
    if extensions.tracker().command(state, cmd, arg):
        return
    if cmd == "/spawn":
        ui.print_error(state.console, SPAWN_NOT_ON)
    else:
        state.console.print("[dim](no run is waiting on you)[/dim]")


def _show_memory(state: SessionState, name: str = "") -> None:
    from minni_code.memory import (
        load_local_memory,
        load_project_memory,
        local_memory_file,
        memorydir,
    )

    cfg = state.cfg
    name = (name or "").strip()

    if name:
        try:
            text = memorydir.read_memory(cfg.root, name)
        except ToolError as e:
            ui.print_error(state.console, str(e))
            return
        state.console.print(f"[bold]{clean(name)}[/bold]\n{clean(text)}")
        return

    text = load_project_memory(config_module.mem_root(cfg), cfg.memory_file)
    if not text:
        state.console.print(
            f"[dim]No {cfg.memory_file} {_notes_place(cfg)}. /init writes one.[/dim]"
        )
    else:
        shown = clean(_unmarked(text))
        state.console.print(f"[bold]{clean(cfg.memory_file)}[/bold]\n{shown}")
    local_text = load_local_memory(config_module.mem_root(cfg), cfg.memory_file)
    if local_text:
        local_name = local_memory_file(cfg.memory_file)
        state.console.print(f"\n[bold]{clean(local_name)}[/bold]\n{clean(local_text)}")

    from minni_code.memory import upkeep

    for scope in memorydir.SCOPES:
        rows = upkeep.rows(cfg.root, scope)
        label = "saved memories" if scope == "project" else "user memories"
        state.console.print(f"\n[bold]{label} ({len(rows)})[/bold]")
        if rows:
            for row in rows:
                _print_memory_row(state, row)
            _print_delivery(state, scope)
        else:
            state.console.print("[dim](none)[/dim]")
    away = len(memorydir.list_archived(cfg.root))
    if away:
        noun = "memory" if away == 1 else "memories"
        state.console.print(f"[dim]{away} {noun} put away: /memory archived[/dim]")


def _print_memory_row(state: SessionState, row) -> None:
    """One saved memory: its index line, then who saved it, its use and its state. Yellow for a
    memory saved after outside reading or one whose files are gone."""
    line = clean(f"- {row.name}: {row.description}")
    style = "yellow" if row.outside or row.state == "stale" else "dim"
    state.console.print(f"{line} [{style}]({clean(row.detail())})[/{style}]")


def _print_delivery(state: SessionState, scope: str) -> None:
    """Under a tier's rows: which of the person's memories delivery covers, how often each was
    delivered, and the ones delivered in so many sessions that their triggers mean little."""
    from minni_code.memory import delivery, memorydir, usage

    if delivery.mode() == "off":
        return
    from minni_code.memory import signing

    signing.ready()
    log = usage.read(state.cfg.root, scope)
    for meta in memorydir.list_memories(state.cfg.root, scope):
        if delivery.unsigned(meta) and meta.get("outside") != "yes":
            said = f"  {meta['name']}: {delivery.saved_line(meta)}"
            state.console.print(f"[yellow]{clean(said)}[/yellow]")
            continue
        if not delivery.eligible(meta):
            continue
        use = log.of(meta["name"])
        times = use.delivered if use else 0
        words = ", ".join(delivery.triggers_of(meta)) or "none"
        count = f"{times} time{'' if times == 1 else 's'}"
        said = f"  {meta['name']}: comes up on {words}; delivered {count}"
        if usage.broad(use, log.sessions):
            said += (
                f". In {usage.BROAD_SESSIONS} or more of the last {usage.BROAD_WINDOW} "
                f"sessions: narrow it with /memory triggers {meta['name']}"
            )
            state.console.print(f"[yellow]{clean(said)}[/yellow]")
        else:
            state.console.print(f"[dim]{clean(said)}[/dim]")


def _say_delivery(state: SessionState, slug: str, scope: str) -> None:
    """After a save of the person's own: what will bring the memory up, as a line, never a
    question (memory/delivery.py). Nothing for a memory delivery does not cover."""
    from minni_code.memory import delivery, memorydir

    meta = next(
        (m for m in memorydir.list_memories(state.cfg.root, scope) if m["name"] == slug), None
    )
    line = delivery.saved_line(meta) if meta else ""
    if line:
        state.console.print(f"[dim]{clean(line)}[/dim]")


def _memory_triggers(state: SessionState, arg: str) -> None:
    """/memory triggers <name> [words, words | --derived]: show or set the words that deliver a
    saved memory. Only the `triggers:` line changes: who saved it and when stay as they were."""
    from minni_code.memory import delivery, lifecycle, memorydir

    name, _, rest = arg.partition(" ")
    rest = rest.strip()
    if not name:
        ui.print_error(state.console, "usage: /memory triggers <name> [words, words | --derived]")
        return
    try:
        name = memorydir.validate_slug(name)  # "My_Note" is the memory my-note
        scope = memorydir.find_scope(state.cfg.root, name)
        if scope is None:
            raise ToolError(f"no memory named {name}.")
        if rest:
            wanted = [] if rest == "--derived" else [t.strip() for t in rest.split(",")]
            memorydir.set_triggers(state.cfg.root, name, wanted, scope)
    except ToolError as e:
        ui.print_error(state.console, str(e))
        return
    listed = memorydir.list_memories(state.cfg.root, scope)
    meta = next((m for m in listed if m["name"] == name), None)
    if meta is None:
        ui.print_error(state.console, f"{name} is not a well-formed memory file; /forget it.")
        return
    own = delivery.written(meta)
    shown = ", ".join(own or delivery.triggers_of(meta)) or "(none)"
    kind = "triggers" if own else "triggers (worked out from its name and description)"
    state.console.print(f"[bold]{clean(name)}[/bold] {kind}: {clean(shown)}")
    line = delivery.saved_line(meta)
    if line:
        state.console.print(f"[dim]{clean(line)}[/dim]")
    elif lifecycle.whose(meta) is lifecycle.Whose.MODEL:
        state.console.print(
            "[dim]Not delivered: the model saved this one, and MinniCode delivers only memories "
            "you saved. The model can still recall it by name.[/dim]"
        )
    state.console.print(
        "[dim]A trigger fires when the start of your message holds all of its words; it needs "
        "two real words. Words under three letters (CI, UI, DB) and common words ('the') do "
        "not count: write 'ci setup pipeline', not 'ci setup'.[/dim]"
    )


def _memory_archived(state: SessionState) -> None:
    """/memory archived: the memories memory upkeep put away, each with its reason."""
    from minni_code.memory import upkeep

    rows = upkeep.rows(state.cfg.root, archived=True)
    state.console.print(f"[bold]put away ({len(rows)})[/bold]")
    if not rows:
        state.console.print("[dim](none)[/dim]")
        return
    for row in rows:
        _print_memory_row(state, row)
    state.console.print(
        "[dim]/memory keep <name> brings one back for good; /forget <name> deletes it.[/dim]"
    )


def _memory_proposed(state: SessionState, arg: str) -> None:
    """/memory proposed [accept|drop <name>]: memory capture's proposals (memory/proposals.py).
    Only this command, Desktop's Accept or the chat's tool with the person's yes moves one into
    the index."""
    from minni_code.memory import capture_setting, load_system_prompt, proposals

    console = state.console
    action, _, name = arg.partition(" ")
    if action in ("accept", "drop"):
        if not name.strip():
            ui.print_error(console, f"usage: /memory proposed {action} <name>")
            return
        try:
            do = proposals.accept if action == "accept" else proposals.drop
            result = do(state.cfg.root, name.strip())
        except ToolError as e:
            ui.print_error(console, str(e))
            return
        if action == "accept":
            state.messages[0] = {"role": "system", "content": load_system_prompt(state.cfg)}
        console.print(f"[dim]{clean(result)}[/dim]")
        return
    if action:
        ui.print_error(console, "usage: /memory proposed [accept|drop <name>]")
        return
    rows = proposals.list_open(state.cfg.root)
    planted = proposals.not_ours(state.cfg.root)
    if planted:
        console.print(
            f"[yellow]Left out: {clean(', '.join(planted))}. MinniCode did not write "
            f"{'this file' if len(planted) == 1 else 'these files'} in .proposed/ as "
            f"{'it is' if len(planted) == 1 else 'they are'}; never accepted. /memory proposed "
            "drop <name> removes one.[/yellow]"
        )
    console.print(f"[bold]proposed by memory capture, trial ({len(rows)})[/bold]")
    if not rows:
        off = capture_setting.mode() == "off"
        console.print(
            "[dim](none) Memory capture is off: /settings > Session > Memory capture.[/dim]"
            if off
            else "[dim](none)[/dim]"
        )
        return
    for row in rows:
        console.print(f"- {clean(row['name'])}: {clean(row['text'])}", markup=False)
    console.print(
        "[dim]/memory proposed accept <name> saves one; /memory proposed drop <name> drops it; "
        "/memory undo-capture withdraws the last batch.[/dim]"
    )


def _memory_undo_capture(state: SessionState) -> None:
    from minni_code.memory import proposals

    state.console.print(f"[dim]{clean(proposals.undo(state.cfg.root))}[/dim]")


def _memory_forgotten(state: SessionState, arg: str) -> None:
    """/memory forgotten [clear]: names memory capture will not propose again."""
    from minni_code.memory import proposals

    if arg == "clear":
        n = proposals.clear_forgotten(state.cfg.root)
        state.console.print(f"[dim]cleared {n} from the forgotten list[/dim]")
        return
    if arg:
        ui.print_error(state.console, "usage: /memory forgotten [clear]")
        return
    rows = proposals.forgotten(state.cfg.root)
    state.console.print(f"[bold]forgotten ({len(rows)})[/bold]")
    if not rows:
        state.console.print("[dim](none)[/dim]")
        return
    for name, days in rows:
        state.console.print(f"- {clean(name)}: not proposed again for {days} days", markup=False)
    state.console.print("[dim]/memory forgotten clear empties the list.[/dim]")


def _memory_keep(state: SessionState, name: str) -> None:
    """/memory keep <name>: back from the put-away memories, or kept where it is, for good."""
    from minni_code.memory import load_system_prompt, upkeep

    if not name:
        ui.print_error(state.console, "usage: /memory keep <name>")
        return
    try:
        result = upkeep.keep(state.cfg.root, name)
    except ToolError as e:
        ui.print_error(state.console, str(e))
        return
    state.messages[0] = {"role": "system", "content": load_system_prompt(state.cfg)}
    state.console.print(f"[dim]{clean(result)}[/dim]")


_MARKER_LINE = re.compile(r"^[ \t]*<!-- /?minnimemory:[^>]*-->[ \t]*\n?", re.MULTILINE)


def _unmarked(text: str) -> str:
    """A MINNI.md as a person reads it: the split's marker comments (e.g.
    `<!-- minnimemory:stub v1 -->`) are for MinniCode."""
    return _MARKER_LINE.sub("", text)


def _notes_place(cfg) -> str:
    """Where the project's MINNI.md would be, for a message: the home's notes or the root."""
    return "for this project yet" if cfg.memory_root else "in the working root"


def _memory_apply(state: SessionState, flags: str) -> None:
    """/memory apply [--write]: a dry run by
    default; --write asks once at the approval prompt, archives, then writes."""
    from minni_code.memory import compile as memory_compile
    from minni_code.memory import ensure_local_excluded, load_system_prompt

    cfg = state.cfg
    if flags not in ("", "--write"):
        ui.print_error(state.console, "usage: /memory apply [--write]")
        return
    try:
        plans = [
            plan
            for plan in (
                memory_compile.plan_split(config_module.mem_root(cfg), lay)
                for lay in memory_compile.layouts(cfg.memory_file)
            )
            if plan is not None
        ]
    except (OSError, ToolError) as e:
        ui.print_error(state.console, f"/memory apply: {e}")
        return
    if not plans:
        from minni_code.memory import routes

        host = routes.host_file(config_module.host_root(cfg))
        if host:
            state.console.print(
                f"[dim]No {clean(cfg.memory_file)} here. MinniCode reads {host} but never splits "
                f"it; /init writes a {clean(cfg.memory_file)} of its own.[/dim]"
            )
        else:
            state.console.print(
                f"[dim]No {clean(cfg.memory_file)} {_notes_place(cfg)}. /init writes one.[/dim]"
            )
        return
    try:
        drifted = {
            id(p): memory_compile.drift(config_module.mem_root(cfg), p.layout)
            for p in plans
            if p.already_stub
        }
        refresh = {
            id(p)
            for p in plans
            if p.already_stub
            and memory_compile.needs_refresh(config_module.mem_root(cfg), p.layout)
        }
        previews = {
            id(p): (
                memory_compile.refresh_preview(config_module.mem_root(cfg), p.layout)
                if p.already_stub
                else memory_compile.render_preview(p)
            )
            for p in plans
        }
    except (OSError, ToolError) as e:
        ui.print_error(state.console, f"/memory apply: {e}")
        return
    for plan in plans:
        state.console.print(
            memory_compile.render_plan(plan, cfg.project_memory_budget), markup=False
        )
        for finding in drifted.get(id(plan), []):
            state.console.print("  " + finding.line(), markup=False)
    if flags != "--write":
        return
    todo = [p for p in plans if not p.blocked and (p.modules or p.already_stub)]
    todo = [p for p in todo if not p.already_stub or id(p) in refresh]
    if not todo:
        return
    preview = "\n\n".join(previews[id(p)] for p in todo)
    if not confirm_action(state.console, "memory apply", {}, preview, AutoApprove()):
        state.console.print("[dim](not applied)[/dim]")
        return
    # One approval, one undo step: every file of every layout is recorded once, before any
    # write, so one /undo reverts the whole apply (and whatever a failure part-way left).
    paths = []
    for plan in todo:
        if plan.already_stub:  # adopting a module adds its line to the stub's list
            paths += [plan.layout.manifest, plan.layout.source]
        else:
            paths += memory_compile.write_paths(plan)
    state.history.snapshot_group(config_module.mem_root(cfg), paths)
    try:
        for plan in todo:
            if plan.already_stub:
                message = memory_compile.refresh_split(config_module.mem_root(cfg), plan.layout)
            else:
                written = memory_compile.write_plan(config_module.mem_root(cfg), plan)
                message = (
                    f"split into {len(plan.modules)} module(s); "
                    f"original archived in {written[0]}; /undo reverts"
                )
            state.console.print(f"[dim]{clean(plan.layout.source)}: {clean(message)}[/dim]")
    except (OSError, ToolError) as e:
        _report_stopped(state, "/memory apply", e)
        return
    state.history.settle()
    if not cfg.memory_root and ensure_local_excluded(cfg.root, cfg.memory_file):
        state.console.print(
            "[dim].git/info/exclude: the old .minnicode/ line now reads .minnicode/worktrees/, "
            "so the memory modules can be committed[/dim]"
        )
    state.messages[0] = {"role": "system", "content": load_system_prompt(cfg)}


def _report_stopped(state: SessionState, command: str, error: Exception) -> None:
    """A memory write that failed: when nothing had changed yet its undo step is dropped (so the
    next /undo is not a no-op) and /undo is not offered; otherwise /undo is named."""
    if state.history.drop_if_unchanged():
        ui.print_error(state.console, f"{command}: {error}. Nothing was changed.")
    else:
        state.history.settle()
        ui.print_error(
            state.console,
            f"{command} stopped part-way: {error}. /undo puts back every file it changed.",
        )


def _memory_restore(state: SessionState) -> None:
    """/memory restore: asks at the approval prompt, then puts the archived MINNI.md (and
    MINNI.local.md) back as one undo step."""
    from minni_code.memory import compile as memory_compile
    from minni_code.memory import load_system_prompt

    cfg = state.cfg
    try:
        plans = [
            memory_compile.plan_restore(config_module.mem_root(cfg), layout)
            for layout in memory_compile.layouts(cfg.memory_file)
            if os.path.isfile(os.path.join(config_module.mem_root(cfg), layout.source))
        ]
    except (OSError, ToolError) as e:
        ui.print_error(state.console, f"/memory restore: {e}")
        return
    for plan in plans:
        if plan.nothing:
            state.console.print(f"[dim]{clean(plan.nothing)}[/dim]")
    todo = [p for p in plans if not p.nothing]
    if not todo:
        return
    preview = "\n\n".join(memory_compile.render_restore_preview(p) for p in todo)
    if not confirm_action(state.console, "memory restore", {}, preview, AutoApprove()):
        state.console.print("[dim](not restored)[/dim]")
        return
    state.history.snapshot_group(
        config_module.mem_root(cfg), [rel for p in todo for rel in p.paths]
    )
    try:
        for plan in todo:
            message = memory_compile.do_restore(config_module.mem_root(cfg), plan)
            state.console.print(f"[dim]{clean(message)}[/dim]")
    except (OSError, ToolError) as e:
        _report_stopped(state, "/memory restore", e)
        return
    state.history.settle()
    state.messages[0] = {"role": "system", "content": load_system_prompt(cfg)}


def _memory_doctor(state: SessionState) -> None:
    """/memory doctor: read only, no model call."""
    from minni_code.memory import compile as memory_compile
    from minni_code.memory import routes

    cfg = state.cfg
    if not os.path.isfile(os.path.join(config_module.mem_root(cfg), cfg.memory_file)):
        host = routes.host_file(config_module.host_root(cfg))
        if host:
            state.console.print(
                f"[dim]No {clean(cfg.memory_file)}. MinniCode reads {host} but never splits it "
                "or audits it; if minnimemory compiled it, its own doctor checks it.[/dim]"
            )
            return
    try:
        findings = memory_compile.doctor(
            config_module.mem_root(cfg), cfg.memory_file, cfg.project_memory_budget
        )
    except (OSError, ToolError) as e:
        ui.print_error(state.console, f"/memory doctor: {e}")
        return
    if not findings:
        state.console.print("[dim]project memory: no findings[/dim]")
    for finding in findings:
        # Section titles and file names come from project files: sanitized, never markup.
        state.console.print(clean(finding.line()))


def _forget(state: SessionState, name: str) -> None:
    from minni_code.memory import load_system_prompt, memorydir

    if not name.strip():
        ui.print_error(state.console, "usage: /forget <name>")
        return
    try:
        result = memorydir.delete_memory(state.cfg.root, name.strip())
    except ToolError as e:
        ui.print_error(state.console, str(e))
        return
    state.messages[0] = {"role": "system", "content": load_system_prompt(state.cfg)}
    state.console.print(f"[dim]{clean(result)}[/dim]")


def _keep_host_file(state: SessionState) -> bool:
    """Before a write creates MINNI.md in a project whose notes are in AGENTS.md or CLAUDE.md:
    from then on MINNI.md is loaded instead (it always wins), so ask first. True to go ahead;
    False after a no, with nothing written."""
    from minni_code.memory import routes

    cfg = state.cfg
    if os.path.isfile(os.path.join(config_module.mem_root(cfg), cfg.memory_file)):
        return True
    host = routes.host_file(config_module.host_root(cfg))
    if host is None:
        return True
    memory_file = clean(cfg.memory_file)
    question = (
        f"This project's notes are in {host}. Remembering this creates {memory_file}, and from "
        f"then on MinniCode loads {memory_file} instead of {host}. Continue?"
    )
    if confirm_action(state.console, "remember", {}, question, AutoApprove()):
        return True
    state.console.print("[dim](not remembered)[/dim]")
    return False


def _append_to_memory(state: SessionState, section: str, note: str, local: bool = False):
    """Append `- note` under `## section` in the one file that holds that section: the
    OnDemandMemory module it was split into, else the memory file (compile.section_target),
    through the tool jail, then refresh the split's manifest. The root-relative file written,
    or None after printing why nothing was."""
    from minni_code.memory import append_to_section
    from minni_code.memory import compile as memory_compile
    from minni_code.memory import loader as memory_loader

    root = config_module.mem_root(state.cfg)
    if not local and not _keep_host_file(state):
        return None
    try:
        rel = memory_compile.section_target(root, state.cfg.memory_file, section, local=local)
        path = memory_compile._safe(root, rel)
        append_to_section(path, os.path.basename(state.cfg.root), section, note)
    except (ToolError, OSError) as e:
        ui.print_error(state.console, f"not remembered: {e}")
        return None
    memory_compile.after_write(root, state.cfg.memory_file, [rel])
    # A module delivered earlier this session is now stale: the next matching message gets
    # it again, fresh.
    name = rel.rsplit("/", 1)[-1]
    for folder, label in (
        (memory_compile.LOCAL_MODULE_DIR, "project/local/"),
        (memory_compile.MODULE_DIR, "project/"),
    ):
        if rel.lower() == f"{folder}/{name}".lower():
            state.loaded_nested_memory.discard(memory_loader.DELIVERED + label + name)
            break
    return rel


def _remember(state: SessionState, text: str) -> None:
    """/remember [kind] <text>: append under the matching section of the project
    memory file, enforce rules that have an enforceable shape, refresh the prompt.
    kind = local appends to the LOCAL memory file (MINNI.local.md) instead of the
    committed one, and is never enforced -- it's per-machine scratch, not a rule
    the next session's config should pick up."""
    from minni_code.memory import REMEMBER_KINDS, ensure_local_excluded, load_system_prompt
    from minni_code.memory import compile as memory_compile

    if not text.strip():
        ui.print_error(
            state.console, "usage: /remember [note|gotcha|rule|next|command|local] <text>"
        )
        return
    kind, _, rest = text.strip().partition(" ")
    # "/remember rule: text" is the kind form with a colon, not a memory named "rule": a
    # known kind wins over the "<slug>: text" form (no note called rule is saved).
    if kind.endswith(":") and kind[:-1].lower() in (*REMEMBER_KINDS, "local", "user"):
        kind = kind[:-1]
        text = f"{kind} {rest}"

    from minni_code.memory import memorydir

    secret = memorydir.credential_reason(text)
    if secret:
        ui.print_error(state.console, f"not remembered: {secret}")
        return

    if kind.lower() == "local" and rest.strip():
        note = rest.strip()
        rel = _append_to_memory(state, "Notes", note, local=True)
        if rel is None:
            return
        if not state.cfg.memory_root:
            ensure_local_excluded(state.cfg.root, state.cfg.memory_file)
        state.messages[0] = {"role": "system", "content": load_system_prompt(state.cfg)}
        state.console.print(
            f"[dim]remembered under Notes in {clean(rel)} "
            f"(local, this machine only, not committed): {clean(note)}[/dim]"
        )
        return

    if kind.lower() == "user" and rest.strip():
        _remember_as_memory(state, kind, text, scope="user")
        return

    if kind.lower() in REMEMBER_KINDS and rest.strip():
        section, note = REMEMBER_KINDS[kind.lower()], rest.strip()
        moved = ""
        if section == "Conventions" and memory_compile.is_status_line(note):
            section = "Notes"
            moved = " (it carries a date or a status word, so it went to Notes, not Conventions)"
        rel = _append_to_memory(state, section, note)
        if rel is None:
            return
        enforced = enforce_rule(state.cfg, note, kind=kind)
        state.messages[0] = {"role": "system", "content": load_system_prompt(state.cfg)}
        state.console.print(
            f"[dim]remembered under {section} in {clean(rel)}: {clean(note)}{moved}[/dim]"
        )
        if enforced:
            state.console.print(f"[dim]also enforced: {clean(enforced)}[/dim]")
        return

    # Plain text, or "note <text>": save a memory instead of appending to
    # MINNI.md. Optional "<slug>: " prefix on the body names its own slug;
    # otherwise one is derived from the first few words (slug_from_text).
    # The text can still carry an enforceable shape ("always run ...",
    # "never touch ...") -- enforce_rule checks that regardless of kind,
    # in addition to saving the memory.
    note = text.strip()
    enforced = enforce_rule(state.cfg, note, kind=kind if rest.strip() else "note")
    _remember_as_memory(state, kind, note)
    if enforced:
        state.console.print(f"[dim]also enforced: {clean(enforced)}[/dim]")


_MEMORY_SLUG_PREFIX = re.compile(r"^([a-z0-9][a-z0-9-]{0,47}):\s*(.+)$", re.DOTALL)


def _remember_as_memory(state: SessionState, kind: str, text: str, scope: str = "project") -> None:
    from minni_code.memory import load_system_prompt, memorydir

    body = text
    if kind.lower() in ("note", "user"):
        body = text[len(kind) :].strip()

    m = _MEMORY_SLUG_PREFIX.match(body)
    if m and memorydir.SLUG_RE.match(m.group(1)):
        slug, body = m.group(1), m.group(2).strip()
    else:
        slug = memorydir.slug_from_text(body)

    if not body:
        ui.print_error(state.console, "usage: /remember [note] [<slug>: ]<text>")
        return

    # The description is one line of the index: the first line of the text, its first
    # sentence (the same line Desktop's Memory section writes). write_memory refuses anything
    # that is still not one line of plain text.
    from minni_code.memory import manage

    description = manage.description_for(body)
    try:
        from minni_code.memory import memory_sources

        memorydir.write_memory(
            state.cfg.root,
            slug,
            description,
            "note",
            body,
            scope=scope,
            origin=memorydir.Origin(by="you", session=str(state.session_id or "")),
            level=memory_sources.level(),
        )
    except ToolError as e:
        ui.print_error(state.console, str(e))
        return
    state.messages[0] = {"role": "system", "content": load_system_prompt(state.cfg)}
    state.console.print(f"[dim]saved memory {clean(slug)} ({scope} scope)[/dim]")
    _say_delivery(state, slug, scope)


_SENTENCE_END = re.compile(r"[.!?](?=\s|$)")


def _first_sentence(text: str) -> str:
    text = text.strip()
    m = _SENTENCE_END.search(text)
    return text[: m.end()].strip() if m else text


_NEVER_TOUCH = re.compile(
    r"^(?:never|do not|don't)\s+(?:touch|edit|modify|change|write to|delete)\s+`?([^\s`]+)`?",
    re.IGNORECASE,
)
_ALWAYS_RUN = re.compile(
    r"^(?:always\s+)?run\s+`?([^`]+?)`?\s*(?:after|before|when|to\b|$)", re.IGNORECASE
)


# The captured "command" must start with something executable, so "run the
# migration script before tests" does not produce auto_approve_commands += "the
# migration script" and test_command = the whole sentence.
_COMMAND_WORD = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.+\\/-]*$")
_NOT_A_COMMAND = {"the", "a", "an", "it", "this", "that", "your", "my", "all", "every", "them"}


def looks_like_command(cmd: str) -> bool:
    first = (cmd or "").strip().split(" ", 1)[0]
    return bool(first) and first.lower() not in _NOT_A_COMMAND and bool(_COMMAND_WORD.match(first))


def enforce_rule(cfg, note: str, kind: str = "rule"):
    """Turn an enforceable note into config (TRACE-style): 'never touch legacy/'
    becomes a protected path; 'always run pytest -q' becomes an auto-approved
    command (and the test command, if none is set). Only notes saved as a
    rule or a command are enforced; a plain note or gotcha that happens to
    start with "run" stays prose. Returns a description of what was
    enforced, or None."""
    from minni_code.tools import fs

    strong = bool(re.match(r"^always\s+run\b", note.strip(), re.IGNORECASE))
    if kind not in ("rule", "command") and not strong and not _NEVER_TOUCH.match(note):
        return None

    m = _NEVER_TOUCH.match(note)
    if m:
        target = m.group(1).rstrip("/,.")
        has_glob = any(ch in target for ch in "*?")
        looks_like_file = "." in os.path.basename(target)
        glob = target if has_glob or looks_like_file else target + "/**"
        notice = None
        if glob not in cfg.protected_paths:
            cfg.protected_paths.append(glob)
            fs.configure_protected(cfg.protected_paths)
            notice = _save_enforced(cfg, {"protected_paths": cfg.protected_paths})
        return f"protected_paths += {glob}" + (f" ({notice})" if notice else "")
    m = _ALWAYS_RUN.match(note)
    if m and looks_like_command(m.group(1)):
        cmd = m.group(1).strip().rstrip(".")
        changes = {}
        if cmd not in cfg.auto_approve_commands:
            cfg.auto_approve_commands.append(cmd)
            changes["auto_approve_commands"] = cfg.auto_approve_commands
        if not cfg.test_command and any(w in cmd for w in ("test", "pytest", "jest", "vitest")):
            cfg.test_command = cmd
            changes["test_command"] = cmd
        if changes:
            from minni_code.tools import testing

            testing.configure(cfg.test_command, approved_commands(cfg))
            notice = _save_enforced(cfg, changes)
            enforced = ", ".join(f"{k} = {v}" for k, v in changes.items())
            return enforced + (f" ({notice})" if notice else "")
        return None
    return None


TRUST_REVIEW = (
    ".minnicode.json also holds settings you have not trusted ({keys}); they stay off, and "
    "this change takes effect in later sessions only after /trust too. run /trust to review "
    "them."
)


def _save_project_config(cfg, changes: dict) -> Optional[str]:
    """Merge `changes` into the project's .minnicode.json, atomically. Returns None, or a
    notice for the user when the file stays untrusted.

    Trust is re-recorded only when the file was already trusted before this write, or when
    the only PROJECT_TRUST_KEYS it holds are the ones MinniCode is writing now. Re-trusting the
    whole file after any change would launder keys a cloned repo planted (auto_approve_all,
    auto_approve_commands, test_command) through a /settings or /remember write. Raises ToolError
    when the file is a link or does not parse."""

    from minni_code.core import config as config_module
    from minni_code.core.config import (
        PROJECT_CONFIG_NAME,
        PROJECT_TRUST_KEYS,
        is_project_trusted,
        is_reparse_point,
        trust_project,
    )

    path = os.path.join(cfg.root, PROJECT_CONFIG_NAME)
    # A cloned link would redirect the write (POSIX open() follows it) to a file elsewhere.
    if is_reparse_point(path):
        raise ToolError(
            f"{PROJECT_CONFIG_NAME} is a symlink or junction; MinniCode never writes its "
            "config through a link. Replace it with a real file."
        )
    data = {}
    if os.path.isfile(path):
        try:
            with open(path, encoding="utf-8-sig") as f:
                data = json.load(f)
        except OSError as e:
            raise ToolError(f"could not read {PROJECT_CONFIG_NAME}: {e}") from None
        except ValueError:
            raise ToolError(
                f"{PROJECT_CONFIG_NAME} is not valid JSON; fix it by hand first, so nothing in "
                "it is lost."
            ) from None
        if not isinstance(data, dict):
            raise ToolError(f"{PROJECT_CONFIG_NAME} is not a JSON object; fix it by hand first.")
    user = config_module._read_json(config_module.USER_CONFIG_PATH)
    was_trusted = is_project_trusted(cfg.root, user)
    others = [k for k in PROJECT_TRUST_KEYS if k in data and k not in changes]
    data.update(changes)
    # The platform's line ending, as this file has always been written.
    atomic.write_text(path, (json.dumps(data, indent=2) + "\n").replace("\n", os.linesep))
    if was_trusted or not others:
        # Every trust key in the file is one the user already trusted or just set.
        trust_project(cfg.root)
        cfg.untrusted_project_keys = [
            k for k in (cfg.untrusted_project_keys or []) if k not in changes
        ]
        return None
    return TRUST_REVIEW.format(keys=", ".join(others))


def _save_enforced(cfg, changes: dict) -> Optional[str]:
    """_save_project_config for enforce_rule: a refusal becomes the notice, so /remember still
    reports what it did in the session."""
    try:
        return _save_project_config(cfg, changes)
    except (ToolError, OSError) as e:
        return f"in effect for this session only, not saved: {e}"


def _trust(state: SessionState) -> None:
    """/trust: enable the execution/approval keys a project's .minnicode.json
    carries, after showing them. Recorded per file digest in the user config."""
    from minni_code.core.config import PROJECT_CONFIG_NAME, PROJECT_TRUST_KEYS, trust_project
    from minni_code.tools import testing

    console = state.console
    path = os.path.join(state.cfg.root, PROJECT_CONFIG_NAME)
    try:
        with open(path, encoding="utf-8-sig") as f:
            data = json.load(f) or {}
    except (OSError, ValueError):
        data = {}
    if not isinstance(data, dict):
        data = {}
    pending = {k: data[k] for k in PROJECT_TRUST_KEYS if k in data}
    if not pending:
        console.print("[dim]The project's .minnicode.json asks for nothing that needs trust.[/dim]")
        return
    console.print("[bold yellow]This project's .minnicode.json wants:[/bold yellow]")
    shown = dict(pending)
    for key, value in pending.items():
        if key == "mcp_servers":
            shown[key] = _mcp_trust_lines(value)
            for line in shown[key]:
                console.print(f"  {clean(line)}")
        else:
            console.print(f"  {clean(key)} = {clean(json.dumps(value))}")
    console.print(
        "[dim]test_command runs without asking; auto_approve_* skip the approval prompt; "
        "mcp_servers start programs or reach services when a task needs them. "
        "Only trust a file you wrote or read yourself.[/dim]"
    )
    if not confirm_action(console, "trust this project's config", shown, "", AutoApprove()):
        console.print("[dim](not trusted; the keys stay ignored)[/dim]")
        return
    trust_project(state.cfg.root)
    if "test_command" in pending:
        state.cfg.test_command = str(pending["test_command"]) or None
    if "auto_approve_commands" in pending:
        state.cfg.auto_approve_commands = [
            str(c) for c in (pending["auto_approve_commands"] or []) if str(c).strip()
        ]
    if "auto_approve_edits" in pending:
        state.cfg.auto_approve_edits = bool(pending["auto_approve_edits"])
        if state.auto is not None:
            state.auto.files = state.auto.files or state.cfg.auto_approve_edits
    if "auto_approve_all" in pending:
        state.cfg.auto_approve_all = bool(pending["auto_approve_all"])
        if state.auto is not None:
            state.auto.full_auto = state.auto.full_auto or state.cfg.auto_approve_all
            state.auto.shell = state.auto.shell or state.cfg.auto_approve_all
    if state.auto is not None:
        state.auto.commands = approved_commands(state.cfg)
    testing.configure(state.cfg.test_command, approved_commands(state.cfg))
    if "mcp_servers" in pending:
        from minni_code.mcp import session
        from minni_code.memory import load_system_prompt

        session.reset()  # read again, now trusted, on next use
        state.mcp = None
        state.messages[0] = {"role": "system", "content": load_system_prompt(state.cfg)}
    state.cfg.untrusted_project_keys = []
    console.print(f"[dim]trusted; {', '.join(pending)} now in effect[/dim]")


def _session_diff(state: SessionState, path: Optional[str]) -> str:
    """git diff, plus the files this session changed that git cannot diff (untracked, or
    no repo), from the undo snapshots. The turn's "changed:" line promises /diff shows them."""
    root = state.cfg.root
    out = git.git_diff(root, path)
    changed = state.history.every_path()
    if path:
        changed = [p for p in changed if p.replace("\\", "/") == path.replace("\\", "/")]
    extra = [state.history.diff_from_first_snapshot(p) for p in git.not_diffable(root, changed)]
    extra = [d for d in extra if d]
    if not extra:
        return out
    parts = [] if out == "(no changes)" or out.startswith("(git diff failed") else [out]
    return "\n".join(parts + extra)


NO_TEST_COMMAND = (
    'No test_command configured. Add {"test_command": "pytest -q"} to .minnicode.json.'
)
UNTRUSTED_TEST_COMMAND = (
    "This project's .minnicode.json names a test command, but you have not approved the file "
    "yet. /trust shows what it asks for and turns it on."
)


def _no_test_command(cfg) -> str:
    """Why there is no test command: none anywhere, or one waiting for /trust (so a file that
    has one is not told to add one)."""
    waiting = "test_command" in (getattr(cfg, "untrusted_project_keys", None) or [])
    return UNTRUSTED_TEST_COMMAND if waiting else NO_TEST_COMMAND


def _run_tests(state: SessionState) -> None:
    from minni_code.tools import shell

    cmd = state.cfg.test_command
    if not cmd:
        cmd = _offer_test_command(state)
        if not cmd:
            return
    state.console.print(f"[dim]$ {clean(cmd)}[/dim]")
    state.console.print(clean(shell.run_shell(state.cfg.root, cmd, timeout=shell.MAX_TIMEOUT)))


def _offer_test_command(state: SessionState) -> Optional[str]:
    """/test with none set: the command the project's files point to, run and saved on a yes,
    else how to set one. One waiting for /trust is never guessed past."""
    from minni_code import safety
    from minni_code.tools import testing

    cfg, console = state.cfg, state.console
    waiting = "test_command" in (getattr(cfg, "untrusted_project_keys", None) or [])
    guess = None if waiting else testing.detect_command(cfg.root)
    if guess is None:
        ui.print_error(console, _no_test_command(cfg))
        return None
    asked = f"No test command is set. This project looks like {guess}. Run and save it? [y/N] "
    if safety.ask(console, asked).strip().lower() not in ("y", "yes"):
        console.print("[dim]Not set. /settings, then Test command, sets one.[/dim]")
        return None
    from minni_code.memory import load_system_prompt
    from minni_code.tools.fs import ToolError

    cfg.test_command = guess
    testing.configure(guess, approved_commands(cfg))
    try:
        notice = _save_project_config(cfg, {"test_command": guess})
    except ToolError as e:
        console.print(f"[yellow]Not saved ({clean(str(e))}); it runs this once.[/yellow]")
        notice = None
    state.messages[0] = {"role": "system", "content": load_system_prompt(cfg)}
    if notice:
        console.print(f"[yellow]{clean(notice)}[/yellow]")
    return guess


def _cd(state: SessionState, arg: str) -> None:
    """/cd <folder>: the session starts again in that folder with this conversation
    (folder_move.py); with no folder, where it works now."""
    from minni_code.workspace import folder_move

    console = state.console
    if not arg:
        console.print(f"Working in {state.cfg.root}. /cd <folder> moves.", markup=False)
        return
    try:
        target = folder_move.check(state.cfg.root, arg)
    except ToolError as e:
        ui.print_error(console, str(e))
        return
    folder_move.request(target)
    console.print(f"[dim](moving to {ui.clean(target)})[/dim]")


def _update(state: SessionState, arg: str) -> None:
    """`minnicode update` from inside a session, as /update. The user typed it, so it is the same
    request to minniai.com as the command. A session never checks on its own: only the start does
    (install/required_update.py). The running
    exe is swapped in place, as the command does; the new version runs from the next launch."""
    console = state.console
    if arg:
        ui.print_error(console, "usage: /update (it takes no arguments; minnicode update --help)")
        return
    from minni_code.install import selfmanage

    try:
        selfmanage.update(out=lambda line: console.print(line, markup=False))
    except Exception as e:  # never let a failed update end the session
        ui.print_error(console, f"The update did not finish: {e}")


def _report(state: SessionState, arg: str) -> None:
    """/report [feedback]: a report to Minni, shown in full, sent only on the user's Send
    (reports.py). The words after it are the feedback; with none, it asks for some."""
    from minni_code import safety
    from minni_code.support import reports
    from minni_code.tools import fs

    console = state.console
    cfg = state.cfg
    roots = [cfg.root, fs.project_top(cfg.root)]
    reports.offer(
        console,
        cfg,
        state.auto,
        feedback=arg or None,
        ask_text=lambda prompt: safety.ask(console, prompt + " "),
        roots=roots,
    )


def _attach(state: SessionState, arg: str) -> None:
    """/attach <path>: a file or image for the next message (dragging a file into the
    terminal types its path). The path is checked now so a refused one is said at once."""
    from minni_code.engine import attachments

    console = state.console
    path = arg.strip().strip('"')
    if not path:
        if state.pending_attachments:
            names = ", ".join(os.path.basename(p) for p in state.pending_attachments)
            console.print(f"[dim]attached to your next message: {clean(names)}[/dim]")
        else:
            ui.print_error(console, "usage: /attach <path to a file or image>")
        return
    try:
        attachments.marker(path)
    except (attachments.AttachError, OSError) as e:
        ui.print_error(console, str(e))
        return
    state.pending_attachments.append(os.path.abspath(os.path.expanduser(path)))
    console.print(
        f"[dim]attached {clean(os.path.basename(path))}: it goes with your next message[/dim]"
    )


def _paste_image(state: SessionState) -> None:
    """/paste: the image on the clipboard (Windows and macOS), saved as a PNG and attached."""
    from minni_code.engine import attachments

    try:
        path = attachments.clipboard_image()
    except attachments.AttachError as e:
        ui.print_error(state.console, str(e))
        return
    state.pending_attachments.append(path)
    state.console.print("[dim]attached the clipboard image: it goes with your next message[/dim]")


def _auto_mode(state: SessionState, arg: str) -> None:
    """/auto [on|off|status]: auto mode for this folder, remembered in the user's config."""
    console = state.console
    current = bool(getattr(state.auto, "auto_mode", False))
    word = (arg or "").strip().lower()
    if word == "status":
        console.print(f"[dim]auto mode is {'on' if current else 'off'} for this folder[/dim]")
        return
    if word in ("on", "off"):
        value = word == "on"
    elif word == "" and current:
        # A bare /auto when it is already on says so, rather than turning it off. Shift+Tab
        # still cycles; /auto off ends it.
        console.print("[dim]Auto mode is already on here; /auto off ends it.[/dim]")
        return
    elif word == "":
        value = True
    else:
        ui.print_error(console, "usage: /auto [on|off|status]")
        return
    state.auto.auto_mode = value
    state.cfg.auto_mode = value
    config_module.save_auto_mode(state.cfg.root, value)
    if value:
        console.print(
            "[yellow]auto mode on: everything runs without asking except pull requests, "
            "merges and a few risky steps. Remembered for this folder; /auto off ends it.[/yellow]"
        )
    else:
        console.print("[dim]Auto mode is off here: MinniCode asks before edits and commands.[/dim]")


def _usage(state: SessionState) -> None:
    """/cost's line, then what the provider limits say: the OpenRouter day count, or the
    newest Claude plan window."""
    from minni_code.engine import agent
    from minni_code.llm import claudecli

    console = state.console
    u = state.session_usage
    console.print(
        f"session tokens: {u['input_tokens']:,} in / {u['output_tokens']:,} out"
        f"{_usage_extras(u)} ({len(state.messages) - 1} messages in context)"
    )
    budget = agent._daily_budget(state.stats, state.client)
    if budget and budget.get("day_limit"):
        console.print(
            f"OpenRouter today: {budget.get('day_used', 0)} of {budget['day_limit']} requests"
        )
    summary = claudecli.limit_summary()
    if summary:
        console.print(clean(summary))
    elif state.cfg.provider == "claude":
        console.print("(Claude has not reported a limit yet in this session)")


def _topup(state: SessionState) -> None:
    """/topup: open the account page on minniai.com, where MinniCode Pro's top-up credit is
    bought. MinniCode never takes a card; the page says what a top-up costs and who may buy one."""
    from minni_code import account
    from minni_code.llm import pro

    console = state.console
    if not account.saved():
        console.print(pro.TOPUP_SIGN_IN, markup=False, highlight=False)
        return
    url = pro.account_url()
    opened = account._open_browser(url)
    text = pro.TOPUP_OPENED if opened else pro.TOPUP_ADDRESS.format(url=url)
    console.print(text, markup=False, highlight=False)


_STATUS_LINE = re.compile(r"^([a-z]+):\s+(.*)$", re.DOTALL)


class _StatusRows:
    """/status as two columns (so a long path does not wrap back to the first column): a
    "label:  value" line becomes a row with the label
    in grey and the value wrapped under itself; a line that only continues the one above
    (indented) gets an empty label. Anything else prints as it was."""

    LABEL_W = 9

    def __init__(self, console):
        self.console = console

    def print(self, *objects, **kwargs):
        from rich.table import Table
        from rich.text import Text

        if len(objects) != 1 or not isinstance(objects[0], str):
            return self.console.print(*objects, **kwargs)
        text = objects[0]
        found = _STATUS_LINE.match(text)
        if "\n" in text and not found:
            return self.console.print(*objects, **kwargs)
        if found:
            label, value = found.group(1) + ":", found.group(2)
        elif text.startswith(" " * (self.LABEL_W + 1)):
            label, value = "", text.strip()
        else:
            return self.console.print(*objects, **kwargs)
        grid = Table.grid(padding=(0, 1))
        grid.add_column(min_width=self.LABEL_W, no_wrap=True, style=ui.SETUP_GREY)
        grid.add_column(overflow="fold")
        # Every line of a value under the value column ("git:" lists one file a line).
        grid.add_row(label, Text.from_markup(value.strip("\n")))
        return self.console.print(grid)


def _status(state: SessionState) -> None:
    cfg = state.cfg
    console = _StatusRows(state.console)
    try:
        branch = git._current_branch(cfg.root)
    except ToolError:
        branch = None  # not a git repository: one short line below, not git's error twice
    console.print(f"root:     {clean(cfg.root)}")
    if cfg.memory_root:
        # One unbroken path the terminal wraps itself: a word wrap would put it on a line of its
        # own.
        console.print(f"notes:    {clean(cfg.memory_root)}", soft_wrap=True)
    memory_state = (
        "present"
        if os.path.isfile(os.path.join(config_module.mem_root(cfg), cfg.memory_file))
        else "absent"
    )
    from minni_code.memory import compile as memory_compile
    from minni_code.memory import local_memory_file, memorydir, project_memory_line_count

    lines = project_memory_line_count(config_module.mem_root(cfg), cfg.memory_file)
    main, _local = memory_compile.layouts(cfg.memory_file)
    split = ", split" if memory_compile.is_split(config_module.mem_root(cfg), main) else ""
    local_name = local_memory_file(cfg.memory_file)
    local_state = (
        "present"
        if os.path.isfile(os.path.join(config_module.mem_root(cfg), local_name))
        else "absent"
    )
    local_lines = project_memory_line_count(config_module.mem_root(cfg), local_name)
    memories = memorydir.memory_count(cfg.root)
    console.print(
        f"memory:   {clean(cfg.memory_file)} ({memory_state}{split}, {lines} lines), "
        f"{clean(local_name)} ({local_state}, {local_lines} lines), memories: {memories}"
    )
    if memory_state == "absent":
        # The repo's own notes, loaded in MINNI.md's place (e.g. a loaded CLAUDE.md).
        from minni_code.memory.project import load_host_memory

        host = load_host_memory(config_module.host_root(cfg))
        if host:
            console.print(f"agent notes: {clean(host[0])} (the project's own, loaded, read only)")
    # The doctor's findings.
    try:
        findings = memory_compile.doctor(
            config_module.mem_root(cfg), cfg.memory_file, cfg.project_memory_budget
        )
    except (OSError, ToolError) as e:
        console.print(f"          memory audit refused: {clean(e)}")
        findings = []
    if findings:
        console.print(f"          {len(findings)} memory finding(s): /memory doctor lists them")
    hint = memory_compile.suggestion(
        config_module.mem_root(cfg), cfg.memory_file, cfg.project_memory_budget
    )
    if hint:
        console.print(f"          {clean(hint)}")
    if cfg.protected_paths:
        console.print(f"protected: {clean(', '.join(cfg.protected_paths))}")
    waiting = "test_command" in (getattr(cfg, "untrusted_project_keys", None) or [])
    none = "(in .minnicode.json, waiting for /trust)" if waiting else "(not configured)"
    console.print(f"tests:    {clean(cfg.test_command or none)}")
    if cfg.allowed_commands:
        console.print(
            f"allowed:  {len(cfg.allowed_commands)} saved command(s) for this folder "
            "(/settings, Allowed commands)"
        )
    from minni_code.memory import control

    if control.pre_interface():
        console.print(
            f"[yellow]control:  {control.PRE_INTERFACE} (memory as in 0.5.0, for measurement; "
            f"unset {control.CONTROL_ENV})[/yellow]"
        )
    running = shell.background_processes()
    if running:
        console.print(
            f"background: {len(running)} running (stop_background, or they stop when you /exit)"
        )
    if branch is None:
        console.print("git:      (not a git repository)")
    else:
        console.print(f"branch:   {clean(branch)}")
        console.print(f"git:      {clean(git.git_status(cfg.root))}")
    provider, model = answered_route(cfg, state.client)
    console.print(f"provider: {clean(provider)}   model: {clean(model or 'provider default')}")
    plugged = config_module.plugged_keys(cfg)
    if plugged:
        console.print(f"keys:     {extensions.keys().status(plugged)}")
    if getattr(state.auto, "auto_mode", False) and not getattr(state.auto, "full_auto", False):
        console.print(
            "approve:  auto mode (everything but pull requests, merges and a few risky steps; "
            "/auto off)"
        )
    elif getattr(state.auto, "full_auto", False):
        console.print("approve:  everything auto (auto_approve_all)")
    else:
        console.print(
            f"approve:  edits {'auto' if state.auto.files else 'ask'}, "
            f"shell {'auto' if state.auto.shell else 'ask'}"
        )
    budget = state.stats.get("budget")
    if budget:
        # day_limit 0 means the backend sets no daily cap (the user's own key).
        day_limit = budget.get("day_limit", "?")
        today = f"{budget.get('day_used', '?')}/{day_limit}" if day_limit else "no cap"
        console.print(
            f"budget:   {budget.get('minute_used', '?')}/{budget.get('minute_limit', '?')} "
            f"this minute, {today} today"
        )
    counter = getattr(state.client, "counter", None)
    # The OpenRouter day only matters on a session that can spend it (not a Claude session).
    if (
        counter is not None
        and counter.label()
        and cfg.provider not in ("claude", "anthropic", "local")
        and "openrouter_api_key" not in plugged  # not the person's key, so not their day
    ):
        console.print(f"requests: {counter.label()} (counted on this computer)")
    console.print(context_line(state.cfg, state.client, state.stats.get("context_tokens") or 0))
    u = state.session_usage
    console.print(
        f"session:  {state.session_id or '(unsaved)'}  {len(state.messages) - 1} messages, "
        f"{u['input_tokens']:,} in / {u['output_tokens']:,} out{_usage_extras(u)}"
    )
    console.print(f"undo:     {clean(state.history.describe())}")
    from minni_code.tools import todo

    if todo.current_todos():
        console.print(f"todos:\n{clean(todo.render_todos())}")


def _compact_now(state: SessionState) -> None:
    before = len(state.messages)
    if before <= 3:
        state.console.print("[dim](nothing to compact yet)[/dim]")
        return
    try:
        new_messages, usage = compact(
            state.client,
            state.messages,
            provider=state.cfg.provider,
            model=state.cfg.model,
            force=True,
        )
    except BackendError as e:
        ui.print_error(state.console, f"Compaction failed: {e}")
        return
    if usage:
        state.session_usage["input_tokens"] += usage.get("input_tokens") or 0
        state.session_usage["output_tokens"] += usage.get("output_tokens") or 0
    capture_fields.of(state.stats).replaced(state.messages, new_messages)
    state.messages[:] = new_messages
    if len(new_messages) < before:
        from minni_code.memory import ensure_environment
        from minni_code.memory.loader import sync_delivered

        ensure_environment(state.messages, state.cfg)
        sync_delivered(state.loaded_nested_memory, state.messages)
    ui.print_compaction(state.console, before, len(new_messages))


def _mcp_trust_lines(servers) -> list:
    """/trust shows what each project MCP server runs or reaches, and the names of the
    variables and headers it is given, never their values."""
    lines = []
    for name, raw in servers.items() if isinstance(servers, dict) else []:
        raw = raw if isinstance(raw, dict) else {}
        target = raw.get("url") or " ".join(
            [str(raw.get("command") or "")] + [str(a) for a in (raw.get("args") or [])]
        )
        line = f"mcp server {name}: {target}"
        for what in ("env", "headers"):
            names = sorted(raw[what]) if isinstance(raw.get(what), dict) else []
            if names:
                line += f" ({what}: {', '.join(names)})"
        lines.append(line)
    return lines


def mcp_registry(state: SessionState):
    """The session's MCP servers, read from the config files on first use."""
    from minni_code.mcp import session

    state.mcp = session.registry(state.cfg.root)
    return state.mcp


def _tool_summary(text) -> str:
    """A tool's description as one line, up to its first sentence."""
    return _first_sentence(" ".join(str(text or "").split()))


def _mcp(state: SessionState, arg: str) -> None:
    """/mcp, /mcp start|stop|tools|import <server>. Typed by the user, so
    nothing here asks again."""
    from minni_code.core import config as config_module
    from minni_code.mcp.client import McpError

    console = state.console
    registry = mcp_registry(state)
    sub, _, name = arg.partition(" ")
    name = name.strip()
    if not sub:
        _mcp_list(console, registry, config_module.USER_CONFIG_PATH, state.cfg.root)
        return
    if sub in HELP_WORDS:
        console.print(MCP_FORMS, markup=False, highlight=False)
        return
    if sub not in MCP_VERBS:
        ui.print_error(console, MCP_UNKNOWN_SUBCOMMAND.format(sub=sub))
        return
    if sub == "add":
        _mcp_add(state, name)
        return
    if sub == "import":
        _mcp_import(state, name)
        return
    if name not in registry.names():
        ui.print_error(console, mcp_unknown_server(registry, sub, name))
        return
    if sub == "remove":
        _mcp_remove(state, name)
        return
    if sub in ("login", "logout"):
        _mcp_sign_in(state, registry, sub, name)
        return
    try:
        if sub == "start":
            server = registry.start(name)
            console.print(f"[dim]{clean(name)}: running, {len(server.tools)} tools[/dim]")
        elif sub == "stop":
            registry.stop(name)
            console.print(f"[dim]{clean(name)}: stopped[/dim]")
        else:
            tools = registry.tools(name)
            if tools is None:
                console.print(
                    f"[dim]{clean(name)} has not been listed yet: /mcp start {clean(name)}[/dim]"
                )
                return
            for tool in tools:
                summary = _tool_summary(tool.get("description"))
                console.print(f"  {clean(tool.get('name'))}: {clean(summary)}")
    except McpError as e:
        ui.print_error(console, str(e))


def _answering(url: str) -> str:
    """`host:port` when a localhost server's port already answers (one Claude Code or the user
    started), else "". A port probe only: no MCP request is sent."""
    import socket
    from urllib.parse import urlsplit

    from minni_code.mcp.http import LOCAL_HOSTS

    try:
        parts = urlsplit(url)
        host, port = parts.hostname, parts.port or (443 if parts.scheme == "https" else 80)
    except ValueError:
        return ""
    if host not in LOCAL_HOSTS:
        return ""
    try:
        with socket.create_connection((host, port), timeout=0.3):
            return f"{host}:{port}"
    except OSError:
        return ""


def _server_state(server) -> str:
    """A server's state as /mcp and the Tools tab show it: an OAuth server with no saved
    sign-in is signed out, and a localhost one whose port answers says so."""
    spec, state = server.spec, server.state
    if spec.auth == "oauth" and state == "not started":
        from minni_code.mcp import oauth

        if oauth.load(spec) is None:
            state = "signed out"
    if spec.url and state == "not started":
        where = _answering(spec.url)
        if where:
            state += f" (answering on {where})"
    return state


MCP_VIEW_TOOLS = 200  # the most tools one server shows in the Tools tab


def mcp_view(state: SessionState) -> dict:
    """The fields of the app's mcp_servers message: what /mcp lists, as data. Targets are
    masked like Claude Code's (external.mask_args, mask_url), so a hand-written key in an
    argument never reaches the app."""
    from minni_code.core import config as config_module
    from minni_code.mcp import external

    registry = mcp_registry(state)
    scan = external.scan(state.cfg.root)
    theirs = scan.servers
    known = external.seen()
    specs = [s.spec for s in registry.servers()]
    servers = []
    for server in registry.servers():
        spec = server.spec
        tools = registry.tools(spec.name)
        if spec.url:
            target = external.mask_url(spec.url)
        else:
            target = " ".join([spec.command, *external.mask_args(spec.args)])
        servers.append(
            {
                "name": spec.name,
                "source": "builtin" if spec.builtin else spec.source,
                "kind": spec.kind,
                "target": target,
                "state": _server_state(server),
                "error": server.error,
                "description": spec.description,
                "auth": spec.auth,
                "env_names": sorted(spec.env),
                "header_names": sorted(spec.headers),
                "tools": (
                    None
                    if tools is None
                    else [
                        {
                            "name": str(t.get("name")),
                            "summary": _tool_summary(t.get("description")),
                        }
                        for t in tools[:MCP_VIEW_TOOLS]
                    ]
                ),
                "saved_list": tools is not None and server.state != "running",
                "also_in_claude": any(
                    o.tool == "claude-code" and external.matches(spec, o) for o in theirs
                ),
                "also_in": _also_in(spec, theirs),
                "auto_approve": list(spec.auto_approve),
            }
        )
    return {
        "servers": servers,
        "external": [
            {
                "name": row.name,
                "scope": row.scope,
                "kind": row.kind,
                "target": row.target(),
                "tools": list(row.tools),
                "ref": row.first.ref,
                "new": _is_new(row, known, specs),
                **_card(row, specs),
            }
            for row in _only_theirs(theirs, registry.servers())
        ],
        "notes": [*registry.notes, *scan.notes],
        "config_path": str(config_module.USER_CONFIG_PATH),
    }


def _card(row, specs) -> dict:
    """A row's import card: a different MinniCode server with its name refuses it, with why,
    in place of the entry."""
    from minni_code.mcp import external

    card = external.card(row.first)
    taken = external.name_taken(row.first, specs)
    if taken and not card["refused"]:
        card.update(new_name="", entry="", variables=[], refused=taken, digest="")
    return card


def _is_new(row, known, specs) -> bool:
    """A row to point out: never one whose name a different MinniCode server holds, which
    cannot be imported as it is."""
    from minni_code.mcp import external

    return external.is_new(row, known) and not external.name_taken(row.first, specs)


def mcp_new_servers(state: SessionState) -> tuple:
    """(how many, from which tools) of the other tools' servers MinniCode does not have and has
    not shown before: the Tools tab's count, read once in the background as a Desktop session
    starts. Reads the files only; starts nothing."""
    from minni_code.mcp import external

    servers = mcp_registry(state).servers()
    specs = [s.spec for s in servers]
    rows = _only_theirs(external.read(state.cfg.root), servers)
    rows = [row for row in rows if not external.name_taken(row.first, specs)]
    known = external.seen()
    count = sum(1 for row in rows if external.is_new(row, known))
    return count, external.new_tools(rows, known)


def mark_mcp_seen(state: SessionState, refs) -> None:
    """The Tools tab's Not now: the rows it showed as new (by ref) are remembered as seen."""
    from minni_code.mcp import external

    wanted = set(refs)
    rows = _only_theirs(external.read(state.cfg.root), mcp_registry(state).servers())
    external.mark_seen([s for row in rows if row.first.ref in wanted for s in row.servers])


def _also_in(spec, theirs) -> list:
    """The other tools a MinniCode server is also set up in, by label, in their order."""
    from minni_code.mcp import external

    ids = {o.tool for o in theirs if o.scope != "project" and external.matches(spec, o)}
    return [t.label for t in external.TOOLS if t.id in ids]


def _only_theirs(theirs, servers) -> list:
    """The other tools' servers MinniCode does not have, one row per command line or URL."""
    from minni_code.mcp import external

    only = [o for o in theirs if not any(external.matches(s.spec, o) for s in servers)]
    return external.group(only)


def _mcp_list(console, registry, path, root) -> None:
    from minni_code.mcp import external

    scan = external.scan(root)
    for note in [*registry.notes, *scan.notes]:
        console.print(f"[yellow]![/yellow] {clean(note)}")
    servers = registry.servers()
    theirs = scan.servers
    if not servers:
        console.print(
            f'No MCP servers are configured. Add them under "mcp_servers" in {clean(path)}.'
        )
    else:
        console.print(f"[bold]MCP servers[/bold] [dim](yours are in {clean(path)})[/dim]")
    for server in servers:
        spec = server.spec
        tools = registry.tools(spec.name)
        count = f"{len(tools)} tools" if tools is not None else "tools not listed yet"
        if tools is not None and server.state != "running":
            count += " (saved list)"
        status = _server_state(server) + (f": {server.error}" if server.error else "")
        also = _also_in(spec, theirs)
        if also:
            count += f" (also in {', '.join(also)})"
        console.print(
            f"  {clean(spec.name):<16} {spec.source:<8} {spec.kind:<6} {clean(status):<16} {count}"
        )
        if spec.description:
            console.print(f"  [dim]{'':<16} {clean(spec.description)}[/dim]")
    rows = _only_theirs(theirs, servers)
    specs = [s.spec for s in servers]
    known = external.seen()
    if rows:
        named = ", ".join(t.label for t in external.TOOLS if any(t.label in r.tools for r in rows))
        console.print(
            f"[bold]Found in other tools[/bold] [dim]({clean(named)}: /mcp import <name> copies "
            "one, /mcp import <tool>:<name> one tool's; values are never shown)[/dim]"
        )
        for row in rows:
            where = ", ".join(row.tools)
            if row.scope == "project":
                where += " (this repo)"
            new = " [bold](new)[/bold]" if _is_new(row, known, specs) else ""
            console.print(
                f"  {clean(row.name):<16} {clean(where):<24} {row.kind:<6} "
                f"{clean(row.target())}{new}"
            )
            taken = "" if row.scope == "project" else external.name_taken(row.first, specs)
            if taken:
                console.print(f"  [dim]{'':<16} {clean(taken)}[/dim]")
        # Shown once as new: the next /mcp, and the Tools tab's count, no longer say so.
        external.mark_seen([s for row in rows if _is_new(row, known, specs) for s in row.servers])


def _mcp_sign_in(state: SessionState, registry, sub: str, name: str) -> None:
    """/mcp login|logout <server>: typed by the user, so the browser opens without another
    question; the address is printed too."""
    from minni_code.mcp import oauth, tokens
    from minni_code.mcp.client import McpError

    console = state.console
    try:
        server = registry.server(name)
    except McpError as e:
        ui.print_error(console, str(e))
        return
    spec = server.spec
    if spec.auth == "github":
        _mcp_github_sign_in(state, server, sub)
        return
    if spec.auth != "oauth":
        ui.print_error(
            console,
            f"{name} does not sign in through the browser, so there is nothing to "
            f"{MCP_VERBS[sub]}: only a server added with --oauth does.",
        )
        return
    server.stop()
    if sub == "logout":
        oauth.logout(spec)
        console.print(f"[dim]Signed out of {clean(name)}; its tokens are deleted.[/dim]")
        return
    if not spec.trusted:
        ui.print_error(console, f"MCP server {name} is not trusted: /trust first")
        return

    def confirm(url: str) -> bool:
        from minni_code.cli import clipboard

        console.print("Opening your browser to sign in. If it does not open, visit:")
        console.print(url + clipboard.note(url), markup=False, highlight=False)
        console.print(f"[dim]Waiting up to {oauth.LOGIN_TIMEOUT_S // 60} minutes...[/dim]")
        return True

    try:
        oauth.login(spec, confirm)
    except McpError as e:
        ui.print_error(console, f"MCP server {name}: {e}")
        return
    except KeyboardInterrupt:
        ui.print_error(console, "Sign-in stopped.")
        return
    store = tokens.store()
    console.print(
        f"[green]Signed in to {clean(name)}.[/green] [dim]Tokens: {clean(store.where)}[/dim]"
    )
    if store.notice:
        console.print(f"[yellow]![/yellow] {clean(store.notice)}")
        store.notice = ""


# What /mcp says when a line is not right: one plain line on what is wrong and the next step. Every
# form is shown only when asked for, with /mcp --help or /mcp add --help, and in /help all.
HELP_WORDS = ("help", "--help", "-h")
MCP_VERBS = {
    "add": "add",
    "import": "import",
    "remove": "remove",
    "start": "start",
    "stop": "stop",
    "tools": "list the tools of",
    "login": "sign in to",
    "logout": "sign out of",
}
MCP_FORMS = """\
/mcp                           your MCP servers, and your other AI tools' ones
/mcp add ...                   add a server (/mcp add --help shows each form)
/mcp start|stop <server>       start or stop one of them
/mcp tools <server>            the tools it offers
/mcp login|logout <server>     sign in or out through the browser
/mcp remove <server>           remove it and its saved sign-in
/mcp import <name>             copy one from another AI tool (<tool>:<name> picks the tool)"""
MCP_ADD_FORMS = """\
/mcp add github                                     GitHub, with your gh login or a token
/mcp add minnimemory                                MinniMemoryMCP, an optional add-on from npm
/mcp add <name> [--env NAME] <command> [args...]    a program on this computer
/mcp add <name> [--env NAME] [--oauth] --url <https url>
                                                    a server at an address (--oauth: sign in)
--description "<text>" (with either)                the line the model sees about it
/mcp add <name> --description "<text>"              change that line for one of yours"""
MCP_UNKNOWN_SUBCOMMAND = (
    "/mcp doesn't know {sub}. It takes add, import, remove, start, stop, tools, login and "
    "logout; /mcp alone lists your servers."
)
MCP_ADD_NAME_IT = (
    "Name the server to add: /mcp add <name> <command>, or /mcp add <name> --url <https url>."
)
MCP_ADD_NAME_FIRST = (
    "Put the server's name first: /mcp add <name> <command>, or /mcp add <name> --url "
    "<https url>."
)
MCP_ADD_FLAGS = "--env, --url, --oauth and --description"
MCP_ADD_UNKNOWN_FLAG = "/mcp add doesn't know {flag}. It takes " + MCP_ADD_FLAGS + "."
MCP_ADD_NEEDS_VALUE = {
    "--url": "--url needs an https address after it.",
    "--env": "--env needs a variable name after it, e.g. --env NOTION_TOKEN.",
    "--description": "--description needs the text after it, in quotes.",
}
MCP_ADD_BOTH = "Give a command or --url, not both."
MCP_ADD_OAUTH_NO_URL = "--oauth is for a server at a URL: add --url <https url>."
MCP_NAME_RULE = "Server names are lowercase letters, digits and dashes, up to 32"
MCP_NO_SERVERS = "MinniCode has no MCP servers yet: /mcp add <name> <command> adds one."


def _and(items) -> str:
    """'a', 'a and b', 'a, b and c'."""
    items = list(items)
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1]


def mcp_unknown_server(registry, sub: str, name: str) -> str:
    """/mcp <sub> with no server named, or one MinniCode does not have: what it has, or that it
    has none."""
    names = sorted(registry.names())
    has = f"MinniCode has: {', '.join(names)}." if names else MCP_NO_SERVERS
    if not name:
        return f"Name the server to {MCP_VERBS.get(sub, sub)}: /mcp {sub} <server>. {has}"
    if name == "github":
        return "GitHub is not set up yet: /mcp add github sets it up."
    if name == "minnimemory":
        return "MinniMemoryMCP is not set up yet: /mcp add minnimemory sets it up."
    if not names:
        return (
            f"MinniCode has no MCP server called {name}, and none at all yet: /mcp add <name> "
            "<command> adds one."
        )
    return f"MinniCode has no MCP server called {name}. {has}"


def _name_problem(name: str) -> str:
    """Why `name` cannot be a server's name, with a cleaned one to try; "" when it can."""
    from minni_code.mcp import external
    from minni_code.mcp.servers import valid_name

    if valid_name(name):
        return ""
    better = external.slug(name)
    if better and valid_name(better):
        return f"{MCP_NAME_RULE}: try {better}."
    return f"{MCP_NAME_RULE}."


def _mcp_add_name_only(state: SessionState, name: str) -> str:
    """/mcp add <name> with nothing to run: what MinniCode knows about that name. One of its
    servers, one in another AI tool (/mcp import copies it), or nothing, in which case the
    person says what to run: no command or URL is ever made up for a named service."""
    from minni_code.mcp import external
    from minni_code.mcp.servers import have_message

    registry = mcp_registry(state)
    if name in registry.names():
        spec = registry.server(name).spec
        if spec.builtin:
            return f"{name} is built into MinniCode, so it is already there. /mcp lists it."
        if spec.source == "project":
            then = f"/mcp start {name} starts it" if spec.trusted else "/trust lets it run"
            return (
                f"{name} is this project's MCP server, from its .minnicode.json. {then}; to add "
                "one of your own, choose another name."
            )
        return (
            f"{name} is already one of your MCP servers. Change its description with "
            f'/mcp add {name} --description "...", or remove it with /mcp remove {name}.'
        )
    if name == "github":
        return "github has its own setup: type /mcp add github with nothing after it."
    hits = [s for s in external.read(state.cfg.root) if name in (s.name, external.slug(s.name))]
    rows = external.group(hits)
    specs = [s.spec for s in registry.servers()]
    same = next((s for s in specs for row in rows if external.matches(s, row.first)), None)
    if same is not None:
        return have_message(same)
    theirs = [row for row in rows if row.scope != "project"]
    if len(theirs) == 1:
        return (
            f"{name} is set up in {_and(theirs[0].tools)}. /mcp import {name} copies it into "
            "MinniCode."
        )
    if theirs:
        tools = _and(t.label for t in external.TOOLS if any(t.label in r.tools for r in theirs))
        refs = " or ".join(r.first.ref for r in theirs)
        return (
            f"{name} is set up in {tools}, as different servers. /mcp import {refs} copies one "
            "into MinniCode."
        )
    run = f"/mcp add {name} <command> or /mcp add {name} --url <https url>"
    if rows:
        files = _and(sorted({s.where or s.tool_label for s in hits}))
        return (
            f"{name} is in this repo's {files}, which MinniCode never copies. Add it by saying "
            f"what to run: {run}."
        )
    return (
        f"MinniCode doesn't know a server called {name}: only github and minnimemory have a "
        "built-in setup.\n"
        f"Add it by saying what to run: {run}. {name[:1].upper() + name[1:]}'s MCP docs give "
        "the command or address."
    )


def _words(text: str) -> list:
    """Shell-like words; on Windows a backslash stays a backslash and quotes are dropped."""
    import shlex

    if os.name != "nt":
        return shlex.split(text)
    out = []
    for word in shlex.split(text, posix=False):
        if len(word) >= 2 and word[0] == word[-1] and word[0] in "\"'":
            word = word[1:-1]
        out.append(word)
    return out


def _mcp_add(state: SessionState, rest: str) -> None:
    """/mcp add github: GitHub's hosted MCP server, signed in with the GitHub CLI's login or a
    pasted token (mcp/github.py). /mcp add <name> <command> or --url <url>: any
    other server, written to the user's config.json. Typed by the user, so it is not asked
    again; starting it asks as for any server, or /mcp start <name> starts it now."""
    console = state.console
    try:
        words = _words(rest)
    except ValueError as e:
        ui.print_error(console, f"/mcp add could not read that: {str(e).lower()}.")
        return
    if not words:
        ui.print_error(console, MCP_ADD_NAME_IT)
        return
    if words == ["github"]:
        add_github(state)
        return
    if words == [minnimemory.NAME]:
        add_minnimemory(state)
        return
    name, words = words[0], words[1:]
    if name in HELP_WORDS:
        console.print(MCP_ADD_FORMS, markup=False, highlight=False)
        return
    if name.startswith("-"):
        ui.print_error(console, MCP_ADD_NAME_FIRST)
        return
    problem = _name_problem(name)
    if problem:
        ui.print_error(console, problem)
        return
    args: dict = {"env": []}
    # Flags come before the command; what follows the command is its own arguments.
    while words and words[0].startswith("-"):
        flag = words.pop(0)
        if flag in HELP_WORDS:
            console.print(MCP_ADD_FORMS, markup=False, highlight=False)
            return
        if flag == "--oauth":
            args["oauth"] = True
            continue
        if flag not in MCP_ADD_NEEDS_VALUE:
            ui.print_error(console, MCP_ADD_UNKNOWN_FLAG.format(flag=flag))
            return
        if not words or words[0].startswith("--"):
            ui.print_error(console, MCP_ADD_NEEDS_VALUE[flag])
            return
        value = words.pop(0)
        if flag == "--url":
            args["url"] = value
        elif flag == "--description":
            args["description"] = value
        else:
            args["env"].append(value)
    if words:
        args["command"], args["args"] = words[0], words[1:]
    if args.get("command") and args.get("url"):
        ui.print_error(console, MCP_ADD_BOTH)
        return
    if args.get("oauth") and not args.get("url"):
        ui.print_error(console, MCP_ADD_OAUTH_NO_URL)
        return
    if not args.get("command") and not args.get("url"):
        only_description = set(args) == {"env", "description"} and not args["env"]
        if only_description and name in mcp_registry(state).names():
            describe_server(state, name, args["description"])
        else:
            ui.print_error(console, _mcp_add_name_only(state, name))
        return
    # --description "" on a new server: the person chose none, so it is not asked.
    add_server(state, name, args, ask="description" not in args)


# The one question for a new server's description, asked by /mcp import
# and /mcp add. Desktop's Add a server form says it in short beside its Description box.
DESCRIBE_EXAMPLE = "e.g. Postgres: read-only queries on the dev database"


def ask_description(console: Console, name: str) -> str:
    """The user's one line for the model about server `name`, as clean_description saves it:
    "" when they give none."""
    from minni_code import safety
    from minni_code.mcp.servers import clean_description

    console.print(
        f"Describe the {clean(name)} MCP server in one line: it is all the model sees until "
        "it needs it, so say what it is for."
    )
    console.print(f"[dim]{DESCRIBE_EXAMPLE}[/dim]")
    console.print(
        "[dim]Recommended. Enter skips it; add one later with "
        f'/mcp add {clean(name)} --description "..."[/dim]'
    )
    return clean_description(safety.ask(console, "Description: ") or "")


def describe_server(state: SessionState, name: str, text: str) -> bool:
    """A new description for one of the user's own servers, from the person's typed
    /mcp add <name> --description or the Tools tab's Edit (mcp_describe); "" removes it. Never
    a model tool's: the line goes into the system prompt, so the model's mcp_add still refuses
    a name that is taken. A project's server and a built-in one are refused. True when saved."""
    from minni_code.mcp import servers as mcp_servers
    from minni_code.memory import load_system_prompt

    console = state.console
    registry = mcp_registry(state)
    if name not in registry.names():
        ui.print_error(console, mcp_unknown_server(registry, "", name))
        return False
    spec = registry.server(name).spec
    if spec.builtin:
        ui.print_error(
            console, f"{name} is built into MinniCode: its description is not yours to change."
        )
        return False
    if spec.source != "user":
        ui.print_error(
            console,
            f"{name} comes from this project's .minnicode.json, so its description is "
            "changed there.",
        )
        return False
    try:
        old, new = mcp_servers.set_user_description(name, text)
    except mcp_servers.McpConfigError as e:
        ui.print_error(console, str(e))
        return False
    registry.redescribe(name, new)
    state.messages[0] = {"role": "system", "content": load_system_prompt(state.cfg)}
    if old == new:
        console.print(f"[dim]{clean(name)}: the description is unchanged.[/dim]")
        return True
    console.print(f"[green]Changed {clean(name)}'s description.[/green]")
    console.print(f"  was  {old or '(none)'}", markup=False, highlight=False, style="dim")
    console.print(f"  now  {new or '(none)'}", markup=False, highlight=False)
    return True


def add_server(state: SessionState, name: str, args: dict, ask: bool = False) -> bool:
    """One new server in the user's config.json, from /mcp add's words or the Tools tab's
    form (mcp_add): the checks mcp_add's entry meets (tools.new_entry: no secret in an
    argument or the URL, env by name only), then parse_spec's. With `ask` (typed /mcp add) and
    someone to answer, it asks for the description once the entry passes; the form brings its
    own. True when it was added."""
    from minni_code.cli.input import active_reader
    from minni_code.mcp import servers as mcp_servers
    from minni_code.mcp import session
    from minni_code.mcp.client import McpError
    from minni_code.mcp.tools import entry_lines, new_entry
    from minni_code.memory import load_system_prompt

    console = state.console
    try:
        entry = new_entry(args)
        if minnimemory.is_it(entry.get("command", ""), entry.get("args")):
            console.print(minnimemory.NOTE, markup=False, highlight=False)
        if ask and not entry.get("description") and active_reader() is not None:
            mcp_servers.parse_spec(name, entry, "user")
            mcp_servers.check_free(name, entry, root=state.cfg.root)
            description = ask_description(console, name)
            if description:
                entry["description"] = description
        spec = mcp_servers.add_user_entry(name, entry, root=state.cfg.root)
    except (McpError, mcp_servers.McpConfigError) as e:
        ui.print_error(console, str(e))
        return False
    session.registry(state.cfg.root).add(spec)
    state.messages[0] = {"role": "system", "content": load_system_prompt(state.cfg)}
    console.print(f"[green]Added {clean(name)}.[/green]")
    console.print(entry_lines(name, entry), markup=False, highlight=False, style="dim")
    console.print(
        f"[dim]/mcp start {clean(name)} starts it now; otherwise MinniCode asks before it "
        "starts it.[/dim]"
    )
    return True


def add_github(state: SessionState) -> None:
    """Write the github entry (once), say where its token comes from, and connect it in the
    background. MinniCode's own entry is refused when another name already holds GitHub's
    server (servers.already_have)."""
    from minni_code.core import config as config_module
    from minni_code.mcp import github, session
    from minni_code.mcp import servers as mcp_servers
    from minni_code.memory import load_system_prompt

    console = state.console
    path = config_module.USER_CONFIG_PATH
    # Read and merged under config.json's lock, so a server another MinniCode adds between the
    # read and the write is not dropped.
    with filelock.locked(path):
        data = config_module.read_user_config_for_update(path)
        servers = data.get("mcp_servers") if isinstance(data.get("mcp_servers"), dict) else {}
        there = "github" in servers
        same = "" if there else mcp_servers.already_have(github.ENTRY, servers, state.cfg.root)
        if not there and not same:
            config_module._merge_user_config(
                path, {"mcp_servers": {**servers, "github": github.ENTRY}}
            )
    if same:
        ui.print_error(console, same)
        return
    if there:
        console.print(f"[dim]github is already set up in {clean(str(path))}.[/dim]")
    else:
        session.reset()
        state.mcp = None
        state.messages[0] = {"role": "system", "content": load_system_prompt(state.cfg)}
    where = github.source()
    if where == "gh":
        # One short line: the config path and the server address are noise.
        console.print(
            "[green]GitHub connected[/green] [dim]with your GitHub CLI login. Each GitHub "
            "call asks first.[/dim]"
        )
    elif where == "saved":
        console.print(
            "[green]GitHub connected[/green] [dim]with your saved token. Each GitHub call "
            "asks first.[/dim]"
        )
    else:
        console.print(
            "No GitHub sign-in found. Either run [bold]gh auth login[/bold] in a terminal, or "
            "make a token at https://github.com/settings/personal-access-tokens and paste it "
            "with [bold]/mcp login github[/bold]."
        )
        return
    start_github(state)


def add_minnimemory(state: SessionState) -> None:
    """/mcp add minnimemory: say what the package is and whose licence it is under, then ask.
    Nothing is downloaded here: npx fetches it at the first start. With no Node.js it says what
    to install and writes nothing."""
    from minni_code import safety
    from minni_code.mcp import servers as mcp_servers
    from minni_code.mcp import session
    from minni_code.mcp.tools import entry_lines
    from minni_code.memory import load_system_prompt

    console = state.console
    name, entry = minnimemory.NAME, dict(minnimemory.ENTRY)
    if name in mcp_registry(state).names():
        console.print(f"[dim]{name} is already set up. /mcp start {name} starts it.[/dim]")
        return
    problem = minnimemory.node_problem()
    if problem:
        console.print(problem, markup=False, highlight=False)
        return
    try:
        mcp_servers.check_free(name, entry, root=state.cfg.root)
    except mcp_servers.McpConfigError as e:
        ui.print_error(console, str(e))
        return
    console.print(minnimemory.NOTE, markup=False, highlight=False)
    console.print(entry_lines(name, entry), markup=False, highlight=False, style="dim")
    answer = safety.ask(console, "Add it? The first start downloads it from npm. [y/N] ")
    if (answer or "").strip().lower() not in ("y", "yes"):
        console.print("[dim]Nothing changed.[/dim]")
        return
    try:
        spec = mcp_servers.add_user_entry(name, entry, root=state.cfg.root)
    except mcp_servers.McpConfigError as e:
        ui.print_error(console, str(e))
        return
    session.registry(state.cfg.root).add(spec)
    state.messages[0] = {"role": "system", "content": load_system_prompt(state.cfg)}
    console.print("[green]Added MinniMemoryMCP.[/green]")
    console.print(
        f"[dim]/mcp start {name} starts it now, /mcp remove {name} removes it. Otherwise "
        "MinniCode asks before it starts it.[/dim]"
    )
    clash = minnimemory.clash(state.cfg)
    if clash:
        console.print(clash, markup=False, highlight=False)


# A message that is about GitHub work: the second moment 'Connect GitHub?' is asked.
GITHUB_TASK = re.compile(
    r"\b(?:github|pull[ -]requests?|prs?|issues?|code reviews?|actions? runs?|workflows?)\b",
    re.IGNORECASE,
)


def github_connected(state: SessionState) -> bool:
    try:
        return "github" in mcp_registry(state).names()
    except Exception:  # a broken config is /mcp's to report, not this question's
        return True


_GITHUB_WHY = (
    "MinniCode can then work on your repositories, issues, pull requests and Actions "
    "with your gh login."
)


def _github_answer(console, reader=None) -> str:
    """'y', 'n' or 'never'. The arrow-key menu in a real terminal (or the app's choice card,
    when `reader` is the app's), like every other choice; the typed [Y/n/never] prompt
    elsewhere. Asked once, not printed twice."""
    from minni_code import safety
    from minni_code.cli.input import active_reader

    reader = reader or active_reader()
    if reader is not None and getattr(reader, "can_choose", lambda: False)():
        header = safety._ansi(console, f"[bold]Connect GitHub?[/bold] [dim]{_GITHUB_WHY}[/dim]")
        try:
            pick = reader.choose(
                [("y", "Yes, connect GitHub"), ("n", "Not now"), ("never", "Never ask again")],
                "y",
                {"y": "y", "n": "n"},
                header=header,
            )
        except (EOFError, KeyboardInterrupt):
            pick = None
        return pick or "n"
    console.print(f"[dim]{_GITHUB_WHY}[/dim]")
    try:
        return (safety.ask(console, "Connect GitHub? [Y/n/never] ") or "").strip().lower()
    except (EOFError, KeyboardInterrupt):
        return "n"


# "Not now" quiets the start-of-session question for this long, so it does not come back at
# every launch. The first message about GitHub work still
# asks: the user is then doing the thing GitHub is for.
GITHUB_NOT_NOW_DAYS = 7


def _now():
    import datetime

    return datetime.datetime.now(datetime.timezone.utc)


def _github_not_now_quiet(data: dict) -> bool:
    import datetime

    stamp = data.get("github_not_now")
    if not isinstance(stamp, str):
        return False
    try:
        then = datetime.datetime.fromisoformat(stamp)
    except ValueError:
        return False
    if then.tzinfo is None:
        then = then.replace(tzinfo=datetime.timezone.utc)
    age = _now() - then
    # A date in the future (a clock moved back) does not quiet it forever.
    return datetime.timedelta(0) <= age < datetime.timedelta(days=GITHUB_NOT_NOW_DAYS)


def github_offer_due(state: SessionState, when: str) -> bool:
    """True when offer_github would ask now: not asked at this moment yet, GitHub not
    connected, not answered 'never', and at the start of a session not answered 'Not now' in
    the last GITHUB_NOT_NOW_DAYS days."""
    from minni_code.core import config as config_module

    if when in state.github_asked or github_connected(state):
        return False
    data = config_module._read_json(config_module.USER_CONFIG_PATH)
    if data.get("github_prompt") == "never":
        return False
    return not (when == "start" and _github_not_now_quiet(data))


def offer_github(state: SessionState, when: str, reader=None) -> None:
    """'Connect GitHub?'. Asked at the start of each session until GitHub
    is connected, and once more in a session on the first message about GitHub work; 'never'
    stops it for good (github_prompt in the user's config). Enter means yes."""
    from minni_code.core import config as config_module

    if not github_offer_due(state, when):
        return
    state.github_asked.add(when)
    if when == "task":
        state.github_asked.add("start")
    console = state.console
    answer = _github_answer(console, reader)
    if answer in ("", "y", "yes"):
        add_github(state)
    elif answer == "never":
        config_module._merge_user_config(config_module.USER_CONFIG_PATH, {"github_prompt": "never"})
        console.print("[dim]Not asked again. /mcp add github connects it any time.[/dim]")
    else:
        config_module._merge_user_config(
            config_module.USER_CONFIG_PATH, {"github_not_now": _now().isoformat(timespec="seconds")}
        )
        console.print(
            f"[dim]Not now; asked again in {GITHUB_NOT_NOW_DAYS} days. "
            "/mcp add github connects it any time.[/dim]"
        )


AUTO_ASK = "Turn on auto mode for this folder?"
AUTO_WHY = (
    "Edits, commands and pushes run unasked; pull requests, merges and a few risky steps still "
    "ask. Saved for this folder; /auto changes it any time."
)


def _styled_header(console, ask: str, why: str) -> str:
    from rich.markup import escape

    from minni_code import safety

    return safety._ansi(console, f"[bold]{escape(ask)}[/bold] [dim]{escape(why)}[/dim]")


def memory_capture_due() -> bool:
    """Memory capture's first-start question is still to be asked (memory/capture_setting.py):
    unset, a person to ask, not a fleet or run child, not a rig (MINNICODE_NO_NOTICES)."""
    from minni_code.core import notices
    from minni_code.memory import capture_setting
    from minni_code.safety import child_rules as fleet_rules

    if capture_setting.is_set() or fleet_rules.is_child() or os.environ.get("MINNI_RUN_PARENT"):
        return False
    return not os.environ.get(notices.NO_NOTICES_ENV)


def offer_memory_capture(console, reader) -> Optional[str]:
    """Memory capture's question, once, at first start, saying it is still in trial. The
    answer is the setting until changed; closing it saves
    "off", so nobody is opted in by Enter. The saved mode, or None when nothing was asked."""
    from minni_code.memory import capture_setting

    if not memory_capture_due():
        return None
    picked = reader.choose(
        capture_setting.ROWS,
        default="off",
        header=_styled_header(console, capture_setting.ASK, capture_setting.WHY) + "\n",
    )
    saved = capture_setting.set_mode(picked if picked in capture_setting.MODES else "off")
    if saved == "propose":
        console.print(
            "[dim]Memory capture: on, in trial. Proposals start with your next session; "
            "/memory proposed shows them. /settings changes it.[/dim]"
        )
    else:
        console.print("[dim]Memory capture: off. /settings turns it on.[/dim]")
    return saved


def offer_star(state: SessionState, reader, when: str) -> None:
    """'Star it on GitHub?' at the moments cli/star.py keeps."""
    from minni_code.cli import star

    star.offer(state, reader, when)


def auto_mode_unasked(state: SessionState) -> bool:
    """True while this folder has no saved auto mode choice and nothing else decided it
    (--auto, auto_approve_all): the start-of-session question is due."""
    from minni_code.core import config as config_module

    auto = state.auto
    if auto is None or getattr(auto, "auto_mode", False) or getattr(auto, "full_auto", False):
        return False
    data = config_module._read_json(config_module.USER_CONFIG_PATH)
    return not config_module.auto_mode_chosen(data.get("auto_mode"), state.cfg.root)


def offer_auto_mode(state: SessionState, reader) -> None:
    """The terminal's start-of-session question, Yes picked by default; the answer is saved like
    /auto on|off. Esc leaves it unanswered, so it is asked again next time."""
    if not auto_mode_unasked(state):
        return
    choice = reader.choose(
        [(True, "Yes, use auto mode here"), (False, "No, ask before edits and commands")],
        # Yes by default.
        default=True,
        # Styled like the GitHub question, not one long plain line.
        header=_styled_header(state.console, AUTO_ASK, AUTO_WHY) + "\n",
    )
    if choice is not None:
        _auto_mode(state, "on" if choice else "off")


def offer_copy_home(state: SessionState, reader) -> None:
    """A repo's own MINNI.md (or Desktop's notes) is copied into MinniCode's home, where it is
    loaded in every later session, only after a yes (a cloned repo's must not be copied unasked
    and outlive its own deletion). Esc leaves it for next time."""
    from minni_code.memory import load_system_prompt, project
    from minni_code.tools import fs

    cfg = state.cfg
    if not cfg.memory_root:
        return
    top = fs.project_top(cfg.root)
    source = project.copy_due(top, cfg.memory_root, cfg.memory_file)
    if not source:
        return
    choice = reader.choose(
        [(False, "No, leave it in the project unread"), (True, "Yes, use it from now on")],
        default=False,
        header=_styled_header(
            state.console,
            f"Use this project's {source} as its notes?",
            "It is copied into MinniCode's home and followed in every session here. Say yes only "
            "to notes you wrote or have read.",
        )
        + "\n",
    )
    if choice is None:
        return
    if not choice:
        project.decline_copy(top, cfg.memory_root)
        return
    note = project.copy_home(top, cfg.memory_root, cfg.memory_file)
    if note:
        state.console.print(f"[dim]{clean(note)}[/dim]")
    state.messages[0] = {"role": "system", "content": load_system_prompt(cfg)}


PLUGINS_USAGE = (
    "Usage: /plugins (the plugins found and added, each with what it would add and what is "
    "never used), /plugins on <name> (shows its card, then asks), /plugins off <name>, "
    "/plugins add <git address | folder | name@list> (a copy in MinniCode's home, off until "
    "your yes), /plugins update <name>, /plugins remove <name> (an added one), /plugins copy "
    "<name> (its agents into your library), /plugins browse [list], /plugins list add <git "
    "address>, /plugins list remove <name>."
)


def offer_plugins(state: SessionState) -> None:
    """The terminal's one line at a session's start when a plugin is new: never a question.
    The plugins it names are remembered as offered, so it is said once and
    again only when one changes. A broken file says nothing here; /plugins shows it."""
    from minni_code.custom import plugins

    try:
        found = plugins.found()
        line = plugins.offer_line(found)
        if line:
            state.console.print(f"[dim]{clean(line)}[/dim]")
            plugins.mark_seen([p for p in plugins.new(found) if p.source == "claude"])
    except (OSError, ValueError) as e:
        import sys

        print(f"plugins: {type(e).__name__}: {e}", file=sys.stderr)


PLUGIN_ASK = "Use the plugin {name} from now on?"
PLUGIN_WHY = "Its skills are someone else's instructions; it grants no tool."


def _plugin_yes(state: SessionState, name: str) -> bool:
    """The yes to the card just printed: a choice, No first, in the terminal's menu or the
    app's card; a typed y/N where there is no reader."""
    from minni_code import safety
    from minni_code.cli.input import active_reader

    reader = active_reader()
    if reader is None:
        answer = safety.ask(state.console, f"{PLUGIN_ASK.format(name=name)} {PLUGIN_WHY} [y/N] ")
        return (answer or "").strip().lower() in ("y", "yes")
    choice = reader.choose(
        [(False, "No, leave it off"), (True, "Yes, use its skills")],
        default=False,
        header=_styled_header(state.console, PLUGIN_ASK.format(name=name), PLUGIN_WHY) + "\n",
    )
    return choice is True


def _plugin_on(state: SessionState, plugin) -> None:
    """The card, then the yes; the yes is pinned to the digest of the card shown."""
    from minni_code.custom import plugins

    console = state.console
    console.print(plugin.card(), markup=False, overflow="fold")
    if plugin.problem:
        raise plugins.PluginRefused(f"{plugin.name} cannot be used: {plugin.problem}")
    if plugin.on:
        console.print(f"{plugin.name} is already on.", markup=False)
        return
    if not _plugin_yes(state, plugin.name):
        console.print("Left off.", style="dim", markup=False)
        return
    console.print(plugins.turn_on(plugin.id, shown=plugin.digest), markup=False)


def _plugins_browse(state: SessionState, name: str) -> None:
    """/plugins browse [list]: the lists on this computer, read with no network."""
    from minni_code.custom.plugins import added

    console = state.console
    lists, notes = added.markets()
    for note in notes:
        console.print(f"[yellow]![/yellow] {clean(note)}")
    if name:
        lists = [m for m in lists if m.name == name]
        if not lists:
            ui.print_error(console, f"No list named {name}: /plugins browse shows the lists.")
            return
    if not lists:
        console.print(
            "No plugin lists on this computer. /plugins list add <git address> adds one; the "
            "lists you added in Claude Code show here too.",
            markup=False,
        )
        return
    for market in lists:
        where = "Claude Code's" if market.where == "claude" else "added to MinniCode"
        console.print(f"[bold]{clean(market.name)}[/bold] [dim]({where}, {market.path})[/dim]")
        if market.problem:
            console.print(f"  ! {market.problem}", markup=False)
        for entry in market.entries:
            line = f"  {entry.name}"
            if entry.version:
                line += f" {entry.version}"
            if entry.description:
                line += f": {entry.description}"
            console.print(line, markup=False, overflow="fold")
            if entry.origin:
                pin = " at the commit the list pins" if entry.origin.get("commit") else ""
                console.print(
                    f"    /plugins add {entry.name}@{market.name}{pin}", style="dim", markup=False
                )
            else:
                console.print(f"    cannot be installed: {entry.why}", style="dim", markup=False)


def _plugins(state: SessionState, arg: str) -> None:
    """/plugins: the plugins found (custom/plugins), on and off. A plugin is used only after a
    yes to the card shown, pinned to its files' digest; nothing in its folder is changed."""
    from minni_code.custom import plugins

    console = state.console
    sub, _, rest = arg.partition(" ")
    rest = rest.strip()
    if sub in HELP_WORDS:
        console.print(PLUGINS_USAGE, markup=False)
        return
    if sub == "browse":
        _plugins_browse(state, rest)
        return
    words = rest.split(" ", 1)
    if sub == "list" and words[0] in ("add", "remove") and len(words) == 2 and words[1].strip():
        try:
            if words[0] == "add":
                console.print("Cloning the list with your git...", style="dim", markup=False)
                console.print(plugins.list_add(words[1].strip()), markup=False)
            else:
                console.print(plugins.list_remove(words[1].strip()), markup=False)
        except plugins.PluginRefused as e:
            ui.print_error(console, str(e))
        except OSError as e:
            ui.print_error(console, f"The list could not be saved: {e}")
        return
    if sub in ("on", "off", "add", "update", "remove", "copy"):
        if not rest:
            ui.print_error(console, PLUGINS_USAGE)
            return
        try:
            if sub == "add":
                if "://" in rest or rest.lower().startswith("git@"):
                    console.print("Cloning with your git...", style="dim", markup=False)
                plugin = plugins.add(rest)
                console.print(
                    f"Added {plugin.name} to MinniCode's home, off.", style="dim", markup=False
                )
                _plugin_on(state, plugin)
                return
            plugin = plugins.get(rest)
            if sub == "off":
                console.print(plugins.turn_off(plugin.id), markup=False)
            elif sub == "update":
                console.print(plugins.update(plugin.id), markup=False)
            elif sub == "remove":
                console.print(plugins.remove(plugin.id), markup=False)
            elif sub == "copy":
                from minni_code.custom.plugins import copied

                for line in copied.copy(plugin.id):
                    console.print(f"  {line}", markup=False)
            else:
                _plugin_on(state, plugin)
        except plugins.PluginRefused as e:
            ui.print_error(console, str(e))
        except OSError as e:
            ui.print_error(console, f"The plugins could not be saved: {e}")
        return
    if sub:
        ui.print_error(console, PLUGINS_USAGE)
        return
    found, notes = plugins.scan()
    for note in notes:
        console.print(f"[yellow]![/yellow] {clean(note)}")
    if not found:
        console.print(
            "No plugins found. MinniCode uses the plugins you installed in Claude Code, and the "
            "ones you add (/plugins add), after your yes to each.",
            markup=False,
        )
        return
    console.print("[bold]Plugins[/bold] [dim](used only after your yes to each)[/dim]")
    for plugin in found:
        console.print(plugin.card(), markup=False, overflow="fold")
    plugins.mark_seen(plugins.new(found))


INSTRUCTIONS_USAGE = (
    "Usage: /instructions (what is in force), /instructions check (what held this session), "
    "/instructions add [--here] [--when w1,w2] "
    "[--never-run PATTERN] [--never-edit GLOB] [--require PATTERN] [--require-tests] <rule>, "
    "/instructions remove <name>, /instructions undo (the last change; undo force when its file "
    "changed since). --here keeps it for this project only; --when loads it only "
    "when a message has one of those words; the --never and --require flags make MinniCode "
    "enforce it (quote a pattern with spaces)."
)
_CHECK_FLAGS = {
    "--never-run": "forbid_command",
    "--never-edit": "forbid_edit",
    "--require": "require_command",
}


def _parse_add(rest: str):
    """(scope, words, checks, text) from /instructions add's arguments, or None."""
    import shlex

    try:
        parts = shlex.split(rest, posix=True)
    except ValueError:
        return None
    scope, words, checks = "user", (), []
    while parts and parts[0].startswith("--"):
        flag = parts.pop(0)
        if flag == "--here":
            scope = "project"
        elif flag == "--require-tests":
            checks.append(("require_tests", "run_tests"))
        elif flag in ("--when", *_CHECK_FLAGS) and parts:
            value = parts.pop(0)
            if flag == "--when":
                words = tuple(w.strip() for w in value.split(",") if w.strip())
            else:
                checks.append((_CHECK_FLAGS[flag], value))
        else:
            return None
    text = " ".join(parts).strip()
    return (scope, words, tuple(checks), text) if text else None


def _instructions(state: SessionState, arg: str) -> None:
    """/instructions: the active view (custom/active.py), or add and remove a standing
    instruction (custom/instructions.py). Typed by the user, so nothing asks again."""
    from minni_code.custom import active
    from minni_code.custom import instructions as custom_instructions
    from minni_code.memory import load_system_prompt

    console = state.console
    verb, _, rest = arg.partition(" ")
    if not arg:
        for line in active.lines(state.cfg, state.loaded_nested_memory):
            console.print(line, markup=False)
        return
    if arg.strip() == "check":
        for line in active.check_lines(state.cfg):
            console.print(line, markup=False)
        return
    if arg.split() in (["undo"], ["undo", "force"]):
        from minni_code.custom import changes, levels

        console.print(changes.undo(force=rest.strip() == "force"), markup=False, highlight=False)
        levels.unpin()  # the undone file is read again for the next request
    elif verb == "remove" and rest.strip():
        gone = custom_instructions.remove(state.cfg, rest.strip())
        if gone is None:
            ui.print_error(console, f"No standing instruction named {rest.strip()}.")
            return
        console.print(f"Removed {rest.strip()}.", markup=False)
    elif verb == "add" and rest.strip():
        parsed = _parse_add(rest)
        if parsed is None:
            ui.print_error(console, INSTRUCTIONS_USAGE)
            return
        scope, words, checks, text = parsed
        clash = custom_instructions.conflicts(state.cfg, text)
        try:
            saved = custom_instructions.save(
                state.cfg, text, scope, "on-demand" if words else "always", words, checks=checks
            )
        except ValueError as e:
            ui.print_error(console, f"Not saved: {e}.")
            return
        where = "every project" if scope == "user" else "this project"
        console.print(f"Saved {saved.name} for {where}.", markup=False)
        for other in clash:
            console.print(
                f"It may contradict {other.name} ({other.level}): {other.text[:120]}"
                f"  (/instructions remove {other.name} drops that one)",
                markup=False,
            )
    else:
        ui.print_error(console, INSTRUCTIONS_USAGE)
        return
    state.messages[0] = {"role": "system", "content": load_system_prompt(state.cfg)}


def _agent(state: SessionState, arg: str) -> None:
    """/agent: list the roles and the one in force; /agent <name> works as it from now on,
    /agent off works without one (custom/roles.py)."""
    from minni_code.custom import roles
    from minni_code.memory import load_system_prompt

    console = state.console
    name = arg.strip().lower()
    if not name:
        now = roles.current(state.cfg)
        console.print(f"Role: {now.name} ({now.title})" if now else "Role: none", markup=False)
        for item_name, title, about, builtin, problem in roles.listing():
            if problem:
                console.print(f"  {item_name}: skipped, {problem}", markup=False)
            else:
                whose = "MinniCode's" if builtin else "yours"
                console.print(f"  {item_name} ({whose}) {title}: {about}", markup=False)
        console.print(
            "/agent <name> works as one from now on; /agent off works without; "
            "minnicode --agent <name> starts as one; Desktop's Agents tab writes your own.",
            markup=False,
        )
        return
    if name in roles.OFF:
        state.cfg.agent = ""
        console.print("Working without a role.", markup=False)
    else:
        found = roles.find(name)
        if found is None:
            ui.print_error(console, f"No usable agent named {name} (/agent lists them).")
            return
        state.cfg.agent = found.name
        console.print(f"Working as {found.title} from now on.", markup=False)
    roles.reset()
    from minni_code.custom import levels as custom_levels

    custom_levels.unpin()
    state.messages[0] = {"role": "system", "content": load_system_prompt(state.cfg)}


def offer_instruction(state: SessionState, text: str, reader=None) -> None:
    """Before a message: the same correction twice this session offers once to keep it as a
    standing instruction (custom/learning.py). Only with someone to ask; a yes asks where."""
    from minni_code.custom import instructions as custom_instructions
    from minni_code.custom import learning
    from minni_code.memory import load_system_prompt

    rule = learning.repeated(text)
    if rule is None or reader is None:
        return
    choice = reader.choose(
        [
            (None, "No, just this time"),
            ("user", "Yes, in every project"),
            ("project", "Yes, in this project"),
        ],
        default=None,
        header=_styled_header(
            state.console,
            "You have said this before. Keep it as a standing instruction?",
            f'"{rule}"  (/instructions lists and removes them)',
        )
        + "\n",
    )
    if choice not in ("user", "project"):
        return
    if choice == "project" and not custom_instructions.project_folder(state.cfg):
        choice = "user"
    try:
        saved = custom_instructions.save(state.cfg, rule, choice)
    except ValueError as e:
        ui.print_error(state.console, f"Not saved: {e}.")
        return
    state.console.print(f"Saved {saved.name}.", markup=False)
    state.messages[0] = {"role": "system", "content": load_system_prompt(state.cfg)}


def settle_notes(state: SessionState, reader=None) -> None:
    """Before a message: the gate on the repo's own notes and skills (notes_trust.py, every
    mode), and the question asked where there is someone to ask."""
    from minni_code.memory import load_system_prompt, notes_trust

    reload = notes_trust.sync(state.cfg)
    if reload:
        state.notes_asked = None
    due = notes_trust.unanswered(state.cfg) if state.notes_asked is None else {}
    if reader is not None:
        state.notes_asked = due
    if reader is not None and due:
        choice = reader.choose(
            [(False, "No, work without them"), (True, "Yes, follow them")],
            default=False,
            header=_styled_header(
                state.console,
                f"Follow this repo's notes and skills ({notes_trust.names(due)})?",
                "They are instructions MinniCode follows; in auto mode the commands they lead "
                "to run unasked. Say yes only to text you wrote or have read. Asked again when "
                "it changes.",
            )
            + "\n",
        )
        if choice is not None:
            notes_trust.answer(state.cfg, due, choice)
            reload = True
    if reload:
        state.messages[0] = {"role": "system", "content": load_system_prompt(state.cfg)}


def start_github(state: SessionState) -> None:
    """Connect the github server in the background, so its tools are ready for the first
    turn. Only the entry /mcp add github writes, in the user's own config: starting any other
    MCP server still asks (safety.NEVER_AUTO_TOOLS). A failure shows in /mcp and /status."""
    import threading

    from minni_code.mcp import session as mcp_session
    from minni_code.mcp.client import McpError

    if mcp_session.is_spawn_child():
        return  # a fleet agent starts only the servers its grant names, when it uses one
    try:
        registry = mcp_registry(state)
        server = registry.server("github")
    except Exception:
        return
    if server.spec.auth != "github" or server.spec.source != "user":
        return
    registry.allowed.add("github")

    def run():
        try:
            registry.start("github")
        except (McpError, OSError):
            pass  # state and error are on the server: /mcp shows them

    threading.Thread(target=run, name="mcp-github-start", daemon=True).start()


def _mcp_remove(state: SessionState, name: str) -> None:
    """/mcp remove <server>: stop it, delete its entry from the user's config.json, its saved
    sign-in (OAuth tokens or the GitHub token) and its saved tool list. A project's .minnicode.json
    is the project's: its servers are removed there, never by MinniCode. Asks y first."""
    from minni_code import safety
    from minni_code.core import config as config_module
    from minni_code.mcp import github, oauth, session
    from minni_code.mcp import servers as mcp_servers
    from minni_code.mcp.client import McpError
    from minni_code.memory import load_system_prompt

    console = state.console
    try:
        server = mcp_registry(state).server(name)
    except McpError as e:
        ui.print_error(console, str(e))
        return
    spec = server.spec
    if spec.source != "user":
        ui.print_error(
            console,
            f"{name} comes from this project's {config_module.PROJECT_CONFIG_NAME}; remove it "
            "there (MinniCode does not edit a project's servers).",
        )
        return
    path = config_module.USER_CONFIG_PATH
    signed = " and its saved sign-in" if spec.auth in ("oauth", "github") else ""
    answer = safety.ask(console, f"Remove {name}{signed} from {path}? [y/N] ")
    if (answer or "").strip().lower() not in ("y", "yes"):
        console.print("[dim]Nothing changed.[/dim]")
        return
    server.stop()
    with filelock.locked(path):
        data = config_module.read_user_config_for_update(path)
        entries = (
            dict(data.get("mcp_servers") or {}) if isinstance(data.get("mcp_servers"), dict) else {}
        )
        entries.pop(name, None)
        config_module._merge_user_config(path, {"mcp_servers": entries})
    if spec.auth == "oauth":
        oauth.logout(spec)
    elif spec.auth == "github":
        github.forget_token()
    try:
        mcp_servers.cache_path(name).unlink()
    except OSError:
        pass  # never listed, or already gone
    session.reset()
    state.mcp = None
    state.messages[0] = {"role": "system", "content": load_system_prompt(state.cfg)}
    console.print(f"[green]Removed {clean(name)}.[/green]")
    if spec.auth == "github":
        console.print(
            "[dim]MinniCode asks to connect GitHub again at the next start; answer never to "
            "stop that. Your GitHub CLI login is not changed.[/dim]"
        )
    elif minnimemory.is_it(spec.command, spec.args):
        console.print(minnimemory.REMOVED, markup=False, highlight=False, style="dim")


def _mcp_github_sign_in(state: SessionState, server, sub: str) -> None:
    """/mcp login|logout github: save or delete a pasted personal access token. A gh login
    needs nothing here; it is read each time the server starts."""
    from minni_code.cli.input import active_reader
    from minni_code.mcp import github, tokens

    console = state.console
    server.stop()
    if sub == "logout":
        github.forget_token()
        note = " Your GitHub CLI login is still used while it lasts." if github.gh_token() else ""
        console.print(f"[dim]The saved GitHub token is deleted.{note}[/dim]")
        return
    console.print(github.token_page(), markup=False, highlight=False)
    console.print("Paste the token. It is not shown as you type.")
    reader = active_reader()
    try:
        if reader is not None and hasattr(reader, "ask_secret"):
            token = reader.ask_secret("token: ")
        else:
            token = console.input("token: ", password=True)
    except (EOFError, KeyboardInterrupt):
        console.print("[dim]Nothing saved.[/dim]")
        return
    try:
        github.save_token(token or "")
    except ValueError as e:
        ui.print_error(console, str(e))
        return
    store = tokens.store()
    console.print(f"[green]Saved.[/green] [dim]Token: {clean(store.where)}[/dim]")
    if github.gh_token():
        console.print("[dim]Your GitHub CLI login is used first while it works.[/dim]")


def _mcp_import(state: SessionState, name: str) -> None:
    """/mcp import <name>: one server from another tool into MinniCode's config.json, every env
    and header value a ${NAME} reference, after a one-line description and a y. <tool>:<name>
    picks one tool's entry when the name means different servers in different tools."""
    from minni_code import safety
    from minni_code.core import config as config_module
    from minni_code.mcp import external

    console = state.console
    root = state.cfg.root
    try:
        found = external.find(root, name) if name else None
        if found is None:
            names = sorted({o.name for o in external.read(root)})
            if not name:
                first = "Name the server to import: /mcp import <name>."
            else:
                first = f"None of your other AI tools has a server called {name}."
            has = (
                f"They have: {', '.join(names)}."
                if names
                else "MinniCode found no MCP servers in them."
            )
            ui.print_error(console, f"{first} {has}")
            return
        new_name, entry, variables = external.import_entry(found)
    except external.ImportRefused as e:
        ui.print_error(console, str(e))
        return
    path = config_module.USER_CONFIG_PATH
    why = _import_refusal(state, found, new_name)
    if why:
        ui.print_error(console, why)
        return
    description = ask_description(console, new_name)
    if description:
        entry["description"] = description
    if minnimemory.is_it(entry.get("command", ""), entry.get("args")):
        console.print(minnimemory.NOTE, markup=False, highlight=False)
    console.print(json.dumps({new_name: entry}, indent=2), markup=False, highlight=False)
    answer = (safety.ask(console, f"Add {new_name} to {path}? [y/N] ") or "").strip().lower()
    if answer not in ("y", "yes"):
        console.print("[dim]Nothing changed.[/dim]")
        return
    _write_imported(state, found, new_name, entry, variables)


def _import_refusal(state: SessionState, found, new_name: str) -> str:
    """Why `found` is not imported: MinniCode has that server already, under any name, or a
    different server holds its name. "" when it may be. add_user_entry
    checks again under config.json's lock."""
    from minni_code.mcp import external
    from minni_code.mcp import servers as mcp_servers

    specs = [s.spec for s in mcp_registry(state).servers()]
    same = next((s for s in specs if external.matches(s, found)), None)
    if same is not None:
        return mcp_servers.have_message(same)
    if new_name in {s.name for s in specs}:
        return external.name_taken(found, specs)
    return ""


def _write_imported(state: SessionState, found, new_name: str, entry: dict, variables) -> bool:
    """One imported entry into the user's config.json (servers.add_user_entry: checked, never
    over a name), then the session sees it. Nothing is started. True when written."""
    from minni_code.core import config as config_module
    from minni_code.mcp import servers as mcp_servers
    from minni_code.mcp import session
    from minni_code.memory import load_system_prompt

    console = state.console
    path = config_module.USER_CONFIG_PATH
    try:
        mcp_servers.add_user_entry(new_name, entry, path, state.cfg.root)
    except mcp_servers.McpConfigError as e:
        ui.print_error(console, str(e))
        return False
    session.reset()
    state.mcp = None
    state.messages[0] = {"role": "system", "content": load_system_prompt(state.cfg)}
    console.print(f"[green]Added {clean(new_name)}.[/green]")
    from minni_code.mcp import external

    same = [row for row in external.group(external.read(state.cfg.root)) if found in row.servers]
    external.mark_seen([found, *(s for row in same for s in row.servers)])
    unset = [v for v in variables if v not in os.environ]
    if unset:
        console.print(
            f"Set {', '.join(unset)} in your environment before it starts: "
            f"{found.tool_label}'s values were not copied."
        )
    return True


IMPORT_STALE = (
    "{name} changed in {tool} since you looked, so nothing was imported: look again "
    "(Refresh) and check the card."
)


def import_from_card(
    state: SessionState, tool: str, name: str, description: str, digest: str
) -> bool:
    """The Tools tab's Import on a card (mcp_import): the card showed the exact entry, so it is
    the person's yes and nothing is asked in the chat. The entry is worked out again from the
    tool's file now; a digest other than the card's means it changed, and nothing is written.
    import_entry's refusals and a taken name refuse it as /mcp import does. Nothing starts."""
    from minni_code.mcp import external
    from minni_code.mcp import servers as mcp_servers

    console = state.console
    label = external.LABELS.get(tool, tool)
    try:
        found = external.pick(external.read(state.cfg.root), f"{tool}:{name}")
        if found is None:
            ui.print_error(
                console, f"{name} is no longer in {label}, so nothing was imported: look again."
            )
            return False
        new_name, entry, variables = external.import_entry(found)
    except external.ImportRefused as e:
        ui.print_error(console, str(e))
        return False
    if external.entry_digest(found, new_name, entry) != digest:
        ui.print_error(console, IMPORT_STALE.format(name=name, tool=label))
        return False
    why = _import_refusal(state, found, new_name)
    if why:
        ui.print_error(console, why)
        return False
    line = mcp_servers.clean_description(description or "")
    if line:
        entry["description"] = line
    return _write_imported(state, found, new_name, entry, variables)
