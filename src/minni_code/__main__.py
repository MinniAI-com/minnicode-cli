import argparse
import os
import sys
from typing import Optional

# crashreport loads with the module, not in main(): `minnicode update` swaps a frozen exe, and
# a module first imported after that is read from the new file
# (tests/install/test_update_no_import_after_swap.py).
from minni_code import VERSION_LONG
from minni_code.core import crashreport

# The agent, its settings and sessions load only once a session will run (_main): imported
# here, `minnicode --version` and `--help` would take about a second, nearly all of it this
# import (bare Python starts in about 50 ms).
_LAZY = {
    "config_module": ("minni_code.core.config", None),
    "sessions": ("minni_code.engine.sessions", None),
    "run_session": ("minni_code.engine.session_life", "run_session"),
    "load_config": ("minni_code.core.config", "load_config"),
}


def __getattr__(name):
    """Older callers reach these as attributes of this module (PEP 562)."""
    if name not in _LAZY:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    import importlib

    module, attr = _LAZY[name]
    loaded = importlib.import_module(module)
    return getattr(loaded, attr) if attr else loaded


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="minnicode",
        description=("MinniCode: our own low-cost, open-model coding agent (your own keys)"),
        # One command per line, so every command, not only the README's, is listed here.
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "Other commands:\n"
            "  minnicode login             sign in, or create an account\n"
            "  minnicode logout | account  sign out, or show who is signed in\n"
            "  minnicode update [--check]  install the latest release (--check only looks)\n"
            "  minnicode uninstall         remove MinniCode (--purge also deletes your\n"
            "                              settings, keys, sessions and memories)\n"
            "  minnicode mcp list          your MCP servers (--json for scripts)\n"
            "  minnicode diagnose          what went wrong lately, with the fix\n"
            "  minnicode report            a file for a support request, sent nowhere\n"
            "  minnicode report --send     a report to Minni: shown in full, sent on Send\n"
            "  minnicode new | import | list | remove | workspace | <name>\n"
            "                              the projects in MinniCode Desktop's workspace"
        ),
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"MinniCode {VERSION_LONG}",
    )
    parser.add_argument(
        "--licenses",
        action="store_true",
        help="Print the licenses of the open-source software MinniCode ships, then exit",
    )
    parser.add_argument("--project", metavar="NAME", help="The workspace project to open")
    parser.add_argument("--provider", help="nvidia | openrouter | anthropic | local")
    parser.add_argument("--model", help="Override the provider's default model")
    parser.add_argument(
        "--agent",
        metavar="NAME",
        help="Work as one of your agents (a role: /agent lists them); the same files as Desktop",
    )
    parser.add_argument(
        "--openrouter-api-key",
        help="Your own OpenRouter key (free, 50 requests a day), sent only to OpenRouter",
    )
    parser.add_argument(
        "--nvidia-api-key",
        help=(
            "Your own NVIDIA key (https://build.nvidia.com/settings/api-keys): free, no daily "
            "limit, Nemotron 3.5 Super VL by default; "
            "sent only to NVIDIA"
        ),
    )
    parser.add_argument(
        "--anthropic-api-key",
        help="Your own Anthropic API key (Claude, paid per use), sent only to Anthropic",
    )
    parser.add_argument(
        "-p",
        "--prompt",
        metavar="TASK",
        help="One-shot mode: run this single task and exit (exit code 1 if it failed)",
    )
    parser.add_argument(
        "--yes",
        action="store_true",
        help="Auto-approve file edits (same as pressing 'a' at the first prompt)",
    )
    parser.add_argument(
        "--allow-shell",
        action="store_true",
        help="One-shot only: also run shell commands without asking. Off in interactive mode.",
    )
    parser.add_argument(
        "--auto",
        action="store_true",
        help="Start in auto mode for this run: everything but pull requests, merges and a "
        "few risky steps runs without asking (/auto remembers it for a folder instead)",
    )
    parser.add_argument(
        "--continue",
        dest="continue_last",
        action="store_true",
        help="Resume the most recent saved session for this working root",
    )
    parser.add_argument("--resume", metavar="SESSION_ID", help="Resume a specific saved session")
    parser.add_argument(
        "--no-save",
        action="store_true",
        help="Don't write this session to MinniCode's home (sessions/)",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help=(
            "One-shot only: print a JSON result object (ok, result, usage, changed_files) "
            "and nothing else"
        ),
    )
    return parser


