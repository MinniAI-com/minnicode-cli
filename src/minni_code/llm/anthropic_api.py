"""Claude on the person's own Anthropic API key: Anthropic's Messages API, called directly.

The rest of MinniCode speaks OpenAI's chat-completions shape, so this module turns a request into
Anthropic's shape and the reply back again; llm/providers.py calls it for a spec whose `wire` is
"anthropic". The host is a constant, like every provider's: no setting, project file or
environment variable (ANTHROPIC_BASE_URL included) sends the key anywhere else.

It is paid per token, so it is never a fallback: a session runs on it only when the person picked
it, and no other model stands in for it (llm/plan.anthropic_plan).

Claude's thinking blocks are kept for this process only, in memory, and sent back as they came
while the turn that made them is still in the history unchanged. The saved conversation never
holds one, and the API is asked to drop a block whose history changed instead of refusing it."""

from __future__ import annotations

import json
import re
import threading
from collections import OrderedDict
from typing import TYPE_CHECKING, Optional

from minni_code.llm.quality import LOOPED, CallWatch, ContentQualityError, looks_collapsed

if TYPE_CHECKING:  # httpx loads with the first request, not with this module
    import httpx

API_VERSION = "2026-10-21"
# Lets `block_binding` be sent: a thinking block whose history changed is dropped, not a 400.
THINKING_BETA = "thinking-binding-controls-2026-08-01"

DEFAULT_MODEL = "claude-sonnet-5-6"
# The person's short names for the models.
ALIASES = {
    "fable": "claude-fable-5-2",
    "opus": "claude-opus-5-6",
    "sonnet": "claude-sonnet-5-6",
    "haiku": "claude-haiku-5-5",
}
# What Anthropic lists: dollars per 1M tokens (in, out), context window, reply cap. The live list
# (every_model) says which models a key has; it carries no price, so the price is from here, and
# a model that is not here is shown as "paid, price not listed".
KNOWN = {
    "claude-sonnet-5-6": ((2.0, 10.0), 1_000_000, 128_000),
    "claude-opus-5-6": ((4.0, 20.0), 1_000_000, 128_000),
    "claude-haiku-5-5": ((0.1, 0.5), 1_000_000, 128_000),
    "claude-fable-5-2": ((8.0, 40.0), 1_000_000, 128_000),
    "claude-fable-5-1": ((10.0, 50.0), 1_000_000, 128_000),
    "claude-fable-5": ((10.0, 50.0), 1_000_000, 128_000),
    "claude-opus-5-5": ((4.0, 20.0), 1_000_000, 128_000),
    "claude-opus-5": ((5.0, 25.0), 1_000_000, 128_000),
    "claude-opus-4-8": ((5.0, 25.0), 1_000_000, 128_000),
    "claude-opus-4-7": ((5.0, 25.0), 1_000_000, 128_000),
    "claude-opus-4-6": ((5.0, 25.0), 1_000_000, 128_000),
    "claude-sonnet-5-5": ((2.0, 10.0), 1_000_000, 128_000),
    "claude-sonnet-5": ((2.0, 10.0), 1_000_000, 128_000),
    "claude-sonnet-4-6": ((3.0, 15.0), 1_000_000, 128_000),
    "claude-haiku-4-5": ((1.0, 5.0), 200_000, 64_000),
}
# Haiku 5.5 has a second price for a prompt over this many tokens.
LONG_PROMPT = 100_000
LONG_PRICES = {"claude-haiku-5-5": (0.5, 2.5)}
# A cached token's share of the input price: a 5-minute write, and a read (some models read for
# less, so a cost made with it is at most what it says).
CACHE_WRITE, CACHE_READ = 1.25, 0.1

UNLISTED_REPLY_CAP = 64_000
# Claude's thinking is taken from max_tokens, so the reply the caller asked for gets this on top:
# without it a short summary call could spend its whole reply on thinking and come back empty.
THINKING_ROOM = 16_384
EFFORTS = ("low", "medium", "high", "xhigh", "max")
DEFAULT_EFFORT = "medium"

NO_RESULT = "(no result was recorded for this call)"
CARRY_ON = "(carry on)"
DECLINED = (
    "{model} declined to answer this request{why}. Nothing was changed. Reword it, or pick "
    "another model with /model."
)

