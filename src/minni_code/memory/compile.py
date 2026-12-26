"""
The MinniMemory interface applied to the project folder:
split MINNI.md into a stable core plus OnDemandMemory modules under .minnicode/, write it with
a verbatim archive first, keep a hash manifest, and audit the result. Pure functions over text
plus a small writer: no model call, no network. Rule ids (O4, O7, O8, O11, O12, MM001 to
MM010) are the frozen MinniMemory interface's.
"""

from __future__ import annotations

import hashlib
import json
import os
import posixpath
import re
import time
from collections import Counter
from dataclasses import dataclass, field

from minni_code.core import atomic
from minni_code.memory.project import local_memory_file
from minni_code.tools import fs
from minni_code.tools.fs import ToolError

STUB_MARKER = "<!-- minnimemory:stub v1 -->"
LIST_START = "<!-- minnimemory:ondemand-list -->"
LIST_END = "<!-- /minnimemory:ondemand-list -->"

_MARKER_LINE = re.compile(r"^<!-- /?minnimemory:[\w-]+(?: v\d+)? -->\r?\n?", re.MULTILINE)


def strip_markers(text: str) -> str:
    """The minnimemory marker lines fence generated regions for the compiler and the audit;
    the model has no use for them."""
    return _MARKER_LINE.sub("", text).strip()


def tokens(text: str) -> int:
    """Characters divided by four, rounded up: the count MinniCode's budget tests use. The
    engine's approx-v2 counts differently, so numbers are compared only within MinniCode."""
    return (len(text) + 3) // 4


# --- words (O4) -----------------------------------------------------------------------

STOPWORDS = frozenset(
    """a an and are as at be but by can do does for from has have how if in into is it its
    just more most must no not of on one only or other our out over same should so some such
    than that the them then there these they this to too up use used uses using via was we
    what when where which while who why will with you your all any also each never""".split()
)
_SUFFIXES = ("ments", "ment", "ings", "ing", "ions", "ion", "ers", "er", "ed", "s")
_WORD = re.compile(r"[a-z0-9][a-z0-9_-]*")


def stem(word: str) -> str:
    """O4's suffix stripping, small on purpose: deploy, deploys and deployment are one term."""
    if word.endswith("ies") and len(word) > 4:
        return word[:-3] + "y"
    for suffix in _SUFFIXES:
        if word.endswith(suffix) and len(word) - len(suffix) >= 3:
            word = word[: -len(suffix)]
            break
    # move, moved and moving: a final e goes too, so every form meets at "mov".
    if word.endswith("e") and len(word) >= 4:
        word = word[:-1]
    return word


def terms(text: str) -> list[str]:
    """Lower-cased words in order, stopwords and words under three letters dropped."""
    return [w for w in _WORD.findall(text.lower()) if len(w) > 2 and w not in STOPWORDS]


# --- parsing --------------------------------------------------------------------------

_HEADING = re.compile(r"^(#{1,2}) +(.+?)[ \t#]*\r?$")
_H3 = re.compile(r"^### +\S")
_FENCE = re.compile(r"^\s*(```|~~~)")


@dataclass
class Section:
    title: str  # the heading's text; "" for a chunk with no heading
    text: str  # verbatim, heading line included

    @property
    def body(self) -> str:
        return self.text.split("\n", 1)[1] if "\n" in self.text else ""


@dataclass
class Parsed:
    frontmatter: str
    title: str
    preamble: str
    sections: list[Section] = field(default_factory=list)


def split_frontmatter(text: str) -> tuple[str, str]:
    """(frontmatter including its closing line, the rest); ("", text) when there is none."""
    if text.startswith("---\n") or text.startswith("---\r\n"):
        end = re.search(r"\r?\n---\r?\n", text[3:])
        if end:
            cut = 3 + end.end()
            return text[:cut], text[cut:]
    return "", text


def is_stub_text(text: str) -> bool:
    """A file is split only when the stub marker is its first line, after an optional BOM and
    optional frontmatter; a file that merely mentions the marker is not."""
    _frontmatter, rest = split_frontmatter(text.removeprefix("\ufeff"))
    return rest.split("\n", 1)[0].rstrip("\r") == STUB_MARKER


def parse(text: str) -> Parsed:
    """Split a memory file at its H1 and H2 headings, outside code fences. The first H1 is the
    title. Lossless: frontmatter + title + preamble + every section's text == text."""
    frontmatter, rest = split_frontmatter(text)
    lines = rest.splitlines(keepends=True)
    start = 0
    while start < len(lines) and not lines[start].strip():
        start += 1
    title = ""
    if start < len(lines) and lines[start].startswith("# "):
        title, lines = "".join(lines[: start + 1]), lines[start + 1 :]
    # Lines are collected in lists and joined once: += on a string attribute copies the whole
    # string every time, which made a 40,000-line file take seconds.
    preamble: list[str] = []
    sections: list[tuple[str, list[str]]] = []
    in_fence = False
    for line in lines:
        if _FENCE.match(line):
            in_fence = not in_fence
        heading = None if in_fence else _HEADING.match(line)
        if heading:
            sections.append((heading.group(2).strip(), [line]))
        elif not sections:
            preamble.append(line)
        else:
            sections[-1][1].append(line)
    return Parsed(
        frontmatter,
        title,
        "".join(preamble),
        [Section(name, "".join(parts)) for name, parts in sections],
    )


# --- volatility (O8) ------------------------------------------------------------------

STATUS_HEADINGS = (
    "status",
    "current state",
    "changelog",
    "roadmap",
    "open items",
    "next steps",
    "known issues",
    "in progress",
    "backlog",
    "session log",
    "to-dos",
    "wip",
    "progress log",
    "current work",
    "current focus",
    "current sprint",
    "current plan",
)
_CODE_SPAN = re.compile(r"`[^`\n]*`")
_URL = re.compile(r"https?://\S+|\]\([^)]*\)")
_DATE = re.compile(r"\b(?:19|20)\d{2}-\d{2}-\d{2}\b")
_DATED_ITEM = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+(?:\[[ xX]\]\s+)?\**(?:19|20)\d{2}-\d{2}-\d{2}")
_STRONG = re.compile(
    r"\bas of (?:19|20)\d{2}\b|\bin progress\b|\bblocked on\b|\bstill open\b", re.I
)
_WEAK = re.compile(r"\b(?:currently|pending|todo|roadmap)\b", re.I)
_CHECKBOX = re.compile(r"^\s*[-*+]\s+\[[ xX]\]")
_VERSION = re.compile(r"\bv?\d+\.\d+\.\d+\b")


def _norm_title(title: str) -> str:
    return re.sub(r"[^a-z0-9 -]+", "", title.lower()).strip()


def is_status_heading(title: str) -> bool:
    t = _norm_title(title)
    return any(t == h or t.startswith(h + " ") for h in STATUS_HEADINGS)


def volatility(title: str, body: str) -> float:
    """O8's evidence score. A section is volatile at 2 or more. Inline code spans and URLs are
    removed from a line before matching."""
    score = 2.0 if title and is_status_heading(title) else 0.0
    checkboxes = 0.0
    for raw in body.splitlines():
        line = _URL.sub("", _CODE_SPAN.sub("", raw))
        dated = bool(_DATED_ITEM.match(line))
        score += 1 if dated else 0
        score += 0.5 * (len(_DATE.findall(line)) - (1 if dated else 0))
        score += len(_STRONG.findall(line))
        score += 0.5 * len(_WEAK.findall(line))
        score += 0.25 * len(_VERSION.findall(line))
        if _CHECKBOX.match(line):
            checkboxes += 0.25
    return score + min(checkboxes, 1.0)


def is_status_line(line: str) -> bool:
    """O9 item 4 for one line: a date or a status word sends it to a long-term file."""
    text = _URL.sub("", _CODE_SPAN.sub("", line))
    return bool(_DATE.search(text) or _STRONG.search(text) or _WEAK.search(text))


