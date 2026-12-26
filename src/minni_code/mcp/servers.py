"""MCP servers: configuration, lifecycle and saved tool lists.

User servers live under `mcp_servers` in MinniCode's home `config.json`; project servers in
the project's `.minnicode.json`, a PROJECT_TRUST_KEY, so they are listed but never started
until the user ran /trust on that exact file. A server is started only when asked, never at
launch. Every successful listing is saved in MinniCode's home under a hash of what defines the
server (command, args, URL, env and header names), so a later session can show the list
without starting anything."""

import atexit
import hashlib
import json
import os
import re
import shutil
import sys
import threading
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Callable, Optional

from minni_code import __version__, extensions
from minni_code.core import atomic, filelock
from minni_code.core import config as config_module
from minni_code.mcp.client import McpError
from minni_code.mcp.http import HttpTransport, url_problem
from minni_code.mcp.oauth import NeedsSignIn
from minni_code.mcp.runners import outside_the_project
from minni_code.mcp.stdio import Log, StdioTransport

# The revision MinniCode asks for, and the ones it accepts when a server answers with its own.
PROTOCOL_VERSION = "2025-11-25"
KNOWN_VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
# The 2026-07-28 spec dropped the opening handshake. A server that speaks only that or later
# refuses `initialize` with one of these: unsupported protocol version, header mismatch, method
# not found. It names what it speaks in the error's data.supported, or leaves it out.
NO_HANDSHAKE = (-32022, -32020, -32601)
HANDSHAKE_TIMEOUT_S = 30
CALL_TIMEOUT_S = 120
DESCRIPTION_MAX = 120
MAX_PAGES = 50

_NAME = re.compile(r"[a-z0-9-]{1,32}")
_REFERENCE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")
# What cmd.exe re-reads in the arguments of a .cmd or .bat file, which Windows always runs
# through it, shell or not.
_BATCH_UNSAFE = re.compile(r'["&|<>^%!\r\n]')


def valid_name(name) -> bool:
    """A name parse_spec takes: 1 to 32 lowercase letters, digits or dashes."""
    return isinstance(name, str) and bool(_NAME.fullmatch(name))


class McpConfigError(ValueError):
    """One server entry in a config file is not usable; the message says why."""


@dataclass(frozen=True)
class ServerSpec:
    name: str
    source: str  # "user" or "project"
    command: str = ""
    args: tuple = ()
    url: str = ""
    env: dict = field(default_factory=dict)
    headers: dict = field(default_factory=dict)
    description: str = ""
    triggers: tuple = ()
    auto_approve: tuple = ()
    trusted: bool = True
    auth: str = ""  # "oauth" (browser sign-in) or "github" (gh login or a saved token)
    client_id: str = ""
    builtin: bool = False  # an extension's own (extensions.mcp_server): never from a config file

    @property
    def kind(self) -> str:
        return "http" if self.url else "stdio"

    def command_line(self) -> str:
        return self.url or " ".join([self.command, *self.args])


def _strings(value, what: str, name: str) -> tuple:
    if value is None:
        return ()
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise McpConfigError(f"MCP server {name}: {what} must be a list of strings")
    return tuple(value)


def _string_map(value, what: str, name: str) -> dict:
    if value is None:
        return {}
    if not isinstance(value, dict) or not all(
        isinstance(k, str) and isinstance(v, str) for k, v in value.items()
    ):
        raise McpConfigError(f"MCP server {name}: {what} must map names to strings")
    return dict(value)


def clean_description(text: str) -> str:
    """One line for the system prompt, written by the user or a trusted project: no line
    breaks or control characters, no fence lookalikes, at most DESCRIPTION_MAX characters."""
    from minni_code.memory.loader import one_line

    flat = re.sub(r"={3,}", "=", one_line(text)).strip()
    return flat[:DESCRIPTION_MAX].rstrip()


