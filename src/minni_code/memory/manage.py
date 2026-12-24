"""
Settings' Memory section in MinniCode Desktop: what the section lists, and every change it asks
for. The engine makes each change
here, through the writers and checks the terminal uses: `memorydir.write_memory` with
`Origin(by="you")` as /remember does, `custom/instructions.save` for a standing instruction,
`memorydir.delete_memory` as /forget does, and `upkeep.keep` as /memory keep does. Desktop
sends a request and shows the answer; it never writes a memory file itself.

A memory the person writes here is theirs (`by: you`), so memory upkeep never puts it away.
"Always keep in mind" is a standing instruction (`load: always`), in every session's prompt,
held to the instruction caps; "Look it up" is a saved memory, one line in the index.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from types import SimpleNamespace
from typing import Optional

from minni_code.memory import lifecycle, memorydir, upkeep

KINDS = ("memory", "instruction")
ACTIONS = ("forget", "keep", "bring_back")

NO_PROJECT = "Open a session in a project to change its memories."
EMPTY = "Write what MinniCode should remember."
PROJECT_ALWAYS = (
    "In Desktop, Always keep in mind is for every project. For this project, pick Look it up."
)
CONTROL_CHAR = "Not saved: it contains a control or invisible character."


class Refused(Exception):
    """Why a change was not made, worded for the person."""


@dataclass(frozen=True)
class Target:
    """One row of the section: a saved memory or a standing instruction, in its scope. `away`:
    a memory memory upkeep put away."""

    name: str
    scope: str
    kind: str
    away: bool = False


def target_of(value) -> Optional[Target]:
    """A Target from the protocol's MemoryRef, or None."""
    if not isinstance(value, dict):
        return None
    return Target(
        name=str(value.get("name") or ""),
        scope=str(value.get("scope") or ""),
        kind=str(value.get("kind") or ""),
        away=value.get("away") is True,
    )


_SENTENCE_END = re.compile(r"[.!?](?=\s|$)")


def description_for(body: str) -> str:
    """The index line of a memory the person wrote: the first sentence of its first line, cut
    to fit. The same line /remember writes."""
    first_line = body.split("\n", 1)[0].strip() or body.strip()
    m = _SENTENCE_END.search(first_line)
    sentence = first_line[: m.end()].strip() if m else first_line
    return sentence[: memorydir.MAX_DESCRIPTION_CHARS]


def _cfg(notes: str = ""):
    """What custom/instructions reads: the project's notes folder (the terminal's, in MinniCode's
    home). Desktop has none, so its standing instructions are for every project."""
    return SimpleNamespace(memory_root=notes or "")


def _scope(scope: str, root: Optional[str]) -> str:
    if scope not in memorydir.SCOPES:
        raise Refused("A memory is about you (every project) or about this project.")
    if scope == "project" and not root:
        raise Refused(NO_PROJECT)
    return scope


# --- the list -----------------------------------------------------------------------------


def _content(root: str, row) -> str:
    folder = (
        memorydir.archived_dir(root)
        if row.state == "archived"
        else memorydir.on_demand_dir(root, row.scope)
    )
    try:
        _, content = upkeep._read(folder / f"{row.name}.md")
    except Exception:  # noqa: BLE001 - listing never fails on one file
        return ""
    return content.strip()


# What a row says about memory delivery (memory/delivery.py) when it does not apply: a standing
# instruction, a put-away memory, or delivery off.
NO_DELIVERY = {
    "triggers": [],
    "triggers_written": False,
    "delivery_line": "",
    "delivered": 0,
    "broad": False,
}


