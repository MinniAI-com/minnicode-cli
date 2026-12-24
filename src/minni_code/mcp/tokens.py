"""Where MCP sign-in tokens are kept: the operating system's
credential store, as `gh`, VS Code and Git Credential Manager do.

- Windows: Credential Manager through `ctypes` (CredWriteW, CredReadW, CredDeleteW). A generic
  credential holds at most 2,560 bytes, so a longer value is split across numbered parts.
- macOS: the login Keychain through `security`. The value goes in on stdin (`security -i`,
  hex-encoded), never on a command line another process could read.
- Linux: the Secret Service through `secret-tool`, the value on stdin.

No new dependency: the `keyring` package pulls `cryptography` into the lock on Linux. Where no
store answers (a headless Linux box, a container, WSL), the value goes to `mcp/tokens.json` in
MinniCode's home, written owner-only like its `.env`, and the person is told once.
`MINNI_CODE_TOKEN_STORE=file` picks the file on purpose (tests use it)."""

import json
import os
import shutil
import subprocess
import sys
import threading
from pathlib import Path
from typing import Optional

from minni_code.core import atomic
from minni_code.core import config as config_module

SERVICE = "MinniCode"
WIN_TARGET_PREFIX = "MinniCode/"
WIN_BLOB_MAX = 2560  # CRED_MAX_CREDENTIAL_BLOB_SIZE
_CHUNKS = "chunks:"


class StoreError(Exception):
    """The credential store did not answer as expected."""


def _run(argv: list, stdin: str = "", timeout: float = 20) -> tuple:
    try:
        done = subprocess.run(
            argv, input=stdin.encode("utf-8"), capture_output=True, timeout=timeout, check=False
        )
    except (OSError, subprocess.SubprocessError) as e:
        raise StoreError(str(e)) from None
    return done.returncode, done.stdout.decode("utf-8", errors="replace")


# --- Windows ---


class _Windows:
    where = "Windows Credential Manager"

    def __init__(self) -> None:
        import ctypes
        from ctypes import wintypes

        class FILETIME(ctypes.Structure):
            _fields_ = [("low", wintypes.DWORD), ("high", wintypes.DWORD)]

        class CREDENTIAL(ctypes.Structure):
            _fields_ = [
                ("Flags", wintypes.DWORD),
                ("Type", wintypes.DWORD),
                ("TargetName", wintypes.LPWSTR),
                ("Comment", wintypes.LPWSTR),
                ("LastWritten", FILETIME),
                ("CredentialBlobSize", wintypes.DWORD),
                ("CredentialBlob", ctypes.POINTER(ctypes.c_ubyte)),
                ("Persist", wintypes.DWORD),
                ("AttributeCount", wintypes.DWORD),
                ("Attributes", ctypes.c_void_p),
                ("TargetAlias", wintypes.LPWSTR),
                ("UserName", wintypes.LPWSTR),
            ]

        self._ctypes = ctypes
        self._CREDENTIAL = CREDENTIAL
        advapi = ctypes.WinDLL("advapi32", use_last_error=True)
        self._write = advapi.CredWriteW
        self._write.argtypes = [ctypes.POINTER(CREDENTIAL), wintypes.DWORD]
        self._write.restype = wintypes.BOOL
        self._read = advapi.CredReadW
        self._read.argtypes = [
            wintypes.LPCWSTR,
            wintypes.DWORD,
            wintypes.DWORD,
            ctypes.POINTER(ctypes.POINTER(CREDENTIAL)),
        ]
        self._read.restype = wintypes.BOOL
        self._delete = advapi.CredDeleteW
        self._delete.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD]
        self._delete.restype = wintypes.BOOL
        self._free = advapi.CredFree
        self._free.argtypes = [ctypes.c_void_p]

    GENERIC = 1
    PERSIST_LOCAL_MACHINE = 2
    NOT_FOUND = 1168

    def _put_one(self, target: str, data: bytes) -> None:
        ctypes = self._ctypes
        blob = (ctypes.c_ubyte * len(data)).from_buffer_copy(data)
        cred = self._CREDENTIAL()
        cred.Type = self.GENERIC
        cred.TargetName = target
        cred.CredentialBlobSize = len(data)
        cred.CredentialBlob = ctypes.cast(blob, ctypes.POINTER(ctypes.c_ubyte))
        cred.Persist = self.PERSIST_LOCAL_MACHINE
        cred.UserName = SERVICE
        if not self._write(ctypes.byref(cred), 0):
            raise StoreError(f"CredWriteW failed ({ctypes.get_last_error()})")

    def _get_one(self, target: str) -> Optional[bytes]:
        ctypes = self._ctypes
        found = ctypes.POINTER(self._CREDENTIAL)()
        if not self._read(target, self.GENERIC, 0, ctypes.byref(found)):
            if ctypes.get_last_error() == self.NOT_FOUND:
                return None
            raise StoreError(f"CredReadW failed ({ctypes.get_last_error()})")
        try:
            cred = found.contents
            return ctypes.string_at(cred.CredentialBlob, cred.CredentialBlobSize)
        finally:
            self._free(found)

    def _delete_one(self, target: str) -> None:
        if not self._delete(target, self.GENERIC, 0):
            if self._ctypes.get_last_error() != self.NOT_FOUND:
                raise StoreError(f"CredDeleteW failed ({self._ctypes.get_last_error()})")

    def put(self, key: str, value: str) -> None:
        self.delete(key)
        target, data = WIN_TARGET_PREFIX + key, value.encode("utf-8")
        if len(data) <= WIN_BLOB_MAX:
            self._put_one(target, data)
            return
        parts = [data[i : i + WIN_BLOB_MAX] for i in range(0, len(data), WIN_BLOB_MAX)]
        for i, part in enumerate(parts):
            self._put_one(f"{target}/part{i}", part)
        self._put_one(target, f"{_CHUNKS}{len(parts)}".encode("ascii"))

    def get(self, key: str) -> Optional[str]:
        target = WIN_TARGET_PREFIX + key
        head = self._get_one(target)
        if head is None:
            return None
        if not head.startswith(_CHUNKS.encode("ascii")):
            return head.decode("utf-8")
        count = int(head[len(_CHUNKS) :].decode("ascii"))
        parts = [self._get_one(f"{target}/part{i}") for i in range(count)]
        if any(p is None for p in parts):
            raise StoreError("a stored value is missing a part")
        return b"".join(parts).decode("utf-8")

    def delete(self, key: str) -> None:
        target = WIN_TARGET_PREFIX + key
        head = self._get_one(target)
        if head is not None and head.startswith(_CHUNKS.encode("ascii")):
            for i in range(int(head[len(_CHUNKS) :].decode("ascii"))):
                self._delete_one(f"{target}/part{i}")
        self._delete_one(target)


