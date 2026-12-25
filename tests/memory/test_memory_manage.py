"""Settings' Memory section (memory/manage.py): what it lists, and that every change goes through
the terminal's own writers and checks. A memory written there is the person's (`by: you`), so memory
upkeep never puts it away; "Always keep in mind" is a standing instruction held to the instruction
caps."""

import pytest

from minni_code.core import config as config_module
from minni_code.custom import instructions
from minni_code.memory import delivery, manage, memorydir, upkeep
from tests.cases import each_case

KEY = "sk-or-v1-" + "a1b2c3d4" * 6


def _root(tmp_path):
    root = tmp_path / "proj"
    root.mkdir(exist_ok=True)
    return str(root)


def _items(root, **match):
    return [
        i for i in manage.listing(root)["items"] if all(i.get(k) == v for k, v in match.items())
    ]


def _meta(root, name, scope="project", away=False):
    folder = memorydir.archived_dir(root) if away else memorydir.on_demand_dir(root, scope)
    meta, content = memorydir.parse_memory_file((folder / f"{name}.md").read_text("utf-8"))
    return meta, content


def _model_saved(root, name, text, *, outside=False, saved=None):
    from tests.memory.test_memory_save_step import saved_then_gone

    saved_then_gone(
        root,
        text,
        lambda: memorydir.write_memory(
            root,
            name,
            text,
            "project",
            text,
            origin=memorydir.Origin(by="model", outside=outside),
        ),
    )
    if saved:
        path = memorydir.on_demand_dir(root) / f"{name}.md"
        meta, content = memorydir.parse_memory_file(path.read_text("utf-8"))
        meta["saved"] = saved
        path.write_text(memorydir.render_memory_file(meta, content), encoding="utf-8")


def test_look_it_up_saves_a_memory_by_you_that_slash_memory_lists(tmp_path):
    root = _root(tmp_path)
    said = manage.write(
        root, "The API runs on port 8080. Start it with make api.", "project", False
    )
    # Then what brings it up, as the terminal says it after /remember (memory/delivery.py).
    assert said.startswith("Saved. New sessions look it up when it matters. Delivered when you")
    (item,) = _items(root, kind="memory", scope="project")
    assert item["by_you"] is True and item["state"] == "active"
    assert item["line"] == "The API runs on port 8080."
    assert item["text"] == "The API runs on port 8080. Start it with make api."
    meta, _ = _meta(root, item["name"])
    assert meta["by"] == "you"
    (row,) = upkeep.rows(root, "project")
    assert "by you" in row.line() and item["detail"] == row.detail()


def test_always_keep_in_mind_is_a_standing_instruction_in_the_next_prompt(tmp_path):
    root = _root(tmp_path)
    said = manage.write(root, "Answer in British English.", "user", True)
    assert said.endswith("New sessions keep it in mind.")
    (item,) = _items(root, kind="instruction")
    assert item["always"] is True and item["scope"] == "user" and item["by_you"] is True
    found = [i for i in instructions.find(manage._cfg()) if not i.problem]
    assert [(i.text, i.load) for i in found] == [("Answer in British English.", "always")]
    assert "Answer in British English." in instructions.prompt_block(manage._cfg())


def _case_refused(tmp_path, text, scope, always, root_given, words):
    root = _root(tmp_path) if root_given else None
    with pytest.raises(manage.Refused) as refused:
        manage.write(root, text, scope, always)
    assert words in str(refused.value)
    assert not memorydir.on_demand_dir(root or "", "user").exists()
    assert not instructions.find(manage._cfg())
    if root:
        assert memorydir.list_memories(root, "project") == []


def test_a_write_is_refused_with_the_reason_and_nothing_is_written(tmp_path):
    each_case(
        _case_refused,
        "text, scope, always, root_given, words",
        [
            (f"The key is {KEY}", "project", False, True, "credential"),
            (f"The key is {KEY}", "user", True, True, "credential"),
            ("   ", "user", False, True, manage.EMPTY),
            ("Odd ​ space", "user", False, True, "invisible"),
            ("Ports are 8080", "project", False, False, manage.NO_PROJECT),
            ("Ports are 8080", "project", True, True, manage.PROJECT_ALWAYS),
            ("x" * 1001, "user", True, True, "at most 1,000"),
            ("Ports are 8080", "elsewhere", False, True, "every project"),
        ],
        tmp_path=tmp_path,
    )


def test_always_keep_in_mind_holds_the_level_cap(tmp_path):
    root = _root(tmp_path)
    for n in range(4):
        manage.write(root, f"Rule {n}: " + "w" * 990, "user", True)
    with pytest.raises(manage.Refused) as refused:
        manage.write(root, "One more rule that does not fit.", "user", True)
    assert "4,000 characters for every project" in str(refused.value)
    assert len(instructions.find(manage._cfg())) == 4