# --- layout ---------------------------------------------------------------------------

MODULE_DIR = ".minnicode/OnDemandMemory"
LOCAL_MODULE_DIR = ".minnicode/OnDemandMemory/local"
MANIFEST = ".minnicode/manifest.json"
LOCAL_MANIFEST = ".minnicode/local-manifest.json"
ARCHIVE_DIR = ".minnicode/archive"
DEFAULT_BUDGET = 3_000  # decision 3: the project core budget, project_memory_budget in config
ROUTING_MIN_TOKENS = 400
GRANULARITY_TOKENS = 800
HOOK_CAP = 120
LIST_HEADER = '# OnDemandMemory (recall_memory("<name>") opens one)'


@dataclass(frozen=True)
class Layout:
    source: str  # root-relative memory file: MINNI.md or MINNI.local.md
    module_dir: str
    manifest: str

    @property
    def readme(self) -> str:
        return f"{self.module_dir}/README.md"


def layouts(memory_file: str) -> tuple[Layout, Layout]:
    """The committed layout, then the local one (git-excluded, its own list and manifest)."""
    return (
        Layout(memory_file, MODULE_DIR, MANIFEST),
        Layout(local_memory_file(memory_file), LOCAL_MODULE_DIR, LOCAL_MANIFEST),
    )


# --- placement (O12 and the template table) ---------------------------------------------

# MinniCode wrote this shape (project.project_template), so its headings are placed by a fixed
# table; None is core. O12 governs every other heading.
TEMPLATE_PLACES = {
    "overview": None,
    "commands": None,
    "layout": None,
    "conventions": None,
    "gotchas": "gotchas",
    "active context": "active-context",
    "notes": "notes",
}
# The template's own status headings: volatile whenever they hold anything.
TEMPLATE_STATUS = frozenset({"active context", "notes"})
INVARIANT_WORDS = (
    "identity",
    "overview",
    "about",
    "purpose",
    "mission",
    "principles",
    "conventions",
    "rules",
    "constraints",
    "boundaries",
    "guardrails",
    "guidelines",
    "style",
    "tone",
    "standards",
    "policy",
    "invariants",
    "philosophy",
    "decisions",
)
_INVARIANT_STEMS = frozenset(stem(w) for w in INVARIANT_WORDS)


def section_score(section: Section) -> float:
    score = volatility(section.title, section.body)
    if section.title.lower() in TEMPLATE_STATUS and section.body.strip():
        score += 2
    return score


def names_invariant(title: str) -> bool:
    return any(stem(w) in _INVARIANT_STEMS for w in _WORD.findall(title.lower()))


def module_slug(title: str) -> str:
    """A recall_memory name: lowercase letters, digits and hyphens, at most 48 characters."""
    slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:48].strip("-")
    return slug or "section"


# README.md is the layout's module list and local/ the local layout's folder: a section titled
# README must never become README.md (on a case-insensitive disk it would overwrite the list).
RESERVED_MODULE_NAMES = frozenset({"readme", "local"})


_PROTECTED_TRIES = 100  # a protected_paths glob over the whole folder is never escaped


def _unique_name(name: str, taken: set[str], module_dir: str = MODULE_DIR) -> str:
    """`name`, or `name-1`, `name-2`... when it is reserved or already in `taken` (compared in
    lower case, as a case-insensitive disk would), when `<name>.md` looks like a secrets file
    (the agent could never read or stage it), or when the project's protected_paths cover it.
    Adds the result to `taken`."""
    base = module_slug(name)
    candidate, n = base, 0

    def unusable(c: str) -> bool:
        return (
            c in RESERVED_MODULE_NAMES
            or c in taken
            or fs.is_secret_path(f"{c}.md")
            or (n < _PROTECTED_TRIES and fs.is_protected_path(f"{module_dir}/{c}.md"))
        )

    while unusable(candidate):
        n += 1
        suffix = f"-{n}"
        candidate = base[: 48 - len(suffix)].rstrip("-") + suffix
    taken.add(candidate)
    return candidate


def _place(section: Section) -> tuple[str | None, str, bool]:
    """(module name or None for core, why, fixed). A fixed module is never merged. A template
    heading is placed by TEMPLATE_PLACES in any file (one extra heading does not make /init's
    template a stranger); O12 governs every other heading."""
    score = section_score(section)
    if section.title.lower() in TEMPLATE_PLACES:
        target = TEMPLATE_PLACES[section.title.lower()]
        if target is not None:
            return target, f"template: {section.title}", True
        if score >= 2:
            return module_slug(section.title), f"template core, but volatile (O8 {score:g})", False
        return None, "template core", False
    if names_invariant(section.title) and score < 2:
        return None, "invariant heading, stable", False
    if names_invariant(section.title):
        return module_slug(section.title), f"volatile (O8 {score:g})", False
    return module_slug(section.title), "task-specific (O12)", False


def _paragraphs(text: str) -> list[str]:
    """Blank-line separated chunks, each keeping its trailing blank lines, so they join back
    to `text` exactly. A code fence is never cut: chunks merge until it closes."""
    chunks: list[list[str]] = []  # joined once at the end: no repeated string copies
    open_fence = False
    for chunk in re.findall(r".*?(?:\n[ \t]*\r?\n+|\Z)", text, re.S):
        if not chunk:
            continue
        if open_fence:
            chunks[-1].append(chunk)
        else:
            chunks.append([chunk])
        for line in chunk.splitlines():
            if _FENCE.match(line):
                open_fence = not open_fence
    return ["".join(parts) for parts in chunks]


def _h3_parts(section: Section) -> list[Section]:
    """A section split at its H3 headings (outside code fences); the first part keeps the H2."""
    parts: list[tuple[str, list[str]]] = [(section.title, [])]
    in_fence = False
    for line in section.text.splitlines(keepends=True):
        if _FENCE.match(line):
            in_fence = not in_fence
        if not in_fence and _H3.match(line) and parts[-1][1]:
            parts.append((line.lstrip("#").strip(), []))
        parts[-1][1].append(line)
    return [Section(title, "".join(lines)) for title, lines in parts]


# --- triggers and hooks (O4, O6) --------------------------------------------------------


_NUMBERS = re.compile(r"^[0-9][0-9_-]*$")


def triggers_for(titles: list[str], body: str) -> list[str]:
    """The heading words plus the three most frequent other terms in the body, ties in order of
    first appearance. Stemmed for counting, shown as first written."""
    heading = list(dict.fromkeys(w for t in titles for w in terms(t) if not _NUMBERS.match(w)))
    taken = {stem(w) for w in heading}
    counts: Counter = Counter()
    surface: dict[str, str] = {}
    for word in terms(_URL.sub("", body)):
        if _NUMBERS.match(word):
            continue  # a date or a year says when, never what a task is about
        s = stem(word)
        if s not in taken:
            counts[s] += 1
            surface.setdefault(s, word)
    return heading + [surface[s] for s, _ in counts.most_common(3)]


def hook_line(name: str, triggers: list[str]) -> str:
    """One OnDemandMemory list line, without its "- ": when to open, never what it says."""
    return f"{name}: open when {', '.join(triggers)}"[:HOOK_CAP]


# --- the plan ---------------------------------------------------------------------------

_CREDENTIAL = re.compile(
    r"nvapi-[A-Za-z0-9_-]{20,}"
    r"|sk-[A-Za-z0-9_-]{20,}"
    r"|gh[pousr]_[A-Za-z0-9]{30,}"
    r"|github_pat_[A-Za-z0-9_]{30,}"
    r"|AKIA[0-9A-Z]{16}"
    r"|xox[abposr]-[A-Za-z0-9-]{10,}"
    r"|AIza[0-9A-Za-z_-]{35}"
    r"|\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}"
    r"|-----BEGIN [A-Z ]*PRIVATE KEY-----"
    r"|(?i:\b(?:api[_-]?key|secret|token|password)\b\s*[:=]\s*['\"]?"
    r"(?=[A-Za-z_/+=-]*\d)[A-Za-z0-9_/+=-]{16,})"
)


