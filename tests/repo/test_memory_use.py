"""scripts/measure/memory_use.py: a project's memory counts read from the home, never written."""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts" / "measure"))

import memory_use  # noqa: E402

from minni_code.core import config as config_module  # noqa: E402
from minni_code.memory import memorydir, upkeep, usage  # noqa: E402
from minni_code.tools import memory_tools  # noqa: E402


def _save(root, name, by="model", session="", content="A fact of some length to keep."):
    from tests.memory.test_memory_save_step import saved_then_gone

    saved_then_gone(
        root,
        content,
        lambda: memorydir.write_memory(
            str(root),
            name,
            f"About {name}",
            "project",
            content,
            origin=memorydir.Origin(by=by, session=session),
        ),
    )


def test_the_counts_match_a_hand_count(tmp_path, monkeypatch, capsys):
    from minni_code.engine import sessions

    monkeypatch.setattr(sessions, "valid_session_id", lambda s: s.startswith("s-"))
    _save(tmp_path, "used", session="s-1")
    _save(tmp_path, "unused", session="s-1")
    _save(tmp_path, "gone", session="s-2", content="Lives in src/old/thing.py.")
    _save(tmp_path, "mine", by="you")
    for _ in range(4):
        usage.session_started(str(tmp_path))
    memory_tools.recall_memory(str(tmp_path), "used")
    memory_tools.recall_memory(str(tmp_path), "used")
    assert upkeep.at_session_start(str(tmp_path)) == ["gone"]
    home = Path(config_module.user_home_dir())
    before = sorted(str(p) for p in home.rglob("*"))

    result = memory_use.run(home)

    assert sorted(str(p) for p in home.rglob("*")) == before  # read only
    (project,) = result["projects"].values()
    assert project["sessions"] == 5
    assert project["memories"] == 3 and project["put_away"] == 1
    assert project["put_away_reasons"] == {
        "files gone": 1,
        "command no longer runs": 0,
        "not used": 0,
    }
    assert project["command_no_longer_runs_now"] == []
    assert project["wider_rule_would_also_take"] == []
    assert project["saved_by"] == {"model": 3, "you": 1, "unknown": 0}
    assert project["model_saves_per_session"] == 0.6
    assert project["sessions_with_a_model_save"] == 2
    assert project["recalls"] == {"mine": 0, "unused": 0, "used": 2}
    assert project["never_recalled"] == ["mine", "unused"]
    assert memory_use.main([str(home)]) == 0
    out = capsys.readouterr().out
    assert "sessions counted: 5" in out and "never recalled: 2 of 3" in out


def _call(name):
    args = json.dumps({"name": name, "description": "d", "type": "project", "content": "c"})
    return {
        "role": "assistant",
        "tool_calls": [{"function": {"name": "save_memory", "arguments": args}}],
    }


def test_corrections_count_what_each_note_asked_and_what_the_model_did(tmp_path):
    """Corrections: the notes in saved sessions, read with the note text MinniCode
    writes (correction._fenced), never written."""
    from minni_code.memory import correction

    _save(tmp_path, "package-manager")
    _save(tmp_path, "staging-server", by="you")
    save = correction._fenced(correction.Match("package-manager", "project", False))
    tell = correction._fenced(correction.Match("staging-server", "project", True))
    sessions = [
        [  # the model's memory saved again; the person's left alone
            _call("package-manager"),  # before any note: not counted
            {"role": "user", "content": "no, it is pnpm" + save + tell},
            _call("package-manager"),
        ],
        [{"role": "user", "content": "no, yarn" + save}],  # named, not saved again
        [{"role": "user", "content": "no, staging2" + tell}, _call("staging-server")],
    ]
    home = Path(config_module.user_home_dir())
    (home / "sessions").mkdir(parents=True, exist_ok=True)
    for i, messages in enumerate(sessions):
        record = {"id": f"s{i}", "root": str(tmp_path), "messages": messages}
        (home / "sessions" / f"s{i}.json").write_text(json.dumps(record), encoding="utf-8")
    before = sorted(str(p) for p in home.rglob("*"))

    (project,) = memory_use.run(home)["projects"].values()

    assert sorted(str(p) for p in home.rglob("*")) == before  # read only
    assert project["corrections"] == {
        "noted": 4,
        "resaved": 1,
        "told": 2,
        "persons_saved_anyway": 1,
    }


def test_deliveries_are_reported_beside_recalls_and_never_added_to_them(tmp_path, capsys):
    """A delivery shows a trigger matched, so the count of recalls holds only
    what the model recalled; deliveries are read from usage.json and the saved sessions."""
    _save(tmp_path, "staging-server", by="you")
    _save(tmp_path, "release-day", by="you")
    _save(tmp_path, "oncall", by="you")
    _save(tmp_path, "ports", by="you")
    _save(tmp_path, "lint", by="you")
    usage.session_started(str(tmp_path))
    for _ in range(3):
        usage.delivered(str(tmp_path), "staging-server", "project")
    usage.delivered(str(tmp_path), "release-day", "project")
    memory_tools.recall_memory(str(tmp_path), "oncall")
    home = Path(config_module.user_home_dir())
    (home / "sessions").mkdir(parents=True, exist_ok=True)
    for i, delivered in enumerate([["staging-server"], [], ["staging-server", "release-day"]]):
        record = {"id": f"s{i}", "root": str(tmp_path), "messages": []}
        if delivered:
            record["memory_delivered"] = delivered
        (home / "sessions" / f"s{i}.json").write_text(json.dumps(record), encoding="utf-8")
    before = sorted(str(p) for p in home.rglob("*"))

    (project,) = memory_use.run(home)["projects"].values()

    assert sorted(str(p) for p in home.rglob("*")) == before  # read only
    assert project["delivered"]["staging-server"] == 3 and project["delivered"]["release-day"] == 1
    assert project["deliveries"] == 4
    assert project["recalls"]["staging-server"] == 0  # a delivery is not a recall
    assert project["recalled_share"] == 0.2  # oncall only: 1 of 5
    assert project["sessions_with_a_delivery"] == 2
    assert "sessions_with_a_delivery" not in project["corrections"]
    assert memory_use.main([str(home)]) == 0
    out = capsys.readouterr().out
    assert "recalled at least once: 1 of 5" in out
    assert "delivered on trigger words: 4 times (not counted as recalls)" in out
    assert "sessions with a delivery: 2" in out
