"""A turn that was asked to remember something ends with a save, or says that nothing was saved.

A free model answered "remember that I prefer British spelling" with "Understood. I'll keep that
going forward." and called no tool, so the next session knew nothing of it. Whether a save
happened is on record here from the tools' own results (`note`), never from the reply. The turn
loop (engine/agent.py) asks the model once when nothing was saved, and tells the person when
there is still nothing.

`request_in` gives the person's own words after "remember": a note saved in that turn shows
those to later sessions, never what the model wrote (memorydir.write_memory).
"""

from __future__ import annotations

import re

from minni_code.core import tool_records

# The tools whose success keeps what the person said for a later session.
SAVE_TOOLS = tool_records.doing(tool_records.SAVES)
SAVED, DECLINED, FAILED = "saved", "declined", "failed"

# "remember" said to MinniCode: it starts a sentence, or follows only words that lead up to an
# order ("hey, can you remember that ..."). "Do you remember that bug?" and "make the form
# remember my choice" are not one. Neither is "remember to run the tests", a step of the task.
_LEAD = (
    r"(?:^|[.!?:;,\n(]|\s-|\band\b)\s*"
    r"(?:(?:please|pls|and|also|hey|hi|ok|okay|so|just|then|now|but|oh|btw|by the way|"
    r"one more thing|minni(?:code)?|always|"
    r"for (?:the |all |any )?(?:future|next|later)(?: times?| sessions?| chats?| reference)?|"
    r"from now on|going forward|"
    r"(?:can|could|will|would) you|i(?: want| need|'d like| would like) you to|"
    r"you (?:should|must|need to|have to)|make sure (?:to|you))[\s,:]+)*"
)
_ASKS = re.compile(
    _LEAD + r"(?:"
    r"(?:remember|don'?t forget|do not forget)(?:\s*:|\s+(?:that|this|these|i|i'(?:m|d|ve|ll)|my|"
    r"we|we'(?:re|ve)|our)\b)"
    r"|memori[sz]e\b"
    r"|(?:save|add|put|keep|store|write)\s+(?:this|that|it|these)\s+(?:down\s+)?"
    r"(?:(?:to|in|into)\s+(?:your|minnicode'?s)\s+memory|(?:to\s+memory|as\s+a\s+memory))\b"
    r")",
    re.IGNORECASE,
)

# A reply that says it saved, or will remember, what the person said.
_CLAIMS = re.compile(
    r"\bI(?:'ll| will) remember\b"
    r"|\b(?:saved|stored|recorded|added|noted)\b[^.!?\n]{0,60}\b(?:to|in|into) (?:my|your|"
    r"minnicode'?s|the project'?s?) memor(?:y|ies)\b",
    re.IGNORECASE,
)
# The same in fewer words. Counted only when the message itself reads like a preference: in
# other work "the preference is saved" is about the program being written.
_CLAIMS_A_PREFERENCE = re.compile(
    r"\b(?:saved|remembered|stored|recorded)\b[^.!?\n]{0,60}\b(?:preferences?|memory|rule)\b"
    r"|\b(?:preferences?|rule)\b[^.!?\n]{0,30}\b(?:saved|remembered|stored|recorded)\b"
    r"|^\W*(?:saved|remembered)\b",
    re.IGNORECASE | re.MULTILINE,
)
_NOT_BEFORE = re.compile(
    r"(?:\b(?:not|never|nothing|cannot|without|unable)\b|n't\b)[^.!?\n]{0,30}$", re.IGNORECASE
)
_ASKS_ABOUT_SAVING = re.compile(
    r"\b(?:save|remember|memory|every project|all projects|this project)\b[^.!\n]{0,120}\?",
    re.IGNORECASE,
)

NUDGE = (
    "Nothing was saved in this turn: no save tool ran, or none of them worked. The user asked "
    "you to remember something, or your reply says you saved it. Save it now with save_memory "
    "(scope user for a fact about the user, scope project for this project), or with "
    "save_instruction when it is a rule for how you work. If it is saved already, or must not be "
    "saved, say that. Never say it is saved, or that you will remember it, unless a tool's "
    "result says so. Then give your final reply again, corrected where it was wrong about this."
)
SAID = "(nothing was saved yet -- asking the model to save it)"
NOT_SAVED = "Nothing new was saved."
SAVE_IT_YOURSELF = "Type /remember and the text to save it yourself."
NOT_YOUR_WORDS = (
    "New sessions do not see that note by themselves. To have them see your own words, ask for "
    "it, for example: remember that I prefer tabs"
)


def asks_to_save(text: str) -> bool:
    """Whether the person's own message asks MinniCode to remember something."""
    return bool(_ASKS.search(text or ""))


