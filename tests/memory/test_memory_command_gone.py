"""Memory upkeep's "command no longer runs": the rule in
one table, what the saved sessions are read for, the start that puts a memory away, the undo,
and the measurement's counts."""

import json
import os
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from minni_code.engine import capture_fields, sessions
from minni_code.memory import contradict, lifecycle, memorydir, signing, upkeep, usage
from minni_code.tools import runners
from tests.cases import each_case

NOW = datetime.now(timezone.utc).replace(microsecond=0)
CMD = "npm run dev"
TEXT = f"Start the app with `{CMD}` from the project's top."


def _at(days_ago: float) -> float:
    return (NOW - timedelta(days=days_ago)).timestamp()


def _meta(**kw):
    meta = {"name": "m", "description": "How the app starts", "by": "model"}
    meta["saved"] = memorydir._stamp(NOW - timedelta(days=10))
    meta.update(kw)
    return {k: v for k, v in meta.items() if v is not None}


def _runs(passed=(), failed=()):
    return {
        CMD: contradict.Runs(
            passed=[_at(d) for d in passed], could_not_run=[_at(d) for d in failed]
        )
    }


def _case_rule(meta, text, commands, expected):
    assert lifecycle.no_longer_runs(meta, text, commands) == expected


def test_the_rule():
    each_case(
        _case_rule,
        "meta, text, commands, expected",
        [
            # passed 20 days ago, saved 10 days ago, could not run in 2 sessions since
            (_meta(), TEXT, _runs(passed=[20], failed=[5, 3]), CMD),
            (_meta(), TEXT, _runs(passed=[20], failed=[5]), None),  # one session is not enough
            (_meta(), TEXT, _runs(passed=[20, 4], failed=[5, 3]), None),  # passed in between
            (_meta(), TEXT, _runs(passed=[20, 1], failed=[5, 3]), None),  # passed since
            (_meta(), TEXT, _runs(failed=[5, 3]), None),  # never passed (or the pass was pruned)
            # failures before the memory was last saved do not count
            (_meta(), TEXT, _runs(passed=[20], failed=[15, 12]), None),
            (_meta(), TEXT, _runs(passed=[20], failed=[15, 5, 3]), CMD),
            (_meta(saved=None), TEXT, _runs(passed=[20], failed=[5, 3]), None),  # no date
            # word for word, between word boundaries
            (_meta(), "Run `npm run dev-server`.", _runs(passed=[20], failed=[5, 3]), None),
            (_meta(), "Use xnpm run dev.", _runs(passed=[20], failed=[5, 3]), None),
            (_meta(), "Use npm run development.", _runs(passed=[20], failed=[5, 3]), None),
            (_meta(), "Start with npm run dev.", _runs(passed=[20], failed=[5, 3]), CMD),
            # too short to stand for a command
            (
                _meta(),
                "Use ls.",
                {"ls": contradict.Runs(passed=[_at(20)], could_not_run=[_at(5), _at(3)])},
                None,
            ),
        ],
    )


def _case_judge(meta, expected):
    use = usage.Usage(sessions=1)
    got = lifecycle.judge(meta, TEXT, use, NOW, "C:/nowhere", _runs(passed=[20], failed=[5, 3]))
    assert got == expected


def test_only_the_models_own_unkept_memory_is_judged():
    each_case(
        _case_judge,
        "meta, expected",
        [
            (_meta(), "command no longer runs"),
            (_meta(keep="yes"), None),
            (_meta(by="you", **{signing.SIGNED: True}), None),  # the person's
            (_meta(by=None), None),  # no `by`: saved before provenance
            (_meta(**{signing.SIGNED: False}), None),  # changed outside MinniCode
        ],
    )


def _case_could_not_run(command, outcome, expected):
    assert contradict.could_not_run(command, outcome) is expected


def test_how_an_outcome_is_read():
    each_case(
        _case_could_not_run,
        "command, outcome, expected",
        [
            ("npm run dev", "not found", True),
            ("npm run dev", "exit 127", True),
            ("npm run dev", "exit 126", True),
            ("npm run dev", "exit 9009", True),
            ("pytest -q tests/x.py", "exit 4", True),  # pytest's wrong usage
            ("python -m pytest -q", "exit 4", True),
            ("npm test", "exit 4", False),  # 4 means something else elsewhere
            ("pytest -q", "exit 1", False),  # the code under test is broken, not the command
            ("ruff check .", "exit 1", False),
            ("rg TODO", "exit 1", False),  # no match
            ("npm run dev", "exit 1", False),  # an app can fail for many reasons
            ("npm run dev", "declined", False),
            ("npm run dev", "stopped", False),
            ("npm run dev", "timed out", False),
            ("npm run dev", "ok", False),
            ("npm run dev", "failed", False),
        ],
    )


