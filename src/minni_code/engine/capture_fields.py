"""What a session records for a later capture.

Four fields, written by MinniCode as the session runs and never by the model, saved in the
session file under one key and restored on resume. Compaction never touches them, which is why
they exist: compaction replaces old messages with a summary, so the tool calls, a fetched page
and message positions are gone from the messages afterwards.

- read_outside: true once the session took in text from outside the person and the project, and
  it stays true. Wider than the rule a save follows (safety.reads_outside). It also counts a
  clone, GitHub and the web reached through a shell command (gh issue, gh pr, gh api, curl,
  wget), a look at a picture or a screen, a picture or video attached to a message, and another
  agent's words (a handoff, a step's output, the Safe Room). A session resumed from a file saved
  before these fields existed counts as well: what it read before cannot be known. A file
  read from outside the project does not count (one system file would bar the whole session
  for good).
- tool_log: one line per tool call: its name, the shell command or the file path, and how it
  ended. How a command ended is handed over by the code that ran it (tools/ran.py), never
  searched for in its output: `exit N`, `not found`, `timed out`, `stopped`, `declined`, and
  `ok` or `failed` for everything else. Only `exit 0` is a pass. A command run in another
  folder (`cwd`) is marked `elsewhere`. The log carries LOG_VERSION; a log saved before it (no
  version) holds outcomes read from text, which memory upkeep and capture must not trust. Never a
  file's text, never a command's
  output: a shell command is kept whole only when it is one plain command; one with a
  redirect, a pipe, a here-document, several commands or inline code keeps its program's name
  alone. Scrubbed of credential shapes; the newest LOG_MAX kept. A command the person ran
  themselves (!cmd, /run) is logged the same way.
- turns_total: the person's turns that stayed in the conversation: those still in the messages
  plus those compaction summarised. It is a position for capture to mark where it stopped, not
  proof that a message is the person's: MinniCode's own user-role messages are left out as far
  as nudges.is_own_message can tell them apart. A rolled-back turn stops counting, unless a
  mid-task summary already carries its request.
- turns_gone: how many of those turns compaction (or /clear) took out of the messages. Counted
  from the messages just before and just after each replacement, so it does not depend on when
  the session was last saved, or on saving at all.

Nothing here is sent to the model, Desktop, a phone or a report: only sessions.save writes it,
and a folder move hands it to the session's next start (session_life.run_session).
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field

from minni_code import safety
from minni_code.core import crashreport, tool_records
from minni_code.tools import ran

KEY = "capture"  # in the saved session file
STATS_KEY = "_capture_fields"  # in SessionState.stats, the per-session dict the turn loop threads
LOG_MAX = 1000
LOG_VERSION = 2  # 2: outcomes handed over by the code that ran the process
WHAT_MAX = 300
NAME_MAX = 60
CUT = " [...]"
PERSON_RAN = "!"  # the log's tool name for a command the person ran themselves

# Beyond safety.OUTSIDE_TOOLS: another agent's words, and pictures and screens.
OUTSIDE_TOO = frozenset(
    {"look", "step_output", "room_ask", "room_reply", "safe_room_status", "safe_room_export"}
)
# A shell command that brings a stranger's text in: a clone, GitHub's issues, pull requests,
# comments and API, and a fetch from the web.
_OUTSIDE_COMMAND = re.compile(
    r"\b(?:git\s+clone|git\s+submodule\s+(?:add|update)"
    r"|gh\s+(?:repo\s+(?:clone|view)|issue|pr|api|release|gist|search|run\s+view)"
    r"|curl|wget|Invoke-WebRequest|Invoke-RestMethod|iwr|irm)\b",
    re.IGNORECASE,
)
_EXIT_TOOLS = tuple(tool_records.RUNS_COMMANDS)
# A shell's own commands, which no program lookup finds: an exit that is not 0 from one of them
# is never "not found".
_BUILTINS = frozenset(
    "cd chdir echo set setlocal endlocal dir type copy del erase md mkdir rd rmdir ren rename move"
    " cls exit pushd popd call start title ver vol path prompt if for goto pause assoc ftype mklink"
    " export source . alias unalias read eval exec test [ true false pwd shift trap umask wait"
    " unset local return break continue declare typeset let printf command builtin hash type"
    " ulimit times kill jobs fg bg disown".split()
)
# engine/compaction.py's summary messages: "[N earlier messages summarized ...". A mid-task one
# carries the person's current request word for word, so it stands for that live turn.
_SUMMARY = re.compile(r"^\[\d+ earlier messages summarized")
_CARRIES_REQUEST = "The user's current request, verbatim"
# What makes a shell command more than one plain command: a line break, a redirect, a pipe, a
# here-document, a second command, a substitution. Its text after the program's name can be a
# file's contents (cat > f <<EOF ..., echo ... > f), so only the name is kept.
_NOT_PLAIN = re.compile(r"[\r\n<>|;&`]|\$\(")
# Inline code handed to an interpreter: python -c "...", node -e "...", powershell -Command ...
# Only for an interpreter: `pytest -c ci.ini` and `pip install -e .` are plain commands.
_INLINE_CODE = re.compile(r"\s(?:-c|-e|--eval|--command|-Command|-EncodedCommand|/c)(?:\s|$)")
_INTERPRETER = re.compile(
    r"(?:python[\d.]*|py|node|deno|bun|ruby|perl|php|bash|sh|zsh|fish|pwsh|powershell|cmd)"
)
_TOOL_NAME = re.compile(r"[A-Za-z0-9_.\-]+")
# Secrets beyond crashreport.redact and compile._CREDENTIAL's shapes, as a command line holds
# them: NAME=value for a secret-sounding name, --password value, user:password in a URL or
# after curl's -u.
_SECRET_ASSIGN = re.compile(
    r"(?i)\b([A-Z0-9_]*(?:TOKEN|SECRET|PASSWORD|PASSWD|PWD|KEY|CREDENTIALS?|AUTH)[A-Z0-9_]*"
    r"\s*[=:]\s*)\S+"
)
_SECRET_FLAG = re.compile(
    r"(?i)(--?(?:password|passwd|token|secret|api-?key|key|auth)(?:=|\s+))\S+"
)
_URL_USER = re.compile(r"(://)[^/\s:@]+:[^@\s/]+@")
_CURL_USER = re.compile(r"(?i)(\s-u\s+)\S+")


@dataclass
class CaptureFields:
    read_outside: bool = False
    tool_log: list = field(default_factory=list)
    turns_total: int = 0
    turns_gone: int = 0
    log_version: int = LOG_VERSION  # 0: saved before outcomes were handed over (see above)

    # --- as the session runs -----------------------------------------------------------------

    def tool_finished(
        self, name: str, args, failed: bool, result, stopped: bool = False, ended=None
    ) -> None:
        """`ended` is how its command ended, as the code that ran it recorded it (ran.last()),
        never read from `result`."""
        name = str(name or "")
        args = args if isinstance(args, dict) else {}
        command = str(args.get("command") or "") if name == "run_shell" else ""
        if (
            safety.reads_outside(name, args, failed)
            or name in OUTSIDE_TOO
            or _OUTSIDE_COMMAND.search(command)
        ):
            self.read_outside = True
        program = str(args.get("command") or "") if name in _EXIT_TOOLS else ""
        outcome = ran.STOPPED if stopped else _outcome(name, failed, ended, program)
        elsewhere = name == "run_shell" and bool(str(args.get("cwd") or "").strip())
        self._log(_tool_name(name), _what(name, args), outcome, elsewhere)

    def person_ran(self, command: str, output, ended=None) -> None:
        """A command the person ran themselves (!cmd, /run): its output joins the conversation
        as a message, never as a tool call. `ended` as tool_finished's; `output` is not read."""
        command = str(command or "")
        if _OUTSIDE_COMMAND.search(command):
            self.read_outside = True
        self._log(PERSON_RAN, _plain_command(command), _outcome("run_shell", False, ended, command))

    def replaced(self, before: list, after: list) -> None:
        """The messages are about to be replaced (a compaction, /compact, /clear): the turns in
        `before` that are not in `after` are gone. Called with both lists, before the swap."""
        self.turns_gone += max(0, live_turns(before) - live_turns(after))

    def settle(self, messages: list, outside_now: bool) -> None:
        """Before a save: read_outside takes in the session's own flag (a handoff, a resumed
        conversation) and any attached picture or video, and only ever turns true; the turns are
        counted again from the messages."""
        if outside_now or _has_picture(messages):
            self.read_outside = True
        self.turns_total = self.turns_gone + live_turns(messages)

    def _log(self, tool: str, what: str, outcome: str, elsewhere: bool = False) -> None:
        line = {"tool": tool, "what": what, "outcome": outcome}
        if elsewhere:
            line["elsewhere"] = True
        self.tool_log.append(line)
        del self.tool_log[:-LOG_MAX]

    # --- the session file --------------------------------------------------------------------

    def to_json(self) -> dict:
        return {
            "read_outside": self.read_outside,
            "tool_log": list(self.tool_log),
            "turns_total": self.turns_total,
            "turns_gone": self.turns_gone,
            "log_version": self.log_version,
        }

    @classmethod
    def from_json(cls, data) -> CaptureFields:
        """The saved fields. Anything that is not the saved shape gives a session that read
        outside text: what cannot be read cannot be trusted as clean."""
        if not isinstance(data, dict):
            return cls(read_outside=True)
        log = [line for line in data.get("tool_log") or [] if isinstance(line, dict)][-LOG_MAX:]
        return cls(
            read_outside=bool(data.get("read_outside")),
            tool_log=log,
            turns_total=_count(data.get("turns_total")),
            turns_gone=_count(data.get("turns_gone")),
            log_version=_count(data.get("log_version")),
        )


