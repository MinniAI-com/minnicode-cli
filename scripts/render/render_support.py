"""Render the support runbook's known messages (docs/SUPPORT.md) into
src/minni_code/_generated/support_index.py.

`minnicode diagnose` matches the user's event log against the runbook, but the docs are
not shipped. This renders what it needs into the package so
the two are never typed twice.

An entry is indexed when its `### ` heading quotes a message: each quoted part becomes a
pattern, the runbook's placeholders (`…`, `...`, `<model>`, X, N, PROVIDER, OTHER, PORT, MODEL)
become wildcards, and a quoted part followed by `:` is a label ("/mcp import": "...") and is
skipped. Its Cause and Fix bullets come along. A pattern with fewer than MIN_LITERAL characters
of real text is dropped: it would match too much.

Each entry gets a stable `id` (a report to Minni names the entries it matched, reports.py): the
heading's words as a slug of at most MAX_ID characters, and a longer slug cut at a word and ended
with the first six hex digits of the heading's SHA-1. It depends on the heading alone, so an
entry's id changes only when its heading does. Two entries whose ids would be the same (the same
words in two sections) each take the hashed form of their section and heading instead: the one
case where adding an entry changes another's id.

Usage: python scripts/render/render_support.py  rewrite it
       python scripts/render/render_support.py --check   exit 1 if it is stale
"""

from __future__ import annotations

import hashlib
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

GENERATED = ROOT / "src" / "minni_code" / "_generated"
RUNBOOKS = {
    "support_index.py": ROOT / "docs" / "SUPPORT.md",
}
MIN_LITERAL = 10
PLACEHOLDER = re.compile(r"…|\.\.\.|<[^>]+>|\b(?:X|N|PROVIDER|OTHER|PORT|MODEL)\b")
_SECTION = re.compile(r"^## (\d+)\. (.+)$")
_BULLET = re.compile(r"^- \*\*([A-Za-z ]+):\*\*\s*(.*)$")

HEADER = '''"""The support runbook's known messages, for `minnicode diagnose` (diagnose.py).

GENERATED from docs/{doc} by scripts/render/render_support.py; never edit by hand. Change the
runbook, then run: python scripts/render/render_support.py
"""

# ruff: noqa: E501

'''


def quoted_parts(heading: str) -> list:
    """The quoted parts of a heading, skipping a quoted label followed by `:`."""
    parts = heading.split('"')
    out = []
    for i in range(1, len(parts) - 1, 2):
        after = parts[i + 1] if i + 1 < len(parts) else ""
        if after.lstrip().startswith(":") and not after.strip(" :"):
            continue  # "label": "message"
        if after.startswith(":"):
            continue
        out.append(parts[i])
    return out


def pattern_for(text: str):
    """A case-insensitive regex for one quoted message, or None when too little is literal."""
    pieces = [p for p in PLACEHOLDER.split(text.strip())]
    literal = "".join(p.strip() for p in pieces)
    if len(literal) < MIN_LITERAL:
        return None
    escaped = []
    for piece in pieces:
        piece = piece.strip()
        if piece:
            escaped.append(r"\s+".join(re.escape(word) for word in piece.split()))
    return ".*?".join(escaped)


def _clean(text: str) -> str:
    return " ".join(text.split())


MAX_ID = 40
_HASHED = 33  # the slug's part of a hashed id: 33 + "-" + 6 hex digits = MAX_ID


def _hashed(slug: str, text: str) -> str:
    head = slug[:_HASHED]
    if len(slug) > _HASHED and "-" in head:
        head = head[: head.rindex("-")]
    digest = hashlib.sha1(text.encode("utf-8")).hexdigest()[:6]
    return f"{head.strip('-') or 'entry'}-{digest}"


def entry_id(heading: str) -> str:
    """The stable id of a runbook entry: from its heading alone (module docstring)."""
    slug = "-".join(re.findall(r"[a-z0-9]+", heading.lower()))
    if slug and len(slug) <= MAX_ID:
        return slug
    return _hashed(slug, heading)


def _give_ids(entries: list) -> None:
    ids = [entry_id(e["heading"]) for e in entries]
    for entry, plain in zip(entries, ids, strict=True):
        taken = ids.count(plain) > 1
        entry["id"] = _hashed(plain, entry["section"] + "\n" + entry["heading"]) if taken else plain


def parse_all(*runbooks: str) -> list:
    """One list of entries per runbook. The ids are given over all of them together, so the same
    words in two files still get two ids, and moving an entry between files keeps its id."""
    parsed = [_entries(text) for text in runbooks]
    _give_ids([entry for entries in parsed for entry in entries])
    return parsed


def parse(runbook: str) -> list:
    return parse_all(runbook)[0]


def _entries(runbook: str) -> list:
    entries = []
    section = ""
    current = None
    label = None
    for line in runbook.splitlines():
        found = _SECTION.match(line)
        if found:
            section = f"{found.group(1)}. {found.group(2).strip()}"
            current = label = None
            continue
        if line.startswith("## ") or line.strip() == "---":
            current = label = None
            continue
        if line.startswith("### "):
            heading = line[4:].strip()
            patterns = [p for p in (pattern_for(q) for q in quoted_parts(heading)) if p]
            current = None
            label = None
            if section and patterns:
                current = {
                    "section": section,
                    "heading": heading,
                    "patterns": tuple(patterns),
                    "cause": "",
                    "fix": "",
                }
                entries.append(current)
            continue
        if current is None:
            continue
        bullet = _BULLET.match(line)
        if bullet:
            name = bullet.group(1).strip().lower()
            label = name if name in ("cause", "fix") else None
            if label:
                current[label] = bullet.group(2)
            continue
        if label and line.startswith("  ") and line.strip():
            current[label] += " " + line.strip()
        elif not line.strip():
            continue
        else:
            label = None
    for entry in entries:
        entry["cause"] = _clean(entry["cause"])
        entry["fix"] = _clean(entry["fix"])
    return entries


def render() -> dict:
    """The text of each generated file, by its name."""
    import black

    here = {name: doc for name, doc in RUNBOOKS.items() if doc.is_file()}
    found = parse_all(*(doc.read_text(encoding="utf-8") for doc in here.values()))
    mode = black.Mode(line_length=100, magic_trailing_comma=True)
    return {
        name: black.format_str(
            HEADER.replace("{doc}", doc.name) + "ENTRIES = " + repr(tuple(entries)) + "\n",
            mode=mode,
        )
        for (name, doc), entries in zip(here.items(), found, strict=True)
        if target_of(name).parent.is_dir()
    }


def target_of(name: str) -> Path:
    return GENERATED / name


def main(argv: list) -> int:
    stale = 0
    for name, text in render().items():
        target = target_of(name)
        shown = target.relative_to(ROOT)
        if "--check" not in argv:
            target.write_text(text, encoding="utf-8", newline="\n")
            entries = parse(RUNBOOKS[name].read_text(encoding="utf-8"))
            print(f"Wrote {shown}: {len(entries)} runbook entries.")
            for e in entries:
                if re.search(r"\bcustomer", e["fix"] + e["cause"], re.I):
                    print(f"  speaks of 'the customer', reword for the user: {e['heading'][:90]}")
        elif target.exists() and target.read_text(encoding="utf-8") == text:
            print(f"{shown} is up to date.")
        else:
            print(f"{shown} is stale: run python scripts/render/render_support.py")
            stale = 1
    return stale


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
