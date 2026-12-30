"""The providers MinniCode calls directly (NVIDIA, OpenRouter, Anthropic, and a model server on
the user's own machine), and the OpenAI chat-completions wire format they share, except
Anthropic, whose own format is llm/anthropic_api.py. The hosts are
constants: no config file, project setting or environment variable can send a user's key or
code anywhere else. A local server's host is always 127.0.0.1; only its port is the user's
setting."""

import hashlib
import json
import re
import threading
import time
import uuid
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Optional

from minni_code.core import toolresult
from minni_code.llm.quality import LOOPED, CallWatch, ContentQualityError, looks_collapsed

if TYPE_CHECKING:  # httpx loads with the first request, not with this module
    import httpx

# A catalog call's default wait: the client's own (httpx's USE_CLIENT_DEFAULT), named without
# importing httpx. None would mean no timeout at all.
_CLIENT_DEFAULT = object()


def _client_timeout(timeout):
    if timeout is _CLIENT_DEFAULT:
        import httpx

        return httpx.USE_CLIENT_DEFAULT
    return timeout


# A slow free model (Kimi, a busy GLM) can take a minute or more per reply; the
# client's own retry budget sits on top of this.
UPSTREAM_TIMEOUT_S = 120.0
CONNECT_TIMEOUT_S = 15.0
# A local model reads the whole prompt before its first token; on a laptop GPU or a CPU that
# can take minutes for a MinniCode-sized request.
LOCAL_TIMEOUT_S = 600.0
LOCAL_CONNECT_TIMEOUT_S = 3.0
# A hosted stream's whole life, first byte to last. The read timeout above is per byte, so a
# stream that trickles a token now and then, or sends only keep-alive comments, never trips it:
# a Laguna round has sat open for over 10 minutes, and NVIDIA has streamed one answer for 15.
# A local stream has no such cap (a slow GPU is not a fault).
STREAM_DEADLINE_S = 900.0
# A hosted stream that sends no data at all, keep-alives aside, for this long is given up, so
# the coding plan takes the next model instead of waiting minutes on nothing. A real stream
# sends its first token in seconds; the gateway, which sends the whole reply as one chunk, and
# a local model do not use it.
FIRST_DATA_S = 45.0


@dataclass(frozen=True)
class ProviderSpec:
    name: str
    label: str
    base_url: str
    keys_page: str
    rpm: int  # the free tier's pace per account, requests a minute
    extra_body: dict = field(default_factory=dict)
    extra_headers: dict = field(default_factory=dict)
    # Seconds to wait for the next byte, when not the shared UPSTREAM_TIMEOUT_S.
    read_timeout: Optional[float] = None
    # Seconds a whole stream may run; None for no cap.
    stream_deadline: Optional[float] = STREAM_DEADLINE_S
    # Seconds a stream may send no data before its first; None to wait the read timeout.
    first_data: Optional[float] = FIRST_DATA_S
    # A local server takes no key, so none is sent.
    send_key: bool = True
    # Put before the model id, for a route that serves several providers ("nvidia:<id>").
    model_prefix: str = ""
    # Every line of the stream proves the connection alive, keep-alive comments and status
    # events included: MinniCode Pro's route sends them while the model works, and its
    # silence, not a model's slowness, is what a stall means there.
    alive_on_any_line: bool = False
    # "gateway": a plugged-in key source's own route (extensions.KeySource.route), not the
    # provider itself. The event log names it.
    route: str = "direct"
    # "anthropic": Anthropic's Messages API (llm/anthropic_api.py) instead of chat completions.
    wire: str = "openai"


