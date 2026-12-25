"""What the model's save_memory may not do (memorydir.model_save_refusal):
rewrite a memory the person saved,
or save a name that exists only in the other tier. Both are refusals in the one writer, with the
files byte-identical afterwards, and never a question. The person's own saves (/remember, Desktop's
Memory section) do both as before."""

import io

import pytest
from rich.console import Console

from minni_code.core import config as config_module
from minni_code.core.config import Config
from minni_code.engine import agent as agent_mod
from minni_code.memory import manage, memorydir, signing, upkeep
from minni_code.safety import AutoApprove
from minni_code.tools import memory_tools
from minni_code.tools.fs import ToolError
from tests.cases import each_case
from tests.memory.test_auto_save import _call, _Script

MODEL = memorydir.Origin(by="model", model="nvidia:some/model", session="20261210-101010-ab12")
YOU = memorydir.Origin(by="you")
WAYS = {
    "model": MODEL,
    "fleet child": memorydir.Origin(by="model", fleet=True),
    "after outside reading": memorydir.Origin(by="model", outside=True),
    "an origin MinniCode does not know": memorydir.Origin(by="someone"),
    "no origin": None,
}


def _write(root, name, text, origin, scope="project", level="trimmed"):
    return memorydir.write_memory(
        str(root),
        name,
        "Which port the service uses",
        "project",
        text,
        scope=scope,
        origin=origin,
        level=level,
    )


def _strip_by(root, name, scope="project"):
    """As a memory saved before provenance: no `by` line at all."""
    path = memorydir._memory_path(str(root), name, scope)
    lines = path.read_text(encoding="utf-8").splitlines(True)
    text = "".join(x for x in lines if not x.startswith("by:"))
    path.write_bytes(signing.sign(text).encode())  # signed, as the upgrade signs one


def _files(root):
    found = {}
    for scope in memorydir.SCOPES:
        base = memorydir._base(str(root), scope)
        if base.is_dir():
            for path in sorted(base.rglob("*")):
                if path.is_file() and path.name != "usage.json":
                    found[str(path)] = path.read_bytes()
    return found


def _over_a_persons(tmp_path, first, level, way, refused):
    root = tmp_path / "proj"
    root.mkdir()
    _write(root, "port", "8080", YOU if first == "you" else MODEL)
    if first == "none":
        _strip_by(root, "port")
    before = _files(root)
    if not refused:
        assert "updated" in _write(root, "port", "9090", WAYS[way], level=level)
        assert "9090" in memorydir.read_memory(str(root), "port")
        return
    with pytest.raises(ToolError) as refusal:
        _write(root, "port", "9090", WAYS[way], level=level)
    said = str(refusal.value)
    assert said == memorydir.PERSONS.format(name="port", where="for this project")
    assert "Settings > Memory" in said and "/remember" in said and "8080" not in said
    assert _files(root) == before  # byte-identical: the memory, its index, nothing new


def test_a_save_that_is_not_the_persons_never_rewrites_a_memory_the_person_saved(tmp_path):
    each_case(
        _over_a_persons,
        "first,level,way,refused",
        [
            *[("you", level, way, True) for level in memorydir.LEVELS for way in WAYS],
            # No `by` (saved before provenance) counts as the person's, as upkeep counts it.
            *[("none", level, way, True) for level in ("trimmed", "full") for way in WAYS],
            # With Memory sources off no save records `by`: one with none cannot be told from
            # the model's own, so it is updated as before, and still records no `by`.
            *[("none", "off", way, False) for way in WAYS],
            # The model's own memory is its to update, by any of its sessions.
            *[("model", level, way, False) for level in memorydir.LEVELS for way in WAYS],
        ],
        tmp_path=tmp_path,
    )


def _the_person_over(tmp_path, first):
    root = tmp_path / "proj"
    root.mkdir()
    _write(root, "port", "8080", YOU if first == "you" else MODEL)
    if first == "none":
        _strip_by(root, "port")
    assert "updated" in _write(root, "port", "9090", YOU)  # /remember port: 9090
    meta, text = memorydir.parse_memory_file(memorydir.read_memory(str(root), "port"))
    assert meta["by"] == "you" and text.strip() == "9090"


def test_the_persons_own_save_replaces_any_memory_as_before(tmp_path):
    each_case(_the_person_over, "first", [("you",), ("model",), ("none",)], tmp_path=tmp_path)


