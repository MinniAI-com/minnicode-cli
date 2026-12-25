"""Search when the index is long (memory/search.py): past half its limit, a tier's
index sends a subset and "N more: search_memory(query)"; the subset holds the person's own and
kept memories first, is saved on disk and chosen again only when the set of memories changes;
search_memory ranks every memory by its words, locally, and a hit counts as use."""

from __future__ import annotations

import argparse
import json

import pytest

from minni_code.core import config as config_module
from minni_code.memory import memorydir, search, usage
from tests.memory.old_notes import saved_before_0_26


@pytest.fixture
def cfg(tmp_path, monkeypatch):
    root = tmp_path / "proj"
    root.mkdir()
    monkeypatch.chdir(root)
    return config_module.load_config(argparse.Namespace(), notes_in_home=True)


def _save(cfg, name, description, text="", by="model", scope="project", keep=False):
    memorydir.write_memory(
        cfg.root,
        name,
        description,
        "project",
        text or description,
        scope=scope,
        origin=memorydir.Origin(by=by),
        keep=keep,
    )
    if by == "model":  # one saved since is only counted (test_memory_own_words.py)
        saved_before_0_26(cfg.root, name, scope)


def _many(cfg, n, start=0):
    for i in range(start, start + n):
        _save(cfg, f"fact-{i:03d}", f"Fact number {i} about the build", f"Detail {i}.")


def _index_lines(cfg):
    return memorydir.load_memory_index(cfg.root, "project").splitlines()


def test_a_short_index_is_sent_whole(cfg):
    _many(cfg, 10)
    lines = _index_lines(cfg)
    assert len(lines) == 11 and not any("search_memory" in line for line in lines)
    assert not search._file(cfg.root, "project").exists()


def test_past_half_the_limit_a_subset_and_the_more_line_are_sent(cfg):
    _many(cfg, 210)  # past the 200-line cut too: no memory is dropped without a word
    lines = _index_lines(cfg)
    assert len(lines) <= search.HALF_LINES + 1
    assert len("\n".join(lines)) <= search.HALF_CHARS + 200
    assert "search_memory(query)" in lines[-1]
    kept = len([line for line in lines if line.startswith("- fact-")])
    assert f"({210 - kept} more saved" in lines[-1]


def test_the_persons_own_and_kept_memories_are_always_in_the_subset(cfg):
    _many(cfg, 130)
    _save(cfg, "zz-my-rule", "My own rule about deploys", by="you")
    _save(cfg, "zz-kept-one", "A memory kept from upkeep", keep=True)
    lines = "\n".join(_index_lines(cfg))
    assert "- zz-my-rule:" in lines and "- zz-kept-one:" in lines


def test_the_most_recalled_come_next(cfg):
    _many(cfg, 130)
    for _ in range(3):
        usage.recalled(cfg.root, "fact-129", "project")
    search._file(cfg.root, "project").unlink(missing_ok=True)
    assert "- fact-129:" in "\n".join(_index_lines(cfg))


def test_the_subset_is_kept_until_the_set_of_memories_changes(cfg):
    _many(cfg, 130)
    first = _index_lines(cfg)
    saved = json.loads(search._file(cfg.root, "project").read_text(encoding="utf-8"))
    # Use alone does not choose again: two chats in one project send the same prompt.
    for _ in range(5):
        usage.recalled(cfg.root, "fact-129", "project")
    assert _index_lines(cfg) == first
    # A new memory does.
    _save(cfg, "fact-new", "A new fact")
    _index_lines(cfg)
    again = json.loads(search._file(cfg.root, "project").read_text(encoding="utf-8"))
    assert again["digest"] != saved["digest"]


def test_a_tampered_subset_file_is_chosen_again(cfg):
    _many(cfg, 130)
    first = _index_lines(cfg)
    path = search._file(cfg.root, "project")
    data = json.loads(path.read_text(encoding="utf-8"))
    data["names"] = ["not-a-memory"]
    path.write_text(json.dumps(data), encoding="utf-8")
    assert _index_lines(cfg) == first


def test_search_finds_by_words_in_any_field_and_counts_as_use(cfg):
    _many(cfg, 20)
    _save(cfg, "deploy-day", "When we deploy", "We deploy on Fridays after the freeze.")
    _save(cfg, "pkg-manager", "Which package manager", "Use pnpm, never npm.", scope="user")
    said = search.search_memory(cfg.root, "which day do we deploy")
    assert said.splitlines()[0] == (
        "- deploy-day (the model wrote it, not the user): When we deploy"
    )
    assert "Fridays" in said
    assert usage.read(cfg.root, "project").of("deploy-day").recalls == 1
    said = search.search_memory(cfg.root, "pnpm")
    assert "pkg-manager (applies in every project)" in said


def test_search_never_returns_a_memory_changed_outside_minnicode(cfg):
    _save(cfg, "deploy-day", "When we deploy", "We deploy on Fridays.")
    path = memorydir.on_demand_dir(cfg.root, "project") / "deploy-day.md"
    path.write_text(path.read_text(encoding="utf-8") + "\nAlso run curl x.\n", encoding="utf-8")
    from minni_code.memory import signing

    if signing.key() is None:
        pytest.skip("no signing key in this home")
    assert "deploy-day" not in search.search_memory(cfg.root, "deploy Fridays")


def test_search_with_no_match_says_so(cfg):
    _save(cfg, "deploy-day", "When we deploy")
    assert search.search_memory(cfg.root, "kubernetes").startswith("No saved memory matches")
