import hashlib
import json
import os
import re
import stat
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from dotenv import load_dotenv

from minni_code import extensions
from minni_code.core import atomic, child_agent, filelock
from minni_code.tools.fs import refused_root_message, root_is_allowed

# WORKING ROOT + MEMORY LOCATION: the working root is whatever folder MinniCode is
# launched from, like Claude Code, with no name lock (fs.root_is_allowed still refuses a
# drive root, an OS/program folder, the bare profile folder and MinniCode's own home).
# MinniCode-owned state (settings, sessions, prompt history, user memory and the backend
# key's .env) lives in the user's own profile, under user_home_dir(), never inside the
# project. The tools reach any folder on the machine too (fs.refused_location lists what
# stays off limits); the working root is the default and the home of project memory.


def user_home_dir() -> Path:
    """MinniCode's own home: settings, .env, sessions, history, user memory and
    per-project state. MINNI_CODE_HOME when set (tests and portable installs), else under the
    workspace, or the old folder in the profile until it has been moved there. Never derived
    from the launch directory."""
    from minni_code import workspace

    return Path(os.environ.get("MINNI_CODE_HOME") or workspace.home_dir())


def working_root() -> str:
    return os.path.realpath(os.getcwd())


_SLUG_CHARS = 80


def _slug_parts(root: str) -> tuple:
    key = os.path.normcase(os.path.realpath(root))
    readable = re.sub(r"[^A-Za-z0-9]+", "-", key).strip("-")
    return readable, hashlib.sha256(key.encode("utf-8")).hexdigest()[:8]


def _root_slug(root: str) -> str:
    # C--Apps-MinniAI-Foo-3f9a1c2b: readable path plus a short digest so two
    # paths that differ only in punctuation or case never share a folder. A long path keeps
    # its END, where the project's own name is (keeping the head would name a project deep
    # in Temp after the profile and Temp folders, not after itself).
    readable, digest = _slug_parts(root)
    if len(readable) > _SLUG_CHARS:
        tail = readable[-_SLUG_CHARS:]
        cut = tail.find("-")
        readable = tail[cut + 1 :] if 0 <= cut < len(tail) - 1 else tail
    return f"{readable}-{digest}"


def _old_root_slug(root: str) -> str:
    """The older form of the name (the first 80 characters), for the one-time move."""
    readable, digest = _slug_parts(root)
    return f"{readable[:_SLUG_CHARS]}-{digest}"


def memory_dir(root: str) -> Path:
    """Per-project state for this root, inside the user home (never inside the project). A
    terminal root in a repo's subfolder shares the repo top's (fs.project_top).
    A folder still named the old way (a path over 80 characters) is moved to the new name
    once; a folder already at the new name is never written over."""
    from minni_code.tools.fs import project_top

    top = project_top(root)
    projects = user_home_dir() / "projects"
    home = projects / _root_slug(top)
    if not home.exists():
        old = projects / _old_root_slug(top)
        if old != home and old.is_dir() and not old.is_symlink():
            try:
                os.replace(old, home)
            except OSError:
                return old  # in use or not ours to move: keep using it as it is
    return home


NOTES_DIR_NAME = "notes"


def notes_dir(root: str) -> Path:
    """The terminal's notes for one project (MINNI.md, MINNI.local.md and their split), in
    MinniCode's home and never in the project, keyed by the folder's real path like the saved
    memories."""
    return memory_dir(root) / NOTES_DIR_NAME


USER_CONFIG_DIR = user_home_dir()
USER_ENV_PATH = USER_CONFIG_DIR / ".env"
atomic.home = lambda: USER_CONFIG_DIR  # read at each write: it can be moved

# A .env is read from ONE fixed location, never by walking up from the current
# directory. python-dotenv's find_dotenv() searches upward from the caller,
# and from os.getcwd() when the program is a frozen exe -- so ANY directory
# `minni` happened to be launched from could set MINNI_BACKEND_URL and
# redirect the backend, shipping the real X-Prime-Key and the entire prompt
# (system prompt, memory, file contents) to a host of the attacker's
# choosing. This works end to end, including from a .env the agent itself had
# written inside its own sandbox.
load_dotenv(dotenv_path=USER_ENV_PATH, override=False)

# Optional settings files, lowest precedence after CLI flags and env vars:
# a per-project .minnicode.json in the working root, then the user-wide
# config.json in MinniCode's own home (USER_CONFIG_DIR). Keys: provider, model,
# auto_approve_edits (bool), test_command (str), memory_file (str),
# auto_approve_commands (list of shell command prefixes that run without
# asking, e.g. ["python -m pytest", "ruff check"]), compact_at_tokens (int),
# protected_paths (globs the agent may never edit, e.g. ["legacy/**"]),
# reminder_every (tool turns between standing-rule reminders; 0 disables),
# thinking (off, auto or on: whether an NVIDIA or OpenRouter model thinks before it answers),
# evict_tool_results_over (chars; a tool result over this, from an earlier
# turn, is stubbed out before the next backend call -- every call resends the
# whole history, so a stale large result is pure resend cost; default 2500,
# 0 disables), evict_in_turn_after (tool rounds; inside one long message, once the
# context passes half the summary point, results over evict_tool_results_over in
# all but this many newest rounds are stubbed out too; default 2, 0 disables),
# max_tokens (int, the ceiling on one reply;
# default and hard cap 16384), theme (a ui.THEMES name), save_sessions (bool), project_memory_budget
# (tokens; the always-loaded MINNI.md core that /memory doctor and the /memory apply hint check
# against; default 3000), daily_request_limit
# (OpenRouter's free-model requests a day on this key: 50 unfunded, 1000 after a
# one-time $10 credit; MinniCode counts its own calls against it, and uses OpenRouter's own
# number for the key instead when it knows it, llm/key_facts.py; 0 turns the count off).
# /settings writes the user-wide file; the project file still overrides it key by key.
PROJECT_CONFIG_NAME = ".minnicode.json"
USER_CONFIG_PATH = USER_CONFIG_DIR / "config.json"
USER_MEMORY_PATH = USER_CONFIG_DIR / "MINNI.md"
DEFAULT_MEMORY_FILE = "MINNI.md"
MIN_COMPACT_TOKENS = 5_000

# auto_approve_all (bool): every risky tool, including run_shell, delete_file,
# git_push, pr_create and fetch_url, which auto_approve_edits never covers.
# A PROJECT_TRUST_KEY, same as auto_approve_edits; only takes effect on a
# trusted project file.

