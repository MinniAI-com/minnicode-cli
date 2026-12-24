"""The shared scenario tests' world (parity option C): one scenario, written once as
JSON in this folder, runs through each front end, and each run ends in the same outcome record.

A world is a scratch MinniCode home and project, a stand-in server on 127.0.0.1 that plays the
model (as a local model) and answers the NVIDIA, OpenRouter and Anthropic key checks
(onboarding.KEY_CHECK_ENV), and a fake `claude` program on PATH that answers `auth status`. No
key, no network, no account and nothing of the developer's own is used.

The runners (one per front end) turn a scenario's steps into actions and hand back what
the user saw; `record` reads the rest from the world, and `check` compares it with `expect`.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
MODEL = "stand-in"
REFUSED_MARK = "bad"  # a key with this in it is refused by the stand-in key check
STEP_KINDS = ("send", "approve", "open", "pick", "paste", "close", "wait", "remember")
FRONT_ENDS = ("engine", "terminal", "desktop")


def load(name: str | None = None) -> list:
    """The scenarios, sorted by file name; one when `name` is given."""
    found = []
    for path in sorted(HERE.glob("*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        data.setdefault("name", path.stem)
        if name is None or data["name"] == name:
            found.append(data)
    return found


def steps_for(scenario: dict, front_end: str) -> list:
    """A scenario's steps for one front end: a step with "only" runs there alone. The engine
    runner drives Desktop's protocol, so it takes Desktop's steps."""
    as_ = "desktop" if front_end == "engine" else front_end
    return [s for s in scenario["steps"] if s.get("only") in (None, as_)]


# --- the stand-in server ------------------------------------------------------------------


class StandIn:
    """Plays the model from the scenario's script, in order, then says "Done."; answers the key
    checks (refused when the key holds REFUSED_MARK)."""

    def __init__(self, script: list):
        self.script = list(script)
        self.lock = threading.Lock()
        self.requests = 0
        self.bodies: list = []  # every model request as it was sent, its tools included
        self.key_checks: list = []
        self.server = self._serve()
        self.port = self.server.server_address[1]
        self.url = f"http://127.0.0.1:{self.port}"

    def next_reply(self, messages: list) -> tuple:
        with self.lock:
            self.requests += 1
            # A reply waits for the tool result of the call before it: one step per request.
            step = self.script.pop(0) if self.script else {"text": "Done."}
        calls = []
        if "tool" in step:
            calls.append((step["tool"], step.get("args", {})))
        return step.get("text", ""), calls

    def _serve(self) -> ThreadingHTTPServer:
        stand_in = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args) -> None:
                pass

            def _json(self, code: int, body: dict) -> None:
                data = json.dumps(body).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def _key(self) -> str:
                return (self.headers.get("Authorization") or "").removeprefix("Bearer ").strip()

            def do_GET(self) -> None:  # noqa: N802 - the handler's name
                if self.path.startswith("/anthropic/models"):
                    key = self.headers.get("x-api-key") or ""
                    stand_in.key_checks.append(("anthropic", key[-4:]))
                    if REFUSED_MARK in key:
                        self._json(401, {"error": "no"})
                    else:
                        self._json(200, {"data": []})
                elif self.path.endswith("/models"):
                    self._json(200, {"data": [{"id": MODEL}]})
                elif self.path.startswith("/openrouter/auth/key"):
                    key = self._key()
                    stand_in.key_checks.append(("openrouter", key[-4:]))
                    if REFUSED_MARK in key:
                        self._json(401, {"error": "no"})
                    else:
                        self._json(200, {"data": {"label": "stand-in"}})
                else:
                    self._json(404, {"error": "not found"})

            def do_POST(self) -> None:  # noqa: N802 - the handler's name
                size = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(size) or b"{}")
                if self.path.startswith("/nvidia/chat/completions"):
                    key = self._key()
                    stand_in.key_checks.append(("nvidia", key[-4:]))
                    if REFUSED_MARK in key:
                        self._json(401, {"error": "no"})
                    else:
                        self._json(200, {"choices": [{"message": {"content": "h"}}]})
                    return
                stand_in.bodies.append(body)
                text, calls = stand_in.next_reply(body.get("messages") or [])
                usage = {"prompt_tokens": size, "completion_tokens": 5, "total_tokens": size + 5}
                tools = [
                    {
                        "index": n,
                        "id": f"call_{time.monotonic_ns()}_{n}",
                        "type": "function",
                        "function": {"name": name, "arguments": json.dumps(args)},
                    }
                    for n, (name, args) in enumerate(calls)
                ]
                finish = "tool_calls" if tools else "stop"
                message = {"role": "assistant", "content": text}
                if not body.get("stream"):
                    if tools:
                        message["tool_calls"] = tools
                    choice = {"index": 0, "message": message, "finish_reason": finish}
                    self._json(200, {"id": "x", "choices": [choice], "usage": usage})
                    return
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                delta = {**message, **({"tool_calls": tools} if tools else {})}
                for chunk in (
                    {"id": "x", "choices": [{"index": 0, "delta": delta, "finish_reason": None}]},
                    {
                        "id": "x",
                        "choices": [{"index": 0, "delta": {}, "finish_reason": finish}],
                        "usage": usage,
                    },
                ):
                    self.wfile.write(f"data: {json.dumps(chunk)}\n\n".encode())
                self.wfile.write(b"data: [DONE]\n\n")

        class Quiet(ThreadingHTTPServer):
            daemon_threads = True

            def handle_error(self, request, client_address) -> None:
                pass  # a stopped session closes its connection mid-call

        server = Quiet(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        return server

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


# --- the fake claude ----------------------------------------------------------------------

FAKE_CLAUDE = r"""
import json, sys
from pathlib import Path
state_path = Path(__file__).with_name("claude_state.json")
state = json.loads(state_path.read_text())
if sys.argv[1:3] == ["auth", "status"]:
    state["looks"] = state.get("looks", 0) + 1
    state_path.write_text(json.dumps(state))
    after = state.get("signed_in_after")
    signed = state.get("signed_in") or (after is not None and state["looks"] > after)
    answer = {"loggedIn": True, "authMethod": "claude.ai"} if signed else {"loggedIn": False}
    print(json.dumps(answer))
    sys.exit(0)
