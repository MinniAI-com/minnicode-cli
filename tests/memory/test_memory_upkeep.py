"""Memory upkeep (memory/upkeep.py): the rule in
one table, then putting away at a new session's start, bringing back, and what never moves."""

import io
from datetime import datetime, timedelta, timezone

from rich.console import Console

from minni_code.core import config as config_module
from minni_code.engine import agent
from minni_code.memory import memorydir, signing, upkeep, usage
from minni_code.tools.fs import ToolError
from tests.cases import each_case

NOW = datetime(2026, 12, 8, 12, 0, tzinfo=timezone.utc)
OLD = memorydir._stamp(NOW - timedelta(days=45))
NEW = memorydir._stamp(NOW - timedelta(days=3))
LONG = "Run the tests with the project's own runner and its quiet flag before a commit."


def _meta(**kw):
    meta = {"name": "m", "description": "How tests run here", "type": "project"}
    meta.update({"by": "model", "saved": OLD})
    meta.update(kw)
    return {k: v for k, v in meta.items() if v is not None}


def _use(sessions=40, since=1, recalls=0, last_session=None):
    use = usage.Usage(sessions=sessions)
    use.memories["m"] = usage.Use(recalls=recalls, last_session=last_session, since=since)
    return use


def _case_due(tmp_path, meta, content, use, files, expected):
    for rel in files:
        path = tmp_path / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("x", encoding="utf-8")
    assert upkeep.due(meta, content, use, NOW, str(tmp_path)) == expected


def test_due_is_the_whole_rule(tmp_path):
    gone = "The parser lives in src/app/parser.py and src/app/lexer.py."
    each_case(
        _case_due,
        "meta, content, use, files, expected",
        [
            # not used: old, saved by the model, not recalled in 30 sessions
            (_meta(), LONG, _use(), [], "not used"),
            (_meta(), LONG, _use(sessions=31, since=1), [], "not used"),
            (_meta(), LONG, _use(sessions=30, since=1), [], None),  # 29 sessions: too soon
            (_meta(), LONG, _use(recalls=2, last_session=35), [], None),  # used 5 ago
            (_meta(), LONG, _use(recalls=2, last_session=5), [], "not used"),
            (_meta(saved=NEW), LONG, _use(), [], None),  # 3 days old
            (_meta(saved=None), LONG, _use(), [], None),  # age unknown
            (_meta(), LONG, usage.Usage(sessions=40), [], None),  # the log never saw it
            # never moves: the person's own, keep, no `by`, the line is the whole fact
            (_meta(by="you"), LONG, _use(), [], None),
            (_meta(by=None), LONG, _use(), [], None),
            (_meta(keep="yes"), LONG, _use(), [], None),
            (_meta(description=LONG), LONG, _use(), [], None),
            (_meta(description="Tests: pytest -q"), "Tests: pytest -q.", _use(), [], None),
            # files gone: every path it names is missing, whatever its age or use
            (_meta(saved=NEW), gone, _use(recalls=9, last_session=40), [], "files gone"),
            (_meta(saved=NEW), gone, _use(), ["src/app/lexer.py"], None),  # one still there
            (_meta(by="you"), gone, _use(), [], None),
            (_meta(keep="yes"), gone, _use(), [], None),
            (_meta(saved=NEW), "Use C:/Windows/System32/drivers/etc/hosts.", _use(), [], None),
            (_meta(saved=NEW), "See https://example.com/docs/page.html", _use(), [], None),
            (_meta(saved=NEW), "Run ../../elsewhere/tool.py first", _use(), [], None),
            (_meta(saved=NEW), "Mentions README.md only", _use(), [], None),  # a bare name
        ],
        tmp_path=tmp_path,
    )


def _case_paths(text, expected):
    assert upkeep.paths_in(text) == expected


def test_what_reads_as_a_path(tmp_path):
    each_case(
        _case_paths,
        "text, expected",
        [
            ("edit `src/x/y.py` then docs\\a.md.", ["src/x/y.py", "docs\\a.md"]),
            ("C:\\proj\\file.txt", ["C:\\proj\\file.txt"]),
            ("see http://host/a/b.html", []),
            ("version 1.2.3 and e.g. this", []),
            ("the src/ folder", []),
        ],
    )


# --- at a session's start -----------------------------------------------------------------


