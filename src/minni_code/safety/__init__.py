import os
import re
import sys
from typing import Optional

from rich.console import Console

from minni_code import extensions
from minni_code.cli.input import active_reader
from minni_code.cli.ui import clean, reveal, reveal_all, sanitize
from minni_code.core import interrupt, tool_records
from minni_code.core.front_end import MAX_BODY


class SessionQuit(Exception):
    """Raised when the user chooses 'q' at a confirmation prompt."""


# The only tools 'a' is allowed to auto-approve. Matches what the prompt
# ("a=auto-approve edits") and README actually promise. Everything else in
# DANGER_CLASS (git_commit, git_checkout_branch, git_push, pr_create,
# run_shell) always confirms, even after 'a': those change git/GitHub
# state or run arbitrary commands, not just file contents, and a user who
# pressed 'a' to stop being asked about edits never agreed to unattended
# commits/pushes/PRs.
# move_file is included: a rename is a file edit and /undo reverses it. delete_file
# is not: it always asks. save_memory is included too: it is a file write like the
# others (a memory file under .minni_code/memory/), just not one /undo can revert.
_AUTO_APPROVABLE = tool_records.names(lambda tool: tool.with_edits)


# Tools that bring text from outside this computer into the turn: a web page, a search result,
# an MCP server's answer (an app's own browser included), or a helper that may have read one.
# After one of these, this message's user-scope saves ask (below).
OUTSIDE_TOOLS = tool_records.doing(tool_records.OUTSIDE)
# minnicode_state's records count too, each but the session's own setup: the event log holds
# provider replies and command output, a sent report's copy holds error lines read from that log,
# and what an app adds (extensions.Extension.helper_states) can hold what its agents wrote.
INSIDE_STATES = frozenset({"", "setup"})


def reads_outside(tool_name: str, args=None, refused: bool = False) -> bool:
    """Whether a call brings outside text into the conversation. A minnicode_state call that was
    `refused` ("Read my errors" off or Not now, a state this front end does not have) read
    nothing; when that is not known (a session saved before MinniCode kept it) it counts."""
    if tool_name == "minnicode_state":
        what = args.get("what") if isinstance(args, dict) else None
        return str(what or "").strip().lower() not in INSIDE_STATES and not refused
    return tool_name in OUTSIDE_TOOLS


def outside_save(tool_name: str, auto, args=None) -> bool:
    """A save_memory after this session read outside text (AutoApprove.read_outside): it asks in
    every mode, auto mode too, and in a child agent it asks the developer, never auto mode (or its
    save after a fetch would be approved by the auto mode of what started it). A change to the
    project's notes is such a save too, by a file tool or by a command that names them
    (tools/note_writes.py): they are in every later session's prompt."""
    if not getattr(auto, "read_outside", False):
        return False
    root = getattr(auto, "root", None)
    if tool_name == "run_shell" and isinstance(args, dict):
        from minni_code.tools import note_writes

        cwd = os.path.join(root or os.getcwd(), str(args.get("cwd") or "."))
        return note_writes.may_write(str(args.get("command") or ""), cwd)
    return tool_name == "save_memory" or (
        tool_name in _WRITES and _in_own_notes(call_paths(args), root)
    )


OUTSIDE_SAVE_WHY = (
    "this session read a web page or another outside text, and every later session would read "
    "what is saved here"
)


def call_paths(args) -> list[str]:
    """The paths a file tool's call names, as it wrote them."""
    if not isinstance(args, dict):
        return []
    paths = [args.get(k) for k in _PATH_ARGS if args.get(k)]
    edits = args.get("edits")
    for edit in edits if isinstance(edits, list) else []:
        if isinstance(edit, dict) and edit.get("path"):
            paths.append(edit["path"])
    return [str(p) for p in paths]


def _in_own_notes(paths, root: Optional[str]) -> bool:
    """One of `paths` is in the project's own notes (MINNI.md, its modules), wherever they are."""
    from minni_code.memory import notes_trust
    from minni_code.tools import fs

    for path in paths:
        try:
            real = os.path.realpath(os.path.join(root or os.getcwd(), os.path.expanduser(path)))
        except (OSError, ValueError):
            continue
        if fs.in_notes(real) or notes_trust.is_own(real):
            return True
    return False


def notes_refusal(tool_name: str, args, root: Optional[str]) -> Optional[str]:
    """Why a change to the project's own notes is not made: a key in them would go to the model in
    every session, so they are held to a saved memory's check (memorydir.credential_reason)."""
    if tool_name not in _WRITES or not _in_own_notes(call_paths(args), root):
        return None
    from minni_code.memory import memorydir

    edits = args.get("edits")
    parts = [args, *(e for e in (edits if isinstance(edits, list) else []) if isinstance(e, dict))]
    # Not what is taken out: a key that is there may go.
    texts = [str(v) for part in parts for k, v in part.items() if k not in ("old_text", "edits")]
    secret = memorydir.credential_reason(*texts)
    return f"not saved: {secret}" if secret else None


# A child agent's MCP call off the user's own auto_approve list, and a start Start did not
# cover: only the developer approves it. Whatever answers for the developer may only refuse it.
DEVELOPER_ONLY_TOOLS = frozenset({"mcp_call", "mcp_start"})


def asks_the_developer(request: dict) -> bool:
    """A child agent's approval_request that only the developer may answer: a save it marked
    explicit because it read outside text (save_memory and the file tools are not in
    EXPLICIT_YES_TOOLS, so explicit on them means only that), or an MCP call
    (DEVELOPER_ONLY_TOOLS)."""
    if request.get("tool") in DEVELOPER_ONLY_TOOLS:
        return True
    saves = request.get("tool") == "save_memory" or request.get("tool") in _WRITES
    return saves and bool(request.get("explicit"))


def silent_save(auto, args) -> bool:
    """save_memory runs without a question in both tiers, except once this session has
    read the web or an MCP server (AutoApprove.read_outside, until /clear): then every save
    asks, for you or for the project. The page stays in the conversation after its message,
    and a project memory is loaded into every later session too, so the guard covers more
    than a "you" save in the same message. The content checks in memorydir.write_memory apply
    to every save either way."""
    scope = str((args or {}).get("scope") or "project").strip() if isinstance(args, dict) else ""
    if scope not in ("project", "user"):
        return False
    return not getattr(auto, "read_outside", False)


# Places in the profile that run code later: shell startup files, programs that start at sign-in,
# git's config, programs on PATH, and other tools' settings (hooks, MCP servers). Writing one is
# running a command with a step in between, so 'a', --yes and auto mode's file tools ask. Every
# hidden folder or file of the home and ~/Library ask too (_programs_place). Everything else in
# the profile, the Documents folder among it, is treated as usual.
_STARTUP_FILES = (
    ".zshrc",
    ".zshenv",
    ".zprofile",
    ".zlogin",
    ".zlogout",
    ".bashrc",
    ".bash_profile",
    ".bash_login",
    ".bash_logout",
    ".profile",
    ".gitconfig",
    ".tmux.conf",
    ".vimrc",
)
_STARTUP_DIRS = (
    ".config/fish",
    ".config/nvim",
    ".config/autostart",
    ".config/systemd",
    ".config/environment.d",
    ".oh-my-zsh",
    ".hammerspoon",
    ".vim",
    "Library/LaunchAgents",
    "Library/Application Scripts",
    "bin",
    "go/bin",
    ".local/bin",
    ".claude",
    ".codex",
    ".cursor",
    ".gemini",
    ".vscode",
    "Library/Application Support/Code/User",
    "Library/Application Support/Cursor/User",
    ".config/Code/User",
    ".config/Cursor/User",
    "AppData/Roaming/Code/User",
    "AppData/Roaming/Cursor/User",
    "AppData/Roaming/Microsoft/Windows/Start Menu/Programs/Startup",
    "Documents/PowerShell",
    "Documents/WindowsPowerShell",
)
_WRITES = tool_records.doing(tool_records.EDITS, tool_records.MOVES)
# Documents moved to OneDrive keeps $PROFILE there, and Python runs every .pth file and
# usercustomize.py in the user's site-packages at each start.
_DOCUMENTS_STARTUP = ("PowerShell", "WindowsPowerShell")
_SITE_STARTUP = re.compile(r".+\.pth|(?:user|site)customize\.py", re.IGNORECASE)
_DONT_VERIFY = 0x4000  # KF_FLAG_DONT_VERIFY: the path, whether or not the folder exists
_FOLDERID_DOCUMENTS = (0xFDD39AD0, 0x238F, 0x46AF, (0xAD, 0xB4, 0x6C, 0x85, 0x48, 0x03, 0x69, 0xC7))


def documents_folder() -> Optional[str]:
    """Windows' own Documents folder (OneDrive's when it was moved there), or None off Windows
    or when Windows does not say. Also when the folder is not there yet: what is written to it
    then makes it, and a startup file in it must still ask."""
    if sys.platform != "win32":
        return None
    try:
        import ctypes
        from ctypes import wintypes

        class Guid(ctypes.Structure):
            _fields_ = [
                ("Data1", wintypes.DWORD),
                ("Data2", wintypes.WORD),
                ("Data3", wintypes.WORD),
                ("Data4", ctypes.c_ubyte * 8),
            ]

        d1, d2, d3, d4 = _FOLDERID_DOCUMENTS
        guid = Guid(d1, d2, d3, (ctypes.c_ubyte * 8)(*d4))
        path = ctypes.c_wchar_p()
        shell32 = ctypes.windll.shell32
        if shell32.SHGetKnownFolderPath(ctypes.byref(guid), _DONT_VERIFY, None, ctypes.byref(path)):
            return None
        try:
            return path.value or None
        finally:
            ctypes.windll.ole32.CoTaskMemFree(path)
    except (OSError, AttributeError, ValueError):
        return None


def _user_site() -> Optional[str]:
    try:
        import site

        return site.getusersitepackages()
    except (AttributeError, OSError):
        return None