NVIDIA = ProviderSpec(
    name="nvidia",
    label="NVIDIA",
    base_url="https://integrate.api.nvidia.com/v1",
    keys_page="https://build.nvidia.com/settings/api-keys",
    rpm=40,
    # Reasoning models spend max_tokens on hidden thinking and can leak it into the
    # reply; these switches turn it off on the templates that read them.
    extra_body={"chat_template_kwargs": {"enable_thinking": False, "thinking": False}},
)
OPENROUTER = ProviderSpec(
    name="openrouter",
    label="OpenRouter",
    base_url="https://openrouter.ai/api/v1",
    keys_page="https://openrouter.ai/settings/keys",
    rpm=20,
    # OpenRouter ignores chat_template_kwargs on some models; its own `reasoning`
    # switch is what they honour.
    extra_body={
        "chat_template_kwargs": {"enable_thinking": False, "thinking": False},
        "reasoning": {"enabled": False},
    },
    # OpenRouter's optional attribution headers: the app's name and kind, never the user's.
    extra_headers={
        "HTTP-Referer": "https://minniai.com",
        "X-Title": "MinniCode",
        "X-OpenRouter-Categories": "cli-agent",
    },
)
PROVIDERS = {NVIDIA.name: NVIDIA, OPENROUTER.name: OPENROUTER}
# Claude on the person's own Anthropic API key. Not in PROVIDERS: those have a public catalog and
# a free tier, and stand in for each other; this one is paid and answers only when it was picked.
ANTHROPIC = ProviderSpec(
    name="anthropic",
    label="Anthropic",
    base_url="https://api.anthropic.com/v1",
    keys_page="https://platform.claude.com/settings/keys",
    rpm=1_000_000,  # its limits depend on the account; a 429 says how long to wait
    # Claude thinks before it answers and says so only with pings, so the wait is for the next
    # line of any kind (the read timeout), not for the first words.
    first_data=None,
    wire="anthropic",
)

# MinniCode Pro's wait for the next line, whatever it says (pro_spec).
PRO_TIMEOUT_S = 90.0


def pro_spec() -> ProviderSpec:
    """MinniCode Pro (llm/pro.py): LLMService's Pro route, on the person's minniai.com access token,
    in a release build too. It streams with a keep-alive every 15 s (API contract v1), so any line
    resets the wait."""
    from minni_code.llm import pro

    return ProviderSpec(
        name=pro.NAME,
        label=pro.LABEL,
        base_url=pro.base_url(),
        keys_page="https://minniai.com/account",
        rpm=40,
        read_timeout=PRO_TIMEOUT_S,
        first_data=None,
        alive_on_any_line=True,
    )


def _metered(spec: ProviderSpec) -> bool:
    """Minni's service logs this call by its id and charges it once per Idempotency-Key: the Pro
    route, and a key source's own route."""
    return spec.route == "gateway" or spec.name == "pro"


# A model server on the user's own machine. The address is the IPv4 loopback
# literal, never the name "localhost", which a hosts file could point elsewhere; so nothing
# sent to it leaves the machine. Only the port is a setting, and only the user's own.
LOCAL_HOST = "127.0.0.1"
# The ports the common servers listen on out of the box, checked in this order.
LOCAL_SERVERS = ((11434, "Ollama"), (1234, "LM Studio"), (8080, "llama.cpp"), (8000, "vLLM"))


def check_port(port) -> int:
    """`port` as a TCP port number, or ValueError."""
    if isinstance(port, bool) or not isinstance(port, int) or not 1 <= port <= 65535:
        raise ValueError(f"{port!r} is not a port number (1 to 65535)")
    return port


def local_spec(port) -> ProviderSpec:
    port = check_port(port)
    return ProviderSpec(
        name="local",
        label="your local model server",
        base_url=f"http://{LOCAL_HOST}:{port}/v1",
        keys_page=f"{LOCAL_HOST}:{port}",
        rpm=1_000_000,  # no limit but the machine's own
        read_timeout=LOCAL_TIMEOUT_S,
        stream_deadline=None,
        first_data=None,
        send_key=False,
    )


def local_context_length(http: "httpx.Client", spec: ProviderSpec, model: str) -> Optional[int]:
    """The context length a local server loaded `model` with, when it says (Ollama's
    /api/ps, on the same 127.0.0.1 port); None from any other server or on any failure."""
    import httpx

    root = spec.base_url[: -len("/v1")] if spec.base_url.endswith("/v1") else spec.base_url
    try:
        resp = http.get(f"{root}/api/ps", timeout=LOCAL_CONNECT_TIMEOUT_S)
        running = resp.json().get("models") if resp.status_code == 200 else None
    except (httpx.HTTPError, ValueError, AttributeError):
        return None
    names = {model, f"{model}:latest"}
    for entry in running if isinstance(running, list) else []:
        if isinstance(entry, dict) and (entry.get("name") in names or entry.get("model") in names):
            length = entry.get("context_length")
            return length if isinstance(length, int) and length > 0 else None
    return None