def _seed(root, name, *, by="model", saved=OLD, content=LONG, keep=False, scope="project"):
    folder = memorydir.on_demand_dir(str(root), scope)
    folder.mkdir(parents=True, exist_ok=True)
    meta = {"name": name, "description": f"About {name}", "type": "project", "saved": saved}
    if by:
        meta["by"] = by
    if keep:
        meta["keep"] = "yes"
    text = memorydir.render_memory_file(meta, content)
    from minni_code.memory import signing

    text = signing.sign(text)  # every file MinniCode writes is signed, as write_memory does
    (folder / f"{name}.md").write_text(text, "utf-8")
    memorydir.rebuild_index(str(root), scope)


def _sessions(root, n):
    for _ in range(n):
        usage.session_started(str(root))


def _index(root):
    return memorydir.load_memory_index(str(root))


def test_the_done_condition(tmp_path):
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "kept.py").write_text("x", encoding="utf-8")
    for name in ("alpha", "beta", "gamma"):
        _seed(tmp_path, name, saved=NEW)
    _seed(tmp_path, "gone-file", saved=NEW, content="The entry point is src/old_main.py.")
    _seed(tmp_path, "faded")
    _seed(tmp_path, "mine-gone", by="you", content="The entry point is src/old_main.py.")
    _seed(tmp_path, "mine-old", by="you")
    _sessions(tmp_path, 31)

    moved = upkeep.at_session_start(str(tmp_path))

    assert sorted(moved) == ["faded", "gone-file"]
    assert upkeep.put_away_line(moved) == (
        "Put away 2 memories this project no longer uses: /memory archived"
    )
    away = memorydir.archived_dir(str(tmp_path))
    assert sorted(p.name for p in away.glob("*.md")) == ["faded.md", "gone-file.md"]
    index = _index(tmp_path)
    assert "gone-file" not in index and "faded" not in index
    assert all(f"- {n}:" in index for n in ("alpha", "beta", "gamma", "mine-gone", "mine-old"))
    reasons = {r.name: r.reason for r in upkeep.rows(str(tmp_path), archived=True)}
    assert reasons == {"faded": "not used", "gone-file": "files gone"}

    assert upkeep.keep(str(tmp_path), "faded").startswith("brought back faded")
    assert "- faded:" in _index(tmp_path)
    _sessions(tmp_path, 40)
    assert upkeep.at_session_start(str(tmp_path)) == []  # kept for good


def test_the_text_never_changes_and_nothing_is_deleted(tmp_path):
    _seed(tmp_path, "faded", content="Line one.\n\nLine two, exactly as saved.")
    before = (memorydir.on_demand_dir(str(tmp_path)) / "faded.md").read_text("utf-8")
    _sessions(tmp_path, 31)
    assert upkeep.at_session_start(str(tmp_path)) == ["faded"]
    assert memorydir.archived_path(str(tmp_path), "faded").read_text("utf-8") == before
    upkeep.keep(str(tmp_path), "faded")
    after = (memorydir.on_demand_dir(str(tmp_path)) / "faded.md").read_text("utf-8")
    unsigned = [line for line in after.split("\n") if not line.startswith("sig: ")]
    expected = [line for line in before.split("\n") if not line.startswith("sig: ")]
    assert "\n".join(unsigned) == "\n".join(expected).replace(
        "---\nLine one.", "keep: yes\n---\nLine one."
    )
    assert signing.verify(after)  # kept, it is signed again over its new keep line
    assert not hasattr(upkeep, "delete") and "unlink" not in upkeep.__dict__


def test_the_user_tier_never_moves(tmp_path):
    _seed(tmp_path, "my-shell", scope="user", content="Use pwsh; see C:/gone/old/profile.ps1")
    _sessions(tmp_path, 31)
    assert upkeep.at_session_start(str(tmp_path)) == []
    assert memorydir.list_memories(str(tmp_path), "user")[0]["name"] == "my-shell"


def test_at_most_five_oldest_first(tmp_path):
    for day in range(7):
        stamp = memorydir._stamp(NOW - timedelta(days=60 - day))
        _seed(tmp_path, f"old-{day}", saved=stamp)
    _sessions(tmp_path, 31)
    moved = upkeep.at_session_start(str(tmp_path))
    assert moved == [f"old-{day}" for day in range(5)]
    assert upkeep.at_session_start(str(tmp_path)) == ["old-5", "old-6"]