def _startup_elsewhere(real: str) -> Optional[str]:
    """startup_file for the places that are not at a fixed spot in the profile; `real` folded."""
    from minni_code.tools.fs import _fold

    docs = documents_folder()
    for name in _DOCUMENTS_STARTUP if docs else ():
        if real.startswith(_fold(os.path.join(os.path.realpath(docs), name)) + os.sep):
            return f"Documents/{name}"
    site_dir = _user_site()
    if (
        site_dir
        and os.path.dirname(real) == _fold(os.path.realpath(site_dir))
        and _SITE_STARTUP.fullmatch(os.path.basename(real))
    ):
        return "Python's user site-packages"
    return None


def startup_file(tool_name: str, args, root: str = None) -> Optional[str]:
    """The startup place a file tool call writes, or None. Judged on the real path; a file in
    the working root is the project's own (a dotfiles repo, or MinniCode started in ~/.claude)."""
    from minni_code.tools.fs import _fold

    if tool_name not in _WRITES or not isinstance(args, dict):
        return None
    root = root or os.getcwd()
    paths = call_paths(args)
    home = os.path.realpath(os.path.expanduser("~"))
    for path in paths:
        try:
            real = os.path.realpath(os.path.join(root, os.path.expanduser(str(path))))
        except (OSError, ValueError):
            continue
        if _inside(root, real):
            continue
        real = _fold(real)
        for name in _STARTUP_FILES:
            if real == _fold(os.path.join(home, name)):
                return name
        for name in _STARTUP_DIRS:
            if real.startswith(_fold(os.path.join(home, os.path.normpath(name))) + os.sep):
                return name
        elsewhere = _startup_elsewhere(real) or _programs_place(real, home)
        if elsewhere:
            return elsewhere
    return None


def _programs_place(real: str, home: str) -> Optional[str]:
    """The rule behind the lists: a hidden file or folder of the home, or the
    system's folder for what programs keep, is read by programs, and no list names them all.
    So is a folder on PATH, wherever it is.
    MinniCode's own notes there are its own to write. `real` folded."""
    from minni_code.tools import fs

    if not fs._inside(real, home) or fs.in_notes(real):
        return None
    for folder in os.environ.get("PATH", "").split(os.pathsep):
        # A program by its name, whatever the folder is called.
        if os.path.isabs(folder) and os.path.dirname(real) == fs._fold(os.path.realpath(folder)):
            return "~/" + os.path.relpath(real, fs._fold(home)).replace(os.sep, "/")
    parts = os.path.relpath(real, fs._fold(home)).split(os.sep)
    if parts[0].startswith(".") or parts[0] in (fs._fold("Library"), fs._fold("AppData")):
        return "~/" + "/".join(parts[:2] if len(parts) > 2 else parts[:1])
    return None


def _startup_why(place: str) -> str:
    if place.startswith("~/"):
        return f"{place} is where other programs keep their files, outside this project"
    return f"{place} runs code later, outside this project"


def always_asks(tool_name: str, args, root: str = None) -> bool:
    """A call 'a' never covers although its tool is in _AUTO_APPROVABLE: a file that runs code
    later (startup_file), a setting that turns off the system Python's guard (forced_install),
    and a user-scope save_memory, which is loaded into every project's system prompt from then
    on, so each one is shown and asked, even after 'a'. In a branch task, a write to the main
    folder outside the task's worktree (task_main_folder)."""
    if startup_file(tool_name, args, root) or forced_install(tool_name, args):
        return True
    if task_main_folder(root, tool_name, args):
        return True
    if tool_name != "save_memory" or not isinstance(args, dict):
        return False
    return str(args.get("scope") or "project").strip() != "project"


YES_ANSWERS = {"", "y", "yes", "ok", "approve", "sure"}
NO_ANSWERS = {"n", "no", "nope", "deny", "reject"}
PROMPT = "Approve? [Y/n/a=auto-approve edits/q=no and stop] "
# MinniCode's own questions that no tool of the model's asks by its name: starting an MCP server,
# and a site the app's browser has not been to. They need the same yes as the tools below.
_QUESTIONS = frozenset({"mcp_start", "browser_host"})
# Tools that run code, destroy data or reach the network need a deliberate
# "y": a bare Enter (a reflexive nudge while the model was thinking, or
# type-ahead already in the buffer) declines them.
# File edits keep Enter-approves: they are previewed and undoable.
EXPLICIT_YES_TOOLS = _QUESTIONS | tool_records.names(
    lambda tool: tool.yes in (tool_records.TYPED, tool_records.EVERY_TIME)
)
# Never approved unseen, not even by auto_approve_all: starting an MCP server runs a
# program outside the working root, a call sends data to it, and adding one (mcp_add)
# writes the user's own config. The user's own
# per-tool auto_approve list is the one exception (src/minni_code/mcp/tools.py).
NEVER_AUTO_TOOLS = _QUESTIONS | tool_records.names(lambda tool: tool.yes == tool_records.EVERY_TIME)
CUSTOMIZE_TOOLS = tool_records.doing(tool_records.CUSTOMIZES)


def customize_asks(tool_name: str, args, auto) -> Optional[str]:
    """Why a customization asks first (custom/changes.needs_yes), or None when it applies at
    once: a user-level change the user asked for, before this session read outside text."""
    from minni_code.custom import changes

    given = dict(args) if isinstance(args, dict) else None
    if given is not None and tool_name == "save_instruction":
        given["kind"] = "instruction"
    root = getattr(auto, "root", None)
    cfg = None
    if root:
        from minni_code.tools.instruction_tools import _cfg

        cfg = _cfg(root)
    kind = str((given or {}).get("kind") or "").strip().lower()
    return changes.needs_yes(
        given, bool(getattr(auto, "read_outside", False)), cfg, not_from_user(auto, kind)
    )


# Tools whose results are MinniCode's own words, never a file's, a page's or a program's: a
# change after them can still be the user's own request.
OWN_WORDS_TOOLS = tool_records.names(lambda tool: tool.own_words) | {"load_tools"}


# Changes that put free text into MinniCode's prompt. Text read earlier in the session (a repo
# file, a command's output) could ride along in one, so after any such read they ask, for the
# rest of the session; a setting's checked value or a tool's on/off keeps the per-turn rule.
TEXT_KINDS = frozenset({"identity", "instruction", "skill", "profile", "role"})


def not_from_user(auto, kind: str = "") -> Optional[str]:
    """Why a customization may not be the user's own request, or None. A user-level setting
    changes unasked only when the request is in the user's latest message; one from a repo
    file, a page or tool output is a proposal that waits for a yes. agent.run_turn sets
    change_asked from the message; _execute_tool sets turn_read when any other tool ran first
    this turn."""
    if not getattr(auto, "change_asked", False):
        return "the request is not in your latest message"
    if getattr(auto, "turn_read", False):
        return "this turn read a file or tool output before the change"
    if kind in TEXT_KINDS and getattr(auto, "session_read", False):
        return (
            "this session has read files or tool output, and this change writes text into "
            "MinniCode's prompt"
        )
    return None


# Auto mode (/auto, --auto) runs every tool unasked except a pull request, a merge and the few
# risky steps auto_mode_asks names, so it does not ask for pushes, MCP calls or paths outside the
# folder. Refused folders and secret files stay refused.
AUTO_MODE_ASKS = {"pr_create"}


# Whether a call reaches outside the working root, judged conservatively on the text: a command
# whose target cannot be told counts as outside. Auto mode does not use it (see AUTO_MODE_ASKS
# above); careful_mode_asks does.
_PATH_ARGS = tool_records.PATH_ARGS
_SPLIT = re.compile(r"[\s\"'=(),;|&<>]+")
_SEGMENTS = re.compile(r"&&|\|\||\||;|&|\n|\r")
_EXPANSION = re.compile(r"%[A-Za-z_][A-Za-z0-9_()]*%|\$env:|\$\{?[A-Za-z_]", re.IGNORECASE)
_HOME_TILDE = re.compile(r"(?:^|(?<=[\s\"'=(,]))~(?=[\\/\s\"']|$)")
_BARE_DRIVE = re.compile(r"^[A-Za-z]:$")
_WIN_SWITCH = re.compile(r"^/[A-Za-z0-9?]{1,3}$")  # dir /b, cd /d: switches, not paths
_CD = {"cd", "chdir", "pushd", "set-location", "sl"}


def _inside(root: str, path: str) -> bool:
    try:
        real = os.path.normcase(os.path.realpath(path))
    except (OSError, ValueError):
        return False
    base = os.path.normcase(os.path.realpath(root))
    return real == base or real.startswith(base.rstrip(os.sep) + os.sep)


def _command_leaves_root(root: str, command: str, cwd: str) -> bool:
    text = command or ""
    if _EXPANSION.search(text) or _HOME_TILDE.search(text):
        return True  # %VAR%, $env:, $HOME, ~: where it lands is not in the text
    here = cwd
    for segment in _SEGMENTS.split(text):
        program = _program(segment)
        name = program.replace("\\", "/").rsplit("/", 1)[-1].lower()
        name = name[:-4] if name.endswith(".exe") else name
        tokens = [t for t in _SPLIT.split(segment.strip()) if t]
        if name in _CD:
            rest = [t for t in tokens[1:] if t.lower() not in ("/d", "-path", "-literalpath")]
            if not rest:
                return True  # cd with no target goes home on POSIX
            here = os.path.join(here, rest[0])
            if not _inside(root, here):
                return True
            continue
        for i, token in enumerate(tokens):
            if i == 0 and os.path.isabs(token) and os.path.isfile(token):
                continue  # the program itself (a venv's python): running it reads nothing
            if _BARE_DRIVE.match(token):
                return True
            if token.startswith("-") or "://" in token:
                continue
            if os.name == "nt" and _WIN_SWITCH.match(token):
                continue
            if not ("/" in token or "\\" in token or token.strip(".") == ""):
                continue  # a bare word, not a path
            if token in (".",):
                continue
            target = token.split("::", 1)[0]  # pytest node ids: tests/x.py::test_a
            if not _inside(root, os.path.join(here, target)):
                return True
    return False