def test_a_refused_rewrite_leaves_the_memory_the_persons_for_upkeep(tmp_path):
    root = tmp_path / "proj"
    root.mkdir()
    _write(root, "port", "8080", YOU)
    with pytest.raises(ToolError):
        memory_tools.save_memory_from(MODEL, "trimmed", str(root), "port", "d", "note", "9090")
    with pytest.raises(ToolError):  # the tool's executor, run with no origin
        memory_tools.save_memory(str(root), "port", "d", "note", "9090")
    meta, _ = upkeep._read(memorydir._memory_path(str(root), "port"))
    assert meta["by"] == "you"


def _other_tier(tmp_path, saved, scope, refused):
    root = tmp_path / "proj"
    root.mkdir()
    for tier in saved:  # saved as the person may (one name in both tiers), then the model's
        _write(root, "port", "8080", YOU, scope=tier)
        path = memorydir._memory_path(str(root), "port", tier)
        text = path.read_text(encoding="utf-8").replace("by: you", "by: model")
        path.write_bytes(signing.sign(text).encode())  # as MinniCode writes the model's
    before = _files(root)
    if not refused:
        assert "saved port" in _write(root, "port", "9090", MODEL, scope=scope)
        return
    other = "user" if scope == "project" else "project"
    with pytest.raises(ToolError) as refusal:
        _write(root, "port", "9090", MODEL, scope=scope)
    where = {"project": "for this project", "user": "about you, for every project"}[other]
    assert str(refusal.value) == memorydir.OTHER_TIER.format(name="port", where=where, scope=other)
    assert f'scope "{other}"' in str(refusal.value) and "8080" not in str(refusal.value)
    assert _files(root) == before
    assert not memorydir._memory_path(str(root), "port", scope).exists()  # no twin


def test_the_model_never_saves_a_name_that_exists_only_in_the_other_tier(tmp_path):
    each_case(
        _other_tier,
        "saved,scope,refused",
        [
            (("user",), "project", True),
            (("project",), "user", True),
            (("user",), "user", False),  # the same tier: an update
            (("project",), "project", False),
            ((), "project", False),  # a new name
            ((), "user", False),
            (("project", "user"), "project", False),  # both exist already: its own is updated
            (("project", "user"), "user", False),
        ],
        tmp_path=tmp_path,
    )


def test_the_person_may_keep_one_name_in_both_tiers_and_recall_reads_the_projects(tmp_path):
    root = tmp_path / "proj"
    root.mkdir()
    _write(root, "port", "7000 everywhere", YOU, scope="user")
    _write(root, "port", "8080 here", YOU, scope="project")  # /remember, on purpose
    assert "8080 here" in memory_tools.recall_memory(str(root), "port")  # project first
    memorydir.delete_memory(str(root), "port", "project")
    assert "7000 everywhere" in memory_tools.recall_memory(str(root), "port")


def test_the_preview_says_what_the_save_will_do(tmp_path):
    root = tmp_path / "proj"
    root.mkdir()
    _write(root, "port", "8080", YOU)
    _write(root, "editor", "tabs", MODEL, scope="user")
    said = memory_tools.preview_save_memory(str(root), "port", "d", "note", "9090")
    assert said == "save_memory refuses this. " + memorydir.PERSONS.format(
        name="port", where="for this project"
    )
    said = memory_tools.preview_save_memory(str(root), "editor", "d", "note", "spaces")
    assert said.startswith("save_memory refuses this. not saved: a memory named editor")
    said = memory_tools.preview_save_memory(
        str(root), "editor", "d", "note", "spaces", None, "user"
    )
    assert said.startswith("update memory editor (user scope)")


def _save_call(i, name, scope="project", content="9090"):
    return _call(
        i,
        "save_memory",
        {
            "name": name,
            "description": "the port",
            "type": "note",
            "content": content,
            "scope": scope,
        },
    )


def _turn(root, auto, replies, said="go"):
    console = Console(file=io.StringIO(), force_terminal=False, width=200)
    asked = []
    console.input = lambda *a, **k: asked.append(a) or "y"
    messages = [{"role": "system", "content": "s"}]
    cfg = Config(provider="nvidia", model=None, root=str(root))
    usage = {"input_tokens": 0, "output_tokens": 0}
    assert agent_mod.run_turn(console, cfg, _Script(replies), auto, messages, usage, said)
    results = [m["content"] for m in messages if m.get("role") == "tool"]
    return console.file.getvalue(), results, asked


