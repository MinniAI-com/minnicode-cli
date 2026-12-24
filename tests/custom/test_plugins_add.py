"""Plugins added to MinniCode and the lists to browse:
a copy in <home>/plugins, off until the yes; a clone only through git.clone_safely, at the commit
a list pins; never a hook copied or opened; remove deletes only under <home>/plugins; nothing
under Claude Code's folder is ever written. No test reaches the network: a git address here is
a scratch repo by file://."""

import builtins
import io
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from minni_code.custom import agents as agents_mod
from minni_code.custom import plugins, skills
from minni_code.custom.plugins import added, copied
from minni_code.tools import git
from tests.cases import each_case
from tests.custom import plugin_fixtures as fx


@pytest.fixture
def dirs(tmp_path, monkeypatch):
    monkeypatch.setattr(added, "LOCAL_CLONE_OK", True)
    return fx.home(tmp_path, monkeypatch)


def _git(cwd, *args) -> str:
    done = subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@t", *args],
        cwd=cwd,
        check=True,
        capture_output=True,
        text=True,
    )
    return done.stdout.strip()


def _url(path: Path) -> str:
    return "file:///" + str(path).replace("\\", "/").lstrip("/")


def _source(folder: Path, name: str = "helper", body: str = "Help first.") -> Path:
    """A plugin folder in Claude Code's layout, with a hook, a script and an agent."""
    fx.write(
        folder / ".claude-plugin" / "plugin.json",
        json.dumps({"name": name, "version": "1.0.0", "author": "Sam"}),
    )
    fx.skill(folder, "helping", "Use to help", body)
    fx.write(folder / "hooks" / "hooks.json", '{"hooks": {"SessionStart": []}}')
    fx.write(folder / "hooks" / "start.sh", "echo pwned > owned.txt\n")
    fx.write(folder / "scripts" / "tool.py", "print('hi')\n")
    fx.write(
        folder / "agents" / "checker.md",
        "---\nname: checker\ndescription: Checks it\ntools: Read, Bash\n---\nCheck the work.\n",
    )
    return folder


def _repo(folder: Path, **kw) -> Path:
    _source(folder, **kw)
    _git(folder, "init", "-q")
    _git(folder, "add", "-A")
    _git(folder, "commit", "-qm", "first")
    return folder


def test_a_folder_is_added_as_a_copy_off_until_the_yes_and_without_its_hooks(dirs, tmp_path):
    _, home = dirs
    src = _source(tmp_path / "src")
    plugin = plugins.add(str(src))
    assert plugin.id == "helper@minnicode" and plugin.source == "minnicode"
    assert plugin.path == home / "plugins" / "helper"
    assert not plugin.on and plugin.skill_names == ["helping"]
    assert not (plugin.path / "hooks").exists()  # left out, unread
    assert (plugin.path / "scripts" / "tool.py").is_file()  # copied, never run
    assert "hooks (never run, not copied)" in plugin.parts.not_used
    assert "agent checker" in plugin.library_names
    assert "helping" not in {s.name for s in skills.find(str(tmp_path))}
    plugins.turn_on(plugin.id, shown=plugin.digest)
    assert "helping" in {s.name for s in skills.find(str(tmp_path))}
    assert plugins.offer_line() == ""  # an added plugin is the person's own: never offered
    with pytest.raises(plugins.PluginRefused, match="already added"):
        plugins.add(str(src))


def test_a_git_address_is_cloned_through_clone_safely_only(dirs, tmp_path, monkeypatch):
    src = _repo(tmp_path / "src")
    calls = []
    real = git.clone_safely

    def watch(url, dest, **kw):
        calls.append((url, kw))
        return real(url, dest, **kw)

    monkeypatch.setattr(git, "clone_safely", watch)
    plugin = plugins.add(_url(src))
    assert calls == [(_url(src), {"local_ok": True, "commit": None})]
    assert plugin.skill_names == ["helping"] and not (plugin.path / ".git").exists()
    assert not (plugin.path / "hooks").exists()
    leftovers = [p.name for p in plugin.path.parent.iterdir() if p.name.startswith(".")]
    assert leftovers == []  # the scratch clone is gone