def estimate_tokens(messages, tools=None) -> int:
    """A request's size in tokens, roughly (characters / 4)."""
    return (len(json.dumps(messages or [])) + len(json.dumps(tools or []))) // 4


_THINK_RE = re.compile(r"<think>.*?</think>\s*", re.DOTALL)
_CHECK_EVERY = 64
# The stream's clock, a seam for tests.
_clock = time.monotonic


class ProviderHTTPError(Exception):
    """A provider answered with an error status (or an in-stream error object). From
    LLMService's gateway, its typed error too: `code` (timeout,
    upstream_overloaded, rate_limited, cap_reached, upstream_error), `retry_after_s`,
    `request_id`, `cause`."""

    def __init__(self, status: Optional[int], text: str, headers=None):
        super().__init__(f"HTTP {status}: {text[:500]}")
        self.status_code = status
        self.text = text
        self.headers = headers or {}
        typed = typed_error(text)
        self.code = typed.get("code")
        self.cause = typed.get("cause")
        self.retry_after_s = typed.get("retry_after_s")
        self.request_id = typed.get("request_id") or _header(self.headers, "x-request-id")


class CutOff(ProviderHTTPError):
    """The stream ended with no finish_reason and no [DONE]: something between the model and here
    closed it, and what came is a part of the answer. `reply` is that part, as a done event has
    it."""

    def __init__(self, reply: Optional[dict] = None):
        super().__init__(None, "the answer broke off before its end")
        self.reply = reply


def typed_error(text: str) -> dict:
    """The gateway's {"error": {"code": "<word>", ...}} body (or the error object alone), or {}.
    Only a word code counts: a provider's numeric code stays its status."""
    try:
        data = json.loads(text)
    except (TypeError, ValueError):
        return {}
    err = data.get("error", data) if isinstance(data, dict) else None
    if not isinstance(err, dict) or not isinstance(err.get("code"), str):
        return {}
    out = {"code": err["code"].strip().lower()[:40]}
    for name in ("cause", "request_id"):
        if isinstance(err.get(name), str):
            out[name] = err[name][:200]
    wait = err.get("retry_after_s")
    if isinstance(wait, (int, float)) and not isinstance(wait, bool) and wait >= 0:
        out["retry_after_s"] = float(wait)
    return out


def _header(headers, name: str) -> Optional[str]:
    try:
        value = headers.get(name)
    except AttributeError:
        return None
    return str(value)[:200] if value else None


def strip_thinking(content: Optional[str]) -> Optional[str]:
    if not content:
        return content
    cleaned = _THINK_RE.sub("", content)
    if "<think>" in cleaned and "</think>" not in cleaned:
        cleaned = cleaned.split("<think>", 1)[0]  # cut off mid-thought: nothing usable
    return cleaned.strip() or None


def _usage(raw) -> Optional[dict]:
    if not isinstance(raw, dict):
        return None
    out = {
        "input_tokens": raw.get("prompt_tokens") or 0,
        "output_tokens": raw.get("completion_tokens") or 0,
    }
    cached = (raw.get("prompt_tokens_details") or {}).get("cached_tokens")
    if cached is not None:
        out["cache_read_input_tokens"] = cached
    reasoning = (raw.get("completion_tokens_details") or {}).get("reasoning_tokens")
    if reasoning:
        out["reasoning_tokens"] = reasoning
    return out


# (provider, model id) the catalog says take image input (OpenRouter's
# architecture.input_modalities), filled when every_model reads it.
_IMAGE_MODELS: set = set()


def takes_images(provider: str, model: str) -> bool:
    return (provider, model) in _IMAGE_MODELS


def _with_images(spec: ProviderSpec, model: str, messages: list) -> list:
    """Attached images as image parts for a model that sees them; for any other model the
    markers stay text (attachments.py)."""
    from minni_code.engine import attachments

    if not any(
        m.get("role") == "user" and attachments.has_images(m.get("content") or "")
        for m in messages
        if isinstance(m.get("content"), str)
    ):
        return messages
    if not attachments.model_sees_images(spec.name, model):
        return messages
    return attachments.openai_messages(messages)


