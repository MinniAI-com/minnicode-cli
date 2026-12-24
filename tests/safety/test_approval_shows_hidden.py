"""What a person approves is what runs: a character that cannot be seen is in the command, so it
is in the box too, by its number."""

import io

from rich.console import Console

from minni_code import safety
from minni_code.cli import ui
from tests.cases import each_case


def _box(tool, args, preview=""):
    out = io.StringIO()
    safety.print_approval_box(Console(file=out, width=200), tool, args, preview)
    return out.getvalue()


def _case_a_hidden_character_is_shown(char, shown):
    assert f"rm a{shown}b" in _box("run_shell", {"command": f"rm a{char}b"})
    assert f"a{shown}b" in _box("delete_file", {"path": f"a{char}b"}, "")
    assert f"a{shown}b" in ui.tool_label("read_file", {"path": f"a{char}b"})


def test_a_hidden_character_is_shown():
    each_case(
        _case_a_hidden_character_is_shown,
        "char, shown",
        [
            ("\u200b", "[U+200B]"),
            ("\u202e", "[U+202E]"),
            ("\u00a0", "[U+00A0]"),
            ("\u3164", "[U+3164]"),
            ("\u00ad", "[U+00AD]"),
            ("\ufe0f", "[U+FE0F]"),
            ("\r", "[U+000D]"),
            ("\x1b", "[U+001B]"),
            ("\U000e0041", "[U+E0041]"),
            ("\U000e0101", "[U+E0101]"),
        ],
    )


def test_an_edit_shows_them_and_leaves_an_emoji_and_windows_line_ends_alone():
    diff = "@@ -1 +1 @@\n-a = 1\r\n+a = 1 # \u2764\ufe0f \u202e x\r\n"
    said = _box("edit_file", {"path": "a.py"}, diff)
    assert "# \u2764\ufe0f [U+202E] x" in said and "U+000D" not in said and "U+FE0F" not in said


def test_an_app_gets_the_same_text():
    assert safety._remote_preview("a\r\nb\u200b") == "a\nb[U+200B]"
    row = safety._remote_diff("write_file", {"content": "x\u200b"}, "")["rows"][0]
    assert row["text"] == "x[U+200B]"
