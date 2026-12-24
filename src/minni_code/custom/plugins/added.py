"""Plugins added to MinniCode, and the lists to browse.

`/plugins add <git url | folder | plugin@list>` puts a copy in `<home>/plugins/<name>/`, off
until the same yes as a found plugin (custom/plugins.turn_on). A git address is cloned by the
person's own git through `tools/git.clone_safely` (no call of MinniCode's own),
into a scratch folder in `<home>/plugins`, then copied: no `.git`, no link, and never the
plugin's `hooks/`, which is left out unread (its hooks are never run, and its hooks file is
never opened). `update` fetches the same source again; a changed file then turns the plugin off
as any change does. `remove` deletes only a folder directly under `<home>/plugins/`.

A list is Claude Code's marketplace format (`.claude-plugin/marketplace.json`): the lists Claude
Code has on disk (`known_marketplaces.json`), read in place with no network, and the ones added
here with `/plugins list add <git url>` into `<home>/plugins/lists/`. Installing from a list is
an add at the commit the list pins (`source.sha`) when it pins one. MinniCode never writes,
edits or deletes anything under `~/.claude` or another tool's folder.
"""

from __future__ import annotations

import json
import os
import re
import secrets
import shutil
import stat
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from minni_code.core import atomic, claude_host, filelock
from minni_code.custom.plugins import layout

RECORD = "plugins_added.json"  # in MinniCode's home: where each added plugin came from
FOLDER = "plugins"
LISTS = "lists"
MARKET_FILE = ".claude-plugin/marketplace.json"
KNOWN_MARKETS = "known_marketplaces.json"
NAME = re.compile(r"[a-z0-9][a-z0-9._-]{0,63}")
# Names a plugin folder can never take: the lists' folder, and what Windows keeps for itself.
RESERVED = frozenset({LISTS, "con", "prn", "aux", "nul"} | {f"com{i}" for i in range(10)})
RESERVED |= {f"lpt{i}" for i in range(10)}
LEFT_OUT = ("hooks",)  # never copied: a plugin's hooks are never run
LEFT_OUT_LABEL = "hooks (never run, not copied)"
MAX_COPY_FILES = 5000
MAX_COPY_BYTES = 100_000_000
_GITHUB_REPO = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+")
_SHA = re.compile(r"[0-9a-f]{40}")
_ENTRY = re.compile(r"([a-z0-9][a-z0-9._-]{0,63})@([A-Za-z0-9][A-Za-z0-9._-]{0,63})")
# Tests clone a scratch repo by file://; a person adds a folder by its path instead.
LOCAL_CLONE_OK = False


class AddRefused(ValueError):
    """An add, update, remove or list change that did not happen; the message says why."""


def home_folder() -> Path:
    from minni_code.core import config

    return config.user_home_dir() / FOLDER


def lists_folder() -> Path:
    return home_folder() / LISTS


def _record_path() -> Path:
    from minni_code.core import config

    return config.user_home_dir() / RECORD