# A message a person typed out: a few lines, none of them with the marks a pasted text has. In
# anything else only the first line can ask, when it starts with the request.
SHORT_LINES = 3
SHORT_CHARS = 300
MAX_REQUEST_CHARS = 500
# A heading, a quote, a list, a numbered step, a code fence, a table, a tag.
_PASTED = re.compile(r"(?:#|>|[-*+\u2022]\s|\d+[.)]\s|```|~~~|\||<)")
# What may stand before the request on that line: thanks for the last answer, never a quote.
_THANKS = re.compile(
    r"(?:(?:thanks|thank you|great|good|nice|perfect|cool|ok|okay|yes|no|right|done|job|so much|"
    r"hey|hi|hello|and|also|please)\b[\s,.!]*)*",
    re.IGNORECASE,
)
_VERB = re.compile(
    r"\b(?:(remember|don'?t forget|do not forget|memori[sz]e)|save|add|put|keep|store|write)\b",
    re.IGNORECASE,
)
# "that", "this:" and the marks between the request and what to remember.
_JOINS = re.compile(
    r"[\s:,-]*(?:that\b(?!['\u2019])|(?:this|these)(?=\s*(?:[:,.!?-]|$|for\b)))?[\s:,-]*",
    re.IGNORECASE,
)
# "Use pnpm. Remember that for next time.": what to remember is what stands before it.
_POINTS_BACK = re.compile(
    r"\W*(?:(?:please|too|as well|always|from now on|going forward|forever|later|"
    r"(?:for|in|from)\s+(?:the\s+|my\s+|our\s+|any\s+)?(?:next|future|later|all|every|other|new|now)"
    r"(?:\s+(?:times?|sessions?|chats?|projects?|repos?|work|ones?|on))*)\W*)*",
    re.IGNORECASE,
)
_POLITE = re.compile(r"\b(?:can|could|will|would) you\b", re.IGNORECASE)
# What a polite question may hold to be a request: "can you remember that my name is Sam?", not
# "can you remember that bug?" or "can you remember my name?".
_STATES = re.compile(
    r"(?:i|i'm|we|we're|my|our|the|it|this|all|every|each|you|no)\s+(?:\S+\s+)+\S+", re.IGNORECASE
)
_TAG = re.compile(
    r",\s*(?:is (?:that|it|this) \w+|right|correct|ok(?:ay)?|yes|no)\s*\?", re.IGNORECASE
)
# Somebody else's words: "the doc says to be careful and remember that ...".
_SAYS = re.compile(
    r"\b(?:says?|said|saying|reads|states?|stated|tells?|told|writes|wrote|written|mentions?|"
    r"according to|quote|quoted)\b",
    re.IGNORECASE,
)
# "What does this mean?" and the line after it: that line is what the question is about.
_ABOUT_A_TEXT = re.compile(
    r"\W*(?:what|why|how|is|does|explain|translate|summari[sz]e|rewrite|review|check|proofread)\b"
    r".*\b(?:this|that|these|it|mean|following)\b",
    re.IGNORECASE,
)
_STOP = re.compile(r"[.!?]+(?:\n|(?=\s|$))|\n")  # where a sentence ends


def _typed_out(lines: list) -> bool:
    if len(lines) > SHORT_LINES or sum(len(ln) for ln in lines) > SHORT_CHARS:
        return False
    return not any(
        _PASTED.match(ln) or (n and lines[n - 1].endswith(":") and not _only_asks(lines[n - 1]))
        for n, ln in enumerate(lines)
    )


def _only_asks(line: str) -> bool:
    """ "Remember this:", with what to remember on the next line."""
    asked = _ASKS.search(line)
    return asked is not None and not _JOINS.sub("", line[_said_from(line, asked) :], count=1)


def _said_from(text: str, asked) -> int:
    """Where what follows the request starts: after "remember", or after "save this to memory"."""
    verb = _VERB.search(text, asked.start(), asked.end())
    return verb.end() if verb and verb.group(1) else asked.end()


def request_in(typed: str) -> str:
    """The person's own words that a note is saved on, or "": what they typed after "remember
    that", with what stands before it when the request only points back. In a short message
    they typed out it counts wherever a sentence, or a part after a comma or "and", starts with
    it, but not in brackets, in a quote or after "the doc says". In a longer or pasted one only
    the first line counts, and only when it starts with the request."""
    lines = [" ".join(ln.split()) for ln in str(typed or "").splitlines() if ln.strip()]
    if not lines:
        return ""
    if not _typed_out(lines):
        first = lines[0][: 2 * MAX_REQUEST_CHARS]
        first = first[_THANKS.match(first).end() :]
        asked = _ASKS.match(first)
        return _words(first, asked) if asked else ""
    text = "\n".join(lines)
    return next((words for asked in _ASKS.finditer(text) if (words := _words(text, asked))), "")


