"""What a tool result and an error look like as events: the fields ui.print_tool_result and
ui.print_error send to a front end that draws them itself (ui._events), in place of terminal
lines."""

from __future__ import annotations

import re

from minni_code.cli import ui
from minni_code.core import tool_records, toolresult
from minni_code.core.front_end import MAX_BODY

MAX_SHELL_LINES = 2_000  # last lines of command output kept in a body
_SUMMARY_CHARS = 200


def _first_line(text: str) -> str:
    for line in str(text).splitlines():
        if line.strip():
            return ui.sanitize(line.strip())[:_SUMMARY_CHARS]
    return ""


def _cap_body(text: str) -> tuple[str, bool]:
    text = ui.sanitize(text)
    if len(text) > MAX_BODY:
        return text[:MAX_BODY], True
    return text, False


def tool_result_fields(name, args, result, preview) -> dict:
    """summary, body, truncated and diff for a `tool_result` event."""
    from minni_code.memory import loader

    name = str(name or "")
    args = args if isinstance(args, dict) else {}
    # A saved result carries the memory file MinniCode delivered with it: that is for the model,
    # and a resumed session would show its fence lines in the Terminal tab.
    failed = toolresult.failed(result)
    result = str(result or "")
    if loader.MEMORY_FENCE in result:
        result = loader.without_blocks(result)
    if failed:
        body, truncated = _cap_body(result)
        return {
            "summary": _first_line(result) or "failed",
            "body": body,
            "truncated": truncated,
            "diff": None,
        }
    if getattr(args.get("edits"), "bulk", False):
        body, truncated = _cap_body(result)
        return {
            "summary": _first_line(result),
            "body": body,
            "truncated": truncated,
            "diff": ui.diff_data(preview),
        }
    if name in ui._EDIT_TOOLS:
        diff = ui.diff_data(preview)
        if diff["rows"]:
            if ui.creates_file(name, preview):
                summary = f"New file, +{diff['added']}"
            else:
                summary = f"+{diff['added']} -{diff['removed']}"
            return {"summary": summary, "body": "", "truncated": False, "diff": diff}
        if name == "write_file":
            lines = len(str(args.get("content") or "").splitlines())
            return {"summary": f"Wrote {lines} lines", "body": "", "truncated": False, "diff": None}
    if name in tool_records.RUNS_COMMANDS:
        lines = result.splitlines()
        code = None
        m = re.match(r"exit code: (-?\d+)$", lines[0].strip()) if lines else None
        if m:
            code = int(m.group(1))
            lines = lines[1:]
        dropped = max(0, len(lines) - MAX_SHELL_LINES)
        kept = lines[-MAX_SHELL_LINES:] if dropped else lines
        body, cut = _cap_body("\n".join(kept))
        last = next((ln.strip() for ln in reversed(lines) if ln.strip()), "")
        # pytest and friends frame their last line in rules ("==== 1 passed ===="): the
        # card's one-line summary keeps the words.
        last = re.sub(r"^[=\-_*\s]{3,}|[=\-_*\s]{3,}$", "", last) or last
        summary = ui.sanitize(last)[:80] if last else "(no output)"
        if code not in (None, 0):
            summary = f"exit code {code}: {summary}" if last else f"exit code {code}"
        if [ln.strip() for ln in lines if ln.strip()] == [last]:
            body = ""  # one line of output is the summary already: not shown twice
        return {"summary": summary, "body": body, "truncated": bool(dropped) or cut, "diff": None}
    body, truncated = _cap_body(result)
    summary = ui._result_summary(name, args, result) or _first_line(result) or "(no output)"
    # A first line that introduces the body ("Todos updated (2/4 done):") reads as cut off
    # once it stands alone as the card's summary.
    summary = summary.rstrip().removesuffix(":")
    return {"summary": ui.sanitize(summary), "body": body, "truncated": truncated, "diff": None}


def error_fields(message: str) -> dict:
    """code, text, support and request for an `error` event. The support block is the runbook
    entry that matches the message, when there is one (diagnose.match); a turn's error answers
    no file request."""
    from minni_code.support import diagnose

    text = ui.sanitize(message)
    support = None
    try:
        entry = diagnose.match(text)
    except Exception:  # noqa: BLE001 - a bad pattern must never hide the error itself
        entry = None
    if entry:
        title = re.sub(r"^\d+\.\s*", "", str(entry.get("section") or "")).replace("`", "")
        support = {"title": title or "What do I do?", "fix": str(entry.get("fix") or "")}
    from minni_code.llm.client import BUDGET_EXHAUSTED_PREFIX

    code = "key_spent" if text.startswith(BUDGET_EXHAUSTED_PREFIX) else "internal"
    return {"code": code, "text": text, "support": support, "request": None}
