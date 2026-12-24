"""What the person said about each plugin, in MinniCode's home, never in another tool's folder.

`<home>/plugins.json` holds each plugin said yes to and the digest of the files shown then.
`<home>/plugins_seen.json` holds a hash of each plugin and digest already offered, as
mcp_seen.json does for MCP servers, so a plugin is offered once and again only when it changes.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from minni_code.core import atomic, filelock
from minni_code.core import config as config_module

FILE = "plugins.json"
SEEN_FILE = "plugins_seen.json"
MAX_SEEN = 2000


def path() -> Path:
    return config_module.user_home_dir() / FILE


def _seen_path() -> Path:
    return config_module.user_home_dir() / SEEN_FILE


def load() -> dict:
    """{plugin id: {"on": bool, "digest": str, ...}} as saved."""
    table = config_module._read_json(path()).get("plugins")
    if not isinstance(table, dict):
        return {}
    return {k: v for k, v in table.items() if isinstance(k, str) and isinstance(v, dict)}


def _write(change) -> None:
    target = path()
    with filelock.locked(target):
        table = load()
        change(table)
        atomic.write_text(target, json.dumps({"plugins": table}, indent=2), private=True)


def save_on(plugin_id: str, digest: str, **facts) -> None:
    def change(table: dict) -> None:
        table[plugin_id] = {"on": True, "digest": digest, **facts}

    _write(change)


def save_off(plugin_id: str) -> None:
    def change(table: dict) -> None:
        table.pop(plugin_id, None)

    _write(change)


def fingerprint(plugin_id: str, digest: str) -> str:
    return hashlib.sha256(f"{plugin_id}\0{digest}".encode("utf-8")).hexdigest()


def seen() -> set:
    found = config_module._read_json(_seen_path()).get("seen")
    return {f for f in found if isinstance(f, str)} if isinstance(found, list) else set()


def mark_seen(prints) -> None:
    target = _seen_path()
    with filelock.locked(target):
        found = config_module._read_json(target).get("seen")
        known = [f for f in found if isinstance(f, str)] if isinstance(found, list) else []
        added = [f for f in dict.fromkeys(prints) if f not in set(known)]
        if not added:
            return
        kept = (known + added)[-MAX_SEEN:]
        atomic.write_text(target, json.dumps({"seen": kept}), private=True)
