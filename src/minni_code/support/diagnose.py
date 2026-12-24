"""`minnicode diagnose`: what went wrong on this computer, with the support runbook's fix.

It reads only MinniCode's own home: the event log (eventlog.py), the crash reports, the
settings and, when MinniCode Desktop is used, its logs (desktop/logs). It matches the newest
errors against the runbook's known messages (support_index.py, rendered from docs/SUPPORT.md by
scripts/render/render_support.py, and what the app this engine runs in knows besides,
extensions.support_entries) and runs a few
setup checks, all local: no request leaves this computer, except a connection to the local
model server's port on 127.0.0.1. Like `minnicode report`, it works without a key or a
session. Not "doctor": that is
`/memory doctor`, the project memory audit.
"""

from __future__ import annotations

import functools
import json
import os
import re
import shutil
import socket
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional

from minni_code import VERSION_LONG, extensions
from minni_code._generated.support_index import ENTRIES
from minni_code.core import eventlog

DEFAULT_DAYS = 7
SHOWN_UNMATCHED = 5
# How an update outcome reads on screen, so its event matches the runbook's entry.
_UPDATE_MESSAGES = {
    "download_failed": "The download failed ({detail}). The update did not finish; nothing "
    "changed.",
    "checksum_mismatch": "The download does not match the published checksum. The update did "
    "not finish; nothing changed.",
    "locked": "Could not move the running MinniCode aside ({detail}).",
    "rolled_back": "The new version failed its check ({detail}), so the update was rolled back.",
}


@dataclass
class Finding:
    title: str
    count: int = 1
    last: str = ""
    why: str = ""
    fix: str = ""
    section: str = ""
    examples: list = field(default_factory=list)
    id: str = ""  # the runbook entry's stable id (support_index), for a report to Minni


# The user's own slips, shown as an error at the prompt but no fault of MinniCode's: a usage
# line, a mistyped command or memory name, a setting the message says how to set, a command
# that is not on here; none of them is listed as an unknown error.
USER_SLIPS = re.compile(
    r"(usage: |Unknown command /|no memory named |No test_command configured|"
    r"This project's \.minnicode\.json names a test command|/spawn is for teams|"
    r"/spawn needs Minni run tracking|'[^']*' is not a (?:whole )?number|"
    r"the interval cannot be negative|Setup comes first:)"
)


def problem_message(event: dict) -> Optional[str]:
    """The text an event showed the user when it was a problem, else None."""
    kind = event.get("kind")
    message = str(event.get("message") or "")
    if kind == "error":
        return None if USER_SLIPS.match(message) else (message or None)
    if kind == "crash":
        return f"MinniCode stopped on an unexpected error: {message}"
    if kind == "update":
        template = _UPDATE_MESSAGES.get(str(event.get("outcome") or ""))
        return template.format(detail=message or "no detail") if template else None
    return None


@functools.lru_cache(maxsize=2)
def _compiled(extension) -> list:
    """The runbook as (entry, its patterns). The first match wins, so the extension's entries are
    read with the terminal's as one runbook, in section order."""
    found = sorted(
        (*ENTRIES, *extension.support_entries()), key=lambda e: int(e["section"].split(".")[0])
    )
    return [
        (entry, [re.compile(p, re.IGNORECASE | re.DOTALL) for p in entry["patterns"]])
        for entry in found
    ]


def entries() -> list:
    """Every entry this engine knows, in the order they are tried."""
    return [entry for entry, _ in _compiled(extensions.current())]


def match(message: str) -> Optional[dict]:
    for entry, patterns in _compiled(extensions.current()):
        if any(p.search(message) for p in patterns):
            return entry
    return None


def _since(days: int, now: float) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now - days * 86400))


# One line of MinniCode Desktop's logs: "<time> <LEVEL> <text>". The
# main log says ERROR; an agent's stderr, kept per session, says ERR.
_DESKTOP_LINE = re.compile(r"^(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?Z) (ERROR|ERR) (.+)$")
DESKTOP_LOG_LINES = 400


