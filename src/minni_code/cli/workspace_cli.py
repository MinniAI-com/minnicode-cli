"""`minnicode new`, `import`, `list`, `remove`, and where the terminal works: the folder it is
typed in, sharing its git repo's memory (MinniCode Desktop works in the workspace instead)."""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path
from typing import Optional

from minni_code import workspace
from minni_code.workspace import WorkspaceError

COMMANDS = ("new", "import", "list", "remove", "workspace")
PICK_HELP = (
    "Type a project's number to open it, n <name> for a new one, i <folder or git url> to "
    "bring one in, or q to quit"
)


def _show(ws: Path) -> list[workspace.Project]:
    found = workspace.projects(ws)
    print(f"MinniCode workspace: {ws}")
    if not found:
        print("  No projects yet.")
    for i, project in enumerate(found, 1):
        print(f"  {i}. {project.name}")
    return found


def _hint(ws: Path) -> None:
    here = Path.cwd()
    if (here / ".git").exists() and workspace.project_for(str(here), ws) is None:
        # The terminal works in any folder; importing is for Desktop's list.
        print("This list is MinniCode Desktop's. To work in this folder, type minnicode here.")
        print(f'To add it to the list: minnicode import "{here}"')


def _confirm(question: str, default: bool = True) -> bool:
    try:
        answer = input(f"{question} {'[Y/n]' if default else '[y/N]'} ").strip().lower()
    except EOFError:
        return False
    return answer in ("y", "yes") or (default and answer == "")


def _import(target: str, name: str = "", assume_yes: bool = False) -> Optional[Path]:
    if workspace.is_url(target):
        root, note = workspace.import_url(target, name)
        print(f"Cloned into {root} ({note}).")
        return root
    source = Path(target).expanduser().resolve()
    # Checked before the question, so a missing folder is never asked about.
    workspace._check_source(source, workspace.path())
    if not assume_yes and not _confirm(f"Move {source} into {workspace.path()}?"):
        print("Nothing was moved.")
        return None
    root, how, note = workspace.import_folder(str(source), name)
    print(f"{how.capitalize()} to {root} ({note}).")
    if how == "copied":
        print(f"The original is still at {source}; MinniCode works on the copy.")
    return root


def run(argv: list[str]) -> "int | Path":
    """One of COMMANDS. Returns an exit code, or the project to open."""
    parser = argparse.ArgumentParser(prog="minnicode")
    sub = parser.add_subparsers(dest="command", required=True)
    make = sub.add_parser("new", help="Start a project in the workspace")
    make.add_argument("name")
    bring = sub.add_parser("import", help="Move a folder or clone a repository into the workspace")
    bring.add_argument("source", help="A folder, or a git address")
    bring.add_argument("--name", default="", help="The project's name in the workspace")
    bring.add_argument("--yes", action="store_true", help="Move the folder without asking")
    sub.add_parser("list", help="The workspace's projects")
    drop = sub.add_parser("remove", help="Take a project off the list; its files are kept")
    drop.add_argument("name")
    pick = sub.add_parser("workspace", help="Show the workspace, or make another folder it")
    pick.add_argument("folder", nargs="?", default="", help="Any folder of yours, such as C:/Apps")
    pick.add_argument(
        "--anyway",
        action="store_true",
        help="Use the folder even though it is in a git repo (MinniCode warns about that)",
    )
    args = parser.parse_args(argv)
    if args.command == "workspace":
        return _choose(args.folder, args.anyway)
    try:
        ws, _ = workspace.ensure()
        if args.command == "list":
            _show(ws)
            _hint(ws)
            return 0
        if args.command == "remove":
            kept = workspace.remove(args.name)
            print(f"Removed from the list. Its files are still in {kept}.")
            return 0
        if args.command == "new":
            root = workspace.new(args.name)
            print(f"Created {root}.")
        else:
            root = _import(args.source, args.name, args.yes)
            if root is None:
                return 1
    except WorkspaceError as e:
        print(str(e), file=sys.stderr)
        if args.command == "new" and workspace.find(args.name, workspace.path()) is not None:
            # A second `minnicode new <name>` gets a way on, not only "already exists".
            print(f"To open it: minnicode {args.name}", file=sys.stderr)
        return 2
    return root if sys.stdin.isatty() else 0