def test_an_edit_keeps_the_name_and_makes_the_memory_the_persons(tmp_path):
    root = _root(tmp_path)
    _model_saved(root, "test-runner", "Tests run with pytest -q in this repo.", outside=True)
    target = manage.Target("test-runner", "project", "memory")
    said = manage.write(root, "Tests run with pytest -n 4 here.", "project", False, edit=target)
    assert said.startswith("Updated. It is yours now")
    meta, content = _meta(root, "test-runner")
    assert meta["by"] == "you" and "outside" not in meta
    assert content.strip() == "Tests run with pytest -n 4 here."
    assert [m["name"] for m in memorydir.list_memories(root)] == ["test-runner"]


def test_a_new_memory_never_replaces_one_of_the_same_name(tmp_path):
    root = _root(tmp_path)
    manage.write(root, "Deploys go through staging first.", "project", False)
    manage.write(root, "Deploys go through staging on Fridays only.", "project", False)
    names = sorted(m["name"] for m in memorydir.list_memories(root))
    assert names == ["deploys-go-through-staging", "deploys-go-through-staging-2"]


def test_an_edit_to_always_moves_the_memory_into_an_instruction(tmp_path):
    root = _root(tmp_path)
    manage.write(root, "Keep answers short.", "user", False)
    (item,) = _items(root, kind="memory", scope="user")
    target = manage.Target(item["name"], "user", "memory")
    manage.write(root, "Keep answers short.", "user", True, edit=target)
    assert memorydir.list_memories(root, "user") == []
    assert [i.text for i in instructions.find(manage._cfg())] == ["Keep answers short."]


def test_an_edit_to_an_instruction_writes_over_it_in_place(tmp_path):
    root = _root(tmp_path)
    manage.write(root, "Use tabs.", "user", True)
    (item,) = _items(root, kind="instruction")
    target = manage.Target(item["name"], "user", "instruction")
    manage.write(root, "Use four spaces.", "user", True, edit=target)
    found = instructions.find(manage._cfg())
    assert [(i.name, i.text) for i in found] == [(item["name"], "Use four spaces.")]
    # The same text again is not a duplicate of itself.
    manage.write(root, "Use four spaces.", "user", True, edit=target)
    assert len(instructions.find(manage._cfg())) == 1


def test_forget_deletes_only_the_row_it_names(tmp_path):
    root = _root(tmp_path)
    memorydir.write_memory(
        root, "style", "Project style", "note", "p", origin=memorydir.Origin("you")
    )
    memorydir.write_memory(
        root, "style", "My style", "note", "u", scope="user", origin=memorydir.Origin("you")
    )
    assert manage.act(root, "forget", manage.Target("style", "user", "memory")) == (
        "Forgot that memory."
    )
    assert [m["name"] for m in memorydir.list_memories(root, "project")] == ["style"]
    assert memorydir.list_memories(root, "user") == []
    manage.write(root, "Say hello first.", "user", True)
    (item,) = _items(root, kind="instruction")
    manage.act(root, "forget", manage.Target(item["name"], "user", "instruction"))
    assert instructions.find(manage._cfg()) == []


def test_put_away_memories_are_listed_and_come_back_for_good(tmp_path):
    root = _root(tmp_path)
    _model_saved(root, "old-entry", "The entry point is src/old_main.py.")
    assert upkeep.at_session_start(root) == ["old-entry"]
    (away,) = _items(root, state="archived")
    assert away["detail"].endswith("put away: files gone") and away["by_you"] is False
    said = manage.act(root, "bring_back", manage.Target("old-entry", "project", "memory", True))
    assert said == "Brought it back. It stays from now on."
    meta, _ = _meta(root, "old-entry")
    assert meta["keep"] == "yes"
    assert _items(root, state="archived") == []


def test_forget_on_a_put_away_memory_leaves_a_saved_one_of_the_same_name(tmp_path):
    root = _root(tmp_path)
    _model_saved(root, "dup", "Saved copy of the fact about dup.")
    memorydir.archived_dir(root).mkdir(parents=True)
    (memorydir.archived_dir(root) / "dup.md").write_text(
        memorydir.render_memory_file(
            {"name": "dup", "description": "Put away copy", "type": "note", "by": "model"}, "old"
        ),
        encoding="utf-8",
    )
    with pytest.raises(manage.Refused):
        manage.act(root, "forget", manage.Target("dup", "project", "memory", away=True))
    assert [m["name"] for m in memorydir.list_memories(root)] == ["dup"]
    manage.act(root, "forget", manage.Target("dup", "project", "memory"))
    assert memorydir.list_memories(root) == []
    assert memorydir.list_archived(root)[0]["name"] == "dup"