def _delivery_fields(root: str, scope: str, archived: bool) -> dict:
    """{name: the row's delivery fields}: the triggers that bring the memory up (written or
    worked out), whether the person wrote them, the line a save shows, how often it was
    delivered, and whether it came up in too many recent sessions. Read, never written."""
    from minni_code.memory import delivery, usage

    if archived:
        return {}
    try:
        from minni_code.memory import signing

        signing.ready()
        metas = memorydir.list_memories(root, scope)
        log = usage.read(root, scope)
    except Exception:  # noqa: BLE001 - listing never fails on delivery's account
        return {}
    current = delivery.mode()  # once per listing, not once per memory
    on = current != "off"
    out = {}
    for meta in metas:
        use = log.of(meta["name"])
        # A line only under a memory delivery covers, as the terminal's /memory shows them: not
        # under the model's, nor under an old one with no record of who saved it.
        covered = on and delivery.eligible(meta)
        # A file that says the person saved it but that MinniCode did not sign: said, so a
        # planted or hand-edited memory is never shown as one that comes up.
        shown = covered or (on and delivery.unsigned(meta))
        out[meta["name"]] = {
            "triggers": delivery.triggers_of(meta),
            "triggers_written": bool(delivery.written(meta)),
            "delivery_line": delivery.saved_line(meta, "desktop", current) if shown else "",
            "delivered": use.delivered if use else 0,
            "broad": covered and usage.broad(use, log.sessions),
        }
    return out


def _memory_items(root: str, scope: str, archived: bool = False) -> list:
    out = []
    fields = _delivery_fields(root, scope, archived)
    for row in upkeep.rows(root, scope, archived=archived):
        out.append(
            {
                "name": row.name,
                "scope": scope,
                "kind": "memory",
                "line": row.description,
                "text": _content(root, row)[: memorydir.MAX_MEMORY_CONTENT_CHARS],
                "detail": row.detail(),
                "state": row.state,
                "by_you": row.by_you,
                "outside": row.outside,
                "always": False,
                **fields.get(row.name, NO_DELIVERY),
            }
        )
    return out


def _instruction_items(notes: str) -> list:
    from minni_code.custom import instructions

    out = []
    for item in instructions.find(_cfg(notes)):
        if item.problem:
            detail, state = item.problem, "skipped"
        elif item.load == "always":
            detail, state = "standing instruction, always kept in mind", "active"
        else:
            words = ", ".join(item.words)
            detail, state = f"standing instruction, when a message says {words}", "active"
        out.append(
            {
                "name": item.name,
                "scope": item.level,
                "kind": "instruction",
                "line": item.description or item.text.split("\n", 1)[0],
                "text": item.text,
                "detail": detail,
                "state": state,
                "by_you": True,
                "outside": False,
                "always": item.load == "always",
                **NO_DELIVERY,
            }
        )
    return out


def _proposal_row(p: dict) -> dict:
    """A proposal as the protocol's MemoryProposal: its fields only (the session id stays home)."""
    return {k: p[k] for k in ("name", "kind", "line", "text", "saved")}


def listing(root: Optional[str], notes: str = "") -> dict:
    """What the Memory section shows: the person's memories and standing instructions (every
    project), then this project's, then the ones memory upkeep put away; the upkeep setting;
    and what Always keep in mind may hold. `root`: the open session's project, or None."""
    from minni_code.core import config as config_module
    from minni_code.custom import instructions
    from minni_code.memory import capture_setting, delivery, proposals

    # Named so: a test refuses a file-open call here.
    open_proposals = proposals.list_open

    items = [i for i in _instruction_items(notes) if i["scope"] == "user"]
    items += _memory_items(root or "", "user")
    if root:
        items += [i for i in _instruction_items(notes) if i["scope"] == "project"]
        items += _memory_items(root, "project")
        items += _memory_items(root, "project", archived=True)
    return {
        "root": root,
        "project": os.path.basename(os.path.normpath(root)) if root else None,
        "upkeep": config_module.memory_upkeep(),
        "delivery": delivery.mode(),
        "capture": capture_setting.mode(),
        "proposals": [_proposal_row(p) for p in open_proposals(root)] if root else [],
        "proposals_left_out": proposals.not_ours(root) if root else [],
        "items": items,
        "always_cap": instructions.ALWAYS_CAP_CHARS,
        "instruction_cap": instructions.MAX_CHARS,
        "project_always": bool(root) and bool(instructions.project_folder(_cfg(notes))),
    }


