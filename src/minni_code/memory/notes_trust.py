"""A repo's own notes and skills, before the user said yes to them, in every mode.

AGENTS.md, CLAUDE.md, their minnimemory modules and a subfolder's MINNI.md are instructions the
model follows, and a cloned repo brings its own. Outside auto mode each command they lead to is
asked. In auto mode nothing is: "first run this command" in a fresh clone ran, unasked, in 8 of
9 live runs. So in the terminal's auto mode they load only once the user said yes to exactly
that text (ask once, skip until yes): the answer is kept per folder and per file's SHA-256 in
the user's own config, and a changed or new file is asked about again.

No project-level override loads until the user approves that exact text:
the gate holds in every mode, not only
auto mode, and covers the project's skills too: .minnicode/skills/ and Claude Code's
.claude/skills/ and .claude/commands/ in the repo.

The terminal has the gate (config.mem_root in MinniCode's home), and an app's engine too
(Config.gate_notes), with the same question and the same saved answers. An app keeps
its project notes in the project, where a git pull can change them, so MINNI.md, its local twin
and their modules wait for a yes to their exact text too. What MinniCode itself writes there, on
notes that were allowed, is recorded as it is written (_writing). A child agent asks nobody: it
gets its session's answers (_from_session). What the user's own notes in MinniCode's home say is
never gated.
"""

import hashlib
import json
import os
from typing import Callable, Optional

from minni_code.core import atomic, child_agent

CONFIG_KEY = "trusted_notes"
_MAX_FOLDERS = 5000  # a walk for nested notes is a courtesy to the question, not the gate
# {"top": real path, "yes": {rel: sha}, "no": {rel: sha}, "own": the Config whose project keeps
# its own notes in the project, or None}
_GATE: Optional[dict] = None


def _sha(path: str) -> Optional[str]:
    try:
        with open(path, "rb") as f:
            return hashlib.sha256(f.read()).hexdigest()
    except OSError:
        return None


def _top(cfg) -> str:
    from minni_code.core.config import host_root

    return os.path.realpath(host_root(cfg))


def _rel(top: str, path: str) -> Optional[str]:
    """`path` from `top`, its letters as they are given, or None outside it."""
    real = os.path.realpath(path)
    try:
        if os.path.commonpath([real, top]) == top:
            return os.path.relpath(real, top).replace("\\", "/")
    except ValueError:  # another drive
        return None
    # A Mac and Windows take `~/APPS/Shop` for ~/Apps/shop, and realpath keeps what it was given.
    above, rest = real, []
    while os.path.dirname(above) != above:
        above, name = os.path.split(above)
        rest.insert(0, name)
        if _same(above, top):
            return "/".join(rest)
    return None


def _same(one: str, other: str) -> bool:
    try:
        return os.path.samefile(one, other)
    except (OSError, ValueError):
        return False


def _saved(top: str) -> dict:
    from minni_code.core import config as config_module

    table = config_module._read_json(config_module.USER_CONFIG_PATH).get(CONFIG_KEY)
    entry = table.get(config_module._root_key(top)) if isinstance(table, dict) else None
    entry = entry if isinstance(entry, dict) else {}
    return {k: v if isinstance(v := entry.get(k), dict) else {} for k in ("yes", "no")}


def sync(cfg) -> bool:
    """Set the gate for this session's mode. True when it was turned on or off."""
    global _GATE
    before = _GATE is not None
    if getattr(cfg, "memory_root", ""):
        top = _top(cfg)
        _GATE = {"top": top, **_saved(top), "own": None}
    elif getattr(cfg, "gate_notes", False):
        top = _top(cfg)
        _GATE = {"top": top, **(_from_session() or _saved(top)), "own": cfg}
    else:
        _GATE = None
    return before != (_GATE is not None)


def _from_session() -> Optional[dict]:
    """A child agent's answers, {relative path: sha}, from the session that started it; None in
    any other session."""
    told = child_agent.told("NOTES")
    if told is None:
        return None
    try:
        yes = json.loads(told or "{}")
    except ValueError:
        yes = {}
    return {"yes": yes if isinstance(yes, dict) else {}, "no": {}}


def for_child() -> str:
    """This session's answers for a child agent it starts: none allowed when it has no gate."""
    return json.dumps(_GATE["yes"] if _GATE else {})


def _own_files(cfg) -> dict:
    """{relative path: sha} of the project's own notes where they are kept in the project:
    MINNI.md, its local twin, the list of their modules and the modules."""
    from minni_code.memory.compile import layouts, read_routes

    out = {}
    for layout in layouts(cfg.memory_file):
        modules = [r.file for r in read_routes(cfg.root, layout)]
        for rel in (layout.source, layout.manifest, layout.readme, *modules):
            path = os.path.join(cfg.root, rel)
            inside = None if os.path.islink(path) else _rel(_GATE["top"], path)  # none is loaded
            sha = _sha(path) if inside else None
            if sha:
                out[inside] = sha
    return out


def _own_left() -> dict:
    """The project's own notes nobody said yes to in this exact text."""
    if _GATE is None or _GATE["own"] is None:
        return {}
    yes = _GATE["yes"]
    return {rel: sha for rel, sha in _own_files(_GATE["own"]).items() if yes.get(rel) != sha}


def allows_own() -> bool:
    """Whether the project's own notes may be loaded: always, unless they are kept in the
    project (an app) and nobody said yes to this text."""
    return not _own_left()


def kept_here() -> bool:
    """The project's own notes are kept in the project (an app)."""
    return _GATE is not None and _GATE["own"] is not None


def _own_names() -> tuple[set, set]:
    """The files and the folders of the project's own notes, from its root."""
    from minni_code.memory.compile import layouts

    ours = layouts(_GATE["own"].memory_file)
    return {n for o in ours for n in (o.source, o.manifest)}, {o.module_dir for o in ours}