_VERSION = re.compile(r"claude-(?:fable|mythos|opus|sonnet|haiku)-(\d{1,2})(?:-(\d{1,2}))?(?!\d)")
_DATE = re.compile(r"-20\d{6}$")
_CHECK_EVERY = 64


def full_id(model: Optional[str]) -> str:
    """The id Anthropic takes: "sonnet" is claude-sonnet-5-6; any other id goes as it is."""
    name = str(model or "").strip() or DEFAULT_MODEL
    return ALIASES.get(name.lower(), name)


def _known(model: Optional[str]) -> Optional[tuple]:
    return KNOWN.get(_DATE.sub("", full_id(model)))


def price(model: Optional[str]) -> Optional[tuple]:
    """(in, out) in dollars per 1M tokens, or None when it is not known here."""
    known = _known(model)
    return known[0] if known else None


def window(model: Optional[str]) -> Optional[int]:
    known = _known(model)
    return known[1] if known else None


def cost(call: dict) -> Optional[float]:
    """One call's cost (client.call_record) in millionths of a dollar, at most, or None when the
    model's price is not known."""
    each = price(call.get("model"))
    if each is None:
        return None
    total = int(call.get("input_tokens") or 0)
    if total > LONG_PROMPT:
        each = LONG_PRICES.get(_DATE.sub("", full_id(call.get("model"))), each)
    read = int(call.get("cache_read_input_tokens") or 0)
    write = int(call.get("cache_write_input_tokens") or 0)
    plain = max(0, total - read - write)
    into = (plain + read * CACHE_READ + write * CACHE_WRITE) * each[0]
    return into + int(call.get("output_tokens") or 0) * each[1]


def _version(model: str) -> tuple:
    found = _VERSION.match(model)
    return (int(found[1]), int(found[2] or 0)) if found else (0, 0)


# -- the request ---------------------------------------------------------------------------


# The content blocks of this process's own replies that called a tool, by the first call's id.
_KEPT: "OrderedDict[str, list]" = OrderedDict()
_KEPT_MAX = 400
_kept_lock = threading.Lock()


def _keep(blocks: list) -> None:
    calls = [b for b in blocks if b.get("type") == "tool_use"]
    if not calls or not any(b.get("type") in _THOUGHTS for b in blocks):
        return
    with _kept_lock:
        _KEPT[calls[0]["id"]] = blocks
        while len(_KEPT) > _KEPT_MAX:
            _KEPT.popitem(last=False)


_THOUGHTS = ("thinking", "redacted_thinking")


def _arguments(raw) -> dict:
    """A call's arguments as the object Anthropic takes. What was not one is passed as text."""
    if isinstance(raw, dict):
        return raw
    try:
        value = json.loads(raw or "{}")
    except (TypeError, ValueError):
        return {"INVALID_JSON": str(raw)}
    return value if isinstance(value, dict) else {"INVALID_JSON": str(raw)}


def _as_it_came(text: str, uses: list) -> Optional[list]:
    """The kept blocks of this reply, thinking included, when the history still says the same."""
    if not uses:
        return None
    with _kept_lock:
        kept = _KEPT.get(uses[0]["id"])
    if kept is None:
        return None
    if [b for b in kept if b["type"] == "tool_use"] != uses:
        return None
    said = "".join(b["text"] for b in kept if b["type"] == "text")
    return kept if said.strip() == text.strip() else None


class _Ids:
    """Tool call ids Anthropic accepts: letters, digits, - and _, each used once. A session that
    ran on another model may hold ids such as "functions.read_file:0", repeated in every turn."""

    def __init__(self) -> None:
        self.used: set = set()
        self.now: dict = {}  # the last reply's own ids -> the ids sent

    def give(self, raw) -> str:
        clean = re.sub(r"[^A-Za-z0-9_-]", "_", str(raw or "call"))[:100]
        given, n = clean, 1
        while given in self.used:
            n += 1
            given = f"{clean}_{n}"
        self.used.add(given)
        self.now[raw] = given
        return given