def of(stats) -> CaptureFields:
    """This session's fields, made on first use. A session with no stats dict (a test calling
    the loop's pieces alone) gets a throwaway one."""
    if not isinstance(stats, dict):
        return CaptureFields()
    found = stats.get(STATS_KEY)
    if not isinstance(found, CaptureFields):
        found = stats[STATS_KEY] = CaptureFields()
    return found


def snapshot(stats, messages: list, outside_now: bool) -> dict:
    """The fields as the session file holds them, settled against the messages as they stand."""
    fields = of(stats)
    fields.settle(messages, outside_now)
    return fields.to_json()


def restore(stats: dict, saved) -> None:
    """On resume: the fields as the session file holds them. A session saved before the fields
    existed has none, and resumes as one that read outside text (from_json): a page it fetched
    may have been summarised away before the upgrade, so it is never captured."""
    stats[STATS_KEY] = CaptureFields.from_json(saved.get(KEY) if isinstance(saved, dict) else None)


def live_turns(messages: list) -> int:
    """The person's turns still in the messages: user messages other than the ENVIRONMENT turn,
    MinniCode's own messages (nudges.is_own_message) and compaction's summaries (a mid-task
    summary carries the current request: it counts)."""
    from minni_code.engine import nudges  # late: compact_timing, which it uses, imports this module
    from minni_code.memory import loader

    count = 0
    for m in messages:
        if not isinstance(m, dict) or m.get("role") != "user" or loader.is_environment_turn(m):
            continue
        text = m.get("content") if isinstance(m.get("content"), str) else ""
        if nudges.is_own_message(text):
            continue
        if _SUMMARY.match(text):
            count += int(_CARRIES_REQUEST in text)
        else:
            count += 1
    return count