# --- changes ------------------------------------------------------------------------------


def _check_text(text: str) -> str:
    from minni_code.cli.ui import _CONTROL_CHARS

    text = str(text or "").replace("\r\n", "\n").strip()
    if not text:
        raise Refused(EMPTY)
    secret = memorydir.credential_reason(text)
    if secret:
        raise Refused(f"Not saved: {secret}")
    if _CONTROL_CHARS.search(text.replace("\n", " ").replace("\t", " ")):
        raise Refused(CONTROL_CHAR)
    return text


def _always_total(cfg, scope: str, replacing: str) -> int:
    """The characters always loaded at this level now, the instruction being replaced left out,
    counted before find() drops the ones past the cap."""
    from minni_code.custom import instructions

    total = 0
    for item in instructions.find(cfg):
        if item.level != scope or item.load != "always" or item.name == replacing:
            continue
        if item.problem and not item.problem.startswith("skipped: always-loaded"):
            continue
        total += len(item.text)
    return total


def _save_always(root: Optional[str], notes: str, text: str, scope: str, edit) -> str:
    from minni_code.custom import instructions

    cfg = _cfg(notes)
    if scope == "project" and not instructions.project_folder(cfg):
        raise Refused(PROJECT_ALWAYS)
    replacing = edit.name if edit and edit.kind == "instruction" and edit.scope == scope else ""
    cap = instructions.ALWAYS_CAP_CHARS
    after = _always_total(cfg, scope, replacing) + len(text)
    if after > cap:
        where = "for every project" if scope == "user" else "for this project"
        raise Refused(
            f"Always keep in mind holds {cap:,} characters {where}; this would make {after:,}. "
            "Pick Look it up, or shorten or forget one."
        )
    try:
        saved = instructions.save(
            cfg, text, scope=scope, load_as="always", name=replacing, replacing=replacing
        )
    except ValueError as e:
        raise Refused(f"Not saved: {e}") from None
    return saved.name


def _free_slug(root: str, scope: str, base: str) -> str:
    """A name no memory of this scope has, saved or put away: a new memory never replaces one."""

    def taken(slug: str) -> bool:
        if (memorydir.on_demand_dir(root, scope) / f"{slug}.md").exists():
            return True
        return scope == "project" and memorydir.archived_path(root, slug).exists()

    slug, n = base, 2
    while taken(slug):
        slug, n = f"{base[:44]}-{n}", n + 1
    return slug


def _save_memory(
    root: Optional[str], text: str, scope: str, edit, triggers: Optional[list] = None
) -> str:
    from minni_code.memory import memory_sources
    from minni_code.tools.fs import ToolError

    root = root or ""
    kind, triggers, typed = "note", None, triggers
    if edit and edit.kind == "memory" and edit.scope == scope and not edit.away:
        slug = memorydir.validate_slug(edit.name)
        path = memorydir.on_demand_dir(root, scope) / f"{slug}.md"
        if path.is_file():  # an edit keeps what the person did not change: its type, its triggers
            try:
                meta, _ = upkeep._read(path)
                kind = meta.get("type") or kind
                # The edit makes the memory the person's (by: you), and so deliverable on its
                # triggers (memory/delivery.py). Triggers the model chose are not carried over:
                # MinniCode works new ones out from the name and the text the person saved.
                if lifecycle.says_you(meta):
                    triggers = [t.strip() for t in meta.get("triggers", "").split(",") if t.strip()]
            except Exception:  # noqa: BLE001 - written fresh as a note
                pass
    else:
        slug = _free_slug(root, scope, memorydir.slug_from_text(text))
        if edit and edit.kind == "memory" and not edit.away:
            # An edit that moves the memory to the other tier keeps the person's own triggers
            # too, read from where it was; never the model's.
            triggers = _own_triggers(root, edit)
    if typed is not None:  # the Triggers field: exactly what the person typed
        triggers = typed
    try:
        memorydir.write_memory(
            root,
            slug,
            description_for(text),
            kind,
            text,
            triggers=triggers or None,
            scope=scope,
            origin=memorydir.Origin(by="you"),
            level=memory_sources.level(),
        )
    except ToolError as e:
        raise Refused(str(e)) from None
    return slug


