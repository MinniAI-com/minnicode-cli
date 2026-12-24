"""The message step of the one lifecycle (memory/lifecycle.py): the
correction first, and a memory it names is not delivered with that
message; a delivered memory the evidence says is wrong carries one fixed line."""

import argparse
import io
from pathlib import Path

import pytest
from rich.console import Console

from minni_code.core import config as config_module
from minni_code.engine import agent
from minni_code.memory import delivery, lifecycle, memorydir

YOU = memorydir.Origin(by="you", session="s")


@pytest.fixture
def cfg(tmp_path, monkeypatch):
    (tmp_path / "proj").mkdir()
    monkeypatch.chdir(tmp_path / "proj")
    return config_module.load_config(argparse.Namespace(), notes_in_home=True)


def _save(cfg, slug, text, triggers):
    memorydir.write_memory(
        cfg.root, slug, text[:60], "note", text, triggers=triggers, origin=YOU, level="trimmed"
    )


def _message(cfg, text, loaded=None):
    loaded = set() if loaded is None else loaded
    console = Console(file=io.StringIO(), width=200)
    return agent._user_content(console, cfg, text, loaded), loaded, console.file.getvalue()


def test_a_memory_a_correction_names_is_not_delivered_with_that_message(cfg):
    _save(cfg, "billing-port", "The billing port is 8080.", ["billing port"])

    content, loaded, said = _message(cfg, "no, that's wrong, the billing port is 9090")

    assert "billing-port" in said  # the correction named it
    assert "The billing port is 8080." not in content  # and the old text did not come with it
    assert delivery.PENDING + delivery.LABEL["project"] + "billing-port" not in loaded


def test_the_next_message_still_delivers_it(cfg):
    _save(cfg, "billing-port", "The billing port is 8080.", ["billing port"])
    _, loaded, _ = _message(cfg, "no, that's wrong, the billing port is 9090")

    content, loaded, _ = _message(cfg, "which billing port does staging use?", loaded)

    assert "The billing port is 8080." in content


def test_a_message_that_is_not_a_correction_delivers_as_before(cfg):
    _save(cfg, "billing-port", "The billing port is 8080.", ["billing port"])

    content, _, _ = _message(cfg, "what is the billing port again?")

    assert "The billing port is 8080." in content


def test_a_delivered_memory_whose_files_are_gone_says_so(cfg):
    _save(cfg, "release-script", "Run tools/release/ship.py to release.", ["release script"])

    content, _, _ = _message(cfg, "how do I run the release script?")

    assert "Run tools/release/ship.py to release." in content  # the person's: still delivered
    assert lifecycle.GONE in content
    assert content.index(lifecycle.GONE) < content.index("Run tools/release/ship.py")
    (meta,) = memorydir.list_memories(cfg.root, "project")
    assert meta["name"] == "release-script"  # never moved


def test_a_memory_whose_files_are_there_has_no_line(cfg):
    ship = Path(cfg.root) / "tools" / "release" / "ship.py"
    ship.parent.mkdir(parents=True)
    ship.write_text("print('ship')\n", encoding="utf-8")
    _save(cfg, "release-script", "Run tools/release/ship.py to release.", ["release script"])

    content, _, _ = _message(cfg, "how do I run the release script?")

    assert "Run tools/release/ship.py to release." in content
    assert lifecycle.GONE not in content


def test_a_memory_naming_no_file_has_no_line(cfg):
    _save(cfg, "deploy-day", "We deploy on Thursdays.", ["deploy day"])

    content, _, _ = _message(cfg, "what is our deploy day?")

    assert "We deploy on Thursdays." in content and lifecycle.GONE not in content


def test_the_warning_is_only_for_memories_never_moved():
    gone = "Run tools/release/ship.py."
    person = {"by": "you", "_signed": True, "description": "release"}
    assert lifecycle.warning(person, gone, "C:/nowhere-at-all") == lifecycle.GONE
    assert lifecycle.warning({"by": "model", "description": "x"}, gone, "C:/nowhere-at-all") is None
    assert lifecycle.warning(person, "No path here.", "C:/nowhere-at-all") is None
