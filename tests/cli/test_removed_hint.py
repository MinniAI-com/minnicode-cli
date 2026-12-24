"""The Try "..." hints that followed the conversation, and Tab typing them, are gone: the input
says "Enter Prompt" all session long, so the code had no caller. Nothing in the package names them
again."""

import pathlib

from minni_code.cli import input as input_mod
from minni_code.cli import ui

GONE = ("conversation_hint", "suggestion_text", "_CURRENT_HINT", "_type_hint", "SUGGESTIONS")
PACKAGE = pathlib.Path(ui.__file__).resolve().parents[2]  # every package under src/


def test_no_module_of_the_package_names_the_removed_hint_code():
    named = [
        f"{path.relative_to(PACKAGE)}: {name}"
        for path in PACKAGE.rglob("*.py")
        if path.name != "report_words.py"  # rendered word list, not code
        for name in GONE
        if name in path.read_text(encoding="utf-8")
    ]
    assert named == []


def test_the_hint_is_enter_prompt_and_tab_has_no_binding_of_its_own():
    assert ui.placeholder(".") == ui.PLACEHOLDER == "Enter Prompt"
    assert not hasattr(ui, "conversation_hint") and not hasattr(input_mod, "_CURRENT_HINT")