def own_key_set(cfg) -> bool:
    """The person has their own way to a model: a key of theirs, or a local model."""
    from minni_code.core import config as config_module

    return bool(
        cfg.openrouter_api_key
        or cfg.nvidia_api_key
        or getattr(cfg, "anthropic_api_key", "")
        or getattr(cfg, "anthropic_saved", False)
        or getattr(cfg, "nvidia_saved", False)
        or getattr(cfg, "openrouter_saved", False)
        or getattr(cfg, "use_claude", False)
        or config_module.local_of(cfg) is not None
    )


def require_a_key(
    cfg, interactive: bool, ask=None, offer=None, offered=None, ask_pinned=None
) -> None:
    """Every MinniCode user runs on their own key: NVIDIA (first choice, no daily
    limit), OpenRouter or Anthropic, at least one, or a local model.
    An interactive session asks (every launch until one is saved); a one-shot or
    piped run exits 2 with the steps instead, since it must never block on a
    prompt. A user with only an OpenRouter key is offered NVIDIA once, ever. When
    a key arrives here and nothing pinned the provider, the session moves to that
    key's default route (config.default_route)."""
    from minni_code.cli import onboarding
    from minni_code.core import config as config_module

    added, picked_pro = False, ""
    if cfg.provider == "claude":
        return  # the user's own Claude login (llm/claudecli.py): no key of ours to ask for
    if cfg.provider == "pro":
        return  # MinniCode Pro: the minniai.com sign-in, checked at the first call (llm/pro.py)
    has_local = config_module.local_of(cfg) is not None
    if not own_key_set(cfg):
        if not interactive:
            print(onboarding.MISSING_KEY_HELP, file=sys.stderr)
            raise SystemExit(2)
        if ask is None:
            from rich.console import Console

            def ask():
                # The Models screen: every option with its status, until one is
                # set up.
                from minni_code.cli import models_screen

                return models_screen.run(Console(highlight=False, emoji=False), cfg, first_run=True)

        keys = ask() or {}
        from minni_code.cli import models_screen as _screen

        if keys.get(_screen.QUIT):
            print(_screen.QUIT_NOTE)
            raise SystemExit(0)
        if not keys:
            print("No model picked yet. Run minnicode again when you have one.")
            raise SystemExit(2)
        cfg.nvidia_api_key = keys.get("nvidia") or cfg.nvidia_api_key
        cfg.openrouter_api_key = keys.get("openrouter") or cfg.openrouter_api_key
        cfg.anthropic_api_key = keys.get("anthropic") or getattr(cfg, "anthropic_api_key", "")
        if keys.get("claude"):
            cfg.use_claude = True
        if keys.get("local"):
            cfg.local_port, cfg.local_model = keys["local"]
        picked_pro = keys.get("pro") or ""
        added = True
    elif (
        interactive
        and cfg.openrouter_api_key
        and not cfg.nvidia_api_key
        and not has_local
        and not config_module.plugged_keys(cfg)  # no offer beside a key source's own
    ):
        if offered is None:
            offered = bool(
                config_module._read_json(config_module.USER_CONFIG_PATH).get("nvidia_offer_done")
            )
        if not offered:
            if offer is None:
                from rich.console import Console

                def offer():
                    return onboarding.offer_nvidia_once(Console(highlight=False, emoji=False))

            cfg.nvidia_api_key = offer() or ""
            added = bool(cfg.nvidia_api_key)
    if added and not getattr(cfg, "provider_pinned", False):
        cfg.provider, cfg.model = config_module.route_of(cfg)
        if cfg.provider == "pro" and picked_pro:
            cfg.model = picked_pro  # the model picked on the screen, for this session
    _ask_for_the_pinned_key(cfg, interactive, ask_pinned)


PINNED_NO_KEY = (
    "You started MinniCode on {name} (--provider or MINNI_PROVIDER), and no {name} key is saved "
    "on this computer."
)


