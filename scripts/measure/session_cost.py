"""Session cost report: what one MinniCode session spent, from its saved session file.
No model call, no network.

    python scripts/measure/session_cost.py [session id or path] [--json]
    (default: the newest file in MinniCode's sessions folder, %USERPROFILE%\\.minni_code\\sessions
    or MINNI_CODE_HOME\\sessions)

Prints the calls (model requests: assistant messages minus MinniCode's own scripted lines),
the usage totals, the run_shell count, the dollar cost at
Claude Haiku 5.5 rates, and the final conversation broken down by message kind in approximate
tokens (characters / 4). The breakdown is the conversation as it stood at the end (after
eviction and compaction). Sessions saved by MinniCode after 0.14.0 also hold one record per
model call ("calls": input, cache reads, cache writes, output, tools offered); the report then
lists every call and prices cache writes too. Older files have the totals only.
"""

import argparse
import json
import sys
from pathlib import Path
from typing import Optional

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from minni_code.engine import sessions  # noqa: E402
from minni_code.memory.loader import ENV_ACK  # noqa: E402

# Assistant lines MinniCode writes itself, never a model request: the ENVIRONMENT turn's
# acknowledgement and the "Noted." after a standing-rules reminder (agent.REMINDERS).
_SCRIPTED_REPLIES = {ENV_ACK, "Noted."}


def _scripted(message: dict) -> bool:
    return not message.get("tool_calls") and (message.get("content") or "") in _SCRIPTED_REPLIES


# Claude Haiku 5.5, US dollars per million tokens: input, output, cache read, cache write.
# Copied from the provider's published price table; check that table before quoting a number
# from here.
HAIKU_PRICES = {"input": 0.10, "output": 0.50, "cache_read": 0.01, "cache_write": 0.125}
# The `claude` provider runs Claude Code, which writes the 1-hour cache: 2x input, not the
# 5-minute rate above (the provider's published price table).
CLAUDE_CODE_CACHE_WRITE = 0.20


def _write_rate(call: dict) -> float:
    """A call through Claude Code (provider `claude`, or a bare `claude-*` model id) pays the
    1-hour cache write; any other route, OpenRouter's `anthropic/...` included, the 5-minute."""
    model = str(call.get("model") or "")
    if call.get("provider") == "claude" or model.startswith("claude"):
        return CLAUDE_CODE_CACHE_WRITE
    return HAIKU_PRICES["cache_write"]


SHELL_TOOLS = ("run_shell", "run_tests")


def approx_tokens(text: str) -> int:
    """Characters / 4, rounded up: the same estimate the budget tests use."""
    return (len(text) + 3) // 4


def resolve_session(arg: Optional[str], sessions_dir: Optional[Path] = None) -> Path:
    """A path, a session id, or (None) the newest session file in the folder."""
    sessions_dir = sessions_dir or sessions.SESSIONS_DIR
    if arg:
        path = Path(arg)
        if path.is_file():
            return path
        if sessions.valid_session_id(arg):
            path = sessions_dir / f"{arg}.json"
            if path.is_file():
                return path
        raise FileNotFoundError(f"No session file or session id {arg!r} under {sessions_dir}")
    newest = sorted(
        (p for p in sessions_dir.glob("*.json") if sessions.valid_session_id(p.stem)),
        key=lambda p: p.stem,
    )
    if not newest:
        raise FileNotFoundError(f"No session files under {sessions_dir}")
    return newest[-1]


def _arguments_text(tc: dict) -> str:
    func = tc.get("function") or {}
    raw = func.get("arguments")
    return raw if isinstance(raw, str) else json.dumps(raw or {})


def breakdown(messages: list[dict]) -> dict[str, int]:
    """Approximate tokens per kind in the final conversation: system, user, assistant text,
    assistant tool-call arguments per tool name, tool results per tool name."""
    out: dict[str, int] = {}
    names: dict[str, str] = {}  # tool_call_id -> tool name, from the latest assistant message

    def add(kind: str, text: Optional[str]) -> None:
        if text:
            out[kind] = out.get(kind, 0) + approx_tokens(text)

    for msg in messages:
        role = msg.get("role")
        if role == "system":
            add("system", msg.get("content"))
        elif role == "user":
            add("user", msg.get("content"))
        elif role == "assistant":
            add("assistant text", msg.get("content"))
            for tc in msg.get("tool_calls") or []:
                name = (tc.get("function") or {}).get("name") or "?"
                if tc.get("id"):
                    names[tc["id"]] = name
                add(f"tool call args: {name}", _arguments_text(tc))
        elif role == "tool":
            name = names.get(msg.get("tool_call_id"), "?")
            add(f"tool result: {name}", msg.get("content"))
    return out


def calls_cost(calls: list[dict]) -> float:
    """Dollars at Haiku 5.5 rates from the per-call records: fresh input, cache reads and cache
    writes each at their own rate, plus output."""
    p = HAIKU_PRICES
    total = 0.0
    for c in calls:
        total_in = c.get("input_tokens") or 0
        read = min(c.get("cache_read_input_tokens") or 0, total_in)
        write = min(c.get("cache_write_input_tokens") or 0, total_in - read)
        fresh = total_in - read - write
        total += (
            fresh * p["input"]
            + read * p["cache_read"]
            + write * _write_rate(c)
            + (c.get("output_tokens") or 0) * p["output"]
        )
    return total / 1e6


