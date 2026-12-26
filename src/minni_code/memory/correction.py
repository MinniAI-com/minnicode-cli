"""A correction updates the memory it corrects (part of memory upkeep).

When the person's message reads as a correction (custom/learning.is_correction) and shares words
with a saved memory's name, description or triggers, the turn gets a short fenced note naming
that memory: if the message corrects it, save it again under the same name. A memory the person
saved (`by: you`, or with no `by`, as upkeep reads it) is named only so the model tells them; it
is never asked to rewrite one; nor is one that holds the person's own words. A memory the model
saved unasked (lifecycle.unasked) is named on the person's screen only: its name is the model's
text, so the note says that there is one and that search_memory finds it. The note carries names
and scopes only, never a memory's text,
and each memory is named once a session (its delivered key, kept by loader.sync_delivered). No
model call, no write.

Narrowed after a live run: an instruction about the present
moment ("don't push yet") corrects no saved fact and gets no note; the project folder's
own name is not a shared word; a match rests on a word of the memory's name or triggers, or on
STRONG shared words; and a weaker match that shares nothing a stronger one does not is dropped.
The note is advice; what the model may not save is memorydir.model_save_refusal's, in the writer.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from minni_code import extensions
from minni_code.memory import lifecycle, loader, memorydir

MAX_NAMED = 3
LABEL = "correction/"
OVERLAP = 0.5  # as custom/learning.OVERLAP: shared words over the smaller set
MIN_SHARED = 2  # "no, wrong file" must not name every memory that says "file"
STRONG = 3  # shared words that carry a match with none of them in the name or the triggers
_SCOPES = {"project": "this project", "user": "about you"}
# An instruction about now, not a fact that changed ("don't deploy yet"): such a message named
# a memory about its subject, and a model once wrote it over that memory. A bare "now" or "wait"
# is not here: "no, the package manager is pnpm now" and "no wait, it is ruff" are corrections.
_FOR_NOW = re.compile(
    r"\b(yet|not now|for now|right now|for the moment|at the moment|this time|"
    r"until|till|later|hold (on|off)|wait (for|until|till|a|on)|"
    r"(i am|i'm|im) still)\b",
    re.I,
)

SAVE_IT = (
    "This message may correct the saved memory {name} ({where}). If it does, save it again "
    'with save_memory under the same name with scope "{scope}", with the corrected text. If '
    "it does not, ignore this."
)
FIND_IT = (
    "This message may correct a note you saved earlier ({where}) that is not listed to you: "
    "search_memory finds it by the words of this message. If it does correct it, save it again "
    'with save_memory under its own name with scope "{scope}", with the corrected text. If it '
    "does not, ignore this."
)
TELL_THEM = (
    "This message may correct the saved memory {name} ({where}), which the person saved. If it "
    "does, tell them and suggest they save it again with /remember; do not save it yourself: "
    "MinniCode refuses a save over it. If it does not, ignore this."
)
# A file changed outside MinniCode (memory/lifecycle.py, OUTSIDE): not known to be the person's,
# and still never the model's to rewrite.
TELL_THEM_OUTSIDE = (
    "This message may correct the saved memory {name} ({where}), whose file was written or "
    "changed outside MinniCode, so it is not known who wrote it. If it does, tell the person; "
    "do not save it yourself: MinniCode refuses a save over it. If it does not, ignore this."
)


@dataclass(frozen=True)
class Match:
    name: str
    scope: str  # "project" or "user"
    by_person: bool  # by: you, or no `by` at all: never the model's to rewrite
    outside: bool = False  # written or changed outside MinniCode: not known to be the person's
    unlisted: bool = False  # the model saved it unasked: no prompt holds its name

    @property
    def label(self) -> str:
        return LABEL + ("unlisted" if self.unlisted else self.name)


Words = Callable[[str], set]


def _own_words(meta: dict) -> str:
    """What the memory is called and when it applies: its name and triggers."""
    return " ".join(
        [str(meta.get("name") or "").replace("-", " "), str(meta.get("triggers") or "")]
    )


def for_now(text: str) -> bool:
    """Whether the message is about the present moment ("not yet", "for now", "until I say"):
    an instruction for this turn, never a correction of a saved fact."""
    return bool(_FOR_NOW.search(text or ""))


def _shared(said: set, meta: dict, words: Words, generic: set) -> set:
    """The words the message shares with the memory when they make a match, else an empty set."""
    own = words(_own_words(meta)) - generic
    every = own | (words(str(meta.get("description") or "")) - generic)
    shared = said & every
    if len(shared) < MIN_SHARED or len(shared) / min(len(said), len(every)) < OVERLAP:
        return set()
    return shared if shared & own or len(shared) >= STRONG else set()


def matches(root: str, text: str, words: Words) -> list[Match]:
    """The saved memories (project, then about you; never one put away) the correction is
    about, the strongest first (most shared words; then project before about you, then by
    name). `words` splits text into the words that count (custom/learning.words, stop words
    dropped), passed in since custom/ sits beside memory/. A pure read."""
    if for_now(text):
        return []
    generic = words(Path(root).name)  # the project's own name is in every memory about it
    said = words(text) - generic
    if not said:
        return []
    found = []
    for scope in ("project", "user"):
        try:
            metas = memorydir.list_memories(root, scope)
        except Exception:  # noqa: BLE001 - an unreadable memory folder names nothing
            continue
        for meta in metas:
            shared = _shared(said, meta, words, generic)
            if shared:
                # No `by` (saved before provenance) counts as the person's, as upkeep counts it.
                found.append(
                    (
                        shared,
                        Match(
                            meta["name"],
                            scope,
                            lifecycle.never_the_models(meta),
                            lifecycle.whose(meta) is lifecycle.Whose.OUTSIDE,
                            lifecycle.unasked(meta),
                        ),
                    )
                )
    found.sort(key=lambda pair: -len(pair[0]))  # stable: scope and name order within a strength
    kept: list = []
    for shared, match in found:
        # A weaker match that shares only words a stronger one already shares adds nothing:
        # "no, the billing service port is 9090" is about the port's memory, not every memory
        # that says "billing".
        if not any(shared < stronger for stronger, _ in kept):
            kept.append((shared, match))
    return [match for _, match in kept]


def _tell_them() -> str:
    return extensions.current().says("correct the person's memory") or TELL_THEM


def _fenced(match: Match) -> str:
    said = TELL_THEM_OUTSIDE if match.outside else _tell_them() if match.by_person else SAVE_IT
    said = FIND_IT if match.unlisted else said
    note = said.format(name=match.name, where=_SCOPES[match.scope], scope=match.scope)
    return f"\n\n{loader.MEMORY_FENCE}{match.label} ===\n{note}\n{loader.MEMORY_END}"


def for_message(root: str, text: str, words: Words, loaded: set) -> tuple[str, list[str]]:
    """(text to append to the person's message, names for the line on their screen): each
    matching memory not named already this session, at most MAX_NAMED; of the ones the text does
    not name, one a session."""
    out, names = "", []
    for match in matches(root, text, words):
        if len(names) == MAX_NAMED:
            break
        key = loader.DELIVERED + match.label
        if key in loaded:
            continue
        loaded.add(key)
        names.append(match.name)
        out += _fenced(match)
    return out, names
