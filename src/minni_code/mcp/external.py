"""Other AI tools' MCP servers, read-only.

The configurations stay separate. MinniCode reads only the MCP part of each tool's own file:
Claude Code's `~/.claude.json` (the user's servers, and the ones Claude Code keeps there for
this project), Claude Desktop's `claude_desktop_config.json`, Cursor's `~/.cursor/mcp.json`, VS
Code's user `mcp.json`, Windsurf's `mcp_config.json`, Gemini CLI's `~/.gemini/settings.json` and
Codex's `~/.codex/config.toml`, plus each tool's file inside the project (`.mcp.json`,
`.cursor/mcp.json`, `.vscode/mcp.json`, `.gemini/settings.json`, `.codex/config.toml`), and the
MCP list of each plugin the person turned on (custom/plugins). No other
key of those files is kept, a missing or broken file gives none, and MinniCode never writes to
them. Env and header values are held only to be turned into `${NAME}` references on import and
are never shown: what a person sees is names, and a command line with any credential-looking
argument hidden.

`/mcp import` copies one server into MinniCode's own config. A file inside the project comes
from the repo, so its servers are shown but never imported: the person copies one by hand after
reading it, as they would any command a repo asks them to run. A child agent or a run reads none
of these files (it gets only the user's own MinniCode servers)."""

import os
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional
from urllib.parse import parse_qsl, urlsplit

from minni_code.core import config as config_module
from minni_code.mcp.secrets import is_secret_name, looks_secret

CLAUDE_USER_CONFIG = Path.home() / ".claude.json"
PROJECT_FILE = ".mcp.json"
HIDDEN = "[hidden]"
# Where the other tools' user files are looked for. None: the real home, and the OS's own
# folder for app settings (%APPDATA%, ~/Library/Application Support, $XDG_CONFIG_HOME). Tests
# point both at a scratch folder (tests/conftest.py), so no test reads the real profile.
HOME: Optional[Path] = None
APP_DATA: Optional[Path] = None
MAX_FILE_BYTES = 8 * 1024 * 1024  # a settings file bigger than this is not read

_REFERENCE = re.compile(r"\$\{[A-Za-z_][A-Za-z0-9_]*\}")
_ENV_PREFIXED = re.compile(r"\$\{env:([A-Za-z_][A-Za-z0-9_]*)\}")  # VS Code's
_BARE = re.compile(r"\$([A-Za-z_][A-Za-z0-9_]*)")  # Gemini CLI's $NAME
_PERCENT = re.compile(r"%([A-Za-z_][A-Za-z0-9_]*)%")  # and its %NAME% on Windows
_SCHEME = re.compile(r"(Bearer|Basic|Token|token)\s+(\S+)")
_ENV_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_VSCODE_INPUT = "${input:"


class ImportRefused(ValueError):
    """A server from another tool that is not copied; the message says why."""


@dataclass(frozen=True)
class Tool:
    id: str  # the prefix of /mcp import <tool>:<name>
    label: str


TOOLS = (
    Tool("claude-code", "Claude Code"),
    Tool("claude-desktop", "Claude Desktop"),
    Tool("cursor", "Cursor"),
    Tool("vscode", "VS Code"),
    Tool("windsurf", "Windsurf"),
    Tool("gemini", "Gemini CLI"),
    Tool("codex", "Codex"),
    # A plugin the person turned on (custom/plugins): its MCP list is one more
    # source for the same cards, each server on its own yes, every refusal below kept.
    Tool("plugin", "a plugin you use"),
)
LABELS = {t.id: t.label for t in TOOLS}


@dataclass(frozen=True)
class ExternalServer:
    name: str
    # "user", "local" (this project, kept in the tool's user file) or "project" (a file in the
    # project, from the repo: shown, never imported)
    scope: str
    kind: str  # "stdio", "http", "sse" or "ws" (the last two are listed, never imported)
    command: str = ""
    args: tuple = ()
    url: str = ""
    env: dict = field(default_factory=dict, repr=False)
    headers: dict = field(default_factory=dict, repr=False)
    tool: str = "claude-code"  # a TOOLS id
    where: str = ""  # the file it was read from, inside the project only (shown, holds no value)

    @property
    def env_names(self) -> tuple:
        return tuple(sorted(self.env))

    @property
    def header_names(self) -> tuple:
        return tuple(sorted(self.headers))

    @property
    def tool_label(self) -> str:
        return LABELS.get(self.tool, self.tool)

    @property
    def ref(self) -> str:
        """The name /mcp import takes for exactly this tool's entry."""
        return f"{self.tool}:{self.name}"

    def target(self) -> str:
        """The command line or URL, with anything that looks like a credential hidden."""
        if self.url:
            return shown_url(self.url)
        return " ".join([self.command, *shown_args(self.args)])