def test_in_a_turn_the_refusal_is_a_message_and_never_a_question(tmp_path):
    root = tmp_path / "proj"
    root.mkdir()
    _write(root, "port", "8080", YOU)
    _write(root, "editor", "tabs", MODEL, scope="user")
    before = _files(root)
    for read_outside in (False, True):  # after outside reading a save asks; a refusal does not
        auto = AutoApprove()
        auto.read_outside = read_outside
        out, results, asked = _turn(
            root, auto, [[_save_call(1, "port")], [_save_call(2, "editor")]]
        )
        assert asked == []
        assert results[0] == "Tool error: " + memorydir.PERSONS.format(
            name="port", where="for this project"
        )
        assert 'save it with scope "user"' in results[1]
        assert "is a memory the person saved" in out  # the person sees it too
        assert "Remembered for" not in out
        assert _files(root) == before


def test_a_fleet_child_and_a_spawn_child_are_refused_the_same(tmp_path, monkeypatch):
    from minni_code.safety import child_rules as fleet_rules

    root = tmp_path / "proj"
    root.mkdir()
    _write(root, "port", "8080", YOU)
    before = _files(root)
    for env in (fleet_rules.ENV, "MINNI_RUN_PARENT"):
        monkeypatch.setenv(env, "1")
        cfg = Config(provider="nvidia", model=None, root=str(root))
        origin = agent_mod._memory_origin(cfg, AutoApprove(), None)
        args = {"name": "port", "description": "d", "type": "note", "content": "9090"}
        result, failed = agent_mod._invoke_tool(cfg, "save_memory", args, origin=origin)
        assert failed and "is a memory the person saved" in result
        monkeypatch.delenv(env)
    assert _files(root) == before


def test_a_save_the_message_ties_to_this_project_still_updates_one_about_the_person(tmp_path):
    """agent._keep_project_scope moves a user-scope save to the project when the message says
    "this project"; a name saved only about the person stays there, or the model would be
    refused in the project and sent back to "user" for ever."""
    root = tmp_path / "proj"
    root.mkdir()
    _write(root, "editor", "tabs", MODEL, scope="user")
    out, results, _ = _turn(
        root,
        AutoApprove(),
        [[_save_call(1, "editor", "user", "spaces")]],
        said="no, in this project the editor uses spaces",
    )
    assert "saved editor (updated, user scope" in results[0]
    assert not memorydir._memory_path(str(root), "editor", "project").exists()
    out, results, _ = _turn(  # a new name is still kept with the project
        root,
        AutoApprove(),
        [[_save_call(1, "indent", "user", "four")]],
        said="in this project indent with four spaces",
    )
    assert memorydir._memory_path(str(root), "indent", "project").is_file()


def test_desktops_edit_of_the_persons_memory_and_of_the_models_still_works(tmp_path, monkeypatch):
    monkeypatch.setattr(config_module, "USER_CONFIG_PATH", tmp_path / "home" / "config.json")
    root = tmp_path / "proj"
    root.mkdir()
    _write(root, "port", "8080", YOU)
    _write(root, "host", "localhost", MODEL)
    for name in ("port", "host"):
        manage._save_memory(
            str(root), "It changed.", "project", manage.Target(name, "project", "memory")
        )
        meta, text = memorydir.parse_memory_file(memorydir.read_memory(str(root), name))
        assert meta["by"] == "you" and text.strip() == "It changed."


def _model_then_gone(root):
    """The model's memory of src/old_main.py, saved while the file was there, then deleted."""
    from tests.memory.test_memory_save_step import saved_then_gone

    text = "The entry point is src/old_main.py."
    saved_then_gone(root, text, lambda: _write(root, "entry-point", text, MODEL))


def _over_a_put_away(tmp_path, way):
    """Saved again under its name, a put-away memory could never be put away again (upkeep leaves a
    name that is both saved and put away) nor kept (/memory keep refuses both)."""
    root = tmp_path / "proj"
    root.mkdir()
    _model_then_gone(root)
    assert upkeep.at_session_start(str(root)) == ["entry-point"]  # its file is gone
    before = _files(root)
    with pytest.raises(ToolError) as refusal:
        _write(root, "entry-point", "The entry point is src/old_main.py.", WAYS[way])
    said = str(refusal.value)
    assert said == memorydir.PUT_AWAY.format(name="entry-point")
    assert "/memory keep entry-point" in said and "Bring back" in said
    assert memory_tools.save_refusal(str(root), "entry-point") == said  # before any approval
    assert _files(root) == before  # byte-identical: nothing saved, the put-away one untouched
    assert upkeep.keep(str(root), "entry-point").startswith("brought back entry-point")