def desktop_events(home: Path, days: int = DEFAULT_DAYS, now: Optional[float] = None) -> list:
    """The error lines of the app's logs as events, so the runbook can match them like any other
    error. Only the newest DESKTOP_LOG_LINES lines of each file are read."""
    now = time.time() if now is None else now
    cutoff = now - days * 86400
    out = []
    folder = Path(home) / "desktop" / "logs"
    try:
        files = [p for p in folder.glob("*.log") if p.stat().st_mtime >= cutoff]
    except OSError:
        return out
    for path in files:
        try:
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        for line in lines[-DESKTOP_LOG_LINES:]:
            found = _DESKTOP_LINE.match(line)
            if found:
                out.append(
                    {"at": found.group(1)[:19] + "Z", "kind": "error", "message": found.group(3)}
                )
    return out


def known_problems(events: list, days: int, now: float) -> tuple:
    """(findings matched to the runbook, findings it does not know), newest last seen first."""
    cutoff = _since(days, now)
    matched: dict = {}
    unknown: dict = {}
    for event in events:
        at = str(event.get("at") or "")
        if at < cutoff:
            continue
        message = problem_message(event)
        if not message:
            continue
        entry = match(message)
        if entry is not None:
            key = entry["heading"]
            found = matched.get(key)
            if found is None:
                found = matched[key] = Finding(
                    title=entry["heading"],
                    count=0,
                    why=entry["cause"],
                    fix=entry["fix"],
                    section=entry["section"],
                    id=entry["id"],
                )
            found.count += 1
            found.last = max(found.last, at)
            if message not in found.examples and len(found.examples) < 1:
                found.examples.append(message)
        else:
            key = " ".join(message.split())[:120]
            found = unknown.setdefault(key, Finding(title=key, count=0))
            found.count += 1
            found.last = max(found.last, at)
    order = lambda f: f.last  # noqa: E731
    return (
        sorted(matched.values(), key=order, reverse=True),
        sorted(unknown.values(), key=order, reverse=True),
    )


# ---- setup checks: all local -----------------------------------------------------------------


def _port_open(port: int) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=1):
            return True
    except OSError:
        return False