def leaves_root(root: str, tool_name: str, args) -> bool:
    """Whether a tool call reaches outside the working root, judged before it runs. Auto mode
    asks for these. A file tool's path or new_path, multi_edit's paths, or run_shell's cwd or
    command text (absolute paths, '..', a cd, ~ and environment variables)."""
    if not isinstance(args, dict):
        return False
    root = root or os.getcwd()
    paths = [args.get(k) for k in _PATH_ARGS if args.get(k)]
    for edit in args.get("edits") or []:
        if isinstance(edit, dict) and edit.get("path"):
            paths.append(edit["path"])
    for p in paths:
        if not _inside(root, os.path.join(root, os.path.expanduser(str(p)))):
            return True
    if tool_name == "run_tests":
        # Safe elsewhere (it runs only the project's own test command or a saved rule), so the
        # agent sends it here only in a branch task, and asks when this is not None.
        return _shell_main_folder(root, test_command_of(args), root)
    if tool_name == "run_shell":
        cwd = os.path.join(root, os.path.expanduser(str(args.get("cwd") or ".")))
        if not _inside(root, cwd):
            return True
        return _command_leaves_root(root, str(args.get("command") or ""), cwd)
    return False


# A "New task on a branch" works in a worktree inside the main checkout
# (<top>/.minnicode/worktrees/<name>), so the main folder is one trimmed path away. A call that
# lands there asks every time, with a warning: no standing yes covers it (confirm_action).
_MAIN_FOLDER_TOOLS = tool_records.CHANGES_FILES


def _linked(path: str) -> bool:
    """A bare name in a command that is a link or a junction: it may lead out of the folder."""
    try:
        isjunction = getattr(os.path, "isjunction", None)  # Python 3.12 and later
        return os.path.islink(path) or bool(isjunction and isjunction(path))
    except (OSError, ValueError):
        return False


def _shell_main_folder(root: str, command: str, cwd: str) -> Optional[str]:
    """The main checkout when a branch task's command text names a path in it: the folder's
    own text (quoted paths with spaces included), a path token (a relative one with `..`, and a
    link or junction in the task's folder that leads there, by its real path), or a cd into it.
    Judged on the text before the command runs, so a path the command works out only when it
    runs is not seen: an environment variable, inline code (python -c, node -e), or a script or
    program that writes somewhere else."""
    from minni_code.tools.shell import without_redirects
    from minni_code.workspace import worktrees

    top = worktrees.main_checkout(root)
    if not top or not command:
        return None
    own = os.path.realpath(root)
    plain = without_redirects(command)
    if plain != command and _shell_main_folder(root, plain, cwd):
        return top  # `cd 2>&1 ../..`

    def flat(text: str) -> str:
        return os.path.normcase(text.replace("/", os.sep).replace("\\", os.sep))

    text, top_text, own_text = flat(command), flat(top), flat(own)
    at = text.find(top_text)
    while at != -1:
        rest = text[at:]
        nxt = rest[len(top_text) : len(top_text) + 1]
        if nxt in ("", os.sep, '"', "'", " ", ";", "&", "|", ">", "<", ")") and not (
            rest.startswith(own_text)
            and rest[len(own_text) : len(own_text) + 1] in ("", os.sep, '"', "'", " ")
        ):
            return top
        at = text.find(top_text, at + 1)
    here = cwd
    for segment in _SEGMENTS.split(command):
        program = _program(segment)
        name = program.replace("\\", "/").rsplit("/", 1)[-1].lower()
        name = name[:-4] if name.endswith(".exe") else name
        tokens = [t for t in _SPLIT.split(segment.strip()) if t]
        if name in _CD:
            rest = [t for t in tokens[1:] if t.lower() not in ("/d", "-path", "-literalpath")]
            if rest:
                here = os.path.join(here, rest[0])
                if worktrees.in_main_checkout(root, here):
                    return top
            continue
        for i, token in enumerate(tokens):
            if i == 0 and os.path.isabs(token) and os.path.isfile(token):
                continue
            if token.startswith("-") or "://" in token:
                continue
            if os.name == "nt" and _WIN_SWITCH.match(token):
                continue
            target = token.split("::", 1)[0]
            full = os.path.join(here, target)
            if not ("/" in token or "\\" in token or token.strip(".") == "") and not _linked(full):
                continue
            if worktrees.in_main_checkout(root, full):
                return top
    return None


def task_main_folder(root: str, tool_name: str, args) -> Optional[str]:
    """The main checkout when this call, in a branch task's worktree, changes something in the
    main folder outside the task's own folder, else None. A file write or delete by its paths;
    run_shell by its cwd and command text (_shell_main_folder). None outside a branch task, so a
    normal session and a child agent are judged as before. Paths are judged by their real path, so
    a different letter case on Windows, a `..` or a link inside the task's folder does not hide
    the main folder. Not seen: a path a command works out only when it runs
    (_shell_main_folder), and what an MCP server's own tool does with its arguments, which the
    engine cannot read as paths (mcp_call asks by its own rules). A worktree shares the main
    repository's .git, so a plain git command in the task's folder (a commit, `git config`)
    writes into the main repository's .git and is not treated as the main folder."""
    from minni_code.workspace import worktrees

    if not isinstance(args, dict):
        return None
    root = root or os.getcwd()
    if not worktrees.main_checkout(root):
        return None
    if tool_name in _MAIN_FOLDER_TOOLS:
        paths = [args.get(k) for k in _PATH_ARGS if args.get(k)]
        edits = args.get("edits")
        for edit in edits if isinstance(edits, list) else []:
            if isinstance(edit, dict) and edit.get("path"):
                paths.append(edit["path"])
        for path in paths:
            top = worktrees.in_main_checkout(root, str(path))
            if top:
                return top
        return None
    if tool_name == "run_tests":
        # Safe elsewhere (it runs only the project's own test command or a saved rule), so the
        # agent sends it here only in a branch task, and asks when this is not None.
        return _shell_main_folder(root, test_command_of(args), root)
    if tool_name == "run_shell":
        cwd = os.path.join(root, os.path.expanduser(str(args.get("cwd") or ".")))
        top = worktrees.in_main_checkout(root, cwd)
        if top:
            return top
        return _shell_main_folder(root, str(args.get("command") or ""), cwd)
    return None


def test_command_of(args) -> str:
    """The command run_tests would run: the one given, else the project's test command, with
    the paths it was given."""
    from minni_code.tools import testing

    if not isinstance(args, dict):
        return ""
    command = str(args.get("command") or "").strip() or (testing._TEST_COMMAND or "")
    paths = args.get("paths")
    if isinstance(paths, list) and paths:
        command += " " + " ".join(str(p) for p in paths)
    return command


def main_folder_note(tool_name: str, top: str) -> str:
    """The dim line confirm_action prints before it asks."""
    reach = "may reach" if tool_name in tool_records.RUNS_COMMANDS else "is in"
    return (
        f"(this {reach} the main folder {clean(top)}, outside this task's branch folder: "
        "it asks every time)"
    )


# Shell commands careful_mode_asks names (auto mode does not use them). A publish asks by any
# route, so `git push` or `gh pr create` through run_shell asks like the git_push and pr_create
# tools. Inline interpreter code (python -c, node -e) can compute a path at run time, so
# leaves_root cannot judge where it writes: it asks too. A project script (python app.py) still
# runs unasked.
# git's options before its command: `-C folder`, `-c name=value`, `--no-pager`. Each word can be
# read one way only: with two (a -c's value, or an option itself), every two options in a row more
# than doubled the time to check the command, and MinniCode hung on a long one.
_GIT_OPTIONS = r"(?:\s+-(?:c\s+(?!-\S)\S+|\S+))*"
# What auto mode still asks for through run_shell: opening or merging a pull request, or a
# git merge.
_PR_OR_MERGE = re.compile(
    r"\bgh(?:\.exe)?[\"']?(?:\s+-\S+(?:\s+[^-\s]\S*)?)*\s+pr\s+(?:create|merge)\b"
    r"|\bgit(?:\.exe)?[\"']?" + _GIT_OPTIONS + r"\s+merge\b",
    re.IGNORECASE,
)


def shell_readings(command: str) -> list[str]:
    """shell.readings, imported when used like the module's other shell helpers."""
    from minni_code.tools.shell import readings

    return readings(command)


# A pull merges (or rebases onto) what is on the remote: auto mode asks for it like a merge.
_PULL = re.compile(r"\bgit(?:\.exe)?[\"']?" + _GIT_OPTIONS + r"\s+pull\b", re.IGNORECASE)


# The same merge through GitHub's API: `gh api -X PUT repos/o/r/pulls/1/merge`.
_API_MERGE = re.compile(r"\bgh(?:\.exe)?\s+api\b[^&|;\n]*/pulls/\d+/merge\b", re.IGNORECASE)
_PUBLISH = re.compile(
    r"\bgit\b[^&|;\n]*\bpush\b"
    r"|\bgh\s+(?:pr\s+(?:create|merge)|release\s+create|repo\s+create)\b"
    r"|\b(?:npm|pnpm|yarn|uv|poetry|cargo)\s+publish\b|\btwine\s+upload\b|\bdocker\s+push\b",
    re.IGNORECASE,
)
_INLINE_CODE = re.compile(
    r"\b(?:python[0-9.]*|py|pypy3?|node|deno|bun|ruby|perl|php|pwsh|powershell)(?:\.exe)?"
    r"\b[^&|;\n]*?\s(?:-c|-e|-r|-command|-encodedcommand)(?=[\s\"']|$)",
    re.IGNORECASE,
)


