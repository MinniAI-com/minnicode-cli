"""Saved memories: src/minni_code/memory/memorydir.py and the recall_memory/save_memory tools --
the MinniMemoryMCP layout (AlwaysOnMemory.md index + OnDemandMemory/<slug>.md) applied
to MinniCode itself so it can save a durable fact in one session and recall it later."""

import io
import subprocess
import sys

import pytest
from rich.console import Console

from minni_code import memory
from minni_code.core.config import Config
from minni_code.engine import agent as agent_mod
from minni_code.memory import memorydir
from minni_code.safety import AutoApprove
from minni_code.tools import fs
from minni_code.tools.fs import ToolError
from tests.cases import each_case

WIN = sys.platform == "win32"


def _cfg(root, **kw) -> Config:
    base = dict(
        provider="nvidia",
        model=None,
        root=str(root),
        user_memory_path=str(root / "no-user-memory.md"),
    )
    base.update(kw)
    return Config(**base)


def _console():
    buf = io.StringIO()
    return Console(file=buf, force_terminal=False, width=200), buf


# --- validate_slug ---


def _case_test_validate_slug_refuses(bad):
    with pytest.raises(ToolError):
        memorydir.validate_slug(bad)


def test_validate_slug_refuses():
    each_case(
        _case_test_validate_slug_refuses,
        "bad",
        ["../x", "a" * 49, "", "-a", "_a", ".", "a/b", "a\\b", "é"],
    )


def _case_test_validate_slug_accepts(good):
    assert memorydir.validate_slug(good) == good


def test_validate_slug_accepts():
    each_case(_case_test_validate_slug_accepts, "good", ["a", "git-rules-1", "a" * 48, "note9"])


def _case_test_validate_slug_puts_a_near_miss_in_the_allowed_form(given, slug):
    # Walk-through: two save_memory calls failed on snake_case before a retry.
    assert memorydir.validate_slug(given) == slug


def test_validate_slug_puts_a_near_miss_in_the_allowed_form():
    each_case(
        _case_test_validate_slug_puts_a_near_miss_in_the_allowed_form,
        "given,slug",
        [("release_manager", "release-manager"), ("A", "a"), ("Git Rules", "git-rules")],
    )


# --- save_slug: a model's save takes a name with other marks in it ---


def _case_test_save_slug_keeps_the_name_in_the_allowed_form(given, slug):
    assert memorydir.save_slug(given) == slug


def test_save_slug_keeps_the_name_in_the_allowed_form():
    each_case(
        _case_test_save_slug_keeps_the_name_in_the_allowed_form,
        "given,slug",
        [
            ("hello.py location", "hello-py-location"),  # Nemotron 3.5 Super VL's two names
            ("how to run hello.py", "how-to-run-hello-py"),
            ("test-command", "test-command"),
            ("release_manager", "release-manager"),
            ("a - b", "a---b"),  # allowed already, so the name it always had
            ("(v1.2) notes!", "v1-2-notes"),
            ("a" * 48, "a" * 48),
            ("word " * 9 + "end", "word-" * 9 + "end"),  # 48 characters, a word's end
            ("word " * 9 + "ends", ("word-" * 9)[:-1]),  # 49: the last word goes
            ("a" * 60, "a" * 48),  # one word: nowhere else to cut
        ],
    )


def _case_test_save_slug_refuses(bad):
    with pytest.raises(ToolError, match="is not a valid memory name"):
        memorydir.save_slug(bad)


def test_save_slug_refuses_a_path_and_a_name_it_would_have_to_change():
    each_case(
        _case_test_save_slug_refuses,
        "bad",
        ["../x", "a/b", "a\\b", "/etc/x", "C:x", "c:\\x", "..", ".", "", None, "é", "日本 notes"],
    )


# --- write / read ---