def credential_lines(text: str) -> list[int]:
    """MM008: 1-based numbers of the lines holding a credential-shaped string."""
    return [n for n, line in enumerate(text.splitlines(), 1) if _CREDENTIAL.search(line)]


@dataclass
class Module:
    name: str
    file: str  # root-relative
    reason: str
    fixed: bool = False
    titles: list[str] = field(default_factory=list)
    parts: list[str] = field(default_factory=list)
    triggers: list[str] = field(default_factory=list)
    newline: str = "\n"  # the source's: \r\n for a CRLF file
    renamed_from: str = ""  # the name it would have had, when that file already exists

    @property
    def text(self) -> str:
        return _strip_newlines("".join(self.parts)) + self.newline


def _strip_newlines(text: str) -> str:
    """`text` without its trailing line breaks, removed as whole \r\n or \n units."""
    while text.endswith("\n"):
        text = text[:-2] if text.endswith("\r\n") else text[:-1]
    return text


def _trim_blank_tail(text: str) -> str:
    """`text` without its trailing blank lines and final line break; the last line's own
    characters, trailing spaces included, are kept."""
    lines = text.splitlines(keepends=True)
    while lines and not lines[-1].strip():
        lines.pop()
    return _strip_newlines("".join(lines))


@dataclass
class Finding:
    rule: str
    severity: str
    file: str
    message: str

    def line(self) -> str:
        return f"{self.rule} {self.severity} {self.file}: {self.message}"


@dataclass
class Plan:
    layout: Layout
    source_text: str
    stub_text: str = ""
    kept: list[str] = field(default_factory=list)
    modules: list[Module] = field(default_factory=list)
    findings: list[Finding] = field(default_factory=list)
    already_stub: bool = False

    @property
    def blocked(self) -> bool:
        return any(f.severity == "high" for f in self.findings)

    @property
    def core_before(self) -> int:
        return tokens(strip_markers(self.source_text))

    @property
    def core_after(self) -> int:
        return tokens(strip_markers(self.stub_text)) if self.stub_text else self.core_before


def _read(path: str) -> str:
    with open(path, encoding="utf-8", errors="replace", newline="") as f:
        return f.read()


# --- the jail -------------------------------------------------------------------------


def _is_link(path: str) -> bool:
    if os.path.islink(path):
        return True
    isjunction = getattr(os.path, "isjunction", None)  # Python 3.12 and later
    return bool(isjunction and isjunction(path))


def _safe(root: str, rel: str) -> str:
    """The one door for every path this module reads, writes, copies, hashes or deletes: the
    tool path checks (fs._resolve: realpath, refused folders, reserved folders, name aliases),
    then containment inside the root, which the memory module keeps although the general
    tools reach the whole machine, then a refusal when any component from
    the root down is a symlink or a junction, even one pointing inside the root.
    Raises ToolError; returns the real path."""
    full = fs._resolve(root, rel)
    real_root = os.path.realpath(root)
    try:
        inside = os.path.commonpath([full, real_root]) == real_root
    except ValueError:
        inside = False
    if not inside:
        raise ToolError(f"Path '{rel}' escapes the working root - refusing.")
    current, expected = root, os.path.realpath(root)
    for part in rel.replace("\\", "/").split("/"):
        if part in ("", "."):
            continue
        current = os.path.join(current, part)
        expected = os.path.join(expected, part)
        if not os.path.lexists(current):
            break
        moved = os.path.normcase(os.path.realpath(current)) != os.path.normcase(expected)
        if _is_link(current) or moved:
            raise ToolError(
                f"'{rel}' passes through a link (symlink or junction); MinniCode never reads, "
                "writes or deletes its memory files through a link. Replace it with a real "
                "folder or file and run the command again."
            )
    return full


def _check(root: str, rels) -> None:
    """Every path through _safe before anything is touched, so a refusal changes nothing."""
    for rel in rels:
        _safe(root, rel)


def _existing_module_names(root: str, layout: Layout) -> set[str]:
    """Lower-cased names of the .md files already in the layout's module folder."""
    folder = _safe(root, layout.module_dir)
    if not os.path.isdir(folder):
        return set()
    return {n[:-3].lower() for n in os.listdir(folder) if n.lower().endswith(".md")}


def plan_split(root: str, layout: Layout) -> Plan | None:
    """The split of layout.source, or None when that file does not exist. Sees the disk: a
    module whose file already exists gets a new name, and a module list MinniCode did not
    write blocks the split. Raises ToolError when a path passes through a link."""
    _check(
        root,
        [
            layout.source,
            ".minnicode",
            ARCHIVE_DIR,
            layout.module_dir,
            layout.readme,
            layout.manifest,
        ],
    )
    path = _safe(root, layout.source)
    if not os.path.isfile(path):
        return None
    text = _read(path)
    if is_stub_text(text):
        return plan_text(layout, text)
    plan = plan_text(layout, text, avoid=_existing_module_names(root, layout))
    if not plan.blocked and plan.modules and _exists(root, layout.readme):
        data = load_manifest(root, layout)
        if data is None or file_hash(root, layout.readme) != data.get("list_hash"):
            plan.findings.append(
                Finding(
                    "O11",
                    "high",
                    layout.readme,
                    "exists and MinniCode did not write it; nothing is split until it is "
                    "moved or deleted, so it is never overwritten",
                )
            )
    return plan


def plan_text(layout: Layout, text: str, avoid=frozenset()) -> Plan:
    """Pure: what /memory apply would do to `text`. Moves sections byte for byte; never
    paraphrases, summarizes or invents a heading (O11, O12). `avoid` holds the names whose
    files already exist; a module that would take one is renamed instead of overwriting it."""
    plan = Plan(layout, text)
    if is_stub_text(text):
        plan.already_stub = True
        return plan
    bom = "\ufeff" if text.startswith("\ufeff") else ""
    text = text[len(bom) :]
    newline = "\r\n" if "\r\n" in text else "\n"
    avoid = {n.lower() for n in avoid}
    for n in credential_lines(text):
        plan.findings.append(
            Finding(
                "MM008",
                "high",
                layout.source,
                f"line {n} holds a credential-shaped string; nothing is split until it is removed",
            )
        )
    if plan.blocked:
        return plan
    parsed = parse(text)
    core: list[str] = []
    modules: dict[str, Module] = {}  # keyed by the name asked for; Module.name is the one given
    taken = set(avoid)
    last: list[Module | None] = [None]  # the module the previous chunk went to; None after core

    def route(name: str, reason: str, title: str, chunk: str, fixed: bool) -> None:
        prev = last[0]
        if name in modules:
            module = modules[name]
        elif (
            not fixed
            and prev is not None
            and not prev.fixed
            and tokens(prev.text) < ROUTING_MIN_TOKENS
            and tokens(chunk) < ROUTING_MIN_TOKENS
        ):
            module = prev  # O12: consecutive small sections merge in document order
        else:
            given = _unique_name(name, taken, layout.module_dir)
            module = Module(given, f"{layout.module_dir}/{given}.md", reason, fixed)
            module.newline = newline
            if given != name and name in avoid:
                module.renamed_from = name
            modules[name] = module
        module.parts.append(chunk)
        if title:
            module.titles.append(title)
        last[0] = module

    for chunk in _paragraphs(parsed.preamble):
        if volatility("", chunk) >= 2:
            route("notes", "volatile text above the first heading", "", chunk, True)
        else:
            core.append(chunk)
            last[0] = None
    for section in parsed.sections:
        name, reason, fixed = _place(section)
        if name is None:
            core.append(section.text)
            plan.kept.append(section.title)
            last[0] = None
        elif (
            not fixed and tokens(section.text) > GRANULARITY_TOKENS and len(_h3_parts(section)) > 1
        ):
            for i, part in enumerate(_h3_parts(section)):
                part_name = name if i == 0 else module_slug(f"{name}-{part.title}")
                route(part_name, f"{reason}, split at its H3s (O7)", part.title, part.text, True)
        else:
            route(name, reason, section.title, section.text, fixed)

    plan.modules = list(modules.values())
    for module in plan.modules:
        module.triggers = triggers_for(module.titles or [module.name], "".join(module.parts))
    if plan.modules:
        stub = render_stub(parsed.frontmatter, parsed.title, "".join(core), plan.modules, newline)
        plan.stub_text = bom + stub
    return plan