def _case_runner(command, expected):
    assert runners.kind(command) == expected


def test_the_runners_list():
    each_case(
        _case_runner,
        "command, expected",
        [
            ("pytest -q", runners.TEST),
            # A Mac or Linux shell drops a backslash, so there it names no runner.
            (".venv\\Scripts\\python -m pytest -n 4", runners.TEST if os.name == "nt" else None),
            ("npm test", runners.TEST),
            ("npm run test:unit", runners.TEST),
            ("cargo test", runners.TEST),
            ("npx jest", runners.TEST),
            ("uv run pytest", runners.TEST),
            ("ruff check src", runners.LINT),
            ("npm run lint", runners.LINT),
            ("cargo clippy", runners.LINT),
            ("make", runners.BUILD),
            ("npm run build", runners.BUILD),
            ("go build ./...", runners.BUILD),
            ("npm run dev", None),
            ("python app.py", None),
            ("rg TODO", None),
            ("", None),
        ],
    )


# --- the saved sessions -------------------------------------------------------------------


def _session(root, days_ago, lines, *, version=capture_fields.LOG_VERSION, at_root=None):
    stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime(_at(days_ago)))
    session_id = f"{stamp}-{abs(hash((days_ago, str(lines)))) % 10**8:08x}"
    log = [
        dict({"tool": tool, "what": what, "outcome": outcome}, **extra)
        for tool, what, outcome, *rest in lines
        for extra in [rest[0] if rest else {}]
    ]
    payload = {
        "id": session_id,
        "root": str(at_root or root),
        "messages": [],
        "capture": {"tool_log": log, "log_version": version},
    }
    sessions.SESSIONS_DIR.mkdir(parents=True, exist_ok=True)
    (sessions.SESSIONS_DIR / f"{session_id}.json").write_text(json.dumps(payload), "utf-8")


def test_history_reads_only_what_the_process_said_in_this_project(tmp_path):
    root, other = tmp_path / "app", tmp_path / "other"
    root.mkdir()
    other.mkdir()
    _session(root, 20, [("run_shell", CMD, "exit 0"), ("run_shell", "pytest -q", "exit 0")])
    _session(root, 5, [("run_shell", CMD, "not found"), ("run_shell", CMD, "not found")])
    _session(root, 4, [("!", CMD, "exit 127")])  # the person's own run counts too
    _session(root, 3, [("run_shell", "pytest -q", "exit 1")])  # tests failing: not counted
    # never counted: an old log, another folder, another project, a cut command, no outcome
    _session(root, 2, [("run_shell", "pytest -q", "not found")], version=0)
    _session(root, 2, [("run_shell", "pytest -q", "not found", {"elsewhere": True})])
    _session(other, 2, [("run_shell", "pytest -q", "not found")])
    _session(root, 2, [("run_shell", "python" + capture_fields.CUT, "not found")])
    _session(root, 2, [("run_shell", "pytest -q", "declined")])
    (sessions.SESSIONS_DIR / "not-a-session.json").write_text("{", "utf-8")

    found = contradict.history(capture_fields.project_commands(str(root)))

    assert sorted(found) == [CMD, "pytest -q"]
    assert found[CMD].passed == [_at(20)]
    assert found[CMD].could_not_run == [_at(5), _at(4)]  # once per session
    assert found["pytest -q"].could_not_run == []
    wide = contradict.history(capture_fields.project_commands(str(root)), wide=True)
    assert wide["pytest -q"].could_not_run == [_at(3)]  # only the wider rule counts exit 1


def test_a_session_in_a_subfolder_does_not_count(tmp_path):
    (tmp_path / "web").mkdir()
    _session(tmp_path, 20, [("run_shell", CMD, "exit 0")])
    for days in (5, 3):
        _session(tmp_path, days, [("run_shell", CMD, "not found")], at_root=tmp_path / "web")
    found = contradict.history(capture_fields.project_commands(str(tmp_path)))
    assert found[CMD].could_not_run == []


# --- at a session's start -----------------------------------------------------------------


def _start(root):
    """A session's start as the engine makes it, with its reader of the saved sessions."""
    return upkeep.at_session_start(str(root), sessions=capture_fields.project_commands)


