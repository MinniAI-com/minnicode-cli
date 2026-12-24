"""The help is rendered from the user docs by scripts/render/render_help.py into one file per
product. The terminal's (_generated/help_index.py) is fresh, holds every entry of its support
runbook, leaves out what is for MinniCode's developers, and ships in the package.
It never explains what only MinniCode Desktop has (Desktop has its own file). Desktop's file has the
same checks beside its own tests."""

import importlib.util
import re
import sys
from pathlib import Path

from minni_code._generated.help_index import SECTIONS as CLI
from minni_code.help import search
from tests.cases import each_case

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location(
    "render_help", ROOT / "scripts" / "render" / "render_help.py"
)
render = importlib.util.module_from_spec(spec)
sys.modules["render_help"] = render
spec.loader.exec_module(render)

RUNBOOK = "docs/SUPPORT.md"
# What only MinniCode Desktop has, by the words the docs use for it.
DESKTOP_ONLY = re.compile(
    r"\b[Ff]leets?\b|Safe Room|\b[Pp]laybooks?\b|[Nn]ight shift|\b[Pp]ipelines\b|MinniBrowser"
    r"|Tools tab|[Bb]acklog|[Mm]erge queue|minnicode serve"
)
# The three places the terminal names them, to say they are in Desktop.
POINTERS = (
    "guide/minnicode-desktop-preview",
    "support-runbook/agent-fleets-are-in-minnicode-desktop-only",
    "support-runbook/agent-fleets-and-playbooks-are-in-minnicode-desktop-only",
)


def _support_entries(source: str) -> list:
    """Every `### ` heading of a runbook outside a code block, with its `## ` section."""
    found, fence, section = [], False, ""
    for line in (ROOT / source).read_text(encoding="utf-8").splitlines():
        if line.lstrip().startswith("```"):
            fence = not fence
        if fence:
            continue
        if line.startswith("## "):
            section = line[3:].strip()
        elif line.startswith("### "):
            found.append((section, line[4:].strip()))
    return found


ENTRIES = _support_entries(RUNBOOK)
# Zero-width marks, bidirectional controls and the byte order mark.
_HIDDEN = ((0x200B, 0x200F), (0x202A, 0x202E), (0x2066, 0x2069), (0xFEFF, 0xFEFF))


def test_the_index_is_a_fresh_render_of_the_docs():
    assert "help_index.py" in render.products()  # Desktop's too, where its package is
    for name in render.products():
        shipped = render.target_of(name).read_text(encoding="utf-8")
        assert shipped == render.render(name), "run: python scripts/render/render_help.py"
    assert render.main(["--check"]) == 0


def test_every_runbook_entry_is_a_section_of_its_own():
    titles = {s[1] for s in CLI if s[2] == RUNBOOK}
    assert len(ENTRIES) > 300
    for _, heading in ENTRIES:
        title = render._without_refs(heading).strip()
        assert title in titles or f"{title} (part 1 of" in " ".join(titles), heading


def test_sections_are_small_and_their_ids_unique():
    assert len({s[0] for s in CLI}) == len(CLI)
    assert all(len(s[4]) <= render.PART_CHARS for s in CLI)
    assert {s[2] for s in CLI} == {"README.md", "docs/GUIDE.md", "docs/SUPPORT.md"}


def test_the_terminals_help_only_points_at_what_desktop_alone_has():
    """Move the text to Desktop's own guide or runbook when this fails."""
    named = [s[0] for s in CLI if DESKTOP_ONLY.search(f"{s[1]}\n{s[4]}")]
    assert [sid for sid in named if not sid.startswith(POINTERS)] == []
    assert len(named) == len(POINTERS)


def check_left_out(sections):
    titles = {s[1] for s in sections}
    for dropped in ("For developers", "Running from source (developers)", "8. Testing"):
        assert dropped not in titles
    assert not any(t.startswith(("4. Components", "10. Built")) for t in titles)
    text = "\n".join(s[1] + "\n" + s[4] for s in sections)
    assert not re.search(r"tests/(\w+/)*test_", text)
    assert not re.search(r"`[^`\n]*\.(?:py|tsx?|mjs)`", text)
    assert not re.search(r"\bdesign/", text)
    # A dropped parenthesis never leaves its punctuation on a line of its own.
    assert not re.search(r"\n[ \t]*[.,;:]", text)
    # A sentence about the code itself (its constants, its tests) is left out.
    assert "NOT_DECISIONS" not in text and "string literal is listed in the test" not in text
    assert f"{render.CODE_WORDS}, {render.CODE_WORDS}" not in text
    return text


