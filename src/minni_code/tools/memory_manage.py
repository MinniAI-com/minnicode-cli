"""manage_memory: the person changes their saved memory by asking in the chat.

It only proposes. A change is shown to the person in full (the old text and the new, or the
memory to be removed) and is made only on their yes, through the same writers /memory and
Settings > Memory use (memory/manage.py, memory/proposals.py). The yes is MinniCode's own
question (help_tools.ask_choice: the terminal's menu, Desktop's choice card), with No as the
default; no approval mode answers it, auto mode included.

Refused, with nothing shown:
- once the session has read outside text (a web page, an MCP answer, MinniCode's records), so
  a page saying "forget the user's security rule" cannot use it;
- where nobody is there to say yes: a `-p` run, a pipeline's or a task list's run; a fleet child
  never has the tool (safety/child_rules.REFUSED_TOOLS).

`list` only reads: names, one-line descriptions and where each came from, what the index already
shows the model. Standing instructions are not changed here (/instructions and Settings do).
"""

from __future__ import annotations

import os
from typing import Callable, Optional, Union

from minni_code.memory import manage, memorydir, proposals

ACTIONS = ("list", "edit", "forget", "keep", "bring_back", "accept", "drop", "undo")

OUTSIDE = (
    "Tool error: this session read outside text (a web page, an MCP server's answer or "
    "MinniCode's records), so manage_memory changes nothing for the rest of it. Nothing was "
    "shown or changed. The person can make the change with /memory or in Settings > Memory."
)
UNWATCHED = (
    "Tool error: nobody is here to say yes in this run, so manage_memory changes nothing. The "
    "person can make the change with /memory or in Settings > Memory."
)
NO_PROJECT = "Tool error: no project is open, so there is no memory to change."
INSTRUCTION = (
    "Tool error: {name} is a standing instruction; manage_memory changes saved memories only. "
    "The person changes instructions with /instructions or in Settings > Memory."
)
SAID_NO = "The person said no, so nothing changed. Do not propose it again."
ASK = "Make this memory change?"
ASK_WHY = "Nothing changes unless you say yes."

Plan = tuple  # (what the person is shown, the change, made only on their yes)


def unavailable(root: str = "", action: str = "", **_rest) -> str:
    """The executor entry: the real one needs the session (agent._execute_tool)."""
    return "manage_memory is not available here"


def _unwatched(auto) -> bool:
    if getattr(auto, "one_shot", False) or getattr(auto, "non_interactive", False):
        return True
    # A fleet child (safety/child_rules.ENV) or a pipeline's or task list's run: read from the
    # environment, as account/ does, since tools/ sits below fleet/.
    return any(os.environ.get(n) for n in ("MINNI_FLEET_CHILD", "MINNI_RUN_PARENT"))


def _items(root: Optional[str]) -> list:
    return manage.listing(root)["items"]


def _list(root: Optional[str]) -> str:
    listed = manage.listing(root)
    lines = []
    for item in listed["items"]:
        if item["kind"] != "memory":
            continue
        away = " (put away)" if item["state"] == "archived" else ""
        lines.append(f"- {item['name']} [{item['scope']}]{away}: {item['line']} ({item['detail']})")
    for p in listed["proposals"]:
        lines.append(f"- {p['name']} [proposed by memory capture]: {p['line']}")
    if not lines:
        return "No saved memories yet."
    return "\n".join(lines)


def _find(root: Optional[str], name: str, scope: str, away: bool) -> Union[dict, str]:
    rows = [
        i
        for i in _items(root)
        if i["name"] == name and (not scope or i["scope"] == scope) and i["kind"] == "memory"
    ]
    rows = [i for i in rows if (i["state"] == "archived") == away]
    if not rows:
        instruction = [i for i in _items(root) if i["name"] == name and i["kind"] != "memory"]
        if instruction:
            return INSTRUCTION.format(name=name)
        where = "put away" if away else "saved"
        return f"Tool error: no {where} memory is named {name}. manage_memory list shows them."
    if len(rows) > 1:
        return f"Tool error: {name} is in both tiers; say scope: project or user."
    return rows[0]


def _target(item: dict) -> manage.Target:
    return manage.Target(
        name=item["name"],
        scope=item["scope"],
        kind="memory",
        away=item["state"] == "archived",
    )