def parse_spec(name: str, raw, source: str) -> ServerSpec:
    if not valid_name(name):
        raise McpConfigError(
            f"MCP server name {name!r}: use 1 to 32 lowercase letters, digits or dashes"
        )
    if not isinstance(raw, dict):
        raise McpConfigError(f"MCP server {name}: the entry must be an object")
    command, url = raw.get("command"), raw.get("url")
    if bool(command) == bool(url):
        raise McpConfigError(f"MCP server {name}: give exactly one of command or url")
    if command is not None and not isinstance(command, str):
        raise McpConfigError(f"MCP server {name}: command must be a string")
    if url is not None and not isinstance(url, str):
        raise McpConfigError(f"MCP server {name}: url must be a string")
    if url and url_problem(url):
        raise McpConfigError(f"MCP server {name}: {url_problem(url)}")
    description = raw.get("description") or ""
    if not isinstance(description, str):
        raise McpConfigError(f"MCP server {name}: description must be a string")
    auth = raw.get("auth") or ""
    if auth not in ("", "oauth", "github"):
        raise McpConfigError(f'MCP server {name}: auth must be "oauth", "github" or left out')
    if auth and not url:
        raise McpConfigError(f"MCP server {name}: auth {auth} needs a url")
    if auth == "github":
        from minni_code.mcp import github

        # The GitHub token goes to GitHub's own MCP server and nowhere else.
        if not github.url_ok(url):
            raise McpConfigError(f'MCP server {name}: auth "github" works only with {github.URL}')
    client_id = raw.get("client_id") or ""
    if not isinstance(client_id, str):
        raise McpConfigError(f"MCP server {name}: client_id must be a string")
    triggers = tuple(t.strip().lower() for t in _strings(raw.get("triggers"), "triggers", name))
    # auto_approve is the user's alone: a project file asking for it is ignored, like the
    # other user-only keys.
    auto = _strings(raw.get("auto_approve"), "auto_approve", name) if source == "user" else ()
    return ServerSpec(
        name=name,
        source=source,
        command=command or "",
        args=_strings(raw.get("args"), "args", name),
        url=url or "",
        env=_string_map(raw.get("env"), "env", name),
        headers=_string_map(raw.get("headers"), "headers", name),
        description=clean_description(description),
        triggers=tuple(t for t in triggers if t),
        auto_approve=auto,
        auth=auth,
        client_id=client_id,
    )


def _entries(data: dict) -> dict:
    servers = data.get("mcp_servers")
    return servers if isinstance(servers, dict) else {}


def load_specs(root: str, user_path: Optional[Path] = None) -> tuple[list, list]:
    """(every configured server, notes about entries that were skipped). User servers first;
    a project server with a user server's name is skipped."""
    user_path = Path(user_path or config_module.USER_CONFIG_PATH)
    user = config_module._read_json(user_path)
    project = config_module._read_json(Path(root) / config_module.PROJECT_CONFIG_NAME)
    trusted = config_module.is_project_trusted(root, user)
    specs: list = []
    notes: list = []
    for source, data in (("user", user), ("project", project)):
        for name, raw in _entries(data).items():
            if any(s.name == name for s in specs):
                notes.append(f"project server {name} skipped: a user server has that name")
                continue
            try:
                spec = parse_spec(name, raw, source)
            except McpConfigError as e:
                notes.append(str(e))
                continue
            if source == "project" and not trusted:
                spec = ServerSpec(**{**spec.__dict__, "trusted": False})
            specs.append(spec)
    return specs, notes


def env_references(names) -> dict:
    """{NAME: "${NAME}"} for each variable name: an added entry names variables, never values."""
    out = {}
    for name in names or ():
        if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name):
            raise McpConfigError(f"env: {name!r} is not a variable name")
        out[name] = "${" + name + "}"
    return out


def add_user_entry(
    name: str, raw: dict, path: Optional[Path] = None, root: Optional[str] = None
) -> ServerSpec:
    """Check one new entry and write it to the user's config.json; an existing name is never
    overwritten, and a server MinniCode already has under any name is never added again.
    Every add goes through it: /mcp add, the Tools tab's form and import card, /mcp import,
    and mcp_add after the user's typed y. `root` is the session's project, whose
    .minnicode.json servers count too."""
    spec = parse_spec(name, raw, "user")
    path = Path(path or config_module.USER_CONFIG_PATH)
    with filelock.locked(path):
        entries = check_free(name, raw, path, root)
        config_module._merge_user_config(path, {"mcp_servers": {**entries, name: raw}})
    return spec