def records() -> dict:
    try:
        data = json.loads(_record_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    plugins = data.get("plugins") if isinstance(data, dict) else None
    if not isinstance(plugins, dict):
        return {}
    # A record whose name is not a plain folder name is never acted on (remove, update).
    return {
        k: v
        for k, v in plugins.items()
        if isinstance(k, str) and NAME.fullmatch(k) and k not in RESERVED and isinstance(v, dict)
    }


def _write_records(change) -> None:
    path = _record_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    with filelock.locked(path):
        data = records()
        change(data)
        text = json.dumps({"plugins": data}, indent=2, ensure_ascii=False) + "\n"
        atomic.write_bytes(path, text.encode("utf-8"))


@dataclass
class MinnicodeFinder:
    """The plugins added here: each folder `<home>/plugins/<name>/` with a record."""

    notes: list = field(default_factory=list)

    def installed(self) -> tuple:
        out, notes = [], []
        for name, record in sorted(records().items()):
            root = home_folder() / name
            if not root.is_dir() or root.is_symlink():
                notes.append(f"{name}: added, but its folder {root} is gone (/plugins remove)")
                continue
            found, _ = layout.read_plugin(
                root,
                plugin_id=plugin_id(name),
                source="minnicode",
                fallback_name=name,
                where=str(record.get("list") or ""),
                left_out=(LEFT_OUT_LABEL,) if record.get("left_out") else (),
            )
            out.append(found)
        return out, notes


def plugin_id(name: str) -> str:
    return f"{name}@minnicode"


# --- copying ----------------------------------------------------------------------------------


def _remove_tree(path: Path) -> None:
    """Delete a folder MinniCode made, read-only files too (git's objects on Windows)."""

    def again(func, target, _exc):
        try:
            os.chmod(target, stat.S_IWRITE)
            func(target)
        except OSError:
            pass

    if path.is_symlink():
        path.unlink()
    elif path.exists() and sys.version_info >= (3, 12):
        shutil.rmtree(path, onexc=again)
    elif path.exists():
        shutil.rmtree(path, onerror=again)


def _copy_tree(src: Path, dest: Path) -> bool:
    """Copy a plugin's regular files: never `.git`, a link, a junction or `hooks/` (left out
    unread). True when hooks were left out. Refuses a plugin over the size caps."""
    left_out = False
    count = size = 0
    dest.mkdir(parents=True)
    for top, dirs, files in os.walk(src, followlinks=False):
        here = Path(top)
        rel_top = here.relative_to(src)
        keep = []
        for d in sorted(dirs):
            path = here / d
            if d == ".git" or path.is_symlink() or _is_junction(path):
                continue
            if rel_top == Path(".") and d in LEFT_OUT:
                left_out = True
                continue
            keep.append(d)
            (dest / rel_top / d).mkdir()
        dirs[:] = keep
        for name in sorted(files):
            path = here / name
            if path.is_symlink() or not path.is_file():
                continue
            count += 1
            size += path.stat().st_size
            if count > MAX_COPY_FILES or size > MAX_COPY_BYTES:
                raise AddRefused(
                    f"the plugin is over {MAX_COPY_FILES:,} files or {MAX_COPY_BYTES:,} bytes"
                )
            shutil.copyfile(path, dest / rel_top / name, follow_symlinks=False)
    return left_out


def _is_junction(path: Path) -> bool:
    check = getattr(os.path, "isjunction", None)
    return bool(check and check(path))


def _is_plugin(folder: Path) -> bool:
    return any(
        (folder / part).exists() and not (folder / part).is_symlink()
        for part in (layout.MANIFEST, "skills", "commands")
    )


def _name_for(folder: Path, fallback: str) -> str:
    """The plugin's own name when it is a usable folder name, else the address's last part."""
    manifest = {}
    if (folder / layout.MANIFEST).is_file():
        try:
            manifest = layout._json(layout.read_bytes(folder / layout.MANIFEST))
        except OSError:
            manifest = {}
    for candidate in (manifest.get("name"), fallback):
        if isinstance(candidate, str):
            name = candidate.strip().lower()
            if name.endswith(".git"):
                name = name[:-4]
            if NAME.fullmatch(name) and name not in RESERVED:
                return name
    raise AddRefused(
        "the plugin has no usable name: give it one in .claude-plugin/plugin.json "
        "(lowercase letters, digits, dots, dashes)"
    )


def _tail(source: str) -> str:
    return re.split(r"[/\\:]", source.rstrip("/\\"))[-1]


def _scratch() -> Path:
    folder = home_folder()
    folder.mkdir(parents=True, exist_ok=True)
    return folder / f".adding-{secrets.token_hex(4)}"


def _clone(url: str, dest: Path, commit: Optional[str]) -> None:
    from minni_code.tools import git
    from minni_code.tools.fs import ToolError

    try:
        git.clone_safely(url, str(dest), local_ok=LOCAL_CLONE_OK, commit=commit)
    except ToolError as e:
        raise AddRefused(str(e)) from e


def _fetch(origin: dict, scratch: Path) -> Path:
    """The plugin's files from `origin` in the scratch folder: a clone (at the pinned commit,
    into its subfolder) or the folder itself. Returns the plugin's folder."""
    if origin["kind"] == "folder":
        folder = Path(origin["source"])
        if not folder.is_dir():
            raise AddRefused(f"{folder} is not a folder")
        return folder
    clone = scratch / "clone"
    _clone(origin["source"], clone, origin.get("commit") or None)
    folder = clone
    sub = origin.get("path") or ""
    if sub:
        rel = layout._inside(clone, sub)
        folder = clone / rel if rel else clone
        if not rel or not folder.is_dir() or folder.is_symlink():
            raise AddRefused(f"the repository has no folder {sub}")
    return folder


def _place(origin: dict, *, name: Optional[str] = None) -> tuple:
    """Fetch and copy into `<home>/plugins/.new-*`; (the new folder, its name, hooks left out)."""
    scratch = _scratch()
    try:
        folder = _fetch(origin, scratch)
        if not _is_plugin(folder):
            raise AddRefused(
                f"{origin['source']} holds no plugin (.claude-plugin/plugin.json, skills/ or "
                "commands/)"
            )
        name = name or _name_for(folder, origin.get("name") or _tail(origin["source"]))
        staged = home_folder() / f".new-{secrets.token_hex(4)}"
        try:
            left_out = _copy_tree(folder, staged)
        except BaseException:
            _remove_tree(staged)
            raise
        return staged, name, left_out
    finally:
        _remove_tree(scratch)


# --- add, update, remove ----------------------------------------------------------------------


def origin_of(source: str) -> dict:
    """What `source` means: a plugin in a list (`name@list`), a git address or a folder."""
    text = (source or "").strip()
    if not text:
        raise AddRefused("give a git address, a folder, or a plugin from a list (name@list)")
    entry = _ENTRY.fullmatch(text)
    if entry and not text.lower().startswith("git@"):
        return from_list(entry.group(1), entry.group(2))
    lowered = text.lower()
    if lowered.startswith(("https://", "ssh://", "git@", "file://")):
        return {"kind": "git", "source": text}
    folder = Path(text).expanduser()
    if folder.is_dir():
        real = Path(os.path.realpath(folder))
        inside = Path(os.path.realpath(home_folder()))
        if real == inside or inside in real.parents:
            raise AddRefused("that folder is already in MinniCode's plugins")
        return {"kind": "folder", "source": str(real)}
    raise AddRefused(f"{text} is not a git address (https, ssh) or a folder on this computer")


def add(source: str) -> str:
    """Add a plugin, off; returns its id. The caller shows its card and asks the yes."""
    origin = origin_of(source)
    staged, name, left_out = _place(origin)
    final = home_folder() / name
    if name in records() or final.exists():
        _remove_tree(staged)
        raise AddRefused(
            f"You already added a plugin named {name}: /plugins update {name}, or "
            f"/plugins remove {name} first."
        )
    os.replace(staged, final)
    record = {k: v for k, v in origin.items() if v}
    record.update(left_out=left_out, added=time.strftime("%Y-%m-%dT%H:%M:%S"))
    _write_records(lambda data: data.__setitem__(name, record))
    return plugin_id(name)


def _added_name(plugin_id_or_name: str) -> str:
    text = (plugin_id_or_name or "").strip()
    name = text[: -len("@minnicode")] if text.endswith("@minnicode") else text
    if name not in records():
        raise AddRefused(
            f"{text} was not added to MinniCode. A plugin from Claude Code is updated and "
            "removed in Claude Code; /plugins off stops using it here."
        )
    return name


def update(plugin_id_or_name: str) -> tuple:
    """Fetch an added plugin's source again (a list's plugin at the commit the list pins now).
    (name, whether its files changed)."""
    name = _added_name(plugin_id_or_name)
    record = records()[name]
    origin = {k: record.get(k) for k in ("kind", "source", "commit", "path", "list", "entry")}
    if record.get("list") and record.get("entry"):
        origin = from_list(record["entry"], record["list"])
    before = layout.read_plugin(
        home_folder() / name, plugin_id=plugin_id(name), source="minnicode", fallback_name=name
    )[0].digest
    staged, _, left_out = _place(origin, name=name)
    old = home_folder() / f".old-{secrets.token_hex(4)}"
    final = home_folder() / name
    _check_under(final, home_folder())
    os.replace(final, old)
    os.replace(staged, final)
    _remove_tree(old)
    record = {**record, **{k: v for k, v in origin.items() if v}, "left_out": left_out}
    record["updated"] = time.strftime("%Y-%m-%dT%H:%M:%S")
    _write_records(lambda data: data.__setitem__(name, record))
    after = layout.read_plugin(
        final, plugin_id=plugin_id(name), source="minnicode", fallback_name=name
    )[0].digest
    return name, after != before


def _check_under(path: Path, parent: Path) -> None:
    """`path` is a real folder directly inside `parent`: never a link or a junction, never
    anywhere else."""
    real_parent = os.path.normcase(os.path.realpath(parent))
    real = os.path.normcase(os.path.realpath(path))
    if (
        path.is_symlink()
        or _is_junction(path)
        or os.path.dirname(real) != real_parent
        or os.path.normcase(os.path.basename(real)) != os.path.normcase(path.name)
    ):
        raise AddRefused(f"{path} is not a folder MinniCode made; nothing was deleted")


def remove(plugin_id_or_name: str) -> str:
    """Delete an added plugin's folder in `<home>/plugins/` and its record; never anything else."""
    name = _added_name(plugin_id_or_name)
    folder = home_folder() / name
    if folder.exists() or folder.is_symlink():
        _check_under(folder, home_folder())
        _remove_tree(folder)
    _write_records(lambda data: data.pop(name, None))
    return name


# --- lists ------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Entry:
    name: str
    description: str
    version: str
    origin: dict  # what origin_of would give, or {} when it cannot be installed
    why: str = ""  # why it cannot be installed


@dataclass(frozen=True)
class Market:
    name: str
    where: str  # "claude" (Claude Code's, read in place) or "minnicode" (added here)
    path: Path
    entries: tuple
    problem: str = ""


def _market_at(name: str, where: str, root: Path) -> Market:
    try:
        data = layout._json(layout.read_bytes(root / MARKET_FILE))
    except OSError as e:
        return Market(name, where, root, (), f"{MARKET_FILE} could not be read: {e}")
    raw = data.get("plugins")
    if not isinstance(raw, list):
        return Market(name, where, root, (), f"{MARKET_FILE} lists no plugins")
    meta = data.get("metadata") if isinstance(data.get("metadata"), dict) else {}
    plugin_root = meta.get("pluginRoot") if isinstance(meta.get("pluginRoot"), str) else ""
    entries = []
    for item in raw[: layout.MAX_PARTS]:
        if not isinstance(item, dict) or not isinstance(item.get("name"), str):
            continue
        origin, why = _entry_origin(item.get("source"), root, plugin_root)
        if origin:
            origin = {**origin, "name": item["name"], "list": name, "entry": item["name"]}
        entries.append(
            Entry(
                name=layout._text(item["name"]),
                description=layout._text(item.get("description")),
                version=layout._text(item.get("version")),
                origin=origin,
                why=why,
            )
        )
    return Market(name, where, root, tuple(entries))


def _entry_origin(source, root: Path, plugin_root: str) -> tuple:
    """(origin, why not): a list entry's `source` in the forms MinniCode installs."""
    if isinstance(source, str):
        rel = source if source.startswith("./") or not plugin_root else f"{plugin_root}/{source}"
        if rel.strip().replace("\\", "/").rstrip("/") in ("", "."):
            return {"kind": "folder", "source": str(root)}, ""  # "./": the list is the plugin
        inside = layout._inside(root, rel)
        if not inside:
            return {}, "its folder is outside the list"
        return {"kind": "folder", "source": str(root / inside)}, ""
    if not isinstance(source, dict):
        return {}, "the list does not say where it is"
    kind = source.get("source")
    sha = source.get("sha")
    if sha is not None and not (isinstance(sha, str) and _SHA.fullmatch(sha)):
        return {}, "the list's commit (sha) is not a full commit id"
    if source.get("ref") and not sha:
        return {}, (
            "the list pins a branch or tag (ref) without a commit; MinniCode installs a "
            "pinned commit or the default branch"
        )
    if kind == "github":
        repo = source.get("repo")
        if not isinstance(repo, str) or not _GITHUB_REPO.fullmatch(repo):
            return {}, "the list's GitHub repo is not owner/name"
        url = f"https://github.com/{repo}.git"
    elif kind in ("url", "git", "git-subdir"):
        url = source.get("url")
        if isinstance(url, str) and _GITHUB_REPO.fullmatch(url):
            url = f"https://github.com/{url}.git"
        if not isinstance(url, str) or not url.strip():
            return {}, "the list gives no address"
    else:
        return {}, f"MinniCode installs from git and from the list's own folder, not {kind}"
    origin = {"kind": "git", "source": url.strip(), "commit": sha or ""}
    if kind == "git-subdir":
        path = source.get("path")
        if not isinstance(path, str) or not layout._inside(root, path):
            return {}, "the list's folder in the repository is not a path inside it"
        origin["path"] = path
    return origin, ""


def markets() -> tuple:
    """(every list, notes): the ones added here, then Claude Code's, read where they are."""
    out, notes = [], []
    folder = lists_folder()
    if folder.is_dir():
        for name in sorted(os.listdir(folder)):
            root = folder / name
            if root.is_dir() and not root.is_symlink() and not name.startswith("."):
                out.append(_market_at(name, "minnicode", root))
    known = claude_host.user_dir() / "plugins" / KNOWN_MARKETS
    if known.is_file():
        try:
            data = layout._json(layout.read_bytes(known))
        except OSError as e:
            data, notes = {}, [f"Claude Code's lists ({known}) could not be read: {e}"]
        for name, entry in sorted(data.items()):
            place = entry.get("installLocation") if isinstance(entry, dict) else None
            if not isinstance(place, str) or any(m.name == name for m in out):
                continue
            root = Path(place)
            if not root.is_dir() or root.is_symlink():
                notes.append(f"{name}: Claude Code lists it at {root}, which is not a folder")
                continue
            out.append(_market_at(name, "claude", root))
    return out, notes


def from_list(entry: str, market: str) -> dict:
    lists, _ = markets()
    found = next((m for m in lists if m.name == market), None)
    if found is None:
        raise AddRefused(f"No list named {market}: /plugins browse shows the lists.")
    item = next((e for e in found.entries if e.name == entry), None)
    if item is None:
        raise AddRefused(f"The list {market} has no plugin named {entry}.")
    if not item.origin:
        raise AddRefused(f"{entry} from {market} cannot be installed: {item.why}")
    return dict(item.origin)


def list_add(url: str) -> str:
    """Clone a list into `<home>/plugins/lists/<name>/`; returns its name."""
    text = (url or "").strip()
    if not text.lower().startswith(("https://", "ssh://", "git@", "file://")):
        raise AddRefused(f"{text} is not a git address (https, ssh)")
    scratch = _scratch()
    try:
        clone = scratch / "clone"
        _clone(text, clone, None)
        try:
            data = layout._json(layout.read_bytes(clone / MARKET_FILE))
        except OSError as e:
            raise AddRefused(f"{text} holds no plugin list ({MARKET_FILE}): {e}") from e
        if not isinstance(data.get("plugins"), list):
            raise AddRefused(f"{text}'s {MARKET_FILE} lists no plugins")
        name = ""
        for candidate in (data.get("name"), _tail(text)):
            if isinstance(candidate, str):
                candidate = candidate.strip().lower().removesuffix(".git")
                if NAME.fullmatch(candidate) and candidate not in RESERVED:
                    name = candidate
                    break
        if not name:
            raise AddRefused("the list has no usable name")
        final = lists_folder() / name
        if final.exists():
            raise AddRefused(f"You already have a list named {name}: /plugins list remove {name}")
        staged = home_folder() / f".new-{secrets.token_hex(4)}"
        try:
            _copy_tree(clone, staged)
        except BaseException:
            _remove_tree(staged)
            raise
        lists_folder().mkdir(parents=True, exist_ok=True)
        os.replace(staged, final)
        return name
    finally:
        _remove_tree(scratch)


def list_remove(name: str) -> str:
    """Delete a list added here; Claude Code's lists are Claude Code's."""
    name = (name or "").strip()
    folder = lists_folder() / name
    if not NAME.fullmatch(name) or not folder.is_dir():
        raise AddRefused(
            f"No list named {name} was added to MinniCode. Claude Code's lists are removed in "
            "Claude Code."
        )
    _check_under(folder, lists_folder())
    _remove_tree(folder)
    return name


def browse_view() -> dict:
    """The fields of the app's `plugin_lists` message."""
    lists, notes = markets()
    return {
        "lists": [
            {
                "name": m.name,
                "where": m.where,
                "path": str(m.path),
                "problem": m.problem,
                "plugins": [
                    {
                        "name": e.name,
                        "description": e.description,
                        "version": e.version,
                        "installable": bool(e.origin),
                        "why": e.why,
                        "pinned": bool(e.origin.get("commit")),
                    }
                    for e in m.entries
                ],
            }
            for m in lists
        ],
        "notes": notes,
    }