def setup_findings(
    home: Path,
    env: dict,
    which: Callable[[str], Optional[str]] = shutil.which,
    port_open: Callable[[int], bool] = _port_open,
) -> list:
    out = []
    path = home / "config.json"
    config: dict = {}
    if path.exists():
        try:
            loaded = json.loads(path.read_text(encoding="utf-8-sig"))
            if isinstance(loaded, dict):
                config = loaded
            else:
                raise ValueError("not a JSON object")
        except (OSError, ValueError) as e:
            out.append(
                Finding(
                    title="Your settings file cannot be read",
                    why=f"{path} is not valid JSON ({' '.join(str(e).split())[:120]}).",
                    fix="Fix it by hand, or rename it and start MinniCode: it writes a fresh "
                    "one and asks for your key again.",
                )
            )
    from minni_code.core.config import REMOVED_USER_KEYS

    stale = [key for key in REMOVED_USER_KEYS if key in config]
    if stale:
        out.append(
            Finding(
                title="Your settings file carries settings of a removed provider",
                why=f"{', '.join(stale)} in {path}: MinniAILLMService is gone since 0.10.0, "
                "so they are ignored.",
                fix="Nothing to do: MinniCode drops them the next time it saves a setting "
                "(/settings), or delete those lines by hand.",
            )
        )
    if not os.access(home, os.W_OK):
        out.append(
            Finding(
                title="MinniCode cannot write to its home folder",
                why=f"{home} is read-only for this user.",
                fix="Give your user write access to it, or set MINNI_CODE_HOME to a folder "
                "you own.",
            )
        )

    from minni_code.core import keys

    nvidia = bool(
        str(config.get("nvidia_api_key") or "").strip()
        or env.get("MINNI_NVIDIA_API_KEY")
        or keys.saved("nvidia_api_key")
    )
    openrouter = bool(
        str(config.get("openrouter_api_key") or "").strip()
        or env.get("MINNI_OPENROUTER_API_KEY")
        or keys.saved("openrouter_api_key")
    )
    anthropic = bool(
        str(config.get("anthropic_api_key") or "").strip()
        or env.get("MINNI_ANTHROPIC_API_KEY")
        or keys.saved("anthropic_api_key")
    )
    from minni_code.core.config import CLAUDE_PLAN

    claude = CLAUDE_PLAN and bool(config.get("use_claude"))
    local_model = str(env.get("MINNI_LOCAL_MODEL") or config.get("local_model") or "")
    if not (nvidia or openrouter or anthropic or claude or local_model):
        out.append(
            Finding(
                title="Nothing is set up for MinniCode to run on",
                why="No NVIDIA, OpenRouter or Anthropic key and no local model is saved.",
                fix="Start `minnicode`: it asks for a key, or offers a local model.",
            )
        )
    if claude and not which("claude"):
        out.append(
            Finding(
                title="Claude is turned on, but the `claude` program is not found",
                why="MinniCode uses your Claude subscription through Claude Code's `claude` "
                "program, and it is not on PATH.",
                fix="Install Claude Code and run `claude login`, or turn Claude off in "
                "/settings, Claude plan.",
            )
        )
    if local_model:
        raw_port = env.get("MINNI_LOCAL_PORT") or config.get("local_port") or 11434
        try:
            port = int(raw_port)
        except (TypeError, ValueError):
            port = 0
        if not 0 < port < 65536:
            out.append(
                Finding(
                    title="The local model port is not a port",
                    why=f"local_port is {raw_port!r}.",
                    fix="Pick the server again in /settings, Local model.",
                )
            )
        elif not port_open(port):
            out.append(
                Finding(
                    title=f"Nothing answers at 127.0.0.1:{port}, your local model server",
                    why="The server is not started, or it listens on another port.",
                    fix="Start it (`ollama serve`, or LM Studio's local server), or pick the "
                    "right one in /settings, Local model.",
                )
            )
    servers = config.get("mcp_servers")
    if isinstance(servers, dict):
        for name, spec in sorted(servers.items()):
            command = spec.get("command") if isinstance(spec, dict) else None
            if isinstance(command, str) and command.strip() and not which(command.strip()):
                out.append(
                    Finding(
                        title=f"MCP server {name}: `{command.strip()}` is not found",
                        why="The program the server runs is not installed, or not on PATH.",
                        fix="Install it, or write its full path in `command`; `/mcp` shows "
                        "the server's state.",
                    )
                )
    return out


def _crash_reports(home: Path, days: int, now: float) -> list:
    cutoff = now - days * 86400
    out = []
    for crash in (home / "logs").glob("crash-*.txt"):
        try:
            if crash.stat().st_mtime >= cutoff:
                out.append(crash)
        except OSError:
            continue
    return sorted(out, key=lambda p: p.name, reverse=True)


# ---- the report ------------------------------------------------------------------------------


def _when(at: str) -> str:
    return at.replace("T", " ").rstrip("Z")[:16] + " UTC" if at else ""