def _count(value) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else 0


def _tool_name(name: str) -> str:
    """A tool's name as the model gave it, which may be anything: cut, and never free text."""
    return name[:NAME_MAX] if _TOOL_NAME.fullmatch(name) else "?"


def _scrub(text: str) -> str:
    from minni_code.memory.compile import _CREDENTIAL  # the shapes a saved memory is refused for

    text = crashreport.redact(text)
    text = _CREDENTIAL.sub("[redacted]", text)
    text = _SECRET_ASSIGN.sub(r"\1[redacted]", text)
    text = _SECRET_FLAG.sub(r"\1[redacted]", text)
    text = _URL_USER.sub(r"\1[redacted]@", text)
    return _CURL_USER.sub(r"\1[redacted]", text)


def _plain_command(command: str) -> str:
    """A shell command as the log may hold it: whole when it is one plain command, else its
    program's name and a mark that the rest was left out. Scrubbed and cut either way."""
    command = command.strip()
    if not command:
        return ""
    program = command.split(None, 1)[0]
    base = re.split(r"[\\/]", program)[-1].lower().removesuffix(".exe")
    inline = bool(_INTERPRETER.fullmatch(base)) and bool(_INLINE_CODE.search(command))
    if _NOT_PLAIN.search(command) or inline:
        return (base[:NAME_MAX] if _TOOL_NAME.fullmatch(base) else "?") + CUT
    return _scrub(command)[:WHAT_MAX]