# --- macOS ---


# `security -i` reads one command line of at most 4096 bytes (MAX_LINE_LEN in Apple's
# security.c); a longer one fails or is cut short, and Claude Code lost OAuth sign-ins to exactly
# that. The value goes in hex, twice its size, so a value over MAC_PART_MAX bytes is split across
# numbered items, as on Windows, and every item is read back once written.
MAC_LINE_MAX = 4096
MAC_PART_MAX = 1800


def _split(value: str, limit: int) -> list:
    """`value` in pieces of at most `limit` UTF-8 bytes, never cutting a character."""
    parts, current, size = [], [], 0
    for ch in value:
        n = len(ch.encode("utf-8"))
        if current and size + n > limit:
            parts.append("".join(current))
            current, size = [], 0
        current.append(ch)
        size += n
    parts.append("".join(current))
    return parts


class _Keychain:
    where = "the macOS Keychain"

    def put(self, key: str, value: str) -> None:
        # The key goes inside a quoted `security -i` command line: a quote, a backslash or a
        # line break in it could end that command and start another. Every key MinniCode makes
        # is safe (server names are [a-z0-9-]); anything else goes to the file instead.
        if any(ch in key for ch in '"\\\r\n'):
            raise StoreError("a key with a quote, backslash or line break is not stored here")
        self.delete(key)
        if len(value.encode("utf-8")) <= MAC_PART_MAX:
            self._put_one(key, value)
            return
        parts = _split(value, MAC_PART_MAX)
        for i, part in enumerate(parts):
            self._put_one(f"{key}/part{i}", part)
        self._put_one(key, f"{_CHUNKS}{len(parts)}")

    # How long a read of an item that asks waits for the person to answer macOS's dialog.
    ASK_TIMEOUT = 90

    def put_asking(self, key: str, value: str) -> None:
        """Save `value` so that macOS asks the person before any program reads it, MinniCode
        included: no application is trusted (`-T ""`). An item `security` made without it trusts
        `security` itself, so any program running as the person could read it with no prompt.
        Checked by its attributes, which read nothing secret and never ask."""
        if any(ch in key for ch in '"\\\r\n') or len(value.encode("utf-8")) > MAC_PART_MAX:
            raise StoreError("that value is not one MinniCode stores this way")
        self._delete_one(key)  # by name: deleting never reads it, so it never asks
        self._put_one(key, value, trusted='-T ""', check=False)
        if not self.exists(key):
            raise StoreError("the Keychain did not keep it")

    def exists(self, key: str) -> bool:
        """Whether an item is saved, read from its attributes: no secret, no dialog."""
        code, _ = _run(["security", "find-generic-password", "-s", SERVICE, "-a", key])
        if code not in (0, 44):
            raise StoreError(f"security exited {code}")
        return code == 0

    def get_asking(self, key: str) -> Optional[str]:
        """An item saved by put_asking: macOS shows its dialog, and this waits for the answer."""
        code, out = _run(
            ["security", "find-generic-password", "-s", SERVICE, "-a", key, "-w"],
            timeout=self.ASK_TIMEOUT,
        )
        if code == 44:
            return None
        if code != 0:
            raise StoreError("macOS did not allow reading it")
        return out.rstrip("\n")

    def _put_one(self, account: str, value: str, trusted: str = "", check: bool = True) -> None:
        command = (
            f'add-generic-password -U -s "{SERVICE}" -a "{account}" {trusted} '
            f"-X {value.encode('utf-8').hex()}\n"
        )
        if len(command.encode("utf-8")) >= MAC_LINE_MAX:
            raise StoreError("the value is too long for one security command")
        code, _ = _run(["security", "-i"], command)
        if code != 0:
            raise StoreError(f"security exited {code}")
        if check and self._get_one(account) != value:
            raise StoreError("the Keychain gave back a different value")

    def _get_one(self, account: str) -> Optional[str]:
        code, out = _run(["security", "find-generic-password", "-s", SERVICE, "-a", account, "-w"])
        if code == 44:
            return None
        if code != 0:
            raise StoreError(f"security exited {code}")
        return out.rstrip("\n")

    def _delete_one(self, account: str) -> None:
        code, _ = _run(["security", "delete-generic-password", "-s", SERVICE, "-a", account])
        if code not in (0, 44):
            raise StoreError(f"security exited {code}")

    def get(self, key: str) -> Optional[str]:
        head = self._get_one(key)
        if head is None or not head.startswith(_CHUNKS):
            return head
        count = int(head[len(_CHUNKS) :])
        parts = [self._get_one(f"{key}/part{i}") for i in range(count)]
        if any(p is None for p in parts):
            raise StoreError("a stored value is missing a part")
        return "".join(parts)

    def delete(self, key: str) -> None:
        head = self._get_one(key)
        if head is not None and head.startswith(_CHUNKS):
            for i in range(int(head[len(_CHUNKS) :])):
                self._delete_one(f"{key}/part{i}")
        self._delete_one(key)


