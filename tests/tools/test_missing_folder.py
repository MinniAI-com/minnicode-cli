"""A folder the person names that is not there is looked for by name, and the tool's error names
what it found (asked to read "C:Apps/Minnicode", a model got "No such directory" five times
and read MinniCode's running copy instead of the folder the person meant)."""

import os

import pytest

from minni_code.memory import loader
from minni_code.tools import fs, search, shell
from minni_code.tools.fs import ToolError
from tests.cases import each_case


@pytest.fixture
def apps(tmp_path):
    """tmp/Apps holds Org/MinniCode (the repo) and a running copy beside it."""
    apps = tmp_path / "Apps"
    (apps / "Org" / "MinniCode" / "src" / "minni_code").mkdir(parents=True)
    (apps / "Org" / "MinniCode-live-d046f51" / "src" / "minni_code").mkdir(parents=True)
    (apps / "Other").mkdir()
    return apps


def _error(call) -> str:
    with pytest.raises(ToolError) as e:
        call()
    return str(e.value)


def _case_test_every_folder_tool_names_the_folder_two_levels_down(tool, apps):
    root = str(apps / "Other")
    asked = str(apps / "Minnicode")
    calls = {
        "list_dir": lambda: fs.list_dir(root, asked),
        "glob": lambda: search.glob(root, "**/*.py", asked),
        "search_files": lambda: search.search_files(root, pattern="def ", path=asked),
        "repo_map": lambda: search.repo_map(root, asked),
        "run_shell": lambda: shell.run_shell(root, "dir", cwd=asked),
    }
    text = _error(calls[tool])
    assert text.startswith(f"No such directory: {asked}.")
    assert str(apps / "Org" / "MinniCode") in text
    assert "MinniCode-live" not in text  # the running copy is not the folder named
    assert "ask them" in text and "Never work in a different folder in its place" in text


def test_every_folder_tool_names_the_folder_two_levels_down(apps):
    each_case(
        _case_test_every_folder_tool_names_the_folder_two_levels_down,
        "tool",
        ["list_dir", "glob", "search_files", "repo_map", "run_shell"],
        apps=apps,
    )


def test_case_and_spaces_do_not_matter(apps):
    base, found = fs.find_folders(str(apps / "minni code"))
    assert base == str(apps) and found == [str(apps / "Org" / "MinniCode")]


def test_nothing_found_says_to_ask(apps):
    text = _error(lambda: fs.list_dir(str(apps), str(apps / "NoSuchThing")))
    assert f"No folder named 'NoSuchThing' within 3 levels of {apps}" in text
    assert "Ask the person where it is" in text


def test_a_missing_parent_searches_from_the_nearest_folder_that_exists(apps):
    base, found = fs.find_folders(str(apps / "gone" / "deeper" / "MinniCode"))
    assert base == str(apps) and found == [str(apps / "Org" / "MinniCode")]


def test_hidden_noise_deep_and_linked_folders_are_skipped(apps, tmp_path):
    for skipped in (".cache/MinniCode", "node_modules/MinniCode", "a/b/c/MinniCode"):
        (apps / skipped).mkdir(parents=True)
    _, found = fs.find_folders(str(apps / "Minnicode"))
    assert found == [str(apps / "Org" / "MinniCode")]
    target = tmp_path / "elsewhere" / "MinniCode"
    target.mkdir(parents=True)
    try:
        os.symlink(tmp_path / "elsewhere", apps / "link", target_is_directory=True)
    except (OSError, NotImplementedError):
        return  # no symlink right on this machine: the rest is proven
    _, found = fs.find_folders(str(apps / "Minnicode"))
    assert str(apps / "link" / "MinniCode") not in found


def test_a_refused_place_is_never_offered(apps, monkeypatch):
    real = fs.refused_location
    monkeypatch.setattr(fs, "refused_location", lambda p: "refused" if "Org" in p else real(p))
    _, found = fs.find_folders(str(apps / "Minnicode"))
    assert found == []


def test_the_search_stops_after_its_visit_cap(apps, monkeypatch):
    for n in range(30):
        (apps / f"f{n:02d}").mkdir()
    monkeypatch.setattr(fs, "FIND_VISITS", 10)
    _, found = fs.find_folders(str(apps / "Minnicode"))
    assert found == []  # Org sorts after the first ten


def test_the_session_facts_say_the_named_folder_wins():
    assert "never another folder in its place" in loader.FOLDERS_LINE
    line = loader.self_line()
    assert "unless they name a folder: then that folder" in line
    # A question about the person's own project never sends it to MinniCode's source (on Haiku,
    # a question about "the approval gate" made it search MinniCode's own code).
    assert "questions are about the person's own project" in line