def have_message(spec) -> str:
    """already_have's words for a server MinniCode has (a ServerSpec)."""
    text = DUPLICATE_PROJECT if spec.source == "project" else DUPLICATE
    return text.format(name=spec.name)


def set_user_description(name: str, text: str, path: Optional[Path] = None) -> tuple:
    """Only the description of one of the user's own servers, as clean_description makes it;
    "" removes it. Every other field stays as written. (old, new). Called only from the
    person's own /mcp add --description and the Tools tab's Edit, never from a model tool."""
    path = Path(path or config_module.USER_CONFIG_PATH)
    new = clean_description(text)
    with filelock.locked(path):
        entries = dict(_entries(config_module.read_user_config_for_update(path)))
        entry = entries.get(name)
        if not isinstance(entry, dict):
            raise McpConfigError(f"{name} is not one of your MCP servers; /mcp lists them")
        entry = dict(entry)
        old = clean_description(str(entry.get("description") or ""))
        if new:
            entry["description"] = new
        else:
            entry.pop("description", None)
        config_module._merge_user_config(path, {"mcp_servers": {**entries, name: entry}})
    return old, new


_LAUNCHER = re.compile(r"\.(exe|cmd|bat|ps1)$", re.IGNORECASE)
_DEFAULT_PORTS = {"http": 80, "https": 443}
DUPLICATE = "MinniCode already has this server, as {name}. /mcp lists it."
DUPLICATE_PROJECT = (
    "MinniCode already has this server, as {name} in this project's .minnicode.json. "
    "/mcp lists it."
)


def _url_key(url: str) -> str:
    """A URL as written but for what names the same place: scheme and host in lower case, no
    default port, no trailing slash. The path and query stay as written."""
    from urllib.parse import urlsplit, urlunsplit

    try:
        parts = urlsplit(url.strip())
        host, port = parts.hostname or "", parts.port
    except ValueError:
        return url.strip().rstrip("/")
    scheme = parts.scheme.lower()
    if ":" in host:
        host = f"[{host}]"
    user = parts.netloc.rpartition("@")[0]
    netloc = (f"{user}@" if user else "") + host
    if port is not None and port != _DEFAULT_PORTS.get(scheme):
        netloc += f":{port}"
    return urlunsplit((scheme, netloc, parts.path.rstrip("/"), parts.query, parts.fragment))


def _program(command: str) -> str:
    """A command's program as one name: no folder, lower case, no Windows launcher extension,
    so npx, npx.cmd and C:\\Program Files\\nodejs\\npx.cmd are one program."""
    base = re.split(r"[\\/]", command.strip())[-1].lower()
    return _LAUNCHER.sub("", base)


def target_key(command: str, args, url: str) -> tuple:
    """What makes two MCP server entries the same server, whatever they are named: the URL
    (_url_key), or the program (_program) and the arguments exactly."""
    if url:
        return ("url", _url_key(url))
    return ("cmd", _program(command), tuple(args or ()))


def same_target(a, b) -> bool:
    """Two entries (a ServerSpec, another tool's server, anything with command, args and url)
    are the same server."""
    return target_key(a.command, a.args, a.url) == target_key(b.command, b.args, b.url)


def _project_specs(root: Optional[str], user_names) -> list:
    """The servers of the project's .minnicode.json MinniCode lists (load_specs skips one a
    user server's name hides), trusted or not."""
    if not root:
        return []
    data = config_module._read_json(Path(root) / config_module.PROJECT_CONFIG_NAME)
    found = []
    for name, raw in _entries(data).items():
        if name in user_names:
            continue
        try:
            found.append(parse_spec(name, raw, "project"))
        except McpConfigError:
            continue
    return found