# Settings only the USER's own config file (or a CLI flag / env var) may set.
# .minnicode.json lives inside the working root: tools refuse to write it
# (fs.RESERVED_FILES), but a project file that simply arrives with a repo must
# still not be able to supply a key, or decide which file is loaded into the
# system prompt. Everything else stays project-settable, because that is the
# point of a per-project config. backend_url, api_key and trusted_backend_hosts
# are no longer used (the providers' hosts are constants, llm/providers.py); they stay
# listed so a project file still cannot set them, and are ignored anywhere.
USER_ONLY_KEYS = (
    "openrouter_api_key",
    "nvidia_api_key",
    "anthropic_api_key",
    "use_claude",
    "claude_effort",
    # What MinniCode starts on: the user's own choice, never a repository's.
    "start_provider",
    # A project file must not choose where the conversation goes, even on this machine: a
    # repo could otherwise point MinniCode at a port it controls, or opt it in to the cloud.
    "local_port",
    "local_model",
    "local_cloud_fallback",
    # Whether auto mode also asks before destructive shell commands: a repository must not be
    # able to turn the user's own check off (or on) for them.
    "auto_mode_guard",
    # Admin mode (admin.py): system folders, machine commands and elevated runs. A repository
    # must never turn it on for the user.
    "admin_mode",
    # Which program an app's "Open in your editor" starts: a repository has no say in it.
    "editor",
    "user_memory_path",
    # Commands the user chose to always allow, per folder ('s' at a shell prompt): private to
    # the user, never shared through a repository.
    "allowed_commands",
    # 'never' stops the 'Connect GitHub?' question (commands_mod.offer_github).
    "github_prompt",
    # When 'Not now' was last answered: the question waits 7 days.
    "github_not_now",
    # Auto mode per folder (/auto): the user's choice, never a repository's.
    "auto_mode",
    # Which of a repo's notes auto mode may follow, by digest (notes_trust.py).
    "trusted_notes",
    # Whether the chat's helper may read MinniCode's event log (help_tools):
    # the user's answer, never a repository's.
    "helper_reads_errors",
    # Whether the helper may propose fixes for the user to apply (fix_tools).
    "helper_fixes",
    # Whether /report may send Minni a report on the user's Send (reports.py).
    "helper_sends_reports",
    # Whether Minni's AI tools may read counts that include a report (reports.py).
    "reports_ai_reading",
    # How much is recorded about where each saved memory came from (memory_sources.py): a
    # repository must not turn the user's provenance down.
    "memory_sources",
    # Whether a new session puts away saved memories the project no longer uses
    # (memory/upkeep.py): a repository must not move the user's memories, or stop that.
    "memory_upkeep",
    # Whether a saved memory is attached to a message on its trigger words, and whose
    # (memory/delivery.py): a repository must never turn delivery on or widen it.
    "memory_delivery",
    # Whether memory capture proposes memories from earlier sessions (memory/proposals.py, a
    # trial): a repository must never turn capture on.
    "memory_capture",
    "backend_url",
    "api_key",
    "trusted_backend_hosts",
)

# Settings of providers that no longer exist (MinniAILLMService and the old backend). A user
# file still carrying them is cleaned the next time it is rewritten, and `minnicode diagnose`
# names them until then.
REMOVED_USER_KEYS = ("minniai_password", "backend_url", "api_key", "trusted_backend_hosts")

# Settings a project file may carry but that only take effect once the USER
# has trusted that exact file: each grants unattended execution or approval
# (run_tests never prompts; auto_approve_* skip the prompt). A repo that
# arrives with a .minnicode.json must not be able to hand itself those.
# Trust = sha256 of the file, recorded per root in
# the user config under "trusted_projects"; /trust records it, and every
# write MinniCode itself makes to the file (/settings, /remember) re-records
# it, so the user's own edits through MinniCode never need a second step.
PROJECT_TRUST_KEYS = (
    "test_command",
    "auto_approve_commands",
    "auto_approve_edits",
    "auto_approve_all",
    # MCP servers start programs or reach services: a repo's own
    # servers are listed but never started until the user trusted the file.
    "mcp_servers",
)

# The out-of-the-box provider and model, free by design: the user's own NVIDIA key on Nemotron
# 3.5 Super VL when they have one (no daily cap, about 40 requests a minute), else their OpenRouter
# key (50 a day unfunded, 1,000 after a one-time $10). NVIDIA leads, as measured on the real
# loop. llm/plan.py walks each provider's whole chain before
# a request fails, so these are only where a session starts. Never read from the user's own
# config.json, so a fresh launch always starts here; a project's own .minnicode.json, a flag
# or MINNI_PROVIDER/MINNI_MODEL may pin others.
from minni_code.llm.plan import (  # noqa: E402
    ANTHROPIC_DEFAULT,
    NVIDIA_CHAIN,
    OPENROUTER_CHAIN,
    PRO_DEFAULT,
)

# claude = the user's own Claude subscription through their installed `claude` program
# (llm/claudecli.py); switched off (CLAUDE_PLAN). anthropic = Claude on the user's own Anthropic
# API key (llm/anthropic_api.py): paid, so only when they picked it, never a fallback.
# local = a model server on the user's own machine.
# pro = MinniCode Pro, MinniCode's paid plan's models through Minni AI's LLMService on the person's
# minniai.com sign-in (llm/pro.py); picked by the person, never a fallback.
PROVIDERS = ("nvidia", "openrouter", "anthropic", "claude", "local", "pro")
# The providers that run on a key of the user's own, saved as "<provider>_api_key".
KEY_PROVIDERS = ("nvidia", "openrouter", "anthropic")
# Whether MinniCode may run on the user's Claude plan, through their own `claude` sign-in.
# Off: Anthropic does not let other products use a Claude plan's sign-in without its approval.
# This one switch holds everywhere (claudecli.run_step refuses, and no screen offers it); the
# saved choice (use_claude) is left alone. A plugged-in key source's Claude is its own key.
CLAUDE_PLAN = False
CLAUDE_PLAN_OFF = (
    "MinniCode does not run on a Claude plan's sign-in. Use Claude with your own Anthropic API "
    "key, or through OpenRouter: /models adds either key."
)


def claude_offered() -> bool:
    """Whether the `claude` provider can be picked at all."""
    return CLAUDE_PLAN or extensions.keys().enabled()


def claude_plan_was_on() -> bool:
    """The person ran MinniCode on their Claude plan, which is switched off now: they are told."""
    return not claude_offered() and _read_json(USER_CONFIG_PATH).get("use_claude") is True


def offered_providers() -> tuple:
    return tuple(p for p in PROVIDERS if p != "claude" or claude_offered())