def _parts(content) -> list:
    """A message's content as Anthropic blocks: text, and the images providers._with_images made
    OpenAI parts of."""
    if isinstance(content, str) or content is None:
        return [{"type": "text", "text": content}] if (content or "").strip() else []
    out = []
    for part in content:
        if part.get("type") == "text" and (part.get("text") or "").strip():
            out.append({"type": "text", "text": part["text"]})
        elif part.get("type") == "image_url":
            url = str((part.get("image_url") or {}).get("url") or "")
            head, _, data = url.partition(";base64,")
            if data:
                source = {"type": "base64", "media_type": head.removeprefix("data:"), "data": data}
                out.append({"type": "image", "source": source})
    return out


def translate(messages: list) -> tuple[str, list]:
    """(system prompt, messages) in Anthropic's shape. Every tool call is answered in the message
    right after it, in one message, whatever the history holds."""
    system, out = [], []
    ids = _Ids()
    waiting: list = []  # ids of the last reply's calls that no result has answered yet

    def add(role: str, blocks: list) -> None:
        if not blocks:
            return
        if out and out[-1]["role"] == role:
            out[-1]["content"] += blocks
        else:
            out.append({"role": role, "content": list(blocks)})

    def settle() -> None:
        add("user", [_result(i, NO_RESULT) for i in waiting])
        waiting.clear()

    for m in messages:
        role = m.get("role")
        if role == "system" and not out:
            if m.get("content"):
                system.append(m["content"])
        elif role == "assistant":
            settle()
            ids.now = {}
            text = m.get("content") or ""
            uses = []
            for tc in m.get("tool_calls") or []:
                fn = tc.get("function") or {}
                given = ids.give(tc.get("id"))
                uses.append(
                    {
                        "type": "tool_use",
                        "id": given,
                        "name": fn.get("name") or "unknown",
                        "input": _arguments(fn.get("arguments")),
                    }
                )
            add("assistant", _as_it_came(text, uses) or [*_parts(text), *uses])
            waiting.extend(u["id"] for u in uses)
        elif role == "tool":
            given = ids.now.get(m.get("tool_call_id"))
            if given in waiting:
                waiting.remove(given)
                add("user", [_result(given, m.get("content"))])
            else:  # its call is gone from the history: what it said stays, as text
                settle()
                add("user", _parts(m.get("content")))
        else:
            settle()
            add("user", _parts(m.get("content")))
    settle()
    if out and out[0]["role"] == "assistant":
        out.insert(0, {"role": "user", "content": [{"type": "text", "text": CARRY_ON}]})
    if not out or out[-1]["role"] == "assistant":  # a reply is never started for Claude
        add("user", [{"type": "text", "text": CARRY_ON}])
    return "\n\n".join(system), out


def _result(call_id: str, content) -> dict:
    blocks = _parts(content)
    if len(blocks) == 1 and blocks[0]["type"] == "text":
        return {"type": "tool_result", "tool_use_id": call_id, "content": blocks[0]["text"]}
    return {"type": "tool_result", "tool_use_id": call_id, "content": blocks or "(no output)"}


def _tools(tools: list, stream: bool) -> list:
    out = []
    for tool in tools:
        fn = tool.get("function") or {}
        entry = {
            "name": fn.get("name"),
            "description": fn.get("description") or "",
            "input_schema": fn.get("parameters") or {"type": "object", "properties": {}},
        }
        if stream:
            # The arguments arrive as they are written, not after a long silence. The loop checks
            # them itself, as it does every provider's.
            entry["eager_input_streaming"] = True
        out.append(entry)
    return out


def request(spec, key: str, model: str, messages: list, call: dict, stream: bool) -> tuple:
    """(url, headers, body). `messages` are OpenAI-shaped, their images already parts."""
    model = full_id(model)
    version = _version(model)
    system, turns = translate(messages)
    known = _known(model)
    cap = known[2] if known else UNLISTED_REPLY_CAP
    asked = int(call.get("max_tokens") or 2048)
    headers = {"x-api-key": key, "anthropic-version": API_VERSION}
    # No temperature: this API version refuses it for every model.
    body = {
        "model": model,
        "max_tokens": min(cap, asked),
        "messages": turns,
        # One field, and the cache follows the conversation as it grows. The system prompt and
        # the tools come first and stay the same between calls.
        "cache_control": {"type": "ephemeral"},
    }
    if system:
        body["system"] = system
    if version >= (4, 6):
        body["max_tokens"] = min(cap, asked + THINKING_ROOM)
        body["thinking"] = {
            "type": "adaptive",
            "block_binding": {"prefix_mismatch_behavior": "drop_block"},
        }
        headers["anthropic-beta"] = THINKING_BETA
        effort = call.get("effort") if call.get("effort") in EFFORTS else DEFAULT_EFFORT
        if effort == "xhigh" and version < (4, 7):
            effort = "high"
        body["output_config"] = {"effort": effort}
    if call.get("tools"):
        body["tools"] = _tools(call["tools"], stream)
        # "auto" or "none" only: the newest models refuse a forced call.
        choice = "none" if call.get("tool_choice") == "none" else "auto"
        body["tool_choice"] = {"type": choice}
    if stream:
        body["stream"] = True
    return f"{spec.base_url}/messages", headers, body


