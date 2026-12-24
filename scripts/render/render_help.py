"""Render MinniCode's user docs into the help `minnicode_help` searches,
src/minni_code/_generated/help_index.py: README.md, docs/GUIDE.md and docs/SUPPORT.md.

The docs are not shipped, so, like scripts/render/render_support.py, this renders what the help
needs into the package. The docs are
split into sections by heading; a long section is cut into parts at blank lines, so a search
answer is the part that matters.

What is left out, by rule, because it is for MinniCode's developers and not its users:

1. A section named in DEVELOPER_SECTIONS, with everything under it; a doc's "# " title there
   drops only the doc's preamble.
2. A fenced block of program code (its fence names a programming language), or a diagram drawn
   with box characters.
3. In the rest, a reference into the source: a backticked path into the repository's code
   (src/minni_code/, tests/, scripts/ ...), a source file (.py, .ts, .tsx ...), a test
   name (test_...) or a name in one of MinniCode's own modules (host.desktop_host; a git or
   editor setting such as core.hooksPath or minnicode.enginePath is not one). A parenthesis
   holding one is dropped whole, as "(`tests/safety/test_keys.py`)" says nothing to a
   user, with the line break before it when punctuation follows; a sentence of prose still
   holding two is about the code and is dropped whole; elsewhere the reference becomes
   CODE_WORDS, so the sentence still reads.

Usage: python scripts/render/render_help.py           rewrite it
       python scripts/render/render_help.py --check   exit 1 if it is stale
"""

from __future__ import annotations

import ast
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

GENERATED = ROOT / "src" / "minni_code" / "_generated"
# The file each product's help is rendered into, and the docs it holds.
PRODUCTS = {
    "help_index.py": (
        ("README.md", "README"),
        ("docs/GUIDE.md", "Guide"),
        ("docs/SUPPORT.md", "Support runbook"),
    ),
}
DEVELOPER_SECTIONS = {
    "README.md": {"Read more", "Contributing", "License"},
    # The guide's preamble is its table of contents.
    "docs/GUIDE.md": {"The MinniCode guide", "Running from source (developers)"},
    # The runbook's preamble is for the person answering a support request.
    "docs/SUPPORT.md": {"MinniCode support runbook"},
}
PART_CHARS = 2400
CODE_WORDS = "MinniCode's code"
CODE_LANGUAGES = {"python", "py", "ts", "tsx", "typescript", "js", "javascript", "mjs"}
_HEADING = re.compile(r"^(#{1,4}) (.+?)\s*$")
_FILE_EXTS = {
    "json",
    "jsonl",
    "md",
    "txt",
    "env",
    "exe",
    "log",
    "toml",
    "yml",
    "yaml",
    "sh",
    "ps1",
    "cmd",
    "bat",
    "ico",
    "zip",
    "whl",
    "sha256",
    "local",
    "com",
    "ai",
    "bak",
    "lock",
    "html",
    "css",
    "png",
    "svg",
    "ini",
    "cfg",
    "csv",
    "pdf",
    "xml",
    "db",
    "dmg",
    "app",
}
# Only the repository's own code folders: `memory/`, `fleet/<id>` and `desktop/logs` are things a
# user sees, and a source file elsewhere is caught by its extension.
_CODE_DIRS = (
    "src/minni_code/",
    "tests/",
    "scripts/",
    ".github/",
)
_SOURCE_FILE = re.compile(r"\.(?:py|ts|tsx|mjs|js|iss)\b")
_TEST_NAME = re.compile(r"\btest_\w+")
_MODULE_ATTR = re.compile(r"^([a-z_][a-z0-9_]*)\.([A-Za-z_][A-Za-z0-9_]*)(?:\(.*\))?$")
_CAMEL = re.compile(r"[a-z][A-Z]")  # http.extraHeader is git's, never a Python name
_TICKED = re.compile(r"`[^`\n]+`")
_BOX = re.compile(f"[{chr(0x2500)}-{chr(0x257F)}]")  # the box-drawing block
# A parenthesis, with the spaces around it and at most one line break before it.
_PAREN = re.compile(r"[ \t]*\n?[ \t]*\([^()]*\)[ \t]*")
_SENTENCE_END = re.compile(r"(?<=[.!?])(\s+)(?=[A-Z*`])")
_PACKAGE = ROOT / "src"  # every package of ours
_MODULES = frozenset(
    p.stem if p.is_file() else p.name
    for p in _PACKAGE.rglob("*")
    if (p.suffix == ".py" or p.is_dir()) and not p.name.startswith("__")
)