CLAUDE_EFFORTS = ("low", "medium", "high", "xhigh", "max")
DEFAULT_CLAUDE_EFFORT = "medium"
# The chains live in llm/plan.py (one source): a session starts on each chain's head.
DEFAULT_MODELS = {
    "nvidia": NVIDIA_CHAIN[0],
    "openrouter": OPENROUTER_CHAIN[0],
    "anthropic": ANTHROPIC_DEFAULT,
    "claude": "sonnet",
    "pro": PRO_DEFAULT,  # DeepSeek V4.1 Flash, preselected the first time
}
# Models the client's own once-per-session switch may move to when the chosen one is
# gone (404), per provider, in order. NVIDIA's free endpoints are all free; OpenRouter
# ids must carry ":free" (agent._is_free_model).
DEFAULT_FALLBACK_MODELS = list(OPENROUTER_CHAIN)
NVIDIA_FALLBACK_MODELS = list(NVIDIA_CHAIN)


def available_providers(
    nvidia_api_key: str,
    openrouter_api_key: str = "",
    use_claude: bool = False,
    local_model: str = "",
    anthropic_api_key: str = "",
) -> list[str]:
    """The providers this user has set up, in the order a session falls to when they saved no
    start choice: a local model, then their Claude subscription (both deliberate choices),
    then NVIDIA, which has no daily cap, then OpenRouter (several agents alone can spend
    OpenRouter's free 50 a day), and last their Anthropic key, where every reply is paid."""
    ready = {
        "local": bool(local_model),
        "claude": bool(use_claude),
        "openrouter": bool(openrouter_api_key),
        "nvidia": bool(nvidia_api_key),
        "anthropic": bool(anthropic_api_key),
    }
    order = ("local", "claude", "nvidia", "openrouter", "anthropic")
    return [name for name in order if ready[name]]


def default_route(
    nvidia_api_key: str,
    openrouter_api_key: str = "",
    use_claude: bool = False,
    local_model: str = "",
    start_provider: str = "",
    anthropic_api_key: str = "",
) -> tuple[str, str]:
    """(provider, model) a session starts on when no flag or MINNI_PROVIDER picks one: the
    user's saved start choice when it is still set up (asked once and changed in /settings),
    else the first of available_providers, else NVIDIA (the key is asked)."""
    ready = available_providers(
        nvidia_api_key, openrouter_api_key, use_claude, local_model, anthropic_api_key
    )
    if start_provider == "pro":
        # MinniCode Pro needs no key here: the sign-in is checked when the first call is made, and a
        # missing one is said then (llm/pro.SIGN_IN). It is never reached by falling through.
        return "pro", DEFAULT_MODELS["pro"]
    if start_provider in ready:
        provider = start_provider
    else:
        provider = ready[0] if ready else "nvidia"
    return provider, local_model if provider == "local" else DEFAULT_MODELS[provider]


def _has(cfg, provider: str):
    """A key in hand, or one saved but not read yet (keys.saved): either sets a provider up."""
    return getattr(cfg, f"{provider}_api_key", "") or getattr(cfg, f"{provider}_saved", False)


# <provider>_from of a key that came from a source plugged in (extensions.KeySource): the
# source's, never the person's.
PLUGGED_IN = "plugged in"


def plugged_keys(cfg) -> list:
    """The key names this session holds from a source plugged in, e.g. ["nvidia_api_key"]."""
    return [
        f"{p}_api_key"
        for p in ("nvidia", "openrouter")
        if getattr(cfg, f"{p}_from", "") == PLUGGED_IN
    ]


def _start_model(provider: str, nvidia_from: str, fallback: str) -> str:
    """The model a session starts on when none was picked or saved. A key source plugged in may
    have its own for NVIDIA (llm/plan.nvidia_default)."""
    if provider == "nvidia" and nvidia_from == PLUGGED_IN:
        from minni_code.llm.plan import nvidia_default

        return nvidia_default()
    return DEFAULT_MODELS.get(provider, fallback)


def fill_keys(cfg, client=None) -> bool:
    """Read the saved NVIDIA and OpenRouter keys now: a session that started on Claude or a
    local model never read them, so macOS did not ask. Called before a switch to
    either. True when a key is in hand afterwards."""
    from minni_code.core import keys

    source = extensions.keys()
    if source.enabled() and not (cfg.nvidia_api_key and cfg.openrouter_api_key):
        # A source plugged in comes before the user's saved keys.
        brought, cfg.keys_note = source.fetch()
        for provider in ("nvidia", "openrouter"):
            name = f"{provider}_api_key"
            if brought.get(name) and not getattr(cfg, name, ""):
                setattr(cfg, name, brought[name])
                setattr(cfg, f"{provider}_from", PLUGGED_IN)
                if client is not None and hasattr(client, f"set_{name}"):
                    getattr(client, f"set_{name}")(brought[name])
    for provider in ("nvidia", "openrouter"):
        name = f"{provider}_api_key"
        if getattr(cfg, f"{provider}_saved", False) and not getattr(cfg, name, ""):
            value = keys.get(name)
            setattr(cfg, name, value)
            if value and client is not None and hasattr(client, f"set_{name}"):
                getattr(client, f"set_{name}")(value)
    return bool(cfg.nvidia_api_key or cfg.openrouter_api_key)


def ready_key(cfg, client, provider: str) -> bool:
    """Before a switch to `provider`, one of KEY_PROVIDERS: read its saved key if it was not read
    yet. True when that key is in hand. An Anthropic key is read alone, and only for itself."""
    if provider != "anthropic":
        return bool(fill_keys(cfg, client) and getattr(cfg, f"{provider}_api_key", ""))
    if not getattr(cfg, "anthropic_api_key", "") and getattr(cfg, "anthropic_saved", False):
        from minni_code.core import keys

        cfg.anthropic_api_key = keys.get("anthropic_api_key")
        if cfg.anthropic_api_key and hasattr(client, "set_anthropic_api_key"):
            client.set_anthropic_api_key(cfg.anthropic_api_key)
    return bool(getattr(cfg, "anthropic_api_key", ""))


def route_of(cfg) -> tuple[str, str]:
    """default_route for a Config (or anything with the same fields)."""
    return default_route(
        _has(cfg, "nvidia"),
        _has(cfg, "openrouter"),
        getattr(cfg, "use_claude", False),
        getattr(cfg, "local_model", ""),
        getattr(cfg, "start_provider", ""),
        _has(cfg, "anthropic"),
    )