def render_stub(
    frontmatter: str, title: str, core: str, modules: list[Module], newline: str = "\n"
) -> str:
    """T3: frontmatter verbatim, the stub marker, the title, the core sections verbatim, then
    the OnDemandMemory list. No P3 discipline block: AlwaysOnMemory already carries it. The
    lines it generates use the source's newline."""
    nl = newline
    listing = "".join(f"- {hook_line(m.name, m.triggers)}{nl}" for m in modules)
    head = _trim_blank_tail(f"{frontmatter}{STUB_MARKER}{nl}{title}{core}")
    return f"{head}{nl}{nl}{LIST_START}{nl}{LIST_HEADER}{nl}{listing}{LIST_END}{nl}"


def render_plan(plan: Plan, budget: int) -> str:
    """The dry run, in words: what stays, what moves where, and why."""
    src = plan.layout.source
    if plan.blocked:
        return f"{src}: not split.\n" + "\n".join("  " + f.line() for f in plan.findings)
    if plan.already_stub:
        return f"{src}: already split; /memory doctor checks it for drift."
    if not plan.modules:
        return (
            f"{src}: nothing to move; every section is stable core "
            f"({plan.core_before:,} tokens, budget {budget:,})."
        )
    lines = [
        f"{src}: core {plan.core_before:,} -> {plan.core_after:,} tokens (budget {budget:,})",
        f"  stays: {', '.join(plan.kept) or '(the title only)'}",
    ]
    for m in plan.modules:
        lines.append(
            f"  {m.file}  {tokens(m.text):,} tokens  open when {', '.join(m.triggers)}  "
            f"({m.reason})"
        )
        if m.renamed_from:
            lines.append(f"    {_renamed(m)}")
    lines.append(
        "Dry run: nothing written. /memory apply --write applies it; the original is archived "
        "first and /undo reverts it."
    )
    return "\n".join(lines)


def render_preview(plan: Plan) -> str:
    """What the approval prompt shows before /memory apply --write."""
    if plan.already_stub:
        return f"refresh {plan.layout.manifest} hashes (edits to the files are kept)"
    new = "\n".join(
        f"  new: {m.file}" + (f" ({_renamed(m)})" if m.renamed_from else "") for m in plan.modules
    )
    return (
        f"{plan.layout.source} becomes:\n{plan.stub_text}\n{new}\n"
        f"  new: {plan.layout.readme}\n  new: {plan.layout.manifest}"
    )


# --- writing (O11) --------------------------------------------------------------------

MANIFEST_VERSION = 1
_SLUG = re.compile(r"^[a-z0-9][a-z0-9-]{0,47}$")


def _renamed(m: Module) -> str:
    return f"{m.renamed_from}.md exists and is kept, so this module is {m.name}"


def _write_bytes(root: str, rel: str, data: bytes) -> None:
    """Atomic: a fresh temp file, then os.replace, so a crash never leaves half a memory file.
    The temp has a random name in the same folder and is created exclusively (O_EXCL), so no
    file of the user's is touched and a link planted at any name is never followed."""
    full = _safe(root, rel)
    os.makedirs(os.path.dirname(full), exist_ok=True)
    atomic.write_bytes(_safe(root, rel), data)


def _write(root: str, rel: str, text: str) -> None:
    _write_bytes(root, rel, text.encode("utf-8"))


def _read_bytes(root: str, rel: str) -> bytes:
    with open(_safe(root, rel), "rb") as f:
        return f.read()


def _exists(root: str, rel: str) -> bool:
    return os.path.isfile(_safe(root, rel))


def file_hash(root: str, rel: str) -> str:
    """First 16 hex characters of the file's sha256 with \r\n read as \n (a teammate's
    core.autocrlf checkout is not an edit), or "" when it cannot be read. Raises ToolError
    when the path passes through a link."""
    full = _safe(root, rel)
    try:
        with open(full, "rb") as f:
            return hashlib.sha256(f.read().replace(b"\r\n", b"\n")).hexdigest()[:16]
    except OSError:
        return ""


def _source_stem(source: str) -> str:
    return source[:-3] if source.endswith(".md") else source


def archive_path(root: str, source: str, today: str, kind: str = "") -> str:
    """A free archive name: <stem>.<today>.md, then -2, -3... `kind` "stub" names the copy of
    an edited stub that restore keeps: <stem>.<today>.stub.md."""
    ext = f".{kind}.md" if kind else ".md"
    rel = f"{ARCHIVE_DIR}/{_source_stem(source)}.{today}{ext}"
    n = 2
    while os.path.lexists(_safe(root, rel)):
        rel = f"{ARCHIVE_DIR}/{_source_stem(source)}.{today}-{n}{ext}"
        n += 1
    return rel


def render_readme(layout: Layout, modules: list[Module]) -> str:
    """The project's routing manifest for people (and for read_routes): one row per module.
    Triggers are edited here by hand to steer delivery without touching the text."""
    rows = "".join(
        f"| `{m.name}.md` | {', '.join(m.triggers)} | {hook_line(m.name, m.triggers)} |\n"
        for m in modules
    )
    return (
        "# OnDemandMemory\n\n"
        f"Written by MinniCode's /memory apply from {layout.source}. One row per module; edit a "
        "row's triggers to change when it loads. The text is in each module's own file.\n\n"
        "| file | triggers | hook |\n|---|---|---|\n" + rows
    )


@dataclass(frozen=True)
class Route:
    name: str
    file: str  # root-relative
    triggers: tuple[str, ...]
    label: str  # the delivery fence's name: project/<name>.md or project/local/<name>.md


_ROW = re.compile(r"^\| `([a-z0-9][a-z0-9-]{0,47})\.md` \| ([^|]*) \|")


def read_routes(root: str, layout: Layout) -> list[Route]:
    """The modules a layout's README lists, in its order, with the triggers as edited there."""
    try:
        path = _safe(root, layout.readme)
    except ToolError:
        return []
    if not os.path.isfile(path):
        return []
    prefix = "project/local/" if layout.module_dir == LOCAL_MODULE_DIR else "project/"
    routes = []
    for line in _read(path).splitlines():
        row = _ROW.match(line)
        if row:
            name = row.group(1)
            triggers = tuple(t.strip().lower() for t in row.group(2).split(",") if t.strip())
            routes.append(
                Route(name, f"{layout.module_dir}/{name}.md", triggers, f"{prefix}{name}.md")
            )
    return routes


def _module_entry(root: str, m: Module) -> dict:
    return {
        "name": m.name,
        "file": m.file,
        "hash": file_hash(root, m.file),
        "tokens": tokens(m.text),
        "triggers": m.triggers,
        "headings": m.titles,
        "reason": m.reason,
    }


def _write_manifest(
    root: str, layout: Layout, modules: list[dict], core: dict, archive: str
) -> None:
    data = {
        "version": MANIFEST_VERSION,
        "writer": "minnicode",
        "source": layout.source,
        "stub_hash": file_hash(root, layout.source),
        "list_hash": file_hash(root, layout.readme),
        "archive": archive,
        "archive_hash": file_hash(root, archive),
        "core_tokens": core,
        "modules": modules,
    }
    _write(root, layout.manifest, json.dumps(data, indent=2) + "\n")


def parse_json(text: str):
    """json.loads, or None on any failure: a manifest is project data, and deeply nested JSON
    raises RecursionError (or MemoryError), not ValueError."""
    try:
        return json.loads(text)
    except Exception:
        return None


