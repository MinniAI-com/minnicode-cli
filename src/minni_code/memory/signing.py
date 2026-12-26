"""MinniCode's signature on a memory the person saved.

Delivery trusts a memory's `by: you` line (memory/delivery.py), and a file's lines can be
written by anything that runs as the person: a command they approved, a repo's `npm test`, any
command in auto mode. The model's own tools cannot reach the memory folders (tools/fs.py
refused_location), but a program can. So the person's own writers (/remember, Desktop's Memory
section, /memory triggers, /memory keep) sign the file with a key kept where the model keys are
(core/keys.py: the OS credential store, or the home's own file when the run has a home of its
own), and delivery takes only a `by: you` file whose signature matches its text, byte for byte.
A file written or changed by anything else is not delivered until the person saves it again.

The signature is an HMAC-SHA256 of the whole file with its own `sig:` line taken out. It does
not cover the file's path, so a memory moved between folders by MinniCode keeps it.

What it cannot stop: a program written against MinniCode that reads the key from the same
store. It stops a planted file, not an attacker with the person's own powers.

Signed once at upgrade: the first time a key is made in a home, every `by: you` memory already
there is signed (delivery had never shipped, so none can have been planted for it). A mark file
makes it once: a key lost later is made again without signing what is there.

Every file MinniCode writes is signed: the model's and one with no
`by` too, so a planted file with no `by` line, or `by: model`, is told apart from MinniCode's own
and read as changed outside (memory/lifecycle.py). The first start on this version signs every
memory already there that does not say `by: you`, once (ALL_MARK), the same trade the first
upgrade made; a `by: you` file left unsigned stays left out until the person saves it again.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
import threading
from pathlib import Path
from typing import Optional

KEY_NAME = "memory-signing"
SIG = "sig"
SIGNED = "_signed"  # set on every parsed meta of a `by: you` file; never read from the file
UPGRADE_MARK = "memory-signed-once"
ALL_MARK = "memory-signed-all-once"

_key: Optional[bytes] = None
_key_home: Optional[str] = None
_all_home: Optional[str] = None  # the home whose ALL_MARK this process has already seen to
_lock = threading.Lock()


def _home() -> Path:
    from minni_code.core.config import user_home_dir

    return user_home_dir()


def _store():
    """Where the model keys are kept: the OS credential store, or (a home of its own, tests,
    MINNI_CODE_TOKEN_STORE=file) an owner-only file in the home."""
    from minni_code.core import keys
    from minni_code.mcp import tokens

    return tokens.TokenStore(keys._system(), tokens._File(_home() / "signing.json"))


def reset() -> None:
    """Forget the key read this process (tests, a home change)."""
    global _key, _key_home, _all_home
    with _lock:
        _key = None
        _key_home = None
        _all_home = None


def ready() -> None:
    """Before memories are listed or delivered: the home's key, so the first run with signing
    signs what the person saved before it (once), before anything is judged."""
    key()


def key() -> Optional[bytes]:
    """The home's signing key, made the first time it is needed. None when no store can keep
    one: nothing is signed then, so nothing is delivered (never a key that lasts one run)."""
    global _key, _key_home
    home = str(_home())
    with _lock:
        if _key is not None and _key_home == home:
            return _key
        made = False
        from minni_code.core import filelock

        try:
            with filelock.locked_in_home(Path(home) / KEY_NAME):
                store = _store()
                value = store.get(KEY_NAME) or ""
                if not _usable(value):
                    value = secrets.token_hex(32)
                    store.put(KEY_NAME, value)
                    if store.get(KEY_NAME) != value:
                        return None
                    made = True
        except Exception:  # noqa: BLE001 - no store and no file: nothing is signed
            return None
        _key, _key_home = bytes.fromhex(value), home
    if made:
        _sign_once_at_upgrade(Path(home))
    _sign_all_once(Path(home))
    return _key


def _usable(value: str) -> bool:
    try:
        return len(bytes.fromhex(value)) == 32
    except ValueError:
        return False


def _frontmatter_end(lines: list) -> int:
    """The index of the closing `---`, or -1."""
    if not lines or lines[0].strip() != "---":
        return -1
    for i in range(1, len(lines)):
        if lines[i].strip() == "---":
            return i
    return -1


def _split(text: str) -> tuple:
    """(the text with its frontmatter's `sig:` lines taken out, the last sig value or "")."""
    lines = text.replace("\r\n", "\n").split("\n")
    end = _frontmatter_end(lines)
    if end < 0:
        return "\n".join(lines), ""
    found = ""
    kept = lines[:1]
    for line in lines[1:end]:
        name, sep, value = line.partition(":")
        if sep and name.strip() == SIG:
            found = value.strip()
            continue
        kept.append(line)
    return "\n".join(kept + lines[end:]), found


def _mac(k: bytes, text: str) -> str:
    return hmac.new(k, text.encode("utf-8"), hashlib.sha256).hexdigest()


def sign(text: str) -> str:
    """`text`, a rendered memory file, with MinniCode's `sig:` line as the frontmatter's last.
    Without a key, `text` without any sig line (it is then simply not delivered)."""
    bare, _ = _split(text)
    k = key()
    if k is None:
        return bare
    lines = bare.split("\n")
    end = _frontmatter_end(lines)
    if end < 0:
        return bare
    return "\n".join(lines[:end] + [f"{SIG}: {_mac(k, bare)}"] + lines[end:])


def verify(text: str) -> bool:
    """Whether `text` carries a signature made with this home's key over exactly this text."""
    bare, found = _split(text)
    if not found:
        return False
    k = key()
    return k is not None and hmac.compare_digest(found, _mac(k, bare))


def _sign_once_at_upgrade(home: Path) -> None:
    """Sign every `by: you` memory already in this home, once ever (UPGRADE_MARK)."""
    from minni_code.core import atomic
    from minni_code.memory import memorydir
    from minni_code.tools.fs import ToolError

    mark = home / UPGRADE_MARK
    if mark.exists():
        return
    signed = 0
    for path in _memory_files(home):
        try:
            text = path.read_text(encoding="utf-8")
            meta, _ = memorydir.parse_memory_file(text)
        except (OSError, ToolError, UnicodeDecodeError):
            continue
        if meta.get("by") != "you" or path.is_symlink():
            continue
        try:
            atomic.write_text(path, sign(text))
            signed += 1
        except OSError:
            continue
    try:
        atomic.write_text(mark, f"Signed {signed} memories the person saved.\n")
    except OSError:
        pass


def _sign_all_once(home: Path) -> None:
    """Sign every memory already in this home that does not say `by: you` and is not signed,
    once ever (ALL_MARK). A `by: you` file is never signed here: one left unsigned was changed
    outside MinniCode, and only the person's own save makes it theirs again."""
    global _all_home
    from minni_code.core import atomic
    from minni_code.memory import memorydir
    from minni_code.tools.fs import ToolError

    if _all_home == str(home):
        return
    _all_home = str(home)  # first: parsing a file below asks for the key again
    mark = home / ALL_MARK
    if mark.exists():
        return
    signed = 0
    for path in _memory_files(home):
        try:
            text = path.read_text(encoding="utf-8")
            meta, _ = memorydir.parse_memory_file(text)
        except (OSError, ToolError, UnicodeDecodeError):
            continue
        if meta.get("by") == "you" or path.is_symlink() or verify(text):
            continue
        if meta.get("said"):  # only a save that signs writes this line: the file is not ours
            continue
        try:
            atomic.write_text(path, sign(text))
            signed += 1
        except OSError:
            continue
    try:
        atomic.write_text(mark, f"Signed {signed} memories the person did not save.\n")
    except OSError:
        pass


def _memory_files(home: Path) -> list:
    """Every memory file in this home: both tiers, every project, saved and put away."""
    from minni_code.memory import memorydir

    folders = [home / "memory" / memorydir.ON_DEMAND_DIR]
    projects = home / "projects"
    if projects.is_dir():
        folders += [p / "memory" / memorydir.ON_DEMAND_DIR for p in sorted(projects.iterdir())]
    folders += [f / memorydir.ARCHIVED_DIR for f in list(folders)]
    return [
        path
        for folder in folders
        if folder.is_dir() and not folder.is_symlink()
        for path in sorted(folder.glob("*.md"))
    ]


def written_by_minnicode(path: Path) -> bool:
    """Whether a memory file on disk still verifies (for a rewrite that must not sign a file
    MinniCode did not sign: set_triggers, /memory keep)."""
    try:
        return verify(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError):
        return False