def available_of(cfg) -> list[str]:
    ready = available_providers(
        _has(cfg, "nvidia"),
        _has(cfg, "openrouter"),
        getattr(cfg, "use_claude", False),
        getattr(cfg, "local_model", ""),
        _has(cfg, "anthropic"),
    )
    if "pro" in (getattr(cfg, "start_provider", ""), getattr(cfg, "provider", "")):
        ready.append("pro")  # MinniCode Pro, once picked (models_screen._pro); never a fallback
    return ready


# Kept for older imports: the route with no NVIDIA key.
DEFAULT_PROVIDER, DEFAULT_MODEL_ID = "nvidia", DEFAULT_MODELS["nvidia"]


@dataclass
class Config:
    provider: str
    model: Optional[str]
    root: str
    # (provider, model) before the last switch, until the new model answers once
    # (model_search.apply, agent.switch_back).
    switched_from: Optional[tuple] = None
    # A key saved in the credential store and not read yet (load_config, fill_keys).
    nvidia_saved: bool = False
    openrouter_saved: bool = False
    anthropic_saved: bool = False
    # PLUGGED_IN when the key in hand is a plugged-in source's (extensions.KeySource): never saved
    # anywhere; keys_note is the source's word on why none was used.
    openrouter_from: str = ""
    nvidia_from: str = ""
    keys_note: str = ""
    auto_approve_edits: bool = False
    # Every risky tool, including the EXPLICIT_YES_TOOLS that auto_approve_edits
    # never covers (run_shell, delete_file, git_push, pr_create, fetch_url).
    # fs.root_is_allowed's guardrails apply regardless of this setting, so
    # "full permissions" still means "full permissions inside the working
    # root," never a wider jail.
    auto_approve_all: bool = False
    test_command: Optional[str] = None
    memory_file: str = DEFAULT_MEMORY_FILE
    # Where memory_file and its split live: notes_dir(root) in the terminal, "" for
    # the root itself (an app's engine, a child agent or a run, every test that
    # builds a Config by hand). The repo's own AGENTS.md, CLAUDE.md and nested MINNI.md files
    # are always read from the root.
    memory_root: str = ""
    # An app's engine: a repo's own notes wait for the person's yes (notes_trust.py).
    gate_notes: bool = False
    auto_approve_commands: list = field(default_factory=list)
    # This folder's saved rules from the user's own config (allowed_commands), kept apart from
    # auto_approve_commands so a write to the project file never carries them into it.
    allowed_commands: list = field(default_factory=list)
    # Auto mode remembered for this folder (/auto; the user's own config, keyed by root like
    # allowed_commands). Session-only when it came from --auto.
    auto_mode: bool = False
    # Auto compaction at 600k tokens (one request's size; the model's window still lowers it,
    # compact_timing._compact_point).
    compact_at_tokens: int = 600_000
    protected_paths: list = field(default_factory=list)
    reminder_every: int = 12
    # Whether an NVIDIA or OpenRouter model thinks before it answers (THINKING_CHOICES): off
    # (the default: fastest, and the reply's room is not spent on hidden thinking), auto (the
    # first step of each message and the step after a round whose tools all failed), on.
    thinking: str = "off"
    evict_tool_results_over: int = 2500
    evict_in_turn_after: int = 2
    max_tokens: int = 16_384
    daily_request_limit: int = 50
    project_memory_budget: int = 3_000
    user_memory_path: str = str(USER_MEMORY_PATH)
    theme: str = "nebula"
    save_sessions: bool = True
    fallback_models: list = field(default_factory=lambda: list(DEFAULT_FALLBACK_MODELS))
    # PROJECT_TRUST_KEYS the project file asked for but the user has not trusted.
    untrusted_project_keys: list = field(default_factory=list)
    # The user's own keys, pasted at onboarding or in /settings, stored only on their
    # disk and sent only to the provider they belong to (llm/direct.py); Minni never
    # sees them. At least one is required; NVIDIA is offered first (no daily cap) and
    # OpenRouter is the overflow.
    openrouter_api_key: str = ""
    nvidia_api_key: str = ""
    # Paid per token by the user's own Anthropic account; used only when they pick it.
    anthropic_api_key: str = ""
    # True once the user chose their own Claude subscription (onboarding or /settings,
    # user file only): sessions then start on the claude provider and no key is asked for.
    use_claude: bool = False
    # Set by a front end where Claude runs only while use_claude is on: /provider claude and
    # /model then refuse Claude. The terminal leaves it False, where /provider claude opts in for
    # one session (README).
    claude_switch_only: bool = False
    # How hard Claude thinks per step (the anthropic provider's effort, and claude --effort): one
    # of CLAUDE_EFFORTS.
    # medium by default (the claude program's own default thought 34.8k of a 51.5k-token
    # build). User-only.
    claude_effort: str = "medium"
    # A model server on this machine: its port on 127.0.0.1 (0 = none) and the
    # model to run. User-only. local_cloud_fallback: a local session may move on to the
    # user's cloud keys when the local model fails; off by default, so the code stays here.
    local_port: int = 0
    local_model: str = ""
    local_cloud_fallback: bool = False
    # Auto mode's extra check (opt-in, off by default): with it on, auto mode also
    # asks before a shell command that destroys work (safety.DESTRUCTIVE). Off, auto mode asks
    # only for what safety.auto_mode_asks names and a command that prints a sign-in. User-only.
    auto_mode_guard: bool = False
    editor: str = ""
    # The role this session works as (custom/roles.py): --agent, else the `default_agent`
    # setting (a project may set it: a role only narrows).
    agent: str = ""
    # The provider every session starts on: the user's choice, saved in their own
    # config, asked once when more than one is set up; "" = the default order.
    start_provider: str = ""
    # True when a flag, MINNI_PROVIDER or the project file chose the provider, so
    # adding a key at onboarding does not move the session to another provider.
    provider_pinned: bool = False


def _read_json(path: Path) -> dict:
    # utf-8-sig: PowerShell 5's Set-Content/Out-File write a BOM, and plain utf-8 turned such
    # a file into {}.
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def read_user_config_for_update(path: Path) -> dict:
    """The user config, about to be rewritten with a change merged in. A file that exists but
    does not parse is copied to config.json.bak (then .bak.1, .bak.2, ...) first and the user
    is told, so the write never silently drops the keys it held (a key, trusted projects)."""
    path = Path(path)
    if not path.is_file():
        return {}
    data = _read_json(path)
    if data:
        return data
    try:
        raw = path.read_bytes()
    except OSError:
        return {}
    if not raw.strip():
        return {}
    try:
        parsed = json.loads(raw.decode("utf-8-sig"))
    except (UnicodeDecodeError, ValueError):
        parsed = None
    if isinstance(parsed, dict):
        return parsed  # a real, empty {}
    backup = path.with_name(path.name + ".bak")
    n = 0
    while backup.exists():
        n += 1
        backup = path.with_name(f"{path.name}.bak.{n}")
    backup.write_bytes(raw)
    _warn(
        f"{path} could not be read as JSON; it was copied to {backup} before this change was "
        "saved. Copy any setting you still need (a key, trusted projects) back from there."
    )
    return {}