@dataclass(frozen=True)
class Found:
    """One server as /mcp and the Tools tab list it: the same command line or URL set up in
    one or more tools is one row. The first entry is the one a bare name imports."""

    servers: tuple

    @property
    def first(self) -> ExternalServer:
        return self.servers[0]

    @property
    def name(self) -> str:
        return self.first.name

    @property
    def scope(self) -> str:
        return self.first.scope

    @property
    def kind(self) -> str:
        return self.first.kind

    @property
    def tools(self) -> tuple:
        """The tools it is set up in, by label, each once, in TOOLS order."""
        ids = {s.tool for s in self.servers}
        return tuple(t.label for t in TOOLS if t.id in ids)

    def target(self) -> str:
        return self.first.target()


@dataclass
class Scan:
    servers: list
    notes: list


def mask_args(args) -> list:
    out, hide_next = [], False
    for arg in args:
        flag, eq, value = arg.partition("=")
        if hide_next or looks_secret(arg):
            out.append(HIDDEN)
        elif eq and flag.startswith("-") and is_secret_name(flag):
            out.append(f"{flag}={HIDDEN}")
        else:
            out.append(arg)
        hide_next = arg.startswith("-") and not eq and is_secret_name(arg)
    return out


def mask_url(url: str) -> str:
    try:
        parts = urlsplit(url)
    except ValueError:
        return HIDDEN
    if looks_secret(f"{parts.netloc}{parts.path}"):
        return HIDDEN
    query = parse_qsl(parts.query, keep_blank_values=True)
    if not any(is_secret_name(k) or looks_secret(v) for k, v in query):
        return url
    shown = "&".join(
        f"{k}={HIDDEN if is_secret_name(k) or looks_secret(v) else v}" for k, v in query
    )
    return f"{parts.scheme}://{parts.netloc}{parts.path}?{shown}"


# For the screen a credential is hidden on less than the shapes above, which also decide what an
# import refuses: a database's address with its password is the only way some servers take it.
_NAMES_ONE = tuple("key pwd pat token pass cookie bearer session secretid accesskeyid".split())
_LONG_RANDOM = re.compile(r"(?=[^/]*\d)(?=[^/]*[A-Za-z])[A-Za-z0-9_~+=-]{20,}")
_ADDRESS = re.compile(r"([\"']?)(?<![\w+.-])([a-z][a-z0-9+.-]*)://", re.IGNORECASE)
_WEB = ("http", "https", "ws", "wss", "ssh")
_HOST = re.compile(r"(?:(?:[\w-]+\.)+[\w-]+|localhost|\[[^\]]*\])(?::\d*)?")
# Each finds a name and ends where its value starts, so a name inside another's value is found too.
_QUOTED_NAME = re.compile(r"(\\*[\"'])(?P<name>[\w. -]+)\1\s*[:=]\s*(?=\S)")  # "password": "x"
_NAMED = re.compile(r"(?<![\w.-])(?P<name>[\w.-]+)=(?=\S)")
_HEADER = re.compile(r"(?P<before>(?<![^=\s\"'])[=\s\"']?)(?P<name>[\w.-]+)\s*:(?=\s*\S)(?!//)")
_WORDS_NAMED = re.compile(r"(?<![\w .-])(?P<name>[\w .-]+)=")  # Shared Access Key=
_FIRST_NAMED = re.compile(r"\s*(?P<name>[\w.-]+)=(?=[\s\S])")
_QUOTE = re.compile(r"\\*[\"']")
_BARE_VALUE = re.compile(  # up to a space, a `;`, a quote that ends a word, or the next `&name=`
    r"(?:[^;&\s\"']|&(?![\w.%-]+=)|[\"'](?![\s,)\]};&|]|$))+"
)
_JSON_VALUE = re.compile(r"[\[{][\s\S]*|[^,}\]\s]+")
_HEADER_WORD = re.compile(r"\s*(?:(?:Bearer|Basic|Token)\s+)?\S+", re.IGNORECASE)
_PIECE = re.compile(r"(?:[^;\"']|\"[^\"]*(?:\"|$)|'[^']*(?:'|$))+|;")
_RUNS_A_LINE = re.compile(r"-\w*c|/[ck]|-command", re.IGNORECASE)  # sh -c, cmd /c
_LOGIN_FLAGS = frozenset({"-u", "--user", "--proxy-user"})