def test_write_then_read_verbatim(tmp_path):
    result = memorydir.write_memory(
        str(tmp_path), "git-rules-1", "how to branch", "note", "always branch first"
    )
    assert "saved git-rules-1 (new, 1 memory)" == result

    text = memorydir.read_memory(str(tmp_path), "git-rules-1")
    assert text.startswith("---\n")
    assert "name: git-rules-1" in text
    assert "description: how to branch" in text
    assert "type: note" in text
    assert text.rstrip("\n").endswith("always branch first")


def test_write_with_triggers(tmp_path):
    memorydir.write_memory(str(tmp_path), "trig-1", "d", "note", "content", triggers=["a", "b b"])
    text = memorydir.read_memory(str(tmp_path), "trig-1")
    assert "triggers: a, b b" in text


def test_update_replaces_content_and_description(tmp_path):
    # The model's own memory, updated by the model. One with no `by` is the person's, and only
    # their own save replaces it (tests/memory/test_memory_save_guards.py).
    model = memorydir.Origin(by="model")
    memorydir.write_memory(
        str(tmp_path), "s1", "first description", "note", "first content", origin=model
    )
    result = memorydir.write_memory(
        str(tmp_path), "s1", "second description", "note", "second content", origin=model
    )
    assert "saved s1 (updated, 1 memory)" == result

    text = memorydir.read_memory(str(tmp_path), "s1")
    assert "description: second description" in text
    assert "first description" not in text
    assert "second content" in text
    assert "first content" not in text


def test_content_over_cap_refused(tmp_path):
    with pytest.raises(ToolError, match="4000"):
        memorydir.write_memory(str(tmp_path), "s1", "d", "note", "x" * 4001)


def test_description_over_cap_is_cut_to_the_cap(tmp_path):
    # Once refused; three refusals in a row cost Nemotron three requests.
    memorydir.write_memory(str(tmp_path), "s1", "x" * 121, "note", "content")
    saved = "".join(
        p.read_text(encoding="utf-8") for p in memorydir.memory_dir(str(tmp_path)).rglob("*.md")
    )
    assert "x" * 120 in saved and "x" * 121 not in saved


def test_bad_type_refused(tmp_path):
    with pytest.raises(ToolError, match="not a memory type"):
        memorydir.write_memory(str(tmp_path), "s1", "d", "bogus", "content")


def test_empty_content_refused(tmp_path):
    with pytest.raises(ToolError):
        memorydir.write_memory(str(tmp_path), "s1", "d", "note", "   ")


# --- index ---


def test_index_rebuilt_sorted_with_exact_format(tmp_path):
    memorydir.write_memory(str(tmp_path), "zeta", "z desc", "note", "z content")
    memorydir.write_memory(str(tmp_path), "alpha", "a desc", "note", "a content")

    text = memorydir.index_path(str(tmp_path)).read_text(encoding="utf-8")
    assert text == "# Memory\n\n- alpha: a desc\n- zeta: z desc\n"


def test_a_long_index_sends_a_subset_never_cut_at_200_lines(tmp_path):
    # With memory/search.py, past half the cap the index sends a subset and a line saying how
    # many more are saved, so the 200-line cut (still there as a backstop)
    # is never reached and no memory is dropped without a word.
    from minni_code.memory import search

    for i in range(210):
        memorydir.write_memory(str(tmp_path), f"m-{i:03d}", f"desc {i}", "note", f"content {i}")

    lines = memorydir.load_memory_index(str(tmp_path)).splitlines()
    assert lines[-1] != "[...memory file truncated...]"
    assert len(lines) <= search.HALF_LINES + 1
    listed = len([line for line in lines if line.startswith("- m-")])
    assert f"({210 - listed} more saved: search_memory(query)" in lines[-1]


def test_malformed_on_demand_file_skipped(tmp_path):
    memorydir.write_memory(str(tmp_path), "good", "d", "note", "content")
    bad = memorydir.on_demand_dir(str(tmp_path)) / "bad.md"
    bad.write_text("not frontmatter at all\n", encoding="utf-8")

    names = [m["name"] for m in memorydir.list_memories(str(tmp_path))]
    assert names == ["good"]


def test_load_memory_index_empty_when_absent(tmp_path):
    assert memorydir.load_memory_index(str(tmp_path)) == ""


