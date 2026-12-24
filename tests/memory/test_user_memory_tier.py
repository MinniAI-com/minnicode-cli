"""Saved memories in two scopes with one shape: memory/AlwaysOnMemory.md plus
memory/OnDemandMemory/ in the home (user, every project) and under
projects/<slug>/ (project)."""

from types import SimpleNamespace

import pytest

from minni_code.core import config
from minni_code.memory import load_system_prompt, memorydir
from minni_code.tools import memory_tools
from minni_code.tools.fs import ToolError


def _cfg(root):
    return SimpleNamespace(
        root=str(root),
        user_memory_path=None,
        memory_file="MINNI.md",
        test_command=None,
        protected_paths=[],
        provider="nvidia",
        model=None,
    )


def test_user_scope_lands_in_the_home_memory_folder(tmp_path):
    out = memorydir.write_memory(
        str(tmp_path), "prefers-tabs", "tabs", "note", "tabs", scope="user"
    )
    assert "user scope" in out and "new" in out
    assert (memorydir.user_memory_dir() / "OnDemandMemory" / "prefers-tabs.md").is_file()
    assert (memorydir.user_memory_dir() / "AlwaysOnMemory.md").is_file()
    assert not memorydir.index_path(str(tmp_path)).exists()  # project tier untouched
    assert memorydir.user_memory_dir().name == "memory"


def test_read_list_and_delete_across_scopes(tmp_path):
    root = str(tmp_path)
    memorydir.write_memory(root, "proj-fact", "p", "project", "project body")
    memorydir.write_memory(root, "user-fact", "u", "user", "user body", scope="user")
    assert "user body" in memorydir.read_memory(root, "user-fact")
    assert "project body" in memorydir.read_memory(root, "proj-fact")
    assert [m["scope"] for m in memorydir.list_memories(root, "user")] == ["user"]
    assert memorydir.memory_count(root) == 2
    assert "user scope" in memorydir.delete_memory(root, "user-fact")
    assert memorydir.memory_count(root) == 1
    with pytest.raises(ToolError):
        memorydir.read_memory(root, "user-fact")


def test_prompt_shows_user_block_before_project_block(tmp_path):
    root = str(tmp_path)
    memorydir.write_memory(root, "proj-fact", "project line", "project", "x")
    memorydir.write_memory(root, "user-fact", "user line", "user", "y", scope="user")
    prompt = load_system_prompt(_cfg(tmp_path))
    assert prompt.index("MEMORY, USER") < prompt.index("MEMORY (saved in MinniCode")
    assert "user line" in prompt and "project line" in prompt


def test_bad_scope_is_refused_by_tool_and_preview(tmp_path):
    with pytest.raises(ToolError):
        memory_tools.save_memory(str(tmp_path), "a-b", "d", "note", "c", scope="global")
    assert "not a memory scope" in memory_tools.preview_save_memory(
        str(tmp_path), "a-b", "d", "note", "c", scope="global"
    )
    assert "(user scope)" in memory_tools.preview_save_memory(
        str(tmp_path), "a-b", "d", "note", "c", scope="user"
    )


def test_project_home_folder_gets_no_gitignore(tmp_path):
    config.ensure_memory_dir(str(tmp_path))
    home = config.memory_dir(str(tmp_path))
    assert home.is_dir() and not (home / ".gitignore").exists()


def test_a_description_over_the_cap_is_cut_at_a_word_not_refused(tmp_path):
    """Nemotron 3 Ultra: 187, 144, then 134 characters, three refusals in a row
    ("over the 120 cap; shorten it") for the line that only labels a memory."""
    from minni_code.memory import memorydir

    long = "WRONG WAY warning added: kart.py tracks the timer, hud.py shows a red pulsing " * 3
    out = memory_tools.save_memory(str(tmp_path), "wrong-way", long, "project", "the fact")
    assert out.startswith("saved wrong-way")
    saved = "\n".join(
        p.read_text(encoding="utf-8") for p in memorydir.memory_dir(str(tmp_path)).rglob("*.md")
    )
    label = next(line for line in saved.splitlines() if line.startswith("description:"))
    text = label.split(":", 1)[1].strip().strip('"')
    assert 0 < len(text) <= memorydir.MAX_DESCRIPTION_CHARS
    assert long.startswith(text) and not text.endswith((" ", ","))
    assert "the fact" in saved


def test_a_fact_written_in_the_description_with_no_content_is_saved(tmp_path):
    """Nemotron 3 Ultra, three sessions: the whole fact in the description, no
    content, "save_memory needs non-empty content" once or twice before it saved."""
    from minni_code.memory import memorydir

    fact = "The Python game is in KimiRacers; run its tests with python -m pytest -q there, " * 2
    out = memory_tools.save_memory(str(tmp_path), "kimiracers-tests", fact, "project", "")
    assert out.startswith("saved kimiracers-tests")
    saved = "".join(
        p.read_text(encoding="utf-8") for p in memorydir.memory_dir(str(tmp_path)).rglob("*.md")
    )
    assert fact.strip() in saved
    # A sentence under the cap is the fact too (77 characters, refused once, the same day).
    short = "Run tests with: cd KimiRacers && python -m pytest -q"
    assert memory_tools.save_memory(str(tmp_path), "run-tests", short, "project", "").startswith(
        "saved run-tests"
    )
    # A short label with no content is still refused: there is no fact to keep.
    with pytest.raises(ToolError, match="non-empty content"):
        memory_tools.save_memory(str(tmp_path), "empty", "a label", "project", "")