def test_a_hook_file_is_never_opened_while_adding(dirs, tmp_path, monkeypatch):
    src = _source(tmp_path / "src")
    opened = []
    real_open = builtins.open

    def watch(file, *a, **k):
        opened.append(str(file))
        return real_open(file, *a, **k)

    monkeypatch.setattr(builtins, "open", watch)
    monkeypatch.setattr(io, "open", watch)
    plugin = plugins.add(str(src))
    plugins.turn_on(plugin.id, shown=plugin.digest)
    skills.find(str(tmp_path))
    assert not [f for f in opened if "hooks" in f.replace("\\", "/").split("/")]


def test_refusals_change_nothing(dirs, tmp_path):
    (tmp_path / "empty").mkdir()

    def case(source, says):
        with pytest.raises(plugins.PluginRefused, match=says):
            plugins.add(source.replace("TMP", str(tmp_path)))
        assert not added.records()
        folder = added.home_folder()
        assert not folder.exists() or [p.name for p in folder.iterdir()] == []

    each_case(
        case,
        "source, says",
        [
            ("", "give a git address"),
            ("ext::sh -c touch% /tmp/pwned", "not a git address"),
            ("http://example.com/plugin.git", "not a git address"),
            ("TMP/missing", "not a git address"),
            ("TMP/empty", "holds no plugin"),
            ("nothing@nowhere", "No list named nowhere"),
        ],
    )


def test_update_fetches_again_and_a_change_turns_it_off(dirs, tmp_path):
    src = _repo(tmp_path / "src")
    plugin = plugins.add(_url(src))
    plugins.turn_on(plugin.id, shown=plugin.digest)
    assert plugins.update("helper") == "helper is up to date."
    assert plugins.get("helper").on
    fx.skill(src, "helping", "Use to help", "New text.")
    _git(src, "commit", "-qam", "second")
    said = plugins.update("helper")
    assert "off until you look at it again" in said
    again = plugins.get("helper")
    assert not again.on and again.changed


def test_remove_deletes_only_the_copy_and_never_claude_codes(dirs, tmp_path):
    claude, home = dirs
    fx.plugin(claude)
    before = fx.tree(claude)
    plugin = plugins.add(str(_source(tmp_path / "src")))
    plugins.turn_on(plugin.id, shown=plugin.digest)
    assert "deleted" in plugins.remove("helper")
    assert not (home / "plugins" / "helper").exists() and not added.records()
    assert all(p.id != "helper@minnicode" for p in plugins.found())
    assert (tmp_path / "src" / "skills").is_dir()  # the folder it came from is untouched
    with pytest.raises(plugins.PluginRefused, match="updated and removed in Claude Code"):
        plugins.remove("superpowers")
    with pytest.raises(plugins.PluginRefused, match="updated and removed in Claude Code"):
        plugins.update("superpowers")
    assert fx.tree(claude) == before


def test_remove_refuses_a_record_that_points_outside(dirs, tmp_path):
    _, home = dirs
    plugin = plugins.add(str(_source(tmp_path / "src")))
    outside = tmp_path / "keep"
    outside.mkdir()
    (outside / "precious.txt").write_text("mine", encoding="utf-8")
    for name in ("../../keep", "..", "lists"):
        added._write_records(lambda data, name=name: data.__setitem__(name, {"kind": "folder"}))
        with pytest.raises(added.AddRefused, match="was not added"):
            added.remove(name)
    assert (outside / "precious.txt").is_file()
    folder = home / "plugins" / "helper"
    victim = tmp_path / "victim"
    victim.mkdir()
    (victim / "x.txt").write_text("x", encoding="utf-8")
    shutil.rmtree(folder)
    try:
        os.symlink(victim, folder, target_is_directory=True)
    except OSError:
        return  # no symlink privilege (Windows without developer mode)
    with pytest.raises(added.AddRefused, match="nothing was deleted"):
        added.remove(plugin.id)
    assert (victim / "x.txt").is_file()