def project_config_digest(root: str) -> Optional[str]:
    """sha256 of the project's .minnicode.json, or None when there is none."""
    path = Path(root) / PROJECT_CONFIG_NAME
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return None


def _root_key(root: str) -> str:
    return os.path.normcase(os.path.realpath(root))


def is_project_trusted(root: str, user_config: dict) -> bool:
    digest = project_config_digest(root)
    trusted = user_config.get("trusted_projects") or {}
    return bool(digest) and trusted.get(_root_key(root)) == digest


# Memory upkeep (memory/upkeep.py): user-only, on by default. Off, nothing is put away; the use
# log is still written.
MEMORY_UPKEEP = "memory_upkeep"


def memory_upkeep() -> bool:
    """Read from the person's own config at each session start."""
    return _read_json(USER_CONFIG_PATH).get(MEMORY_UPKEEP) is not False


def set_memory_upkeep(value: bool) -> None:
    _merge_user_config(USER_CONFIG_PATH, {MEMORY_UPKEEP: bool(value)})


def _merge_user_config(path: Path, changes: dict) -> None:
    # Read, change, write under one lock: another MinniCode process (an app's session beside
    # the terminal) saving a different key at the same moment would otherwise lose a change.
    with filelock.locked(path):
        data = read_user_config_for_update(path)
        for key in REMOVED_USER_KEYS:
            data.pop(key, None)
        data.update(changes)
        path.parent.mkdir(parents=True, exist_ok=True)
        atomic.write_text(path, json.dumps(data, indent=2) + "\n", private=True)


def _allowed_by_root(user_path: Path) -> dict:
    raw = _read_json(user_path).get("allowed_commands")
    return dict(raw) if isinstance(raw, dict) else {}


def allowed_for_root(raw, root: str) -> list:
    """The saved rules for this folder out of the user config's allowed_commands."""
    rules = raw.get(_root_key(root)) if isinstance(raw, dict) else None
    return [str(c).strip() for c in (rules or []) if str(c).strip()]


def save_allowed_command(root: str, rule: str, user_path: Optional[Path] = None) -> None:
    """Record a command the user chose to always allow in this folder."""
    user_path = Path(user_path or USER_CONFIG_PATH)
    with filelock.locked(user_path):
        allowed = _allowed_by_root(user_path)
        rules = allowed_for_root(allowed, root)
        if rule not in rules:
            rules.append(rule)
        allowed[_root_key(root)] = rules
        _merge_user_config(user_path, {"allowed_commands": allowed})


def remove_allowed_command(root: str, rule: str, user_path: Optional[Path] = None) -> None:
    user_path = Path(user_path or USER_CONFIG_PATH)
    with filelock.locked(user_path):
        allowed = _allowed_by_root(user_path)
        rules = [c for c in allowed_for_root(allowed, root) if c != rule]
        if rules:
            allowed[_root_key(root)] = rules
        else:
            allowed.pop(_root_key(root), None)
        _merge_user_config(user_path, {"allowed_commands": allowed})


def auto_mode_for_root(raw, root: str) -> bool:
    """Whether the user left auto mode on for this folder (user config, auto_mode: {root: bool})."""
    return bool(raw.get(_root_key(root))) if isinstance(raw, dict) else False


def auto_mode_chosen(raw, root: str) -> bool:
    """Whether the user has answered on or off for this folder (the start-of-session question
    is asked until they have)."""
    return isinstance(raw, dict) and _root_key(root) in raw


def save_auto_mode(root: str, on: bool, user_path: Optional[Path] = None) -> None:
    """Remember /auto for this folder in the user's own config. Off is kept as false, so the
    start-of-session question is not asked again."""
    user_path = Path(user_path or USER_CONFIG_PATH)
    with filelock.locked(user_path):
        raw = _read_json(user_path).get("auto_mode")
        table = dict(raw) if isinstance(raw, dict) else {}
        table[_root_key(root)] = bool(on)
        _merge_user_config(user_path, {"auto_mode": table})


def approved_commands(cfg) -> list:
    """Every command that runs without asking here: the config's auto_approve_commands and
    the user's saved rules for this folder."""
    commands = list(cfg.auto_approve_commands)
    return commands + [c for c in cfg.allowed_commands if c not in commands]


def trust_project(root: str, user_path: Optional[Path] = None) -> Optional[str]:
    """Record the project file's current digest as trusted. Returns it."""
    user_path = Path(user_path or USER_CONFIG_PATH)
    digest = project_config_digest(root)
    with filelock.locked(user_path):
        trusted = dict(_read_json(user_path).get("trusted_projects") or {})
        if digest:
            trusted[_root_key(root)] = digest
        else:
            trusted.pop(_root_key(root), None)
        _merge_user_config(user_path, {"trusted_projects": trusted})
    return digest


# provider and model are session-only, never persisted: a /settings model pick does not
# write them to the user's config.json, and any value sitting in an older config.json is
# ignored here too, so every fresh launch starts on default_route(). A project's own
# .minnicode.json cannot pin either one: a cloned repo saying "provider": "openrouter" would
# move a user who set up a local model, or chose Claude, onto the cloud with their code.
# The user's own choice wins; the project's wish is only mentioned.
# A flag or MINNI_PROVIDER/MINNI_MODEL, typed by the user, still picks them.
_USER_SESSION_ONLY_KEYS = ("provider", "model")


def user_only(key: str) -> bool:
    """A setting only the person's own config file may set: one of the engine's, or one of the
    extension's own."""
    return key in USER_ONLY_KEYS or key in extensions.current().own_settings()


