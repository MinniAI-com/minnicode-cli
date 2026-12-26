"""What a program that starts this engine may add to it.

MinniCode runs whole with nothing plugged in: every method here is the terminal's own answer.
A program that starts the engine itself may call `plug_in` once, before a session starts, with an
`Extension` of its own. The engine never looks for one: it reads no setting and no environment
variable, and tries no import, so nothing installed beside it can switch anything on.

An extension adds to a session or narrows it. The approval policy, the refused folders and the
rules a child agent is held to are the engine's. Three answers here can let a call run without a
question: `decide`, only for a child agent, inside the plan its developer approved, and `run_tool`
and `mcp_call`, only for the extension's own tools and its own server.

Three parts are plugged in on their own, since either front end may have them: a `KeySource`
(`plug_in_keys`), which brings model keys the person did not set up, a `RunTracker`
(`plug_in_tracker`), which is told what a session does, and an `AppBeside` (`plug_in_app`), a
program installed beside the exe. With none plugged in there are none."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Optional


@dataclass(frozen=True)
class SettingRow:
    """A /settings row of the extension's own (cli/settings.py says what each part is for)."""

    key: str  # the name it is saved under, in config.USER_ONLY_KEYS
    after: str  # the engine's row it is listed after, in that row's group
    label: str
    hint: str
    value: Callable[[Any], str]  # (state): the value in words
    change: Callable[[Any, Callable, Callable], None]  # (state, choose, ask_text)
    new_sessions_only: bool = False
    # Only for a row the helper may propose a change to (tools/fix_tools.py): the value now, of
    # (cfg), and the value as `change` picks it with "", or "" and what is wrong with it.
    current: Optional[Callable[[Any], str]] = None
    check: Optional[Callable[[str], tuple[str, str]]] = None


@dataclass(frozen=True)
class OwnSetting:
    """One of the extension's own settings, kept in the person's config.json alone."""

    shape: Any = None  # the type it takes, or a tuple of the values; None: taken as given
    loosens: bool = False  # it lets more run, so changing it by asking needs the person's yes