def _hides(name: str) -> bool:
    flat = re.sub(r"[_\-. ]", "", name).lower()
    return is_secret_name(name) or flat.endswith(_NAMES_ONE)


def _without_login(scheme: str, body: str) -> str:
    """What follows `scheme://`, without its password. One that is not written as an address asks
    (a `/` or an `@` in it) ends at the last `@` before the host; where the host cannot be told,
    nothing after the name is shown. The host shown is always the one that is called."""
    main = re.split(r"[?#][\w.%\[\]-]+=", body, maxsplit=1)[0]
    if "@" not in main:
        return body
    end = re.search(r"[/?#\s]|$", main).start()
    authority, rest = main[:end], main[end:]
    name, colon, port = re.fullmatch(r"(\[[^\]]*\]|[^:]*)(:?)(.*)", authority, re.DOTALL).groups()
    web = scheme.lower().rpartition("+")[2] in _WEB
    login, at, host = authority.rpartition("@")
    if at:
        name, colon, _ = login.partition(":")
        if "@" not in rest or (web and _HOST.fullmatch(host)):
            return f"{name + colon if colon else ''}{HIDDEN}@{host}{body[end:]}"
    elif colon and port and not port.isdigit():
        return f"{name}:{HIDDEN}@{body[main.rindex('@') + 1 :]}"
    elif web:
        return body  # https://host:80/@scope/name
    return f"{name + colon if colon else ''}{HIDDEN}"


def _without_logins(text: str) -> str:
    out, at = [], 0
    for m in _ADDRESS.finditer(text):
        if m.start() < at:
            continue
        end = len(text)
        if m[1]:
            end = text.find(m[1], m.end())
            end = len(text) if end < 0 else end
        elif text[: m.start()].strip() and text[m.start() - 1 : m.start()] != "=":
            space = re.search(r"\s", text[m.end() :])
            end = m.end() + space.start() if space else end
        out += [text[at : m.end()], _without_login(m[2], text[m.end() : end])]
        at = end
    return "".join([*out, text[at:]])


def _without_values(text: str, names: re.Pattern, value: Callable) -> str:
    """`value` says from where to where the value after a found name goes."""
    out, at = [], 0
    for m in names.finditer(text):
        if m.start() >= at and _hides(m["name"]):
            start, end = value(m)
            out += [text[at:start], HIDDEN]
            at = end
    return "".join([*out, text[at:]])


def _value(m, bare: re.Pattern) -> tuple[int, int]:
    """In its quotes, to the one that closes them (`"a b"`, `'NAME=a b'`), or as `bare` reads it."""
    before = m.string[m.start() - 1 : m.start()]
    if before in ("'", '"') and before in m.string[m.end() :] and before:
        return m.end(), m.string.index(before, m.end())
    quote = _QUOTE.match(m.string, m.end())
    if quote:
        inside = re.compile(rf"(?:(?!{re.escape(quote[0])})(?:\\.|[^\\]))*", re.DOTALL)
        return quote.end(), inside.match(m.string, quote.end()).end()
    found = bare.match(m.string, m.end())
    return m.end(), found.end() if found else m.end()


def _without_pairs(text: str) -> Optional[str]:
    """`Server=db;Password=hunter 2;` without the password, or None when it is no such list."""
    pieces = _PIECE.findall(text)
    if ";" not in pieces or not all(
        p == ";" or not p.strip() or _WORDS_NAMED.match(p) for p in pieces[1:]
    ):
        return None
    return "".join(
        _without_values(p, _WORDS_NAMED, lambda m: (m.end(), len(m.string))) for p in pieces
    )


def _without_first(text: str) -> str:
    """An argument that is `NAME=value`, or `--env=NAME=value`: the value goes to its end."""
    m = _FIRST_NAMED.match(text)
    while m and not _hides(m["name"]):
        m = _FIRST_NAMED.match(text, m.end())
    return text[: m.end()] + HIDDEN if m else text


def _header_value(m, line: bool) -> tuple[int, int]:
    """To the end of the argument or of its quotes, or one word of a longer line."""
    text, start = m.string, m.end() + len(m.string[m.end() :]) - len(m.string[m.end() :].lstrip())
    if m["before"] in ("'", '"') and m["before"]:
        end = text.find(m["before"], start)
        return start, len(text) if end < 0 else end
    if not line and m["before"] in ("", "="):
        return start, len(text)
    return start, _HEADER_WORD.match(text, start).end()


