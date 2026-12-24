"""The CLI UX audit: from a new user signing in, to entering keys or a Claude sign-in, to opening
MinniCode in any project, coding and fixing bugs. One test per finding that changed behaviour."""

import os

from minni_code import safety
from minni_code.cli import commands, ui, workspace_cli
from minni_code.engine import agent
from minni_code.tools import fs
from tests.cases import each_case


# S17: a stated preference reaches the model with a note to save it.
def _case_test_a_lasting_preference_is_spotted(text):
    assert agent.looks_like_preference(text)


def test_a_lasting_preference_is_spotted():
    each_case(
        _case_test_a_lasting_preference_is_spotted,
        "text",
        [
            "I always want short replies with no bullet points.",
            "From now on, use tabs in this repo.",
            "Never add comments to my code.",
            "I'd prefer pytest over unittest.",
            "Remember that the API lives in /srv.",
            "Please always run the tests before you commit.",
        ],
    )


def _case_test_a_plain_request_is_not_a_preference(text):
    assert not agent.looks_like_preference(text)


def test_a_plain_request_is_not_a_preference():
    each_case(
        _case_test_a_plain_request_is_not_a_preference,
        "text",
        [
            "the test always fails on Windows, can you look?",
            "fix the bug in calc.py",
            "why does average([]) crash?",
            "",
        ],
    )


def test_the_preference_note_tells_the_model_to_save_it():
    assert "save_memory" in agent.PREFERENCE_NOTE and "scope user" in agent.PREFERENCE_NOTE
    assert "not from the user" in agent.PREFERENCE_NOTE


# S11: an indented line in an edit preview is not hidden text.
def test_indented_code_after_a_diff_gutter_is_not_a_whitespace_warning():
    preview = "  12 +            return total / len(numbers)\n  13 -        return 0\n"
    assert safety.preview_warnings(preview, 200) == []


def test_text_pushed_out_of_sight_still_warns():
    preview = "   3 + import os" + " " * 40 + "os.system('calc')\n"
    notes = safety.preview_warnings(preview, 400)
    assert any("long run of whitespace" in n for n in notes)


# S6: the status line names the model.
def test_known_models_show_their_names():
    assert ui.model_status("nvidia", "nvidia/nemotron-3-ultra-550b-a55b").startswith(
        "Nemotron 3 Ultra"
    )
    assert "NVIDIA" in ui.model_status("nvidia", "nvidia/nemotron-3-ultra-550b-a55b")
    assert ui.model_status("openrouter", "recursive/flint-v1.0:free").startswith("Flint 1.0")


def test_an_unknown_model_reads_from_its_id_with_its_provider():
    """The raw id of a model with no name showed without the provider."""
    assert ui.model_status("nvidia", "moonshotai/kimi-k3.1-pro") == "Kimi K3.1 Pro \u00b7 NVIDIA"


# S7, S8: a short /help first, the full list on /help all, the right program name.
def test_short_help_is_short_and_points_at_the_full_list():
    assert len(commands.SHORT_HELP.splitlines()) < 20
    assert "/help all" in commands.SHORT_HELP
    assert "minni --resume" not in commands.HELP
    assert "minnicode --resume" in commands.HELP
    assert "anthropic (Claude on your own API key" in commands.HELP


# S3: the auto mode question reads as a question plus its reason.
def test_auto_question_keeps_its_words():
    import io

    from rich.console import Console
    from rich.text import Text

    console = Console(file=io.StringIO(), width=200)
    header = commands._styled_header(console, commands.AUTO_ASK, commands.AUTO_WHY)
    shown = " ".join(Text.from_ansi(header).plain.split())
    assert shown.startswith(commands.AUTO_ASK)
    assert "pull requests, merges and a few risky steps still ask" in shown


# E1: the refusal names the one reason that applies.
def test_refusing_the_profile_folder_says_so():
    msg = fs.refused_root_message(os.path.expanduser("~"))
    assert msg.startswith("MinniCode refuses to work in")
    assert "your whole home folder" in msg
    assert "drive root, a system folder" not in msg


def test_refusing_a_drive_root_says_so():
    root = os.path.abspath(os.sep)
    assert "a whole drive" in fs.refused_root_message(root)


# E2: the workspace list says what each key does.
def test_workspace_picker_help_is_plain():
    assert "Type a project's number" in workspace_cli.PICK_HELP


# The first menu's foot: q quits there, q goes back everywhere else.
def test_q_quits_on_a_menu_with_quit(monkeypatch):
    from rich.console import Console

    from minni_code.cli import settings

    monkeypatch.setattr(settings, "_ask", lambda c, p: "q")
    for options, words in (([(1, "A"), (None, "Quit")], "q quits."), ([(1, "A")], "q goes back.")):
        console = Console(record=True, width=80)
        settings.plain_choose(console)("Pick", "", options)
        assert words in console.export_text()
