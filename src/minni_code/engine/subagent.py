"""delegate_task: a read-only helper conversation for the model.
The helper gets a fresh conversation with only the task, the read-only tools (read, list,
search, outline, repo map, git status/diff) and its own short system text; it runs on the
session's client, provider and model, and its final answer is the tool result. It can change
nothing, so it needs no approval, and its file reads never enter the parent's history."""

import contextlib
import os
import re
from typing import Optional

from minni_code.cli import ui
from minni_code.core import interrupt, tool_records, toolresult
from minni_code.llm.client import BackendError
from minni_code.safety import redact
from minni_code.tools.schemas import TOOL_SCHEMAS

# Every "safe" tool that only reads files, as its record says (tool_records.Tool.helper). Left out
# on purpose: run_tests (runs code), update_todos and recall_memory (session state),
# stop_background (acts on processes), delegate_task (no recursion) and mcp_tools.
SUB_TOOLS = tuple(tool.name for tool in tool_records.TOOLS if tool.helper)
MAX_SUB_STEPS = 15
MAX_ANSWER_CHARS = 6000
SYSTEM = (
    "You are a read-only helper for MinniCode. Answer the task using the read-only tools, "
    "then reply with a concise answer: findings, file paths with line numbers, no preamble. "
    "You cannot change files or run commands."
)
UNAVAILABLE = "delegate_task is not available here"
_DRIVE = re.compile(r"^[A-Za-z]:")


def _schemas() -> list[dict]:
    return [t for t in TOOL_SCHEMAS if t["function"]["name"] in SUB_TOOLS]


def _answer(text: str) -> str:
    text = (text or "").strip() or "(the helper gave no answer)"
    if len(text) > MAX_ANSWER_CHARS:
        cut = f"\n(helper answer cut at {MAX_ANSWER_CHARS} characters)"
        return redact.head(text, MAX_ANSWER_CHARS) + cut
    return text


def _one_turn(client, messages, schemas, cfg) -> dict:
    def once():
        yield client.turn(
            messages, tools=schemas, tool_choice="auto", provider=cfg.provider, model=cfg.model
        )

    return list(interrupt.iterate(once))[0]


def delegate_task(
    console, cfg, client, session_usage: Optional[dict], task: str, context: str = ""
) -> str:
    if client is None or session_usage is None:
        return toolresult.Failure(UNAVAILABLE)
    prompt = str(task or "").strip()
    if not prompt:
        return toolresult.Failure("Tool error: delegate_task needs a task")
    if context:
        prompt += f"\n\nContext:\n{context}"
    # Its own Claude conversation, so the session's one is resumed afterwards, not restarted.
    side = getattr(client, "side_conversation", None)
    with side() if side is not None else contextlib.nullcontext():
        return _run(console, cfg, client, session_usage, prompt)


def _run(console, cfg, client, session_usage: dict, prompt: str) -> str:
    return run_loop(cfg, client, session_usage, SYSTEM, prompt, MAX_SUB_STEPS, console)


def outside_root(name: str, args: dict, root: str) -> str:
    """Why a read tool's call reaches outside `root`, or "": its path (resolved, links followed)
    must be inside, and a glob pattern relative with no `..`."""
    real = os.path.realpath(root)
    path = args.get("path")
    if path is not None:
        if not isinstance(path, str):
            return "the path must be text"
        target = os.path.realpath(os.path.join(real, os.path.expanduser(path)))
        if os.path.normcase(target) != os.path.normcase(real) and not os.path.normcase(
            target
        ).startswith(os.path.normcase(real.rstrip(os.sep) + os.sep)):
            return f"{path} is outside the project"
    pattern = args.get("pattern") if name == "glob" else args.get("glob")
    if isinstance(pattern, str):
        text = pattern.replace("\\", "/")
        if text.startswith(("/", "~")) or _DRIVE.match(text) or ".." in text.split("/"):
            return f"the pattern {pattern} reaches outside the project"
    return ""


def run_loop(
    cfg,
    client,
    usage: dict,
    system: str,
    prompt: str,
    steps: int,
    console=None,
    confined: bool = False,
) -> str:
    """One read-only conversation: `system` and `prompt`, then up to `steps` model turns that may
    call only SUB_TOOLS on `cfg.root`; `confined`, only inside `cfg.root` (outside_root). Shared
    by delegate_task and an app's task list's prep, which runs several at once on
    worker threads, confined, each with its own client and usage, and no console."""
    from minni_code.engine import agent, turn_record  # late: agent imports this module

    messages = [{"role": "system", "content": system}, {"role": "user", "content": prompt}]
    schemas = _schemas()
    last = ""
    for _ in range(steps):
        interrupt.check()
        try:
            result = _one_turn(client, messages, schemas, cfg)
        except BackendError as e:
            return toolresult.Failure(f"helper failed: {e}")
        turn_record._accumulate_usage(usage, result.get("usage"))
        msg = result.get("message") or {}
        last = msg.get("content") or last
        calls = msg.get("tool_calls") or []
        if not calls:
            return _answer(msg.get("content") or "")
        messages.append({"role": "assistant", "content": msg.get("content"), "tool_calls": calls})
        for tc in calls:
            name, _raw, args, error = agent._parse_call(tc)
            if error is not None:
                out = error
            elif name not in SUB_TOOLS:
                out = f"Tool {name} is not available to the helper; it is read-only."
            elif confined and outside_root(name, args, cfg.root):
                why = outside_root(name, args, cfg.root)
                out = f"Tool error: this helper reads only the project: {why}."
            else:
                if console is not None:
                    console.print(
                        f"  [dim](helper) {ui.clean(name)} "
                        f"{ui.clean(ui.summarize_tool_args(name, args))}[/dim]"
                    )
                out, _failed = agent._invoke_tool(cfg, name, args)
            messages.append({"role": "tool", "tool_call_id": tc.get("id"), "content": out})
    return _answer(last) + f"\n(helper stopped after {steps} steps)"
