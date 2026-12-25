"""The always-on memory states what MinniCode is and how it works, in one cache-stable file
laid out as the interface's identity core."""

from minni_code.memory import _always_on_prompt, load_system_prompt


def test_identity_and_origin_are_stated():
    prompt = load_system_prompt()
    first = prompt.splitlines()[0]
    assert "MinniCode, the low-cost, open-model coding agent" in first
    assert "created by Minni AI, " in first and "Corp" not in first
    assert "Minni.ai" not in first
    assert "any model the user picks, including free ones" in first
    assert "free open models" not in first  # never "free" as the description
    assert "Never claim to be Claude, ChatGPT" in prompt


def test_environment_facts_the_model_needs_are_present():
    prompt = _always_on_prompt()
    for phrase in (
        "any other folder on this machine by an absolute path",
        "/undo",
        "look like secrets",
        "protected paths",
        "PROJECT MEMORY",
        "update_todos",
        "search_files",
        "run_tests",
        "25 tool round trips",
        "never claim tests pass without running them",
        "MINNICODE MEMORY",
    ):
        assert phrase in prompt, phrase


def test_always_on_prompt_has_no_em_dashes_or_markers():
    prompt = _always_on_prompt()
    assert "—" not in prompt
    # The render markers fence the generated block in the file; the model never sees them.
    assert "<!--" not in prompt
