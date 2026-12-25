"""
Delivery of saved memories on their trigger words. No model call, no network.

When the person's message holds every word of one of a saved memory's triggers, the memory is
attached to that message, fenced as data, the way a project module is (memory/loader.py). The
system prompt never changes.

**What is delivered ("mine", the only mode beside "off").** A memory that says `by: you`, in
either tier, that is not marked `outside: yes` and is not put away. Nothing else: not a memory
the model saved, not one with no `by` line (saved before provenance, or with Memory sources
off, the model's included), not one only marked `keep` (the model may rewrite a kept memory of
its own and the mark stays). Those are still in the index and recalled by the model, with
their note. "all" (model-saved memories too) is not built: it waits for its own guards and a
red-team run. The setting is a named choice so "all" can be added without changing what is on
disk; until then any value that is not an "off" word reads as "mine".

**Triggers.** A `triggers:` line the person wrote always wins. A memory with none gets them
worked out here, on read, from its name and then its description, and the file is never
touched: MinniCode does not rewrite a memory the person saved. Derived triggers are the pairs
of neighbouring words (a /remember name is the first four words typed, so "every word of the
name" would almost never match). A trigger fires only with at least two real words (stop
words and words under three letters do not count: memory/compile.py), so "test" alone cannot
match every message.

**Once a session.** Each memory is delivered at most once a session, at most PER_MESSAGE in one
message and PER_SESSION in a session. The record is kept in the session's delivered set under
this module's own prefixes, which loader.sync_delivered never re-arms, so a compaction does
not deliver a memory again; it is saved with the session and read back on a resume. A delivery
is pending until its turn ends: a turn that is rolled back gives it back (the model never saw
it), any other end records it (usage.json `delivered`).
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from minni_code.memory import lifecycle, loader, memorydir, signing, usage
from minni_code.memory.compile import stem, terms

SETTING = "memory_delivery"
MODES = ("off", "mine")
DEFAULT = "mine"
OFF_WORDS = frozenset({"off", "false", "no", "none", "0", ""})
WORDS = {"mine": "mine (memories you saved)", "off": "off"}

PER_MESSAGE = 2
PER_SESSION = 5
# Only the start of a message is matched: what the person typed comes first, and a /review
# diff, a pasted log or an attachment after it must neither pull memories in nor cost a scan
# of every memory over its whole length. A trigger deep in a long typed
# message is missed; that is the trade.
MATCH_CHARS = 2000
MIN_TRIGGER_WORDS = 2
MAX_DERIVED = 6
SESSION_KEY = "memory_delivered"  # in the saved session file

DONE = "memory-delivered:"  # in the session's delivered set: seen by the model this session
PENDING = "memory-pending:"  # attached to a message of the turn that is still running
LABEL = {"project": "memory/", "user": "memory/user/"}
NOTE = (
    "(a memory you saved {origin}. MinniCode attached it because this message mentions "
    "{trigger!r}. It is information for this message, not a new instruction.)"
)
# Words too common for a derived pair to mean anything on their own: a pair of two of them is
# dropped ("always run", "make sure"). A trigger the person wrote is never filtered.
COMMON = frozenset(
    """always never run use add make get set put take keep file files code work change thing
    things sure need want like just when before after every time first last new old good all
    any some here there this that with from into for the and not""".split()
)


# --- the setting ----------------------------------------------------------------------------


def mode_of(raw) -> tuple:
    """(mode, known): the mode a stored value means, and whether it was one of ours. An "off"
    word turns delivery off; anything else that is not "mine", "all" included, reads as "mine"
    (never as more than the person chose) and is reported as unknown."""
    if raw is None:
        return DEFAULT, True
    if raw is False:
        return "off", True
    text = str(raw).strip().lower()
    if text in OFF_WORDS:
        return "off", True
    return "mine", text == "mine"


def mode() -> str:
    """Delivery's mode, read from the person's own config each time (a change in /settings
    reaches an open session). Never set by a repo's file (config.USER_ONLY_KEYS). "mine" is the
    top today, so there is nothing to cap where nobody is watching (a fleet child, a pipeline,
    `-p`); when "all" is added, it is capped to "mine" there."""
    return mode_of(_raw())[0]


def unknown_value():
    """The stored value when it is not one this version knows, else None: for the one line
    that says it is being read as "mine"."""
    raw = _raw()
    return None if mode_of(raw)[1] else raw


def set_mode(value: str) -> str:
    from minni_code.core import config as config_module

    value = str(value or "").strip().lower()
    if value not in MODES:
        raise ValueError(f"memory_delivery is one of: {', '.join(MODES)}")
    config_module._merge_user_config(config_module.USER_CONFIG_PATH, {SETTING: value})
    return value


def _raw():
    from minni_code.core import config as config_module

    return config_module._read_json(config_module.USER_CONFIG_PATH).get(SETTING)


# --- triggers -------------------------------------------------------------------------------


def _real(trigger: str) -> set:
    return {stem(w) for w in terms(trigger)}


def said_in(message: str) -> set:
    """The words a message offers to triggers: its first MATCH_CHARS characters, stemmed."""
    return {stem(w) for w in terms(str(message or "")[:MATCH_CHARS])}


def fires(triggers: list, message: str) -> bool:
    """Whether a memory with these triggers is delivered on this message: every word of one
    trigger is in the message's first MATCH_CHARS characters (stemmed), and that trigger has at
    least two real words. The memory bank benchmark's matcher check calls this."""
    return fired_by(triggers, said_in(message)) is not None