def _valid_text(value):
    """`value` with every string made encodable as UTF-8: a surrogate pair joined into its
    character and a lone surrogate (a pasted emoji split by a console, a file read with
    surrogateescape) made U+FFFD. httpx sends JSON as UTF-8, and one such character in the
    history would fail every request of the session."""
    if isinstance(value, str):
        try:
            value.encode("utf-8")
            return value
        except UnicodeEncodeError:
            return value.encode("utf-16", "surrogatepass").decode("utf-16", "replace")
    if isinstance(value, list):
        return [_valid_text(v) for v in value]
    if isinstance(value, dict):
        return {k: _valid_text(v) for k, v in value.items()}
    return value


def _think(spec: ProviderSpec, body: dict) -> None:
    """Turn the model's thinking on for this call (the `thinking` setting): the same switches
    the spec sends off, sent on. Through LLMService's gateway a `thinking` field asks for it;
    the gateway reads only what it knows, so it does nothing until the gateway reads it."""
    if "chat_template_kwargs" in body:
        body["chat_template_kwargs"] = {"enable_thinking": True, "thinking": True}
    if "reasoning" in body:
        body["reasoning"] = {"enabled": True}
    if spec.model_prefix:
        body["thinking"] = True


IDEMPOTENCY_HEADER = "Idempotency-Key"


def idempotency_key(turn_id: str, body: dict) -> str:
    """LLMService's pay-once key: the same key replays a reply already paid
    for. It refuses a key sent again with another body, so the key is the call's id and the
    exact body: every retry of one request sends the same key, and a new call, a fallback model
    or a changed request (a shorter reply cap) sends a new one."""
    digest = hashlib.sha256(
        json.dumps(body, sort_keys=True, default=str, separators=(",", ":")).encode()
    ).hexdigest()
    return f"{turn_id}-{digest[:24]}"


def caches_on_request(spec: ProviderSpec, model: str) -> bool:
    """A route that caches the prompt only when the request asks: a Claude model on
    OpenRouter. The other models there, and NVIDIA's, cache on their own or not at all."""
    name = str(model or "").lower()
    return spec.name == "openrouter" and (name.startswith("anthropic/") or "claude" in name)


def _request(spec: ProviderSpec, key: str, model: str, call: dict, stream: bool):
    if spec.wire == "anthropic":
        from minni_code.llm import anthropic_api

        messages = _valid_text(_with_images(spec, model, toolresult.sent(call["messages"])))
        return anthropic_api.request(spec, key, model, messages, call, stream)
    body = {
        "model": f"{spec.model_prefix}{model}",
        "messages": _valid_text(_with_images(spec, model, toolresult.sent(call["messages"]))),
        "max_tokens": call.get("max_tokens", 2048),
        "temperature": call.get("temperature", 0.3),
        **spec.extra_body,
    }
    if caches_on_request(spec, model):
        # OpenRouter's automatic caching for Claude models: one top-level field, and the
        # breakpoint follows the last block as the conversation grows (its prompt-caching
        # guide). Without it every call of a Claude model there is uncached. The system
        # prompt and tool list come first and stay byte for byte the same between calls.
        body["cache_control"] = {"type": "ephemeral"}
    if call.get("thinking"):
        _think(spec, body)
    if call.get("tools"):
        body["tools"] = call["tools"]
        body["tool_choice"] = call.get("tool_choice", "auto")
    if stream:
        body["stream"] = True
        body["stream_options"] = {"include_usage": True}
    headers = dict(spec.extra_headers)
    if call.get("request_id") and _metered(spec):
        # LLMService logs this id with the call, so a failure here matches a line there.
        headers["X-Request-Id"] = str(call["request_id"])
    if call.get("turn_id") and _metered(spec):
        headers[IDEMPOTENCY_HEADER] = idempotency_key(call["turn_id"], body)
    if spec.send_key:
        headers["Authorization"] = f"Bearer {key}"
    return f"{spec.base_url}/chat/completions", headers, body


def _timeout(spec: ProviderSpec):
    """The spec's own wait, or the client's default (httpx's USE_CLIENT_DEFAULT)."""
    import httpx

    if spec.read_timeout is None:
        return httpx.USE_CLIENT_DEFAULT
    connect = LOCAL_CONNECT_TIMEOUT_S if spec.name == "local" else CONNECT_TIMEOUT_S
    return httpx.Timeout(spec.read_timeout, connect=connect)