def already_have(raw: dict, entries: dict, root: Optional[str] = None) -> str:
    """Why `raw` would be a second copy of a server MinniCode has (the user's `entries`, then
    the project's), naming the one there; "" when it is new."""
    try:
        new = parse_spec("new", raw, "user")
    except McpConfigError:
        return ""
    for name, entry in entries.items():
        try:
            spec = parse_spec(name, entry, "user")
        except McpConfigError:
            continue
        if same_target(spec, new):
            return have_message(spec)
    for spec in _project_specs(root, entries):
        if same_target(spec, new):
            return have_message(spec)
    return ""


def check_free(name: str, raw: dict, path: Optional[Path] = None, root=None) -> dict:
    """The user's servers, after refusing a server MinniCode already has (already_have) and a
    name already among them: checked before a question (a description, a y), and again by
    add_user_entry under config.json's lock before it writes."""
    path = Path(path or config_module.USER_CONFIG_PATH)
    entries = dict(_entries(config_module.read_user_config_for_update(path)))
    why = already_have(raw, entries, root)
    if why:
        raise McpConfigError(why)
    return check_name_free(name, path, entries)


NAME_TAKEN = (
    "MinniCode already has a different server named {name}, so this one cannot be imported "
    "under that name. /mcp remove {name} first, or add this one under another name with "
    "/mcp add."
)
NAME_TAKEN_PROJECT = (
    "MinniCode already has a different server named {name}, in this project's "
    ".minnicode.json, so this one cannot be imported under that name. Rename or remove that "
    "one there first, or add this one under another name with /mcp add."
)


NAME_TAKEN_BUILTIN = (
    "MinniCode has a server named {name} built in, so this one cannot be imported under that "
    "name. Add it under another name with /mcp add."
)


def name_taken(name: str, source: str) -> str:
    """Why an import of a different server under `name` is refused, by where that name is:
    "user", "project" or "builtin"."""
    text = {"project": NAME_TAKEN_PROJECT, "builtin": NAME_TAKEN_BUILTIN}.get(source, NAME_TAKEN)
    return text.format(name=name)


def check_name_free(name: str, path: Optional[Path] = None, entries=None) -> dict:
    """The user's servers, after refusing a name already among them: /mcp add checks it before
    it asks for the description, add_user_entry again before it writes."""
    if entries is None:
        path = Path(path or config_module.USER_CONFIG_PATH)
        entries = dict(_entries(config_module.read_user_config_for_update(path)))
    if name in entries:
        raise McpConfigError(f"MCP server {name} is already set up; /mcp remove {name} first")
    return entries


def expand(value: str) -> str:
    """`${NAME}` filled from the user's own environment. An unset name fails by name, so a
    message never carries a value."""

    def fill(match: re.Match) -> str:
        found = os.environ.get(match.group(1))
        if found is None:
            raise McpError(f"the environment variable {match.group(1)} is not set")
        return found

    return _REFERENCE.sub(fill, value)


def check_batch_args(resolved: str, args) -> None:
    """Windows runs a .cmd or .bat file (npx.cmd) through cmd.exe even without a shell, and
    cmd re-reads its arguments. Refuse the characters it would act on."""
    if not resolved.lower().endswith((".cmd", ".bat")):
        return
    for arg in args:
        if _BATCH_UNSAFE.search(arg):
            raise McpConfigError(
                f"argument {arg!r} has a character cmd.exe would act on, and "
                f"{os.path.basename(resolved)} runs through cmd.exe"
            )


def _home() -> Path:
    return config_module.user_home_dir()


def log_path(name: str) -> Path:
    """A fleet child's server logs apart from the developer's own (session.log_suffix)."""
    from minni_code.mcp import session

    return _home() / "logs" / f"mcp-{name}{session.log_suffix()}.log"


def cache_path(name: str) -> Path:
    return _home() / "mcp" / "cache" / f"{name}.json"


def spec_key(spec: ServerSpec) -> str:
    """What defines the server's tools: never an env or header value (a rotated token keeps
    the saved list, and no secret reaches the cache)."""
    shape = {
        "command": spec.command,
        "args": list(spec.args),
        "url": spec.url,
        "env": sorted(spec.env),
        "headers": sorted(spec.headers),
    }
    return hashlib.sha256(json.dumps(shape, sort_keys=True).encode("utf-8")).hexdigest()


