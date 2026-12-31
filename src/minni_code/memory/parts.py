"""The part of the project's notes that a message needs, not the whole file (O4: ranked sections).

Each on-demand file is cut into parts: at its headings, and a longer section between its paragraphs
and list items. The words of a message rank the parts (BM25, as the help and the saved memories
are searched) over a part's text, the headings above it and its file's trigger words. Small parts
find the place, then the whole of it comes: the section, the list, the steps. The best ones ride
along, each once a session, named with their file and lines, and what had no room says so and how to
open the rest (loader.CUT_NOTE, host_notes.PARTS_LINE).
Nothing is asked of a model, and nothing leaves the computer.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from functools import lru_cache
from typing import NamedTuple

from minni_code.memory.compile import Route, stem, terms

PART_CHARS = 550  # about 140 tokens
MOST = 2  # topics beside one message
TOPIC_CHARS = 4_000  # a section or steps come whole up to here
NAMED_CHARS = 2_000  # the section above that the message names, a plain list in a longer section
NEAR = 0.75  # of the best part's score
FLOOR = 2.0  # below it a part shares only common words with the message
COVER = 1.0  # how much a part gains by holding most of the message's words
HEAD, TRIGGER = 1.0, 1.0  # a word in a heading or in the file's triggers, beside one in the text
K1, B = 1.2, 0.5
FEWEST = 35  # a word is as rare as among this many parts: with one file no word is rare
_CACHED = 256  # files


class Part(NamedTuple):
    route: Route
    title: str  # the headings above it: "Deploy > Roll back"
    first: int  # its lines in the file, from 1
    last: int
    text: str
    whole: bool  # it is all of the file
    of: tuple = ()  # first and last line of the longer thing it is only a part of

    @property
    def label(self) -> str:
        """What names it in its fence: the file, and the lines when there is more of it."""
        lines = "" if self.whole else f":{self.first}-{self.last}"
        return self.route.label + lines


# -- cutting a file ----------------------------------------------------------------------


@lru_cache(maxsize=_CACHED)
def cut(text: str, size: int = PART_CHARS) -> tuple:
    """((headings above, first line, last line, text), ...) for every part of a file, in order."""
    from minni_code.memory.host_notes import headings

    lines = text.split("\n")
    if len(text) <= size:
        whole = text.strip()
        return (("", 1, len(lines), whole),) if whole else ()
    heads = headings(text)
    after = [h.line for h in heads] + [len(lines) + 1]  # where a heading's own text ends, at most
    found = _pieces("", 1, lines[: after[0] - 1], size)
    chain: list = []  # (level, heading) above
    taken = 0
    for n, head in enumerate(heads):
        chain = [c for c in chain if c[0] < head.level] + [(head.level, head.title)]
        if head.line < taken:
            continue
        # A section that fits stays whole with its sub-sections: "which languages?" is answered by
        # all of them, not by the one that shares most words with the message.
        whole = next((h.line for h in heads[n + 1 :] if h.level <= head.level), after[-1])
        fits = _length(list(enumerate(lines[head.line : whole - 1]))) <= size
        taken = whole if fits else after[n + 1]
        above = " > ".join(title for _, title in chain)
        found += _pieces(above, head.line + 1, lines[head.line : taken - 1], size)
    return tuple(found)


def _pieces(title: str, first: int, lines: list, size: int) -> list:
    """One section in pieces of at most `size`, cut before a paragraph, a list item or a table's
    row, in a longer one after a line, and in a longer line anywhere."""
    pieces: list = [[]]
    block: list = []

    def close() -> None:
        if pieces[-1] and _length(pieces[-1]) + _length(block) > size:
            pieces.append([])
        pieces[-1].extend(block)
        block.clear()

    for number, line in enumerate(lines, first):
        starts = not line.strip() or line[:2] in ("- ", "* ", "+ ", "| ") or line[:1].isdigit()
        for at in range(0, max(len(line), 1), size):
            if block and (starts or _length(block) + len(line) > size):
                close()
            block.append((number, line[at : at + size]))
    close()
    out = []
    for piece in pieces:
        while piece and not piece[0][1].strip():
            piece.pop(0)
        while piece and not piece[-1][1].strip():
            piece.pop()
        if piece:
            out.append((title, piece[0][0], piece[-1][0], "\n".join(line for _, line in piece)))
    return out


def _length(rows: list) -> int:
    return sum(len(line) + 1 for _, line in rows)


# -- the whole topic at that place ----------------------------------------------------------------


class _Topic(NamedTuple):
    level: int
    title: str
    line: int  # its heading's, 0 for the file
    own: int  # the last line before its first sub-section
    end: int  # the last line, its sub-sections included
    above: int  # the topic it stands in


@lru_cache(maxsize=_CACHED)
def _topics(text: str) -> tuple:
    from minni_code.memory.host_notes import headings

    heads, last = headings(text), text.count("\n") + 1
    found = [_Topic(0, "", 0, heads[0].line - 1 if heads else last, last, 0)]
    for n, head in enumerate(heads):
        end = next((h.line - 1 for h in heads[n + 1 :] if h.level <= head.level), last)
        own = min(heads[n + 1].line - 1, end) if n + 1 < len(heads) else end
        above = max(i for i, t in enumerate(found) if t.line < head.line <= t.end)
        found.append(_Topic(head.level, head.title, head.line, own, end, above))
    return tuple(found)


_NUMBERED = re.compile(r"\W*(?:[^\W\d]+ )?(\d+)\b")


def _steps(topics: tuple, above: int) -> bool:
    """Its sub-sections are steps: "Step 1: Keys", "2. Adapter"."""
    marks = [_NUMBERED.match(t.title) for t in topics[1:] if t.above == above]
    numbers = [int(m.group(1)) for m in marks if m]
    return len(numbers) > 1 and numbers[0] <= 1 and numbers == sorted(set(numbers))


def _beside(topics: tuple, above: int) -> bool:
    """More than one section stands in it."""
    return sum(t.above == above for t in topics[1:]) > 1


def _named(title: str, message: frozenset) -> bool:
    """The message holds every word of the heading."""
    held = set(words(title))
    return bool(held) and held <= message


_ROW = re.compile(r"\s*(?:[-*+|]|\w{1,3}[.)])\s|\s|$")  # a list's row, what hangs on it, or nothing
_ORDERED = re.compile(r"(?:\w{1,3}[.)]|[-*+] \[.\])\s")  # "1. ", "a) ", "- [ ] "


def _list(lines: list, part: Part, first: int, last: int) -> tuple:
    """The lines of the list or table that this part stands in, inside a longer section."""
    rows = [bool(_ROW.match(line)) for line in lines]
    start, end = part.first, part.last
    if not all(rows[start - 1 : end]):
        return start, end
    while start > first and rows[start - 2]:
        start -= 1
    while end < last and rows[end]:
        end += 1
    return start, end


def _grown(part: Part, message: frozenset, work: bool, text: str) -> Part:
    """The whole of what this part was found in, for steps that arrive in half are worse than
    none: its section, in a section with no room its list, and the section above when its sections
    are steps, when the message names it, or for `work` when others stand beside this one. What
    has no room is named as missing."""
    topics, lines = _topics(text), text.split("\n")

    def fits(first: int, last: int, room: int = TOPIC_CHARS) -> bool:
        return sum(len(line) + 1 for line in lines[first - 1 : last]) <= room

    at = max(i for i, t in enumerate(topics) if t.line < part.first <= t.end)
    first, last = topics[at].line + 1, topics[at].own
    title, of, sure = part.title, (), 0
    if part.last > last:  # a small section with its sub-sections
        last = topics[at].end
    if not fits(first, last):
        of, sure = (first, last), 2
        first, last = _list(lines, part, first, last)
        steps = any(_ORDERED.match(line) for line in lines[first - 1 : last])
        if not fits(first, last, TOPIC_CHARS if steps else NAMED_CHARS):
            first, last = part.first, part.last
    found = False  # what the message is about is here, its neighbours are another matter
    while True:
        topic = topics[at]
        start, end = topic.line + 1, topic.end
        steps, named = _steps(topics, at), _named(topic.title, message)
        why = 3 if steps else 2 if named else int(not found and _beside(topics, at))
        if why and (first > start or last < end):
            room = TOPIC_CHARS if steps or work else NAMED_CHARS if named else 0
            if fits(start, end, room):
                first, last, title, of, sure = start, end, _above(topics, at), (), 0
                found = True
            elif why > sure or steps:
                of, sure = (start, end), why
        # "Install the new packages" names one step of a job, a question names what it is about.
        # Sections with no heading above them are only neighbours in a file.
        one_step = work and end == topic.own and topic.above
        found = found or steps or named and not one_step
        if not at:
            break
        at = topic.above
    while last > first and not lines[last - 1].strip():
        last -= 1
    while first < last and not lines[first - 1].strip():
        first += 1
    body = "\n".join(lines[first - 1 : last])
    if (first, last) == (part.first, part.last):
        body = part.text  # a piece of one very long line
    return Part(part.route, title, first, last, body, False, of)


_PLEASE = re.compile(r"\b(?:can|could|would|will) you\b|\bplease\b", re.IGNORECASE)
_ASKING = re.compile(r"\W*(?:how|what|where|which|who|whose|when|why)\b", re.IGNORECASE)


def _work(message: str) -> bool:
    """It asks for work, not only for a fact: a sentence of it is no question, "ship it" too. A dot
    inside a word (`docs/a.md`, v1.2) ends none."""
    said = [s for s in re.split(r"(?<=[.!?])\s+|\n", message) if re.search(r"\w", s)]
    return bool(_PLEASE.search(message)) or any(
        not s.rstrip().endswith("?") and not _ASKING.match(s) for s in said
    )


def _above(topics: tuple, at: int) -> str:
    chain = []
    while at:
        chain.append(topics[at].title)
        at = topics[at].above
    return " > ".join(reversed(chain))


# -- finding the ones a message needs -------------------------------------------------------------


def words(text: str) -> list:
    """The words as triggers are matched (compile.terms, compile.stem), and the parts of a name:
    `release_tag` counts as release and tag too."""
    found = []
    for word in terms(text):
        pieces = [p for p in word.replace("-", "_").split("_") if len(p) > 1]
        found += [stem(word), *(stem(p) for p in pieces if p != word)]
    return found


class _Index(NamedTuple):
    heads: tuple  # per part, the words of its headings and of its file's name
    fired: tuple  # and of its file's triggers
    texts: tuple
    lengths: tuple
    average: float
    idf: dict


@lru_cache(maxsize=4)
def _index(parts: tuple) -> _Index:
    heads = tuple(frozenset(words(f"{p.route.name} {p.title}")) for p in parts)
    fired = tuple(frozenset(words(" ".join(p.route.triggers))) for p in parts)
    texts = tuple(Counter(words(p.text)) for p in parts)
    lengths = tuple(sum(t.values()) for t in texts)
    seen: Counter = Counter()
    for head, named, text in zip(heads, fired, texts, strict=True):
        seen.update(head | named | set(text))
    n = max(len(parts), FEWEST)
    idf = {w: math.log(1 + (n - df + 0.5) / (df + 0.5)) for w, df in seen.items()}
    average = sum(lengths) / max(len(parts), 1) or 1.0
    return _Index(heads, fired, texts, lengths, average, idf)


def ranked(message: str, parts: tuple) -> list:
    """[(score, how many of the message's words it holds, part)], the best first."""
    of = _index(parts)
    asked = [w for w in dict.fromkeys(words(message)) if w in of.idf]
    most = sum(of.idf[w] for w in asked)
    out = []
    for i, part in enumerate(parts):
        text, head, fired = of.texts[i], of.heads[i], of.fired[i]
        held = [w for w in asked if w in text or w in head or w in fired]
        if not held:
            continue
        norm = K1 * (1 - B + B * of.lengths[i] / of.average)
        score = sum(
            of.idf[w]
            * (text[w] * (K1 + 1) / (text[w] + norm) + HEAD * (w in head) + TRIGGER * (w in fired))
            for w in held
        )
        cover = sum(of.idf[w] for w in held) / most
        out.append((score * cover**COVER, len(held), part))
    out.sort(key=lambda hit: (-hit[0], hit[2].route.file, hit[2].first))
    return out


# Between two questions of one message: "fix the format, and where do the tests live?"
_BETWEEN = re.compile(r"[.?!;,:\n]+|\band\b", re.IGNORECASE)


def best(message: str, routes: list, read) -> list:
    """The parts that ride along with a message. `read` gives a route's text. A message that asks
    two things brings the best part for all of it, then the best for each: their words together
    find a part that holds a little of both and answers neither."""
    parts = tuple(
        Part(route, *piece, len(pieces) == 1)
        for route in routes
        for pieces in [cut(read(route), PART_CHARS)]
        for piece in pieces
    )
    if not parts:
        return []
    asked = [text for text in _BETWEEN.split(message) if len(set(words(text))) > 2]
    near = _near(message, routes, parts)
    if len(asked) > 1:
        near = near[:1] + [part for text in asked for part in _near(text, routes, parts)[:1]]
    asked_for, work = frozenset(words(message)), _work(message)
    out: list = []
    for part in near:
        if not part.whole:
            part = _grown(part, asked_for, work, read(part.route))
        if not any(_holds(other, part) for other in out):
            out = [other for other in out if not _holds(part, other)] + [part]
    return out[:MOST]


def _holds(part: Part, other: Part) -> bool:
    same = part.route.file == other.route.file
    return same and part.first <= other.first and other.last <= part.last


def _near(message: str, routes: list, parts: tuple) -> list:
    """The best part and those near it. One word is enough in a file whose trigger the message
    hits, else two. A trigger is its author's "open this when", so when no part comes near enough,
    the best one of such a file still rides along."""
    from minni_code.memory.routes import hits, message_stems

    found = ranked(message, parts)
    if not found:
        return []
    stems = message_stems(message)
    fires = {route.file for route in routes if hits(route, stems)}
    least = max(FLOOR, NEAR * found[0][0])
    near = [
        part
        for score, held, part in found
        if score >= least and held >= (1 if part.route.file in fires else 2)
    ]
    return near or [part for _, _, part in found if part.route.file in fires][:1]