def _raise_for_status(resp) -> None:
    if resp.status_code != 200:
        resp.read()
        raise ProviderHTTPError(resp.status_code, resp.text, resp.headers)


def _retry_after_header(e: ProviderHTTPError) -> ProviderHTTPError:
    """Anthropic says how long to wait in a header, not in the body as LLMService does."""
    try:
        e.retry_after_s = max(0.0, float(_header(e.headers, "retry-after")))
    except (TypeError, ValueError):
        pass
    return e


def _check_collapse(content: Optional[str]) -> None:
    """What the model says, never its calls: a file may repeat itself (quality.LOOP_IN_A_CALL),
    and a whole reply is paid for already."""
    if content and looks_collapsed(content):
        raise ContentQualityError(LOOPED)


_WRITTEN_CALL = re.compile(r"\s*(?:\{|\[\s*\{|```(?:json)?\s*[\[{]|<tool_call>)")
_FENCED = re.compile(r"^\s*(?:```(?:json)?|<tool_call>)\s*(.*?)\s*(?:```|</tool_call>)\s*$", re.S)


def text_tool_calls(content: Optional[str], tools) -> tuple[Optional[str], Optional[list]]:
    """A local model's tool call written as the reply's text, as structured tool calls.

    Some models on Ollama (qwen2.5-coder) answer a tool call with the JSON
    `{"name": ..., "arguments": {...}}` as plain content, which the server does not parse.
    Only a reply that is nothing but such calls (one object or a list, bare, in a ```json
    fence or in <tool_call> tags), each naming a tool this request offered, is converted;
    anything else stays text. The calls still go through the approval like any other."""
    text = (content or "").strip()
    if not text or not tools:
        return content, None
    fenced = _FENCED.match(text)
    if fenced:
        text = fenced.group(1)
    try:
        data = json.loads(text)
    except ValueError:
        return content, None
    items = data if isinstance(data, list) else [data]
    offered = {(t.get("function") or {}).get("name") for t in tools if isinstance(t, dict)}
    calls = []
    for item in items:
        if not isinstance(item, dict) or item.get("name") not in offered:
            return content, None
        args = item.get("arguments", item.get("parameters", {}))
        if not isinstance(args, dict):
            return content, None
        calls.append(
            {
                "id": f"text-call-{uuid.uuid4().hex[:12]}",
                "type": "function",
                "function": {"name": item["name"], "arguments": json.dumps(args)},
            }
        )
    return (None, calls) if calls else (content, None)


def complete(http: "httpx.Client", spec: ProviderSpec, key: str, model: str, **call) -> dict:
    """One non-streamed turn, in the shape MinniCode's loop expects."""
    url, headers, body = _request(spec, key, model, call, stream=False)
    resp = http.post(url, headers=headers, json=body, timeout=_timeout(spec))
    if spec.wire == "anthropic":
        return _anthropic_reply(resp, model)
    _raise_for_status(resp)
    try:
        data = resp.json()
        choice = data["choices"][0]
        msg = choice.get("message") or {}
    except (ValueError, KeyError, IndexError, TypeError) as e:
        raise ProviderHTTPError(None, f"unexpected response shape: {e}") from e
    tool_calls = None
    if msg.get("tool_calls"):
        tool_calls = [
            {
                "id": tc.get("id"),
                "type": "function",
                "function": {
                    "name": (tc.get("function") or {}).get("name"),
                    "arguments": (tc.get("function") or {}).get("arguments") or "",
                },
            }
            for tc in msg["tool_calls"]
        ]
    content = strip_thinking(msg.get("content"))
    if spec.name == "local" and not tool_calls:
        content, tool_calls = text_tool_calls(content, call.get("tools"))
    _check_collapse(content)
    return {
        "message": {"role": "assistant", "content": content, "tool_calls": tool_calls},
        "finish_reason": choice.get("finish_reason"),
        "usage": _usage(data.get("usage")),
    }


def _anthropic_reply(resp, model: str) -> dict:
    from minni_code.llm import anthropic_api

    try:
        _raise_for_status(resp)
    except ProviderHTTPError as e:
        raise _retry_after_header(e) from None
    try:
        return anthropic_api.read_reply(resp.json(), model)
    except (ValueError, KeyError, TypeError, AttributeError) as e:
        raise ProviderHTTPError(None, f"unexpected response shape: {e}") from e