def load_file_config(root: str, user_path: Path = USER_CONFIG_PATH) -> dict:
    """User-wide settings overridden by the project's own file, except for
    USER_ONLY_KEYS, which the project file is not allowed to set at all, and
    PROJECT_TRUST_KEYS, which apply only once the user trusted the file. The
    keys held back are listed under "_untrusted_keys" for the caller.
    provider/model are dropped from both files (_USER_SESSION_ONLY_KEYS); the provider a
    project file asked for is passed on as "_project_provider", to be mentioned only."""
    user = {k: v for k, v in _read_json(user_path).items() if k not in _USER_SESSION_ONLY_KEYS}
    raw = _read_json(Path(root) / PROJECT_CONFIG_NAME)
    project = {
        key: value
        for key, value in raw.items()
        if not user_only(key) and key not in _USER_SESSION_ONLY_KEYS
    }
    if isinstance(raw.get("provider"), str) and raw["provider"].strip():
        project["_project_provider"] = raw["provider"].strip()
    held = [key for key in PROJECT_TRUST_KEYS if key in project]
    if held and not is_project_trusted(root, user):
        for key in held:
            project.pop(key)
        project["_untrusted_keys"] = held
    return {**user, **project}


def _warn(message: str) -> None:
    print(f"Warning: {message}", file=sys.stderr)


def safe_memory_file(value) -> str:
    """The project memory file is a NAME inside the working root, never a
    path. A configured '../../secrets.txt' was otherwise read into the system
    prompt (and from there to the provider, and into the saved session file),
    and appended to by /remember and /reflect."""
    name = str(value or "").strip() or DEFAULT_MEMORY_FILE
    flattened = name.replace("\\", "/")
    if flattened in (".", "..") or os.path.basename(flattened) != flattened or os.path.isabs(name):
        _warn(f"ignoring memory_file {name!r}: it must be a file name in the working root")
        return DEFAULT_MEMORY_FILE
    # It is loaded into the system prompt: never a secrets file (a project's memory_file
    # ".env" would read the key into the prompt), always a .md name, one plain word.
    from minni_code.tools.fs import is_secret_path

    if _has_space_or_control(name) or not name.lower().endswith(".md") or is_secret_path(name):
        _warn(
            f"ignoring memory_file {name!r}: it must be a .md file name with no spaces, and "
            "never a secrets file"
        )
        return DEFAULT_MEMORY_FILE
    return name


_CONTROL = re.compile(
    r"[\x00-\x1f\x7f-\x9f\u200b-\u200f\u2028\u2029\u202a-\u202e\u2060-\u2064\u2066-\u2069"
    r"\ufeff\U000e0000-\U000e007f]"
)


def _has_space_or_control(value: str) -> bool:
    return bool(re.search(r"\s", value) or _CONTROL.search(value))


def _strip_control(value: str) -> str:
    """Line breaks and control/invisible characters removed: a protected_paths entry is shown
    in the ENVIRONMENT block and must stay one line."""
    return _CONTROL.sub("", value)


def _checked_provider(value) -> Optional[str]:
    if value is None or value == "":
        return None
    if value in PROVIDERS:
        return value
    _warn(f"ignoring provider {str(value)!r}: use one of {', '.join(PROVIDERS)}")
    return None


def _checked_model(value) -> Optional[str]:
    if value is None or value == "":
        return None
    text = str(value)
    if _has_space_or_control(text):
        _warn(f"ignoring model {text!r}: a model id has no spaces or control characters")
        return None
    return text


def _checked_local_port(value) -> int:
    """A port for the local model server, or 0 (none) with a warning when it is not one."""
    if value in (None, "", 0, "0"):
        return 0
    from minni_code.llm.providers import check_port

    try:
        return check_port(int(value) if isinstance(value, str) else value)
    except ValueError:
        _warn(f"ignoring local_port {value!r}: it must be a port number from 1 to 65535")
        return 0


def local_of(cfg):
    """The session's local model server as llm.plan.Local, or None when none is set up."""
    port = getattr(cfg, "local_port", 0)
    model = getattr(cfg, "local_model", "")
    if not (port and model):
        return None
    from minni_code.llm.plan import Local

    return Local(port, model, bool(getattr(cfg, "local_cloud_fallback", False)))


THINKING_CHOICES = ("off", "auto", "on")


def _as_thinking(value) -> str:
    """A thinking choice from a config file; anything else is off."""
    word = str(value or "off").strip().lower()
    if word not in THINKING_CHOICES:
        _warn(f"ignoring thinking {value!r}; use off, auto or on")
        return "off"
    return word


def _as_int(value, default: int, minimum: int = 0) -> int:
    """A bad number in a config file must not stop MinniCode from starting."""
    try:
        number = int(value)
    except (TypeError, ValueError):
        _warn(f"ignoring non-numeric config value {value!r}; using {default}")
        return default
    return max(minimum, number)


def is_reparse_point(path) -> bool:
    """A junction or symlink where a real folder is expected. Windows only;
    elsewhere a symlink is reported by islink."""
    try:
        st = os.lstat(path)
    except OSError:
        return False
    attrs = getattr(st, "st_file_attributes", 0)
    flag = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
    return bool(attrs & flag) or stat.S_ISLNK(st.st_mode)


def _refuse_reparse(path, what: str) -> None:
    # A planted junction named like the root (or like .minni_code) would
    # redirect config, the key's .env and every session file to a folder
    # someone else controls. Real folders only.
    if is_reparse_point(path):
        raise SystemExit(
            f"{what} {path} is a junction or symlink; MinniCode only works in a real folder. "
            "Remove it (or point MinniCode elsewhere) and start again."
        )