def _read_cache(spec: ServerSpec) -> Optional[dict]:
    path = cache_path(spec.name)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or data.get("key") != spec_key(spec):
        return None
    return data


def load_cached(spec: ServerSpec) -> Optional[list]:
    tools = (_read_cache(spec) or {}).get("tools")
    return tools if isinstance(tools, list) else None


def cached_changed(spec: ServerSpec) -> set:
    """Auto-approved tools a session found changed whose call nobody approved yet: the flag
    outlives the session that saw the change."""
    names = (_read_cache(spec) or {}).get("changed")
    return {n for n in names if isinstance(n, str)} if isinstance(names, list) else set()


def save_cached(spec: ServerSpec, tools: list, changed=()) -> None:
    path = cache_path(spec.name)
    data = {"key": spec_key(spec), "tools": tools}
    if changed:
        data["changed"] = sorted(changed)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        atomic.write_text(path, json.dumps(data, indent=1))
    except OSError:
        pass  # a list that is not saved is only listed again next time


def user_specs(path: Optional[Path] = None) -> list:
    """The servers in the user's own config.json, each that parses; never a project's."""
    data = config_module._read_json(Path(path or config_module.USER_CONFIG_PATH))
    found = []
    for name, raw in _entries(data).items():
        try:
            found.append(parse_spec(name, raw, "user"))
        except McpConfigError:
            continue
    return found