PAST_HEAD = "Workspaces you used before, with MinniCode's files still in them:"
PAST_HOW = (
    "To remove MinniCode's files from one, use MinniCode Desktop's Settings > Workspace, or "
    "delete its .minni_code folder yourself. Your own files there stay either way."
)


def _show_past() -> None:
    """The workspaces left behind that still hold a `.minni_code`. The terminal removes nothing:
    it has no Recycle Bin to send one to (Desktop's main process does that)."""
    try:
        found = workspace.past()
    except OSError:
        return
    if not found:
        return
    print(PAST_HEAD)
    for past in found:
        print(f"  {past.home}")
    print(PAST_HOW)


def _choose(folder: str, anyway: bool = False) -> int:
    """`minnicode workspace [folder]`: every repo in the folder becomes a project where it is.
    A folder in a git repo is warned about, and goes ahead only on a yes or `--anyway`."""
    if not folder:
        print(f"MinniCode workspace: {workspace.path()}")
        print("To use the folder your repos are in instead: minnicode workspace <folder>")
        _show_past()
        return 0
    try:
        chosen, note = workspace.choose(folder)
    except WorkspaceError as e:
        print(str(e), file=sys.stderr)
        if e.suggest is not None:
            print(f'Try: minnicode workspace "{e.suggest}"', file=sys.stderr)
        if e.confirm is None:
            return 2
        if not anyway:
            if not sys.stdin.isatty():
                print(
                    f'To use it anyway: minnicode workspace "{e.confirm}" --anyway',
                    file=sys.stderr,
                )
                return 2
            if not _confirm("Use it anyway?", default=False):
                print("The workspace stays as it was.")
                return 1
        try:
            chosen, note = workspace.choose(str(e.confirm), anyway=True)
        except WorkspaceError as again:
            print(str(again), file=sys.stderr)
            return 2
    if note == workspace.ALREADY:
        print(note)
        return 0
    print(f"The workspace is now {chosen}. Each git repo in it is a project, where it is.")
    if note:
        print(note)
    print("Run minnicode again.")
    return 0


def _pick(ws: Path) -> Optional[Path]:
    """The workspace list, in a terminal. Returns the project to open, or None to leave."""
    while True:
        found = _show(ws)
        _hint(ws)
        try:
            answer = input(f"{PICK_HELP}: ").strip()
        except EOFError:
            return None
        if answer.lower() in ("q", "quit", "exit"):
            return None
        if answer.isdigit() and 1 <= int(answer) <= len(found):
            return found[int(answer) - 1].path
        word, _, rest = answer.partition(" ")
        try:
            if word.lower() == "n" and rest.strip():
                return workspace.new(rest.strip())
            if word.lower() == "i" and rest.strip():
                root = _import(rest.strip())
                if root is not None:
                    return root
                continue
        except WorkspaceError as e:
            print(str(e))
            continue
        print(PICK_HELP)


# In the old home: the person answered no to the move, so it is not asked again.
MOVE_DECLINED = "home_move_declined"


def _move_old_home(interactive: bool, ws: Path) -> None:
    """Keys, sessions and memory come along once, if the person says yes. The home is read when
    MinniCode loads, so a move ends this run. Asked only in the workspace folder itself (where
    the Setup's icons open a terminal), never where the terminal pops in, Enter answers no, and
    a no is kept, so a stray Enter never moves keys and sessions. The old home stays in use until it
    is moved (workspace.home_dir)."""
    legacy = workspace.legacy_home()
    target = ws / workspace.HOME_NAME
    if not legacy.is_dir() or target.is_dir() or not interactive:
        return
    if not workspace.is_workspace_itself(os.getcwd(), ws) or (legacy / MOVE_DECLINED).exists():
        return
    question = f"Move MinniCode's settings, keys and sessions from {legacy} to {target}?"
    if not _confirm(question, default=False):
        try:
            (legacy / MOVE_DECLINED).write_text(
                "Delete this file to be asked again about moving this folder.\n", encoding="utf-8"
            )
        except OSError:
            pass
        print(f"Kept {legacy}. MinniCode will not ask again.")
        return
    how = workspace.move_legacy_home()
    if how:
        print(f"{how.capitalize()} to {target}. Run minnicode again.")
        sys.exit(0)
    print(f"Could not move {legacy} (another MinniCode may be running); it stays in use.")