sys.exit(1)
"""


def _fake_claude(folder: Path, state: dict) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "fake_claude.py").write_text(FAKE_CLAUDE, encoding="utf-8")
    (folder / "claude_state.json").write_text(json.dumps(state), encoding="utf-8")
    script = folder / "fake_claude.py"
    if sys.platform == "win32":
        (folder / "claude.cmd").write_text(
            f'@"{sys.executable}" "{script}" %*\r\n', encoding="utf-8"
        )
    else:
        launcher = folder / "claude"
        launcher.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{script}" "$@"\n')
        launcher.chmod(0o755)


# --- the world ----------------------------------------------------------------------------


@dataclass
class World:
    scenario: dict
    base: Path
    home: Path
    project: Path
    stand_in: StandIn
    env: dict = field(default_factory=dict)

    def close(self) -> None:
        self.stand_in.close()
        shutil.rmtree(self.base, ignore_errors=True)


def _root_key(root: str) -> str:
    from minni_code.core import config as config_module

    return config_module._root_key(root)


def make_world(scenario: dict) -> World:
    """A scratch home and project for one run of one scenario, and its stand-ins."""
    base = Path(tempfile.mkdtemp(prefix=f"minni-scenario-{scenario['name']}-"))
    home, project = base / "home", base / "project"
    home.mkdir()
    project.mkdir()
    for rel, text in (scenario.get("project", {}).get("files") or {}).items():
        target = project / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
    git = ["git", "-c", "user.name=Scenario", "-c", "user.email=scenario@example.invalid"]
    subprocess.run([*git, "init", "-q", "-b", "main"], cwd=project, check=True)
    subprocess.run([*git, "add", "-A"], cwd=project, check=True)
    subprocess.run([*git, "commit", "-q", "--allow-empty", "-m", "start"], cwd=project, check=True)
    stand_in = StandIn(scenario.get("model") or [])
    real_project = str(project.resolve())
    config = {
        "local_port": stand_in.port,
        "local_model": MODEL,
        "start_provider": "local",
        "github_prompt": "never",  # no Connect GitHub? question
        "auto_mode": {_root_key(real_project): False},  # no auto mode question
        **(scenario.get("home", {}).get("config") or {}),
    }
    for name, value in (scenario.get("home", {}).get("keys") or {}).items():
        config[name] = value  # a MINNI_CODE_HOME keeps its keys in its own file (keys.py)
    (home / "config.json").write_text(json.dumps(config, indent=2), encoding="utf-8")
    claude_code = _claude_code_folder(base / "claude-code", scenario.get("claude_code") or {})
    scenario = _elsewhere(base / "elsewhere", scenario)
    claude_dir = base / "bin"
    claude = scenario.get("claude")
    if claude is not None:
        _fake_claude(claude_dir, claude)
    env = {
        **os.environ,
        "MINNI_CODE_HOME": str(home),
        "MINNI_CODE_TOKEN_STORE": "file",
        "MINNICODE_NO_ACCOUNT": "1",
        "MINNICODE_NO_NOTICES": "1",
        "MINNICODE_KEY_CHECK_URL": stand_in.url,
        "MINNICODE_CLAUDE_WAIT_S": str(scenario.get("claude_wait_s", 6)),
        # Claude Code's own folder: a scratch one, never the runner's real ~/.claude.
        "MINNICODE_CLAUDE_DIR": str(claude_code),
        "PYTHONUTF8": "1",
    }
    for name in (
        "MINNI_NVIDIA_API_KEY",
        "MINNI_OPENROUTER_API_KEY",
        "MINNI_ANTHROPIC_API_KEY",
        "MINNICODE_WORKSPACE",
    ):
        env.pop(name, None)
    # The fake claude first, and no real one: a scenario without it finds none.
    paths = [p for p in env.get("PATH", "").split(os.pathsep) if p and not _has_claude(p)]
    env["PATH"] = os.pathsep.join(([str(claude_dir)] if claude is not None else []) + paths)
    return World(scenario, base, home, Path(real_project), stand_in, env)


ELSEWHERE = "{elsewhere}"


def _elsewhere(folder: Path, scenario: dict) -> dict:
    """`elsewhere.files`: a folder outside the project (a plugin to add, say), written under
    the run's own scratch folder; each step's `{elsewhere}` becomes its path, so every front
    end types the same thing."""
    folder.mkdir()
    for rel, text in (scenario.get("elsewhere", {}).get("files") or {}).items():
        target = folder / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
    where = folder.resolve().as_posix()

    def placed(value):
        if isinstance(value, str):
            return value.replace(ELSEWHERE, where)
        if isinstance(value, list):
            return [placed(v) for v in value]
        if isinstance(value, dict):
            return {k: placed(v) for k, v in value.items()}
        return value

    return {**scenario, "steps": placed(scenario["steps"])}


def _claude_code_folder(folder: Path, spec: dict) -> Path:
    """A stand-in Claude Code folder: `plugins` maps an installed plugin's id
    (`<name>@<marketplace>`) to its files, written where Claude Code keeps them and listed in
    its installed_plugins.json."""
    folder.mkdir()
    installed = {}
    for plugin_id, plugin in (spec.get("plugins") or {}).items():
        name, _, market = plugin_id.partition("@")
        root = folder / "plugins" / "cache" / market / name / "1.0.0"
        for rel, text in (plugin.get("files") or {}).items():
            target = root / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text, encoding="utf-8")
        installed[plugin_id] = [{"scope": "user", "installPath": str(root), "version": "1.0.0"}]
    if installed:
        listed = folder / "plugins" / "installed_plugins.json"
        listed.write_text(json.dumps({"version": 2, "plugins": installed}), encoding="utf-8")
    return folder


def _has_claude(folder: str) -> bool:
    names = (
        ("claude.exe", "claude.cmd", "claude.bat", "claude")
        if sys.platform == "win32"
        else ("claude",)
    )
    return any((Path(folder) / n).is_file() for n in names)


# --- the outcome record -------------------------------------------------------------------

KEY_NAMES = ("nvidia_api_key", "openrouter_api_key", "anthropic_api_key")


def record(world: World, seen: str) -> dict:
    """What a run left behind, read from the world, plus what the user saw (`seen`)."""
    files = {}
    for path in sorted(world.project.rglob("*")):
        rel = path.relative_to(world.project).as_posix()
        if path.is_file() and not rel.startswith((".git/", ".minni_code/")):
            files[rel] = path.read_text(encoding="utf-8", errors="replace")
    config_path = world.home / "config.json"
    config = json.loads(config_path.read_text(encoding="utf-8")) if config_path.exists() else {}
    auto = config.get("auto_mode") if isinstance(config.get("auto_mode"), dict) else {}
    return {
        "files": files,
        "settings": config,
        "keys": {n: str(config.get(n) or "")[-4:] for n in KEY_NAMES},
        "auto_mode": bool(auto.get(_root_key(str(world.project)))),
        "key_checks": list(world.stand_in.key_checks),
        "seen": seen,
    }


def check(scenario: dict, rec: dict, front_end: str) -> list:
    """What differs from the scenario's `expect` (and its `expect_<front end>` additions)."""
    expect = {**scenario.get("expect", {})}
    for k, v in (scenario.get(f"expect_{front_end}") or {}).items():
        expect[k] = [*expect.get(k, []), *v] if isinstance(v, list) else v
    problems = []
    for rel, text in (expect.get("files") or {}).items():
        got = rec["files"].get(rel)
        if got is None:
            problems.append(f"file {rel} is missing")
        elif got.rstrip("\n") != text.rstrip("\n"):
            problems.append(f"file {rel} holds {got!r}, not {text!r}")
    for rel in expect.get("absent") or []:
        if rel in rec["files"]:
            problems.append(f"file {rel} exists and should not")
    for name, value in (expect.get("settings") or {}).items():
        if rec["settings"].get(name) != value:
            problems.append(f"setting {name} is {rec['settings'].get(name)!r}, not {value!r}")
    for name, end in (expect.get("keys") or {}).items():
        if rec["keys"].get(name, "") != end:
            problems.append(f"{name} ends {rec['keys'].get(name)!r}, not {end!r}")
    if "auto_mode" in expect and rec["auto_mode"] != expect["auto_mode"]:
        problems.append(f"auto mode is {rec['auto_mode']}, not {expect['auto_mode']}")
    if "key_checks" in expect and len(rec["key_checks"]) != expect["key_checks"]:
        problems.append(f"{len(rec['key_checks'])} key checks, not {expect['key_checks']}")
    seen = " ".join(rec["seen"].split()).lower()
    for phrase in expect.get("says") or []:
        if " ".join(phrase.split()).lower() not in seen:
            problems.append(f"never said {phrase!r}")
    for phrase in expect.get("never_says") or []:
        if " ".join(phrase.split()).lower() in seen:
            problems.append(f"said {phrase!r} and should not")
    return problems