def _ask_for_the_pinned_key(cfg, interactive: bool, ask=None) -> None:
    """A provider picked for this run (--provider nvidia) with no key of its own, while
    something else is set up: ask for that key here, or the session would start on NVIDIA with
    no key and retry every message as "provider busy". Going back starts on what is set up, and
    says so; a run that cannot ask exits 2."""
    from minni_code.cli import onboarding
    from minni_code.core import config as config_module

    provider = cfg.provider
    if not getattr(cfg, "provider_pinned", False) or (provider not in config_module.KEY_PROVIDERS):
        return
    if config_module._has(cfg, provider):
        return
    name = onboarding._PROVIDERS[provider][0]
    said = PINNED_NO_KEY.format(name=name)
    if not interactive:
        print(f"{said} Save one with: minnicode (then /models).", file=sys.stderr)
        raise SystemExit(2)
    if ask is None:
        from rich.console import Console

        others = [p for p in config_module.available_of(cfg) if p != provider]
        leave = (
            f"Start on {onboarding.START_LABELS.get(others[0], others[0])} instead"
            if others
            else ""
        )
        asker = {
            "nvidia": onboarding.ask_for_nvidia_key,
            "anthropic": onboarding.ask_for_anthropic_key,
        }.get(provider, onboarding.ask_for_openrouter_key)

        def ask():
            return asker(
                Console(highlight=False, emoji=False),
                title=f"{name} key",
                intro=said,
                leave=leave or "Quit",
            )

    key = ask()
    if key:
        setattr(cfg, f"{provider}_api_key", key)
        return
    if not config_module.available_of(cfg):
        print("No model picked yet. Run minnicode again when you have one.")
        raise SystemExit(2)
    from minni_code.cli import models_screen

    cfg.provider, cfg.model = config_module.route_of(cfg)
    now = models_screen.SHORT.get(cfg.provider, cfg.provider)
    print(f"No {name} key, so this session starts on {now} instead.")


MOVE_NOTE = (
    "MinniCode on Windows now installs through uv. Run minnicode update once to move; "
    "your settings, memory and sign-in stay."
)


def _windows_install_notes() -> None:
    """At launch on Windows: how the last update after exit went (a uv install), or, in an exe
    install that has no MinniCode Desktop beside it, that `minnicode update` moves it to uv."""
    from pathlib import Path

    from minni_code.install import selfmanage, winuv

    try:
        kind = selfmanage.install_kind()
        if kind == "uv":
            winuv.report_last_update(print)
            from minni_code.core import config as config_module
            from minni_code.install import winicon

            # A launcher from before the icon (or the install line) gets it once every
            # MinniCode window has closed (winicon.offer_at_launch); nothing is printed.
            winicon.offer_at_launch(config_module.user_home_dir())
        elif kind == "exe" and winuv.exe_install_moves(Path(sys.executable)):
            print(MOVE_NOTE)
    except Exception:  # a note never stops the launch
        pass


def main():
    """The CLI entry point: everything runs inside the crash guard (crashreport.py)."""
    return crashreport.guard(_main)


# Where a Mac keeps the programs MinniCode starts (gh, claude, uv, node and npx for MCP servers,
# an editor's command): the per-user folder and Homebrew's two. A terminal's PATH has them; an
# app started from the Dock or Finder (MinniCode Desktop) gets only /usr/bin:/bin:/usr/sbin:/sbin.
MAC_PATH_DIRS = ("~/.local/bin", "/opt/homebrew/bin", "/usr/local/bin")


def complete_mac_path(environ=None, platform=None, isdir=os.path.isdir) -> list:
    """macOS: add the folders above to the end of PATH when missing, so a program not found
    there is still found; one already on PATH keeps its place. Returns the folders added."""
    environ = os.environ if environ is None else environ
    if (platform or sys.platform) != "darwin":
        return []
    parts = [p for p in environ.get("PATH", "").split(os.pathsep) if p]
    added = []
    for folder in MAC_PATH_DIRS:
        folder = os.path.expanduser(folder)
        if folder not in parts and isdir(folder):
            parts.append(folder)
            added.append(folder)
    if added:
        environ["PATH"] = os.pathsep.join(parts)
    return added


# macOS starts every process with a soft limit of 256 open files (launchd's default), and a
# session's shell commands, MCP servers and fleet agents each hold pipes. uv raises it the same
# way; 10240 is OPEN_MAX, the most setrlimit takes on macOS whatever the hard limit says.
MAC_OPEN_FILES = 10240