def own_places() -> list:
    """The project's own notes where they are kept in the project: the files, and the folders of
    their modules."""
    if not kept_here():
        return []
    root = os.path.realpath(_GATE["own"].root)
    return [os.path.join(root, *name.split("/")) for kind in _own_names() for name in kind]


def is_own(path: str) -> bool:
    """`path` (a real path) is one of the project's own notes, kept in the project (an app), in
    whatever letters it is written: `minni.md` is MINNI.md on a Mac and on Windows. On Linux it is
    a file of its own, and counts too."""
    if not kept_here():
        return False
    root = os.path.realpath(_GATE["own"].root)
    files, folders = _own_names()
    rel = (_rel(root, path) or "").casefold()
    return (
        rel in {name.casefold() for name in files}
        or any(rel.startswith(folder.casefold() + "/") for folder in folders)
        or any(_same(path, os.path.join(root, name)) for name in files)  # another name for it
    )


def names_here() -> set:
    """The file names of the project's own notes without their folder, in small letters."""
    return {n.casefold() for n in _own_names()[0] if "/" not in n} if kept_here() else set()


def is_name(word: str) -> bool:
    """A word of a command names one of the project's own notes, from whatever folder."""
    files, folders = _own_names()
    path = "/" + word.casefold().strip("/")
    folders = {f.casefold() for f in folders} | {os.path.dirname(f).casefold() for f in folders}
    return (
        any(path.endswith("/" + n.casefold()) for n in files)
        or any(path.endswith("/" + f) for f in folders)
        or any(f"/{f.casefold()}/" in path for f in _own_names()[1])
    )


def _writing(path: str) -> Optional[Callable]:
    """Before MinniCode writes a file (atomic.before_write): for the project's own notes, what
    records the new text as the person's own, when all of them were allowed until now."""
    if not is_own(path) or not allows_own():
        return None
    cfg = _GATE["own"]

    def record() -> None:
        left = _own_left()
        if left:
            answer(cfg, left, True)

    return record


atomic.before_write = _writing


def allows(root: str, rel: str) -> bool:
    """Whether this file may be loaded as notes now."""
    if _GATE is None:
        return True
    path = os.path.join(root, rel)
    inside = _rel(_GATE["top"], path)
    if inside is None:
        return True  # the user's own notes, in MinniCode's home
    sha = _sha(path)
    return sha is not None and _GATE["yes"].get(inside) == sha


def blocked(cfg) -> dict:
    """{relative path: sha} of every notes file here the gate keeps out; {} when it is off."""
    if _GATE is None:
        return {}
    from minni_code.memory import routes
    from minni_code.tools import fs

    top, found = _GATE["top"], []
    # With notes of the user's own, AGENTS.md or CLAUDE.md is not loaded, so not asked about.
    own = os.path.isfile(os.path.join(cfg.memory_root or cfg.root, cfg.memory_file))
    host = routes.host_file(top) if not own and fs.root_is_allowed(top) else None
    if host:
        found.append(host)
        found += [r.file for r in routes.engine_routes(top, host)]
    if kept_here():
        theirs = [r.file for r in routes.beside(cfg.root, cfg.memory_file, asked=True)]
        found += [_rel(top, os.path.join(cfg.root, rel)) or "" for rel in theirs]
    found += [rel for rel in (_rel(top, p) for p in project_skill_files(cfg.root)) if rel]
    looked = 0
    for here, dirs, files in os.walk(os.path.realpath(cfg.root)):
        dirs[:] = [d for d in dirs if d not in fs.NOISE_DIRS and d != ".git"]
        named = any(f.casefold() == cfg.memory_file.casefold() for f in files)
        named = named and os.path.isfile(os.path.join(here, cfg.memory_file))
        if named and os.path.realpath(here) != os.path.realpath(cfg.root):
            found.append(_rel(top, os.path.join(here, cfg.memory_file)) or "")
        looked += 1
        if looked >= _MAX_FOLDERS:
            break
    out = _own_left()
    for rel in found:
        sha = _sha(os.path.join(top, rel)) if rel else None
        if sha and _GATE["yes"].get(rel) != sha:
            out[rel] = sha
    return out


def project_skill_files(root: str) -> list:
    """Every skill file the project brings (skills.py), as real paths; never through a link."""
    from minni_code.custom import skills

    out = []
    for rel in skills.project_files(root):
        out.append(os.path.join(root, rel))
    return out


def unanswered(cfg) -> dict:
    """The blocked files the user has not already said no to."""
    no = _GATE["no"] if _GATE else {}
    return {rel: sha for rel, sha in blocked(cfg).items() if no.get(rel) != sha}


def answer(cfg, files: dict, yes: bool) -> None:
    """Keep the user's answer for exactly these files, and use it from now on."""
    from minni_code.core import config as config_module
    from minni_code.core import filelock

    path, key = config_module.USER_CONFIG_PATH, config_module._root_key(_top(cfg))
    with filelock.locked(path):
        table = config_module._read_json(path).get(CONFIG_KEY)
        table = dict(table) if isinstance(table, dict) else {}
        entry = _saved(_top(cfg))
        chosen, other = ("yes", "no") if yes else ("no", "yes")
        entry[chosen].update(files)
        for rel in files:
            entry[other].pop(rel, None)
        table[key] = entry
        config_module._merge_user_config(path, {CONFIG_KEY: table})
    sync(cfg)


def names(files: dict) -> str:
    shown = sorted(files, key=lambda rel: (rel.count("/"), rel))  # MINNI.md before its modules
    more = f" and {len(shown) - 3} more" if len(shown) > 3 else ""
    return ", ".join(shown[:3]) + more