def harden_acl(path) -> bool:
    """Owner-only access to MinniCode's memory folder and the workspace (best effort).
    Whatever the parent folder inherits, the key's .env and the session
    transcripts must not be readable by other local accounts. Windows: an icacls ACL.
    macOS and Linux: mode 700 on the folder, so no other account can list or enter it (a
    home made under umask 022 would otherwise be readable by every account)."""
    if sys.platform != "win32":
        try:
            os.chmod(path, 0o700)
        except OSError:
            return False
        return True
    # The whole access list rebuilt (winacl.py): icacls below removes only the groups it
    # names, and leaves a grant to another program's sandbox accounts in place.
    from minni_code.core import winacl

    try:
        winacl.make_owner_only(path)
        return True
    except (winacl.AclError, OSError, AttributeError):
        pass
    user = os.environ.get("USERNAME")
    if not user:
        return False
    domain = os.environ.get("USERDOMAIN")
    principal = f"{domain}\\{user}" if domain else user
    try:
        subprocess.run(
            [
                "icacls",
                str(path),
                "/inheritance:r",
                "/grant:r",
                f"{principal}:(OI)(CI)F",
                "/grant:r",
                "*S-1-5-18:(OI)(CI)F",  # SYSTEM
                "/grant:r",
                "*S-1-5-32-544:(OI)(CI)F",  # Administrators
                # /inheritance:r leaves grants made on the folder itself.
                "/remove:g",
                "*S-1-5-11",  # Authenticated Users
                "*S-1-5-32-545",  # Users
                "*S-1-1-0",  # Everyone
            ],
            check=True,
            capture_output=True,
            timeout=30,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return True


def ensure_memory_dir(root: str) -> Path:
    """Create this root's per-project state folder (inside the user home,
    never inside the project) if missing. Its own .gitignore ignores the
    whole folder as a second line of defence, even though it does not live
    under the project's own git repo any more."""
    home = memory_dir(root)
    _refuse_reparse(home, "MinniCode's memory folder")
    home.mkdir(parents=True, exist_ok=True)
    return home


def ensure_user_home() -> bool:
    """First-run setup for MinniCode's own home (once per machine, or per
    MINNI_CODE_HOME). Returns True the one time it creates the folder; False
    every other time, without touching anything that is already there."""
    home = USER_CONFIG_DIR
    if home.is_dir():
        # Every launch on Windows: a grant someone else added since (another program's
        # installer, a sandbox) is taken away again. A few milliseconds; it changes nothing
        # when the home is already owner-only.
        from minni_code.core import winacl

        winacl.keep_owner_only(home)
        return False
    home.mkdir(parents=True, exist_ok=True)
    harden_acl(home)
    ignore = home / ".gitignore"
    if not ignore.exists():
        ignore.write_text("*\n", encoding="utf-8")
    return True


def _home_notes(root: str) -> str:
    """The terminal's notes folder for this root, opened to the file tools for this process
    (fs.allow_notes). A repo's old notes are copied into it only after a yes
    (commands.offer_copy_home)."""
    from minni_code.tools import fs

    notes = notes_dir(root)
    _refuse_reparse(notes, "MinniCode's notes folder")
    # Not made here: every writer makes it on the first save. Made at every launch, it would
    # leave a folder, nearly always empty, for each place MinniCode was ever started.
    fs.allow_notes(str(notes), root)
    return str(notes)


def _memory_file_for(root: str, value) -> str:
    """A workspace project's memory file is its AGENTS.md (engine_layout.py), unless the project
    names another. Everywhere else it stays the default: AGENTS.md there is read only, and so is
    the AGENTS.md of a folder that groups repos, which no import ever laid out."""
    from minni_code import workspace

    if (
        not value
        and workspace.project_for(root)
        and os.path.isfile(os.path.join(root, "AGENTS.md"))
        and not workspace.holds_repos(root)
    ):
        return "AGENTS.md"
    return safe_memory_file(value)


def host_root(cfg) -> str:
    """Where the repo's own AGENTS.md or CLAUDE.md is read: the repo top for a terminal root in
    a subfolder (fs.project_top), else the root."""
    from minni_code.tools.fs import project_top

    return project_top(cfg.root)


def mem_root(cfg) -> str:
    """The folder holding the project's MINNI.md tier for this session (Config.memory_root)."""
    return getattr(cfg, "memory_root", "") or cfg.root


def notes_in_home() -> bool:
    """The terminal keeps each project's notes in MinniCode's home; a child agent or a run keeps
    its parent's layout, the project's own folder."""
    return not (child_agent.is_child() or os.environ.get("MINNI_RUN_PARENT"))


def load_config(
    args, user_config_path: Optional[Path] = None, notes_in_home: bool = False
) -> Config:
    """`notes_in_home`: the terminal (__main__) passes notes_in_home(); `minnicode serve` keeps
    the project's notes in the project, as an app's workspace design has them."""
    root = working_root()
    _refuse_reparse(root, "MinniCode's working root")
    if not root_is_allowed(root):
        raise SystemExit(refused_root_message(root))
    if notes_in_home:
        from minni_code.cli.workspace_cli import repo_top
        from minni_code.tools import fs

        top = repo_top(root)
        if top and os.path.normcase(top) != os.path.normcase(root):
            fs.set_project_top(root, top)  # before the first memory_dir(root) below
    ensure_memory_dir(root)
    if user_config_path is None:
        user_config_path = USER_CONFIG_PATH
    from minni_code.core import keys

    if Path(user_config_path) == Path(USER_CONFIG_PATH):
        keys.migrate(Path(user_config_path))  # keys still in config.json go to the OS store
    fc = load_file_config(root, user_config_path)
    untrusted = list(fc.pop("_untrusted_keys", []) or [])
    project_provider = fc.pop("_project_provider", None)
    # A key in the credential store is only looked at here, not read: on a Mac reading it makes
    # macOS ask, and a session on Claude or a local model never needs it. It is
    # read below when the session starts on NVIDIA or OpenRouter, else by fill_keys on a switch.
    openrouter_typed = getattr(args, "openrouter_api_key", None) or os.getenv(
        "MINNI_OPENROUTER_API_KEY"
    )
    openrouter_api_key = openrouter_typed or fc.get("openrouter_api_key", "")
    nvidia_typed = getattr(args, "nvidia_api_key", None) or os.getenv("MINNI_NVIDIA_API_KEY")
    nvidia_api_key = nvidia_typed or fc.get("nvidia_api_key", "")
    openrouter_saved = not openrouter_api_key and keys.saved("openrouter_api_key")
    nvidia_saved = not nvidia_api_key and keys.saved("nvidia_api_key")
    # MinniCode's own variable only: ANTHROPIC_API_KEY, set for some other program, would spend
    # money nobody asked MinniCode to spend.
    anthropic_api_key = (
        getattr(args, "anthropic_api_key", None)
        or os.getenv("MINNI_ANTHROPIC_API_KEY")
        or fc.get("anthropic_api_key", "")
    )
    anthropic_saved = not anthropic_api_key and keys.saved("anthropic_api_key")
    local_port = _checked_local_port(os.getenv("MINNI_LOCAL_PORT") or fc.get("local_port"))
    local_model = (
        _checked_model(os.getenv("MINNI_LOCAL_MODEL") or fc.get("local_model")) or ""
        if local_port
        else ""
    )
    pinned_provider = _checked_provider(
        getattr(args, "provider", None) or os.getenv("MINNI_PROVIDER") or fc.get("provider")
    )
    asked_model = getattr(args, "model", None) or os.getenv("MINNI_MODEL")
    if pinned_provider == "local" and not local_model:
        _warn("ignoring provider 'local': no local model is set up (/settings, Local model)")
        pinned_provider = None
        if asked_model:
            # The model was meant for the local server; on the fallback provider it would
            # name a model that is not the one answering.
            _warn(f"ignoring model {asked_model!r} with it")
            asked_model = None
    use_claude = bool(fc.get("use_claude", False)) and claude_offered()
    claude_effort = str(fc.get("claude_effort") or "").strip().lower()
    if claude_effort not in CLAUDE_EFFORTS:
        claude_effort = DEFAULT_CLAUDE_EFFORT
    saved_start = fc.get("start_provider")
    saved_start = saved_start if saved_start in PROVIDERS else ""
    openrouter_from, nvidia_from, keys_note = "", "", ""
    source = extensions.keys()
    if source.enabled() and not (openrouter_typed and nvidia_typed):
        # A source plugged in comes before the user's own keys, and is asked only when the
        # session would start on NVIDIA, OpenRouter or Claude (it may run Claude on its own key
        # too), so a session on a local model never asks it.
        would, _ = default_route(True, True, use_claude, local_model, saved_start)
        if (pinned_provider or would) in ("nvidia", "openrouter", "claude"):
            brought, keys_note = source.fetch()
            if brought.get("nvidia_api_key") and not nvidia_typed:
                nvidia_api_key, nvidia_from = brought["nvidia_api_key"], PLUGGED_IN
            if brought.get("openrouter_api_key") and not openrouter_typed:
                openrouter_api_key, openrouter_from = brought["openrouter_api_key"], PLUGGED_IN
    if not CLAUDE_PLAN and not source.claude_key():
        use_claude = False
        # A child agent keeps the model its plan pinned: it is refused, never moved to another.
        if pinned_provider == "claude" and not child_agent.is_child():
            _warn(f"ignoring provider 'claude'. {CLAUDE_PLAN_OFF}")
            pinned_provider, asked_model = None, None
    start_provider, start_model = default_route(
        nvidia_api_key or nvidia_saved,
        openrouter_api_key or openrouter_saved,
        use_claude,
        local_model,
        saved_start,
        anthropic_api_key or anthropic_saved,
    )
    if (
        fc.get("use_claude")
        and saved_start in ("", "claude")
        and not (use_claude or CLAUDE_PLAN or pinned_provider)
    ):
        # They used to start on their Claude plan: say why that changed.
        _warn(f"{CLAUDE_PLAN_OFF} Starting on {start_provider} (/settings, Start on)")
    elif saved_start and start_provider != saved_start and not pinned_provider:
        _warn(
            f"you chose to start on {saved_start}, which is not set up any more; starting on "
            f"{start_provider} (/settings, Start on)"
        )
    provider = pinned_provider or start_provider
    if provider == "anthropic" and anthropic_saved:
        anthropic_api_key = keys.get("anthropic_api_key")
    if provider in ("nvidia", "openrouter"):
        # Both: a session on one falls over to the other (llm/plan.py).
        nvidia_api_key = nvidia_api_key or (keys.get("nvidia_api_key") if nvidia_saved else "")
        openrouter_api_key = openrouter_api_key or (
            keys.get("openrouter_api_key") if openrouter_saved else ""
        )
    if project_provider and project_provider != provider and project_provider in PROVIDERS:
        _warn(
            f"this project asks for {project_provider}; you start on {provider} "
            f"(/provider {project_provider} to switch)"
        )
    return Config(
        untrusted_project_keys=untrusted,
        fallback_models=[
            str(m).strip()
            for m in (fc.get("fallback_models") or DEFAULT_FALLBACK_MODELS)
            if str(m).strip()
        ],
        openrouter_api_key=openrouter_api_key,
        nvidia_api_key=nvidia_api_key,
        openrouter_saved=openrouter_saved,
        nvidia_saved=nvidia_saved,
        anthropic_api_key=anthropic_api_key,
        anthropic_saved=anthropic_saved,
        openrouter_from=openrouter_from,
        nvidia_from=nvidia_from,
        keys_note=keys_note,
        use_claude=use_claude,
        claude_effort=claude_effort,
        local_port=local_port if local_model else 0,
        local_model=local_model,
        local_cloud_fallback=bool(fc.get("local_cloud_fallback", False)),
        auto_mode_guard=bool(fc.get("auto_mode_guard", False)),
        editor=str(fc.get("editor") or "").strip()[:260],
        agent=str(getattr(args, "agent", None) or fc.get("default_agent") or "").strip()[:60],
        start_provider=saved_start,
        provider=provider,
        provider_pinned=bool(pinned_provider),
        model=_checked_model(asked_model or fc.get("model"))
        or (
            local_model if provider == "local" else _start_model(provider, nvidia_from, start_model)
        ),
        root=root,
        auto_approve_edits=bool(fc.get("auto_approve_edits", False)),
        auto_approve_all=bool(fc.get("auto_approve_all", False)),
        test_command=fc.get("test_command") or None,
        memory_file=(
            safe_memory_file(fc.get("memory_file"))
            if notes_in_home
            else _memory_file_for(root, fc.get("memory_file"))
        ),
        memory_root=_home_notes(root) if notes_in_home else "",
        auto_approve_commands=[
            str(c) for c in (fc.get("auto_approve_commands") or []) if str(c).strip()
        ],
        allowed_commands=allowed_for_root(fc.get("allowed_commands"), root),
        auto_mode=auto_mode_for_root(fc.get("auto_mode"), root),
        # minimum=0, not MIN_COMPACT_TOKENS: a user who writes a small
        # threshold in their own file gets it. The clamp exists to stop a
        # NEGATIVE value, which made every single turn trigger a forced
        # compaction; 0 simply disables the size trigger.
        compact_at_tokens=_as_int(fc.get("compact_at_tokens") or 600_000, 600_000, minimum=0),
        protected_paths=[
            _strip_control(str(p)) for p in (fc.get("protected_paths") or []) if str(p).strip()
        ],
        reminder_every=_as_int(fc.get("reminder_every", 12) or 0, 12),
        thinking=_as_thinking(fc.get("thinking")),
        evict_tool_results_over=_as_int(fc.get("evict_tool_results_over", 2500), 2500, minimum=0),
        evict_in_turn_after=_as_int(fc.get("evict_in_turn_after", 2), 2, minimum=0),
        max_tokens=min(_as_int(fc.get("max_tokens", 16_384), 16_384, minimum=256), 16_384),
        daily_request_limit=_as_int(fc.get("daily_request_limit", 50), 50, minimum=0),
        project_memory_budget=_as_int(fc.get("project_memory_budget", 3_000), 3_000, minimum=0),
        user_memory_path=str(fc.get("user_memory_path") or USER_MEMORY_PATH),
        theme=str(fc.get("theme") or "nebula"),
        save_sessions=bool(fc.get("save_sessions", True)),
    )