def test_off_moves_nothing_and_still_counts(tmp_path):
    _seed(tmp_path, "faded")
    _sessions(tmp_path, 31)
    assert upkeep.at_session_start(str(tmp_path), put_away=False) == []
    assert usage.read(str(tmp_path)).sessions == 32
    assert "- faded:" in _index(tmp_path)


def _start(root, monkeypatch, buf=None):
    monkeypatch.setenv("MINNI_NVIDIA_API_KEY", "test-key")
    cfg = config_module.Config(provider="nvidia", model=None, root=str(root))
    console = Console(file=buf or io.StringIO(), width=200)
    state, _ = agent.start_session(cfg, console, None)
    return state


def test_a_session_puts_away_before_its_prompt_and_says_so_once(tmp_path, monkeypatch):
    _seed(tmp_path, "faded")
    _seed(tmp_path, "fresh", saved=NEW)
    _sessions(tmp_path, 30)
    buf = io.StringIO()
    state = _start(tmp_path, monkeypatch, buf)
    assert state.put_away == ["faded"]
    prompt = state.messages[0]["content"]
    assert "fresh" in prompt and "About faded" not in prompt
    from minni_code.memory import load_system_prompt

    assert load_system_prompt(state.cfg) == prompt  # the prompt the session keeps
    out = buf.getvalue()
    assert out.count("Put away 1 memory this project no longer uses: /memory archived") == 1


def test_the_setting_off_moves_nothing_at_a_session(tmp_path, monkeypatch):
    config_module.set_memory_upkeep(False)
    _seed(tmp_path, "faded")
    _sessions(tmp_path, 30)
    state = _start(tmp_path, monkeypatch)
    assert state.put_away == [] and "About faded" in state.messages[0]["content"]
    assert usage.read(str(tmp_path)).sessions == 31  # the log is still written


def test_the_setting_is_on_unless_turned_off():
    assert config_module.memory_upkeep() is True
    config_module.set_memory_upkeep(False)
    assert config_module.memory_upkeep() is False
    assert "memory_upkeep" in config_module.USER_ONLY_KEYS


def test_keep_marks_a_saved_one_and_refuses_what_it_cannot(tmp_path):
    _seed(tmp_path, "active")
    assert upkeep.keep(str(tmp_path), "active") == "kept active; it is never put away"
    meta, _ = memorydir.parse_memory_file(memorydir.read_memory(str(tmp_path), "active"))
    assert meta["keep"] == "yes"
    _seed(tmp_path, "mine", scope="user")
    for name, words in (("mine", "user memory"), ("nope", "no memory named nope")):
        try:
            upkeep.keep(str(tmp_path), name)
        except ToolError as e:
            assert words in str(e)
        else:
            raise AssertionError(name)


def test_a_rewrite_keeps_keep(tmp_path):
    _seed(tmp_path, "active", keep=True)
    memorydir.write_memory(
        str(tmp_path), "active", "Rewritten", "project", LONG, origin=memorydir.Origin(by="model")
    )
    meta, _ = memorydir.parse_memory_file(memorydir.read_memory(str(tmp_path), "active"))
    assert meta["keep"] == "yes" and meta["description"] == "Rewritten"


def test_list_memories_count_and_the_index_skip_put_away_ones(tmp_path):
    _seed(tmp_path, "faded")
    _seed(tmp_path, "fresh", saved=NEW)
    _sessions(tmp_path, 31)
    upkeep.at_session_start(str(tmp_path))
    assert [m["name"] for m in memorydir.list_memories(str(tmp_path))] == ["fresh"]
    assert memorydir.memory_count(str(tmp_path)) == 1
    assert [m["name"] for m in memorydir.list_archived(str(tmp_path))] == ["faded"]
    try:
        memorydir.read_memory(str(tmp_path), "faded")
    except ToolError as e:
        assert "put away" in str(e) and "/memory keep faded" in str(e)
    else:
        raise AssertionError("an archived memory is not recalled")
    assert "forgot faded (it was put away)" in memorydir.delete_memory(str(tmp_path), "faded")
    assert memorydir.list_archived(str(tmp_path)) == []


def test_upkeep_makes_no_model_call():
    source = open(upkeep.__file__, encoding="utf-8").read()
    for word in ("llm", "client", "DirectClient", "httpx", "requests"):
        assert f"import {word}" not in source and f"from minni_code.{word}" not in source