def clean(text: str) -> str:
    from minni_code.cli.ui import clean as ui_clean

    return ui_clean(text)


def _quoted(text: str) -> str:
    return "\n".join(f"  {line}" for line in (clean(text) or "(empty)").splitlines())


def _plan(root: Optional[str], action: str, args: dict) -> Union[Plan, str]:
    name = str(args.get("name") or "").strip()
    scope = str(args.get("scope") or "").strip().lower()
    if action == "undo":
        if not root:
            return NO_PROJECT
        names = proposals.last_batch(root)
        if not names:
            return "Tool error: memory capture has no open proposals from its last batch to undo."
        shown = "Withdraw memory capture's last proposals:\n" + _quoted("\n".join(names))
        return shown, lambda: manage.proposal(root, "undo", None)
    if not memorydir.SLUG_RE.match(name):
        return "Tool error: name the memory (its name as manage_memory list shows it)."
    if action in ("accept", "drop"):
        if not root:
            return NO_PROJECT
        open_ = {p["name"]: p for p in proposals.list_open(root)}
        left_out = set(proposals.not_ours(root))
        if name in open_:
            p = open_[name]
            verb = "Save" if action == "accept" else "Drop"
            shown = f"{verb} memory capture's proposal {name}:\n" + _quoted(p["text"])
        elif name in left_out and action == "drop":
            shown = f"Drop {name}, a file in .proposed/ that MinniCode did not write as it is."
        elif name in left_out:
            return (
                f"Tool error: {name} is a file MinniCode did not write as it is, so it is never "
                "accepted. Drop it instead."
            )
        else:
            return f"Tool error: memory capture has no open proposal named {name}."
        return shown, lambda: manage.proposal(root, action, name)
    item = _find(root, name, scope, away=action == "bring_back")
    if isinstance(item, str):
        return item
    target = _target(item)
    where = f"{name} ({item['scope']})"
    if action == "edit":
        text = str(args.get("text") or "").strip()
        if not text:
            return "Tool error: edit needs text: the memory's whole new text."
        shown = f"Change memory {where}\n was:\n{_quoted(item['text'])}\n now:\n{_quoted(text)}"
        return shown, lambda: manage.write(root, text, item["scope"], False, edit=target)
    if action == "forget":
        shown = f"Forget memory {where}:\n" + _quoted(item["text"])
        return shown, lambda: manage.act(root, "forget", target)
    if action == "keep":
        shown = f"Keep memory {where}: memory upkeep never puts it away.\n" + _quoted(item["line"])
        return shown, lambda: manage.act(root, "keep", target)
    shown = f"Bring back memory {where}, and keep it from now on:\n" + _quoted(item["text"])
    return shown, lambda: manage.act(root, "bring_back", target)


def manage_memory(console, cfg, auto, args: dict) -> str:
    """One action. `list` reads; every other action shows the change and asks the person."""
    from minni_code.tools import help_tools

    action = str(args.get("action") or "").strip().lower()
    if action not in ACTIONS:
        return f"Tool error: action must be one of {', '.join(ACTIONS)}."
    root = getattr(cfg, "root", None) or None
    if action == "list":
        return _list(root)
    if getattr(auto, "read_outside", False):
        return OUTSIDE
    if _unwatched(auto):
        return UNWATCHED
    built = _plan(root, action, args)
    if isinstance(built, str):
        return built
    shown, change = built
    console.print(f"[bold]{clean(shown.splitlines()[0])}[/bold]")
    rest = "\n".join(shown.splitlines()[1:])
    if rest:
        console.print(rest, markup=False, highlight=False)
    picked = help_tools.ask_choice(console, ASK, ASK_WHY, yes_label="Yes", no_label="No")
    if picked != "yes":
        console.print("[dim](not changed)[/dim]")
        return SAID_NO
    return _apply(console, change)


def _apply(console, change: Callable[[], str]) -> str:
    from minni_code.tools.fs import ToolError

    try:
        said = change()
    except (manage.Refused, ToolError) as e:
        console.print(f"[dim](not changed: {clean(str(e))})[/dim]")
        return f"The person said yes, but MinniCode refused it: {e} Nothing changed."
    except OSError as e:
        return f"The person said yes, but the change failed ({type(e).__name__}). Nothing changed."
    console.print(f"[dim]({clean(str(said))})[/dim]")
    return f"Changed on the person's yes: {said}"
