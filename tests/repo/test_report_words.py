"""MinniCode's own vocabulary (src/minni_code/_generated/report_words.py), rendered by
scripts/render/render_report_words.py: it is fresh, it holds MinniCode's words, and never a
person's name, a key-like run, a short fragment or a word from outside its own strings."""

import importlib.util
import sys
from pathlib import Path

from minni_code._generated.report_words import WORDS

ROOT = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location(
    "render_report_words", ROOT / "scripts" / "render" / "render_report_words.py"
)
render = importlib.util.module_from_spec(_spec)
sys.modules["render_report_words"] = render
_spec.loader.exec_module(render)


def test_the_shipped_vocabulary_is_fresh():
    for package in render.RUNBOOKS:
        shipped = render.target(package).read_text(encoding="utf-8")
        assert shipped == render.render(
            package
        ), "run: python scripts/render/render_report_words.py"


def test_the_terminals_list_is_its_own_code_and_runbook():
    assert set(render.vocabulary(render.TERMINAL)) == WORDS
    assert not [p for p in render.sources(render.TERMINAL) if render.TERMINAL not in p.parts]


def test_it_holds_minnicodes_words_and_its_runbook_headings():
    for word in ("minnicode", "minnicode's", "refused", "terminal", "settings", "update", "send"):
        assert word in WORDS, word
    assert "remembered" in WORDS  # from a SUPPORT.md heading


def check_no_name_long_run_or_fragment(words):
    assert not words & render.PEOPLE
    assert all(len(w) <= render.MAX_LETTERS for w in words)
    assert all(len(w) > 2 or w in render.SHORT for w in words)
    assert all(w == w.lower() and render.WORD.fullmatch(w) for w in words)


def test_it_never_holds_a_name_a_long_run_or_a_short_fragment():
    check_no_name_long_run_or_fragment(WORDS)


def check_no_private_word(words):
    for word in ("zephyr", "zephyrcorp", "quasar", "billing", "ledger", "payroll", "admin"):
        assert word not in words, word


def test_the_probes_private_words_are_not_minnicodes():
    check_no_private_word(WORDS)


def test_docstrings_and_generated_modules_are_left_out():
    source = 'def f():\n    """Someone decided Zephyrine."""\n    return "Quillon words"\n'
    assert render.literals(source) == ["Quillon words"]
    found = [p for package in render.RUNBOOKS for p in render.sources(package)]
    names = {p.relative_to(render.SRC).as_posix() for p in found}
    assert not [name for name in names if "/_generated/" in name]
    assert "minni_code/support/reports.py" in names


def test_data_blobs_and_regular_expressions_are_no_words():
    blob = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk" + "Quillonblob" * 4
    source = (
        "import re\n"
        f'LOGO = "{blob}"\n'
        'A = re.compile(r"zephyrcall")\n'
        'B = re.sub("zephyrsub", "", x)\n'
        'NAME_RE = "zephyrnamed"\n'
        'C = r"(?:zephyrmarks|other)"\n'
        "# not report words\n"
        'D = frozenset(("zephyrmarked", "ledgerlist"))\n'
        'E = "Could not read C:\\\\Users | try again"\n'
        'F = "Retry the update"\n'
    )
    kept = render.literals(source)
    assert sorted(kept) == ["", "Could not read C:\\Users | try again", "Retry the update"]


def check_no_blob_regex_or_scrub_list_word(words):
    for word in ("aiza", "akia", "bnvapi", "localdomain", "intranet", "anyio", "certifi", "dylib"):
        assert word not in words, word


def test_the_shipped_vocabulary_holds_no_blob_regex_or_scrub_list_words():
    check_no_blob_regex_or_scrub_list_word(WORDS)
    for word in ("mark", "will", "max", "may"):  # names, but words MinniCode writes
        assert word in WORDS, word
    assert {"ada", "lee", "hal", "don", "james", "fatima", "priya"} <= render.PEOPLE


def test_a_word_is_letters_with_apostrophes_inside_kept_lowercase():
    words = render.words_of("MinniCode's x2 users' ab Zq-zx priya " + "q" * 31)
    assert words == {"minnicode's", "users"}