def raise_open_file_limit(platform=None, resource_mod=None) -> Optional[int]:
    """macOS: lift the soft open-file limit toward MAC_OPEN_FILES, never past the hard limit.
    The new limit, or None when it was left alone. Never raises."""
    if (platform or sys.platform) != "darwin":
        return None
    try:
        resource_mod = resource_mod or __import__("resource")
        soft, hard = resource_mod.getrlimit(resource_mod.RLIMIT_NOFILE)
        cap = hard if hard != resource_mod.RLIM_INFINITY else MAC_OPEN_FILES
        target = min(MAC_OPEN_FILES, cap)
        if soft != resource_mod.RLIM_INFINITY and soft < target:
            resource_mod.setrlimit(resource_mod.RLIMIT_NOFILE, (target, hard))
            return target
    except (ImportError, OSError, ValueError, AttributeError):
        return None
    return None


def ctrl_c_on(platform=None, kernel32=None) -> bool:
    """Windows: take Ctrl+C again. uv's launcher (minnicode.exe) starts Python in a process
    where Ctrl+C is ignored, so without this Ctrl+C mid-reply does nothing under the launcher,
    while the README says it stops the turn. SetConsoleCtrlHandler(NULL, FALSE) turns the
    default handling, Python's KeyboardInterrupt, back on. True when it was called. Never
    raises."""
    if (platform or sys.platform) != "win32":
        return False
    try:
        if kernel32 is None:
            import ctypes

            kernel32 = ctypes.WinDLL("kernel32")
        return bool(kernel32.SetConsoleCtrlHandler(None, False))
    except (OSError, AttributeError):
        return False


def prepare() -> None:
    """What every way of starting the engine does first, before any argument is read."""
    ctrl_c_on()
    complete_mac_path()
    raise_open_file_limit()
    # LLM output is free-form text we don't control; on a legacy Windows
    # console (cp1252 etc.) an unencodable character would otherwise crash
    # the whole session. Replace instead of raising.
    if sys.platform == "win32":
        for stream in (sys.stdout, sys.stderr):
            if not hasattr(stream, "reconfigure"):
                continue
            try:
                piped = not stream.isatty()
            except (AttributeError, ValueError):
                piped = False
            if piped:
                # A pipe or a file: the legacy code page turns every box line and check
                # mark into "?" in captured output. UTF-8 keeps them.
                stream.reconfigure(encoding="utf-8", errors="replace")
            else:
                stream.reconfigure(errors="replace")


# `serve` is the app's own start command, never the terminal's.
SERVE_IS_DESKTOPS = "minnicode serve is for MinniCode Desktop. Run `minnicode` for the terminal."