def _folder_names() -> dict:
    """For each name that is only a folder of the package (core, server ...): the modules in it
    and the names its __init__ defines. `core.config` is MinniCode's; `core.autocrlf` is git's
    setting and `server.tool` an MCP tool's name, which a user reads and types."""
    files = {p.stem for p in _PACKAGE.rglob("*.py")}
    found: dict = {}
    for folder in _PACKAGE.rglob("*"):
        if not folder.is_dir() or folder.name.startswith("__") or folder.name in files:
            continue
        names = {p.stem if p.is_file() else p.name for p in folder.iterdir()}
        init = folder / "__init__.py"
        if init.is_file():
            for node in ast.parse(init.read_text(encoding="utf-8")).body:
                if isinstance(node, (ast.FunctionDef, ast.ClassDef)):
                    names.add(node.name)
                elif isinstance(node, ast.Assign):
                    names |= {t.id for t in node.targets if isinstance(t, ast.Name)}
        found.setdefault(folder.name, set()).update(names)
    return found


_FOLDERS = _folder_names()

HEADER = '''"""MinniCode's user docs, split for `minnicode_help` (help/search.py).

GENERATED from {docs} by
scripts/render/render_help.py; never edit by hand. Change the docs, then run:
python scripts/render/render_help.py
"""

# ruff: noqa: E501

'''


def developer_ref(code: str) -> bool:
    """Whether a backticked span names MinniCode's source rather than something a user types."""
    code = code.strip("`").strip()
    if code.startswith(_CODE_DIRS) or _TEST_NAME.search(code) or _SOURCE_FILE.search(code):
        return True
    found = _MODULE_ATTR.match(code)
    return (
        bool(found)
        and found.group(1) in _MODULES
        and found.group(2) in _FOLDERS.get(found.group(1), (found.group(2),))
        and found.group(2).lower() not in _FILE_EXTS
        and not _CAMEL.search(found.group(2))
    )


def _refs(text: str) -> int:
    return sum(developer_ref(s) for s in _TICKED.findall(text))


def _without_code_sentences(paragraph: str) -> str:
    """Rule 3's sentence part, for prose only: a table row keeps its cells."""
    if any(line.lstrip().startswith("|") for line in paragraph.splitlines()):
        return paragraph
    pieces = _SENTENCE_END.split(paragraph)
    sentences, breaks = pieces[0::2], [*pieces[1::2], ""]
    kept = [s + b for s, b in zip(sentences, breaks, strict=True) if _refs(s) < 2]
    if kept and _refs(sentences[-1]) >= 2:
        kept[-1] = kept[-1].rstrip()
    return "".join(kept)


def _without_refs(text: str) -> str:
    def paren(m: re.Match) -> str:
        if not _refs(m.group()):
            return m.group()
        # Before punctuation the break goes too, or the sentence ends on a line of its own.
        if text[m.end() : m.end() + 1] in tuple(",.;:"):
            return ""
        return "\n" if "\n" in m.group()[: m.group().index("(")] else " "

    text = _PAREN.sub(paren, text)
    text = "\n\n".join(_without_code_sentences(p) for p in text.split("\n\n"))
    text = _TICKED.sub(lambda m: CODE_WORDS if developer_ref(m.group()) else m.group(), text)
    text = re.sub(r"[ \t]{2,}", " ", text)
    text = re.sub(r"[ \t]+([,.;:])", r"\1", text)
    text = re.sub(r"\(\s*\)", "", text)
    return re.sub(r"[ \t]+$", "", text, flags=re.M)


def _blocks(lines: list) -> list:
    """(is a fenced block, its lines) in order; a fenced block keeps its fence lines."""
    found, current, fence = [], [], None
    for line in lines:
        stripped = line.lstrip()
        if fence is None and stripped.startswith("```"):
            found.append((False, current))
            current = [line]
            fence = stripped[: len(stripped) - len(stripped.lstrip("`"))]
        elif fence is not None:
            current.append(line)
            if stripped.startswith(fence) and not stripped.strip("`"):
                found.append((True, current))
                current, fence = [], None
        else:
            current.append(line)
    found.append((fence is not None, current))
    return found


def _kept_block(block: list) -> bool:
    """Rule 2: a fenced block is kept unless it is program code, or a diagram drawn with box
    characters (noise to search and to a model, and a run of one box character reads as a
    loop to MinniCode's own collapse check when a tool writes this file)."""
    language = block[0].strip().strip("`").strip().lower()
    return language not in CODE_LANGUAGES and not _BOX.search("\n".join(block))