def test_rebuild_removes_index_when_no_memories_left(tmp_path):
    memorydir.write_memory(str(tmp_path), "only", "d", "note", "content")
    assert memorydir.index_path(str(tmp_path)).is_file()

    memorydir.delete_memory(str(tmp_path), "only")
    assert not memorydir.index_path(str(tmp_path)).is_file()
    assert memorydir.load_memory_index(str(tmp_path)) == ""


# --- recall / delete ---


def test_recall_missing_lists_names(tmp_path):
    memorydir.write_memory(str(tmp_path), "a", "d", "note", "content")
    memorydir.write_memory(str(tmp_path), "b", "d", "note", "content")

    with pytest.raises(ToolError, match="no memory named x; saved memories: a, b"):
        memorydir.read_memory(str(tmp_path), "x")


def test_recall_missing_with_none_saved(tmp_path):
    with pytest.raises(ToolError, match="no saved memories"):
        memorydir.read_memory(str(tmp_path), "x")


def test_delete_missing_errors(tmp_path):
    with pytest.raises(ToolError, match="no memory named x"):
        memorydir.delete_memory(str(tmp_path), "x")


# --- fs jail: the memory path is refused like any other .minni_code path ---


def test_fs_refuses_reads_and_writes_under_memory_dir(tmp_path):
    memorydir.write_memory(str(tmp_path), "a", "d", "note", "content")
    rel = ".minni_code/memory/OnDemandMemory/a.md"
    with pytest.raises(ToolError, match=r"\.minni_code"):
        fs.read_file(str(tmp_path), rel)
    with pytest.raises(ToolError, match=r"\.minni_code"):
        fs.write_file(str(tmp_path), rel, "x")


# --- system prompt integration ---


def test_system_prompt_has_memory_section_only_when_non_empty(tmp_path):
    cfg = _cfg(tmp_path)
    prompt = memory.load_system_prompt(cfg)
    assert "MEMORY (saved in MinniCode's home" not in prompt

    memorydir.write_memory(str(tmp_path), "s1", "a fact", "note", "content")
    prompt = memory.load_system_prompt(cfg)
    header = (
        "MEMORY (saved in MinniCode's home, outside this project; your saved memories, one "
        "line each; call recall_memory(name) before answering anything a line covers; may "
        "have been written by you in an earlier session)"
    )
    assert header in prompt
    assert "- s1: a fact" in prompt


def test_memory_section_between_user_and_project_memory(tmp_path):
    (tmp_path / "MINNI.md").write_text("# P\n")
    user_mem = tmp_path / "user.md"
    user_mem.write_text("prefs\n")
    cfg = _cfg(tmp_path, user_memory_path=str(user_mem))
    memorydir.write_memory(str(tmp_path), "s1", "a fact", "note", "content")

    prompt = memory.load_system_prompt(cfg)
    i_user = prompt.index("USER MEMORY")
    i_mem = prompt.index("MEMORY (saved in MinniCode's home")
    i_proj = prompt.index("PROJECT MEMORY (MINNI.md")
    assert i_user < i_mem < i_proj


def test_environment_block_reports_memory_count(tmp_path):
    cfg = _cfg(tmp_path)
    block = memory.environment_block(cfg)
    assert "memories: 0" in block

    memorydir.write_memory(str(tmp_path), "s1", "a fact", "note", "content")
    block = memory.environment_block(cfg)
    assert "memories: 1" in block


# --- approval: save_memory goes through the same gate as write_file ---


def test_save_memory_declined_is_not_written(tmp_path):
    # A user-scope save after a web read asks (safety.silent_save); declined, nothing is written.
    console, buf = _console()
    console.input = lambda *a, **k: "n"
    auto = AutoApprove()
    auto.read_outside = True
    result = agent_mod._execute_tool(
        console,
        _cfg(tmp_path),
        auto,
        "save_memory",
        {"name": "s1", "description": "d", "type": "note", "content": "content", "scope": "user"},
    )
    assert "declined" in result
    assert not memorydir.on_demand_dir(str(tmp_path), "user").exists()


