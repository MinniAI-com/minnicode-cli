"""The argument check before an MCP call.

A server's input schema is JSON Schema. MinniCode checks the parts that catch a free model's
usual mistakes: a missing required key, a value of the wrong primitive type, a value outside an
enum, in nested objects and arrays too. Anything it does not know (formats, patterns, $ref,
combinators) is left to the server. No dependency: a full validator would ship its own tree in
the exe for what this does."""

from typing import Optional

_TYPES = {
    "string": lambda v: isinstance(v, str),
    "integer": lambda v: isinstance(v, int) and not isinstance(v, bool),
    "number": lambda v: isinstance(v, (int, float)) and not isinstance(v, bool),
    "boolean": lambda v: isinstance(v, bool),
    "array": lambda v: isinstance(v, list),
    "object": lambda v: isinstance(v, dict),
    "null": lambda v: v is None,
}


def check(value, schema, path: str = "") -> Optional[str]:
    """None when `value` fits `schema` as far as MinniCode checks, else one line naming the
    first problem by its path (`opts.deep`, `tags[1]`)."""
    if not isinstance(schema, dict):
        return None
    where = path or "arguments"
    wanted = schema.get("type")
    names = wanted if isinstance(wanted, list) else [wanted] if isinstance(wanted, str) else []
    known = [n for n in names if n in _TYPES]
    if known and not any(_TYPES[n](value) for n in known):
        return f"{where} must be {' or '.join(known)}, not {_kind(value)}"
    enum = schema.get("enum")
    if isinstance(enum, list) and value not in enum:
        return f"{where} must be one of {', '.join(map(repr, enum))}"
    if isinstance(value, dict):
        for key in schema.get("required") or []:
            if isinstance(key, str) and key not in value:
                return f"{_join(path, key)} is required"
        properties = schema.get("properties")
        if isinstance(properties, dict):
            for key, sub in properties.items():
                if key in value:
                    problem = check(value[key], sub, _join(path, key))
                    if problem:
                        return problem
    if isinstance(value, list) and isinstance(schema.get("items"), dict):
        for i, item in enumerate(value):
            problem = check(item, schema["items"], f"{where}[{i}]" if path else f"[{i}]")
            if problem:
                return problem
    return None


def _join(path: str, key: str) -> str:
    return f"{path}.{key}" if path else key


def _kind(value) -> str:
    for name in ("boolean", "integer", "number", "string", "array", "object", "null"):
        if _TYPES[name](value):
            return name
    return type(value).__name__