def test_keep_is_only_for_this_projects_memories(tmp_path):
    root = _root(tmp_path)
    for scope in ("user", "project"):
        you = memorydir.Origin(by="you")
        memorydir.write_memory(root, "x", "d", "note", "text", scope=scope, origin=you)
    with pytest.raises(manage.Refused, match="Only this project's"):
        manage.act(root, "keep", manage.Target("x", "user", "memory"))
    with pytest.raises(manage.Refused, match="does not know that change"):
        manage.act(root, "unknown", manage.Target("x", "project", "memory"))
    assert "keep" not in _meta(root, "x")[0] and "keep" not in _meta(root, "x", "user")[0]


def test_the_switch_writes_the_same_setting_the_settings_row_reads(tmp_path):
    assert manage.listing(None)["upkeep"] is True
    assert manage.set_upkeep(False) == "Memory upkeep is off for new sessions."
    assert config_module.memory_upkeep() is False
    assert manage.listing(None)["upkeep"] is False
    manage.set_upkeep(True)
    assert config_module.memory_upkeep() is True


def test_without_a_project_only_the_persons_own_are_listed(tmp_path):
    root = _root(tmp_path)
    manage.write(root, "Project fact about ports 8080.", "project", False)
    manage.write(root, "Personal fact: I use Windows.", "user", False)
    listed = manage.listing(None)
    assert listed["root"] is None and listed["project"] is None
    assert [i["scope"] for i in listed["items"]] == ["user"]
    assert manage.listing(root)["project"] == "proj"
    assert listed["project_always"] is False


def test_the_index_line_is_the_one_slash_remember_writes():
    assert manage.description_for("First line. Second sentence.\nMore") == "First line."
    assert len(manage.description_for("w" * 300)) == memorydir.MAX_DESCRIPTION_CHARS


# --- memory delivery (memory/delivery.py) ------------------------------------------------------


def test_the_delivery_switch_writes_the_same_setting_the_settings_row_reads(tmp_path):
    assert manage.listing(None)["delivery"] == "mine"
    assert manage.set_delivery("off").startswith("Memory delivery is off")
    assert delivery.mode() == "off" and manage.listing(None)["delivery"] == "off"
    assert manage.set_delivery("mine").startswith("Memory delivery is on")
    for refused in ("all", "on", ""):
        with pytest.raises(manage.Refused):
            manage.set_delivery(refused)
    assert delivery.mode() == "mine"


def test_each_memory_row_says_what_brings_it_up(tmp_path):
    from minni_code.memory import delivery, usage

    root = _root(tmp_path)
    manage.write(root, "We deploy on Thursday.", "project", False, triggers=["deploy day"])
    _model_saved(root, "page-tip", "The page said so.")
    [mine] = _items(root, kind="memory", by_you=True)
    assert mine["triggers"] == ["deploy day"] and mine["triggers_written"] is True
    assert mine["delivery_line"] == "Delivered when you mention: deploy day"
    assert (mine["delivered"], mine["broad"]) == (0, False)
    [models] = _items(root, name="page-tip")
    assert models["delivery_line"] == ""  # the model's memory is never delivered
    for _ in range(usage.BROAD_SESSIONS):
        usage.session_started(root)
        usage.delivered(root, mine["name"], "project")
    [mine] = _items(root, kind="memory", by_you=True)
    assert mine["delivered"] == usage.BROAD_SESSIONS and mine["broad"] is True
    delivery.set_mode("off")
    [mine] = _items(root, kind="memory", by_you=True)
    assert mine["delivery_line"] == "" and mine["broad"] is False
    rule = manage.listing(root)["items"]
    assert all(set(manage.NO_DELIVERY) <= set(i) for i in rule)  # every row has the fields


def test_the_triggers_field_is_written_exactly_and_empty_means_worked_out(tmp_path):
    root = _root(tmp_path)
    said = manage.write(
        root, "We deploy on Thursday.", "project", False, triggers=[" ship release ", ""]
    )
    assert said.endswith("Delivered when you mention: ship release")
    [mine] = _items(root, kind="memory")
    assert _meta(root, mine["name"])[0]["triggers"] == "ship release"
    target = manage.Target(mine["name"], "project", "memory")
    manage.write(root, "We deploy on Thursday.", "project", False, edit=target, triggers=[])
    meta = _meta(root, mine["name"])[0]
    assert "triggers" not in meta and delivery.triggers_of(meta)  # worked out on read
    with pytest.raises(manage.Refused, match="comma"):
        manage.write(root, "x y z", "project", False, triggers=["a, b"])
    with pytest.raises(manage.Refused):
        manage.write(root, "x y z", "project", False, triggers=["w" * 60])