def test_save_memory_runs_without_a_question_and_says_so(tmp_path):
    # Saved automatically; each save prints one line.
    console, buf = _console()
    console.input = lambda *a, **k: pytest.fail("asked")
    result = agent_mod._execute_tool(
        console,
        _cfg(tmp_path),
        AutoApprove(),
        "save_memory",
        {"name": "s1", "description": "the test command", "type": "note", "content": "content"},
    )
    assert "saved s1" in result
    assert memorydir.read_memory(str(tmp_path), "s1")
    assert "Remembered for this project: the test command" in buf.getvalue()


def test_save_memory_approved_with_y(tmp_path):
    console, buf = _console()
    console.input = lambda *a, **k: "y"
    result = agent_mod._execute_tool(
        console,
        _cfg(tmp_path),
        AutoApprove(),
        "save_memory",
        {"name": "s1", "description": "d", "type": "note", "content": "content"},
    )
    assert "saved s1" in result
    assert memorydir.read_memory(str(tmp_path), "s1")


def test_recall_memory_is_safe_no_approval_needed(tmp_path):
    memorydir.write_memory(str(tmp_path), "s1", "d", "note", "content")
    console, buf = _console()

    def _fail(*a, **k):
        raise AssertionError("recall_memory must not prompt")

    console.input = _fail
    result = agent_mod._execute_tool(
        console, _cfg(tmp_path), AutoApprove(), "recall_memory", {"name": "s1"}
    )
    assert "content" in result


# --- reparse-point memory dir ---


@pytest.mark.skipif(not WIN, reason="junctions are Windows")
def test_reparse_point_memory_dir_refused(tmp_path):
    from minni_code.core.config import memory_dir as config_memory_dir

    home = config_memory_dir(str(tmp_path))
    home.mkdir(parents=True, exist_ok=True)
    target = tmp_path.parent / "elsewhere_memory"
    target.mkdir()
    link = home / "memory"
    try:
        subprocess.run(
            ["cmd", "/c", "mklink", "/J", str(link), str(target)],
            check=True,
            capture_output=True,
        )
    except subprocess.CalledProcessError:
        pytest.skip("could not create a junction (needs elevation or Windows developer mode)")

    with pytest.raises(ToolError, match="junction or symlink"):
        memorydir.write_memory(str(tmp_path), "s1", "d", "note", "content")


def test_a_type_a_model_reaches_for_is_read_as_the_listed_one(tmp_path):
    # Live check: the first save said "preference" and cost a request to retry.
    memorydir.write_memory(str(tmp_path), "tabs", "d", "preference", "c", scope="user")
    assert "type: user" in memorydir.read_memory(str(tmp_path), "tabs")
    with pytest.raises(ToolError):
        memorydir.write_memory(str(tmp_path), "x", "d", "mood", "c")


def test_two_saves_at_once_both_reach_the_index(tmp_path, monkeypatch):
    """A listed the memories, B saved and wrote its index, then A wrote an
    index without B's memory. The lock covers each write and its index."""
    import threading

    root = str(tmp_path)
    listed, b_done = threading.Event(), threading.Event()
    real_list = memorydir.list_memories
    first = threading.get_ident()

    def slow_list(*args, **kwargs):
        out = real_list(*args, **kwargs)
        if threading.get_ident() == first and not listed.is_set():
            listed.set()
            b_done.wait(1)  # B saves now, unless the lock holds it until A is done
        return out

    monkeypatch.setattr(memorydir, "list_memories", slow_list)

    def save_b():
        listed.wait(5)
        memorydir.write_memory(root, "bee", "second", "note", "b")
        b_done.set()

    other = threading.Thread(target=save_b)
    other.start()
    memorydir.write_memory(root, "ay", "first", "note", "a")
    other.join(5)
    index = memorydir.index_path(root).read_text(encoding="utf-8")
    assert "- ay: first" in index and "- bee: second" in index
    assert not list(memorydir.memory_dir(root).rglob("*.lock"))  # never beside the memory
