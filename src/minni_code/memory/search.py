"""Search when the index is long.

When a tier's index passes half its limit (100 lines or 12,500 characters), the system prompt
keeps a subset of it and one line, "N more: search_memory(query)":

- The subset holds every memory the person saved and every kept one, then the most recalled,
  then the newest, until it reaches half the limit.
- It is saved on disk (`index_subset.json`, beside `usage.json`) and chosen again only when the
  set of memories changes (one added, removed or put away), never at every start, so two chats
  opened in one project send the same prompt and the provider's cache serves the second.

`search_memory(query)` ranks the tier's memories with the help's BM25 scorer (help/search.py)
over each memory's name, description, triggers and text. Local: no network, no model. A hit
counts as use for memory upkeep, as a recall does.

Never one changed outside MinniCode, never a put-away one. The notes the index only counts (the
model saved them and the person did not ask: lifecycle.unasked) are searched, and every hit says
which of its words are the person's.
"""

from __future__ import annotations

import hashlib
import json
from typing import Optional

from minni_code.core import atomic
from minni_code.memory import memorydir

HALF_LINES = memorydir.MAX_INDEX_LINES // 2
HALF_CHARS = memorydir.MAX_INDEX_CHARS // 2
SUBSET_FILE = "index_subset.json"
RESULTS = 5
SNIPPET_CHARS = 300
MORE_LINE = "- ({n} more saved: search_memory(query) finds them by their words)"


def _file(root: str, scope: str):
    return memorydir._base(root, scope) / SUBSET_FILE


def _lines_fit(lines: list) -> bool:
    return len(lines) <= HALF_LINES and len("\n".join(lines)) <= HALF_CHARS


def long(entries: list) -> bool:
    """Whether a tier's index lines pass half its limit, so search turns on."""
    return not _lines_fit(["# Memory"] + list(entries))


def _metas(root: str, scope: str) -> list:
    """The memories of this tier with their files' fields, but one changed outside MinniCode."""
    from minni_code.memory import signing

    has_key = signing.key() is not None
    return [
        m for m in memorydir.list_memories(root, scope) if not memorydir.changed_outside(m, has_key)
    ]


def _digest(names: list) -> str:
    return hashlib.sha256("\n".join(sorted(names)).encode("utf-8")).hexdigest()[:24]


def _choose(root: str, scope: str, metas: list, lines: dict) -> list:
    """The subset's names, in the order the index lists them."""
    from minni_code.memory import lifecycle, usage

    use = usage.read(root, scope)

    def recalls(name):
        u = use.of(name)
        return u.recalls if u else 0

    def saved(meta):
        return str(meta.get("saved") or "")

    always = [m["name"] for m in metas if lifecycle.says_you(m) or m.get("keep") == "yes"]
    rest = [m for m in metas if m["name"] not in always]
    rest.sort(key=lambda m: (-recalls(m["name"]), -_day(saved(m)), m["name"]))
    picked = ["# Memory"]
    chosen = set()
    for name in always + [m["name"] for m in rest]:
        candidate = picked + [lines[name]]
        # One line is kept free for the "N more" line.
        if not _lines_fit(candidate + ["- more"]):
            if name in always:
                continue  # the person's own never push out each other's room; the rest wait
            break
        picked = candidate
        chosen.add(name)
    order = [m["name"] for m in metas]
    return [n for n in order if n in chosen]


def _day(saved: str) -> int:
    digits = "".join(ch for ch in saved[:10] if ch.isdigit())
    return int(digits) if digits else 0