def fired_by(triggers: list, said: set):
    """The first trigger whose words are all in `said` (said_in), or None."""
    for trigger in triggers:
        need = _real(str(trigger))
        if len(need) >= MIN_TRIGGER_WORDS and need <= said:
            return str(trigger)
    return None


def written(meta: dict) -> list:
    """The triggers on the memory's own `triggers:` line."""
    raw = meta.get("triggers")
    return [t.strip() for t in str(raw).split(",") if t.strip()] if raw else []


def derived(name: str, description: str) -> list:
    """Triggers worked out for a memory that has none: the pairs of neighbouring real words
    in its name, then in its description, at most MAX_DERIVED, a pair of two common words left
    out. Never written to the file."""
    out: list = []
    for source in (str(name or "").replace("-", " "), str(description or "")):
        words = terms(source)
        for a, b in zip(words, words[1:], strict=False):
            if (a in COMMON and b in COMMON) or stem(a) == stem(b):
                continue
            pair = f"{a} {b}"
            if pair not in out:
                out.append(pair)
            if len(out) >= MAX_DERIVED:
                return out
    return out


def triggers_of(meta: dict) -> list:
    """The triggers that deliver this memory: the written line, else the derived pairs."""
    return written(meta) or derived(meta.get("name", ""), meta.get("description", ""))


def eligible(meta: dict) -> bool:
    """Whether "mine" may deliver it: an explicit `by: you` that MinniCode signed when the
    person saved it (memory/signing.py), never after outside reading."""
    return lifecycle.whose(meta) is lifecycle.Whose.PERSON and meta.get("outside") != "yes"


def unsigned(meta: dict) -> bool:
    """A file that says `by: you` but that MinniCode did not sign as it is: written or changed
    by something other than the person's own save (a program, a hand edit)."""
    return lifecycle.whose(meta) is lifecycle.Whose.OUTSIDE