def _paths(args: dict) -> str:
    found = []
    for key in ("path", "new_path", "paths", "file_path", "files"):
        value = args.get(key)
        if isinstance(value, str):
            found.append(value)
        elif isinstance(value, list):
            found += value
    for edit in args.get("edits") or []:  # multi_edit
        if isinstance(edit, dict):
            found.append(edit.get("path"))
    return ", ".join(dict.fromkeys(str(p) for p in found if isinstance(p, str) and p))


def _what(name: str, args: dict) -> str:
    """The command or the paths; never a file's text or any other argument."""
    if name in _EXIT_TOOLS and args.get("command"):
        return _plain_command(str(args["command"]))
    return _scrub(" ".join(_paths(args).split()))[:WHAT_MAX]


def _outcome(name: str, failed: bool, ended, command: str = "") -> str:
    """How a call ended, from what the code that ran it recorded (tools/ran.py), never from
    its result's text. Only `exit 0` is a pass; `ok` is a call that ran no process."""
    if ended == ran.DECLINED:
        return ran.DECLINED
    if name in _EXIT_TOOLS and isinstance(ended, str) and ended:
        if ended != "exit 0" and ended.startswith("exit ") and _not_found(command):
            return "not found"
        return ended
    return "failed" if failed else "ok"


def _not_found(command: str) -> bool:
    """The command's program is not a shell builtin and MinniCode's own lookup does not find
    it (core/winpath.which, no current folder). Only a bare program name is judged; one with a
    folder in it is left as its exit code. The output is never read, so a repo cannot fake it."""
    from minni_code.core import winpath

    words = str(command or "").strip().split(None, 1)
    if not words:
        return False
    program = words[0].strip("\"'")
    if not program or os.path.dirname(program) or program.lower() in _BUILTINS:
        return False
    if _NOT_PLAIN.search(program) or "=" in program:
        return False
    try:
        return winpath.which(program) is None
    except (OSError, ValueError):
        return False


def _has_picture(messages: list) -> bool:
    """A picture or a video attached to a message. A stored message holds one as a marker in
    its text (engine/attachments.py; a video goes as still frames, so as picture markers);
    image parts are only built when a request is sent."""
    from minni_code.engine import attachments

    for message in messages:
        content = message.get("content") if isinstance(message, dict) else None
        if isinstance(content, str):
            if message.get("role") == "user" and attachments.has_images(content):
                return True
        elif isinstance(content, list) and any(
            isinstance(part, dict) and part.get("type") not in (None, "text") for part in content
        ):
            return True
    return False


# --- the commands a project's saved sessions ran (memory/contradict.py's input) -------------

_COMMAND_TOOLS = (*tool_records.RUNS_COMMANDS, PERSON_RAN)