def _shown(text: str, line: bool = False) -> str:
    """One argument or address, with the password in an address and each value under a name that
    says a credential hidden. `line`: it is a command line for a shell, whose other words show."""
    text = _without_logins(text)
    text = _without_values(text, _QUOTED_NAME, lambda m: _value(m, _JSON_VALUE))
    pairs = _without_pairs(text)
    text = pairs if pairs is not None else text if line else _without_first(text)
    text = _without_values(text, _NAMED, lambda m: _value(m, _BARE_VALUE))
    return _without_values(text, _HEADER, lambda m: _header_value(m, line))


def shown_args(args) -> list:
    """A server's arguments for the screen."""
    args = list(args)
    out = []
    for n, arg in enumerate(mask_args(args)):
        before = args[n - 1] if n else ""
        after_name = before.startswith("-") and "=" not in before and _hides(before.lstrip("-"))
        if after_name and not arg.startswith("-"):
            out.append(HIDDEN)
        elif before in _LOGIN_FLAGS and re.fullmatch(r"[^:/]*:(?!\d+$).+", arg, re.DOTALL):
            out.append(f"{arg.partition(':')[0]}:{HIDDEN}")
        else:
            out.append(_shown(arg, line=bool(_RUNS_A_LINE.fullmatch(before))))
    return out


def shown_url(url: str) -> str:
    """A server's address for the screen: a long random part of its path is a key too."""
    url = mask_url(url)
    address = re.match(r"([^/?#]*//[^/?#]*)([^?#]*)(.*)", url, re.DOTALL)
    if not address:
        return url
    place, path, rest = address.groups()
    path = "/".join(HIDDEN if _LONG_RANDOM.fullmatch(p) else p for p in path.split("/"))
    return _shown(place + path + rest)


def _strings(value) -> tuple:
    if not isinstance(value, list):
        return ()
    return tuple(str(v) for v in value if isinstance(v, (str, int, float)))


def _string_map(value) -> dict:
    if not isinstance(value, dict):
        return {}
    return {str(k): str(v) for k, v in value.items() if isinstance(v, (str, int, float))}


def _text(raw: dict, key: str) -> str:
    value = raw.get(key)
    return value if isinstance(value, str) else ""


# -- reading the files ----------------------------------------------------------------------


def _strip_jsonc(text: str) -> str:
    """JSON with comments and trailing commas (VS Code's and Gemini CLI's settings files) as
    plain JSON. Strings are copied as they are; a comment or a comma before } or ] goes."""
    out, i, n = [], 0, len(text)
    while i < n:
        c = text[i]
        if c == '"':
            j = i + 1
            while j < n and text[j] != '"':
                j += 2 if text[j] == "\\" else 1
            out.append(text[i : j + 1])
            i = j + 1
        elif text.startswith("//", i):
            j = text.find("\n", i)
            i = n if j < 0 else j
        elif text.startswith("/*", i):
            j = text.find("*/", i + 2)
            i = n if j < 0 else j + 2
        elif c == ",":
            j = i + 1
            while j < n and text[j] in " \t\r\n":
                j += 1
            if j < n and text[j] in "}]":
                i += 1
            else:
                out.append(c)
                i += 1
        else:
            out.append(c)
            i += 1
    return "".join(out)


def _read_text(path: Path) -> Optional[str]:
    try:
        path = Path(path)
        if not path.is_file() or path.stat().st_size > MAX_FILE_BYTES:
            return None
        return path.read_text(encoding="utf-8-sig")
    except (OSError, ValueError):
        return None