def stream(http: "httpx.Client", spec: ProviderSpec, key: str, model: str, **call):
    """Yields ("text", str) per visible fragment, then one ("done", dict) in the
    complete() shape. Tool-call fragments are assembled by their index and only
    appear, whole, in the final event."""
    url, headers, body = _request(spec, key, model, call, stream=True)
    stall_after = spec.read_timeout or UPSTREAM_TIMEOUT_S
    started = _clock()
    first_wait = spec.first_data
    with http.stream("POST", url, headers=headers, json=body, timeout=_timeout(spec)) as resp:
        if spec.wire == "anthropic":
            from minni_code.llm import anthropic_api

            try:
                _raise_for_status(resp)
            except ProviderHTTPError as e:
                raise _retry_after_header(e) from None
            yield from anthropic_api.read_stream(resp, spec, model, started, _clock)
            return
        _raise_for_status(resp)
        silent = _FirstDataWatch(resp, first_wait)
        try:
            yield from _read_stream(
                resp, spec, model, call, started, stall_after, silent, first_wait
            )
        except Exception as e:
            if silent.tripped.is_set():
                raise _no_first_data(spec, model, first_wait) from e
            raise
        finally:
            silent.cancel()


class _FirstDataWatch:
    """Closes a stream that has sent no data `seconds` after it opened: a silent socket never
    returns a line, so the loop's own clock would never run."""

    def __init__(self, resp, seconds: Optional[float]):
        self.tripped = threading.Event()
        self._timer = None
        if seconds:
            self._timer = threading.Timer(seconds, self._trip, args=(resp,))
            self._timer.daemon = True
            self._timer.start()

    def _trip(self, resp) -> None:
        self.tripped.set()
        try:
            resp.close()
        except Exception:  # noqa: BLE001 - the reader sees the closed stream either way
            pass

    def cancel(self) -> None:
        if self._timer is not None:
            self._timer.cancel()


def _no_first_data(spec: ProviderSpec, model: str, seconds: float) -> "ProviderHTTPError":
    from minni_code.core import eventlog

    eventlog.record(
        "slow_model",
        f"no reply in {seconds:.0f} seconds; trying the next model",
        provider=spec.name,
        model=model,
        seconds=float(seconds),
        recovered=True,
    )
    return ProviderHTTPError(None, f"no reply in {seconds:.0f} seconds")