def repo_top(folder: str) -> Optional[str]:
    """The top of the git repo holding `folder` (itself included), or None. A repo whose top
    is a folder MinniCode never works in (a drive root, the profile folder) is not one."""
    from minni_code.tools.fs import root_is_allowed

    here = os.path.realpath(folder)
    while True:
        if os.path.exists(os.path.join(here, ".git")):
            return here if root_is_allowed(here) else None
        parent = os.path.dirname(here)
        if parent == here:
            return None
        here = parent


# Every first word `minnicode` takes besides a project's name (__main__._main).
SUBCOMMANDS = (
    "update",
    "uninstall",
    "login",
    "logout",
    "account",
    "diagnose",
    "report",
    "mcp",
    *COMMANDS,
)


def _unknown(name: str, ws: Path) -> str:
    """What `minnicode <word>` says when the word is no project. A task typed after the command
    (as Claude Code takes one) and a mistyped command each get their own answer; only a real
    project name gets the workspace's list (so `minnicode updte` and `minnicode "fix the test"`
    do not say "No project named ..." under a list of projects)."""
    why = _not_a_name(name)
    if why:
        return why
    _show(ws)
    # The message ends with a next step.
    return f"No project named '{name}' in {ws}. To start it: minnicode new {name}"


def _not_a_name(name: str) -> Optional[str]:
    """A task, a call for help or a mistyped command, typed where a project name goes."""
    import difflib

    if any(ch.isspace() for ch in name.strip()):
        return (
            "MinniCode takes a task once it starts: run minnicode, then type it. For one task "
            f'without a session: minnicode -p "{name.strip()}"'
        )
    if name.lower() in ("help", "h", "?"):
        return "minnicode --help lists the options and commands."
    close = difflib.get_close_matches(name.lower(), SUBCOMMANDS, n=1, cutoff=0.75)
    if close:
        return f"No command '{name}'. Did you mean: minnicode {close[0]}"
    return None


def enter(name: str, one_shot: bool) -> None:
    """The terminal works in the folder it was typed in. The workspace is still made, as the
    place MinniCode's home lives (an old home is offered the move only in the workspace folder
    itself, _move_old_home), but the terminal is not sent into it. Only `minnicode <name>`
    opens a workspace project by name, and only typed in the workspace folder itself does it
    offer the list. A rig or a fleet child is left alone
    (workspace.exempt)."""
    if workspace.exempt():
        child = any(os.environ.get(n) for n in ("MINNI_FLEET_CHILD", "MINNI_RUN_PARENT"))
        if name and not child:
            # No workspace to look the name up in (MINNI_CODE_HOME set: a portable copy, a
            # rig): refused, rather than ignoring the word and opening a session (e.g.
            # `minnicode updte`).
            raise SystemExit(
                _not_a_name(name)
                or f"No command '{name}'. Run minnicode in the project's folder to work there."
            )
        return
    interactive = not one_shot and sys.stdin.isatty()
    try:
        ws, fell_back = workspace.ensure()
    except WorkspaceError as e:
        raise SystemExit(str(e)) from e
    if fell_back:
        print(f"The workspace is {ws}. Run minnicode again.")
        sys.exit(0)
    _move_old_home(interactive, ws)
    project = None
    if name:
        found = workspace.find(name, ws)
        if found is None:
            raise SystemExit(_unknown(name, ws))
        project = found.path
    elif not workspace.is_workspace_itself(os.getcwd(), ws):
        # The folder typed in is where it works; a repo's subfolders share the repo top's memory
        # (config.load_config, fs.project_top).
        here = workspace.project_for(repo_top(os.getcwd()) or os.getcwd(), ws)
        if here is not None:
            workspace.touch(here, ws)  # a workspace project still shows in Desktop's Recent
        return  # here: config.load_config refuses a drive root or a system folder itself
    if project is None:
        if one_shot:
            _show(ws)
            raise SystemExit("-p needs a project: run it inside one, or pass --project <name>.")
        if not interactive:
            _show(ws)
            _hint(ws)
            sys.exit(0)
        project = _pick(ws)
        if project is None:
            sys.exit(0)
    os.chdir(project)
    workspace.touch(project, ws)