class Extension:
    """The terminal's own answers. A plugged-in program overrides what it adds."""

    # -- the turn loop (engine/agent.py, safety/, memory/loader.py, mcp/) ----------------------

    def own_browser(self) -> str:
        """Why `chrome` (tools/chrome.py) is refused here: the app has a browser of its own. ''
        when it has none."""
        return ""

    def hidden_tools(self) -> frozenset:
        """The engine's own tools this session does without (the front end has something better,
        or the session is only to answer questions). Never offered; none of them is added."""
        return frozenset()

    def extra_tools(self, cfg) -> tuple[list, list]:
        """Tool schemas this session also offers: (before the MCP tools, after them)."""
        return [], []

    def own_schemas(self) -> dict:
        """{tool name: schema} for the engine's own tools that do more here, as the model is told
        of them. The same in every turn of a session: they are part of what is cached."""
        return {}

    def run_tool(self, console, cfg, auto, name: str, args: dict) -> Optional[str]:
        """The result of one of its own tools, or None when the tool is not its own."""
        return None

    def outside_read(self, name: str, args: dict) -> None:
        """A tool is about to read text from outside (a web page, an MCP server)."""

    def before_finish(self) -> Optional[str]:
        """A message the model gets in place of ending its turn, or None. Asked until it gives
        one, then not again in the same turn."""
        return None

    def split_messages(self, texts: list) -> tuple[str, list]:
        """Messages that reached this session: (what other agents wrote, as one text that tells
        the model so, or ''; what the person wrote)."""
        return "", list(texts)

    def refuse(self, tool_name: str, args) -> Optional[str]:
        """Why a child agent may not make this call, or None. Asked before the engine's own
        refusals (safety/child_rules.refused), which hold whatever this answers."""
        return None

    def decide(self, root: str, tool_name: str, args) -> str:
        """For a child agent's call: "run" or "ticked" when its approved plan covers it, else
        "ask". Never asked for a person's own session (safety.confirm_action)."""
        return "ask"

    def environment_lines(self, cfg) -> tuple[str, str]:
        """Lines for the ENVIRONMENT block, '' for none: (before its memory note, at its end)."""
        return "", ""

    def more_knowledge(self, name: str) -> str:
        """Text added to the end of the on-demand memory file `name`, or ''."""
        return ""

    def mcp_server(self):
        """A server of its own (mcp/servers.ServerSpec, builtin=True), or None."""
        return None

    def mcp_auth(self, spec):
        """The sign-in for its own server."""
        return None

    def mcp_call(self, console, cfg, auto, server, tool_name: str, arguments: dict, label: str):
        """A call to its own server (mcp/tools._call, once the arguments fit the tool's schema
        and hold no secret), with its own approval; the text the model reads."""
        raise NotImplementedError

    # -- the helper, reports and saved agents (tools/, help/, support/, custom/) ---------------

    def says(self, what: str) -> str:
        """Its own words where the engine's are about the terminal (a command to type, a screen
        it does not have), or '' for the engine's. `what` is named where the words are."""
        return ""

    def own_settings(self) -> dict:
        """{name: OwnSetting} of its own settings in the person's config.json. The engine keeps
        them as it keeps its own (config.user_only): no project's file sets one."""
        return {}

    def knowledge_words(self, name: str) -> tuple:
        """Words of a message that also deliver the on-demand memory file `name`."""
        return ()

    def outside_tools(self) -> frozenset:
        """Its own tools whose answer is another agent's words (engine/capture_fields.py)."""
        return frozenset()

    def front_end(self) -> str:
        """What this front end is called in the helper's words."""
        return "the terminal"

    def report_front_end(self) -> str:
        """What a report to Minni names this front end (one lowercase word), or ''."""
        return ""

    def help_parts(self) -> tuple:
        """More of the help the chat searches (the shape of _generated/help_index.SECTIONS)."""
        return ()

    def support_entries(self) -> tuple:
        """More known messages for `minnicode diagnose` (_generated/support_index.ENTRIES), the
        same for as long as it is plugged in."""
        return ()

    def report_words(self) -> frozenset:
        """More words MinniCode itself writes, which a report may keep."""
        return frozenset()

    def report_packages(self) -> dict:
        """Its own code, {package name: folder}: a report may name an exception class or a
        crash's frame in it, as it may the engine's."""
        return {}

    def helper_states(self) -> tuple:
        """What `state_text` answers for."""
        return ()

    def helper_kinds(self) -> tuple:
        """The kinds `propose` answers for."""
        return ()

    def helper_reads(self) -> str:
        """What the helper also reads with "Read my errors" on, for its question, or ""."""
        return ""

    def helper_fixes(self) -> str:
        """What the helper also proposes, for its question, or ""."""
        return ""

    def state_text(self, cfg, what: str) -> Optional[str]:
        """The helper's answer to `minnicode_state what`, or None when it has none."""
        return None

    def propose(self, cfg, kind: str, change: dict) -> Any:
        """The helper's proposal of a kind only this front end has (a tools/fix_tools.Proposal),
        the text that refuses it, or None for a kind it does not have. It changes nothing."""
        return None

    def agent_used_by(self, name: str) -> list:
        """What names the saved agent `name`, so it is not deleted under it ("step load")."""
        return []

    # -- the terminal and sessions (cli/, engine/sessions.py, tools/git.py) --------------------

    def agent_folder(self, name: str) -> bool:
        """A worktree of this name, in lower case, under .minnicode/worktrees is one of its agents',
        never the person's own branch task."""
        return False

    def run_kind(self) -> str:
        """Its own word for how a child agent runs (engine/capture_fields.run_kind), kept in the
        saved session, or ""."""
        return ""

    def command_answer(self, command: str) -> str:
        """What to say to a slash command the engine does not have ("/x"), or ""."""
        return ""

    def notes(self, state) -> list:
        """Lines to show before the next prompt."""
        return []

    def settings_rows(self) -> tuple:
        """The SettingRows /settings also has."""
        return ()

    def end_session(self, state) -> None:
        """The session is ending: stop what this extension started in it."""