# -- the reply -----------------------------------------------------------------------------

_FINISH = {
    "end_turn": "stop",
    "stop_sequence": "stop",
    "tool_use": "tool_calls",
    "max_tokens": "length",
    "model_context_window_exceeded": "length",
}
# The status Anthropic documents for each error type, for an error sent inside a stream.
# not report words
_ERROR_STATUS = {
    "invalid_request_error": 400,
    "authentication_error": 401,
    "billing_error": 402,
    "permission_error": 403,
    "not_found_error": 404,
    "request_too_large": 413,
    "rate_limit_error": 429,
    "api_error": 500,
    "timeout_error": 504,
    "overloaded_error": 529,
}


def _usage(raw: dict) -> dict:
    """MinniCode counts every input token as input, with the cached ones listed apart; Anthropic
    leaves the cached ones out of input_tokens."""
    read = int(raw.get("cache_read_input_tokens") or 0)
    write = int(raw.get("cache_creation_input_tokens") or 0)
    out = {
        "input_tokens": int(raw.get("input_tokens") or 0) + read + write,
        "output_tokens": int(raw.get("output_tokens") or 0),
        "cache_read_input_tokens": read,
        "cache_write_input_tokens": write,
    }
    details = raw.get("output_tokens_details")
    thought = details.get("thinking_tokens") if isinstance(details, dict) else None
    if thought:
        out["reasoning_tokens"] = int(thought)
    return out


def _check(text: str) -> None:
    if text and looks_collapsed(text):
        raise ContentQualityError(LOOPED)


def _finished(model: str, blocks: list, stop: Optional[str], details, usage: dict) -> dict:
    """The reply in the shape providers.complete returns. `blocks` are the reply's own, each
    tool_use with its arguments as the text that came ("arguments")."""
    if stop == "refusal":
        from minni_code.llm.plan import Failed

        category = details.get("category") if isinstance(details, dict) else None
        why = f" ({str(category)[:40]})" if category else ""
        raise Failed(DECLINED.format(model=model, why=why), retryable=False, cause="declined")
    calls, kept = [], []
    for block in blocks:
        if block.get("type") == "tool_use":
            raw = block.pop("arguments", "") or "{}"
            fn = {"name": block.get("name"), "arguments": raw}
            calls.append({"id": block.get("id"), "type": "function", "function": fn})
            kept.append({**block, "input": _arguments(raw)})
        elif block.get("type") != "text" or (block.get("text") or "").strip():
            kept.append(block)
    text = "".join(b.get("text") or "" for b in blocks if b.get("type") == "text")
    _check(text)
    if stop == "tool_use":
        _keep([{k: v for k, v in b.items() if k in _SENT_BACK[b["type"]]} for b in kept])
    return {
        "message": {
            "role": "assistant",
            "content": text.strip() or None,
            "tool_calls": calls or None,
        },
        "finish_reason": _FINISH.get(stop or "", stop),
        "usage": _usage(usage),
    }


# The fields of a reply's block that go back in a later request.
class _Fields(dict):
    def __missing__(self, kind):
        return ("type",)


_SENT_BACK = _Fields(
    text=("type", "text"),
    tool_use=("type", "id", "name", "input"),
    thinking=("type", "thinking", "signature"),
    redacted_thinking=("type", "data"),
)


def read_reply(data: dict, model: str) -> dict:
    """A whole (not streamed) reply."""
    blocks = []
    for block in data["content"]:
        block = dict(block)
        if block.get("type") == "tool_use":
            block["arguments"] = json.dumps(block.get("input") or {})
        blocks.append(block)
    return _finished(
        full_id(model), blocks, data.get("stop_reason"), data.get("stop_details"), data["usage"]
    )


