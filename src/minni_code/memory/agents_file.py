"""/init agents: write the repository's AGENTS.md, the file other coding agents read, only after
the person reads it and says yes. It narrows the rule that MinniCode's memory commands never
write AGENTS.md: this one command, after a yes typed or clicked in the person's own menu.

The model explores and drafts; it never writes the file. Its reply carries the whole file
between BEGIN and END lines; MinniCode then shows it (or a diff naming every removed line) and
asks, Enter and Esc declining, in every mode. A yes writes it whole (atomic.py), trusts exactly
that text for the terminal's notes gate (notes_trust), and commits nothing. An AGENTS.md that
changed meanwhile stays: MinniCode cannot tell the person's own save from a command's, so it
neither puts the old text back nor writes over the new one. Plain /init and
MINNI.md are unchanged. Refused: a -p run (nobody to say yes), a child agent, and MinniCode
An app's memory stub (memory/engine_layout.py keeps that AGENTS.md)."""

import difflib
import os
from dataclasses import dataclass
from typing import Optional

from minni_code import extensions
from minni_code.core import tool_records

HOST = "AGENTS.md"
TITLE = "MinniCode asks"  # the app's card, as ask_user's (one name for the parity runner)
BESIDE = "AGENTS.minnicode.md"
BEGIN, END = "<<<AGENTS.md", ">>>"
MAX_LINES = 300
EDIT_TOOLS = tool_records.CHANGES_FILES

ONE_SHOT = (
    "/init agents writes AGENTS.md only after your yes, and a -p run cannot ask. Run minnicode "
    "and type /init agents."
)
IN_CHILD = "A child agent cannot write AGENTS.md."
STUB = (
    "AGENTS.md here holds this project's notes for MinniCode, written by the app that keeps them. "
    "/init writes this project's notes to MINNI.md instead."
)
NOT_HERE = "MinniCode does not write AGENTS.md in this folder."
NO_DRAFT = "No AGENTS.md was proposed, so nothing was written. Try /init agents again."
SAME = "AGENTS.md already says this: nothing to write."
CREDENTIAL = "The draft holds something shaped like a key or password, so it was not written."
TOO_LONG = f"The draft is over {MAX_LINES} lines, so it was not written. Try /init agents again."
EDIT_REFUSED = (
    "Refused: during /init agents nothing is written until the person says yes. Put the whole "
    f"AGENTS.md in your reply between a line {BEGIN} and a line {END}; MinniCode shows it to "
    "them and writes it."
)
CHANGED = (
    "AGENTS.md changed while MinniCode was drafting. It stays as it is, and the draft can only go "
    "beside it."
)
CHANGED_AT_THE_QUESTION = (
    "AGENTS.md changed while you were reading, so it stays as it is and the draft went beside it."
)


@dataclass
class Draft:
    """What /init agents started from: the file's path and its bytes then (None: no file)."""

    path: str
    before: Optional[bytes]


def top(cfg) -> str:
    from minni_code.core.config import host_root

    return host_root(cfg)


def _read(path: str) -> Optional[bytes]:
    try:
        with open(path, "rb") as f:
            return f.read()
    except OSError:
        return None


def refusal(cfg) -> Optional[str]:
    """Why /init agents cannot run here, or None."""
    from minni_code.memory.compile import STUB_MARKER
    from minni_code.safety import child_rules as rules
    from minni_code.tools import fs
    from minni_code.tools import shell as shell_tool

    if shell_tool.ONE_SHOT:
        return ONE_SHOT
    if rules.is_child():
        return IN_CHILD
    root = top(cfg)
    if not fs.root_is_allowed(root):
        return NOT_HERE
    now = _read(os.path.join(root, HOST))
    if now is not None and now.decode("utf-8", "replace").lstrip().startswith(STUB_MARKER):
        return extensions.current().says("AGENTS.md is a memory stub") or STUB
    return None


def start(cfg) -> Draft:
    path = os.path.join(top(cfg), HOST)
    return Draft(path, _read(path))


def instruction(cfg, draft: Draft) -> str:
    exists = draft.before is not None
    claude = os.path.isfile(os.path.join(top(cfg), "CLAUDE.md"))
    reads = "list_dir on '.', the README, whichever manifests list_dir shows (pyproject.toml, "
    reads += "package.json, Makefile and the like), file_outline on the main source files"
    if exists:
        reads += ", and the AGENTS.md there now"
    if claude:
        reads += ", and CLAUDE.md (read only: never change it)"
    keep = (
        " AGENTS.md exists: keep every line the person wrote unless it is wrong, keep their "
        "headings and order, and add or fix only what is missing or wrong."
        if exists
        else ""
    )
    return (
        "Write this repository's AGENTS.md, the file other coding agents read. Explore first: "
        f"{reads}. Run a command you list when you can, to check it works. Do NOT write "
        "AGENTS.md or any other file: MinniCode shows your draft to the person and writes it "
        f"after their yes. End your reply with the whole file between a line {BEGIN} and a "
        f"line {END}. Sections in this order: '# <project name>', '## Overview' (one or two "
        "lines), '## Commands' (setup, run, test, lint, as bullets with the exact command, only "
        "commands you ran or read in the project's own files), '## Layout' (where the entry "
        "point, core logic and tests live; not a file tree), '## Conventions' (only what "
        "differs from the language's defaults), '## Gotchas' (non-obvious behaviour). Under 100 "
        f"lines. Facts you verified only.{keep}"
    )


def edit_refused(name: str, auto) -> Optional[str]:
    """The refusal for a file tool while /init agents runs, else None."""
    if name in EDIT_TOOLS and getattr(auto, "init_agents", False):
        return EDIT_REFUSED
    return None