def load_manifest(root: str, layout: Layout) -> dict | None:
    """The layout's manifest, or None. It is committed project data, so a module entry is kept
    only when its file is <module_dir>/<name>.md: a hostile manifest cannot point restore or
    the drift check anywhere else."""
    try:
        data = parse_json(_read(_safe(root, layout.manifest)))
    except (OSError, ToolError):
        return None
    if not isinstance(data, dict) or not isinstance(data.get("modules"), list):
        return None
    data["modules"] = [
        m
        for m in data["modules"]
        if isinstance(m, dict)
        and isinstance(m.get("name"), str)
        and _SLUG.match(m["name"])
        and m.get("file") == f"{layout.module_dir}/{m['name']}.md"
    ]
    return data


def is_split(root: str, layout: Layout) -> bool:
    try:
        path = _safe(root, layout.source)
    except ToolError:
        return False
    return (
        os.path.isfile(path)
        and is_stub_text(_read(path))
        and load_manifest(root, layout) is not None
    )


def write_paths(plan: Plan) -> list[str]:
    """The files a write of `plan` creates or replaces, the archive copy aside (it stays after
    /undo): what one undo step records."""
    layout = plan.layout
    return [m.file for m in plan.modules] + [layout.readme, layout.source, layout.manifest]


def write_plan(root: str, plan: Plan, history=None, today: str | None = None) -> list[str]:
    """Apply a plan: archive the source verbatim first (O11), then the modules, the README, the
    stub and the manifest. `history` records the whole write as one undo step; a caller writing
    several plans records them once itself and passes None. Every path is checked before
    anything is written, and an existing module file is never overwritten. Returns the
    root-relative paths written, archive first."""
    layout = plan.layout
    _check(root, [layout.source, ".minnicode", ARCHIVE_DIR, layout.module_dir, *write_paths(plan)])
    for m in plan.modules:
        if _exists(root, m.file):
            raise ToolError(f"{m.file} already exists; run /memory apply again for a new plan.")
    archive = archive_path(root, layout.source, today or time.strftime("%Y-%m-%d"))
    source_bytes = _read_bytes(root, layout.source)
    writes = [(m.file, m.text) for m in plan.modules]
    writes += [
        (layout.readme, render_readme(layout, plan.modules)),
        (layout.source, plan.stub_text),
    ]
    if history is not None:
        history.snapshot_group(root, write_paths(plan))
    _write_bytes(root, archive, source_bytes)
    for rel, text in writes:
        _write(root, rel, text)
    _write_manifest(
        root,
        layout,
        [_module_entry(root, m) for m in plan.modules],
        {"before": plan.core_before, "after": plan.core_after},
        archive,
    )
    from minni_code.memory import engine_layout

    engine_layout.sync(root, layout.source)
    if history is not None:
        history.settle()
    return [archive] + [rel for rel, _ in writes] + [layout.manifest]


def refresh_manifest(root: str, layout: Layout, adopt: bool = False) -> bool:
    """Re-record hashes and token counts after an edit made through MinniCode (or accepted with
    /memory apply --write), so it is not reported as drift. Triggers are read back from the
    README, where a person may have edited them. With `adopt` (only /memory apply --write, at
    the approval prompt), a module the README lists and the manifest does not is recorded as
    adopted and its line added to the stub's list. True when the manifest changed."""
    _check(root, [layout.manifest, layout.source, layout.readme, layout.module_dir])
    data = load_manifest(root, layout)
    if data is None:
        return False
    _check(root, [m["file"] for m in data["modules"]])
    before = json.dumps(data, sort_keys=True)
    triggers = {r.name: list(r.triggers) for r in read_routes(root, layout)}
    modules = []
    for m in data["modules"]:
        digest = file_hash(root, m["file"])
        if digest:
            text = _read(_safe(root, m["file"]))
            modules.append(
                {
                    **m,
                    "hash": digest,
                    "tokens": tokens(text),
                    "triggers": triggers.get(m["name"], m.get("triggers", [])),
                }
            )
    if adopt:
        routes = adoptable(root, layout, data)
        modules += [_adopted_entry(root, r, "adopted: listed in the module list") for r in routes]
        _add_list_lines(root, layout, routes)
    data["modules"] = modules
    data["stub_hash"] = file_hash(root, layout.source)
    data["list_hash"] = file_hash(root, layout.readme)
    source = _safe(root, layout.source)
    if os.path.isfile(source):
        core = data.get("core_tokens") if isinstance(data.get("core_tokens"), dict) else {}
        data["core_tokens"] = {**core, "after": tokens(strip_markers(_read(source)))}
    if json.dumps(data, sort_keys=True) == before:
        return False
    _write(root, layout.manifest, json.dumps(data, indent=2) + "\n")
    return True


def _archive_pattern(source: str) -> re.Pattern:
    return re.compile(re.escape(_source_stem(source)) + r"\.(\d{4}-\d{2}-\d{2})(?:-(\d+))?\.md$")


def newest_archive(root: str, source: str) -> str | None:
    pattern = _archive_pattern(source)
    try:
        names = os.listdir(_safe(root, ARCHIVE_DIR))
    except OSError:
        return None
    found = []
    for name in names:
        match = pattern.match(name)
        if match:
            found.append((match.group(1), int(match.group(2) or 1), name))
    return f"{ARCHIVE_DIR}/{max(found)[2]}" if found else None


@dataclass
class RestorePlan:
    layout: Layout
    archive: str = ""  # the copy that goes back in place
    guessed: bool = False  # no archive recorded in the manifest, so the newest is used
    remove: list[str] = field(default_factory=list)
    kept: list[str] = field(default_factory=list)
    added: list[str] = field(default_factory=list)  # adopted after the split: never deleted
    unproven: list[str] = field(default_factory=list)  # rebuilt, not shown to be archived
    stub_edited: bool = False  # the stub changed since the split: it is archived first
    nothing: str = ""  # why there is nothing to restore

    @property
    def paths(self) -> list[str]:
        """What one undo step records (the archive copies stay)."""
        return [] if self.nothing else [self.layout.source, *self.remove]

    @property
    def how(self) -> str:
        return " (the newest; the manifest records no archive)" if self.guessed else ""


_UNPROVEN = "not provably in the archive (the manifest was rewritten)"


def plan_restore(root: str, layout: Layout) -> RestorePlan:
    """What /memory restore would do; reads only. Every path goes through the jail first, so a
    link anywhere raises ToolError before anything changes. The archive is the one the manifest
    records, checked against its hash; the newest archive only when none is recorded."""
    plan = RestorePlan(layout)
    _check(
        root,
        [
            layout.source,
            ".minnicode",
            ARCHIVE_DIR,
            layout.module_dir,
            layout.readme,
            layout.manifest,
        ],
    )
    if not (_exists(root, layout.source) and is_stub_text(_read(_safe(root, layout.source)))):
        plan.nothing = f"{layout.source} is not split; nothing to restore."
        return plan
    data = load_manifest(root, layout)
    recorded = data.get("archive") if data else None
    if recorded:
        name = recorded[len(ARCHIVE_DIR) + 1 :] if isinstance(recorded, str) else ""
        if recorded != f"{ARCHIVE_DIR}/{name}" or not _archive_pattern(layout.source).match(name):
            raise ToolError(f"the manifest names an archive outside {ARCHIVE_DIR}/; not restored.")
        digest = file_hash(root, recorded)
        if not digest:
            raise ToolError(
                f"the archive the manifest records, {recorded}, is not here: the split was made "
                f"on another machine (the {ARCHIVE_DIR}/ folder is never committed) or the "
                "archive was deleted. /memory restore works only where the split was made; "
                "nothing restored."
            )
        if digest != data.get("archive_hash"):
            raise ToolError(
                f"the archive the manifest records, {recorded}, changed since the split; "
                "nothing restored."
            )
        plan.archive = recorded
    else:
        plan.archive = newest_archive(root, layout.source) or ""
        plan.guessed = True
        if not plan.archive:
            plan.nothing = f"{layout.source}: no archive copy in {ARCHIVE_DIR}/ to restore."
            return plan
        _check(root, [plan.archive])
    data = data or {"modules": [], "list_hash": ""}
    _check(root, [m["file"] for m in data["modules"]])
    for m in data["modules"]:
        digest = file_hash(root, m["file"])
        if digest and m.get("adopted") == "rebuilt":
            plan.unproven.append(m["file"])
        elif digest and m.get("adopted"):
            plan.added.append(m["file"])  # its text is in no archive
        elif digest:
            (plan.remove if digest == m.get("hash") else plan.kept).append(m["file"])
    readme = file_hash(root, layout.readme)
    if readme:
        (plan.remove if readme == data.get("list_hash") else plan.kept).append(layout.readme)
    if _exists(root, layout.manifest):
        plan.remove.append(layout.manifest)
    plan.stub_edited = file_hash(root, layout.source) != data.get("stub_hash")
    return plan


