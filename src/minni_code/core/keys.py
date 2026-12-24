"""Where the person's model keys live: the operating system's credential store, the
one MCP sign-ins already use (mcp/tokens.py): Windows Credential Manager, the macOS Keychain, the
Secret Service on Linux.

An older config.json holds the NVIDIA and OpenRouter keys in plain text, and on Windows its
"owner-only" mode bits do nothing: the file keeps every reader its folder allows (a sandbox
group, for one). A key found there moves into the store on the next
launch, and leaves the file only once the store gives it back unchanged. Where no store answers (a
headless Linux box, a container), the key stays in config.json, owner-only on macOS and Linux,
because the store's own fallback file would be no safer. An argument or MINNI_*_API_KEY in the
environment still wins over both."""

from __future__ import annotations

import os
import re
import sys
from pathlib import Path
from typing import Optional

NAMES = ("nvidia_api_key", "openrouter_api_key", "anthropic_api_key")
_TARGET = "provider-key/{name}"

# What a key looks like, checked before it is saved or sent anywhere. NVIDIA's: nvapi- and 64
# more, as its key page makes them; OpenRouter's: sk-or-v1- and 64 hex digits. Anthropic's: an API
# key alone; a Claude plan's sign-in token (sk-ant-oat...) and an admin key are refused.
FORMATS = {
    "nvidia_api_key": (
        "NVIDIA",
        re.compile(r"nvapi-[A-Za-z0-9_-]{64}"),
        "nvapi- and then 64 letters, digits, - or _",
    ),
    "openrouter_api_key": (
        "OpenRouter",
        re.compile(r"sk-or-v1-[0-9a-f]{64}"),
        "sk-or-v1- and then 64 of 0-9 and a-f",
    ),
    "anthropic_api_key": (
        "Anthropic",
        re.compile(r"sk-ant-api[0-9]{2}-[A-Za-z0-9_-]{40,200}"),
        "sk-ant-api, two digits and a dash, and then the rest of the key",
    ),
}


class KeyStoreError(Exception):
    """The credential store did not save a key. Nothing was written anywhere else."""


def format_problem(name: str, key: str) -> Optional[str]:
    """Why `key` is not a key of this kind, or None. Never shows the key."""
    label, shape, words = FORMATS[name]
    if shape.fullmatch(key or ""):
        return None
    count = len(key or "")
    return (
        f"That is not an {label} key: one is {words}, and this is {count} "
        f"{'character' if count == 1 else 'characters'} long. Nothing was sent."
    )


def find_in(name: str, text: str) -> list:
    """Every distinct key of this kind inside `text` (a Bearer line, quotes, a code sample)."""
    _, shape, _ = FORMATS[name]
    edge = r"(?<![A-Za-z0-9_-])"
    return sorted(set(re.findall(edge + shape.pattern + r"(?![A-Za-z0-9_-])", text or "")))


# What this process read or saved, so macOS asks once per run, not at every look.
_READ: dict = {}
_SAID: set = set()


# A home some test, rig or portable copy named for itself. The store is shared by every MinniCode
# on the account, so a scratch home's fake keys would overwrite the person's real ones, and its
# purge would delete them; such a home keeps its keys in its own config.json.
_OWN_HOME = ("MINNI_CODE_HOME", "MINNICODE_WORKSPACE")


OWN_HOME_NOTE = (
    "This run has a home of its own ({var} is set), so the key is in that folder's settings file "
    "only: a normal minnicode start does not see it, and deleting the folder deletes the key."
)


def own_home_note() -> str:
    """Why a key just saved stays in this home only, or "". A test driver deleted such a home
    and took its saved session with it; a key there would have gone the same way."""
    for name in _OWN_HOME:
        if os.environ.get(name):
            return OWN_HOME_NOTE.format(var=name)
    return ""


def _system():
    """The credential store, or None when there is none, tests asked for the file, or the home is
    not the person's own."""
    from minni_code.mcp import tokens

    if any(os.environ.get(name) for name in _OWN_HOME):
        return None
    return tokens._system_store()


def _errors() -> tuple:
    from minni_code.mcp import tokens

    return (tokens.StoreError, OSError)


def _asks(store) -> bool:
    """The macOS Keychain saves model keys so that macOS asks before any read (put_asking)."""
    return hasattr(store, "put_asking")