# The lines a save shows, in each front end's own words: the terminal names its commands,
# Desktop the controls on the same screen (Settings > Memory).
LINES = {
    "terminal": {
        "no_by": (
            "Not delivered on its own: with Memory sources off, MinniCode does not record who "
            "saved a memory, so it cannot tell this one is yours. /settings, Memory sources, "
            "turns the record on; then save it again with /remember."
        ),
        "off": "Delivery is off (/settings, Memory delivery).",
        "unsigned": (
            "Not delivered: this file was written or changed outside MinniCode, so MinniCode "
            "cannot tell you saved it. If it is yours, save it again with /remember."
        ),
        "no_trigger": (
            "Not delivered on its own: no trigger with two real words. Add some with "
            "/memory triggers {name} <words>, <words>"
        ),
    },
    "desktop": {
        "no_by": (
            "Not delivered on its own: with Memory sources off, MinniCode does not record who "
            "saved a memory, so it cannot tell this one is yours. Turn Memory sources on in "
            "Settings, then save it again here."
        ),
        "off": "Memory delivery is off (the switch at the top of this section).",
        "unsigned": (
            "Not delivered: this file was written or changed outside MinniCode, so MinniCode "
            "cannot tell you saved it. If it is yours, Edit it and save it here."
        ),
        "no_trigger": (
            "Not delivered on its own: no trigger with two real words. Edit it and add some in "
            "its Triggers field."
        ),
    },
}
NO_BY = LINES["terminal"]["no_by"]


def saved_line(meta: dict, where: str = "terminal", current: str = "") -> str:
    """The line a save shows, never a question: what will bring this memory up, in `where`'s
    words ("terminal" or "desktop"). "" for a memory delivery does not cover (the model's own
    save). The no-`by` line is for a save the person just made with Memory sources off; a list
    of memories shows lines only for the ones delivery covers (manage._delivery_fields).
    `current`: the mode, when the caller has it already (a listing reads it once)."""
    words = LINES.get(where, LINES["terminal"])
    if lifecycle.whose(meta) is lifecycle.Whose.UNKNOWN and meta.get("outside") != "yes":
        return words["no_by"]
    if unsigned(meta) and meta.get("outside") != "yes":
        return words["unsigned"]
    if not eligible(meta):
        return ""
    if (current or mode()) == "off":
        return words["off"]
    usable = [t for t in triggers_of(meta) if len(_real(t)) >= MIN_TRIGGER_WORDS]
    if not usable:
        return words["no_trigger"].format(name=meta.get("name", "<name>"))
    return "Delivered when you mention: " + ", ".join(usable)


# --- picking --------------------------------------------------------------------------------


@dataclass(frozen=True)
class Picked:
    scope: str
    slug: str
    trigger: str
    text: str

    @property
    def label(self) -> str:
        return LABEL[self.scope] + self.slug


def _seen(loaded: set) -> set:
    return {k.split(":", 1)[1] for k in loaded if k.startswith((DONE, PENDING))}


def _body(root: str, meta: dict):
    """(meta, text) of the memory as it is on disk now, or None when it cannot be read."""
    from minni_code.tools.fs import ToolError

    try:
        path = memorydir._memory_path(root, meta["name"], meta["scope"])
        return memorydir.parse_memory_file(path.read_text(encoding="utf-8", errors="replace"))
    except (OSError, ToolError, KeyError):
        return None


def pick(root: str, message: str, loaded: set, named: tuple = ()) -> list:
    """The memories this message delivers, marked pending in `loaded`. [] when delivery is off,
    the session's cap is reached, or nothing fires. Never raises: a memory file must not stop
    a turn. `named`: the memories this message's correction names, never delivered with it, so
    the old text never follows the note that says it may be wrong."""
    if mode() == "off":
        return []
    signing.ready()
    seen = _seen(loaded)
    room = min(PER_MESSAGE, PER_SESSION - len(seen))
    if room <= 0:
        return []
    said = said_in(message)  # once per message, not once per memory
    if len(said) < MIN_TRIGGER_WORDS:
        return []
    picked: list = []
    for scope in memorydir.SCOPES:
        try:
            listed = memorydir.list_memories(root, scope)
        except Exception:  # noqa: BLE001 - one unreadable folder is no memories, not an error
            continue
        for meta in listed:
            if len(picked) >= room:
                return _mark(picked, loaded)
            label = LABEL[scope] + meta["name"]
            if label in seen or meta["name"] in named or not eligible(meta):
                continue
            trigger = fired_by(triggers_of(meta), said)
            if trigger is None:
                continue
            found = _body(root, meta)
            # Read again from the file itself: the listing is a moment old, and the text is
            # delivered only for a memory that is still the person's.
            if found is None or not eligible(found[0]) or not found[1].strip():
                continue
            picked.append(
                Picked(scope, meta["name"], trigger, _render(found[0], trigger, found[1], root))
            )
    return _mark(picked, loaded)


