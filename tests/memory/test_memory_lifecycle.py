"""memory/lifecycle.py: the one rulebook for whose a memory is and whether it is still good."""

import re
from pathlib import Path

from minni_code.memory import lifecycle, memorydir, signing
from minni_code.memory.lifecycle import Whose
from tests.cases import each_case

SRC = Path(__file__).resolve().parents[2] / "src"


def _case_whose(meta, expected):
    assert lifecycle.whose(meta) is expected


def test_whose():
    each_case(
        _case_whose,
        "meta, expected",
        [
            ({"by": "you", signing.SIGNED: True}, Whose.PERSON),
            ({"by": "you", signing.SIGNED: False}, Whose.OUTSIDE),
            ({"by": "you"}, Whose.OUTSIDE),  # never signed is never trusted
            (
                {"by": "you", "sig": "a forged line"},
                Whose.OUTSIDE,
            ),  # the file's own lines say nothing
            ({"by": "model"}, Whose.MODEL),
            ({"by": "model", signing.SIGNED: True}, Whose.MODEL),
            ({}, Whose.UNKNOWN),
            ({"by": ""}, Whose.UNKNOWN),
            ({"by": "someone"}, Whose.UNKNOWN),
        ],
    )


def _case_never(meta, sources_off, expected):
    assert lifecycle.never_the_models(meta, sources_off) is expected


def test_never_the_models():
    each_case(
        _case_never,
        "meta, sources_off, expected",
        [
            ({"by": "you", signing.SIGNED: True}, False, True),
            ({"by": "you"}, True, True),
            ({"by": "model"}, False, False),
            ({}, False, True),  # saved before provenance counts as the person's
            ({}, True, False),  # with Memory sources off, none cannot be told from the model's
        ],
    )


def test_changed_outside_needs_a_key_and_a_file_found_unsigned():
    found_unsigned = {"by": "you", signing.SIGNED: False}
    assert lifecycle.changed_outside(found_unsigned, has_key=True)
    assert not lifecycle.changed_outside(found_unsigned, has_key=False)
    assert not lifecycle.changed_outside({"by": "you", signing.SIGNED: True}, has_key=True)
    assert not lifecycle.changed_outside({"by": "you"}, has_key=True)  # not read from a file
    assert memorydir.changed_outside(found_unsigned, has_key=True)


def test_upkeep_keeps_its_names():
    from minni_code.memory import upkeep

    assert upkeep.due is lifecycle.judge
    assert upkeep.files_gone is lifecycle.files_gone
    assert (upkeep.FADE_DAYS, upkeep.FADE_SESSIONS) == (
        lifecycle.FADE_DAYS,
        lifecycle.FADE_SESSIONS,
    )


# A memory's `by` compared anywhere but the rulebook. `by` also names who answered a fleet's
# question (fleet/), which is not a memory, so the folders below are the ones that hold memories.
_BY = re.compile(
    r"""(\.get\(\s*["']by["']\s*\)|\[\s*["']by["']\s*\])\s*(==|!=|\bin\b|\bis\b)"""
    r"""|\bnot\s+[\w.]+\.get\(\s*["']by["']\s*\)"""
    r"""|\bby\s*(==|!=)\s*["'](you|model)["']"""
    r"""|\.by\s*(==|!=)"""
)
_FOLDERS = tuple(f"minni_code/{f}" for f in ("memory", "tools", "engine", "cli"))
# The file format itself: reading and writing the line, never deciding whose a memory is.
_FORMAT = {
    ("minni_code/memory/memorydir.py", 'if by == "model":'),  # the origin of a save being written
    (
        "minni_code/memory/memorydir.py",
        'outside = origin.outside or (by == "model" and before.get("outside") == "yes")',
    ),
    # parse: ask signing for the signature
    ("minni_code/memory/memorydir.py", 'if meta.get("by") == "you" or signing.key() is not None:'),
    (
        "minni_code/memory/memorydir.py",
        'elif origin is None or origin.by != "you":',
    ),  # who is saving now
    (
        "minni_code/memory/signing.py",
        'if meta.get("by") != "you" or path.is_symlink():',
    ),  # signs once, at upgrade
    (
        "minni_code/memory/signing.py",
        'if meta.get("by") == "you" or path.is_symlink() or verify(text):',
    ),  # signs the rest once, never a `by: you` file left unsigned
}


def _decided_elsewhere(folders) -> list:
    found = []
    for folder in folders:
        files = sorted((SRC / folder).rglob("*.py"))
        assert files, folder  # a folder that moved away would pass with nothing read
        for path in files:
            rel = path.relative_to(SRC).as_posix()
            if rel == "minni_code/memory/lifecycle.py":
                continue
            for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
                if _BY.search(line) and (rel, line.strip()) not in _FORMAT:
                    found.append(f"{rel}:{number}: {line.strip()}")
    return found


def test_whose_a_memory_is_is_decided_only_in_the_rulebook():
    """Invariant: whose a memory is, and whether it is still good, is decided
    in memory/lifecycle.py and nowhere else."""
    found = _decided_elsewhere(_FOLDERS)
    assert not found, "ask memory/lifecycle.py instead:\n" + "\n".join(found)


def test_the_check_would_catch_a_new_copy_of_the_rule():
    for line in (
        'if meta.get("by") == "you":',
        "if meta.get('by') != 'model' or x:",
        'if not meta.get("by") and y:',
        'by_you = row.by == "you"',
        'if meta["by"] in ("you", "model"):',
    ):
        assert _BY.search(line), line