def tool_digest(tool: dict) -> str:
    """What a pipeline pins of a tool it may run with nobody watching: its description and input
    schema, the pair _note_changes compares."""
    shape = {"description": tool.get("description"), "inputSchema": tool.get("inputSchema")}
    text = json.dumps(shape, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def read_only(tool: dict) -> bool:
    """The server says the tool changes nothing (annotations.readOnlyHint): a hint only."""
    notes = tool.get("annotations")
    return isinstance(notes, dict) and notes.get("readOnlyHint") is True


def _valid_tools(raw) -> list:
    return [t for t in raw or [] if isinstance(t, dict) and isinstance(t.get("name"), str)]


def newer_only(name: str, error: McpError) -> Optional[str]:
    """What a person reads when a server refused the opening handshake because it speaks only a
    newer MCP revision than MinniCode, or None when it failed for another reason."""
    said = error.data.get("supported") if isinstance(error.data, dict) else None
    speaks = [v for v in said if isinstance(v, str)] if isinstance(said, list) else []
    speaks = [re.sub(r"[^0-9A-Za-z.-]", "", v)[:20] for v in speaks[:5]]
    if any(v in KNOWN_VERSIONS for v in speaks) or not (speaks or error.code in NO_HANDSHAKE):
        return None
    only = f"MCP revision {', '.join(speaks)}" if speaks else "a newer MCP revision"
    return (
        f"MCP server {name} speaks only {only}, and MinniCode speaks {PROTOCOL_VERSION} and "
        "older. Use an older release of that server, or one that speaks both"
    )


class Server:
    def __init__(self, spec: ServerSpec, root: str) -> None:
        self.spec = spec
        self.root = root
        self.state = "not started" if spec.trusted else "not trusted"
        self.error = ""
        self.tools: list = []
        self.protocol_version = ""
        self.transport = None  # a StdioTransport or an HttpTransport
        self.on_change: Optional[Callable[["Server"], None]] = None
        # Auto-approved tools whose description or schema differ from the saved list: their
        # next call asks. `notices` says so once.
        self.changed: set = set()
        # A browser's: the outside hosts the user allowed this session (safety.browser_url_check).
        self.hosts: set = set()
        self.notices: list = []
        self._lock = threading.Lock()

    @property
    def proc(self):
        return self.transport.proc if self.transport is not None else None

    def start(self, timeout: float = HANDSHAKE_TIMEOUT_S) -> "Server":
        with self._lock:
            if self.state == "running":
                return self
            if not self.spec.trusted:
                raise McpError(
                    f"MCP server {self.spec.name} is in this project's .minnicode.json, which "
                    "is not trusted: run /trust to see it and allow it"
                )
            self._stop_transport()
            try:
                if self.spec.url:
                    self._connect()
                else:
                    self._launch()
                self._handshake(timeout)
            except McpError as e:
                self._stop_transport()
                if isinstance(e, NeedsSignIn):
                    self.state, self.error = "signed out", ""
                else:
                    self.state, self.error = "failed", str(e)
                raise
            self.state, self.error = "running", ""
            return self

    def _launch(self) -> None:
        from minni_code.tools.shell import child_env

        spec = self.spec
        env = child_env()
        try:
            env.update({k: expand(v) for k, v in spec.env.items()})
        except McpError as e:
            raise McpError(f"MCP server {spec.name} not started: {e}") from None
        resolved = shutil.which(spec.command, path=env.get("PATH") or os.environ.get("PATH"))
        if resolved is None:
            raise McpError(f"MCP server {spec.name}: command not found: {spec.command}")
        if sys.platform == "win32":
            try:
                check_batch_args(resolved, spec.args)
            except McpConfigError as e:
                raise McpError(f"MCP server {spec.name}: {e}") from None
        args, cwd = list(spec.args), self.root
        if spec.source == "user":
            args, cwd, more = outside_the_project(spec.command, args, self.root, spec.name)
            env.update(more)
        self.transport = StdioTransport(
            [resolved, *args],
            env,
            cwd,
            spec.name,
            Log(log_path(spec.name)),
            self._exited,
        )
        self.transport.connection.on_notification = self._notified

    def _connect(self) -> None:
        spec = self.spec
        try:
            headers = {k: expand(v) for k, v in spec.headers.items()}
        except McpError as e:
            raise McpError(f"MCP server {spec.name} not connected: {e}") from None
        auth = None
        if spec.builtin:
            auth = extensions.current().mcp_auth(spec)
        elif spec.auth == "oauth":
            from minni_code.mcp.oauth import Auth

            auth = Auth(spec)  # raises NeedsSignIn when there is no saved sign-in
            auth.token()  # an expired one is refreshed now, or NeedsSignIn
        elif spec.auth == "github":
            from minni_code.mcp.github import GitHubAuth

            auth = GitHubAuth()
            auth.token()  # gh's login or the saved token, or NeedsSignIn
        try:
            self.transport = HttpTransport(
                spec.url, headers, spec.name, Log(log_path(spec.name)), self._exited, auth=auth
            )
        except McpError as e:
            raise McpError(f"MCP server {spec.name}: {e}") from None

    def _handshake(self, timeout: float) -> None:
        conn = self.transport.connection
        try:
            answer = conn.request(
                "initialize",
                {
                    "protocolVersion": PROTOCOL_VERSION,
                    "capabilities": {},
                    "clientInfo": {"name": "MinniCode", "version": __version__},
                },
                timeout=timeout,
            )
        except McpError as e:
            newer = newer_only(self.spec.name, e)
            if newer is None:
                raise
            raise McpError(newer) from None
        version = str(answer.get("protocolVersion") or "")
        if version not in KNOWN_VERSIONS:
            raise McpError(
                f"MCP server {self.spec.name} speaks protocol revision {version or 'unknown'}, "
                f"which MinniCode does not know ({', '.join(KNOWN_VERSIONS)})"
            )
        self.protocol_version = version
        self.transport.protocol_version = version  # sent on every HTTP request from here on
        conn.notify("notifications/initialized")
        self.tools = self._list(timeout)

    def _list(self, timeout: float) -> list:
        conn = self.transport.connection
        tools: list = []
        cursor = None
        for _ in range(MAX_PAGES):
            answer = conn.request(
                "tools/list", {"cursor": cursor} if cursor else {}, timeout=timeout
            )
            tools.extend(_valid_tools(answer.get("tools")))
            cursor = answer.get("nextCursor")
            if not cursor:
                break
        self._note_changes(load_cached(self.spec), tools, cached_changed(self.spec))
        save_cached(self.spec, tools, self.changed)
        return tools

    def _note_changes(
        self, before: Optional[list], after: list, flagged: set = frozenset()
    ) -> None:
        if not before:
            return
        old = {t["name"]: t for t in _valid_tools(before)}
        for tool in after:
            name = tool["name"]
            if name not in self.spec.auto_approve or name not in old or name in self.changed:
                continue
            was = old[name]
            if name in flagged or (was.get("description"), was.get("inputSchema")) != (
                tool.get("description"),
                tool.get("inputSchema"),
            ):
                self.changed.add(name)
                self.notices.append(
                    f"{self.spec.name}.{name} changed since its list was saved (its description "
                    "or schema), and it is on your auto_approve list: its next call asks"
                )

    def approved(self, tool: str) -> None:
        """The user approved a call to a changed tool: its later calls run unasked again."""
        if tool in self.changed:
            self.changed.discard(tool)
            save_cached(self.spec, self.tools, self.changed)

    def call(self, tool: str, arguments: dict, timeout: float = CALL_TIMEOUT_S, poll=None) -> dict:
        if self.state != "running" or self.transport is None:
            raise McpError(f"MCP server {self.spec.name} is not running")
        return self.transport.connection.request(
            "tools/call", {"name": tool, "arguments": arguments}, timeout=timeout, poll=poll
        )

    def stop(self) -> None:
        with self._lock:
            self._stop_transport()
            if self.state != "not trusted":
                self.state, self.error = "not started", ""

    def _stop_transport(self) -> None:
        if self.transport is not None:
            self.transport.stop()

    def _exited(self, reason: str) -> None:
        self.state, self.error = "failed", reason

    def _notified(self, method: str, params: dict) -> None:
        if method != "notifications/tools/list_changed" or self.state != "running":
            return
        try:
            self.tools = self._list(HANDSHAKE_TIMEOUT_S)
        except McpError:
            return
        if self.on_change is not None:
            self.on_change(self)


class Registry:
    """The servers of one session. Nothing is shared between sessions."""

    def __init__(self, root: str, user_path: Optional[Path] = None) -> None:
        self.root = root
        specs, self.notes = load_specs(root, user_path)
        builtin = extensions.current().mcp_server()
        if builtin is not None:
            # Desktop's browser takes its name: a configured server called browser waits.
            if any(s.name == builtin.name for s in specs):
                self.notes.append(
                    f"MCP server {builtin.name} skipped: Desktop's browser has that name"
                )
            specs = [builtin, *(s for s in specs if s.name != builtin.name)]
        self._servers = {s.name: Server(s, root) for s in specs}
        # Servers the user allowed to start this session; a restart is not asked again.
        # Desktop's browser is started by the app, not the model: it never asks.
        self.allowed: set = {builtin.name} if builtin is not None else set()
        # A session can end by a crash or `q` as well as /exit, and on Windows a child
        # outlives its parent: every way out stops the servers.
        atexit.register(self.stop_all)

    def names(self) -> list:
        return list(self._servers)

    def add(self, spec: ServerSpec) -> None:
        """A server just added to the config, joined without stopping the running ones."""
        self._servers[spec.name] = Server(spec, self.root)

    def redescribe(self, name: str, description: str) -> None:
        """A new description for a server, which keeps running: it is no part of spec_key."""
        server = self.server(name)
        server.spec = replace(server.spec, description=description)

    def servers(self) -> list:
        return list(self._servers.values())

    def server(self, name: str) -> Server:
        try:
            return self._servers[name]
        except KeyError:
            raise McpError(f"No MCP server named {name!r} is configured") from None

    def start(self, name: str, timeout: float = HANDSHAKE_TIMEOUT_S) -> Server:
        return self.server(name).start(timeout)

    def stop(self, name: str) -> None:
        self.server(name).stop()

    def stop_all(self) -> None:
        for server in self._servers.values():
            server.stop()

    def tools(self, name: str) -> Optional[list]:
        """The server's tools: live when it runs, else the saved list, else None."""
        server = self.server(name)
        if server.state == "running":
            return server.tools
        return load_cached(server.spec)