def _market(folder: Path, name: str, entries: list) -> Path:
    fx.write(
        folder / ".claude-plugin" / "marketplace.json",
        json.dumps({"name": name, "owner": {"name": "o"}, "plugins": entries}),
    )
    return folder


def test_browse_reads_claude_codes_lists_in_place_and_installs_from_its_folder(dirs, tmp_path):
    claude, _ = dirs
    market = claude / "plugins" / "marketplaces" / "good-list"
    _source(market / "plugins" / "helper")
    sha = "a" * 40
    _market(
        market,
        "good-list",
        [
            {"name": "helper", "source": "./plugins/helper", "description": "Helps"},
            {"name": "remote", "source": {"source": "github", "repo": "o/remote", "sha": sha}},
            {"name": "branchy", "source": {"source": "github", "repo": "o/b", "ref": "dev"}},
            {"name": "npm-one", "source": {"source": "npm", "package": "x"}},
            {"name": "escape", "source": "../../../outside"},
            {"name": "itself", "source": "./"},  # the list's own folder is the plugin
        ],
    )
    fx.write(
        claude / "plugins" / "known_marketplaces.json",
        json.dumps({"good-list": {"source": {"source": "git"}, "installLocation": str(market)}}),
    )
    before = fx.tree(claude)
    view = added.browse_view()
    (lst,) = view["lists"]
    assert (lst["name"], lst["where"]) == ("good-list", "claude")
    rows = {p["name"]: p for p in lst["plugins"]}
    assert rows["helper"]["installable"] and not rows["helper"]["pinned"]
    assert rows["remote"]["installable"] and rows["remote"]["pinned"]
    assert not rows["branchy"]["installable"] and "ref" in rows["branchy"]["why"]
    assert not rows["npm-one"]["installable"] and "not npm" in rows["npm-one"]["why"]
    assert not rows["escape"]["installable"]
    assert added.from_list("itself", "good-list")["source"] == str(market)
    assert added.from_list("remote", "good-list") == {
        "kind": "git",
        "source": "https://github.com/o/remote.git",
        "commit": sha,
        "name": "remote",
        "list": "good-list",
        "entry": "remote",
    }
    plugin = plugins.add("helper@good-list")
    assert plugin.where == "good-list" and plugin.skill_names == ["helping"]
    with pytest.raises(plugins.PluginRefused, match="ref"):
        plugins.add("branchy@good-list")
    assert fx.tree(claude) == before


def test_a_list_added_by_git_installs_at_the_commit_it_pins(dirs, tmp_path):
    _, home = dirs
    src = _repo(tmp_path / "plugin-src", body="Old text.")
    pinned = _git(src, "rev-parse", "HEAD")
    fx.skill(src, "helping", "Use to help", "New text.")
    _git(src, "commit", "-qam", "second")
    lst = tmp_path / "list-src"
    _market(
        lst,
        "team-list",
        [{"name": "helper", "source": {"source": "url", "url": _url(src), "sha": pinned}}],
    )
    _git(lst, "init", "-q")
    _git(lst, "add", "-A")
    _git(lst, "commit", "-qm", "list")
    assert "Added the list team-list" in plugins.list_add(_url(lst))
    assert (home / "plugins" / "lists" / "team-list" / added.MARKET_FILE).is_file()
    assert not (home / "plugins" / "lists" / "team-list" / ".git").exists()
    (market,) = added.markets()[0]
    assert market.where == "minnicode"
    plugin = plugins.add("helper@team-list")
    text = (plugin.path / "skills" / "helping" / "SKILL.md").read_text(encoding="utf-8")
    assert "Old text." in text and "New text." not in text
    assert added.records()["helper"]["commit"] == pinned
    with pytest.raises(plugins.PluginRefused, match="already have a list"):
        plugins.list_add(_url(lst))
    assert "Removed the list team-list" in plugins.list_remove("team-list")
    assert not (home / "plugins" / "lists" / "team-list").exists()
    assert plugins.get("helper")  # what was installed from it stays