def _read_json(path: Path, comments: bool = False) -> dict:
    import json

    text = _read_text(path)
    if text is None:
        return {}
    try:
        data = json.loads(_strip_jsonc(text) if comments else text)
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def _read_toml(path: Path) -> dict:
    text = _read_text(path)
    if text is None:
        return {}
    import tomllib  # Python 3.11 and later; the caller checks

    try:
        data = tomllib.loads(text)
    except (tomllib.TOMLDecodeError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _entry(name, raw, scope: str, tool: str, where: str = "") -> Optional[ExternalServer]:
    """One JSON tool's entry: command and args, or a URL. Windsurf calls the URL serverUrl;
    Gemini CLI's httpUrl is streamable HTTP and its url the older SSE transport."""
    if not isinstance(raw, dict) or not isinstance(name, str) or not name.strip():
        return None
    command = _text(raw, "command")
    kind = raw.get("type") if raw.get("type") in ("stdio", "http", "sse", "ws") else None
    if raw.get("type") == "streamable-http":
        kind = "http"
    url = ""
    if tool == "gemini":
        url = _text(raw, "httpUrl")
        if url:
            kind = "http"
        elif _text(raw, "url"):
            url, kind = _text(raw, "url"), kind or "sse"
    elif tool == "windsurf":
        url = _text(raw, "serverUrl") or _text(raw, "url")
    else:
        url = _text(raw, "url")
    if not url and not command:
        return None
    if url:
        command = ""
    return ExternalServer(
        name=name,
        scope=scope,
        kind=kind or ("http" if url else "stdio"),
        command=command,
        args=_strings(raw.get("args")),
        url=url,
        env=_string_map(raw.get("env")),
        headers=_string_map(raw.get("headers")),
        tool=tool,
        where=where,
    )


def _json_entries(data, key: str, scope: str, tool: str, where: str = "") -> list:
    servers = data.get(key) if isinstance(data, dict) else None
    if not isinstance(servers, dict):
        return []
    out = []
    for name, raw in servers.items():
        found = _entry(name, raw, scope, tool, where)
        if found is not None:
            out.append(found)
    return out


def _codex_entries(data, scope: str, where: str = "") -> list:
    """Codex's `[mcp_servers.<name>]` tables. Its names-only fields become references at once:
    env_vars (variables passed through), bearer_token_env_var and env_http_headers."""
    servers = data.get("mcp_servers") if isinstance(data, dict) else None
    if not isinstance(servers, dict):
        return []
    out = []
    for name, raw in servers.items():
        if not isinstance(raw, dict) or not isinstance(name, str) or not name.strip():
            continue
        command, url = _text(raw, "command"), _text(raw, "url")
        if not command and not url:
            continue
        env = _string_map(raw.get("env"))
        for var in _strings(raw.get("env_vars")):
            if _ENV_NAME.fullmatch(var):
                env.setdefault(var, f"${{{var}}}")
        headers = _string_map(raw.get("http_headers"))
        for header, var in _string_map(raw.get("env_http_headers")).items():
            if _ENV_NAME.fullmatch(var):
                headers[header] = f"${{{var}}}"
        bearer = _text(raw, "bearer_token_env_var")
        if bearer and _ENV_NAME.fullmatch(bearer):
            headers["Authorization"] = f"Bearer ${{{bearer}}}"
        out.append(
            ExternalServer(
                name=name,
                scope=scope,
                kind="http" if url else "stdio",
                command="" if url else command,
                args=() if url else _strings(raw.get("args")),
                url=url,
                env=env if not url else {},
                headers=headers if url else {},
                tool="codex",
                where=where,
            )
        )
    return out


def _home() -> Path:
    return Path(HOME) if HOME is not None else Path.home()


def _app_data() -> Path:
    """The OS's folder for app settings: Claude Desktop's and VS Code's files live under it."""
    if APP_DATA is not None:
        return Path(APP_DATA)
    if os.name == "nt":
        found = os.environ.get("APPDATA")
        return Path(found) if found else _home() / "AppData" / "Roaming"
    if sys.platform == "darwin":
        return _home() / "Library" / "Application Support"
    found = os.environ.get("XDG_CONFIG_HOME")
    return Path(found) if found else _home() / ".config"


def _settings_dir() -> Path:
    """Windsurf's own folder for settings: %APPDATA% on Windows, else $XDG_CONFIG_HOME or
    ~/.config, macOS included."""
    if APP_DATA is not None:
        return Path(APP_DATA)
    if os.name == "nt":
        return _app_data()
    found = os.environ.get("XDG_CONFIG_HOME")
    return Path(found) if found else _home() / ".config"


def _codex_home() -> Path:
    found = os.environ.get("CODEX_HOME")
    return Path(found) if found else _home() / ".codex"


def _copilot_home() -> Path:
    found = os.environ.get("COPILOT_HOME")
    return Path(found) if found else _home() / ".copilot"


def _claude_path() -> Path:
    # The Claude Code file follows the scratch home when a test or rig sets one.
    if HOME is not None and CLAUDE_USER_CONFIG == Path.home() / ".claude.json":
        return _home() / ".claude.json"
    return Path(CLAUDE_USER_CONFIG)


def user_files() -> list:
    """(tool id, path, key of its servers) of each tool's user file, whether or not it exists.
    VS Code has two: its profile's mcp.json (`servers`) and Copilot's mcp-config.json, the
    file that replaces it (`mcpServers`). Windsurf keeps its own file and the older one it
    still reads. Codex's key is the TOML table `mcp_servers`."""
    windsurf = _home() / ".codeium"
    return [
        ("claude-code", _claude_path(), "mcpServers"),
        ("claude-desktop", _app_data() / "Claude" / "claude_desktop_config.json", "mcpServers"),
        ("cursor", _home() / ".cursor" / "mcp.json", "mcpServers"),
        ("vscode", _app_data() / "Code" / "User" / "mcp.json", "servers"),
        ("vscode", _copilot_home() / "mcp-config.json", "mcpServers"),
        ("windsurf", _settings_dir() / "devin" / "mcp_config.json", "mcpServers"),
        ("windsurf", windsurf / "windsurf" / "mcp_config.json", "mcpServers"),
        ("windsurf", windsurf / "windsurf-next" / "mcp_config.json", "mcpServers"),
        ("gemini", _home() / ".gemini" / "settings.json", "mcpServers"),
        ("codex", _codex_home() / "config.toml", "mcp_servers"),
    ]


# Each tool's file inside a project: a repo file, shown and never imported. The project's
# .mcp.json is Claude Code's, and VS Code's newer files read it too.
PROJECT_FILES = (
    ("claude-code", PROJECT_FILE, "mcpServers"),
    ("cursor", ".cursor/mcp.json", "mcpServers"),
    ("vscode", ".vscode/mcp.json", "servers"),
    ("gemini", ".gemini/settings.json", "mcpServers"),
    ("codex", ".codex/config.toml", "mcp_servers"),
)
_COMMENTS = ("vscode", "gemini", "windsurf", "cursor")
CODEX_NEEDS_TOML = (
    "Codex's MCP servers (~/.codex/config.toml) are not listed: MinniCode reads TOML on "
    "Python 3.11 and later, and this one is {version}"
)


def _same_path(a: str, b: str) -> bool:
    try:
        return os.path.normcase(os.path.realpath(a)) == os.path.normcase(os.path.realpath(b))
    except (OSError, ValueError):
        return False


def _has_toml() -> bool:
    return sys.version_info >= (3, 11)


def scan(root: str, claude_path: Optional[Path] = None) -> Scan:
    """Every other tool's servers for this project: each tool's user file in TOOLS order (with
    Claude Code's servers kept for this project), then each tool's file in the project. A
    missing or broken file gives none; a child agent or a run reads nothing."""
    from minni_code.safety import child_rules as rules

    if rules.is_child():
        return Scan([], [])
    found: list = []
    notes: list = []
    seen: set = set()
    for tool, path, key in user_files():
        if path in seen:
            continue  # one folder for two settings dirs (a test, or $XDG on Windows)
        seen.add(path)
        if tool == "claude-code":
            user = config_module._read_json(Path(claude_path or path))
            found += _json_entries(user, "mcpServers", "user", tool)
            projects = user.get("projects")
            for key, project in projects.items() if isinstance(projects, dict) else []:
                if isinstance(key, str) and _same_path(key, root):
                    found += _json_entries(project, "mcpServers", "local", tool)
        elif tool == "codex":
            if not _has_toml():
                if Path(path).is_file():
                    version = ".".join(str(n) for n in sys.version_info[:2])
                    notes.append(CODEX_NEEDS_TOML.format(version=version))
                continue
            found += _codex_entries(_read_toml(path), "user")
        else:
            data = _read_json(path, comments=tool in _COMMENTS)
            found += _json_entries(data, key, "user", tool)
    found += _plugin_entries()
    for tool, rel, key in PROJECT_FILES:
        path = Path(root) / rel
        if tool == "codex":
            if _has_toml():
                found += _codex_entries(_read_toml(path), "project", rel)
            continue
        data = _read_json(path, comments=tool in _COMMENTS)
        found += _json_entries(data, key, "project", tool, rel)
    return Scan(found, notes)


def _plugin_entries() -> list:
    """The MCP servers of each plugin the person turned on and whose files are unchanged since
    (custom/plugins.mcp_servers): offered as the user's, imported only through import_entry."""
    from minni_code.custom import plugins

    out = []
    for _plugin, name, raw in plugins.mcp_servers():
        entry = _entry(name, raw, "user", "plugin")
        if entry is not None:
            out.append(entry)
    return out


def read(root: str, claude_path: Optional[Path] = None) -> list:
    """Every other tool's server for this project (scan's list, without its notes)."""
    return scan(root, claude_path).servers


def group(servers) -> list:
    """One Found per command line or URL: the same server set up in several tools is one row.
    A project file's servers are grouped apart from the user's, so a repo row stays a repo row."""
    rows: dict = {}
    for server in servers:
        key = (server.scope == "project", _target_key(server.command, server.args, server.url))
        rows.setdefault(key, []).append(server)
    return [Found(tuple(members)) for members in rows.values()]


def find(root: str, name: str) -> Optional[ExternalServer]:
    """The entry /mcp import <name> means: `<tool>:<name>` names one tool's; a bare name must
    mean one server, or ImportRefused says which to pick."""
    return pick(read(root), name)


def pick(servers, name: str) -> Optional[ExternalServer]:
    tool, colon, rest = name.partition(":")
    if colon and tool in LABELS:
        for match in (lambda s: s.name == rest, lambda s: slug(s.name) == rest):
            hits = [s for s in servers if s.tool == tool and match(s)]
            if hits:
                return next((s for s in hits if s.scope != "project"), hits[0])
        return None
    for match in (lambda s: s.name == name, lambda s: slug(s.name) == name):
        rows = [f for f in group(servers) if any(match(s) for s in f.servers)]
        # A repo file's row is never imported, so a user row of the same name is the one meant.
        rows = [f for f in rows if f.scope != "project"] or rows[:1]
        if len(rows) > 1:
            refs = " or ".join(next(s for s in f.servers if match(s)).ref for f in rows)
            raise ImportRefused(
                f"{name} names different servers in your other tools: /mcp import {refs}"
            )
        if rows:
            members = [s for s in rows[0].servers if match(s)]
            return next((s for s in members if s.scope != "project"), members[0])
    return None


def slug(name: str) -> str:
    """Another tool's name as a MinniCode server name (`My_Server` is `my-server`)."""
    flat = re.sub(r"[^a-z0-9-]", "", re.sub(r"[_\s.]+", "-", name.lower()))
    return re.sub(r"-{2,}", "-", flat).strip("-")[:32]


def _target_key(command: str, args, url: str) -> tuple:
    from minni_code.mcp.servers import target_key

    return target_key(command, args, url)


def matches(spec, server: ExternalServer) -> bool:
    """The same server set up in both: the same URL or command line as servers.target_key
    reads them (npx and npx.cmd, a host in any case, a trailing slash). A shared name alone is
    not the same server: that one is listed, its card saying the name is taken (name_taken)."""
    from minni_code.mcp.servers import same_target

    return same_target(spec, server)


def name_taken(server: ExternalServer, specs) -> str:
    """Why `server` cannot be imported under its name: a different MinniCode server has it.
    "" when the name is free or that server is this one."""
    from minni_code.mcp.servers import name_taken as taken

    name = slug(server.name)
    for spec in specs:
        if spec.name == name and not matches(spec, server):
            return taken(name, "builtin" if spec.builtin else spec.source)
    return ""


def _as_reference(value: str) -> Optional[str]:
    """A value that names a variable, as MinniCode's `${NAME}`: VS Code's `${env:NAME}` and
    Gemini CLI's `$NAME` and `%NAME%` are the same variable. None for anything else."""
    if _REFERENCE.fullmatch(value):
        return value
    for pattern in (_ENV_PREFIXED, _BARE, _PERCENT):
        found = pattern.fullmatch(value)
        if found:
            return f"${{{found.group(1)}}}"
    return None


def _reference(value: str, name: str) -> str:
    """A value as a `${NAME}` reference. One that already names a variable (with at most a
    Bearer-like scheme before it) is kept; a scheme is kept and the rest referenced. A VS Code
    `${input:id}` is a value VS Code asks for and keeps itself, so it is a key to fill."""
    stripped = value.strip()
    kept = _as_reference(stripped)
    if kept is not None:
        return kept if kept != stripped else value
    scheme = _SCHEME.fullmatch(stripped)
    if scheme:
        kept = _as_reference(scheme.group(2))
        if kept is not None:
            return f"{scheme.group(1)} {kept}"
        return f"{scheme.group(1)} ${{{name}}}"
    return f"${{{name}}}"


def _variable(prefix: str, key: str) -> str:
    return f"{prefix}_{re.sub(r'[^A-Za-z0-9]+', '_', key).strip('_').upper()}"


def import_entry(server: ExternalServer) -> tuple:
    """(MinniCode name, config entry, variables the entry names) for one other tool's server,
    with every env and header value a `${NAME}` reference. Raises ImportRefused."""
    where = server.where or PROJECT_FILE
    if server.scope == "project":
        raise ImportRefused(
            f"{server.name} is in this project's {where}, a file from the repo: read it and "
            f'add the server by hand under "mcp_servers" if you want it'
        )
    if server.kind == "sse":
        raise ImportRefused(
            f"{server.name} uses the older HTTP+SSE transport, which MinniCode does not speak"
        )
    if server.kind == "ws":
        raise ImportRefused(
            f"{server.name} uses a WebSocket transport, which MinniCode does not speak"
        )
    name = slug(server.name)
    if not name:
        raise ImportRefused(f"{server.name!r} has no letters or digits to name it by")
    for i, arg in enumerate(server.args):
        if _VSCODE_INPUT in arg or _ENV_PREFIXED.search(arg):
            raise ImportRefused(
                f"argument {i + 1} of {server.name} is filled in by {server.tool_label} when "
                "it starts, and MinniCode cannot: give it to the server as an environment "
                "variable instead, then import again"
            )
    for i, arg in enumerate(mask_args(server.args)):
        if HIDDEN in arg:
            raise ImportRefused(
                f"argument {i + 1} of {server.name} looks like a key or token, and MinniCode "
                "keeps those out of its config: give it to the server as an environment "
                "variable instead, then import again"
            )
    if server.url and mask_url(server.url) != server.url:
        raise ImportRefused(
            f"the URL of {server.name} carries what looks like a key or token; put it in a "
            "header instead, then import again"
        )
    if server.url and (_VSCODE_INPUT in server.url or "${" in server.url):
        raise ImportRefused(
            f"the URL of {server.name} is filled in by {server.tool_label} when it starts, "
            "and MinniCode cannot: write the full URL, then import again"
        )
    prefix = name.upper().replace("-", "_")
    entry: dict = {}
    if server.url:
        entry["url"] = server.url
    else:
        entry["command"] = server.command
        if server.args:
            entry["args"] = list(server.args)
    env = {
        k: _reference(v, k if _ENV_NAME.fullmatch(k) else _variable(prefix, k))
        for k, v in server.env.items()
    }
    headers = {
        k: _reference(
            v, f"{prefix}_TOKEN" if k.lower() == "authorization" else _variable(prefix, k)
        )
        for k, v in server.headers.items()
    }
    if env:
        entry["env"] = env
    if headers:
        entry["headers"] = headers
    names = sorted(
        {m[2:-1] for v in [*env.values(), *headers.values()] for m in _REFERENCE.findall(v)}
    )
    return name, entry, names


# -- new servers ----------------------------------------------------------------------------

SEEN_FILE = "mcp_seen.json"
MAX_SEEN = 2000  # fingerprints kept, oldest dropped first


def fingerprint(server: ExternalServer) -> str:
    """A server as listed: its tool, its name there and its command line or URL, hashed. Never
    a value, never an env or header name."""
    import hashlib
    import json

    key = [server.tool, server.name, list(_target_key(server.command, server.args, server.url))]
    body = json.dumps(key, separators=(",", ":"), default=list)
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


def _seen_path() -> Path:
    return config_module.user_home_dir() / SEEN_FILE


def seen() -> list:
    """The fingerprints of every server listed and marked seen, oldest first."""
    data = config_module._read_json(_seen_path())
    found = data.get("seen")
    return [f for f in found if isinstance(f, str)] if isinstance(found, list) else []


def mark_seen(servers) -> None:
    """Remember these servers as seen, in MinniCode's home (atomic.py), never another tool's."""
    import json

    from minni_code.core import atomic

    known = seen()
    new = [fingerprint(s) for s in servers]
    added = [f for f in dict.fromkeys(new) if f not in set(known)]
    if not added:
        return
    kept = (known + added)[-MAX_SEEN:]
    atomic.write_text(_seen_path(), json.dumps({"seen": kept}), private=True)


def is_new(row: Found, known) -> bool:
    """A row not seen before: one of its tools' entries was never marked seen. A repo file's
    row is never new, since it is never imported."""
    if row.scope == "project":
        return False
    known = set(known)
    return any(fingerprint(s) not in known for s in row.servers)