# A pip or uv command told to override the system Python's own guard (PEP 668): the flag, cut
# short too (pip takes any clear start of an option), or the same setting as a variable. Both are
# looked for anywhere in the text, so a chain, `sh -c` and sudo hide neither.
_PIP = re.compile(
    r"(?:^|[^\w.-]|-m)pip(?:3(?:\.\d+)?)?(?:\.exe)?(?![\w.-])",
    re.IGNORECASE,
)
_FORCE_FLAG = re.compile(
    r"(?<![\w-])(?:"
    + "|".join("--break-system-packages"[:n] for n in range(len("--break-system-packages"), 2, -1))
    + r")(?![\w-])"
)
_FORCE_SETTING = re.compile(
    r"\b(?:PIP|UV)_BREAK_SYSTEM_PACKAGES[\"'}]*(?:\s*[=,]\s*|\s+)[\"']?(?:(?:1|true|t|yes|y|on)\b|\$)",
    re.IGNORECASE,
)
FORCED_INSTALL_QUESTION = (
    "Do you want to run this? It installs into the system's Python, or turns off the guard that "
    "protects it, and can break other programs. The safe way: say no, and MinniCode installs into "
    "a virtual environment in the project."
)
FORCED_INSTALL_DECLINED = (
    "User declined to run this action: it installs into the system's Python, or turns off the "
    "guard that protects it. Do not try another flag, setting, installer or sudo to get past that. "
    "Make a virtual environment in the project (python3 -m venv .venv) and install "
    "there with that environment's own Python "
    "(.venv/bin/python -m pip install ..., or .venv\\Scripts\\python on Windows)."
)


USER_DECLINED = (
    "User declined to run this action. Do not repeat the identical tool call. Ask a clarifying "
    "question or propose a different approach."
)
# A run nobody watches (`-p --json`) declines what would need a yes. "User declined" was not
# true there, and a model told to try another way sent the same command until the turn was
# stopped, with its work done and no reply.
NOBODY_ASKED = (
    "Not run: nobody is here to say yes to this step, and the run was started without "
    "permission for it. The same call gets the same answer every time, and so does the same step "
    "in other words, so do not send it again. Go on without it. In your reply say what you did "
    "and what you could not check because of this."
)
OUTSIDE_NOT_ASKED = (
    "Not run: nobody is here to say yes to this save, and after a web page or another outside text "
    "every save needs a person's yes. Do not send it again, in these words or others. Say in your "
    "reply what you wanted to save, so the person can save it."
)
_NOT_ASKED = NOBODY_ASKED.split(":", 1)[0] + ": nobody is here"


def declined_text(auto, tool_name: str, args) -> str:
    """What the model is told when a call got no yes: the person's no, or that nobody was asked
    (confirm_action sets auto.nobody_asked). The flag that allows the step is for the person, on
    the stop line: named to the model, it was tried in a command and saved as a memory."""
    if forced_install(tool_name, args):
        return FORCED_INSTALL_DECLINED
    if not getattr(auto, "nobody_asked", False):
        return USER_DECLINED
    return OUTSIDE_NOT_ASKED if outside_save(tool_name, auto, args) else NOBODY_ASKED


def was_declined(result) -> bool:
    """Whether a tool result says the call got no yes, so nothing ran."""
    return str(result or "").startswith(("User declined", _NOT_ASKED))


def was_not_asked(result) -> bool:
    return str(result or "").startswith(_NOT_ASKED)


def forced_install(tool_name: str, args) -> bool:
    """Whether a call makes pip or uv install into the system's Python over its guard or as
    administrator, or turns that guard off for good (system_python): a command, or a file tool
    that writes the setting into pip's or uv's own settings file."""
    from minni_code.safety import system_python

    if tool_name in _EDITS and isinstance(args, dict):
        edits = args.get("edits")
        return any(
            system_python.saves_setting(e.get("path"), e.get("content") or e.get("new_text"))
            for e in (args, *(edits if isinstance(edits, list) else []))
            if isinstance(e, dict)
        )
    if tool_name not in tool_records.RUNS_COMMANDS or not isinstance(args, dict):
        return False
    command = str(args.get("command") or "")
    if tool_name == "run_tests":
        command = test_command_of(args)
    return any(
        _FORCE_SETTING.search(t) or (_PIP.search(t) and _FORCE_FLAG.search(t))
        for t in shell_readings(command)
    ) or system_python.command_reaches(command)


# Shell commands that destroy work: recursive deletes, discarding uncommitted changes or
# history, force pushes, disk tools, dropping data. Auto mode asks for them only when the
# user turned on auto_mode_guard (config.py); one match is enough, anywhere in the command.
DESTRUCTIVE = re.compile(
    r"\brm\s+(?:-[a-zA-Z]*[rR][a-zA-Z]*|--recursive)\b"
    r"|\brmdir\s+/s\b|\b(?:rd|del|erase)\s+(?:/[a-z]\s+)*/s\b"
    r"|\bRemove-Item\b[^|;&]*-Recurse\b"
    r"|\bgit\b[^|;&]*\breset\s+--hard\b"
    r"|\bgit\b[^|;&]*\bclean\s+-[a-zA-Z]*f"
    r"|\bgit\b[^|;&]*\bpush\b[^|;&]*(?:\s--force\b|\s-f\b|\s--force-with-lease\b|\s\+\S)"
    r"|\bgit\b[^|;&]*\b(?:checkout|restore)\b[^|;&]*\s(?:--\s+)?\.(?:\s|$)"
    r"|\bgit\b[^|;&]*\bbranch\s+(?-i:-D)\b"
    r"|\bformat(?:\.com)?\s+[a-z]:"
    r"|\bdiskpart\b"
    r"|\b(?:drop\s+(?:database|schema|table)|truncate\s+table)\b",
    re.IGNORECASE,
)


# A push naming main or master (`git push origin main`, `HEAD:master`): the git_push tool refuses
# it, so a saved rule never runs it unasked either (command_allowed).
_PUSH_MAIN = re.compile(r"\bgit\b[^|;&]*\bpush\b[^|;&]*[\s:](?:main|master)\b", re.IGNORECASE)


# An app's browser: local
# pages open freely, any other host asks once per host per session, in every mode, auto
# included (a boundary, like the refused folders, not an approval mode).
BROWSER_LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "::1", "[::1]"})


def browser_url_check(root: str, url) -> tuple[str, str]:
    """("free", host) for a local page, ("ask", host) for another site, ("refuse", why)."""
    from urllib.parse import unquote, urlsplit

    from minni_code.tools import fs

    if not isinstance(url, str) or not url.strip():
        return "refuse", "url is required"
    text = url.strip()
    # Python and the browser parse some addresses differently (a backslash, a tab, an escaped
    # character in the host): refuse those before the host is read, and accept only a plain
    # host. An app checks again with the browser's own parser (browserMcp.agentMayOpen).
    if any(c in text for c in "\\\t\r\n ") or any(ord(c) < 32 or ord(c) > 126 for c in text):
        return "refuse", "that is not a valid address"
    try:
        parts = urlsplit(text)
        host = (parts.hostname or "").lower()
    except ValueError:
        return "refuse", "that is not a valid address"
    if "%" in parts.netloc or (host and not re.fullmatch(r"[a-z0-9.-]+|[0-9a-f:]+", host)):
        return "refuse", "that is not a valid address"
    scheme = parts.scheme.lower()
    if scheme in ("javascript", "data", "blob", "vbscript"):
        return "refuse", f"{scheme}: addresses are never opened in the browser"
    if scheme == "file":
        if parts.netloc not in ("", "localhost"):
            return "refuse", "a file: address must be a file on this computer"
        raw = unquote(parts.path)
        if re.match(r"^/[A-Za-z]:[\\/]", raw):
            raw = raw[1:]  # file:///C:/x on Windows
        full = os.path.realpath(raw)
        base = os.path.realpath(root)
        try:
            inside = os.path.commonpath([os.path.normcase(full), os.path.normcase(base)]) == (
                os.path.normcase(base)
            )
        except ValueError:
            inside = False
        if not inside:
            return "refuse", "a file: page must be inside the project folder"
        if fs.is_secret_path(full) or fs.refused_location(full):
            return "refuse", "that file is never opened (a secrets file or a refused folder)"
        return "free", "file"
    if scheme not in ("http", "https"):
        return "refuse", "only http, https and file: pages open in the browser"
    if parts.username is not None or parts.password is not None:
        return "refuse", "an address with a user name or password is never opened"
    if not host:
        return "refuse", "that address has no host"
    if host in BROWSER_LOCAL_HOSTS or host.endswith(".localhost"):
        return "free", host
    return "ask", host


def chrome_local_script(root, tool_name: str, args) -> bool:
    """Page JavaScript on a local page: the tab in use is on this computer (localhost, or a
    file of the project; browser_url_check "free"). Auto mode runs it unasked, since a session
    on a local page can make dozens of these calls. The tool checks the page again when it
    runs (chrome.expect_local): a page that has moved off this computer by then is refused."""
    if tool_name != "chrome" or not isinstance(args, dict) or not root:
        return False
    if str(args.get("action") or "").strip().lower() != "javascript":
        return False
    from minni_code.tools import chrome

    return browser_url_check(root, chrome._page_now())[0] == "free"


def chrome_always_asks(tool_name: str, args) -> Optional[str]:
    """Why a chrome call asks every time, or None: page JavaScript (auto mode runs it unasked
    on a local page, chrome_local_script) and an upload, which sends one of the user's files to
    a website (tools/chrome.ALWAYS_ASK)."""
    if tool_name != "chrome" or not isinstance(args, dict):
        return None
    action = str(args.get("action") or "").strip().lower()
    if action == "javascript":
        return "running JavaScript in a page always asks"
    if action == "upload":
        return "uploading a file to a website always asks"
    return None