def project_commands(root: str, sessions_dir=None) -> list:
    """The project's saved sessions with a log of this version, oldest first: [(started,
    [(command, outcome)])], each command whole and run in the project's own folder. Only
    sessions whose folder is the project's own top count: from a subfolder a right command can
    fail on a path. A log older than LOG_VERSION is never read: its outcomes came from text a
    repo could write. A session's time is the one in its id, when it started. Memory upkeep gets
    this passed in (memory/upkeep.at_session_start), so memory never imports the engine."""
    import json
    import time
    from pathlib import Path

    from minni_code.engine import sessions
    from minni_code.tools.fs import project_top

    folder = Path(sessions_dir or sessions.SESSIONS_DIR)
    here = _real(project_top(root)) if root else ""
    if not here or not folder.is_dir():
        return []
    runs = []
    for path in folder.glob("*.json"):
        session_id = path.stem
        if not sessions.valid_session_id(session_id):
            continue
        try:
            started = time.mktime(time.strptime(session_id[:15], "%Y%m%d-%H%M%S"))
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError, OverflowError):
            continue
        if not isinstance(data, dict) or _real(str(data.get("root") or "")) != here:
            continue
        fields = data.get(KEY)
        if not isinstance(fields, dict) or fields.get("log_version") != LOG_VERSION:
            continue
        log = [
            (str(line["what"]), str(line.get("outcome") or ""))
            for line in fields.get("tool_log") or []
            if isinstance(line, dict)
            and line.get("tool") in _COMMAND_TOOLS
            and not line.get("elsewhere")
            and _whole(str(line.get("what") or ""))
        ]
        runs.append((started, log))
    return sorted(runs, key=lambda run: run[0])


def project_sessions(root: str, sessions_dir=None) -> list:
    """The project's saved sessions as memory/capture.py reads them (for_capture), whatever
    folder of the project each ran in: memory capture's reader (memory/proposals.py), passed in
    so memory never imports the engine. Never sent anywhere."""
    from pathlib import Path

    from minni_code.engine import sessions
    from minni_code.tools.fs import project_top

    folder = Path(sessions_dir or sessions.SESSIONS_DIR)
    here = _real(project_top(root)) if root else ""
    if not here or not folder.is_dir():
        return []
    out = []
    for path in folder.glob("*.json"):
        if not _same_project(path, here):
            continue  # another project's: its whole file is never parsed
        found = for_capture(path)
        if found is not None and _real(found.root) == here:
            out.append(found)
    return out


_ROOT_IN_HEAD = re.compile(r'"root":\s*("(?:[^"\\]|\\.)*")')


def _same_project(path, here: str) -> bool:
    """From the file's first 4 KB, where sessions.save writes `root` second: False only when
    it names another project. Unknown (no root found) is read in full."""
    import json

    from minni_code.tools.fs import project_top

    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            head = f.read(4096)
        found = _ROOT_IN_HEAD.search(head)
        if not found:
            return True
        root = json.loads(found.group(1))
    except (OSError, ValueError):
        return True
    return not root or _real(project_top(str(root))) == here


def _whole(command: str) -> bool:
    """The log kept the whole command: not cut to its program's name, nor at its length cap."""
    return bool(command) and not command.endswith(CUT) and len(command) < WHAT_MAX


def _real(path: str) -> str:
    if not path:
        return ""
    try:
        return os.path.normcase(os.path.realpath(path))
    except (OSError, ValueError):
        return ""


# --- how the session ran -----------------------------------------------------------------

RUN_KEY = "run"  # in the saved session file
CHAT = "chat"  # the person in the terminal or in Desktop
ONE_SHOT_RUN = "one-shot"  # `minnicode -p`
PIPED = "piped"  # a terminal session a program feeds (safety/typed_here.py)
FLEET = "fleet"  # a fleet's child engine
PIPELINE = "pipeline"  # a pipeline run's child: a fleet child on its pinned provider alone
TASK_LIST = "task list"  # a task list's builder
SPAWNED = "spawned"  # a /spawn child