def read_stream(resp, spec, model: str, started: float, clock):
    """The events of one open stream, as providers.stream yields them: ("text", str) and
    ("progress", n) as they come, then one ("done", dict)."""
    from minni_code.llm.providers import CutOff, ProviderHTTPError

    blocks: dict = {}
    watches: dict = {}
    usage: dict = {}
    stop, details, ended = None, None, False
    tail, since = "", 0
    for line in resp.iter_lines():
        if spec.stream_deadline is not None and clock() - started > spec.stream_deadline:
            raise ProviderHTTPError(None, f"the stream ran past {spec.stream_deadline:.0f} seconds")
        if not line.startswith("data:"):
            continue
        try:
            event = json.loads(line[len("data:") :])
        except json.JSONDecodeError:
            continue
        kind = event.get("type")
        if kind == "message_start":
            usage.update((event.get("message") or {}).get("usage") or {})
        elif kind == "content_block_start":
            block = dict(event.get("content_block") or {})
            if block.get("type") == "tool_use":
                block["arguments"] = ""
            blocks[event.get("index")] = block
        elif kind == "content_block_delta":
            block = blocks.setdefault(event.get("index"), {"type": "text", "text": ""})
            delta = event.get("delta") or {}
            what = delta.get("type")
            if what == "text_delta":
                piece = delta.get("text") or ""
                block["text"] = (block.get("text") or "") + piece
                if piece:
                    yield ("text", piece)
                tail, since = (tail + piece)[-400:], since + len(piece)
                if since >= _CHECK_EVERY:
                    since = 0
                    _check(tail)
            elif what == "input_json_delta":
                piece = delta.get("partial_json") or ""
                block["arguments"] = block.get("arguments", "") + piece
                if piece:
                    yield ("progress", len(piece))
                watch = watches.setdefault(event.get("index"), CallWatch(_CHECK_EVERY))
                if watch.loops(block["arguments"], len(piece)):
                    raise ContentQualityError(LOOPED)
            elif what == "thinking_delta":
                block["thinking"] = (block.get("thinking") or "") + (delta.get("thinking") or "")
            elif what == "signature_delta":
                block["signature"] = (block.get("signature") or "") + (delta.get("signature") or "")
        elif kind == "message_delta":
            delta = event.get("delta") or {}
            stop = delta.get("stop_reason") or stop
            details = delta.get("stop_details") or details
            usage.update({k: v for k, v in (event.get("usage") or {}).items() if v is not None})
        elif kind == "message_stop":
            ended = True
            break
        elif kind == "error":
            err = event.get("error") if isinstance(event.get("error"), dict) else {}
            raise ProviderHTTPError(_ERROR_STATUS.get(err.get("type")), json.dumps({"error": err}))
    if not ended:
        raise CutOff()
    ordered = [blocks[i] for i in sorted(blocks)]
    yield ("done", _finished(full_id(model), ordered, stop, details, usage))


# -- the model list ------------------------------------------------------------------------


def _listing(http: "httpx.Client", spec, key: str, timeout) -> list:
    from minni_code.llm.providers import _client_timeout, _raise_for_status

    resp = http.get(
        f"{spec.base_url}/models",
        params={"limit": 1000},
        headers={"x-api-key": key, "anthropic-version": API_VERSION},
        timeout=_client_timeout(timeout),
    )
    _raise_for_status(resp)
    data = resp.json().get("data") or []
    return [m for m in data if isinstance(m, dict) and m.get("id")]


def built_in() -> list:
    """(id, note, price, window) for the models listed here, when the live list cannot be read."""
    return [(mid, "built-in", each, size) for mid, (each, size, _) in KNOWN.items()]


def every_model(http: "httpx.Client", spec, key: str, timeout) -> list:
    """(id, note, price, window) for every model this key has. Listing them costs nothing."""
    out = []
    for m in _listing(http, spec, key, timeout):
        mid = str(m["id"])
        size = m.get("max_input_tokens")
        size = size if isinstance(size, int) and size > 0 else window(mid)
        out.append((mid, "", price(mid) or (-1.0, -1.0), size))
    return out