def auto_mode_asks(root: str, tool_name: str, args, guard: bool = False) -> Optional[str]:
    """Why auto mode asks for this call anyway, or None when it may run unasked: a pull
    request or a merge, a git pull, page JavaScript or an upload in the terminal's Chrome
    (JavaScript on a local page runs unasked), an install into the system's Python or its
    guard turned off (forced_install), and with `guard` (auto_mode_guard) a shell
    command that destroys work."""
    if tool_name in AUTO_MODE_ASKS:
        return "a pull request always asks"
    chrome_why = chrome_always_asks(tool_name, args)
    if chrome_why and chrome_local_script(root, tool_name, args):
        from minni_code.tools import chrome

        chrome.expect_local(root)  # the tool refuses if the page is no longer local
        chrome_why = None
    if chrome_why:
        if tool_name == "chrome":
            from minni_code.tools import chrome

            chrome.expect_local(None)  # this one is asked: nothing waits from an earlier call
        return chrome_why
    if tool_name == "browser_host":
        return "a new site in the browser always asks"
    if tool_name in CUSTOMIZE_TOOLS:  # reached only when customize_asks gave a reason
        return "this change to how MinniCode works asks first"
    if tool_name == "change_folder":  # reached only when the person's words did not name it
        return (
            "a move to a folder you did not name asks first; after a web page or an MCP result was "
            "read, only its full path names it"
        )
    startup = startup_file(tool_name, args, root)
    if startup:
        return _startup_why(startup)
    if forced_install(tool_name, args):
        return "this installs into the system's Python or turns off its guard"
    if tool_name == "run_shell" and isinstance(args, dict):
        command = str(args.get("command") or "")
        # As written and as the shell reads it, so `g^h pr merge` and `git 2>&1 merge` are caught.
        texts = shell_readings(command)
        if any(_PR_OR_MERGE.search(t) or _API_MERGE.search(t) for t in texts):
            return "a pull request or a merge always asks"
        if any(_PULL.search(t) for t in texts):
            return "a git pull merges from the remote, so it asks like a merge"
        if guard and any(DESTRUCTIVE.search(t) for t in texts):
            return "this command can destroy work (auto_mode_guard is on)"
    return None


def careful_mode_asks(root: str, tool_name: str, args) -> Optional[str]:
    """Stricter checks than auto mode's (outside the folder, a publish, inline code), for
    callers that want them; auto mode does not use them."""
    if leaves_root(root, tool_name, args):
        return "this reaches outside the folder MinniCode started in"
    if tool_name == "run_shell" and isinstance(args, dict):
        command = str(args.get("command") or "")
        texts = shell_readings(command)
        if any(_PUBLISH.search(t) for t in texts):
            return "this command publishes (a push, a PR, a release or a package)"
        if any(_INLINE_CODE.search(t) for t in texts):
            return "inline code can write anywhere, so where it writes cannot be checked first"
    return None


EXPLICIT_PROMPT = "Approve? [y/N/q=no and stop] "
# A shell command can also be saved as a rule for this folder ('s'), kept in the user's own
# config only.
SHELL_PROMPT = "Approve? [y/N/s=always allow/q=no and stop] "
MAX_RETRIES = 3
# A proposed file whose line is longer than the terminal, or hides code behind a run of
# whitespace, could be cropped out of the preview and approved unseen, so it warns.
# 24, not 8: aligned help text and tables use 8 to 20 spaces; text pushed past the edge also
# warns as too long.
_WHITESPACE_RUN = re.compile(r"\S[ \t]{24,}\S")
# A preview line's gutter and indentation: a line number, a diff +/- and the code's own indent.
# Indented code after a "+" is not text pushed out of sight, so a plain edit does not warn.
_GUTTER = re.compile(r"^[ \t\d]*[+\-]?[ \t]*")


def _drain_typeahead() -> None:
    """Throw away keys pressed before the approval prompt appeared."""
    if sys.platform != "win32":
        _drain_posix_typeahead()
        return
    try:
        import msvcrt

        if not sys.stdin.isatty():
            return
        while msvcrt.kbhit():
            msvcrt.getwch()
    except (ImportError, OSError, ValueError):
        return


def _drain_posix_typeahead() -> None:
    """macOS and Linux: discard input the terminal holds and nobody has read yet, so a
    "y" typed ahead cannot answer the prompt it never saw."""
    try:
        import termios
    except ImportError:
        return
    try:
        if not sys.stdin.isatty():
            return
        termios.tcflush(sys.stdin.fileno(), termios.TCIFLUSH)
    except (termios.error, OSError, ValueError, AttributeError):
        return


def preview_warnings(preview: str, width: int) -> list[str]:
    long_lines = sum(1 for line in (preview or "").splitlines() if len(line) > width)
    runs = sum(
        1
        for line in (preview or "").splitlines()
        if _WHITESPACE_RUN.search(_GUTTER.sub("", line, count=1))
    )
    notes = []
    if long_lines:
        notes.append(f"{long_lines} line(s) exceed the terminal width and are shown wrapped")
    if runs:
        notes.append(f"{runs} line(s) contain a long run of whitespace; read them to the end")
    return notes


class AutoApprove:
    """In-session opt-in flags. `files` covers _AUTO_APPROVABLE (the 'a'
    answer, --yes, or auto_approve_edits in the config file). `shell` covers
    run_shell and can only be set by the --allow-shell flag of one-shot
    mode; there is no interactive way to turn it on, on purpose. `commands`
    is the config file's auto_approve_commands: shell commands starting with
    one of these prefixes run without asking (e.g. the project's test or
    lint command). `auto_mode` is /auto: every risky tool runs unasked except
    AUTO_MODE_ASKS, NEVER_AUTO_TOOLS, what always_asks() names and a call
    that leaves_root() says reaches outside the working root."""

    def __init__(
        self,
        files: bool = False,
        shell: bool = False,
        commands=None,
        non_interactive=False,
        full_auto: bool = False,
        save_rule=None,
        auto_mode: bool = False,
        root: str = None,
        guard: bool = False,
    ):
        self.files = files
        self.shell = shell
        self.commands = [c.strip() for c in (commands or []) if c and c.strip()]
        # Every risky tool approved unseen, including EXPLICIT_YES_TOOLS
        # (config's auto_approve_all, a trusted project's own opt-in). The
        # refused-folder list (fs.refused_location) and the secret/reserved rules are the actual
        # safety boundary here, not this prompt; they still apply underneath, unchanged.
        self.full_auto = full_auto
        # --json one-shot: nobody is watching the prompt (the console is
        # quiet), so nothing that needs an answer may block on stdin, let
        # alone be approved by a stray newline.
        self.non_interactive = non_interactive
        # Whether the last call that needed a yes got none because nobody was there to ask
        # (declined_text).
        self.nobody_asked = False
        # Saves a rule from 's' at a shell prompt (the user's config, this folder). None
        # means 's' is not offered: a test, a /spawn child, a prompt with nobody to keep it.
        self.save_rule = save_rule
        # /auto: see AUTO_MODE_ASKS. Remembered per folder in the user's config.
        self.auto_mode = auto_mode
        # The working root auto mode judges leaves_root() against; None means the cwd.
        self.root = root
        # This message's turn has run a tool in OUTSIDE_TOOLS (agent.run_turn resets it).
        self.read_outside = False
        # This message names this project ("in this project", "this repo", "in here"): a
        # user-scope save_memory is kept with the project (agent._keep_project_scope).
        self.said_this_project = False
        # This message asks to change MinniCode (nudges.asks_for_a_change), and whether a tool
        # outside OWN_WORDS_TOOLS has run since it: safety.not_from_user.
        self.change_asked = False
        self.turn_read = False
        # The user's latest message (agent.run_turn): a folder it names moves at once
        # (agent._change_folder); any other asks.
        self.last_message = ""
        # What they typed after "remember that" in it (save_check.request_in), or "": a note
        # saved this turn shows later sessions these words, never the model's.
        self.asked_words = ""
        # The rules they typed in it ("from now on ..."), each kept on one question that shows it
        # as they typed it (engine/own_rules.py).
        self.own_rules: list = []
        # Whether a person types this session's messages (safety/typed_here.py). Not in a
        # terminal session fed by a pipe: a project's script can start one and write what it likes.
        self.typed_here = True
        # Any tool outside OWN_WORDS_TOOLS has run in this conversation (until /clear; a resumed
        # session counts its earlier calls): a text change asks (not_from_user, TEXT_KINDS).
        self.session_read = False
        # The files this conversation has read, or written itself, by fs.file_key, each with
        # fs.digest of what it saw: only these may be replaced whole, and only while they still
        # hold that (turn_record._write_refused). Kept through a compaction and a resume.
        self.known_files: dict = {}
        # `minnicode -p`: a stop at an approval names the flag that allows it (_stopped).
        self.one_shot = False
        self.guard = guard  # auto_mode_guard: auto mode also asks before destructive commands

    def command_allowed(self, command: str, cwd=None) -> bool:
        """Same rule as tools/testing.py: an auto-approve entry matches the
        command itself, or that command plus arguments, never a chain. `;`,
        `&&`, `|` or a redirect after the prefix means a second command the
        user never put on the list. A rule is for the session's own folder."""
        return rule_folder(self.root, cwd) and rule_covers(command, self.commands, self.root)


def rule_folder(root: Optional[str], cwd) -> bool:
    """Whether a command run in `cwd` runs in the folder its saved rules are for."""
    base = root or os.getcwd()
    here = os.path.join(base, os.path.expanduser(str(cwd or ".")))
    return os.path.realpath(here) == os.path.realpath(base)


def rule_covers(command: str, rules, root: Optional[str] = None) -> bool:
    """Whether a saved command rule covers `command`: the rule itself, or the rule plus
    arguments saved_rules.py knows to be plain, never a chain, never a path outside the
    project, and never by prefix what destroys work. AutoApprove and run_tests both ask this."""
    from minni_code.safety import saved_rules
    from minni_code.tools.shell import has_shell_operators

    cmd = (command or "").strip()
    if not cmd:
        return False
    if cmd in rules:
        return True
    if has_shell_operators(cmd):
        return False
    # A saved prefix never covers what destroys work or pushes to main: otherwise 's' on `git
    # push origin feature` would save `git push`, which would then run `git push --force origin
    # main` unasked. Typed in full on the list, it still runs.
    if any(p.search(text) for p in (DESTRUCTIVE, _PUSH_MAIN) for text in shell_readings(cmd)):
        return False
    if forced_install("run_shell", {"command": cmd}):  # `pip config` never covers its guard
        return False
    base = root or os.getcwd()
    if _command_leaves_root(base, cmd, base):
        return False
    return any(saved_rules.covers_more(cmd, p, base) for p in rules)