def _read_stream(resp, spec, model, call, started, stall_after, silent, first_wait):
    """stream()'s loop over one open response."""
    text_parts: list[str] = []
    text_tail = ""
    since_check = 0
    calls: dict[int, dict] = {}
    watches: dict[int, CallWatch] = {}
    finish_reason = None
    ended = False
    usage = None
    got_data = False
    last_data = started
    for line in resp.iter_lines():
        now = _clock()
        if spec.stream_deadline is not None and now - started > spec.stream_deadline:
            raise ProviderHTTPError(None, f"the stream ran past {spec.stream_deadline:.0f} seconds")
        if not line or line.startswith(":") or not line.startswith("data:"):
            # Blank separators and keep-alive comments: they keep the socket open but
            # are not progress, so they do not reset the stall clock, except from the gateway,
            # whose keep-alives and status events say its model is still working.
            if spec.alive_on_any_line and line:
                last_data = now
                continue
            if not got_data and first_wait and now - started > first_wait:
                raise _no_first_data(spec, model, first_wait)
            if now - last_data > stall_after:
                raise ProviderHTTPError(
                    None, f"no data for {stall_after:.0f} seconds, only keep-alives"
                )
            continue
        last_data = now
        if not got_data:
            got_data = True
            silent.cancel()
            if now - started > FIRST_DATA_S and spec.first_data is None and spec.name != "local":
                # The gateway waits for the whole reply; a slow one is logged, not cut.
                from minni_code.core import eventlog

                eventlog.record(
                    "slow_model",
                    f"first reply after {now - started:.0f} seconds",
                    provider=spec.name,
                    model=model,
                    seconds=round(float(now - started), 1),
                    recovered=True,
                )
        raw = line[len("data:") :].strip()
        if raw == "[DONE]":
            ended = True
            break
        try:
            chunk = json.loads(raw)
        except json.JSONDecodeError:
            continue
        if not isinstance(chunk, dict):
            continue
        if "error" in chunk:
            err = chunk["error"] if isinstance(chunk["error"], dict) else {}
            code = err.get("code")
            raise ProviderHTTPError(code if isinstance(code, int) else None, json.dumps(err))
        if chunk.get("usage"):
            usage = _usage(chunk["usage"])
        choices = chunk.get("choices") or []
        if not choices:
            continue
        choice = choices[0]
        delta = choice.get("delta") or {}
        piece = delta.get("content")
        if piece:
            text_parts.append(piece)
            yield ("text", piece)
            text_tail = (text_tail + piece)[-400:]
            since_check += len(piece)
            if spec.name == "local" and _WRITTEN_CALL.match("".join(text_parts[:20])):
                # A small local model writes its call as text (text_tool_calls).
                watch = watches.setdefault(-1, CallWatch(_CHECK_EVERY))
                if watch.loops(text_tail, len(piece)):
                    raise ContentQualityError(LOOPED)
            elif since_check >= _CHECK_EVERY:
                since_check = 0
                if looks_collapsed(text_tail):
                    raise ContentQualityError(LOOPED)
        for tc in delta.get("tool_calls") or []:
            slot = tc.get("index")
            if not isinstance(slot, int):
                # A provider that leaves out index: a new id starts a new call (otherwise two
                # calls become one list_dir with both argument objects).
                slot = max(calls, default=0)
                if tc.get("id") and calls.get(slot, {}).get("id") not in (None, tc["id"]):
                    slot += 1
            entry = calls.setdefault(slot, {"id": None, "name": None, "arguments": ""})
            fn = tc.get("function") or {}
            if tc.get("id"):
                entry["id"] = tc["id"]
            if fn.get("name"):
                entry["name"] = fn["name"]
            if fn.get("arguments"):
                entry["arguments"] += fn["arguments"]
                # Said as it arrives, so a long write_file counts on the spinner instead of
                # "still waiting for the model" (a 64 s call would show no tokens while
                # LLMService streamed 400 pieces).
                yield ("progress", len(fn["arguments"]))
                watch = watches.setdefault(slot, CallWatch(_CHECK_EVERY))
                if watch.loops(entry["arguments"], len(fn["arguments"])):
                    raise ContentQualityError(LOOPED)
        if choice.get("finish_reason"):
            finish_reason = choice["finish_reason"]
    tool_calls = None
    if calls:
        tool_calls = [
            {
                "id": e["id"],
                "type": "function",
                "function": {"name": e["name"], "arguments": e["arguments"]},
            }
            for _, e in sorted(calls.items())
        ]
    content = strip_thinking("".join(text_parts) or None)
    if spec.name == "local" and not tool_calls:
        content, tool_calls = text_tool_calls(content, call.get("tools"))
    reply = {
        "message": {"role": "assistant", "content": content, "tool_calls": tool_calls},
        "finish_reason": finish_reason,
        "usage": usage,
    }
    if finish_reason is None and not ended:  # some leave the reason out, and send [DONE]
        raise CutOff(reply)
    yield ("done", reply)


def catalog_limits(http: "httpx.Client", spec: ProviderSpec) -> dict:
    """{model id: (context window, reply cap)} for every catalog entry that states a window.
    OpenRouter's catalog does; NVIDIA's lists names only. No key is sent."""
    resp = http.get(f"{spec.base_url}/models")
    _raise_for_status(resp)
    out = {}
    for m in resp.json().get("data") or []:
        if not isinstance(m, dict) or not m.get("id"):
            continue
        window = m.get("context_length")
        top = m.get("top_provider") if isinstance(m.get("top_provider"), dict) else {}
        cap = top.get("max_completion_tokens")
        if isinstance(window, int) and window > 0:
            out[m["id"]] = (window, cap if isinstance(cap, int) and cap > 0 else 0)
    return out


