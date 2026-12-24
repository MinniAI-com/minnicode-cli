"""Search MinniCode's own help (rendered from the docs): plain word scoring, no embeddings, no
network. The help is the terminal's own (_generated/help_index.py) and what the app this session
runs in adds to it (extensions.help_parts). A section's title and the headings above it count more
than its text, and a query that is a section's title, or the exact message MinniCode showed, finds
that section first."""

from __future__ import annotations

import math
import re
from collections import Counter
from functools import lru_cache
from typing import NamedTuple

from minni_code import extensions
from minni_code._generated.help_index import SECTIONS

CAP_CHARS = 4_000
TITLE_WEIGHT = 3.0
PATH_WEIGHT = 1.0
K1, B = 1.2, 0.75  # BM25's usual values, for the text
# The runbook explains messages and the guides explain features: a "how do I" question with no
# sign of trouble in it leans to the guides. A runbook title is the message itself, so for such a
# question its words count only as text ("what is auto mode" is not "(auto mode asks: ...)").
RUNBOOK_ON_HOW_TO = 0.5
_HOW_TO = re.compile(
    r"\s*(?:how|what|where|which|can|could|is there|explain|tell me|show me)\b", re.IGNORECASE
)
_TROUBLE = re.compile(
    r"\b(?:fail\w*|error\w*|won'?t|can'?t|cannot|refus\w*|says?|said|stuck|broken|"
    r"doesn'?t|didn'?t|not work\w*|wrong|why)\b",
    re.IGNORECASE,
)
# "a failed step" names the topic of a how-question, not trouble the user has.
_FAILED_THING = re.compile(
    r"\b(?:a|an|the|my|this|that|each|every)\s+fail(?:ed|ing)\b", re.IGNORECASE
)
_WORD = re.compile(r"[a-z0-9]+")
_STOP = frozenset(
    "a an and are as at be but by can could do does for from had has have how i if in into is "
    "it its me my of on or our so that the their them then there these this to was we were what "
    "when where which who why will with would you your not no dont won doesn didn isn wasn "
    "aren cant should".split()
)


class Section(NamedTuple):
    id: str
    title: str
    source: str
    path: str
    text: str


def _stem(word: str) -> str:
    if len(word) > 4 and word.endswith("ies"):
        return word[:-3] + "y"
    if len(word) > 3 and word.endswith("s") and not word.endswith("ss"):
        return word[:-1]
    return word


def words(text: str) -> list:
    """Lowercase words, stop words out, a plural folded into its singular."""
    return [_stem(w) for w in _WORD.findall(text.lower()) if w not in _STOP and len(w) > 1]


class _Index(NamedTuple):
    sections: tuple
    title_words: tuple  # each title's words, in order
    titles: tuple  # Counter of title words per section
    paths: tuple
    texts: tuple
    lengths: tuple
    average: float
    title_average: float
    idf: dict


@lru_cache(maxsize=2)
def _index(more: tuple = ()) -> _Index:
    return build(tuple(Section(*s) for s in SECTIONS + more))


def build(sections) -> _Index:
    """A BM25 index over any sections: the help's own, or saved memories (memory/search.py)."""
    sections = tuple(sections)
    title_words = tuple(words(s.title) for s in sections)
    titles = tuple(Counter(w) for w in title_words)
    paths = tuple(Counter(words(s.path)) for s in sections)
    texts = tuple(Counter(words(s.text)) for s in sections)
    lengths = tuple(sum(t.values()) for t in texts)
    seen: Counter = Counter()
    for title, text in zip(titles, texts, strict=True):
        seen.update(set(title) | set(text))
    n = len(sections)
    idf = {w: math.log(1 + (n - df + 0.5) / (df + 0.5)) for w, df in seen.items()}
    average = sum(lengths) / max(n, 1)
    title_average = sum(sum(t.values()) for t in titles) / max(n, 1)
    return _Index(sections, title_words, titles, paths, texts, lengths, average, title_average, idf)


def _phrase(query: list, title: list) -> bool:
    """The query's words, in order, inside the title's (or the title's inside the query's)."""
    if len(query) < 2 or len(title) < 2:
        return False
    short, long_ = (query, title) if len(query) <= len(title) else (title, query)
    return any(long_[i : i + len(short)] == short for i in range(len(long_) - len(short) + 1))


def score(query: str, index: _Index = None) -> list:
    """(score, section) for every section the query's words reach, best first; over the help's
    own sections unless `index` (from build) names others."""
    index = index or _index(extensions.current().help_parts())
    asked = words(query)
    terms = list(dict.fromkeys(asked))
    if not terms:
        return []
    how_to = bool(_HOW_TO.match(query)) and not _TROUBLE.search(_FAILED_THING.sub(" ", query))
    found = []
    for i, section in enumerate(index.sections):
        title, path, text = index.titles[i], index.paths[i], index.texts[i]
        message = how_to and section.source.endswith("SUPPORT.md")
        title_weight = 0.0 if message else TITLE_WEIGHT
        total, matched = 0.0, 0
        norm = K1 * (1 - B + B * index.lengths[i] / index.average)
        # A word in a short title ("Use your Claude subscription") says more than the same word
        # in a long quoted message.
        title_norm = (K1 + 1) / (1 + K1 * (1 - B + B * sum(title.values()) / index.title_average))
        for term in terms:
            idf = index.idf.get(term)
            if idf is None:
                continue
            tf = text.get(term, 0)
            hit = title_weight * title_norm * (term in title) + PATH_WEIGHT * (term in path)
            if tf or hit:
                matched += 1
            total += idf * (hit + tf * (K1 + 1) / (tf + norm))
        if not matched:
            continue
        total *= (matched / len(terms)) ** 2  # a section with most of the words beats one word
        if message:
            total *= RUNBOOK_ON_HOW_TO
        elif _phrase(asked, index.title_words[i]):
            total *= 2
        found.append((total, section))
    found.sort(key=lambda pair: (-pair[0], pair[1].id))
    return found


def search(query: str, limit: int = 3) -> list:
    """The `limit` best sections for a question or a message MinniCode showed."""
    return [section for _, section in score(query)[:limit]]


def answer(query: str, limit: int = 3, cap_chars: int = CAP_CHARS) -> str:
    """The best sections as one text of at most `cap_chars` characters."""
    hits = search(query, limit)
    if not hits:
        return (
            f"No help section matches {query!r}. Try other words: a feature's name, or the "
            "exact message MinniCode showed."
        )
    head = (
        f"MinniCode's help for {query!r}: {len(hits)} section{'s' * (len(hits) != 1)} from its "
        "own docs, best first."
    )
    out = head
    for section in hits:
        block = f"\n\n## {section.title}\n({section.path})\n{section.text}"
        room = cap_chars - len(out)
        if len(block) > room:
            cut = "\n(cut here; ask again with narrower words for more)"
            if room > len(cut) + 200:
                out += block[: room - len(cut)].rstrip() + cut
            break
        out += block
    return out