def _main():
    # As typed, before a project name or a workspace command is taken off: a required update
    # starts the new version with exactly these (required_update.py).
    typed_args = list(sys.argv[1:])
    prepare()
    from minni_code.install import selfmanage

    if len(sys.argv) > 1 and sys.argv[1] == "diagnose":
        from minni_code.support import diagnose

        sys.exit(diagnose.main(sys.argv[2:]))
    if len(sys.argv) > 1 and sys.argv[1] == "report":
        from minni_code.support import report

        sys.exit(report.main(sys.argv[2:]))
    if len(sys.argv) > 1 and sys.argv[1] == "mcp":
        from minni_code.mcp import cli as mcp_cli

        sys.exit(mcp_cli.main(sys.argv[2:]))
    if len(sys.argv) > 1 and sys.argv[1] == "serve":
        print(SERVE_IS_DESKTOPS, file=sys.stderr)
        sys.exit(2)
    if len(sys.argv) > 1 and sys.argv[1] in ("update", "uninstall"):
        sys.exit(selfmanage.main(sys.argv[1:]))
    if len(sys.argv) > 1 and sys.argv[1] in ("login", "logout", "account"):
        from minni_code import account

        sys.exit(account.main(sys.argv[1]))
    if "--licenses" in sys.argv[1:]:  # before any home folder, key prompt or session
        from minni_code.cli.notices import notices_text

        # License texts carry names like "Lemburg" and "Löwis"; a Windows code page that cannot
        # show a character prints a "?" instead of failing the whole command.
        try:
            sys.stdout.reconfigure(errors="replace")
        except (AttributeError, ValueError):
            pass
        print(notices_text(), end="")
        sys.exit(0)
    if getattr(sys, "frozen", False):
        selfmanage.cleanup_old_exe()

    from minni_code import account  # also hands MinniCode Pro its sign-in (llm/pro.connect)
    from minni_code.cli import workspace_cli

    if len(sys.argv) > 1 and sys.argv[1] in workspace_cli.COMMANDS:
        opened = workspace_cli.run(sys.argv[1:])
        if isinstance(opened, int):
            sys.exit(opened)
        os.chdir(opened)
        sys.argv = sys.argv[:1]
    project = ""
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        project = sys.argv.pop(1)  # minnicode <name>

    args = build_parser().parse_args()
    # After --version and --help have exited: programs read `minnicode --version` and expect
    # exactly one line (the updater's probe, release.py, the install line, an older MinniCode
    # updating to this one). And only in a terminal a person reads.
    # An installed release with a newer one out updates and stops here: no one keeps using an
    # old version (required_update.py). Offline, it starts as usual.
    from minni_code.install import required_update

    stopped = required_update.check_at_launch(
        out=print if args.prompt is None else (lambda line: print(line, file=sys.stderr)),
        argv=typed_args,
    )
    if stopped is not None:
        sys.exit(stopped)
    if sys.platform == "win32" and sys.stdout.isatty():
        _windows_install_notes()
    if args.prompt is None and sys.stdin.isatty():
        # A terminal that will not say where the cursor is (the Claude app's panel) gets a
        # cleared screen and MinniCode's own count of rows, before anything is printed.
        from minni_code.cli import cursor_rows

        cursor_rows.start()
    from minni_code.memory import control

    if control.control_case():  # an unknown value exits here, before anything runs
        print(
            f"{control.CONTROL_ENV}={control.PRE_INTERFACE}: measurement control case, memory as "
            "in 0.5.0. Unset it for a normal run.",
            file=sys.stderr,
        )
    from minni_code.cli import star
    from minni_code.core import config as config_module
    from minni_code.core.config import load_config
    from minni_code.engine import sessions
    from minni_code.engine.session_life import run_session

    workspace_cli.enter(project or args.project or "", one_shot=args.prompt is not None)
    workspace_cli.leave_refused_folder(one_shot=args.prompt is not None)
    first_launch = config_module.ensure_user_home()
    if first_launch:
        star.mark_new()
        home = config_module.USER_CONFIG_DIR
        from rich.console import Console
        from rich.text import Text

        from minni_code.cli import ui

        # As wide as the sign-in card below it, so the two read as one screen.
        welcome = Console(highlight=False, emoji=False)
        welcome.width = min(welcome.width, 76)
        welcome.print()
        welcome.print(Text("Welcome to MinniCode.", style="bold"))
        # No "pick the model" promise here: with a key already set there is no such step;
        # the setup card says it when it comes.
        welcome.print("It works in the folder you start it in, and remembers you everywhere.")
        welcome.print(Text(f"Your settings and memory live in {home}", style=ui.SETUP_GREY))
    cfg = load_config(args, notes_in_home=config_module.notes_in_home())
    interactive = args.prompt is None and sys.stdin.isatty()
    # The minniai.com sign-in, asked here before the model key and any model call: for MinniCode
    # Pro, and optional on the person's own key. The keys and the Claude login stay on this
    # computer.
    account.require(interactive=interactive, own_key=own_key_set(cfg))
    require_a_key(cfg, interactive=interactive)
    from minni_code.cli import onboarding

    onboarding.refresh_key_facts(cfg)
    if interactive and not cfg.provider_pinned:
        from rich.console import Console

        onboarding.ask_start_choice(Console(highlight=False, emoji=False), cfg)
    if interactive:
        from rich.console import Console

        star.ask_at_first_start(Console(highlight=False, emoji=False))

    resume = None
    if args.resume:
        try:
            resume = sessions.load(args.resume)
        except (FileNotFoundError, ValueError) as e:
            raise SystemExit(str(e)) from e
    elif args.continue_last:
        resume = sessions.latest_for_root(cfg.root)
        if resume is None:
            print("No saved session for this working root yet; starting a new one.")
    if resume is not None:
        _resume_on_its_model(args, cfg, resume)

    allow_shell = args.allow_shell and args.prompt is not None
    if args.allow_shell and args.prompt is None:
        print(
            "--allow-shell only applies with -p/--prompt; ignoring it for the interactive session."
        )

    if args.prompt is not None and args.model:
        # A paid --model in a -p run is the person's own pick: it runs, with one line naming
        # the price, on stderr so --json stays clean.
        from minni_code.cli import model_search

        line = model_search.paid_line(cfg.provider, cfg.model)
        if line:
            print(line, file=sys.stderr)

    from minni_code.cli import stop_signals

    stop_signals.install()
    code = run_session(
        cfg,
        one_shot=args.prompt,
        auto_edits=args.yes,
        allow_shell=allow_shell,
        auto_mode=args.auto,
        resume=resume,
        save_sessions=not args.no_save,
        json_output=bool(args.json and args.prompt is not None),
    )
    code = _moves(args, cfg, code, allow_shell)
    sys.exit(code)