# --- Linux ---


class _SecretService:
    where = "the Secret Service (secret-tool)"

    def put(self, key: str, value: str) -> None:
        argv = ["secret-tool", "store", "--label", f"{SERVICE} {key}", "service", SERVICE]
        code, _ = _run(argv + ["account", key], value)
        if code != 0:
            raise StoreError(f"secret-tool exited {code}")

    def get(self, key: str) -> Optional[str]:
        code, out = _run(["secret-tool", "lookup", "service", SERVICE, "account", key])
        if code != 0:
            return None  # secret-tool says "not found" and "no store" with the same code
        return out.rstrip("\n") or None

    def delete(self, key: str) -> None:
        _run(["secret-tool", "clear", "service", SERVICE, "account", key])


# --- the owner-only file ---


class _File:
    def __init__(self, path: Path) -> None:
        self.path = path

    @property
    def where(self) -> str:
        return f"{self.path} (readable only by you)"

    def _all(self) -> dict:
        data = config_module._read_json(self.path)
        return {k: v for k, v in data.items() if isinstance(v, str)}

    def _save(self, data: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        atomic.write_text(self.path, json.dumps(data, indent=1), private=True)

    def put(self, key: str, value: str) -> None:
        self._save({**self._all(), key: value})

    def get(self, key: str) -> Optional[str]:
        return self._all().get(key)

    def delete(self, key: str) -> None:
        data = self._all()
        if data.pop(key, None) is not None:
            self._save(data)


def file_path() -> Path:
    return config_module.user_home_dir() / "mcp" / "tokens.json"


def _system_store():
    if os.environ.get("MINNI_CODE_TOKEN_STORE") == "file":
        return None
    try:
        if sys.platform == "win32":
            return _Windows()
        if sys.platform == "darwin" and shutil.which("security"):
            return _Keychain()
        if shutil.which("secret-tool"):
            return _SecretService()
    except (OSError, AttributeError):
        return None
    return None


class TokenStore:
    """The system store, with the owner-only file behind it."""

    def __init__(self, system=None, file: Optional[_File] = None) -> None:
        self.system = system
        self.file = file or _File(file_path())
        self.notice: Optional[str] = None  # set once, when a value first lands in the file

    @property
    def where(self) -> str:
        return self.system.where if self.system is not None else self.file.where

    def put(self, key: str, value: str) -> None:
        if self.system is not None:
            try:
                self.system.put(key, value)
                self.file.delete(key)
                return
            except StoreError:
                pass
        self.file.put(key, value)
        if self.notice is None:
            self.notice = (
                "No credential store answered, so MCP sign-in tokens are kept in "
                f"{self.file.where}."
            )

    def get(self, key: str) -> Optional[str]:
        if self.system is not None:
            try:
                found = self.system.get(key)
                if found is not None:
                    return found
            except StoreError:
                pass
        return self.file.get(key)

    def delete(self, key: str) -> None:
        if self.system is not None:
            try:
                self.system.delete(key)
            except StoreError:
                pass
        self.file.delete(key)


_store: Optional[TokenStore] = None
_lock = threading.Lock()


def store() -> TokenStore:
    global _store
    with _lock:
        if _store is None or _store.file.path != file_path():
            _store = TokenStore(_system_store())
        return _store


def reset() -> None:
    global _store
    with _lock:
        _store = None