def extract(reply: str) -> Optional[str]:
    """The file between the last BEGIN and END lines of the reply, or None."""
    lines = (reply or "").splitlines()
    starts = [i for i, line in enumerate(lines) if line.strip() == BEGIN]
    if not starts:
        return None
    body = lines[starts[-1] + 1 :]
    ends = [i for i, line in enumerate(body) if line.strip() == END]
    if not ends:
        return None
    text = "\n".join(line.rstrip() for line in body[: ends[-1]]).strip("\n")
    return text + "\n" if text.strip() else None


def last_reply(messages: list) -> str:
    """The newest reply of the turn that holds a draft, else its newest reply. A later reply (a
    nudge about unfinished todos, say) may only point back at it."""
    replies = [
        m["content"]
        for m in messages
        if m.get("role") == "assistant" and isinstance(m.get("content"), str)
    ]
    for reply in reversed(replies):
        if extract(reply) is not None:
            return reply
    return replies[-1] if replies else ""


def removed(before: str, after: str) -> list:
    """The lines of `before` that `after` no longer has, in order."""
    out = []
    for line in difflib.ndiff(before.splitlines(), after.splitlines()):
        if line.startswith("- ") and line[2:].strip():
            out.append(line[2:])
    return out


def preview(before: Optional[str], after: str) -> str:
    if before is None:
        return f"New {HOST} ({len(after.splitlines())} lines):\n\n{after}"
    diff = difflib.unified_diff(
        before.splitlines(), after.splitlines(), HOST, HOST + " (proposed)", lineterm=""
    )
    text = "\n".join(diff)
    gone = removed(before, after)
    if gone:
        text += f"\n\nRemoves {len(gone)} line{'s' if len(gone) != 1 else ''} you have now:\n"
        text += "\n".join(f"  - {line}" for line in gone)
    return text


def _choose(console, question: str, options: list) -> Optional[str]:
    """The person's own menu: the app's card, the terminal's guarded list, or a numbered list
    in a pipe. Cancel is the default, so Enter declines; Esc is None."""
    from rich.text import Text

    from minni_code import safety
    from minni_code.cli import settings
    from minni_code.cli.input import active_reader
    from minni_code.core import interrupt

    reader = active_reader()
    if getattr(reader, "remote", False) is True:
        choose, _ = reader.drivers()
        return choose(TITLE, question, options, "no")
    if reader is not None and getattr(reader, "can_choose", lambda: False)():
        header = safety._ansi(console, Text(question, style="bold"))
        with interrupt.paused():
            try:
                return reader.choose(options, "no", None, header=header, guard=True)
            except (EOFError, KeyboardInterrupt):
                return None
    return settings.plain_choose(console)(TITLE, question, options, "no")


def _beside(folder: str, text: str) -> str:
    """The name the draft gets beside AGENTS.md: one that is free, or that says the same, so an
    older draft the person has written in stays."""
    stem, ext = os.path.splitext(BESIDE)
    n, name = 1, BESIDE
    while _read(os.path.join(folder, name)) not in (None, text.encode("utf-8")):
        n += 1
        name = f"{stem}-{n}{ext}"
    return name


def finish(console, cfg, draft: Draft, reply: str) -> str:
    """After the turn: show the draft, ask, write on a yes. Returns what happened, in words."""
    from rich.markup import escape

    from minni_code.cli import ui
    from minni_code.core import atomic
    from minni_code.memory import notes_trust
    from minni_code.safety.redact import redact

    def say(text: str) -> str:
        console.print(f"[dim]{escape(text)}[/dim]")
        return text

    now = _read(draft.path)
    changed = now != draft.before
    if changed:
        console.print(f"[yellow]{escape(CHANGED)}[/yellow]")
    text = extract(reply)
    if text is None:
        return say(NO_DRAFT)
    text = "\n".join(ui.sanitize(line) for line in text.splitlines()) + "\n"  # no hidden chars
    if redact(text) != text:
        return say(CREDENTIAL)
    if len(text.splitlines()) > MAX_LINES:
        return say(TOO_LONG)
    before = now.decode("utf-8", "replace") if now is not None else None
    if before is not None and before.replace("\r\n", "\n") == text:
        return say(SAME)
    console.print()
    console.print(escape(preview(before, text)))
    console.print()
    folder = os.path.dirname(draft.path)
    beside = _beside(folder, text)
    options = [] if changed else [("write", f"Yes, write {HOST}")]
    if changed or before is not None:
        options.append(("beside", f"Write it to {beside}{'' if changed else ' instead'}"))
    options.append(("no", "No, write nothing"))
    asked = f"Write this draft to {beside}?" if changed else f"Write this {HOST}?"
    picked = _choose(console, asked, options)
    if picked not in [value for value, _ in options] or picked == "no":
        return say(f"{HOST} was not written.")
    if picked == "write" and _read(draft.path) != now:
        console.print(f"[yellow]{escape(CHANGED_AT_THE_QUESTION)}[/yellow]")
        picked = "beside"
    name = HOST if picked == "write" else _beside(folder, text)
    path = os.path.join(folder, name)
    try:
        atomic.write_text(path, text)
    except OSError as e:  # read-only, or a folder nobody may write in
        return say(f"{name} was not written. {e}")
    if picked == "write":
        sha = notes_trust._sha(path)
        if sha and notes_trust._GATE is not None:
            notes_trust.answer(cfg, {HOST: sha}, True)
    lines = len(text.splitlines())
    return say(f"Wrote {name} ({lines} lines). Not committed: commit it when you like.")
