"""Tool calls a local model wrote as text.

A small model on a local server often answers with the call as JSON in its reply
({"name": "edit_file", "arguments": {...}}) and no tool call attached, so the turn ended
with the JSON shown as the answer and nothing done (qwen2.5-coder:7b on Ollama, for one).
`lift` turns such a reply into the calls it meant.

It is strict on purpose, so a reply that only shows JSON to the reader is left alone: the
calls must close the reply (a code fence or <tool_call> tags around them are fine), each
must be an object with only a name and its arguments, and the name must be a tool MinniCode
has. One exception: a single whole call on a line of its own followed only by a short
sentence, no other JSON (_one_call_then_a_line)."""

import inspect
import json
import re
import uuid
from typing import Container

# Where a call written as text is lifted. Claude too: Haiku has answered the request to save
# what it learned with two save_memory calls as JSON in its reply; they were shown as its
# answer and nothing was saved.
PROVIDERS = ("local", "claude")

_ARG_KEYS = ("arguments", "parameters")
_WRAP_RE = re.compile(r"</?(?:tool_call|tool_request|function_call)>|```[\w+-]*")
_DECODER = json.JSONDecoder()


def _flat_arguments(obj: dict, known):
    """The arguments of a call written flat, {"name": "write_file", "path": ..., "content": ...},
    or None unless every other key is a parameter of that tool. Haiku has closed a reply with
    two such calls, nothing ran, and the turn ended on "I'll write the test file now". Only
    where `known` holds the tools themselves, so their parameters can be read."""
    tool = known.get(obj["name"]) if hasattr(known, "get") else None
    if tool is None or not callable(tool):
        return None
    try:
        params = list(inspect.signature(tool).parameters)[1:]  # the first is the root
    except (TypeError, ValueError):
        return None
    args = {k: v for k, v in obj.items() if k != "name"}
    return args if args and set(args) <= set(params) else None


def _as_call(obj, known: Container[str]):
    if not isinstance(obj, dict) or not isinstance(obj.get("name"), str):
        return None
    if obj["name"] not in known:
        return None
    arg_keys = [k for k in _ARG_KEYS if k in obj]
    if not arg_keys:
        args = _flat_arguments(obj, known)
        return None if args is None else _call(obj["name"], args)
    if len(arg_keys) != 1 or set(obj) - {"name", *_ARG_KEYS}:
        return None
    args = obj[arg_keys[0]]
    if isinstance(args, str):  # the arguments as a JSON string, as the API itself sends them
        try:
            args = json.loads(args)
        except json.JSONDecodeError:
            return None
    if not isinstance(args, dict):
        return None
    return _call(obj["name"], args)


def _call(name: str, args: dict) -> dict:
    return {
        "id": f"call_{uuid.uuid4().hex[:12]}",
        "type": "function",
        "function": {"name": name, "arguments": json.dumps(args)},
    }


def _calls_to_the_end(text: str, start: int, known: Container[str]):
    """The calls from `start` to the end of text, or None unless calls are all that is there."""
    calls, at = [], start
    while at < len(text):
        try:
            obj, end = _DECODER.raw_decode(text, at)
        except json.JSONDecodeError:
            return None
        call = _as_call(obj, known)
        if call is None:
            return None
        calls.append(call)
        at = end
        closed = False  # one closing brace too many after a whole call is passed over
        while at < len(text) and (text[at] in " \t\r\n," or (text[at] == "}" and not closed)):
            closed = closed or text[at] == "}"
            at += 1
    return calls or None


def lift(content: str, known: Container[str]) -> tuple[str, list]:
    """(what is left of the reply, the tool calls it ended with). ("content", []) when the
    reply does not end with calls to tools in `known`."""
    if not content or '"name"' not in content:
        return content, []
    # The wrappers are taken out with spaces of the same length, so positions still match.
    plain = _WRAP_RE.sub(lambda m: " " * len(m.group()), content).rstrip()
    if plain.endswith("}"):
        at = plain.find("{")
        while at != -1:
            calls = _calls_to_the_end(plain, at, known)
            if calls:
                return _WRAP_RE.sub("", content[:at]).strip(), calls
            at = plain.find("{", at + 1)
    return _one_call_then_a_line(content, known)


# Words a model may add after its one call, about the call ("This will help us locate the
# function."): seen live on qwen2.5-coder 7b, where the strict rule above left a
# right call shown as text and the turn ended with nothing done.
_TRAILING_WORDS_MAX = 300
_TO_THE_READER = re.compile(r"\b(?:you|your|tell me|let me know)\b", re.IGNORECASE)


def _one_call_then_a_line(content: str, known: Container[str]) -> tuple[str, list]:
    """A single whole call on a line of its own, then only a few words and no other JSON."""
    plain = _WRAP_RE.sub(lambda m: " " * len(m.group()), content)
    found = [m for m in _OPENING_RE.finditer(plain) if m.group(1) in known]
    if len(found) != 1:
        return content, []
    start = plain.index("{", found[0].start())
    try:
        obj, end = _DECODER.raw_decode(plain, start)
    except json.JSONDecodeError:
        return content, []
    call = _as_call(obj, known)
    after = plain[end:].strip()
    if call is None or len(after) > _TRAILING_WORDS_MAX or "{" in after:
        return content, []
    if "?" in after or _TO_THE_READER.search(after):
        return content, []  # "Tell me if you want it run.": shown to the person, not run
    before = _WRAP_RE.sub("", content[:start]).strip()
    return "\n\n".join(part for part in (before, after) if part), [call]


_OPENING_RE = re.compile(
    r"^[ \t]*(?:```[\w+-]*\s*|<(?:tool_call|tool_request|function_call)>\s*)?"
    r'\{\s*"name"\s*:\s*"([\w.-]+)"',
    re.MULTILINE,
)


def shown(content: str, known: Container[str]) -> str:
    """What the person should see of a reply: the words, never the call written as text. A
    call still arriving (the JSON is not whole yet) is hidden from where it starts, so it does
    not flash by while the reply streams in."""
    left, calls = lift(content, known)
    if calls:
        return left
    last = None
    for match in _OPENING_RE.finditer(content or ""):
        if match.group(1) in known:
            last = match
    if last is None:
        return content
    try:
        _DECODER.raw_decode(content, content.index("{", last.start()))
    except json.JSONDecodeError:
        return content[: last.start()].rstrip()  # unfinished: a call on its way
    return content  # whole, yet not a call that closes the reply: text meant for the reader