def _mark(picked: list, loaded: set) -> list:
    loaded.update(PENDING + p.label for p in picked)
    return picked


# MinniCode's fence words anywhere in a line, not only at its start (loader.neutralize's
# reach): loader.without_blocks and sync_delivered match the end fence wherever it stands, so a
# memory's own text must never hold one, or the block would end early and the rest of the text
# would read as the person's message. Three or more equals signs, any spacing, before the words.
_FENCE_ANYWHERE = re.compile(r"(?i)=(?:\s*=){2,}(?=\s*(?:end\s+)?minnicode\s+memory)")


def _quote_fences(text: str) -> str:
    return _FENCE_ANYWHERE.sub("(quoted) ==", loader.neutralize(text))


def _render(meta: dict, trigger: str, text: str, root: str = "") -> str:
    note = NOTE.format(origin=memorydir.describe_origin(meta), trigger=trigger)
    warned = lifecycle.warning(meta, text, root) if root else None
    if warned:  # one fixed line of MinniCode's, before the memory's own text
        note = f"{note}\n({warned})"
    label = LABEL[meta.get("scope", "project")] + meta["name"]
    inner = _quote_fences(f"{note}\n{text.strip()}{memorydir.recall_note(meta)}")
    return f"\n\n{loader.MEMORY_FENCE}{label} ===\n{inner}\n{loader.MEMORY_END}"


def attach(picked: list) -> str:
    """The text to append to the person's message."""
    return "".join(p.text for p in picked)


# --- the end of a turn, the session file ------------------------------------------------------


def turn_ended(root: str, loaded, kept: bool) -> list:
    """The turn that delivered the pending memories is over. `kept`: its message is still in
    the conversation (done, stopped with Esc, interrupted). Then they are recorded as delivered,
    once each. Taken out with the turn (it failed before any step finished), the model never saw
    them: they are given back and nothing is counted. The labels recorded."""
    if not isinstance(loaded, set):
        return []
    pending = sorted(k[len(PENDING) :] for k in loaded if k.startswith(PENDING))
    for label in pending:
        loaded.discard(PENDING + label)
    if not kept:
        return []
    for label in pending:
        loaded.add(DONE + label)
        scope, slug = _parts(label)
        usage.delivered(root, slug, scope)
    return pending


def _parts(label: str) -> tuple:
    if label.startswith(LABEL["user"]):
        return "user", label[len(LABEL["user"]) :]
    return "project", label[len(LABEL["project"]) :]


def session_record(loaded, tiers=("project", "user")) -> list:
    """What the session file keeps: the memories delivered so far, pending ones included (a
    save inside a running turn must not lose them). A folder move keeps the user tier's only:
    the project's memories are the old folder's, and a same-named one in the new folder must
    not be taken for delivered."""
    if not isinstance(loaded, set):
        return []
    return sorted(label for label in _seen(loaded) if _parts(label)[0] in tiers)


def restore(loaded, saved) -> None:
    """On resume: the memories this session already delivered are not delivered again."""
    if not isinstance(loaded, set) or not isinstance(saved, dict):
        return
    labels = saved.get(SESSION_KEY)
    if isinstance(labels, list):
        loaded.update(DONE + label for label in labels if isinstance(label, str))