# --- a start in a folder MinniCode never works in ------------------------------------------

FOLDER_ROWS = 8
FOLDER_HELP = "Type a number, a folder's path, n <name> for a new project, or q to quit"


def leave_refused_folder(one_shot: bool) -> None:
    """`minnicode` typed where it never works (a new terminal opens in the home folder): in a
    terminal, ask which folder to work in and go there, instead of ending at the refusal.
    The refused folder stays refused; a pipe or -p gets
    load_config's message."""
    from minni_code.tools.fs import root_is_allowed

    if one_shot or not (sys.stdin.isatty() and sys.stdout.isatty()):
        return
    if os.environ.get("MINNI_FLEET_CHILD") or os.environ.get("MINNI_RUN_PARENT"):
        return
    here = os.path.realpath(os.getcwd())
    if root_is_allowed(here):
        return
    try:
        folder = _ask_folder(here)
    except (EOFError, KeyboardInterrupt):
        print()
        folder = None
    if folder is None:
        sys.exit(0)
    os.chdir(folder)


def _known_folders() -> list[str]:
    """Where the user worked before, newest first, then the workspace's projects: folders that
    are still there and that MinniCode may work in."""
    from minni_code.engine import sessions
    from minni_code.tools.fs import root_is_allowed

    roots = [e.get("root") for e in sessions.list_sessions(limit=sessions.MAX_SESSIONS_KEPT)]
    if not workspace.exempt():
        try:
            roots += [str(p.path) for p in workspace.projects(workspace.path())]
        except (WorkspaceError, OSError):
            pass  # the list is only a help: typing a path always works
    found: dict[str, str] = {}
    for root in roots:
        if isinstance(root, str) and root and os.path.isdir(root) and root_is_allowed(root):
            found.setdefault(os.path.normcase(os.path.realpath(root)), root)
    return list(found.values())[:FOLDER_ROWS]


def _ask_folder(here: str) -> Optional[str]:
    from minni_code.cli import ui
    from minni_code.tools.fs import refused_root_message, root_is_allowed

    known = _known_folders()
    print(f"MinniCode works inside one project folder, and {ui.sanitize(here)} is not one.")
    print("Which folder do you want to work in?")
    for n, root in enumerate(known, 1):
        print(f"  {n}. {ui.sanitize(root)}")
    while True:
        answer = input(f"{FOLDER_HELP}: ").strip().strip("\"'").strip()
        if answer.lower() in ("q", "quit", "exit"):
            return None
        if not answer:
            continue
        if answer.isdigit() and 1 <= int(answer) <= len(known):
            return known[int(answer) - 1]
        word, _, rest = answer.partition(" ")
        if word.lower() == "n" and rest.strip():
            if workspace.exempt():
                print("No workspace to make it in here. Type the path of a folder instead.")
                continue
            try:
                made = workspace.new(rest.strip())
            except (WorkspaceError, OSError) as e:
                print(str(e))
                continue
            print(f"Created {made}.")
            return str(made)
        folder = os.path.realpath(os.path.join(here, os.path.expanduser(answer)))
        if not os.path.isdir(folder):
            print(f"There is no folder {ui.sanitize(folder)}.")
        elif not root_is_allowed(folder):
            print(refused_root_message(folder))
        elif not workspace.exempt() and workspace.is_workspace_itself(folder, workspace.path()):
            print("That folder holds your projects. Pick one of them, or n <name> for a new one.")
        else:
            return folder
