"""A standing instruction in the person's own typed words, kept on one question.

"From now on commit after every step" got two questions: the model's own, where it should apply,
and then the approval, which warned about outside text the session had read. The warning is right
for words a model wrote: a page could have put them there. It says nothing about a sentence the
person typed. So the sentence itself is what is kept (agent._execute_tool), and one question shows
it and asks where it applies.

Only a sentence of the person's latest message that reads like a rule for how MinniCode works
counts (nudges.looks_like_preference), not in a quote, not a question, not what "the doc says", and
in a long or pasted message only its first one. The model's text only says which sentence is meant.
A call that brings more than text (a pattern to refuse, a command to require), or that matches none
of them, goes the way of the model's words: safety.customize_asks.
"""

from __future__ import annotations

import re
from typing import Optional

from minni_code.memory import save_check

NOT_KEPT = (
    "Not saved: the person was shown it and said no. Follow it in this session only, and do not "
    "ask again."
)
ASK = "Keep this as a standing instruction?"
_MORE = ("never_run", "never_edit", "require", "require_tests")
_ENDS = re.compile(r"(?<=[.!?])\s+|\n")
# "Fix the test, and from now on commit after every step": the rule starts at its own words.
_STARTS = re.compile(r"\b(?:from now on|going forward|in (?:the )?future)\b", re.IGNORECASE)
# "In the tests, from now on use fixtures", "The README says: from now on ...": what stands before
# belongs to the rule, or tells whose it is.
_BELONGS = re.compile(
    r"(?:in|on|at|for|with|when(?:ever)?|while|if|before|after|during|inside|under|once|unless|"
    r"until|as|per)\b|.*:\s*$",
    re.IGNORECASE | re.DOTALL,
)
_ORDERS = re.compile(r"(?:please\s+)?(?:always|never|don'?t ever|do not ever)\s+\w", re.IGNORECASE)
_EVERYWHERE = re.compile(
    r"\b(?:every|all|any)\s+(?:of\s+)?(?:my\s+)?(?:other\s+)?(?:projects?|repos?)\b|\beverywhere\b",
    re.IGNORECASE,
)
_SMALL = frozenset(
    "the and for from now that this with always never every each not don all any you your use "
    "when are has have was will must should please into after before on".split()
)


def rules_in(typed: str) -> list[str]:
    """The person's own sentences that read like a lasting rule, as they typed them."""
    from minni_code.engine import nudges  # late: it loads the whole tool list
    from minni_code.memory import memorydir

    lines = [" ".join(ln.split()) for ln in str(typed or "").splitlines() if ln.strip()]
    if not lines:
        return []
    typed_out = save_check._typed_out(lines)
    text = "\n".join(lines)
    found, at = [], 0
    for sentence in _ENDS.split(text):
        here, at = text.find(sentence, at), text.find(sentence, at) + len(sentence)
        quoted = text.count('"', 0, here) % 2 or text.count("`", 0, here) % 2
        rule = sentence[save_check._THANKS.match(sentence).end() :]
        marker = _STARTS.search(rule)
        before = rule[: marker.start()] if marker else rule
        if marker and re.search(r"(?:\band|,|;|-)\s*$", before) and not _BELONGS.match(before):
            rule = rule[marker.start() :]
        plain = re.sub(r"`[^`]*`|\"[^\"]*\"", "x", rule)  # `never ask` in quotes is no order
        if (
            (nudges.looks_like_preference(plain) or _ORDERS.match(plain))
            and not quoted
            and not rule.endswith("?")
            and not save_check._SAYS.search(before)
            and 3 <= len(rule.split())
            and len(rule) <= save_check.SHORT_CHARS
            and not memorydir.unsafe_text_reason(rule)
        ):
            found.append(rule)
        if not typed_out:
            break
    return found


# "Never ask, just fix app.py" and "always use tabs, then rename the file" order work as well.
_AND_WORK = re.compile(
    r"(?:[,;:-]|\b(?:and|then|but|just|now|so)\b)\s*(?:(?:and|then|but|just|now|so|please)\s+)*"
    r"(?:fix|add|make|build|create|write|read|open|look|check|find|run|test|update|change|edit|"
    r"correct|modify|implement|remove|delete|rename|move|refactor|install|commit|continue|do|go|"
    r"finish|start|show|tell|explain|give)\b",
    re.IGNORECASE,
)


def only_rules(typed: str) -> bool:
    """The whole message is a rule or two for later, with no work in it to be done now."""
    left = " ".join(str(typed or "").split())
    rules = rules_in(typed)
    for rule in rules:
        if _AND_WORK.search(_STARTS.sub("", rule).lstrip(" ,:-")):
            return False
        left = left.replace(rule, " ", 1)
    left = re.sub(r"[\W_]+", " ", left).strip()
    return bool(rules) and save_check._THANKS.fullmatch(left) is not None


def _content(text: str) -> set:
    return {w[:5] for w in re.findall(r"[^\W\d_]{3,}", str(text).lower()) if w not in _SMALL}


def take(auto, args: dict) -> str:
    """The person's sentence that this save_instruction call is about, once, or ""."""
    rules = list(getattr(auto, "own_rules", None) or [])
    if not rules or any(args.get(name) for name in _MORE):
        return ""
    meant = _content(args.get("text"))
    best = max(rules, key=lambda rule: len(meant & _content(rule)))
    if not meant & _content(best):
        return ""
    rules.remove(best)
    auto.own_rules = rules
    return best


def everywhere(words: str) -> bool:
    return bool(_EVERYWHERE.search(words))


def refused(cfg, words: str) -> bool:
    """It would not be kept whatever the answer (it is there already): the tool says why."""
    from minni_code.custom import instructions

    return bool(instructions.check(cfg, words, "user", "always", (), ""))


def ask_where(console, cfg, words: str) -> Optional[str]:
    """'project' or 'user', or None for no: the one question."""
    from minni_code.custom import instructions
    from minni_code.engine import ask_user

    rows = [("user", "Yes, in every project"), ("no", "No, just this time")]
    if instructions.project_folder(cfg):
        rows.insert(0, ("project", "Yes, in this project"))
    default = "user" if everywhere(words) else rows[0][0]
    picked, _ = ask_user.ask(console, f'{ASK}\n"{words}"', rows, default)
    return picked if picked in ("project", "user") else None
