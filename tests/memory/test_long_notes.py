"""A long AGENTS.md or CLAUDE.md: loaded whole when the model has room for it, else up to the end
of a section, and never with the words that all of it is there. The last rule of a 49,000 character
file used to be lost, and the model said that the notes do not mention it."""

import io
import json

import pytest
from rich.console import Console

from minni_code.cli import commands
from minni_code.core.config import Config, user_home_dir
from minni_code.engine import session_life  # noqa: F401 - it says how much a model takes
from minni_code.llm.limits import ModelLimits
from minni_code.memory import host_notes, loader, routes
from minni_code.memory.compile import LIST_END, LIST_START
from minni_code.safety import AutoApprove

LAST_RULE = "Never merge on a Friday."


def _sections(count, each=2_000):
    """`count` sections of about `each` characters, and a rule in the last one."""
    body = "\n".join("- a rule of this project, one line of it" for _ in range(each // 41))
    parts = [f"## Section {n}\n\n{body}\n" for n in range(1, count + 1)]
    return "# Notes\n\n" + "\n".join(parts) + f"\n## Merging\n\n{LAST_RULE}\n"


@pytest.fixture
def project(tmp_path):
    folder = tmp_path / "shop"
    folder.mkdir()
    return folder


def _cfg(project, window=None, provider="nvidia", model="some/model"):
    if window:
        ModelLimits(user_home_dir()).learn(provider, model, window)
    return Config(provider=provider, model=model, root=str(project))


def test_a_file_the_model_has_room_for_is_loaded_whole(project):
    text = _sections(23)
    assert 45_000 < len(text) < 51_000
    (project / "AGENTS.md").write_text(text)
    for cfg in (_cfg(project), _cfg(project, 131_072), _cfg(project, 1_000_000)):
        prompt = loader.load_system_prompt(cfg)
        assert text.strip() in prompt
        assert "AGENTS.md from its first line to its last" in prompt
        assert "AGENTS.md loaded" in loader.environment_block(cfg)


def test_a_longer_one_ends_with_a_section_and_names_the_rest(project):
    text = _sections(23)
    (project / "AGENTS.md").write_text(text)
    cfg = _cfg(project, 32_768)
    prompt = loader.load_system_prompt(cfg)
    notes = host_notes.load(str(project), cfg)
    lines = text.rstrip().split("\n")
    assert notes.lines == len(lines) and len(notes.text) <= host_notes.room(cfg) == 13_104
    # What is loaded is the file's own lines up to the number that is named, and a section is whole.
    assert notes.text == "\n".join(lines[: notes.shown]).strip()
    assert next(line for line in lines[notes.shown :] if line).startswith("## Section ")
    assert LAST_RULE not in prompt
    merging = lines.index("## Merging") + 1
    assert f"Merging (lines {merging} to {len(lines)})" in prompt
    assert f"only lines 1 to {notes.shown} of {len(lines)} of AGENTS.md" in prompt
    assert f"start_line {notes.shown + 1}" in prompt
    assert "first line to its last" not in prompt and "whole of" not in prompt
    said = loader.environment_block(cfg)
    assert f"AGENTS.md lines 1 to {notes.shown} of {len(lines)} loaded" in said


def test_no_model_gets_less_than_before_and_a_small_local_one_is_not_filled(project):
    (project / "CLAUDE.md").write_text(_sections(23))
    rows = {
        (None, "nvidia"): 51_200,  # its list says no size
        (None, "local"): 12_000,  # a small one drops what does not fit without a word
        (16_384, "local"): 12_000,
        (8_192, "nvidia"): 12_000,
        (200_000, "openrouter"): 80_000,
    }
    got = {}
    for n, (window, provider) in enumerate(rows):
        got[window, provider] = host_notes.room(_cfg(project, window, provider, f"m/{n}"))
    assert got == rows


def test_where_a_file_without_plain_sections_is_cut(project):
    line = "one line of a long text without any heading in it\n"
    code = "```\n# not a heading\n```\n"
    big = "## Small\n\n" + line * 5 + "\n## Big\n\n" + line * 600
    rows = {
        "paragraphs": (line * 20 + "\n") * 40,
        "lines": line * 700,
        "one line": "word " * 8_000,
        "code": (line * 100 + code) * 8,
        "one big section": big,
        "small ones in a big one": "## All\n\n"
        + "".join(f"### Part {n}\n\n{line * 40}\n" for n in range(20)),
    }
    ends = {}
    for name, text in rows.items():
        (project / "AGENTS.md").write_text(text)
        notes = host_notes.load(str(project), _cfg(project, 8_192))
        assert 6_000 <= len(notes.text) <= 12_000, name  # never next to nothing
        assert text.lstrip().startswith(notes.text), name
        ends[name] = text[len(notes.text) :].lstrip("\n").split("\n")[0][:10], notes.left[:24]
    assert ends["small ones in a big one"][0] == "### Part 5"
    assert ends["one big section"][1] == "the rest of Big (lines 2"
    assert ends["lines"][0] == "one line o" and ends["paragraphs"][0] == "one line o"


def test_a_bigger_model_gets_the_rest(project):
    (project / "AGENTS.md").write_text(_sections(23))
    small, large = _cfg(project, 32_768), _cfg(project, 200_000, model="large/one")
    state = _state(small)
    commands._refresh_environment(state)
    assert LAST_RULE not in state.messages[0]["content"]
    state.cfg.model = large.model
    commands._refresh_environment(state)
    assert LAST_RULE in state.messages[0]["content"]


def _state(cfg):
    return commands.SessionState(
        console=Console(file=io.StringIO(), width=300),
        cfg=cfg,
        client=None,
        auto=AutoApprove(),
        messages=[{"role": "system", "content": "s"}],
        session_usage={},
    )


class Reader:
    def choose(self, *a, **k):
        return True


def test_the_person_is_told_once(project):
    (project / "AGENTS.md").write_text(_sections(23))
    cfg = _cfg(project, 32_768)
    state = _state(cfg)
    for _ in range(3):  # before each message
        commands.settle_notes(state, Reader())
    commands.settle_notes(again := _state(cfg), Reader())  # the next session
    notes = host_notes.load(str(project), cfg)
    said = state.console.file.getvalue()
    assert said.count("AGENTS.md is too long for this model to load completely.") == 1
    assert f"MinniCode has lines 1 to {notes.shown} of {notes.lines} and can read" in said
    assert again.console.file.getvalue() == ""
    # Another text is another file.
    (project / "AGENTS.md").write_text(_sections(24))
    commands.settle_notes(state, Reader())
    assert state.console.file.getvalue().count("too long for this model") == 2
    # And a model with room for it says nothing.
    commands.settle_notes(roomy := _state(_cfg(project, 200_000, model="large/one")), Reader())
    assert roomy.console.file.getvalue() == ""
    assert json.loads((user_home_dir() / "long_notes.json").read_text(encoding="utf-8"))


# -- MinniCode's own notes, and one of their on-demand files ---------------------------------------


def _own(project, tmp_path, name="MINNI.md", text=None):
    notes = tmp_path / "home-notes"
    notes.mkdir(exist_ok=True)
    (notes / name).write_text(text or _sections(23))
    cfg = _cfg(project, 32_768)
    cfg.memory_root = str(notes)
    return notes, cfg


def test_a_long_minni_md_is_held_to_the_same_rule(project, tmp_path):
    """After 12,000 characters it ended with "[...memory file truncated...]", and nothing said what
    was missing or where it stands."""
    for name in ("MINNI.md", "MINNI.local.md"):
        notes, cfg = _own(project, tmp_path, name)
        prompt = loader.load_system_prompt(cfg)
        part = host_notes.own(str(notes), name, cfg)
        assert "truncated" not in prompt and LAST_RULE not in prompt
        assert f"only {part.part} of {name}. Not loaded: Section" in prompt
        assert f"read_file (path {notes / name}, start_line {part.shown + 1})" in prompt
        assert part.text in prompt
        cfg = _cfg(project, 1_000_000)
        cfg.memory_root = str(notes)
        assert LAST_RULE in loader.load_system_prompt(cfg)
        (notes / name).unlink()


def test_the_person_is_told_once_of_a_long_minni_md_too(project, tmp_path):
    _notes, cfg = _own(project, tmp_path)
    said = host_notes.line_for_person(cfg)
    assert said.startswith("MINNI.md is too long for this model") and "lines 1 to" in said
    assert host_notes.line_for_person(cfg) == ""


def test_the_list_of_the_on_demand_files_is_never_cut_off(project, tmp_path):
    listed = "# OnDemandMemory\n- deploy: open when deploy, ship"
    text = f"{_sections(23)}\n{LIST_START}\n{listed}\n{LIST_END}\n"
    _notes, cfg = _own(project, tmp_path, text=text)
    prompt = loader.load_system_prompt(cfg)
    assert listed in prompt and LAST_RULE not in prompt
    assert "Merging (lines" in prompt and "OnDemandMemory (lines" not in prompt


def test_recall_memory_gives_a_long_part_by_section(project, tmp_path):
    notes, cfg = _own(project, tmp_path, text="# Shop\n")
    folder = notes / ".minnicode" / "OnDemandMemory"
    folder.mkdir(parents=True)
    (folder / "README.md").write_text("| `deploy.md` | deploy |\n")
    (folder / "deploy.md").write_text(_sections(23))
    text = routes.recall_module(str(notes), "deploy")
    assert "The text below is only lines 1 to" in text and "Merging (lines" in text
    first = int(text.split("start_line ")[1].split(")")[0])
    lines = (folder / "deploy.md").read_text().split("\n")
    assert lines[first - 2].strip() or lines[first - 1].startswith("## ")
    assert "\n".join(lines[: first - 1]).strip() in text and LAST_RULE in "\n".join(lines[first:])
    (folder / "deploy.md").write_text("Ship on Mondays.\n")
    assert routes.recall_module(str(notes), "deploy").endswith("Ship on Mondays.")