def render_restore_preview(plan: RestorePlan) -> str:
    """What the approval prompt shows before /memory restore."""
    if plan.nothing:
        return plan.nothing
    lines = [f"{plan.layout.source} is restored from {plan.archive}{plan.how}"]
    if plan.stub_edited:
        lines.append(
            f"  {plan.layout.source} was edited since the split: it is archived first, "
            f"in {ARCHIVE_DIR}/"
        )
    lines += [f"  delete: {rel}" for rel in plan.remove]
    lines += [f"  keep, edited since the split: {rel}" for rel in plan.kept]
    lines += [f"  keep, added after the split: {rel}" for rel in plan.added]
    lines += [f"  keep, {_UNPROVEN}: {rel}" for rel in plan.unproven]
    return "\n".join(lines)


def do_restore(root: str, plan: RestorePlan, today: str | None = None) -> str:
    """Carry out a RestorePlan: an edited stub is archived first, then the archive copy goes
    back in place and the unedited module files, list and manifest are removed."""
    layout = plan.layout
    if plan.nothing:
        return plan.nothing
    _check(root, [layout.source, plan.archive, *plan.remove])
    saved = ""
    if plan.stub_edited:
        saved = archive_path(root, layout.source, today or time.strftime("%Y-%m-%d"), "stub")
        _write_bytes(root, saved, _read_bytes(root, layout.source))
    _write_bytes(root, layout.source, _read_bytes(root, plan.archive))
    for rel in plan.remove:
        os.remove(_safe(root, rel))
    message = (
        f"{layout.source}: restored from {plan.archive}{plan.how}; "
        f"removed {len(plan.remove)} file(s)"
    )
    if saved:
        message += f"; the edited stub is saved as {saved}"
    if plan.kept:
        message += f"; kept, edited since the split: {', '.join(plan.kept)}"
    if plan.added:
        message += f"; kept, added after the split: {', '.join(plan.added)}"
    if plan.unproven:
        message += f"; kept, {_UNPROVEN}: {', '.join(plan.unproven)}"
    return message


def restore(root: str, layout: Layout, history=None, today: str | None = None) -> str:
    """/memory restore for one layout: the recorded archive copy back in place, the manifest
    gone, and the module files removed only where they still match the manifest; an edited one
    is kept and named, and an edited stub is archived first, so no hand edit is lost."""
    plan = plan_restore(root, layout)
    recorded = history is not None and bool(plan.paths)
    if recorded:
        history.snapshot_group(root, plan.paths)
    message = do_restore(root, plan, today)
    if recorded:
        history.settle()
    return message


def section_target(root: str, memory_file: str, section: str, local: bool = False) -> str:
    """The root-relative file that holds `## section`: the module it was split into, else the
    memory file itself. A split project that lost the module falls back to the stub, never to
    an error. Headings are looked up in the
    manifest, since a module's name may carry a suffix (gotchas-1). The path returned has
    been through the jail; raises ToolError when it passes through a link."""
    layout = layouts(memory_file)[1 if local else 0]
    data = load_manifest(root, layout) if is_split(root, layout) else None
    for m in (data or {}).get("modules", []):
        headings = [h.lower() for h in m.get("headings", []) if isinstance(h, str)]
        if section.lower() in headings and file_hash(root, m["file"]):
            return m["file"]
    _safe(root, layout.source)
    return layout.source


def _relative(root: str, path: str) -> str:
    """A tool's path argument as a lower-cased, forward-slash, root-relative path."""
    if os.path.isabs(path):
        path = os.path.relpath(path, root)
    return posixpath.normpath(path.replace("\\", "/")).lower()


def after_write(root: str, memory_file: str, rel_paths) -> None:
    """Refresh a split layout's manifest after MinniCode itself wrote its stub or one of its
    modules, so the next audit does not call MinniCode's own edit drift. Never raises: it runs
    after every tool write, and a manifest it cannot refresh is reported by the audit."""
    try:
        _refresh_touched(root, memory_file, rel_paths)
        from minni_code.memory import engine_layout

        engine_layout.sync(root, memory_file)
    except Exception:  # noqa: BLE001 - a memory refresh must never break the tool call
        pass


def _refresh_touched(root: str, memory_file: str, rel_paths) -> None:
    touched = set()
    for p in rel_paths or ():
        try:
            touched.add(_relative(root, str(p)))
        except ValueError:  # an absolute path on another drive is no memory file of this root
            continue
    for layout in layouts(memory_file):
        folder = layout.module_dir.lower() + "/"
        if any(
            p == layout.source.lower() or (p.startswith(folder) and "/" not in p[len(folder) :])
            for p in touched
        ):
            try:
                refresh_manifest(root, layout)
            except Exception:  # noqa: BLE001 - one layout's failure leaves the other's refresh
                pass


# --- audit (O10) ----------------------------------------------------------------------


def _list_lines(text: str) -> list[str]:
    """The OnDemandMemory list's entries, without their "- "."""
    region = _list_region(text)
    if region is None:
        return []
    start, end = region
    return [line[2:].rstrip() for line in text[start:end].splitlines() if line.startswith("- ")]


def _core_text(text: str) -> str:
    """The stub without its generated regions (O10: they are never audited as prose)."""
    start, end = text.find(LIST_START), text.find(LIST_END)
    if start != -1 and end != -1:
        text = text[:start] + text[end + len(LIST_END) :]
    return _MARKER_LINE.sub("", text)


def module_files(root: str, layout: Layout) -> list[str]:
    """The root-relative .md files in the layout's module folder, its README aside. Raises
    ToolError when the folder passes through a link."""
    folder = _safe(root, layout.module_dir)
    try:
        names = sorted(os.listdir(folder))
    except OSError:
        return []
    return [
        f"{layout.module_dir}/{n}"
        for n in names
        if n.lower().endswith(".md")
        and n.lower() != "readme.md"
        and os.path.isfile(os.path.join(folder, n))
    ]


def volatile_findings(rel: str, text: str) -> list[Finding]:
    """MM003: volatile content in the always-loaded file, scored as the split places it: O8
    for every section, and a template status heading (Active context, Notes) whenever it
    holds anything."""
    parsed = parse(_core_text(text))
    found = []
    for chunk in _paragraphs(parsed.preamble):
        score = volatility("", chunk)
        if score >= 2:
            found.append(
                Finding(
                    "MM003", "high", rel, f"volatile text above the first heading (O8 {score:g})"
                )
            )
    for section in parsed.sections:
        score = section_score(section)
        if score >= 2:
            found.append(
                Finding(
                    "MM003",
                    "high",
                    rel,
                    f"'{section.title}' is volatile (O8 {score:g}) and always loaded",
                )
            )
    return found


# A file above this is never parsed by the audit or the hint, which run on every turn and on
# /status: its size alone says it is over budget (MM001), and a line scan finds credentials.
AUDIT_CAP_CHARS = 200_000

