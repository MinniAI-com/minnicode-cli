"""A tool call's arguments made whole again, and the shape a tool expects.

Kimi K3.1 Pro on OpenRouter has sent every `search_files` and `repo_map` call with an
argument's name and a value joined into one key, for example
`{"max_chars": 20000, "pathC:\\Projects\\app": ""}`. Sixteen of sixteen searches failed with
Python's "unexpected keyword argument" text, and the model sent the same call again and again.
MinniCode's stream join and LLMService's gateway pass the arguments through unchanged, so the
model wrote them this way.

`unglued` repairs a key that starts with one of the tool's parameter names and has an empty
value, only when the repaired call is one the tool accepts. When the joined value is a copy of
another argument's value (the real value was lost), nothing is guessed: `glued_error` names the
shape the tool expects instead.
"""

from __future__ import annotations

import inspect
import re
from typing import Callable, Optional

from minni_code.core import tool_records


def _properties(schemas: list, name: str) -> dict:
    schema = next((t["function"] for t in schemas if t["function"]["name"] == name), None)
    return ((schema or {}).get("parameters") or {}).get("properties") or {}


def _value(kind: Optional[str], text: str):
    """The joined text as the parameter's type, or None when it is not one."""
    if kind in (None, "string"):
        return text
    if kind == "integer":
        try:
            return int(text)
        except ValueError:
            return None
    if kind == "boolean" and text.lower() in ("true", "false"):
        return text.lower() == "true"
    return None


_TAILS = ("_arg", "_param", "_value")


def _joined(key: str, properties: dict) -> Optional[str]:
    """The longest parameter name `key` starts with and runs past, or None."""
    names = [p for p in properties if key.startswith(p) and len(key) > len(p)]
    return max(names, key=len) if names else None


def unglued(schemas: list, name: str, args: dict, executor: Optional[Callable]) -> dict:
    """`args` with each joined key split back into its name and value, when every repair is
    sure and the result binds to the tool; otherwise `args` unchanged."""
    properties = _properties(schemas, name)
    if not properties or not isinstance(args, dict):
        return args
    fixed = dict(args)
    changed = False
    for key, value in args.items():
        if key in properties:
            continue
        if value not in ("", None):
            # Haiku sent save_memory three times in a row with "name_arg" for
            # "name" and the real value. A parameter's name with one of these tails, when
            # that parameter is not sent, is that parameter.
            base = next((key[: -len(t)] for t in _TAILS if key.endswith(t)), None)
            if base in properties and base not in fixed:
                del fixed[key]
                fixed[base] = value
                changed = True
            continue
        param = _joined(key, properties)
        if param is None or param in fixed:
            continue
        text = key[len(param) :]
        others = [v for k, v in args.items() if k != key and isinstance(v, str)]
        if text in others:
            continue  # the real value is lost: never guess it
        typed = _value(properties[param].get("type"), text)
        if typed is None:
            continue
        del fixed[key]
        fixed[param] = typed
        changed = True
    if not changed or executor is None:
        return args
    try:
        inspect.signature(executor).bind(None, **fixed)
    except TypeError:
        return args
    return fixed


def closed_once_too_often(raw: str) -> Optional[dict]:
    """The arguments when `raw` is one whole JSON object followed only by closing brackets,
    otherwise None.

    Haiku sent three calls in one session that ended "}}" or "}]", one bracket too many
    after a complete object. Each was refused as invalid JSON, and the
    model rewrote a whole test file instead of the two-line edit."""
    import json

    text = raw.strip()
    try:
        value, end = json.JSONDecoder().raw_decode(text)
    except ValueError:
        return None
    rest = text[end:].strip()
    if isinstance(value, dict) and rest and set(rest) <= set("}] "):
        return value
    return None


def without_its_own_name(schemas: list, name: str, args: dict) -> dict:
    """`args` without a "name" that only repeats the tool's name, for a tool that takes no
    such argument (the same three calls carried {"name": "edit_file", "path": ...})."""
    known = any(t["function"]["name"] == name for t in schemas)
    if not known or args.get("name") != name or "name" in _properties(schemas, name):
        return args
    return {k: v for k, v in args.items() if k != "name"}