# NVIDIA's catalog mixes in models that cannot hold a coding conversation (19 of 84 at one
# count): retrieval, safety, speech and vision tools, a code-completion model with no chat
# (StarCoder2), CLIP, a translator, a video detector, a physical-world video reasoner (Cosmos)
# and a quantum calibration model. A word here hides a model from /models, /settings and the
# 404 fallback only: `/model <id>` still takes any id the user names.
_NOT_CHAT = (
    "embed",
    "rerank",
    "safety",
    "guard",
    "parse",
    "reward",
    "asr",
    "tts",
    "ocr",
    "starcoder",
    "clip",
    "translate",
    "detector",
    "cosmos",
    "calibration",
)


def list_models(
    http: "httpx.Client",
    spec: ProviderSpec,
    timeout=_CLIENT_DEFAULT,
    free_only: bool = True,
) -> list[str]:
    """The provider's public model catalog (no key needed, no request spent); for a local
    server, the models it has."""
    resp = http.get(f"{spec.base_url}/models", timeout=_client_timeout(timeout))
    _raise_for_status(resp)
    data = resp.json().get("data") or []
    models = [m for m in data if isinstance(m, dict) and m.get("id")]
    if spec.name == OPENROUTER.name:
        # OpenRouter's catalog is mostly paid models: one picked by mistake fails on an
        # unfunded key and costs money on a funded one. Offer the free variants that can
        # call tools, the only ones a MinniCode session can run on.
        models = [
            m
            for m in models
            if (str(m["id"]).endswith(":free") or not free_only) and _calls_tools(m)
        ]
    if spec.name == NVIDIA.name:
        models = [m for m in models if not any(w in str(m["id"]).lower() for w in _NOT_CHAT)]
    return sorted(m["id"] for m in models)


def _per_million(value) -> Optional[float]:
    """A catalog price (US dollars per token, as a string) per million tokens; None when the
    catalog gives none or a negative one (OpenRouter's routers price per request)."""
    try:
        price = float(value)
    except (TypeError, ValueError):
        return None
    return None if price < 0 else price * 1_000_000


def every_model(http: "httpx.Client", spec: ProviderSpec, timeout=_CLIENT_DEFAULT) -> list[tuple]:
    """(id, note, price, window) for every model the provider lists, paid ones included (a
    paid pick asks for a confirmation elsewhere). Every NVIDIA model is listed, its non-chat
    ones (embeddings, guards) marked "not chat"; only OpenRouter's ':batch' copies are left
    out. The note says why a pick may not work: "no tool calls" (cannot call MinniCode's
    tools), "not chat" (NVIDIA). `price` is (in, out) in dollars per 1M tokens from
    OpenRouter's `pricing`, None for a free model (a :free variant, a zero price, every NVIDIA
    model) and (-1, -1) when the catalog does not say.
    `window` is the catalog's context length, or None. No key is sent."""
    resp = http.get(f"{spec.base_url}/models", timeout=_client_timeout(timeout))
    _raise_for_status(resp)
    data = resp.json().get("data") or []
    out = []
    for m in data:
        if not isinstance(m, dict) or not m.get("id"):
            continue
        mid = str(m["id"])
        lowered = mid.lower()
        if lowered.endswith(":batch"):
            continue  # batch-job ids, not chat
        notes = []
        if not _calls_tools(m):
            notes.append("no tool calls")
        if spec.name == NVIDIA.name and any(w in lowered for w in _NOT_CHAT):
            notes.append("not chat")
        price = None
        if spec.name == OPENROUTER.name and not mid.endswith(":free"):
            pricing = m.get("pricing") if isinstance(m.get("pricing"), dict) else {}
            p_in = _per_million(pricing.get("prompt"))
            p_out = _per_million(pricing.get("completion"))
            if p_in is None or p_out is None:
                price = (-1.0, -1.0)
            elif p_in or p_out:
                price = (p_in, p_out)
        window = m.get("context_length")
        window = window if isinstance(window, int) and window > 0 else None
        arch = m.get("architecture") if isinstance(m.get("architecture"), dict) else {}
        if "image" in (arch.get("input_modalities") or []):
            _IMAGE_MODELS.add((spec.name, mid))
        out.append((mid, ", ".join(notes), price, window))
    return sorted(out, key=lambda r: r[0])


def _calls_tools(model: dict) -> bool:
    params = model.get("supported_parameters")
    return "tools" in params if isinstance(params, list) else True