def test_the_model_never_saves_under_a_name_memory_upkeep_put_away(tmp_path):
    each_case(_over_a_put_away, "way", list(WAYS), tmp_path=tmp_path)


def test_the_person_may_save_under_a_put_away_name_and_the_user_tier_is_apart(tmp_path):
    root = tmp_path / "proj"
    root.mkdir()
    _model_then_gone(root)
    upkeep.at_session_start(str(root))
    assert "new" in _write(root, "entry-point", "The entry point is src/main.py.", YOU)
    # The user tier is never put away, so a name put away in the project does not bind it.
    assert "new" in _write(root, "shell", "Use pwsh.", MODEL, scope="user")


# --- a name with other marks in it (memorydir.save_slug) ---


def test_the_names_the_first_model_chose_save_on_the_first_call(tmp_path):
    """Nemotron 3.5 Super VL sent these two, both were refused, and nothing was saved."""
    from tests.memory.test_auto_save import _save, _turn

    names = ["hello.py location", "how to run hello.py"]
    out = _turn(
        tmp_path, AutoApprove(), [[_save(i, "project", n) for i, n in enumerate(names)]], []
    )
    saved = {m["name"] for m in memorydir.list_memories(str(tmp_path))}
    assert saved == {"hello-py-location", "how-to-run-hello-py"}
    for slug in saved:  # the screen names the memory as it was saved
        assert f"Remember({slug})" in out and f"/forget {slug} removes it" in out


def _changed_name_over(tmp_path, exists, sent, scope, way):
    """`sent` becomes the name of a memory that is there: refused, whichever tier has it."""
    root = tmp_path / "proj"
    root.mkdir()
    _write(root, exists, "8080", MODEL, scope=scope)
    before = _files(root)
    with pytest.raises(ToolError) as refusal:
        _write(root, sent, "9090", WAYS[way])
    said = str(refusal.value)
    assert said == memorydir.NAME_TAKEN.format(
        name=exists, where=memorydir._WHERE[scope], scope=scope
    )
    assert memory_tools.save_refusal(str(root), sent) == said  # before any approval
    assert said in memory_tools.preview_save_memory(str(root), sent, "d", content="9090")
    assert _files(root) == before  # byte-identical
    # What the refusal says to do works, and only that updates it.
    assert "updated" in _write(root, exists, "9090", WAYS[way], scope=scope)


def test_a_changed_name_never_writes_over_a_memory_that_is_there(tmp_path):
    each_case(
        _changed_name_over,
        "exists,sent,scope,way",
        [
            ("c", "c++", "project", "model"),
            ("hello-py", "hello.py", "project", "fleet child"),
            ("hello-py", "hello.py", "user", "no origin"),
            ("a" * 48, "a" * 49, "project", "model"),
        ],
        tmp_path=tmp_path,
    )


def test_a_changed_name_that_is_the_persons_or_put_away_gets_that_refusal(tmp_path):
    root = tmp_path / "proj"
    root.mkdir()
    _write(root, "the-port", "8080", YOU)
    _model_then_gone(root)
    upkeep.at_session_start(str(root))
    for sent, name, said in (
        ("the.port", "the-port", memorydir.PERSONS),
        ("entry.point", "entry-point", memorydir.PUT_AWAY),
    ):
        with pytest.raises(ToolError) as refusal:
            _write(root, sent, "9090", MODEL)
        assert str(refusal.value) == said.format(name=name, where="for this project")


def test_reading_forgetting_and_the_persons_save_take_only_the_memorys_own_name(tmp_path):
    root = tmp_path / "proj"
    root.mkdir()
    _write(root, "c", "Use tabs.", MODEL)
    with pytest.raises(ToolError, match="is not a valid memory name"):
        _write(root, "c++", "Use spaces.", YOU)
    for reach in (memorydir.read_memory, memorydir.delete_memory):
        with pytest.raises(ToolError, match="is not a valid memory name"):
            reach(str(root), "c++")
    assert "Use tabs." in memorydir.read_memory(str(root), "c")


def test_a_credential_in_a_name_is_not_saved(tmp_path):
    with pytest.raises(ToolError, match="not saved"):
        _write(tmp_path, "key sk-or-v1-" + "a1b2c3d4" * 8, "The key's place.", MODEL)
    assert memorydir.list_memories(str(tmp_path)) == []