def misnamed(schemas: list, name: str, args: dict) -> Optional[str]:
    """The tool a call was meant for, when the model wrote one of the call's own values where
    the tool's name goes: `name` is no tool, it equals one of the string arguments, and the
    arguments fit exactly one tool (every required one sent, none unknown). Otherwise None.

    Haiku sent three save_memory calls in a row as tools named after the memory, with
    save_memory's arguments. Each came back
    "Unknown tool" and was sent again."""
    if not isinstance(args, dict) or not args:
        return None

    def plain(text) -> str:
        return text.replace("-", "_").strip().lower() if isinstance(text, str) else ""

    if plain(name) not in {plain(v) for v in args.values()} - {""}:
        return None
    fits = []
    for tool in schemas:
        function = tool["function"]
        parameters = function.get("parameters") or {}
        properties = parameters.get("properties") or {}
        required = parameters.get("required") or []
        if required and all(r in args for r in required) and all(k in properties for k in args):
            fits.append(function["name"])
    return fits[0] if len(fits) == 1 else None


# What other coding agents call the tools MinniCode has under its own names, without case or
# punctuation: Claude Code, Codex, Gemini CLI, Cursor, Cline, Copilot and the plain shell words.
# Models trained on them use these names, and "Unknown tool: grep" alone told them nothing.
_ELSEWHERE = tool_records.each(lambda tool: tool.also_called)
_OURS = {word: ours for ours, words in _ELSEWHERE.items() for word in words.split()}


def _plain(name) -> str:
    return re.sub(r"[^a-z0-9]", "", str(name or "").lower())


def ours(name, offered) -> Optional[str]:
    """MinniCode's own name for the tool another agent calls `name`, or None: only one of the
    `offered` tools, and never for a name that is offered as it is. `Read_File` and
    `functions.read_file` are read_file, `Bash` is run_shell, and Claude Code's
    `mcp__server__tool` is mcp_call."""
    name = str(name or "").strip()
    if not name or name in offered:
        return None
    if name.lower().startswith("mcp__"):
        return "mcp_call" if "mcp_call" in offered else None
    own = {_plain(o): o for o in offered}
    for word in (_plain(name), _plain(re.split(r"[.:/]", name)[-1])):
        found = own.get(word) or _OURS.get(word)
        if found in own.values():
            return found
    return None


def is_glued(schemas: list, name: str, args: dict) -> bool:
    """True when an unknown key starts with one of the tool's parameter names."""
    properties = _properties(schemas, name)
    return any(
        key not in properties and _joined(key, properties) is not None for key in (args or {})
    )


def expected_shape(schemas: list, name: str, executor: Optional[Callable]) -> str:
    """`{"path": "...", "pattern": "..."}`: the tool's required parameters first, then the
    optional ones, each with a placeholder for its type."""
    properties = _properties(schemas, name)
    if not properties:
        return ""
    required: list = []
    if executor is not None:
        params = list(inspect.signature(executor).parameters.values())[1:]
        required = [
            p.name
            for p in params
            if p.default is inspect.Parameter.empty
            and p.kind not in (p.VAR_POSITIONAL, p.VAR_KEYWORD)
        ]
    order = [p for p in properties if p in required] + [p for p in properties if p not in required]
    marks = {
        "string": '"..."',
        "integer": "0",
        "boolean": "true",
        "array": "[...]",
        "object": "{...}",
    }
    parts = [f'"{p}": {marks.get(properties[p].get("type"), "...")}' for p in order]
    note = f" (required: {', '.join(required)})" if required else " (all optional)"
    return "{" + ", ".join(parts) + "}" + note


def bad_arguments(schemas: list, name: str, args: dict, executor, error: Exception) -> str:
    """The error a model reads for arguments its tool cannot take: what was wrong and the
    shape to send, never Python's keyword-argument wording alone."""
    shape = expected_shape(schemas, name, executor)
    if is_glued(schemas, name, args):
        why = (
            "an argument's name and value came joined into one key, e.g. "
            f"{next(k for k in args if _joined(k, _properties(schemas, name)))[:60]!r}"
        )
    else:
        why = str(error).replace("got an unexpected keyword argument", "unknown argument")
    tail = f" Send each argument as its own key: {shape}." if shape else ""
    return f"Invalid arguments for {name}: {why}. Nothing ran.{tail}"