def build(
    home: Path,
    days: int = DEFAULT_DAYS,
    now: Optional[float] = None,
    env: Optional[dict] = None,
    events: Optional[list] = None,
    which: Callable[[str], Optional[str]] = shutil.which,
    port_open: Callable[[int], bool] = _port_open,
) -> tuple:
    """(the text, whether anything was found)."""
    import platform

    now = time.time() if now is None else now
    env = dict(os.environ) if env is None else env
    events = eventlog.recent(10_000) if events is None else events
    events = [*events, *desktop_events(home, days, now)]
    matched, unknown = known_problems(events, days, now)
    setup = setup_findings(home, env, which, port_open)
    crashes = _crash_reports(home, days, now)

    lines = [
        f"MinniCode {VERSION_LONG} on {platform.system()} {platform.release()}. Checked the "
        f"last {days} days of this computer's event log and its settings.",
        "",
    ]
    number = 0
    for finding in matched:
        number += 1
        lines.append(
            f"{number}. {finding.title}   ({_times(finding.count)}, last {_when(finding.last)})"
        )
        if finding.why:
            lines.append(f"   Why: {finding.why}")
        if finding.fix:
            lines.append(f"   Fix: {finding.fix}")
        lines.append(f"   (support runbook, section {finding.section})")
        lines.append("")
    for finding in setup:
        number += 1
        lines += [
            f"{number}. {finding.title}",
            f"   Why: {finding.why}",
            f"   Fix: {finding.fix}",
            "",
        ]
    if unknown:
        lines.append("Errors the runbook does not know yet:")
        for finding in unknown[:SHOWN_UNMATCHED]:
            lines.append(
                f"  - {finding.title}   ({_times(finding.count)}, last {_when(finding.last)})"
            )
        if len(unknown) > SHOWN_UNMATCHED:
            lines.append(
                f"  ... and {len(unknown) - SHOWN_UNMATCHED} more (see `minnicode report`)"
            )
        lines.append("")
    if crashes:
        lines.append(f"Crash reports in the last {days} days: {len(crashes)}, newest {crashes[0]}")
        lines.append("")
    found = bool(matched or setup or unknown or crashes)
    if not found:
        lines += [f"No problems found in the last {days} days.", ""]
    lines.append(
        "Nothing was sent anywhere. If this did not help, run `minnicode report` and attach the "
        "file it writes to your support request."
    )
    return "\n".join(lines) + "\n", found


def wrap(text: str, width: int) -> str:
    """Each long line wrapped to the terminal, continuation lines under its text."""
    import textwrap

    out = []
    for line in text.splitlines():
        if len(line) <= width:
            out.append(line)
            continue
        body = line.lstrip()
        lead = line[: len(line) - len(body)]
        if body.startswith(("Why: ", "Fix: ")):
            hang = lead + "     "
        elif re.match(r"\d+\. ", body):
            hang = lead + "   "  # under the title, past "1. "
        elif body.startswith("- "):
            hang = lead + "  "  # under the item's text, past the dash
        else:
            hang = lead  # a plain sentence, not indented
        out.append(textwrap.fill(line, width, subsequent_indent=hang, break_long_words=False))
    return "\n".join(out) + "\n"


def _times(count: int) -> str:
    return "once" if count == 1 else f"{count} times"


def summary_for_report(home: Path, days: int = DEFAULT_DAYS) -> list:
    """The runbook matches, for the top of `minnicode report`: one line each, nothing local."""
    now = time.time()
    events = [*eventlog.recent(10_000), *desktop_events(home, days, now)]
    matched, _ = known_problems(events, days, now)
    if not matched:
        return [f"no known problems in the last {days} days"]
    return [
        f"{f.title} ({_times(f.count)}, last {_when(f.last)}; runbook section {f.section})"
        for f in matched
    ]


def main(argv: list) -> int:
    import argparse

    from minni_code.core.config import user_home_dir

    parser = argparse.ArgumentParser(
        prog="minnicode diagnose",
        description="What went wrong on this computer, with the fix. Nothing is sent anywhere.",
    )
    parser.add_argument("--days", type=int, default=DEFAULT_DAYS, help="how far back to look")
    args = parser.parse_args(argv)
    try:
        sys.stdout.reconfigure(errors="replace")
    except (AttributeError, ValueError):
        pass
    text, found = build(user_home_dir(), days=max(1, args.days))
    width = max(60, min(100, shutil.get_terminal_size((100, 24)).columns - 1))
    print(wrap(text, width), end="")
    return 1 if found else 0