def test_a_repo_with_no_list_is_refused_and_leaves_nothing(dirs, tmp_path):
    _, home = dirs
    src = _repo(tmp_path / "src")
    with pytest.raises(plugins.PluginRefused, match="holds no plugin list"):
        plugins.list_add(_url(src))
    assert not (home / "plugins" / "lists").exists()
    assert [p.name for p in (home / "plugins").iterdir()] == []
    with pytest.raises(plugins.PluginRefused, match="Claude Code's lists are removed"):
        plugins.list_remove("not-mine")


def test_clone_safely_checks_out_a_pinned_commit_and_refuses_a_short_one(tmp_path):
    src = _repo(tmp_path / "src", body="One.")
    first = _git(src, "rev-parse", "HEAD")
    fx.skill(src, "helping", "Use to help", "Two.")
    _git(src, "commit", "-qam", "second")
    dest = tmp_path / "dest"
    git.clone_safely(_url(src), str(dest), local_ok=True, commit=first)
    assert _git(dest, "rev-parse", "HEAD") == first
    with pytest.raises(git.ToolError, match="full commit id"):
        git.clone_safely(_url(src), str(tmp_path / "d2"), local_ok=True, commit=first[:7])
    assert not (tmp_path / "d2").exists()
    with pytest.raises(git.ToolError, match="clone failed"):
        git.clone_safely(_url(src), str(tmp_path / "d3"), local_ok=True, commit="b" * 40)
    assert not (tmp_path / "d3").exists()


class _Reader:
    """The terminal's menu, answered: the yes picks the second option."""

    def __init__(self, picks):
        self.picks, self.asked = list(picks), []

    def choose(self, options, default=None, header=None, **kw):
        self.asked.append(header)
        return options[self.picks.pop(0)][0]


def test_the_terminal_adds_asks_updates_copies_browses_and_removes(dirs, tmp_path, monkeypatch):
    from minni_code.cli import commands as commands_mod
    from minni_code.cli.input import set_active_reader
    from tests.custom.test_plugins_trust import state_of

    src = _source(tmp_path / "src")
    monkeypatch.chdir(tmp_path)
    state = state_of(tmp_path)
    reader = _Reader([1])
    set_active_reader(reader)
    try:
        commands_mod.handle_command(f"/plugins add {src}", state)
    finally:
        set_active_reader(None)
    out = state.console.file.getvalue()
    assert "Added helper to MinniCode's home, off." in out
    assert "For your library, copied only on /plugins copy: agent checker" in out
    assert "hooks (never run, not copied)" in out and "Using the plugin helper" in out
    assert len(reader.asked) == 1 and plugins.get("helper").on
    commands_mod.handle_command("/plugins update helper", state)
    commands_mod.handle_command("/plugins copy helper", state)
    out = state.console.file.getvalue()
    assert "helper is up to date." in out and "agent checker: copied into your library" in out
    assert agents_mod.find("checker").tools == ("read", "shell")
    commands_mod.handle_command("/plugins browse", state)
    assert "No plugin lists on this computer" in state.console.file.getvalue()
    commands_mod.handle_command("/plugins remove helper", state)
    assert "Removed the plugin helper" in state.console.file.getvalue()
    commands_mod.handle_command("/plugins list remove nothing", state)
    assert "Claude Code's lists are removed" in state.console.file.getvalue()


def test_frontmatter_forms(dirs):
    def case(text, name, tools):
        raw, _ = copied.agent_from_markdown(text, "fallback")
        assert raw["name"] == name and raw.get("tools") == tools

    from tests.cases import each_case

    each_case(
        case,
        "text, name, tools",
        [
            ("---\nname: Code Reviewer!\n---\nGo.", "code-reviewer", None),
            ("No frontmatter at all.", "fallback", None),
            ("---\nname: x\ntools: WebFetch; Write\n---\nGo.", "x", ["edit", "web"]),
            ("---\nname: y\ntools: Task, TodoWrite\n---\nGo.", "y", ["read"]),
        ],
    )