def test_without_the_engines_reader_no_command_is_judged(tmp_path):
    _seed(tmp_path, "start-app", TEXT)
    _session(tmp_path, 20, [("run_shell", CMD, "exit 0")])
    for days in (5, 3):
        _session(tmp_path, days, [("run_shell", CMD, "not found")])
    assert upkeep.at_session_start(str(tmp_path)) == []
    assert _start(tmp_path) == ["start-app"]


def _seed(root, name, content, **kw):
    folder = memorydir.on_demand_dir(str(root), "project")
    folder.mkdir(parents=True, exist_ok=True)
    meta = {"name": name, "description": f"About {name}", "type": "project", "by": "model"}
    meta["saved"] = memorydir._stamp(NOW - timedelta(days=10))
    meta.update(kw)
    text = signing.sign(memorydir.render_memory_file(meta, content))
    (folder / f"{name}.md").write_text(text, "utf-8")
    memorydir.rebuild_index(str(root), "project")


def test_a_start_puts_it_away_and_keep_brings_it_back(tmp_path):
    _seed(tmp_path, "start-app", TEXT)
    _seed(tmp_path, "start-app-kept", TEXT, keep="yes")
    _seed(tmp_path, "mine", TEXT, by="you")
    _seed(tmp_path, "tests", "Run the tests with `pytest -q`.")
    _session(tmp_path, 20, [("run_shell", CMD, "exit 0"), ("run_shell", "pytest -q", "exit 0")])
    for days in (5, 3):
        _session(
            tmp_path, days, [("run_shell", CMD, "not found"), ("run_shell", "pytest -q", "exit 1")]
        )

    moved = _start(tmp_path)

    assert moved == ["start-app"]
    assert upkeep.put_away_line(moved) == (
        "Put away 1 memory this project no longer uses: /memory archived"
    )
    assert usage.read(str(tmp_path)).of("start-app").reason == "command no longer runs"
    rows = {r.name: r for r in upkeep.rows(str(tmp_path), "project", archived=True)}
    assert "put away: command no longer runs" in rows["start-app"].detail()

    upkeep.keep(str(tmp_path), "start-app")
    entry = usage.read(str(tmp_path)).of("start-app")
    assert entry.brought_back and entry.back_from == "command no longer runs"
    assert entry.reason == ""
    # Kept now, so the next start leaves it.
    assert _start(tmp_path) == []


def test_no_session_is_read_without_a_memory_it_could_move(tmp_path, monkeypatch):
    _seed(tmp_path, "mine", TEXT, by="you")
    read = []
    monkeypatch.setattr(capture_fields, "project_commands", lambda *a, **k: read.append(a) or [])
    _start(tmp_path)
    assert read == []


def test_a_broken_session_folder_never_stops_a_start(tmp_path, monkeypatch):
    _seed(tmp_path, "start-app", TEXT)

    def boom(*_a, **_k):
        raise RuntimeError("unreadable")

    monkeypatch.setattr(capture_fields, "project_commands", boom)
    assert _start(tmp_path) == []


def test_the_measurement_counts_it_and_the_wider_rule(tmp_path):
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "memory_use", Path(__file__).resolve().parents[2] / "scripts/measure/memory_use.py"
    )
    memory_use = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(memory_use)
    root = tmp_path / "proj"
    root.mkdir()
    _seed(root, "start-app", TEXT)
    _seed(root, "tests", "Run the tests with `pytest -q`.")
    _session(root, 20, [("run_shell", CMD, "exit 0"), ("run_shell", "pytest -q", "exit 0")])
    for days in (5, 3):
        _session(
            root, days, [("run_shell", CMD, "not found"), ("run_shell", "pytest -q", "exit 1")]
        )
    home = sessions.SESSIONS_DIR.parent

    report = memory_use.run(home)["projects"][memory_use._project_of(str(root))]

    assert report["command_no_longer_runs_now"] == ["start-app"]
    assert report["wider_rule_would_also_take"] == ["tests"]
    assert set(report["brought_back_from"]) == set(usage.REASONS)


def test_the_engines_start_passes_its_reader(tmp_path, monkeypatch):
    from minni_code.core.config import Config
    from minni_code.engine import session_life

    seen = {}
    monkeypatch.setattr(session_life, "_own_new_session", lambda *_a: True)
    monkeypatch.setattr(upkeep, "enabled", lambda: True)
    monkeypatch.setattr(upkeep, "at_session_start", lambda root, **kw: seen.update(kw) or [])
    session_life._memory_upkeep(
        Config(provider="nvidia", model="m", root=str(tmp_path)), None, False
    )
    assert seen == {"put_away": True, "sessions": capture_fields.project_commands}
