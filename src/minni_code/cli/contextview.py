"""/context: what the next model call carries, in approximate tokens (characters / 4).

The system prompt (MinniCode's memory and the project's), the tool list as this provider sees
it, and the conversation by kind: your messages, MinniCode's replies, tool calls and each
tool's results. The measured size of the last call, when the provider reported one, is shown
beside the estimate.
"""

from __future__ import annotations

import json
from typing import Optional


def approx_tokens(text: Optional[str]) -> int:
    return (len(text) + 3) // 4 if text else 0


def _arguments(tc: dict) -> str:
    raw = (tc.get("function") or {}).get("arguments")
    return raw if isinstance(raw, str) else json.dumps(raw or {})


def tools_tokens(schemas: list, provider: Optional[str]) -> int:
    """The tool list as it is sent: plain text on the claude provider, JSON elsewhere."""
    if provider == "claude":
        from minni_code.llm import claudecli

        return approx_tokens(claudecli._tool_lines(schemas))
    return approx_tokens(json.dumps(schemas))


def rows(messages: list[dict], schemas: list, provider: Optional[str]) -> list[tuple[str, int]]:
    """(kind, tokens), largest first after the fixed part (system prompt, tools)."""
    fixed = [
        (
            "system prompt and memory",
            sum(approx_tokens(m.get("content")) for m in messages if m.get("role") == "system"),
        ),
        ("tools offered", tools_tokens(schemas, provider)),
    ]
    talk: dict[str, int] = {}
    names: dict[str, str] = {}

    def add(kind: str, text: Optional[str]) -> None:
        n = approx_tokens(text)
        if n:
            talk[kind] = talk.get(kind, 0) + n

    for m in messages:
        role = m.get("role")
        content = m.get("content") if isinstance(m.get("content"), str) else None
        if role == "user":
            add("your messages", content)
        elif role == "assistant":
            add("MinniCode's replies", content)
            for tc in m.get("tool_calls") or []:
                name = (tc.get("function") or {}).get("name") or "?"
                if tc.get("id"):
                    names[tc["id"]] = name
                add("tool calls", _arguments(tc))
        elif role == "tool":
            add(f"results: {names.get(m.get('tool_call_id'), '?')}", content)
    return fixed + sorted(talk.items(), key=lambda kv: -kv[1])


def render(
    messages: list[dict],
    schemas: list,
    provider: Optional[str],
    measured: int = 0,
    compact_at: int = 0,
) -> list[str]:
    table = rows(messages, schemas, provider)
    total = sum(n for _, n in table) or 1
    width = max(len(kind) for kind, _ in table)
    lines = [f"Next call, about {total:,} tokens (characters / 4):"]
    lines += [f"  {kind.ljust(width)}  {n:>7,}  {100 * n / total:3.0f}%" for kind, n in table]
    if measured:
        lines.append(f"Last call as the provider counted it: {measured:,} tokens.")
    if compact_at:
        lines.append(f"Older messages are summarized at {compact_at:,} tokens.")
    return lines
