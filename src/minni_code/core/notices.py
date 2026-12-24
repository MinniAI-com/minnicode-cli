"""Desktop notices: one line on the screen outside the terminal, for work nobody is watching. The
system's own calls; the words go in the environment or as one argument, never into a command
line."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from typing import Optional

_TOAST = r"""
$ErrorActionPreference = 'Stop'
[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] | Out-Null
[Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime] | Out-Null
$title = [System.Security.SecurityElement]::Escape($env:MINNI_TOAST_TITLE)
$body = [System.Security.SecurityElement]::Escape($env:MINNI_TOAST_BODY)
$xml = New-Object Windows.Data.Xml.Dom.XmlDocument
$xml.LoadXml("<toast><visual><binding template='ToastGeneric'><text>$title</text><text>$body</text></binding></visual></toast>")
$app = '{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\WindowsPowerShell\v1.0\powershell.exe'
[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier($app).Show([Windows.UI.Notifications.ToastNotification]::new($xml))
"""  # noqa: E501


def notice_command(title: str, body: str, platform: Optional[str] = None):
    """What to run for one notice on this system: (argv, env or None, stdin text or None)."""
    platform = platform or sys.platform
    if platform == "win32":
        env = {**os.environ, "MINNI_TOAST_TITLE": title, "MINNI_TOAST_BODY": body}
        return ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", "-"], env, _TOAST
    if platform == "darwin":
        # json.dumps quotes and escapes " and \ the way AppleScript reads them; ensure_ascii off,
        # or AppleScript shows "é" as a literal é.
        # Control characters become spaces: JSON would write \b or \u0001, which it cannot read.
        def quoted(words: str) -> str:
            plain = "".join(" " if ord(ch) < 32 or ord(ch) == 127 else ch for ch in words)
            return json.dumps(plain, ensure_ascii=False)

        text, head = quoted(body), quoted(title)
        script = f"display notification {text} with title {head}"
        return ["osascript", "-e", script], None, None
    return ["notify-send", "--", title, body], None, None


# Set by the test suite and the smoke rigs (and inherited by every engine they start, fleet
# children included): no desktop notice is ever shown, so test runs never pop notices on the
# screen of the person running them.
NO_NOTICES_ENV = "MINNICODE_NO_NOTICES"


def show_notice(title: str, body: str) -> bool:
    """Shows one notice. Never raises and never waits on it."""
    if os.environ.get(NO_NOTICES_ENV):
        return False
    try:
        args, env, script = notice_command(title, body)
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        child = subprocess.Popen(  # noqa: S603  a fixed program; the words are data
            args,
            env=env,
            stdin=subprocess.PIPE if script else subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=flags,
        )
        if script:
            child.stdin.write(script.encode())
            child.stdin.close()
        return True
    except Exception:  # noqa: BLE001  no notifier on this system
        return False