_KEPT = (
    "Your edit is kept; only the manifest's hashes are stale: /memory apply --write "
    "refreshes them."
)


_TRIGGER_SHAPE = re.compile(r"^[a-z0-9][a-z0-9 _-]*$")
_MARKUP = re.compile(r"[<>`]")


def _clean_triggers(route: Route) -> list[str]:
    """A README row's triggers, kept only when they have the shape triggers_for writes (lower
    case words, spaces, hyphens, underscores): a row is hand-edited project data, and its
    triggers become a line of the always-loaded list. The module's name when none is left."""
    kept = [t for t in route.triggers if _TRIGGER_SHAPE.match(t)]
    return list(dict.fromkeys(kept)) or [route.name]


def adoption_line(route: Route) -> str:
    """The OnDemandMemory list line an adopted module gets, without its "- "."""
    return hook_line(route.name, _clean_triggers(route))


def _list_region(text: str) -> tuple[int, int] | None:
    """(start of the list's start marker, start of its end marker), or None without both."""
    start = text.find(LIST_START)
    end = text.find(LIST_END, start) if start != -1 else -1
    return None if end == -1 else (start, end)


def _stub_has_list(root: str, layout: Layout) -> bool:
    path = _safe(root, layout.source)
    if not os.path.isfile(path):
        return False
    text = _read(path)
    return is_stub_text(text) and _list_region(text) is not None


def _unique_routes(routes: list[Route]) -> list[Route]:
    """One route per file: a README with the same module twice adopts it once."""
    seen: set[str] = set()
    unique = []
    for r in routes:
        if r.file.lower() not in seen:
            seen.add(r.file.lower())
            unique.append(r)
    return unique


def _adoption_refusal(root: str, route: Route, layout: Layout | None = None) -> str:
    """ "" when a module the README lists can be adopted into the manifest, else why not: the
    same rules _unique_name gives a module MinniCode names itself, plus the jail. With
    `layout`, the stub must also have a list to take the module's line."""
    if route.name in RESERVED_MODULE_NAMES:
        return "its name is reserved"
    if fs.is_secret_path(f"{route.name}.md"):
        return "its name looks like a secrets file"
    if fs.is_protected_path(route.file):
        return "the project's protected_paths cover it"
    if _MARKUP.search(adoption_line(route)):
        return "its list line would hold markup"
    try:
        full = _safe(root, route.file)
    except ToolError:
        return "it passes through a link or leaves the project"
    if not os.path.isfile(full):
        return "the file is missing"
    if layout is not None and not _stub_has_list(root, layout):
        return f"{layout.source} has no OnDemandMemory list to take its line"
    return ""


def _unknown_routes(root: str, layout: Layout, data: dict | None) -> list[Route]:
    known = {m["file"].lower() for m in (data or {}).get("modules", [])}
    return [r for r in _unique_routes(read_routes(root, layout)) if r.file.lower() not in known]


def adoptable(root: str, layout: Layout, data: dict | None) -> list[Route]:
    """The modules the layout's README lists that the manifest does not record and that pass
    the adoption rules: what /memory apply --write adopts."""
    return [
        r for r in _unknown_routes(root, layout, data) if not _adoption_refusal(root, r, layout)
    ]


def not_adopted(root: str, layout: Layout, data: dict | None) -> list[tuple[Route, str]]:
    """The modules the README lists that the manifest does not record and that are refused,
    with why: shown at the approval prompt and in the message, never adopted."""
    found = []
    for r in _unknown_routes(root, layout, data):
        why = _adoption_refusal(root, r, layout)
        if why:
            found.append((r, why))
    return found


def _adopted_entry(root: str, route: Route, reason: str, adopted=True) -> dict:
    text = _read(_safe(root, route.file))
    entry = {
        "name": route.name,
        "file": route.file,
        "hash": file_hash(root, route.file),
        "tokens": tokens(text),
        "triggers": _clean_triggers(route),
        "headings": [s.title for s in parse(text).sections] if len(text) <= AUDIT_CAP_CHARS else [],
        "reason": reason,
    }
    if adopted:
        # Its text is in no archive (True), or cannot be shown to be ("rebuilt"): /memory
        # restore never deletes it.
        entry["adopted"] = adopted
    return entry


def _add_list_lines(root: str, layout: Layout, routes: list[Route]) -> None:
    """Add a list line for each route the stub's OnDemandMemory list does not name. Only the
    generated region between the list markers changes: the lines go in at the start of the
    end marker's line, never at a raw offset. The stub's newline is kept."""
    path = _safe(root, layout.source)
    if not os.path.isfile(path):
        return
    text = _read(path)
    region = _list_region(text)
    if not is_stub_text(text) or region is None:
        return
    start, end = region
    at = text.rfind("\n", start, end) + 1
    if at == 0:
        return  # both markers on one line: no line to insert before
    listed = {line.split(":", 1)[0].strip().lower() for line in _list_lines(text)}
    nl = "\r\n" if "\r\n" in text else "\n"
    new = []
    for r in routes:
        if r.name.lower() not in listed:
            listed.add(r.name.lower())
            new.append(f"- {adoption_line(r)}{nl}")
    if new:
        _write(root, layout.source, text[:at] + "".join(new) + text[at:])


def _manifest_unreadable(root: str, layout: Layout) -> bool:
    """A split stub with a manifest file that cannot be loaded."""
    if not _exists(root, layout.manifest) or load_manifest(root, layout) is not None:
        return False
    return _exists(root, layout.source) and is_stub_text(_read(_safe(root, layout.source)))


def rebuild_manifest(root: str, layout: Layout) -> list[str]:
    """/memory apply --write on a split file whose manifest cannot be loaded: a new manifest
    from the current files (the stub, the README and the modules it lists that pass the
    adoption rules). No archive is recorded, so /memory restore falls back to the newest and
    says so. A module whose text is in that newest archive is recorded as split; any other is
    recorded as adopted "rebuilt", so restore never deletes one whose text it cannot show is
    in the archive. Returns the module files recorded."""
    _check(root, [layout.manifest, layout.source, layout.readme, layout.module_dir])
    routes = [
        r for r in _unique_routes(read_routes(root, layout)) if not _adoption_refusal(root, r)
    ]
    newest = newest_archive(root, layout.source)
    archived = _read(_safe(root, newest)).replace("\r\n", "\n") if newest else ""

    def in_archive(route: Route) -> bool:
        body = _read(_safe(root, route.file)).replace("\r\n", "\n").strip("\n")
        return bool(body) and body in archived

    reason = "recorded again: the manifest was unreadable"
    modules = [
        _adopted_entry(root, r, reason, adopted=False if in_archive(r) else "rebuilt")
        for r in routes
    ]
    _add_list_lines(root, layout, routes)
    data = {
        "version": MANIFEST_VERSION,
        "writer": "minnicode",
        "source": layout.source,
        "stub_hash": file_hash(root, layout.source),
        "list_hash": file_hash(root, layout.readme),
        "archive": "",
        "archive_hash": "",
        "core_tokens": {"after": tokens(strip_markers(_read(_safe(root, layout.source))))},
        "modules": modules,
    }
    _write(root, layout.manifest, json.dumps(data, indent=2) + "\n")
    return [m["file"] for m in modules]


def needs_refresh(root: str, layout: Layout) -> bool:
    """True when /memory apply --write on a split file would change something: a stale hash,
    a module to adopt, or an unreadable manifest to rewrite. A module nobody lists is not one:
    the refresh cannot fix it, so it never asks again for nothing."""
    data = load_manifest(root, layout)
    if data is None:
        return _manifest_unreadable(root, layout)
    if file_hash(root, layout.source) != (data.get("stub_hash") or ""):
        return True
    if file_hash(root, layout.readme) != (data.get("list_hash") or ""):
        return True
    if any(file_hash(root, m["file"]) != (m.get("hash") or "") for m in data["modules"]):
        return True
    return bool(adoptable(root, layout, data))