class KeySource:
    """Model keys from a source plugged in, used after a typed key and before the person's saved
    ones (core/config.load_config, fill_keys). Such a key is the source's, not the person's: it is
    held in memory only, `redact` takes it out of every text MinniCode records, reports or sends,
    and no screen shows any part of it. These are the answers when there is none."""

    # What the screens say because of it, "" for nothing of its own.
    build_label = ""  # in place of the build's version, on the banner
    key_status = ""  # a provider's row on the Models screen, while its key is the source's
    claude_label = ""  # the status line of a Claude session on its key
    claude_price = ""  # who pays for Claude, in the model list
    claude_note = ""  # said when the person switches to Claude
    no_credit = ""  # where the credit is missing, when a paid model on its route is refused

    def enabled(self) -> bool:
        """It may have keys. Asked before `fetch`, which can take seconds."""
        return False

    def fetch(self) -> tuple[dict, str]:
        """({"nvidia_api_key": key, "openrouter_api_key": key}, or {}; a note for the person
        when none came, or ""). Never raises."""
        return {}, ""

    def held(self, name: str) -> str:
        """The key it holds for `name` ("nvidia_api_key") in this process, or ""."""
        return ""

    def owns(self, key: str) -> bool:
        """`key` is one it holds: it goes only where `route` says, never to the provider."""
        return False

    def redact(self, text: str) -> str:
        """`text` without any key it holds, whatever surrounds one."""
        return text

    def route(self, spec, key: str):
        """The llm/providers.ProviderSpec a call with `key` goes to, in place of `spec`."""
        return spec

    def nvidia_chain(self, key: str) -> list:
        """The models an NVIDIA session on `key` walks, or [] for MinniCode's own order."""
        return []

    def claude_key(self) -> str:
        """The key a Claude session runs on, or "": the person's own `claude` sign-in."""
        return ""

    def claude_plan(self, model) -> list:
        """The llm/plan.Candidate list of a Claude session on `claude_key`."""
        return []

    def refusal(self, status, text: str) -> str:
        """What to tell the person when its route's answer is final (nothing to wait for, no
        other model to try), or ""."""
        return ""

    def status(self, names) -> str:
        """One line saying which of the keys in `names` are its own. Never a key."""
        return ""

    def environment_line(self, names) -> str:
        """The same for the model, in the ENVIRONMENT block, or ""."""
        return ""

    def not_checked(self, name: str) -> str:
        """Said in place of asking the provider called `name` about a key that is its own."""
        return ""

    def not_a_model(self, words: str, has_claude: bool) -> str:
        """The answer to a model switch whose `words` name its route, not a model, or ""."""
        return ""


class RunTracker:
    """Told what a session does, as it happens: names, counts and times only, never a prompt, a
    reply or a tool's arguments. It may also start runs of its own. No call here raises, and with
    none plugged in none does anything."""

    def start(self, cfg) -> None:
        """A session starts."""

    def model(self, usage=None, model=None) -> None:
        """The session waits for the model."""

    def tool(self, name) -> None:
        """A tool runs."""

    def needs_input(self) -> None:
        """An approval waits for the person."""

    def turn_end(self, usage=None) -> None:
        """A turn ended."""

    def quota(self) -> None:
        """The provider refused for lack of requests or credit."""

    def limit(self, usage, say) -> Optional[str]:
        """The words to stop this session with, or None. `say` shows a warning."""
        return None

    def stopped(self) -> bool:
        """`limit` stopped this session, which ends at the next prompt."""
        return False

    def release_runs(self) -> None:
        """The session is ending: a run it started and that waits for its person ends too."""

    def end(self, outcome: str = "success") -> None:
        """The session ended."""

    def notes(self) -> list:
        """Lines (Rich markup, names already cleaned) to show before the next prompt."""
        return []

    def ask_parent(self, tool_name, args) -> Optional[str]:
        """A call in a session nobody watches needs a yes: "yes", "no" or "end" from the person in
        the session that started it, or None when there is nobody to ask, which declines it."""
        return None

    def commands(self) -> dict:
        """{slash command: its hint} for the menu, of cli/input.RUN_COMMANDS."""
        return {}

    def help_text(self) -> str:
        """Their part of /help all, ending in a newline, or ""."""
        return ""

    def command(self, state, name: str, arg: str) -> bool:
        """Run one of cli/input.RUN_COMMANDS; False when there is nothing to run it on."""
        return False