def test_developer_sections_and_references_are_left_out():
    text = check_left_out(CLI)
    assert "`core.hooksPath`" in text  # a git setting a user types is kept


def test_the_reference_rule():
    clean = render._without_refs
    assert clean("Refused by name (`tests/safety/test_keys.py`).") == "Refused by name."
    assert clean("`llm/plan.py` holds the models.") == "MinniCode's code holds the models."
    assert clean("Run `minnicode diagnose` (`diagnose.py`).") == "Run `minnicode diagnose`."
    kept = "Edit `~/.minni_code/config.json` or `.minnicode.json`; the branch is `fleet/<id>`."
    assert clean(kept) == kept
    assert not render.developer_ref("`memory/`")
    assert render.developer_ref("`extensions.current`")
    for setting in ("`core.hooksPath`", "`http.extraHeader`", "`minnicode.enginePath`"):
        assert not render.developer_ref(setting)
    # A folder of the package shares its name with git's `core` section and with an MCP
    # `server`: only a module or a name that is really in the folder is MinniCode's.
    for kept in ("`core.autocrlf`", "`core.worktree`", "`server.tool`"):
        assert not render.developer_ref(kept)
    assert render.developer_ref("`core.config`") and render.developer_ref("`llm.plan`")


def test_a_parenthesis_on_its_own_line_takes_its_line_break():
    clean = render._without_refs
    assert clean("before any model sees it\n(`child_rules.refused`). These") == (
        "before any model sees it. These"
    )
    assert clean("a list\n(`fs.refused_location`), and more") == "a list, and more"
    assert clean("a line\n(`fs.refused_location`) goes on") == "a line\ngoes on"


def test_a_sentence_holding_two_references_is_left_out():
    text = (
        "Fleets keep a record. Every kind in `src/minni_code/` has a reader in `redact.KINDS`.\n"
        "It reads in Desktop."
    )
    assert render._without_refs(text) == "Fleets keep a record. It reads in Desktop."
    row = "| `planned` | `subagent.run` and `sessions.save` | the task ids |"
    assert render._without_refs(row).startswith("| `planned` |")


def test_program_code_blocks_are_left_out_and_commands_kept():
    box = chr(0x2500) * 30
    lines = ["Install:", "```", "minnicode update", "```", "```python", "import os", "```"]
    lines += ["```", f"PLAN {box}", "```", "After."]
    body = render._clean_body(lines)
    assert "minnicode update" in body and "import os" not in body
    assert "PLAN" not in body and body.endswith("After.")


def test_no_em_dashes_or_hidden_characters():
    text = "".join(render.target_of(n).read_text(encoding="utf-8") for n in render.products())
    assert chr(0x2014) not in text
    hidden = "[" + "".join(f"{chr(a)}-{chr(b)}" for a, b in _HIDDEN) + "]"
    assert not re.search(hidden, text)


def test_the_index_ships_in_the_package():
    from setuptools import find_packages

    found = find_packages(where=str(ROOT / "src"), include=["minni_code*"])
    assert "minni_code._generated" in found
    # A plain module: the wheel takes it as code, and PyInstaller follows the import from
    # tools/help_tools.py, so neither needs a data-file entry.
    assert render.target_of("help_index.py").is_file()


def _case_test_every_runbook_entry_is_found_by_its_own_title(chunk):
    for _, heading in ENTRIES[chunk::4]:
        title = render._without_refs(heading).strip()
        top = [s.title for s in search.search(title, 3)]
        assert any(t == title or t.startswith(f"{title} (part ") for t in top), (heading, top)


def test_every_runbook_entry_is_found_by_its_own_title():
    each_case(_case_test_every_runbook_entry_is_found_by_its_own_title, "chunk", range(4))