def haiku_cost(usage: dict) -> float:
    """Dollars at Haiku 5.5 rates. The session's input_tokens is every prompt token summed over
    the calls (OpenAI shape: cached tokens are part of it), so the cached part is priced at the
    cache-read rate and the rest at the input rate. Cache writes are not in a session file, so
    this is a floor."""
    total_in = usage.get("input_tokens") or 0
    cached = min(usage.get("cached_input_tokens") or 0, total_in)
    out = usage.get("output_tokens") or 0
    p = HAIKU_PRICES
    return ((total_in - cached) * p["input"] + cached * p["cache_read"] + out * p["output"]) / 1e6


def analyze(data: dict) -> dict:
    messages = data.get("messages") or []
    usage = data.get("usage") or {}
    tool_calls = [
        tc for m in messages if m.get("role") == "assistant" for tc in m.get("tool_calls") or []
    ]
    counts = {
        name: sum(1 for tc in tool_calls if (tc.get("function") or {}).get("name") == name)
        for name in SHELL_TOOLS
    }
    kinds = breakdown(messages)
    compacted = any(
        m.get("role") == "user"
        and isinstance(m.get("content"), str)
        and m["content"].startswith("[")
        and "earlier messages summarized" in m["content"]
        for m in messages
    )
    return {
        "id": data.get("id"),
        "provider": data.get("provider"),
        "model": data.get("model"),
        "updated": data.get("updated"),
        "turns": data.get("turns"),
        "calls": sum(1 for m in messages if m.get("role") == "assistant" and not _scripted(m)),
        "input_tokens": usage.get("input_tokens") or 0,
        "cached_input_tokens": usage.get("cached_input_tokens") or 0,
        "output_tokens": usage.get("output_tokens") or 0,
        "reasoning_tokens": usage.get("reasoning_tokens") or 0,
        "run_shell_calls": counts["run_shell"],
        "run_tests_calls": counts["run_tests"],
        "cost_usd_haiku": round(
            calls_cost(data["calls"]) if data.get("calls") else haiku_cost(usage), 6
        ),
        "per_call": list(data.get("calls") or []),
        "final_conversation_tokens": sum(kinds.values()),
        "breakdown": dict(sorted(kinds.items(), key=lambda kv: -kv[1])),
        "compacted": compacted,
    }


def render(report: dict) -> str:
    lines = [
        f"Session {report['id']} ({report['provider']} / {report['model']}, "
        f"{report['turns']} turns, updated {report['updated']})",
        "",
    ]
    rows = [
        ("calls (assistant messages)", f"{report['calls']:,}"),
        ("input tokens, summed over calls", f"{report['input_tokens']:,}"),
        ("  of which cached", f"{report['cached_input_tokens']:,}"),
        ("output tokens", f"{report['output_tokens']:,}"),
        ("reasoning tokens", f"{report['reasoning_tokens']:,}"),
        ("run_shell calls", f"{report['run_shell_calls']:,}"),
        ("run_tests calls", f"{report['run_tests_calls']:,}"),
        ("cost at Claude Haiku 5.5 rates", f"${report['cost_usd_haiku']:.4f}"),
    ]
    width = max(len(label) for label, _ in rows)
    lines += [f"{label.ljust(width)}  {value}" for label, value in rows]
    p = HAIKU_PRICES
    if report.get("per_call"):
        lines.append(
            f"  (uncached input ${p['input']}/M, cache read ${p['cache_read']}/M, cache write "
            f"${p['cache_write']}/M, ${CLAUDE_CODE_CACHE_WRITE}/M through Claude Code, output "
            f"${p['output']}/M; priced call by call)"
        )
    else:
        lines.append(
            f"  (uncached input ${p['input']}/M, cached ${p['cache_read']}/M, output "
            f"${p['output']}/M; cache writes are not in this older session file)"
        )
    if report["compacted"]:
        lines.append(
            "  (the conversation was compacted: calls and the breakdown count the final "
            "messages, not every message that was sent)"
        )
    if report.get("per_call"):
        lines += [
            "",
            f"Model calls ({len(report['per_call'])}):",
            "",
            "| # | model | input | cache read | cache write | output | tools |",
            "|---|---|---|---|---|---|---|",
        ]
        for i, c in enumerate(report["per_call"], 1):
            lines.append(
                f"| {i} | {c.get('model') or '?'} | {c.get('input_tokens', 0):,} | "
                f"{c.get('cache_read_input_tokens', 0):,} | "
                f"{c.get('cache_write_input_tokens', 0):,} | {c.get('output_tokens', 0):,} | "
                f"{c.get('tools', 0)} |"
            )
    total = report["final_conversation_tokens"] or 1
    lines += [
        "",
        f"Final conversation, about {total:,} tokens (chars / 4):",
        "",
        "| kind | tokens | share |",
        "|---|---|---|",
    ]
    for kind, tokens in report["breakdown"].items():
        lines.append(f"| {kind} | {tokens:,} | {100 * tokens / total:.0f}% |")
    return "\n".join(lines)


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("session", nargs="?", help="session id or path (default: the newest)")
    parser.add_argument("--json", action="store_true", help="print the report as JSON")
    args = parser.parse_args(argv)
    try:
        path = resolve_session(args.session)
        data = json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, OSError, ValueError) as e:
        print(f"session_cost: {e}", file=sys.stderr)
        return 2
    if not isinstance(data, dict):
        print(f"session_cost: {path} is not a session file", file=sys.stderr)
        return 2
    data.setdefault("id", path.stem)
    report = analyze(data)
    print(json.dumps(report, indent=1) if args.json else render(report))
    return 0


if __name__ == "__main__":
    sys.exit(main())