class AppBeside:
    """A program installed in the folder of MinniCode's exe, which it runs as its engine. `minnicode
    update` brings it to the exe's version and `minnicode uninstall` removes it. With none
    plugged in, a folder found there is left alone (install/winuv.exe_install_moves)."""

    def update(self, http, exe, out, version: str, mode: str) -> None:
        """The exe is now `version`: "swap" the program in at once, "stage" it for the program to
        restart into, or "skip" it."""

    def remove(self, folder, out) -> None:
        """Delete it from the exe's `folder`: the person uninstalls MinniCode."""

    def events(self, home, days: int, now: float) -> list:
        """The errors in its own logs, in the event log's shape, for `minnicode diagnose`."""
        return []

    def log_lines(self, home) -> list:
        """What `minnicode report` shows of its logs, a heading first. [] shows nothing."""
        return []

    def support_entries(self) -> tuple:
        """Its known messages, when no extension brings them (Extension.support_entries)."""
        return ()


_NONE = Extension()
_current: Extension = _NONE


def plug_in(extension: Extension) -> None:
    """Called once by the program that starts the engine, before a session starts."""
    global _current
    if not isinstance(extension, Extension):
        raise TypeError("an extension must be an extensions.Extension")
    if _current is not _NONE:
        raise RuntimeError("an extension is already plugged in")
    _current = extension


def current() -> Extension:
    return _current


_NO_KEYS = KeySource()
_keys: KeySource = _NO_KEYS


def plug_in_keys(source: KeySource) -> None:
    """As `plug_in`, for the model keys a program brings."""
    global _keys
    if not isinstance(source, KeySource):
        raise TypeError("a key source must be an extensions.KeySource")
    if _keys is not _NO_KEYS:
        raise RuntimeError("a key source is already plugged in")
    _keys = source


def keys() -> KeySource:
    return _keys


_NO_TRACKER = RunTracker()
_tracker: RunTracker = _NO_TRACKER


def plug_in_tracker(tracker: RunTracker) -> None:
    """As `plug_in`, for what is told what a session does."""
    global _tracker
    if not isinstance(tracker, RunTracker):
        raise TypeError("a run tracker must be an extensions.RunTracker")
    if _tracker is not _NO_TRACKER:
        raise RuntimeError("a run tracker is already plugged in")
    _tracker = tracker


def tracker() -> RunTracker:
    return _tracker


_NO_APP = AppBeside()
_app: AppBeside = _NO_APP


def plug_in_app(app: AppBeside) -> None:
    """As `plug_in`, for a program installed beside the exe."""
    global _app
    if not isinstance(app, AppBeside):
        raise TypeError("a program beside the exe must be an extensions.AppBeside")
    if _app is not _NO_APP:
        raise RuntimeError("a program beside the exe is already plugged in")
    _app = app


def app_beside() -> AppBeside:
    return _app


def unplug() -> None:
    """Tests."""
    global _current, _keys, _tracker, _app
    _current, _keys, _tracker, _app = _NONE, _NO_KEYS, _NO_TRACKER, _NO_APP