def get(name: str) -> str:
    """The key saved in the credential store, or ""; never raises. On a Mac, macOS asks the
    person the first time a run reads it; a refusal is said once, on stderr."""
    if name in _READ:
        return _READ[name]
    store = _system()
    if store is None:
        return ""
    target = _TARGET.format(name=name)
    asks = _asks(store)
    if asks and sys.stderr.isatty():
        # The read waits on a macOS window, which may open behind this one: say so, or the
        # terminal sat blank for up to 90 seconds.
        print(ASKING.format(name=FORMATS[name][0]), file=sys.stderr, flush=True)
    try:
        value = (store.get_asking(target) if asks else store.get(target)) or ""
    except _errors() as e:
        UNREAD[name] = str(e) or type(e).__name__
        _say_once(name, f"MinniCode could not read your saved {FORMATS[name][0]} key: {e}.")
        return ""
    UNREAD.pop(name, None)
    _READ[name] = value
    return value


ASKING = (
    "macOS is asking whether MinniCode may read your saved {name} key: click Allow (or Always "
    "Allow) in its window."
)
# A key that is saved but could not be read this run, and why (macOS was told Deny, or no one
# answered): the message then says so, not that no key is saved (llm.direct.no_key_text).
UNREAD: dict = {}


def _say_once(name: str, text: str) -> None:
    if name not in _SAID:
        _SAID.add(name)
        print(f"{text} It is still saved; /models can replace it.", file=sys.stderr)


def saved(name: str) -> bool:
    """Whether a key is saved in the store, without reading it (no dialog on a Mac)."""
    if _READ.get(name):
        return True
    store = _system()
    if store is None:
        return False
    target = _TARGET.format(name=name)
    try:
        return store.exists(target) if _asks(store) else bool(store.get(target))
    except _errors():
        return False


def _into_store(store, name: str, value: str) -> Optional[str]:
    """Save and check; why it failed, or None."""
    target = _TARGET.format(name=name)
    try:
        if _asks(store):
            store.put_asking(target, value)
            return None
        store.put(target, value)
        return None if store.get(target) == value else "it gave back a different value"
    except _errors() as e:
        return str(e) or type(e).__name__


def put(name: str, value: str, path: Optional[Path] = None) -> str:
    """Save a key in the credential store and take it out of config.json. Where no store exists
    at all (a headless Linux box, a home of its own), config.json, owner-only. A store that is
    there and fails raises KeyStoreError, which says why: the key is not put in a plain file
    instead. Says where it went, for the line the person sees."""
    from minni_code.cli import settings

    store = _system()
    if store is None:
        settings.save_user_settings({name: value}, path)
        return "MinniCode's settings file"
    why = _into_store(store, name, value)
    if why:
        raise KeyStoreError(
            f"{getattr(store, 'where', 'The credential store')} did not save it ({why})"
        )
    settings.save_user_settings({name: None}, path)
    _READ[name] = value
    return getattr(store, "where", "your system's credential store")


def delete(name: str, path: Optional[Path] = None) -> None:
    """Forget a key everywhere MinniCode keeps one."""
    from minni_code.cli import settings

    _READ.pop(name, None)
    store = _system()
    if store is not None:
        try:
            if _asks(store):
                store._delete_one(_TARGET.format(name=name))  # by name, so macOS never asks
            else:
                store.delete(_TARGET.format(name=name))
        except _errors():
            pass
    if path is None or Path(path).exists():
        settings.save_user_settings({name: None}, path)


def forget_all() -> None:
    """For `minnicode uninstall --purge`: the keys live outside the home folder it deletes."""
    store = _system()
    if store is None:
        return
    for name in NAMES:
        try:
            store.delete(_TARGET.format(name=name))
        except _errors():
            pass


def migrate(path: Path) -> list:
    """Move keys still in config.json into the store. Returns the names moved; a key the store
    does not give back stays in the file."""
    from minni_code.cli import settings
    from minni_code.core import config as config_module

    store = _system()
    if store is None:
        return []
    data = config_module._read_json(path)
    moved = []
    for name in NAMES:
        value = data.get(name)
        if isinstance(value, str) and value.strip() and not _into_store(store, name, value.strip()):
            moved.append(name)
    if moved:
        settings.save_user_settings({name: None for name in moved}, path)
    return moved
