"""Claude Code's installed plugins, found where they are: what each would add, what is never used,
and the digest the yes is pinned to."""

import json
import os

import pytest

from minni_code.custom import plugins
from minni_code.custom.plugins import layout as found_mod
from minni_code.custom.plugins import state
from tests.custom import plugin_fixtures as fx


@pytest.fixture
def dirs(tmp_path, monkeypatch):
    return fx.home(tmp_path, monkeypatch)


def test_nothing_installed_finds_nothing_and_says_nothing(dirs):
    assert plugins.scan() == ([], [])


def test_an_installed_plugin_is_found_with_its_parts(dirs):
    claude, _ = dirs
    root = fx.plugin(
        claude,
        skills={"brainstorming": "Ask.", "writing-plans": "Plan."},
        commands={"brainstorm": "Deprecated."},
        mcp={"context7": {"type": "http", "url": "https://mcp.context7.com/mcp"}},
    )
    (found,) = plugins.found()
    assert found.id == "superpowers@superpowers-marketplace"
    assert (found.name, found.version, found.author) == ("superpowers", "5.0.7", "Jo Author")
    assert found.source == "claude" and found.where == "superpowers-marketplace"
    assert found.path == root
    assert found.skill_names == ["brainstorming", "writing-plans", "brainstorm"]
    assert found.parts.mcp == ("context7",)
    assert "hooks (never run)" in found.parts.not_used
    assert found.parts.agents == ("agents/reviewer.md",) and "agents/reviewer.md" in found.files
    assert "agent reviewer" in found.library_names
    assert not found.on and not found.changed and found.new and not found.problem
    assert "hooks/hooks.json" not in found.files
    card = found.card()
    for word in ("superpowers 5.0.7 by Jo Author", str(root), "/brainstorming", "context7"):
        assert word in card
    assert "Not used: hooks (never run)" in card


def test_the_digest_covers_the_files_used_and_nothing_else(dirs):
    claude, _ = dirs
    root = fx.plugin(claude)
    before = plugins.found()[0].digest
    fx.write(root / "README.md", "changed")
    fx.write(root / "hooks" / "hooks.json", "{}")
    fx.write(root / "scripts" / "run.sh", "changed")
    assert plugins.found()[0].digest == before
    fx.write(root / "agents" / "reviewer.md", "changed")  # an agent is offered: in the digest
    assert plugins.found()[0].digest != before
    before = plugins.found()[0].digest
    fx.write(root / "skills" / "brainstorming" / "SKILL.md", "---\n---\nNew text.\n")
    after = plugins.found()[0].digest
    assert after != before
    fx.skill(root, "extra", "x", "More.")
    assert plugins.found()[0].digest != after


def test_a_broken_list_finds_nothing_and_says_so(dirs):
    claude, _ = dirs
    fx.write(claude / "plugins" / "installed_plugins.json", '{"plugins": [1, 2]}')
    found, notes = plugins.scan()
    assert found == [] and "form MinniCode does not read" in notes[0]
    fx.write(claude / "plugins" / "installed_plugins.json", "not json")
    found, notes = plugins.scan()
    assert found == [] and notes


def test_one_turned_off_in_claude_code_or_not_the_users_is_not_offered(dirs):
    claude, _ = dirs
    fx.plugin(claude)
    fx.plugin(claude, "remotion", "remotion", "4.0.537")
    fx.write(
        claude / "settings.json",
        json.dumps({"enabledPlugins": {"remotion@remotion": False}}),
    )
    assert [p.name for p in plugins.found()] == ["superpowers"]
    listed = claude / "plugins" / "installed_plugins.json"
    data = json.loads(listed.read_text(encoding="utf-8"))
    data["plugins"]["superpowers@superpowers-marketplace"][0]["scope"] = "project"
    fx.write(listed, json.dumps(data))
    assert plugins.found() == []


def test_a_missing_folder_is_a_note(dirs):
    claude, _ = dirs
    root = fx.plugin(claude)
    import shutil

    shutil.rmtree(root)
    found, notes = plugins.scan()
    assert found == [] and "not a folder" in notes[0]


def test_a_skill_reached_through_a_link_is_never_read(dirs, tmp_path):
    claude, _ = dirs
    root = fx.plugin(claude)
    outside = fx.write(tmp_path / "secret" / "SKILL.md", "outside text")
    try:
        os.symlink(outside.parent, root / "skills" / "linked", target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("this account cannot make links")
    assert "linked" not in plugins.found()[0].skill_names


def test_mcp_servers_come_from_the_mcp_file_or_the_manifest(dirs):
    claude, _ = dirs
    root = fx.plugin(claude, mcp={"one": {"command": "bun", "args": ["run"]}})
    manifest = json.loads((root / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))
    manifest["mcpServers"] = {"two": {"url": "https://example.com/mcp"}}
    fx.write(root / ".claude-plugin" / "plugin.json", json.dumps(manifest))
    assert set(plugins.found()[0].parts.mcp) == {"one", "two"}


def test_a_manifest_path_that_leaves_the_plugin_is_not_followed(dirs):
    claude, _ = dirs
    root = fx.plugin(claude, mcp=None)
    manifest = json.loads((root / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))
    manifest["mcpServers"] = "../../elsewhere.json"
    fx.write(root / ".claude-plugin" / "plugin.json", json.dumps(manifest))
    assert plugins.found()[0].mcp_files == ()


def test_the_state_lives_in_minnicodes_home(dirs):
    claude, minni = dirs
    fx.plugin(claude)
    (found,) = plugins.found()
    plugins.turn_on(found.id, shown=found.digest)
    saved = json.loads((minni / state.FILE).read_text(encoding="utf-8"))
    assert saved["plugins"][found.id]["digest"] == found.digest
    assert (minni / state.SEEN_FILE).is_file()


def test_a_big_file_is_not_read(dirs, monkeypatch):
    claude, _ = dirs
    fx.plugin(claude, skills={"big": "x" * 2000})
    monkeypatch.setattr(found_mod, "MAX_FILE_BYTES", 1000)
    (found,) = plugins.found()
    assert "could not be read" in found.problem