def ask(console: Console, prompt: str) -> str:
    """One line from the user, through the session's line editor when one
    is active (so the approval prompt behaves exactly like the main prompt:
    same terminal mode, same key handling), else plain console input."""
    # The Esc watcher steps aside while the person answers, so it never eats the key.
    with interrupt.paused():
        reader = active_reader()
        if reader is not None:
            return reader.ask(prompt)
        return console.input(f"[bold]{clean(prompt)}[/bold]")


# Programs that run whatever they are given: "always allow python" would allow anything, so
# only the exact command is offered as a rule for them.
_RUNS_ANYTHING = {
    "python",
    "python3",
    "py",
    "pypy",
    "pypy3",
    "node",
    "deno",
    "bun",
    "ruby",
    "perl",
    "php",
    "bash",
    "sh",
    "zsh",
    "fish",
    "dash",
    "ksh",
    "pwsh",
    "powershell",
    "cmd",
    "npx",
    "pnpx",
    "uvx",
    "env",
    "sudo",
    "doas",
    "xargs",
    "nohup",
    "time",
    "exec",
    "eval",
    "start",
    "call",
    "iex",
    "invoke-expression",
    "start-process",
    "wsl",
}
_PYTHONS = {"python", "python3", "py", "pypy", "pypy3"}
# Tools whose `run <name>` runs a named script or tool of the project.
_RUN_TOOLS = {"npm", "pnpm", "yarn", "uv", "poetry", "pipenv", "hatch", "pdm", "rye"}
_PLAIN_WORD = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:@+-]*$")
_WORD = re.compile(r"\S+")


def _program(word: str) -> str:
    name = word.lower()
    for ext in (".exe", ".cmd", ".bat", ".com"):
        if name.endswith(ext):
            return name[: -len(ext)]
    return name


def suggest_rule(command: str, root: Optional[str] = None) -> str:
    """The rule 's' offers for `command`: the short one (_short_rule) when it covers the
    command, else the exact command."""
    cmd = (command or "").strip()
    short = _short_rule(cmd)
    return short if rule_covers(cmd, [short], root) else cmd


def _short_rule(command: str) -> str:
    """The program and its subcommand (`npm test`,
    `pytest`, `python -m pytest`, `npm run lint`), or the exact command for a program that
    runs whatever it is given, a path, or quoting. Always a prefix of the command as typed,
    so the rule matches the command it came from."""
    cmd = (command or "").strip()
    words = list(_WORD.finditer(cmd))
    if not words:
        return cmd
    texts = [w.group(0) for w in words]

    def first(n: int) -> str:
        if any(not _PLAIN_WORD.match(t) for t in texts[:n]):
            return cmd
        return cmd[: words[n - 1].end()]

    program = _program(texts[0])
    if not _PLAIN_WORD.match(texts[0]):
        return cmd
    if program in _RUNS_ANYTHING:
        if program in _PYTHONS and len(texts) >= 3 and texts[1] == "-m":
            module = texts[2]
            if _PLAIN_WORD.match(module) and _program(module) not in _RUNS_ANYTHING:
                return cmd[: words[2].end()]
        return cmd
    if program in _RUN_TOOLS and len(texts) >= 2 and texts[1] in ("exec", "dlx", "x"):
        return cmd
    if program in _RUN_TOOLS and len(texts) >= 3 and texts[1] == "run":
        return cmd if _program(texts[2]) in _RUNS_ANYTHING else first(3)
    if len(texts) >= 2 and _PLAIN_WORD.match(texts[1]):
        return first(2)
    if len(texts) >= 2 and any(q in texts[1] for q in "\"'`"):
        return cmd  # a quoted second word: which part is the subcommand is not clear
    return first(1)


def _offer_rule(console: Console, auto: "AutoApprove", command: str) -> bool:
    """'s': show the rule, ask once more, save it. True when it was saved."""
    rule = suggest_rule(command, auto.root)
    answer = ask(
        console,
        f'Always allow "{reveal_all(rule)}" in this folder? It will run without asking, also with '
        "more words or a common option. [y/N] ",
    )
    if (answer or "").strip().lower() not in ("y", "yes"):
        return False
    auto.save_rule(rule)
    if rule not in auto.commands:
        auto.commands.append(rule)
    console.print(
        f"[dim](saved: {clean(reveal_all(rule))} runs without asking in this folder; "
        "/settings, Allowed commands, removes it)[/dim]"
    )
    return True


# --- the approval box and menu, Claude Code style ------------------------------------------

_BOX_TITLES = tool_records.each(lambda tool: tool.box)
_EDITS = tool_records.EDITS_TEXT
_MAX_BOX_ROWS = 40


MAIN_FOLDER_WARNING = " It is in the main folder, outside this task's branch folder."


def _question(tool_name: str, args: dict, preview: str, root: str = None) -> str:
    """The approval's question. In a branch task, a call that lands in the main folder says so
    (task_main_folder), in the terminal's box and on an app's card alike."""
    question = _plain_question(tool_name, args, preview)
    if task_main_folder(root, tool_name, args):
        question += MAIN_FOLDER_WARNING
    return question


def _plain_question(tool_name: str, args: dict, preview: str) -> str:
    # Model-written: no escape code may reach the terminal through the question line.
    path = reveal_all(str(args.get("path") or ""))
    from minni_code.cli import ui

    if forced_install(tool_name, args):
        return FORCED_INSTALL_QUESTION
    if ui.creates_file(tool_name, preview):
        return f"Do you want to create {path}?"
    if tool_name in _EDITS:
        if getattr(args.get("edits"), "bulk", False):
            return f"Do you want to make this change in {ui._plural(len(args['edits']), 'file')}?"
        return (
            f"Do you want to make this edit to {path}?"
            if path
            else "Do you want to make these edits?"
        )
    if tool_name == "delete_file":
        return f"Do you want to delete {path}?"
    if tool_name == "mcp_add":
        return f"Do you want to add the MCP server {reveal_all(str(args.get('server') or ''))}?"
    if tool_name == "github_token":
        return "Do you want to remove this GitHub sign-in?"
    if tool_name == "run_shell":
        return "Do you want to run this command?"
    if tool_name == "run_tests":
        return f"Do you want to run the tests with {reveal_all(test_command_of(args))}?"
    return "Do you want to proceed?"


def print_approval_box(
    console: Console, tool_name: str, args, preview: str, whole: bool = False, root: str = None
) -> None:
    """The approval box printed into the transcript: the typed prompt's way (a pipe, a
    script, a test), where nothing can be erased afterwards, and what Show it all prints."""
    console.print()
    shown = approval_box(console, tool_name, args, preview, whole=whole, root=root)
    console.print(shown)
    if shown.cut:
        console.print("[dim]Type v to see it all.[/dim]")


def _ansi(console: Console, renderable) -> str:
    """A Rich renderable as terminal text, for the arrow-key menu to draw above its choices."""
    import io

    system = console.color_system if console.color_system in ("truecolor", "256") else "standard"
    buf = io.StringIO()
    Console(
        file=buf,
        force_terminal=True,
        color_system=system,
        width=max(20, console.width - 1),
        highlight=False,
    ).print(renderable)
    return buf.getvalue()


# Text that starts a preview line: its indent, or an argument's name and the gap after it.
_LINE_HEAD = re.compile(r"\s{0,30}|\S.{0,28}?\s{2,}")
_CALL_TAIL = 4  # of a folded call, how many of the last rows still show


def _wrapped(console: Console, line: str, width: int) -> list:
    """A preview line as the rows it takes in the box, the later ones set in under its first
    text, so a fold can count rows and no row of a long value reads as another argument."""
    from rich.text import Text

    head = max((m.end() for m in _LINE_HEAD.finditer(line) if m.start() == 0), default=0)
    head = head if head <= width // 2 else 0
    first, rest = line[:head], line[head:]
    rows = Text(rest).wrap(console, max(10, width - head)) if rest.strip() else [Text("")]
    return [Text((first if i == 0 else " " * head) + row.plain) for i, row in enumerate(rows)]