RESUME_FELL_BACK = "This session was on {was}, but {why}. It carries on with {now}. {how}"


def _resume_on_its_model(args, cfg, resume: dict) -> None:
    """--continue and --resume pick a conversation up on its own provider and model when that
    provider is still set up, so a session on NVIDIA never comes back on another provider's
    model unasked. Otherwise one line says which model
    it carries on with and why. A provider or model chosen now (a flag, MINNI_PROVIDER,
    MINNI_MODEL, the project file) wins, and a paid model is never switched to unasked."""
    from minni_code.cli.model_search import PROVIDER_NAMES
    from minni_code.core import config as config_module
    from minni_code.engine.agent import _is_free_model

    provider = str(resume.get("provider") or "")
    model = str(resume.get("model") or "")
    if not provider or provider not in config_module.PROVIDERS:
        return
    if cfg.provider_pinned or getattr(args, "model", None) or os.getenv("MINNI_MODEL"):
        return
    if (provider, model) == (cfg.provider, cfg.model):
        return
    name = PROVIDER_NAMES.get(provider, provider)
    was = f"{model or 'the default model'} ({name})"
    now = f"{cfg.model or 'the default model'} ({PROVIDER_NAMES.get(cfg.provider, cfg.provider)})"
    ready = provider in config_module.available_of(cfg)
    if provider in config_module.KEY_PROVIDERS and not getattr(cfg, f"{provider}_api_key", ""):
        ready = config_module.ready_key(cfg, None, provider)  # a saved key not read yet
    if not ready and provider == "claude" and not config_module.CLAUDE_PLAN:
        why, how = config_module.CLAUDE_PLAN_OFF.rstrip("."), ""
    elif not ready:
        why = f"{name} is not set up now"
        how = f"/models sets {name} up; /model {model} then switches back." if model else ""
    elif model and provider in config_module.KEY_PROVIDERS and not _is_free_model(model, provider):
        why = "it is a paid model, and MinniCode never switches to one unasked"
        how = f"/model {model} switches back after its price question."
    else:
        cfg.provider = provider
        # A local session runs the model set up now; any other, the one it was on.
        cfg.model = cfg.local_model if provider == "local" else (model or cfg.model)
        return
    print(RESUME_FELL_BACK.format(was=was, why=why, now=now, how=how).rstrip())


def _moves(args, cfg, code: int, allow_shell: bool) -> int:
    """Every folder change the session asked for (change_folder, /cd; folder_move.py): a new
    start in that folder, as if `minnicode` were typed there, resuming the same conversation
    with the same model. That folder's own settings, notes and trust apply; nothing of the old
    folder's carries over."""
    from minni_code.core import config as config_module
    from minni_code.core.config import load_config
    from minni_code.engine.session_life import run_session
    from minni_code.workspace import folder_move

    while True:
        moved = folder_move.take()
        if moved is None or args.prompt is not None:
            return code
        target, carry_on = moved
        session = folder_move.carried()
        try:
            os.chdir(target)
        except OSError as e:
            print(f"Could not move to {target}: {e}", file=sys.stderr)
            return code
        provider, model = cfg.provider, cfg.model
        folder_move.leave()  # the old folder's notes and MCP servers close, as in a new start
        cfg = load_config(args, notes_in_home=config_module.notes_in_home())
        if (cfg.provider, cfg.model) != (provider, model):
            # The same model carries on; its provider's key is read if not yet.
            if provider not in config_module.KEY_PROVIDERS or config_module.ready_key(
                cfg, None, provider
            ):
                cfg.provider, cfg.model = provider, model
        code = run_session(
            cfg,
            auto_edits=args.yes,
            allow_shell=allow_shell,
            auto_mode=args.auto,
            resume=session,
            save_sessions=not args.no_save,
            carry_on=folder_move.MOVED.format(folder=target) if carry_on else None,
        )


if __name__ == "__main__":
    main()
