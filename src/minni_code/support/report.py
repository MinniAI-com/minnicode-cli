"""`minnicode report`: one file for a support request, written on the user's machine and sent
nowhere. It works without a key or a session, so it also helps when MinniCode cannot start.

It holds the version and system, which keys are set (never the keys), the non-secret settings,
today's request counts, the model limits MinniCode knows, the newest events
(eventlog.py) and the newest crash reports. Never a prompt, a reply or any code: those are not
in the event log to begin with. The whole text goes through the key redaction once more.
"""

from __future__ import annotations

import json
import os
import platform
import sys
import time
from pathlib import Path

from minni_code import VERSION_LONG
from minni_code.core import atomic, eventlog
from minni_code.core.crashreport import redact

EVENTS_SHOWN = 200
CRASHES_SHOWN = 3
# MinniCode Desktop's logs (desktop/logs): the app's own log and the newest agent logs.
DESKTOP_LOGS_SHOWN = 3
DESKTOP_LOG_LINES = 40
# Settings safe to show: numbers and switches, never a key, a path or a project's commands.
SHOWN_SETTINGS = (
    "compact_at_tokens",
    "max_tokens",
    "daily_request_limit",
    "reminder_every",
    "thinking",
    "evict_tool_results_over",
    "evict_in_turn_after",
    "project_memory_budget",
    "save_sessions",
    "theme",
    "local_port",
    "local_model",
    "local_cloud_fallback",
)


def _read_json(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None


def _key_line(label: str, config: dict, field: str, env: str, kind: str = "key") -> str:
    from minni_code.core import keys

    present = bool(
        str(config.get(field) or "").strip()
        or os.environ.get(env, "").strip()
        or (field in keys.NAMES and keys.saved(field))
    )
    return f"{label} {kind}: {'set' if present else 'not set'}"


def _known_problems(home: Path) -> list:
    try:
        from minni_code.support import diagnose

        return diagnose.summary_for_report(home)
    except Exception as e:  # noqa: BLE001 - the report must be written whatever fails
        return [f"could not match the runbook ({type(e).__name__})"]


def _desktop_logs(home: Path) -> list:
    folder = home / "desktop" / "logs"
    try:
        files = sorted(folder.glob("*.log"), key=lambda p: p.stat().st_mtime, reverse=True)
    except OSError:
        files = []
    out = []
    for path in files[:DESKTOP_LOGS_SHOWN]:
        try:
            tail = path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        out += [f"--- {path.name}", *tail[-DESKTOP_LOG_LINES:]]
    return out or ["no Desktop logs (the app has not been used on this computer)"]


def build(home: Path) -> str:
    from minni_code.install import selfmanage

    config = _read_json(home / "config.json")
    config = config if isinstance(config, dict) else {}
    lines = [
        "MinniCode report (written on this computer; nothing was sent)",
        f"created: {time.strftime('%Y-%m-%d %H:%M:%S %z')}",
        "",
        "== known problems (the support runbook entries `minnicode diagnose` matched)",
        *_known_problems(home),
        "",
        "== system",
        f"MinniCode {VERSION_LONG} ({selfmanage.install_kind()} install)",
        f"Python {platform.python_version()} on {platform.platform()} ({sys.platform})",
        "",
        "== keys and settings",
        _key_line("NVIDIA", config, "nvidia_api_key", "MINNI_NVIDIA_API_KEY"),
        _key_line("OpenRouter", config, "openrouter_api_key", "MINNI_OPENROUTER_API_KEY"),
        _key_line("Anthropic", config, "anthropic_api_key", "MINNI_ANTHROPIC_API_KEY"),
    ]
    shown = [f"{name}: {config[name]}" for name in SHOWN_SETTINGS if name in config]
    lines += shown or ["(no settings changed from the defaults)"]

    today = _read_json(home / "requests_today.json")
    lines += ["", "== requests today (OpenRouter, counted on this computer)"]
    if isinstance(today, dict) and isinstance(today.get("counts"), dict) and today["counts"]:
        lines.append(f"date: {today.get('date')}")
        lines += [f"key {i}: {n}" for i, n in enumerate(today["counts"].values(), 1)]
    else:
        lines.append("none counted")

    limits = _read_json(home / "model_limits.json")
    lines += ["", "== model limits"]
    if isinstance(limits, dict):
        learned = limits.get("learned") if isinstance(limits.get("learned"), dict) else {}
        lines += [f"learned {k}: {v}" for k, v in learned.items()] or ["none learned"]
        catalog = limits.get("catalog") if isinstance(limits.get("catalog"), dict) else {}
        fetched = catalog.get("fetched")
        if isinstance(fetched, (int, float)) and fetched:
            when = time.strftime("%Y-%m-%d %H:%M", time.localtime(fetched))
            lines.append(
                f"OpenRouter catalog: {len(catalog.get('models') or {})} models, read {when}"
            )
    else:
        lines.append("none known yet")

    events = eventlog.recent(EVENTS_SHOWN)
    lines += ["", f"== newest events ({len(events)})"]
    for event in events:
        extra = " ".join(
            f"{k}={v}" for k, v in event.items() if k not in ("at", "v", "kind", "message")
        )
        lines.append(
            f"{event.get('at', '?')}  {event.get('v', '?')}  {event.get('kind', '?')}: "
            f"{event.get('message', '')}{'  ' + extra if extra else ''}"
        )
    if not events:
        lines.append("no events recorded")

    lines += ["", "== MinniCode Desktop logs (the newest lines)"]
    lines += _desktop_logs(home)

    crashes = sorted((home / "logs").glob("crash-*.txt"), key=lambda p: p.name, reverse=True)
    lines += ["", "== newest crash reports"]
    for crash in crashes[:CRASHES_SHOWN]:
        try:
            body = crash.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        lines += [f"--- {crash.name}", body.rstrip()]
    if not crashes:
        lines.append("no crash reports")
    return redact("\n".join(lines) + "\n")


def main(argv: list) -> int:
    """`minnicode report` writes the file; `minnicode report --send [feedback]` shows a report
    to Minni instead and sends it on the user's Send (reports.py)."""
    from minni_code.core.config import user_home_dir

    if "--send" in argv:
        from minni_code.support import reports

        return reports.main(argv)
    home = user_home_dir()
    logs = home / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    path = logs / f"report-{time.strftime('%Y%m%d-%H%M%S')}.txt"
    atomic.write_text(path, build(home))
    print(f"Report written to {path}")
    print(
        "Attach it to your support request. Nothing was sent; it holds no keys, prompts or code, "
        "and you can read it first."
    )
    return 0
