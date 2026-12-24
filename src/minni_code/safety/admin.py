"""Admin mode: elevated runs whose only approval is Windows' own UAC prompt.

A user-only setting, off by default, turned on in /settings (or Desktop's Settings) after a
warning. With it on:

- the tools and shell commands reach the OS and program folders, and the machine-level
  commands, PowerShell cmdlets and registry commands the shell gate otherwise refuses;
- `run_shell` with `admin: true` runs the command elevated on Windows. Windows' own UAC box is
  the only approval: MinniCode does not ask first (safety.confirm_action).

What stays refused with it on: credential folders and files (.ssh, .aws, browser profiles,
.netrc and the rest of fs._CREDENTIAL_DIRS), MinniCode's own home and install folder (or the
model could switch its own guard off), secrets files, network and device paths, `.git/`.

Read from the user's own config on each call (cached on the file's mtime and size), so a
change in Settings reaches an open session, the terminal's and Desktop's, at once. A
repository's .minnicode.json can never set it (config.USER_ONLY_KEYS).
"""

import json
import os

SETTING = "admin_mode"
WARNING = (
    "Admin mode lets MinniCode reach system and program folders, change machine settings and "
    "the registry, and run commands as administrator after Windows' own prompt. Credential "
    "folders and MinniCode's own settings stay off limits. Turn it on only on a machine you "
    "are willing to have changed."
)

_cache: dict = {"key": None, "on": False}


def _path() -> str:
    from minni_code.core import config

    return str(config.USER_CONFIG_PATH)


def on() -> bool:
    path = _path()
    try:
        st = os.stat(path)
    except OSError:
        return False
    key = (path, st.st_mtime_ns, st.st_size)
    if _cache["key"] != key:
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError):
            data = {}
        _cache["key"] = key
        _cache["on"] = isinstance(data, dict) and data.get(SETTING) is True
    return bool(_cache["on"])


def set_on(value: bool) -> None:
    from minni_code.core import config

    config._merge_user_config(config.USER_CONFIG_PATH, {SETTING: bool(value)})
    _cache["key"] = None