def _words(text: str, asked) -> str:
    """What to remember of the request `asked` found in `text`, or "" when it is not one."""
    from minni_code.memory import memorydir

    verb = _VERB.search(text, asked.start(), asked.end())
    at = verb.start() if verb else asked.start()
    stops = [m.end() for m in _STOP.finditer(text) if m.end() <= at]
    here = stops[-1] if stops else 0  # where the request's own sentence starts
    before = text[here : asked.start()].strip()
    if (
        asked.group(0)[0] in ":("
        or text.count('"', 0, at) % 2
        or text.count("`", 0, at) % 2
        or text.count("\u201c", 0, at) > text.count("\u201d", 0, at)
        or _SAYS.search(before)
    ):
        return ""
    line_start = text.rfind("\n", 0, at) + 1
    if line_start and here == line_start:
        above = text[:line_start].rstrip("\n").rsplit("\n", 1)[-1]
        if above.endswith("?") and _ABOUT_A_TEXT.match(above):
            return ""
    end = text.find("\n", at)
    end = len(text) if end < 0 else end
    rest = text[_said_from(text, asked) : end]
    rest = rest[_JOINS.match(rest).end() :]
    if not rest and text[:end].endswith(":"):  # "remember this:", and the line below it
        rest = text[end + 1 :].split("\n", 1)[0]
    stop = _STOP.search(rest)
    sentence = rest[: stop.end()] if stop else rest
    question = sentence.rstrip().endswith("?")
    if question and (not _POLITE.search(asked.group(0)) or _TAG.search(sentence)):
        return ""
    if _POINTS_BACK.fullmatch(sentence):
        start = here
        if not before[_THANKS.match(before).end() :].strip(" ,;-"):
            start = stops[-2] if len(stops) > 1 else 0
            before = text[start:here].strip()
            if before.endswith("?") or _SAYS.search(before):
                return ""
            before = before[_THANKS.match(before).end() :]
        if not before.strip(" ,;-.!"):
            return ""  # it points to an earlier message: the model's note, and the person is told
        said = text[start : end - len(rest) + len(sentence)].strip()
        rest = re.sub(r"([.!?,;]?)\n", lambda m: f"{m.group(1) or '.'} ", said)
    elif question and not _STATES.match(sentence):
        return ""
    if question:
        rest = rest.replace("?", ".", 1)
    if len(rest) > MAX_REQUEST_CHARS:
        rest = rest[:MAX_REQUEST_CHARS].rsplit(" ", 1)[0]
    if len(rest.split()) < 2 or memorydir.unsafe_text_reason(rest):
        return ""
    return rest


def points_back(text: str) -> bool:
    """Whether `text`, what follows a first sentence, is only the request that points to it."""
    text = text.strip()
    asked = _ASKS.match(text)
    if asked is None:
        return False
    rest = text[_said_from(text, asked) :]
    return bool(_POINTS_BACK.fullmatch(rest[_JOINS.match(rest).end() :]))


# A request about the person, not about the project: kept for every project, whatever tier the
# model picks. A weak model saved about half of these for the project alone.
_ABOUT_THEM = re.compile(
    r"(?:i\s+(?:\w+\s+)?(?:prefer|like|love|want|hate|dislike|use|need|don't like|do not like)\b"
    r"|my\s+(?:name|pronouns|preference)\b|call me\b)",
    re.IGNORECASE,
)


def about_the_person(words: str) -> bool:
    return bool(_ABOUT_THEM.match(words or ""))


def claims_a_save(reply: str, preference: bool = False) -> bool:
    """Whether a reply says it saved or will remember something. `preference`: the message it
    answers reads like a lasting preference."""
    text = reply or ""
    patterns = (_CLAIMS, _CLAIMS_A_PREFERENCE) if preference else (_CLAIMS,)
    return any(
        not _NOT_BEFORE.search(text[: m.start()])
        for pattern in patterns
        for m in pattern.finditer(text)
    )


def asks_about_saving(reply: str) -> bool:
    """Whether the reply waits on the person's answer about the save itself."""
    return bool(_ASKS_ABOUT_SAVING.search(reply or ""))


def note(stats: dict | None, outcome: str) -> None:
    """One save tool's outcome in this turn: SAVED, DECLINED (the person said no) or FAILED."""
    if stats is not None:
        stats.setdefault("saves_this_turn", []).append(outcome)


def outcomes(stats: dict | None) -> list:
    return (stats or {}).get("saves_this_turn") or []