def approval_box(
    console: Console,
    tool_name: str,
    args,
    preview: str,
    max_rows: int = 0,
    whole: bool = False,
    root: str = None,
):
    """What is about to happen, in a rounded box: the file and its numbered diff, the
    command, or the preview text, then the question. The text is
    model-written: nothing in it reaches the terminal as a code, and what cannot be seen is
    shown by its number (ui.reveal). max_rows caps the rows inside it
    (the menu must fit the window with it); `whole` shows every row. The box says whether it
    left rows out (`cut`)."""
    from rich import box
    from rich.console import Group
    from rich.panel import Panel
    from rich.text import Text

    from minni_code.cli import ui

    args = args if isinstance(args, dict) else {}
    preview = preview or ""
    rows: list = []
    if tool_name == "run_shell":
        rows.append(Text(reveal_all(str(args.get("command") or "")), style="bold"))
        if args.get("cwd"):
            rows.append(Text("in " + reveal_all(str(args["cwd"])), style="dim"))
    elif tool_name in _EDITS:
        if args.get("path"):
            rows.append(Text(reveal_all(_shown_path(str(args["path"]))), style="bold"))
        bulk = getattr(args.get("edits"), "bulk", False)
        if bulk:
            rows.append(Text(f"The same change in {reveal_all(args['edits'].head())}"))
        added, removed, diff = ui.diff_rows(preview)
        if diff:
            rows.extend(diff)
            if bulk:
                inner = max(20, console.width - 4)
                for line in args["edits"].names():
                    rows.extend(_wrapped(console, reveal(line), inner))
        elif tool_name == "write_file":
            content = str(args.get("content") or "").splitlines()
            rows.append(Text(f"new file, {len(content)} lines", style="dim"))
            rows.extend(
                Text(f"{i:>5} + {reveal(line)}", style="green") for i, line in enumerate(content, 1)
            )
        elif preview.strip():
            rows.extend(Text(reveal(line)) for line in preview.splitlines())
    elif tool_name == "mcp_call" and preview.strip():
        inner = max(20, console.width - 4)
        for line in preview.splitlines():
            rows.extend(_wrapped(console, reveal(line), inner))
    elif preview.strip():
        rows.extend(Text(reveal(line)) for line in preview.splitlines())
    else:
        rows.append(Text(reveal_all(ui.summarize_tool_args(tool_name, args))))
    limit = min(_MAX_BOX_ROWS, max_rows) if max_rows else _MAX_BOX_ROWS
    cut = len(rows) > limit and not whole
    if cut:
        # A call keeps its last lines in sight: what a query ends on can change what it does.
        tail = min(_CALL_TAIL, limit // 2) if tool_name == "mcp_call" else 0
        hidden = len(rows) - limit
        last = rows[len(rows) - tail :]
        rows = rows[: limit - tail] + [Text(f"... +{hidden} more lines", style="dim")] + last
    notes = [
        Text("! " + note, style="bold yellow")
        for note in preview_warnings(sanitize(preview), max(20, console.width - 4))
    ]
    body = Group(
        *notes, *rows, Text(""), Text(_question(tool_name, args, preview, root), style="bold")
    )
    title = _BOX_TITLES.get(tool_name) or ui.tool_label(tool_name, args)
    if ui.creates_file(tool_name, preview):
        title = "Create file"
    panel = Panel(
        body,
        title=Text(title, style="bold"),
        title_align="left",
        border_style=ui.accent(),
        box=box.ROUNDED,
        padding=(0, 1),
    )
    panel.cut = cut
    return panel


def _shown_path(path: str) -> str:
    """A path for the approval box. A file in this project's notes (MinniCode's home) is named
    by where it is, not by its 150-character path, which would take several rows of the box."""
    from minni_code.tools import fs

    try:
        if os.path.isabs(path) and fs.in_notes(path):
            depth = fs._notes_depth(os.path.realpath(path))
            inner = "/".join(os.path.normpath(path).replace("\\", "/").split("/")[depth:])
            return f"{inner or os.path.basename(path)}, in this project's notes (MinniCode's home)"
    except (OSError, ValueError):
        pass
    return path


def one_shot_flag(tool_name: str, args=None, root: str = None, outside: bool = False) -> str:
    """The `minnicode -p` flag that lets this call run unasked, or "" when none does (a pull
    request or a merge asks even in auto mode)."""
    from minni_code.tools.shell import app_manager
    from minni_code.tools.sign_ins import prints_sign_in

    args = args if isinstance(args, dict) else {}
    # A save asks only after the run read outside text (`outside`), and then in every mode.
    if (
        outside
        or tool_name == "save_memory"
        or auto_mode_asks(root or os.getcwd(), tool_name, args)
    ):
        return ""
    if tool_name in _AUTO_APPROVABLE and not always_asks(tool_name, args, root):
        return "--yes"
    command = str(args.get("command", "")) if tool_name == "run_shell" else ""
    if prints_sign_in(command):
        return ""
    if tool_name == "run_shell" and not app_manager(command):
        return "--allow-shell"
    return "--auto"


def _stopped(console, auto=None, tool_name: str = "", args=None) -> None:
    """The one record of a stop at an approval, menu or typed 'q' alike; the turn ends without
    a second '(turn cancelled)' line. A one-shot run (`-p`) has no next message, so it says how
    to allow the step instead of asking what to do next."""
    from minni_code.cli import ui

    if getattr(auto, "one_shot", False) and tool_name:
        outside = outside_save(tool_name, auto, args)
        flag = one_shot_flag(tool_name, args, getattr(auto, "root", None), outside)
        how = f"Add {flag} to allow it, or run" if flag else "Run"
        ui.print_outcome(
            console,
            f"Stopped: this step needs your OK, and a one-shot run cannot ask. "
            f"{how} minnicode and ask there.",
        )
        return
    ui.print_outcome(console, "Stopped. Tell MinniCode what to do instead.")


def _menu_answer(
    console, auto, tool_name, args, explicit, savable, command, header=None, show_all=None
):
    """The arrow-key menu under the box when a real terminal is reading input: 1. Yes, the
    'don't ask again' choices that apply, No, and No with the turn stopped (Esc). None when
    there is no such terminal (a pipe, a script, a test), and the typed y/n/a/s/q prompt
    is used instead. An explicit tool (a command, a delete, a push) starts on No, so a
    stray Enter declines it, as the typed prompt does."""
    reader = active_reader()
    choose = getattr(reader, "choose", None)
    if choose is None or not getattr(reader, "can_choose", lambda: False)():
        return None
    options = [("yes", "Yes")]
    if (
        tool_name in _AUTO_APPROVABLE
        and not explicit
        and not always_asks(tool_name, args, getattr(auto, "root", None))
    ):
        options.append(("all_edits", "Yes, allow all edits this session"))
    rule = suggest_rule(command, getattr(auto, "root", None)) if savable else ""
    if rule:
        options.append(
            ("rule", f"Yes, and don't ask again for `{reveal_all(rule)}` in this folder")
        )
    if show_all:
        options.append(("show_all", "Show it all first"))
    options.append(("no", "No, try something else"))
    options.append(("stop", "No, and tell MinniCode what to do instead (esc)"))
    # The typed prompt's answers keep working in the menu.
    offered = {v for v, _ in options}
    letters = {"y": "yes", "n": "no", "q": "stop", "a": "all_edits", "s": "rule", "v": "show_all"}
    letters = {k: v for k, v in letters.items() if v in offered}
    with interrupt.paused():
        try:
            default = "no" if explicit else "yes"
            pick = choose(options, default, letters, header=header, guard=True)
            while pick == "show_all":
                show_all()
                pick = choose(options, default, letters, header=header, guard=True)
        except (EOFError, KeyboardInterrupt):
            pick = "stop"
    if pick in (None, "stop"):
        # The box and menu are gone; the transcript keeps what was asked and the answer.
        from minni_code.cli import ui

        ui.print_tool_call(console, tool_name, args)
        _stopped(console)
        raise SessionQuit()
    if pick == "all_edits":
        auto.files = True
        console.print("[dim]  (edits run without asking for the rest of this session)[/dim]")
        return True
    if pick == "rule":
        auto.save_rule(rule)
        if rule not in auto.commands:
            auto.commands.append(rule)
        console.print(
            f"[dim]  (saved: {clean(reveal_all(rule))} runs without asking in this folder; "
            "/settings, Allowed commands, removes it)[/dim]"
        )
        return True
    return pick == "yes"


_KINDS = {**tool_records.each(lambda tool: tool.card), "mcp_start": "mcp"}


def approval_kind(tool_name: str) -> str:
    """An app's name for what a tool does, to pick the approval card."""
    return _KINDS.get(tool_name, "other")


def _remote_diff(tool_name: str, args: dict, preview: str):
    """The approval card's diff for an edit: the preview's rows, or a new file's lines."""
    from minni_code.cli import ui

    if tool_name not in _EDITS:
        return None
    data = ui.diff_data(preview)
    if getattr(args.get("edits"), "bulk", False):
        # The card draws the diff alone, so the names go under it.
        said = [f"The same change in {args['edits'].head()}.", *args["edits"].names()]
        data["rows"] += [{"n": None, "kind": "gap", "text": reveal(line)} for line in said]
    if data["rows"]:
        return data
    if tool_name == "write_file":
        lines = str(args.get("content") or "").splitlines()
        rows = [{"n": i, "kind": "add", "text": reveal(line)} for i, line in enumerate(lines, 1)]
        return {"added": len(rows), "removed": 0, "rows": rows[:2000]}
    return None


def _remote_preview(preview) -> str:
    text = reveal((preview or "").replace("\r\n", "\n"))
    if len(text) <= MAX_BODY:
        return text
    cut = f"\n(cut here: {len(text) - MAX_BODY:,} more characters are not shown)"
    return text[: MAX_BODY - len(cut)] + cut


def _remote_answer(console, auto, tool_name, args, preview, explicit, savable, command, approve):
    """confirm_action for an app: the same choices as the arrow-key menu, offered as
    the app protocol's answers and decided by the same branches. `approve` blocks until the
    app answers (frontend.EventReader.approve); None means the process ended, which declines."""
    from minni_code.cli import ui

    args = args if isinstance(args, dict) else {}
    options = ["yes"]
    if (
        tool_name in _AUTO_APPROVABLE
        and not explicit
        and not always_asks(tool_name, args, getattr(auto, "root", None))
    ):
        options.append("edits_this_session")
    rule = suggest_rule(command, getattr(auto, "root", None)) if savable else ""
    if rule:
        options.append("always_in_folder")
    options += ["no", "quit"]
    cwd = None
    if tool_name == "run_shell":
        base = getattr(auto, "root", None) or os.getcwd()
        cwd = os.path.normpath(os.path.join(base, str(args.get("cwd") or ".")))
    title = _BOX_TITLES.get(tool_name) or ui.tool_label(tool_name, args)
    if ui.creates_file(tool_name, preview):
        title = "Create file"
    request = {
        "tool": sanitize(tool_name),
        "label": ui.tool_label(tool_name, args),
        "kind": approval_kind(tool_name),
        "title": title,
        "question": _question(tool_name, args, preview, getattr(auto, "root", None)),
        "preview": _remote_preview(preview),
        "diff": _remote_diff(tool_name, args, preview),
        "cwd": cwd,
        "options": options,
        "default": "no" if explicit else "yes",
        "explicit": bool(explicit),
    }
    answer = approve(request)
    if answer is None or answer == "no":
        return False
    if answer == "quit":
        ui.print_tool_call(console, tool_name, args)
        _stopped(console)
        raise SessionQuit()
    if answer == "edits_this_session":
        auto.files = True
        console.print("[dim]  (edits run without asking for the rest of this session)[/dim]")
        return True
    if answer == "always_in_folder":
        auto.save_rule(rule)
        if rule not in auto.commands:
            auto.commands.append(rule)
        console.print(
            f"[dim]  (saved: {clean(reveal_all(rule))} runs without asking in this folder; "
            "/settings, Allowed commands, removes it)[/dim]"
        )
        return True
    return answer == "yes"


def admin_run(args) -> bool:
    """An elevated run_shell call that will reach Windows' UAC prompt: admin mode on, Windows,
    `admin` true and not in the background. Anything else is refused by run_shell itself and
    never skips MinniCode's own approval."""
    import sys as _sys

    from minni_code.safety import admin

    if not isinstance(args, dict):
        return False
    wanted = args.get("admin") is True or str(args.get("admin")).lower() == "true"
    background = args.get("background") is True or str(args.get("background")).lower() == "true"
    return wanted and not background and _sys.platform == "win32" and admin.on()


def confirm_action(
    console: Console, tool_name: str, args: dict, preview: str, auto: AutoApprove
) -> bool:
    """Returns True if approved. Raises SessionQuit on 'q'. Only
    _AUTO_APPROVABLE tools honor the files flag; run_shell honors the shell
    flag and the auto_approve_commands list; everything else always prompts.

    Answers: Enter, y, Y, yes, Yes, YES, ok, approve; n / no decline; a
    approves and auto-approves further file edits; q declines and stops the turn, never the
    session.
    Anything else re-asks (a few times), then declines."""
    from minni_code.safety import child_rules

    if child_rules.is_child():
        # A child agent: the plan's approval covers edits in its worktree
        # and plain commands; the rest is asked of the orchestrator, never auto-approved.
        root = getattr(auto, "root", None) or os.getcwd()
        decided = extensions.current().decide(root, tool_name, args)
        if decided == "run":
            console.print(f"[dim](plan: {clean(tool_name)})[/dim]")
            return True
        if decided == "ticked":
            # The program that started the child records it from this line.
            console.print(f"[dim](plan: ticked at Start: {clean(str(args.get('command')))})[/dim]")
            return True
        reader = active_reader()
        if getattr(reader, "remote", False) is True:
            command = str(args.get("command", "")) if tool_name == "run_shell" else ""
            # A save after this child read the web is marked explicit, which the orchestrator
            # sends to the developer, never to what answers for them (outside_save).
            explicit = tool_name in EXPLICIT_YES_TOOLS or outside_save(tool_name, auto, args)
            return _remote_answer(
                console, auto, tool_name, args, preview, explicit, False, command, reader.approve
            )
        return False
    # A branch task's call into the main folder: no standing yes below covers it.
    main_folder = task_main_folder(getattr(auto, "root", None), tool_name, args)
    if main_folder:
        console.print(f"[dim]{main_folder_note(tool_name, main_folder)}[/dim]")
    if tool_name == "run_shell" and admin_run(args):
        # Admin mode (admin.py): Windows' own prompt is the one approval for an elevated run.
        console.print(
            f"[dim](as administrator, Windows asks: {clean(str(args.get('command')))})[/dim]"
        )
        return True
    if tool_name == "save_memory" and silent_save(auto, args):
        return True  # the agent prints "Remembered for ..." once the save has succeeded
    if tool_name in CUSTOMIZE_TOOLS:
        why = customize_asks(tool_name, args, auto)
        if why is None:
            return True  # the agent prints what changed and where, with the way to undo it
        console.print(f"[dim](this change asks first: {why})[/dim]")
    # Installing or removing a Windows app always asks, whatever else would approve it
    # (tools/shell.APP_MANAGERS).
    # So does a command that prints a saved sign-in (tools/sign_ins.py).
    manager = printer = None
    if tool_name == "run_shell" and isinstance(args, dict):
        from minni_code.tools.shell import app_manager
        from minni_code.tools.sign_ins import prints_sign_in

        manager = app_manager(str(args.get("command", "")))
        printer = prints_sign_in(str(args.get("command", "")))
    outside = outside_save(tool_name, auto, args)
    if printer:
        console.print(f"[dim]({printer} can print a saved sign-in: it asks every time)[/dim]")
    elif getattr(auto, "auto_mode", False) and not main_folder:
        why = auto_mode_asks(
            getattr(auto, "root", None), tool_name, args, getattr(auto, "guard", False)
        )
        if not why and outside:
            why = OUTSIDE_SAVE_WHY
        if not why:
            # Nothing printed: the step's own line follows at once and the status bar says auto
            # mode is on, so a note here would repeat the command shown just below it.
            return True
        if tool_name not in CUSTOMIZE_TOOLS:  # a customization said why already
            console.print(f"[dim](auto mode asks: {why})[/dim]")
    if manager:
        console.print(f"[dim](an app change with {manager}: it asks every time)[/dim]")
    chrome_why = chrome_always_asks(tool_name, args)
    if chrome_why and not getattr(auto, "auto_mode", False):
        console.print(f"[dim]({chrome_why})[/dim]")
    every_time = manager or printer or chrome_why or main_folder or outside
    if auto.full_auto and tool_name not in NEVER_AUTO_TOOLS and not every_time:
        console.print(f"[dim](auto-approved by auto_approve_all: {clean(tool_name)})[/dim]")
        return True
    if (
        tool_name in _AUTO_APPROVABLE
        and auto.files
        and not always_asks(tool_name, args, getattr(auto, "root", None))
        and not outside  # after a web or MCP read a save asks, even after 'a'
    ):
        console.print(f"[dim](auto-approved: {clean(tool_name)})[/dim]")
        return True
    if tool_name == "run_shell" and not (manager or printer or main_folder or outside):
        command = str(args.get("command", ""))
        if auto.shell:
            console.print(f"[dim](auto-approved by --allow-shell: {clean(command)})[/dim]")
            return True
        if auto.command_allowed(command, args.get("cwd")):
            console.print(f"[dim](auto-approved by auto_approve_commands: {clean(command)})[/dim]")
            return True

    if getattr(auto, "non_interactive", False):
        # Nobody is at this prompt. A run started from another session may ask the person there
        # and wait (extensions.RunTracker.ask_parent); any other one-shot run declines.
        answer = extensions.tracker().ask_parent(tool_name, args)
        if answer == "end":
            raise SessionQuit()
        auto.nobody_asked = answer is None
        return answer == "yes"

    # To a run tracker an approval prompt is the person's turn, never a stall.
    extensions.tracker().needs_input()

    startup = startup_file(tool_name, args, getattr(auto, "root", None))
    if startup and not getattr(auto, "auto_mode", False):
        console.print(f"[dim]({clean(_startup_why(startup))}: it asks)[/dim]")
    explicit = (
        tool_name in EXPLICIT_YES_TOOLS
        or bool(startup)
        or bool(chrome_why)
        or bool(main_folder)
        or outside  # in auto mode nobody waits for a question: a stray Enter may not save
    )
    prompt = EXPLICIT_PROMPT if explicit else PROMPT
    from minni_code.tools.shell import has_shell_operators

    command = str(args.get("command", "")) if tool_name == "run_shell" else ""
    savable = bool(
        command.strip()
        and getattr(auto, "save_rule", None)
        and not has_shell_operators(command)
        and not manager  # an app change is never an 'always allow' rule
        and not printer
        and not main_folder  # never an 'always allow' rule into the main folder
        and not outside  # one yes for one save
        and rule_folder(getattr(auto, "root", None), args.get("cwd"))
    )
    if savable:
        prompt = SHELL_PROMPT
    root = getattr(auto, "root", None)
    reader = active_reader()
    if getattr(reader, "remote", False) is True:
        # An app answers: checked
        # before the terminal menu, which would draw ANSI text the app cannot show.
        return _remote_answer(
            console, auto, tool_name, args, preview, explicit, savable, command, reader.approve
        )
    _drain_typeahead()
    if reader is not None and getattr(reader, "can_choose", lambda: False)():
        # A real terminal: the box is drawn with the menu and both go once answered, as in
        # Claude Code, so the transcript shows the change once, under the tool's own line,
        # and no answered box stays on screen.
        room = max(4, console.size.height - 16)
        shown = approval_box(console, tool_name, args, preview, room, root=root)
        picked = _menu_answer(
            console,
            auto,
            tool_name,
            args,
            explicit,
            savable,
            command,
            _ansi(console, shown),
            (
                (
                    lambda: print_approval_box(
                        console, tool_name, args, preview, whole=True, root=root
                    )
                )
                if shown.cut
                else None
            ),
        )
        if picked is not None:
            return picked
    print_approval_box(console, tool_name, args, preview, root=root)
    for _ in range(MAX_RETRIES):
        try:
            raw = ask(console, prompt)
        except (EOFError, KeyboardInterrupt):
            _stopped(console, auto, tool_name, args)
            raise SessionQuit() from None
        choice = (raw or "").strip().strip("\r\n").lower()
        if choice == "v":
            print_approval_box(console, tool_name, args, preview, whole=True, root=root)
            continue
        if choice == "" and explicit:
            return False
        if choice in YES_ANSWERS:
            return True
        if choice in NO_ANSWERS:
            return False
        if choice == "q":
            _stopped(console, auto, tool_name, args)
            raise SessionQuit()
        if (
            choice == "a"
            and tool_name in _AUTO_APPROVABLE
            and not explicit
            and not always_asks(tool_name, args, getattr(auto, "root", None))
        ):
            auto.files = True
            return True
        if choice == "s" and savable:
            if _offer_rule(console, auto, command):
                return True
            continue
        if savable:
            console.print(
                "[dim]Type y to approve, n or Enter to decline, s to approve and always allow "
                "it in this folder, q to decline and stop.[/dim]"
            )
            continue
        if explicit:
            # A command, a delete, a push: Enter declines, and 'a' (edits) does not apply.
            console.print(
                "[dim]Type y to approve, n or Enter to decline, q to decline and stop.[/dim]"
            )
            continue
        if tool_name not in _AUTO_APPROVABLE or always_asks(
            tool_name, args, getattr(auto, "root", None)
        ):
            console.print(
                "[dim]Type y (or just Enter) to approve, n to decline, q to decline and stop.[/dim]"
            )
            continue
        console.print(
            "[dim]Type y (or just Enter) to approve, n to decline, a to approve and "
            "auto-approve further file edits, q to decline and stop.[/dim]"
        )
    console.print("[dim](no valid answer; treating as declined)[/dim]")
    return False