def run_kind(typed_here: bool = True) -> str:
    """How this process's session runs, from what started it, never from the model: capture
    learns only from a chat: not a fleet child, a pipeline run, a `-p` run or a piped one."""
    from minni_code.llm import plan
    from minni_code.safety import child_rules as rules
    from minni_code.tools import shell

    if os.environ.get(rules.ENV):
        if os.environ.get(rules.TASK_LIST_ENV) is not None:
            return TASK_LIST
        return PIPELINE if os.environ.get(plan.ONE_PROVIDER_ENV) == "1" else FLEET
    if os.environ.get("MINNI_RUN_PARENT"):
        return SPAWNED
    if shell.ONE_SHOT:
        return ONE_SHOT_RUN
    return CHAT if typed_here else PIPED


# --- a saved session as capture reads it (memory/capture.py) --------------------------------

_OWN_NOTE = "\n\n[MinniCode note"  # nudges.PREFERENCE_NOTE, nudges.SELF_CHANGE_NOTE
_EDITOR = re.compile(r"^\[VS Code[: ].*?(?:\]$|```\])", re.MULTILINE | re.DOTALL)


def typed(messages: list) -> list:
    """The person's own messages as they typed them: the ENVIRONMENT turn, MinniCode's own
    messages, compaction's summaries and the instructions behind /init, /review and /go left
    out, and from the rest everything MinniCode appended (delivered and loaded memory, its
    notes, the editor's open file and problems, a stand-in's line). A message that still holds
    one of MinniCode's marks after that is left out whole: unknown is never the person's."""
    from minni_code.engine import agent, attachments, nudges, session_life
    from minni_code.memory import loader

    own = (
        session_life.INIT_INSTRUCTION.split("{")[0],
        session_life.REVIEW_INSTRUCTION,
        session_life.GO_INSTRUCTION,
    )
    out = []
    for m in messages:
        if not isinstance(m, dict) or m.get("role") != "user" or loader.is_environment_turn(m):
            continue
        text = m.get("content")
        if not isinstance(text, str) or not text.strip():
            continue
        if nudges.is_own_message(text) or _SUMMARY.match(text) or text.startswith(own):
            continue
        if text.startswith(agent.STEER_PREFIX):
            continue
        if text.startswith(session_life.PLAN_INSTRUCTION):
            text = text[len(session_life.PLAN_INSTRUCTION) :]
        text = agent.without_stand_in_note(text)
        text = loader.without_blocks(text).split(_OWN_NOTE, 1)[0]
        text = _EDITOR.sub("", attachments.strip_note(text))
        text = attachments.for_display(text).strip()
        if not text or loader.MEMORY_FENCE in text or "[MinniCode note" in text:
            continue
        out.append(text)
    return out


def replies(messages: list) -> list:
    """The model's replies in words: never a tool call, which the log holds as a line."""
    return [
        m["content"].strip()
        for m in messages
        if isinstance(m, dict)
        and m.get("role") == "assistant"
        and isinstance(m.get("content"), str)
        and m["content"].strip()
    ]


def for_capture(path):
    """The saved session at `path` as memory/capture.py reads it, or None when it is not a
    session file. Never sent anywhere: capture reads it on this computer."""
    import json
    from pathlib import Path

    from minni_code.engine import sessions
    from minni_code.memory import capture
    from minni_code.tools.fs import project_top

    path = Path(path)
    if not sessions.valid_session_id(path.stem):
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        saved_at = path.stat().st_mtime
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    root = str(data.get("root") or "")
    top = project_top(root) if root else ""
    fields = data.get(KEY)
    has = isinstance(fields, dict)
    restored = CaptureFields.from_json(fields)
    messages = [m for m in data.get("messages") or [] if isinstance(m, dict)]
    return capture.Session(
        id=path.stem,
        root=top or root,
        last_saved=saved_at,
        provider=str(data.get("provider") or ""),
        branch=str(data.get("branch") or ""),
        run=str(data.get(RUN_KEY) or ""),
        has_fields=has,
        read_outside=restored.read_outside,
        log_version=restored.log_version if has else 0,
        tool_log=tuple(restored.tool_log),
        typed=tuple(typed(messages)),
        replies=tuple(replies(messages)),
        worktree=bool(top) and os.path.isfile(os.path.join(top, ".git")),
    )