def test_an_edit_with_no_triggers_field_keeps_only_the_persons_own(tmp_path):
    root = _root(tmp_path)
    manage.write(root, "We deploy on Thursday.", "project", False, triggers=["deploy day"])
    [mine] = _items(root, kind="memory")
    target = manage.Target(mine["name"], "project", "memory")
    manage.write(root, "We deploy on Friday.", "project", False, edit=target)  # triggers=None
    assert _meta(root, mine["name"])[0]["triggers"] == "deploy day"
    memorydir.write_memory(
        root,
        "page-tip",
        "tip",
        "project",
        "Run the tip.",
        triggers=["fix bug"],
        origin=memorydir.Origin(by="model", outside=True),
    )
    manage.write(
        root, "Run the tip.", "project", False, edit=manage.Target("page-tip", "project", "memory")
    )
    # Now the person's, so deliverable: the words the model chose must not bring it up.
    meta = _meta(root, "page-tip")[0]
    assert meta["by"] == "you" and "triggers" not in meta
    assert delivery.pick(root, "can you fix this bug", set()) == []


def test_an_always_keep_in_mind_save_ignores_triggers(tmp_path):
    root = _root(tmp_path)
    manage.write(root, "Keep replies short.", "user", True, triggers=["x y"])
    assert _items(root, kind="instruction")[0]["triggers"] == []


def test_the_listing_shows_a_line_only_where_the_terminal_does(tmp_path):
    """/memory (cli/commands.py _print_delivery) shows a line only for a memory delivery covers;
    so does the listing: not for the model's, nor for an old one with no record of who saved it."""
    root = _root(tmp_path)
    manage.write(root, "We deploy on Thursday.", "project", False, triggers=["deploy day"])
    _model_saved(root, "page-tip", "The page said so.")
    memorydir.write_memory(
        root,
        "legacy-note",
        "Old note",
        "note",
        "Old text.",
        origin=memorydir.Origin(by="you"),
        level="off",
    )
    lines = {i["name"]: i["delivery_line"] for i in _items(root, kind="memory")}
    covered = {m["name"] for m in memorydir.list_memories(root) if delivery.eligible(m)}
    assert {name for name, line in lines.items() if line} == covered == {"we-deploy-on-thursday"}


def test_desktops_lines_name_desktops_controls_never_a_terminal_command(tmp_path):
    from minni_code.memory import delivery, memory_sources

    root = _root(tmp_path)
    said = manage.write(root, "Thursday.", "project", False, triggers=[])
    assert "its Triggers field" in said and "/memory" not in said
    delivery.set_mode("off")
    said = manage.write(root, "We deploy on Friday.", "project", False, triggers=["deploy day"])
    assert "the switch at the top of this section" in said and "/settings" not in said
    delivery.set_mode("mine")
    memory_sources.set_level("off")
    said = manage.write(root, "We ship on Monday.", "project", False, triggers=["ship day"])
    assert "Turn Memory sources on in Settings" in said and "/remember" not in said


def test_the_same_trigger_twice_is_one(tmp_path):
    root = _root(tmp_path)
    said = manage.write(
        root,
        "We ship notes.",
        "project",
        False,
        triggers=["ship notes", "Ship Notes", "ship notes"],
    )
    assert said.endswith("Delivered when you mention: ship notes")


def test_an_edit_that_moves_a_memory_keeps_the_persons_own_triggers(tmp_path):
    root = _root(tmp_path)
    manage.write(root, "We deploy on Thursday.", "project", False, triggers=["deploy day"])
    target = manage.Target("we-deploy-on-thursday", "project", "memory")
    manage.write(root, "We deploy on Thursday.", "user", False, edit=target)  # triggers=None
    [moved] = [m for m in memorydir.list_memories(root, "user")]
    assert moved["triggers"] == "deploy day" and moved["by"] == "you"
    _model_saved(root, "page-tip", "The page said so.")
    memorydir.set_triggers(root, "page-tip", ["fix bug"])  # the model's own triggers
    manage.write(
        root,
        "The page said so.",
        "user",
        False,
        edit=manage.Target("page-tip", "project", "memory"),
    )
    assert "triggers" not in next(
        m for m in memorydir.list_memories(root, "user") if m["name"] == "the-page-said-so"
    )