def refresh_preview(root: str, layout: Layout) -> str:
    """What the approval prompt shows before /memory apply --write on a split file."""
    if load_manifest(root, layout) is None:
        return (
            f"rewrite {layout.manifest} from the current files ({layout.source}, "
            f"{layout.readme} and the modules it lists); no archive is recorded, so "
            "/memory restore would use the newest"
        )
    data = load_manifest(root, layout)
    lines = [f"refresh {layout.manifest} hashes (edits to the files are kept)"]
    for r in adoptable(root, layout, data):
        lines.append(f"  adopt: {r.file} (the module list names it); {layout.source}'s list gets:")
        lines.append(f"    + - {adoption_line(r)}")
    lines += [f"  not adopted: {r.file} ({why})" for r, why in not_adopted(root, layout, data)]
    return "\n".join(lines)


def refresh_split(root: str, layout: Layout) -> str:
    """/memory apply --write on a split file. Returns what was done, in words."""
    if load_manifest(root, layout) is None:
        if not _manifest_unreadable(root, layout):
            return "no manifest; nothing to refresh"
        recorded = rebuild_manifest(root, layout)
        return (
            f"manifest rewritten from the current files ({len(recorded)} module(s)); no "
            "archive is recorded, so /memory restore would use the newest"
        )
    data = load_manifest(root, layout)
    adopted = [r.file for r in adoptable(root, layout, data)]
    refused = not_adopted(root, layout, data)
    refresh_manifest(root, layout, adopt=True)
    message = "manifest refreshed; your edits are kept"
    if adopted:
        message += f"; adopted {', '.join(adopted)}"
    if refused:
        message += "; not adopted: " + ", ".join(f"{r.file} ({why})" for r, why in refused)
    return message


def drift(root: str, layout: Layout) -> list[Finding]:
    """MM010: the stub, the module list or a module changed, removed or added outside
    MinniCode since it last wrote them, or the manifest cannot be read. Names the fix; never
    applies it. Always "med": these findings never join a Plan's findings, so drift never
    blocks the refresh that clears it. Raises ToolError when a path passes through a link."""
    data = load_manifest(root, layout)
    if data is None:
        if _manifest_unreadable(root, layout):
            return [
                Finding(
                    "MM010",
                    "med",
                    layout.manifest,
                    "the manifest is unreadable; /memory apply --write rewrites it",
                )
            ]
        return []
    found = []

    def check(rel: str, expected, what: str) -> None:
        actual = file_hash(root, rel)
        if not actual and expected:
            found.append(
                Finding(
                    "MM010",
                    "med",
                    rel,
                    f"{what} was removed outside MinniCode; /memory apply --write records it",
                )
            )
        elif actual and actual != expected:
            found.append(Finding("MM010", "med", rel, f"{what} changed outside MinniCode. {_KEPT}"))

    check(layout.source, data.get("stub_hash"), "the stub")
    check(layout.readme, data.get("list_hash"), "the module list")
    known = set()
    for m in data["modules"]:
        known.add(m["file"].lower())
        check(m["file"], m.get("hash"), f"module {m['name']}")
    listed = {r.file.lower(): r for r in read_routes(root, layout)}
    for rel in module_files(root, layout):
        if rel.lower() in known:
            continue
        route = listed.get(rel.lower())
        if route is None:
            why = (
                "it is never delivered until the module list (README.md) names it; then "
                "/memory apply --write adopts it"
            )
        elif _adoption_refusal(root, route, layout):
            refusal = _adoption_refusal(root, route, layout)
            why = f"the module list names it, but it is not adopted: {refusal}"
        else:
            why = "the module list names it, so /memory apply --write adopts it"
        found.append(Finding("MM010", "med", rel, f"a module added outside the manifest; {why}"))
    return found


def _credential_findings(rel: str, text: str) -> list[Finding]:
    return [
        Finding("MM008", "high", rel, f"line {n} holds a credential-shaped string")
        for n in credential_lines(text)
    ]


def doctor(root: str, memory_file: str, budget: int = DEFAULT_BUDGET) -> list[Finding]:
    """/memory doctor: the O10 rules that apply to a project folder (section 6), read only, no
    model call. MM002, MM005 and MM007 are left out on purpose. Every path goes through the
    jail; raises ToolError when one passes through a link. A file over AUDIT_CAP_CHARS is not
    parsed: its size and a credential line scan are all it gets."""
    found: list[Finding] = []
    for layout in layouts(memory_file):
        _check(root, [layout.source, ".minnicode", layout.module_dir, layout.readme])
        path = _safe(root, layout.source)
        if not os.path.isfile(path):
            continue
        text = _read(path)
        core = tokens(strip_markers(text))
        if core > budget:
            found.append(
                Finding(
                    "MM001",
                    "high",
                    layout.source,
                    f"the always-loaded core is {core:,} tokens, over the {budget:,} budget",
                )
            )
        if len(text) <= AUDIT_CAP_CHARS:
            found += volatile_findings(layout.source, text)
        found += _credential_findings(layout.source, text)
        if not is_stub_text(text):
            continue
        listed = set()
        for line in _list_lines(text):
            name = line.split(":", 1)[0].strip()
            listed.add(name.lower())
            if len(line) > HOOK_CAP:
                found.append(
                    Finding(
                        "MM006",
                        "low",
                        layout.source,
                        f"the list line for {name} is {len(line)} characters, over {HOOK_CAP}",
                    )
                )
        for rel in module_files(root, layout):
            name = rel.rsplit("/", 1)[-1][:-3]
            if name.lower() not in listed:
                found.append(
                    Finding("MM004", "low", rel, "no OnDemandMemory list line names this module")
                )
            mtext = _read(_safe(root, rel))
            found += _credential_findings(rel, mtext)
            if len(mtext) > AUDIT_CAP_CHARS:
                found.append(
                    Finding(
                        "MM009",
                        "low",
                        rel,
                        f"the module is {tokens(mtext):,} tokens, too large to check by "
                        "section; split it at ### headings",
                    )
                )
                continue
            for section in parse(mtext).sections or [Section(name, mtext)]:
                flat = not any(_H3.match(line) for line in section.text.splitlines())
                size = tokens(section.text)
                if size > GRANULARITY_TOKENS and flat:
                    found.append(
                        Finding(
                            "MM009",
                            "low",
                            rel,
                            f"'{section.title}' is {size:,} tokens with no H3 subheading",
                        )
                    )
        found += drift(root, layout)
    return found


def suggestion(root: str, memory_file: str, budget: int = DEFAULT_BUDGET) -> str:
    """The hint (decision 4): only when the unsplit core is over budget or volatile, and only
    when /memory apply would move something. A file over AUDIT_CAP_CHARS is judged by its size
    alone. "" on any refusal: a hint never stops a turn or a command."""
    main = layouts(memory_file)[0]
    try:
        path = _safe(root, main.source)
        if not os.path.isfile(path):
            return ""
        if os.path.getsize(path) > AUDIT_CAP_CHARS:
            with open(path, encoding="utf-8", errors="replace", newline="") as f:
                head = f.read(4_096)
            size = tokens(_read(path))
            if is_stub_text(head) or size <= budget:
                return ""
            return (
                f"{main.source} is about {size:,} tokens, over the {budget:,} budget; "
                "/memory apply shows what would move"
            )
        plan = plan_split(root, main)
    except (OSError, ToolError):
        return ""
    if plan is None or plan.already_stub or plan.blocked or not plan.modules:
        return ""
    over = plan.core_before - budget
    if over > 0:
        return (
            f"{main.source} core is {over:,} tokens over budget, /memory apply would bring it to "
            f"{plan.core_after:,}"
        )
    if volatile_findings(main.source, plan.source_text):
        return (
            f"{main.source} holds volatile sections, /memory apply would bring its core to "
            f"{plan.core_after:,} tokens"
        )
    return ""
