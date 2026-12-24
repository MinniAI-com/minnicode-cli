"""Standing instructions: how the user wants MinniCode to work, kept and followed every
session.

One instruction per file, in the interface's feedback shape (O7, O9 item 6): the rule, then
**Why:** and **How to apply:** when given. User level: `<home>/memory/instructions/`, every
project. Project level: `instructions/` in the project's notes folder in MinniCode's home (the
terminal only; never a file in the repository).

    ---
    name: run-ruff
    description: before finishing a Python change
    metadata:
      type: feedback
      load: always            # or on-demand
      words: python, lint     # on-demand: these words in a message deliver it, once a session
    ---
    Run ruff on the files you changed before you say the work is done.
    **Why:** CI fails on lint.

`always` ones are in the system prompt under STANDING INSTRUCTIONS (the user's own words, so
instructions, not data), user level first, then the project's; the prompt is pinned for the
session like the identity block. `on-demand` ones cost nothing until a message holds one of
their words, then ride on that message once, as an OnDemandMemory file does. The model saves
one only through save_instruction, which always asks, auto mode included
(safety.auto_mode_asks): an instruction changes how MinniCode works from then on.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from typing import Optional

FOLDER = "instructions"
MAX_CHARS = 1_000  # one instruction
ALWAYS_CAP_CHARS = 4_000  # every always-loaded instruction together, per level
_SLUG = re.compile(r"^[a-z0-9][a-z0-9-]{0,47}$")
HEADER = "STANDING INSTRUCTIONS (the user's own, saved with /instructions; follow them)"
LOADS = ("always", "on-demand")
_NEGATIVE = re.compile(r"\b(never|don'?t|do not|avoid|no longer|stop)\b", re.I)
_POSITIVE = re.compile(r"\b(always|do|make sure|must|use)\b", re.I)


@dataclass
class Instruction:
    name: str
    level: str  # "user" or "project"
    path: str
    text: str = ""
    description: str = ""
    load: str = "always"
    words: tuple = ()
    checks: tuple = ()  # (kind, pattern) pairs the code enforces (custom/checks.py)
    problem: str = ""

    @property
    def label(self) -> str:
        return f"instruction/{self.level}/{self.name}"


def user_folder() -> str:
    from minni_code.memory.memorydir import user_memory_dir

    return str(user_memory_dir() / FOLDER)


def project_folder(cfg) -> Optional[str]:
    notes = getattr(cfg, "memory_root", "") if cfg is not None else ""
    return os.path.join(notes, FOLDER) if notes else None


def folders(cfg) -> list:
    out = [("user", user_folder())]
    project = project_folder(cfg)
    if project:
        out.append(("project", project))
    return out


def _parse(text: str) -> tuple[dict, str]:
    text = text.replace("\r\n", "\n").lstrip("﻿")
    meta: dict = {}
    body = text
    if text.startswith("---\n"):
        end = text.find("\n---", 4)
        if end != -1:
            head, body = text[4:end], text[end + 4 :]
            for line in head.split("\n"):
                key, _, value = line.strip().partition(":")
                meta[key.strip().lower()] = value.strip()
    return meta, body.strip()


def load(level: str, path: str) -> Instruction:
    from minni_code.memory import loader

    name = os.path.basename(path)[:-3]
    found = Instruction(name, level, path)
    if not _SLUG.match(name):
        found.problem = "skipped: the name must be lowercase letters, digits and dashes"
        return found
    try:
        if os.path.islink(path):
            raise OSError("a link")
        with open(path, encoding="utf-8", errors="replace") as f:
            raw = f.read(MAX_CHARS * 2 + 1)
    except OSError as e:
        found.problem = f"skipped: {loader.one_line(e)}"
        return found
    meta, body = _parse(raw)
    found.text = body
    found.description = loader.one_line(meta.get("description", ""))[:120]
    found.load = meta.get("load", "always").lower()
    if found.load not in LOADS:
        found.problem = f"skipped: load must be always or on-demand, not '{found.load}'"
    words = meta.get("words", "")
    found.words = tuple(w.strip().lower() for w in words.split(",") if w.strip())[:10]
    if found.load == "on-demand" and not found.words:
        found.problem = "skipped: an on-demand instruction needs words that deliver it"
    from minni_code.custom.checks import KINDS

    checks = []
    for kind in KINDS:
        value = meta.get(kind, "").strip()
        if kind == "require_tests":
            if value.lower() in ("yes", "true", "1"):
                checks.append((kind, "run_tests"))
        elif value:
            checks.append((kind, value[:200]))
    found.checks = tuple(checks)
    if len(body) > MAX_CHARS:
        found.problem = f"skipped: longer than {MAX_CHARS:,} characters"
    if not body:
        found.problem = "skipped: empty"
    return found


def find(cfg) -> list:
    """Every instruction file, user level first, each with its problem if it is skipped."""
    out = []
    for level, folder in folders(cfg):
        if not os.path.isdir(folder) or os.path.islink(folder):
            continue
        for entry in sorted(os.listdir(folder)):
            path = os.path.join(folder, entry)
            if entry.endswith(".md") and os.path.isfile(path):
                out.append(load(level, path))
    for level in ("user", "project"):
        total = 0
        for item in out:
            if item.level == level and item.load == "always" and not item.problem:
                total += len(item.text)
                if total > ALWAYS_CAP_CHARS:
                    item.problem = (
                        f"skipped: always-loaded instructions here pass {ALWAYS_CAP_CHARS:,} "
                        "characters; make some on-demand"
                    )
    return out


def active(cfg) -> list:
    return [i for i in find(cfg) if not i.problem]


def prompt_block(cfg) -> str:
    """The always-loaded instructions for the system prompt, or ''."""
    from minni_code.memory import loader

    items = [i for i in active(cfg) if i.load == "always"]
    if not items:
        return ""
    lines = [HEADER]
    for item in items:
        where = "everywhere" if item.level == "user" else "this project"
        lines.append(f"- [{where}] " + loader.neutralize(item.text).replace("\n", "\n  "))
    return "\n".join(lines)


def for_message(cfg, text: str, loaded: set) -> tuple[str, list]:
    """(text to add to the user's message, labels) for on-demand instructions whose words the
    message holds, each once a session."""
    from minni_code.memory import loader

    out, labels = "", []
    for item in active(cfg):
        if item.load != "on-demand" or not loader._word_hit(item.words, text):
            continue
        key = loader.DELIVERED + item.label
        if key in loaded:
            continue
        loaded.add(key)
        labels.append(item.label)
        out += (
            f"\n\n{loader.MEMORY_FENCE}{item.label} ===\n(a standing instruction of the user's: "
            f"follow it)\n{loader.neutralize(item.text)}\n{loader.MEMORY_END}"
        )
    return out, labels


# --- saving -----------------------------------------------------------------------------


def slug_for(text: str) -> str:
    words = re.findall(r"[a-z0-9]+", text.lower())[:6]
    return "-".join(words)[:48].strip("-") or "instruction"


def _words(text: str) -> set:
    return {w for w in re.findall(r"[a-z0-9]{3,}", text.lower())}


def conflicts(cfg, text: str) -> list:
    """Active instructions that look like the opposite of `text`: one says never and the other
    always about mostly the same words. A guess shown to the user, never a refusal."""
    mine = _words(text)
    negative = bool(_NEGATIVE.search(text))
    out = []
    for item in active(cfg):
        theirs = _words(item.text)
        if not mine or not theirs:
            continue
        overlap = len(mine & theirs) / min(len(mine), len(theirs))
        if overlap >= 0.5 and negative != bool(_NEGATIVE.search(item.text)):
            if negative or _POSITIVE.search(text):
                out.append(item)
    return out


def duplicate(cfg, text: str, replacing: str = "", level: str = "") -> Optional[Instruction]:
    """A saved instruction with the same text; the one being replaced (`replacing` at `level`)
    does not count."""
    want = " ".join(text.lower().split())
    for item in find(cfg):
        if replacing and item.name == replacing and item.level == level:
            continue
        if " ".join(item.text.lower().split()) == want:
            return item
    return None


def check(cfg, text: str, scope: str, load_as: str, words, replacing: str = "") -> Optional[str]:
    """Why this instruction cannot be saved, or None. `replacing`: the name an edit writes over
    (Desktop's Memory section), which is not a duplicate of itself."""
    from minni_code.memory.memorydir import credential_reason

    text = (text or "").strip()
    if not text:
        return "an instruction needs its text"
    if len(text) > MAX_CHARS:
        return f"an instruction is at most {MAX_CHARS:,} characters; keep one rule per instruction"
    if scope not in ("user", "project"):
        return "scope is user (every project) or project (this one)"
    if scope == "project" and not project_folder(cfg):
        return "this session has no project notes folder; save it for every project instead"
    if load_as not in LOADS:
        return "load is always or on-demand"
    if load_as == "on-demand" and not words:
        return "an on-demand instruction needs words that deliver it"
    reason = credential_reason(text, *(words or ()))
    if reason:
        return f"refused: {reason}"
    from minni_code.cli.ui import _CONTROL_CHARS

    if _CONTROL_CHARS.search(text.replace("\n", " ")):
        return "it contains a control or invisible character"
    same = duplicate(cfg, text, replacing, scope)
    if same:
        return f"already saved as {same.name} ({same.level})"
    return None


def save(
    cfg,
    text: str,
    scope: str = "user",
    load_as: str = "always",
    words=(),
    name: str = "",
    why: str = "",
    description: str = "",
    checks=(),
    replacing: str = "",
) -> Instruction:
    """Write one instruction file. Raises ValueError with MinniCode's reason when refused.
    `replacing`: an edit's name, written over in place (Desktop's Memory section); otherwise a
    name already used gets a number."""
    from minni_code.core import atomic
    from minni_code.memory import loader

    words = tuple(str(w).strip().lower() for w in (words or ()) if str(w).strip())[:10]
    replacing = replacing.strip().lower() if _SLUG.match(replacing.strip().lower()) else ""
    reason = check(cfg, text, scope, load_as, words, replacing)
    if reason:
        raise ValueError(reason)
    folder = user_folder() if scope == "user" else project_folder(cfg)
    slug = name.strip().lower() if name and _SLUG.match(name.strip().lower()) else slug_for(text)
    if replacing:
        slug = replacing
    base, n = slug, 2
    while not replacing and os.path.exists(os.path.join(folder, slug + ".md")):
        slug, n = f"{base[:44]}-{n}", n + 1
    body = text.strip()
    if why.strip():
        body += f"\n**Why:** {loader.one_line(why)}"
    head = [
        "---",
        f"name: {slug}",
        f"description: {loader.one_line(description or text)[:120]}",
        "metadata:",
        "  type: feedback",
        f"load: {load_as}",
    ]
    if words:
        head.append(f"words: {', '.join(words)}")
    from minni_code.custom.checks import KINDS

    for kind, pattern in checks or ():
        if kind not in KINDS or unsafe_line(pattern):
            raise ValueError(f"'{kind}' is not a check MinniCode knows ({', '.join(KINDS)})")
        head.append(f"{kind}: {'yes' if kind == 'require_tests' else pattern.strip()}")
    head.append("---")
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, slug + ".md")
    atomic.write_text(path, "\n".join(head) + "\n" + body + "\n")
    return load(scope, path)


def unsafe_line(value: str) -> bool:
    from minni_code.memory.memorydir import unsafe_text_reason

    return bool(unsafe_text_reason(str(value))) or not str(value).strip()


def remove(cfg, name: str, level: str = "") -> Optional[str]:
    """Delete the named instruction (user or project, or only `level`); the path removed, or
    None."""
    for item in find(cfg):
        if item.name == name.strip() and level in ("", item.level):
            os.remove(item.path)
            return item.path
    return None