def _clean_body(lines: list) -> str:
    """The section's text with the developer-only parts (rules 2 and 3) left out."""
    out = []
    for fenced, block in _blocks(lines):
        if not fenced:
            out.append(_without_refs("\n".join(block)))
        elif _kept_block(block):
            out.append("\n".join(block))
    text = "\n".join(out)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _split_sections(text: str) -> list:
    """(heading path, title, body lines) per heading outside a fenced block."""
    sections, stack, lines, title, fence = [], [], [], "", False
    for line in text.splitlines():
        if line.lstrip().startswith("```"):
            fence = not fence
        found = None if fence else _HEADING.match(line)
        if found is None:
            lines.append(line)
            continue
        if title:
            sections.append((list(stack), title, lines))
        depth, title = len(found.group(1)), found.group(2)
        stack = [s for s in stack if s[0] < depth] + [(depth, title)]
        lines = []
    if title:
        sections.append((list(stack), title, lines))
    return sections


def _parts(body: str) -> list:
    """The body in pieces of at most PART_CHARS, cut at blank lines (or lines, for one long
    paragraph), never inside a fenced block's lines unless a block alone is too long."""
    if len(body) <= PART_CHARS:
        return [body]
    blocks, current, fence = [], [], False
    for line in body.split("\n"):
        if line.lstrip().startswith("```"):
            fence = not fence
        if not line.strip() and not fence and current:
            blocks.append("\n".join(current))
            current = []
            continue
        current.append(line)
    if current:
        blocks.append("\n".join(current))
    pieces = []
    for block in blocks:
        while len(block) > PART_CHARS:
            cut = block.rfind("\n", 0, PART_CHARS)
            cut = cut if cut > 0 else PART_CHARS
            pieces.append(block[:cut])
            block = block[cut:].lstrip("\n")
        pieces.append(block)
    parts, current = [], ""
    for piece in pieces:
        if current and len(current) + 2 + len(piece) > PART_CHARS:
            parts.append(current)
            current = piece
        else:
            current = f"{current}\n\n{piece}" if current else piece
    if current:
        parts.append(current)
    return parts


def _slug(text: str, most: int = 60) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:most].rstrip("-") or "section"


def parse(source: str, label: str, text: str) -> list:
    """(id, title, source, path, text) per section, or per part of a long one."""
    dropped = DEVELOPER_SECTIONS.get(source, set())
    found, ids = [], set()
    for stack, title, lines in _split_sections(text):
        # A "# " title names the whole doc: listing it drops its preamble, not the doc.
        if title in dropped or any(name in dropped for depth, name in stack if depth > 1):
            continue
        body = _clean_body(lines)
        if not body:
            continue
        clean_title = _without_refs(title).strip()
        path = " > ".join([label] + [_without_refs(name).strip() for _, name in stack[:-1]])
        parts = _parts(body)
        for n, part in enumerate(parts, 1):
            shown = clean_title if len(parts) == 1 else f"{clean_title} (part {n} of {len(parts)})"
            base = f"{_slug(label, 20)}/{_slug(clean_title)}"
            sid = base if len(parts) == 1 else f"{base}/{n}"
            k = 2
            while sid in ids:
                sid, k = f"{base}-{k}", k + 1
            ids.add(sid)
            found.append((sid, shown, source, path, part))
    return found


def sections(name: str) -> list:
    found = []
    for source, label in PRODUCTS[name]:
        found += parse(source, label, (ROOT / source).read_text(encoding="utf-8"))
    return found


def target_of(name: str) -> Path:
    return GENERATED / name


def products() -> list:
    return [name for name in PRODUCTS if target_of(name).parent.is_dir()]


def render(name: str) -> str:
    import black

    docs = " and ".join(source for source, _ in PRODUCTS[name])
    body = HEADER.replace("{docs}", docs) + "SECTIONS = " + repr(tuple(sections(name))) + "\n"
    return black.format_str(body, mode=black.Mode(line_length=100, magic_trailing_comma=True))


def main(argv: list) -> int:
    stale = 0
    for name in products():
        target, text = target_of(name), render(name)
        shown = target.relative_to(ROOT)
        if "--check" not in argv:
            target.write_text(text, encoding="utf-8", newline="\n")
            print(f"Wrote {shown}: {len(sections(name))} sections.")
        elif target.exists() and target.read_text(encoding="utf-8") == text:
            print(f"{shown} is up to date.")
        else:
            print(f"{shown} is stale: run python scripts/render/render_help.py")
            stale = 1
    return stale


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