def _own_triggers(root: str, edit: Target) -> Optional[list]:
    """The triggers the person wrote on the memory an edit rewrites, or None (none written, the
    model's, or the file cannot be read)."""
    try:
        slug = memorydir.validate_slug(edit.name)
        meta, _ = upkeep._read(memorydir.on_demand_dir(root, edit.scope) / f"{slug}.md")
    except Exception:  # noqa: BLE001 - none carried over
        return None
    if not lifecycle.says_you(meta):
        return None
    return [t.strip() for t in meta.get("triggers", "").split(",") if t.strip()] or None


def _check_triggers(triggers) -> list:
    """The Triggers field's words, as a save takes them: a list of short phrases, no comma in
    one (commas separate them on disk). The rest (count, length, one line, credentials) is the
    one memory writer's (memorydir.write_memory)."""
    if not isinstance(triggers, list) or not all(isinstance(t, str) for t in triggers):
        raise Refused("Triggers are a list of short words or phrases.")
    listed = list(dict.fromkeys(t.strip() for t in triggers if t.strip()))
    if any("," in t for t in listed):
        raise Refused("A trigger cannot hold a comma: commas separate triggers.")
    seen, out = set(), []
    for t in listed:  # the same trigger twice is one, whatever its case
        if t.lower() not in seen:
            seen.add(t.lower())
            out.append(t)
    return out


def _delivery_said(root: Optional[str], scope: str, name: str) -> str:
    """After a save: what will bring the memory up, as the terminal says it after /remember
    (memory/delivery.py saved_line), or "" when that line does not apply."""
    from minni_code.memory import delivery

    try:
        meta = next(
            (m for m in memorydir.list_memories(root or "", scope) if m["name"] == name), None
        )
        line = delivery.saved_line(meta, "desktop") if meta else ""
    except Exception:  # noqa: BLE001 - the save has already succeeded
        return ""
    return f" {line}" if line else ""


def write(
    root: Optional[str],
    text: str,
    scope: str,
    always: bool,
    edit: Optional[Target] = None,
    notes: str = "",
    triggers: Optional[list] = None,
) -> str:
    """New memory, or Edit: "Always keep in mind" saves a standing instruction, "Look it up" a
    saved memory by you. An edit that changes the kind or the scope writes the new one first and
    then removes the old. The line to show; Refused with the reason, with nothing written.

    `triggers` (a "Look it up" memory only): the words that bring it up, typed by the person in
    the Triggers field; an empty list means none written, so MinniCode works them out from the
    name and the text (memory/delivery.py). None keeps today's rule: an edit carries over only
    triggers the person wrote, never the model's."""
    scope = _scope(scope, root)
    text = _check_text(text)
    if triggers is not None and not always:
        triggers = _check_triggers(triggers)
    if edit is not None:
        if edit.kind not in KINDS:
            raise Refused("MinniCode does not know that memory.")
        _scope(edit.scope, root)
    if always:
        name = _save_always(root, notes, text, scope, edit)
        kind = "instruction"
    else:
        name = _save_memory(root, text, scope, edit, triggers)
        kind = "memory"
    moved = edit is not None and (edit.kind, edit.scope, edit.name) != (kind, scope, name)
    if moved:
        try:
            _remove(root, edit, notes)
        except Refused as e:
            return f"Saved, but the old one stays: {e}"
    if always:
        return "Saved. New sessions keep it in mind."
    said = _delivery_said(root, scope, name)
    if edit is not None and not moved:
        return "Updated. It is yours now, and stays until you forget it." + said
    return "Saved. New sessions look it up when it matters." + said