def subset(root: str, scope: str, entries: list) -> Optional[list]:
    """The index lines to send when the tier is long, with the "N more" line last; None when it
    is not long (the whole index goes). Read from disk while the set of memories is the same."""
    if not long(entries):
        return None
    metas = _metas(root, scope)
    lines = {}
    for line in entries:
        name = line[2:].split(":", 1)[0]
        lines[name] = line
    metas = [m for m in metas if m["name"] in lines]
    digest = _digest(list(lines))
    names = _saved_subset(root, scope, digest, lines)
    if names is None:
        names = _choose(root, scope, metas, lines)
        try:
            path = _file(root, scope)
            path.parent.mkdir(parents=True, exist_ok=True)
            atomic.write_text(path, json.dumps({"digest": digest, "names": names}))
        except OSError:
            pass  # chosen again next time; the prompt is the same either way
    kept = [lines[n] for n in names if n in lines]
    more = len(lines) - len(kept)
    return kept + ([MORE_LINE.format(n=more)] if more else [])


def _saved_subset(root: str, scope: str, digest: str, lines: dict) -> Optional[list]:
    try:
        data = json.loads(_file(root, scope).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or data.get("digest") != digest:
        return None
    names = data.get("names")
    if not isinstance(names, list) or not all(isinstance(n, str) and n in lines for n in names):
        return None
    return names


# --- search_memory --------------------------------------------------------------------------


def _sections(root: str) -> list:
    from minni_code.help.search import Section

    out = []
    for scope in memorydir.SCOPES:
        for meta in _metas(root, scope):
            path = memorydir.on_demand_dir(root, scope) / f"{meta['name']}.md"
            try:
                _, text = memorydir.parse_memory_file(
                    path.read_text(encoding="utf-8", errors="replace")
                )
            except Exception:  # noqa: BLE001 - one unreadable file never stops a search
                text = ""
            triggers = meta.get("triggers") or ""
            if isinstance(triggers, (list, tuple)):
                triggers = " ".join(str(t) for t in triggers)
            title = f"{meta['name'].replace('-', ' ')} {meta.get('description', '')}"
            out.append(Section(f"{scope}/{meta['name']}", title, scope, str(triggers), text))
    return out


def search(root: str, query: str, limit: int = RESULTS) -> list:
    """[(scope, name, description, text)] best first, for the tool and the tests."""
    from minni_code.help import search as bm25

    sections = _sections(root)
    if not sections:
        return []
    index = bm25.build(sections)
    found = bm25.score(query, index)[:limit]
    out = []
    for _score, section in found:
        scope, name = section.id.split("/", 1)
        description = section.title[len(name) :].strip()
        out.append((scope, name, description, section.text))
    return out


def search_memory(root: str, query: str) -> str:
    """The tool: the best memories for the query, each a name, its line and the start of its
    text, on two lines a memory cannot add to; what the model wrote is said to be the model's.
    A hit counts as use for upkeep (usage.recalled)."""
    from minni_code.memory import lifecycle, usage
    from minni_code.tools.fs import ToolError, assert_allowed_root

    assert_allowed_root(root)
    query = str(query or "").strip()
    if not query:
        raise ToolError("search_memory needs a query: the words to look for.")
    hits = search(root, query)
    if not hits:
        return "No saved memory matches. recall_memory(name) reads one by its name."
    lines = []
    metas = {(s, m["name"]): m for s in memorydir.SCOPES for m in _metas(root, s)}
    for scope, name, description, text in hits:
        usage.recalled(root, name, scope)
        meta = metas.get((scope, name), {})
        snippet = " ".join(text.split())
        if len(snippet) > SNIPPET_CHARS:
            snippet = snippet[:SNIPPET_CHARS].rstrip() + "..."
        tier = " (applies in every project)" if scope == "user" else ""
        if lifecycle.asked_for(meta):
            description, snippet = f"{description} (the user's words)", f"(the model's) {snippet}"
        elif lifecycle.whose(meta) is lifecycle.Whose.MODEL or lifecycle.unasked(meta):
            tier += " (the model wrote it, not the user)"
        lines.append(f"- {name}{tier}: {description}\n  {snippet}")
    return "\n".join(lines) + "\nrecall_memory(name) reads one in full."