def _remove(root: Optional[str], target: Target, notes: str = "") -> str:
    from minni_code.custom import instructions
    from minni_code.tools.fs import ToolError

    if target.kind == "instruction":
        removed = instructions.remove(_cfg(notes), target.name, level=target.scope)
        if removed is None:
            raise Refused(f"No standing instruction named {target.name}.")
        return "Forgot that instruction."
    root = root or ""
    if target.scope == "project":
        slug = memorydir.validate_slug(target.name)
        active = memorydir.on_demand_dir(root, "project") / f"{slug}.md"
        if target.away and active.is_file():
            raise Refused(
                f"A memory named {slug} is saved and another was put away; forget the saved "
                "one first."
            )
        if not target.away and not active.is_file():
            raise Refused(f"No memory named {slug}.")
    try:
        memorydir.delete_memory(root, target.name, scope=target.scope)
    except ToolError as e:
        raise Refused(str(e)) from None
    return "Forgot that memory."


def act(root: Optional[str], action: str, target: Optional[Target], notes: str = "") -> str:
    """Forget, Keep or Bring back one row. The line to show; Refused with the reason."""
    from minni_code.tools.fs import ToolError

    if target is None or target.kind not in KINDS or action not in ACTIONS:
        raise Refused("MinniCode does not know that change.")
    _scope(target.scope, root)
    if action == "forget":
        return _remove(root, target, notes)
    if target.kind != "memory" or target.scope != "project":
        raise Refused("Only this project's saved memories are put away, so only they are kept.")
    try:
        said = upkeep.keep(root or "", target.name)
    except ToolError as e:
        raise Refused(str(e)) from None
    if said.startswith("brought back"):
        return "Brought it back. It stays from now on."
    return "Kept. It is never put away."


def set_delivery(mode: str) -> str:
    """The Memory section's delivery switch: the same user-only `memory_delivery` /settings
    writes (memory/delivery.py). "mine" or "off"; nothing else can be set from here."""
    from minni_code.memory import delivery

    try:
        saved = delivery.set_mode(mode)
    except ValueError as e:
        raise Refused(str(e)) from None
    if saved == "off":
        return "Memory delivery is off: nothing is attached to your messages."
    return "Memory delivery is on: a memory you saved comes up when your message mentions it."


def set_capture(mode: str) -> str:
    """The Memory section's capture switch, marked Trial: the same user-only `memory_capture`
    /settings writes (memory/capture_setting.py). "propose" or "off"."""
    from minni_code.memory import capture_setting

    try:
        saved = capture_setting.set_mode(mode)
    except ValueError as e:
        raise Refused(str(e)) from None
    if saved == "off":
        return "Memory capture is off: nothing is proposed."
    return (
        "Memory capture is on, in trial: new sessions propose memories from earlier ones, and "
        "nothing is saved until you accept it."
    )


def proposal(root: Optional[str], action: str, name: Optional[str]) -> str:
    """Accept or drop one of capture's proposals, or undo the last batch: the same functions
    /memory proposed and /memory undo-capture call (memory/proposals.py). A project only."""
    from minni_code.memory import proposals
    from minni_code.tools.fs import ToolError

    if not root:
        raise Refused("Open a project first: proposals belong to a project.")
    try:
        if action == "undo":
            return proposals.undo(root)
        if not name:
            raise Refused("Which proposal?")
        do = proposals.accept if action == "accept" else proposals.drop
        return do(root, name)
    except ToolError as e:
        raise Refused(str(e)) from None


def set_upkeep(on: bool) -> str:
    """The Memory section's switch: the same user-only `memory_upkeep` /settings writes."""
    from minni_code.core import config as config_module

    config_module.set_memory_upkeep(bool(on))
    if on:
        return "Memory upkeep is on for new sessions."
    return "Memory upkeep is off for new sessions."
