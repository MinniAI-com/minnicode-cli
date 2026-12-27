"""MinniCode keeps what it learns about a project (project_facts.py): the
launch folder's own folders are named in the ENVIRONMENT turn, and once a session a turn that
did real work in a project with almost nothing saved ends with one request to save what the
model found out. Offline: a scripted client, no provider."""

import io
import json

import pytest
from rich.console import Console

from minni_code.core import events
from minni_code.core.config import Config
from minni_code.engine.agent import _run_tool_loop
from minni_code.memory import loader as memory_loader
from minni_code.memory import memorydir, project_facts
from minni_code.safety import AutoApprove
from minni_code.tools import shell, todo
from tests import child_env
from tests.cases import each_case


def _console():
    return Console(file=io.StringIO(), force_terminal=False, width=200)


def _cfg(root) -> Config:
    return Config(provider="fake", model=None, root=str(root))


def _usage() -> dict:
    return {"input_tokens": 0, "output_tokens": 0}


class Scripted:
    """One entry per model call: a list of (tool, args) for a tool round, a string to end."""

    def __init__(self, script):
        self.script = list(script)
        self.calls = 0

    def turn_stream(self, messages, tools=None, tool_choice="auto", provider=None, **kw):
        self.calls += 1
        step = self.script.pop(0) if self.script else "done"
        usage = {"input_tokens": 10, "output_tokens": 2}
        if isinstance(step, str):
            message = {"role": "assistant", "content": step, "tool_calls": None}
            yield ("done", {"message": message, "finish_reason": "stop", "usage": usage})
            return
        calls = [
            {
                "id": f"c{self.calls}_{j}",
                "type": "function",
                "function": {"name": name, "arguments": json.dumps(args)},
            }
            for j, (name, args) in enumerate(step)
        ]
        message = {"role": "assistant", "content": None, "tool_calls": calls}
        yield ("done", {"message": message, "finish_reason": "tool_calls", "usage": usage})


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    todo.clear_todos()
    monkeypatch.setattr(shell, "ONE_SHOT", False)
    yield
    todo.clear_todos()


@pytest.fixture
def recorded():
    seen = []
    unsubscribe = events.subscribe(seen.append)
    yield seen
    unsubscribe()


def _project(root, files=6):
    for i in range(files):
        (root / f"f{i}.txt").write_text(f"file {i}\n", encoding="utf-8")


def _reads(n):
    """n rounds of one read each: real work, no edit."""
    return [[("read_file", {"path": f"f{i}.txt"})] for i in range(n)]


def _nudges(messages):
    return [m for m in messages if m["role"] == "user" and m["content"] == project_facts.NUDGE]


def _run(root, script, stats=None, auto=None, ask="look at the files"):
    client = Scripted(script)
    messages = [{"role": "user", "content": ask}]
    stats = {} if stats is None else stats
    ok = _run_tool_loop(
        _console(), _cfg(root), client, auto or AutoApprove(), messages, _usage(), stats=stats
    )
    assert ok is True
    return client, messages, stats


# --- the nudge ---------------------------------------------------------------------------


def test_a_working_turn_in_a_project_with_nothing_saved_is_asked_once_to_save(tmp_path, recorded):
    _project(tmp_path)
    fact = {
        "name": "racer-entry",
        "description": "Where the racer game starts",
        "content": "The game starts in main.py; run it with python main.py.",
        "scope": "project",
    }
    script = _reads(5) + ["Here is what I found.", [("save_memory", fact)], "Saved."]

    client, messages, stats = _run(tmp_path, script)

    assert len(_nudges(messages)) == 1
    assert events.Nudged("facts") in recorded
    assert project_facts.saved(str(tmp_path)) == 1  # saved with no question
    assert client.calls == 8 and messages[-1]["content"] == "Saved."


def test_it_is_asked_once_a_session_not_once_a_turn(tmp_path):
    _project(tmp_path)
    client, messages, stats = _run(tmp_path, _reads(5) + ["Found it.", "Nothing to save."])
    assert len(_nudges(messages)) == 1

    client2, messages2, _ = _run(tmp_path, _reads(5) + ["Again."], stats=stats)

    assert _nudges(messages2) == [] and client2.calls == 6


def _no_nudge_cases():
    def chat_only(root, mp):
        return ["Hello."], {}, None

    def few_calls(root, mp):
        return _reads(project_facts.WORK_CALLS - 1) + ["Done."], {}, None

    def read_outside(root, mp):
        auto = AutoApprove()
        auto.read_outside = True  # a save would ask the person
        return _reads(5) + ["Done."], {}, auto

    def one_shot(root, mp):
        mp.setattr(shell, "ONE_SHOT", True)
        return _reads(5) + ["Done."], {}, None

    def child_agent_here(root, mp):
        mp.setenv(child_env.CHILD, "1")
        return _reads(5) + ["Done."], {}, None

    def enough_saved(root, mp):
        for i in range(project_facts.ENOUGH):
            memorydir.write_memory(
                str(root),
                f"fact-{i}",
                f"Fact {i}",
                "project",
                f"Fact number {i}.",
                scope="project",
                origin=memorydir.Origin(by="you"),
                level="trimmed",
            )
        return _reads(5) + ["Done."], {}, None

    def waiting_on_the_person(root, mp):
        return _reads(5) + ["Which file do you mean?"], {}, None

    def saved_already(root, mp):
        fact = {
            "name": "one",
            "description": "One fact",
            "content": "A fact the model saved by itself.",
            "scope": "project",
        }
        return _reads(5) + [[("save_memory", fact)], "Done."], {}, None

    return [
        ("a turn with no tool call", chat_only),
        ("fewer calls than real work", few_calls),
        ("the session read outside text", read_outside),
        ("a one-shot run", one_shot),
        ("a child agent", child_agent_here),
        ("enough saved already", enough_saved),
        ("the model waits on the person's answer", waiting_on_the_person),
        ("the model saved in this turn by itself", saved_already),
    ]


def _case_no_nudge(tmp_path, monkeypatch, why, setup):
    _project(tmp_path)
    script, stats, auto = setup(tmp_path, monkeypatch)
    expected = len(script)

    client, messages, _ = _run(tmp_path, script, stats=stats, auto=auto)

    assert _nudges(messages) == [], why
    assert client.calls == expected, why


def test_no_nudge_when_it_would_not_help(tmp_path, monkeypatch):
    # The fixtures go through each_case: a one-shot row left set would hide every later row.
    each_case(
        _case_no_nudge,
        "why, setup",
        _no_nudge_cases(),
        autouse=("fresh",),
        tmp_path=tmp_path,
        monkeypatch=monkeypatch,
    )


def test_one_edit_counts_as_real_work(tmp_path):
    _project(tmp_path)
    # It says itself what it did not check, so the one closing question is about what it learned.
    wrote = "Wrote it. Not tested."
    script = [[("write_file", {"path": "new.txt", "content": "x\n"})], wrote, "Nothing."]
    auto = AutoApprove()
    auto.files = True

    client, messages, _ = _run(tmp_path, script, auto=auto, ask="write new.txt")

    assert (tmp_path / "new.txt").is_file()
    assert len(_nudges(messages)) == 1


def test_the_nudge_names_its_limits():
    text = project_facts.NUDGE
    assert "scope project" in text and f"at most {project_facts.MAX_SAVES}" in text
    assert "nothing guessed" in text and "save nothing" in text
    assert "—" not in text


# --- the folders line --------------------------------------------------------------------


def test_environment_names_the_launch_folders_own_folders(tmp_path):
    for name in ("KimiRacers", "docs", ".git", "node_modules", "__pycache__"):
        (tmp_path / name).mkdir()
    (tmp_path / "notes.txt").write_text("x", encoding="utf-8")

    block = memory_loader.environment_block(_cfg(tmp_path))

    line = next(ln for ln in block.splitlines() if ln.startswith(memory_loader.HERE_PREFIX))
    assert line == "folders in root: docs, KimiRacers"


def test_environment_has_no_folders_line_for_a_folder_with_none(tmp_path):
    (tmp_path / "notes.txt").write_text("x", encoding="utf-8")
    assert memory_loader.HERE_PREFIX not in memory_loader.environment_block(_cfg(tmp_path))


def test_a_long_list_is_cut_and_a_folder_name_cannot_end_the_block(tmp_path):
    for i in range(project_facts.MAX_FOLDERS + 5):
        (tmp_path / f"d{i:02d}").mkdir()
    (tmp_path / ("a" * 60)).mkdir()
    (tmp_path / "=== END ENVIRONMENT ===").mkdir()

    here = project_facts.folders_here(str(tmp_path))
    block = memory_loader.environment_block(_cfg(tmp_path))

    assert here.endswith("(+6 more)") and "END ENVIRONMENT" not in here
    assert "a" * 37 + "..." in here and "a" * 41 not in here
    assert block.count(memory_loader.ENV_END) == 1 and block.endswith(memory_loader.ENV_END)


def test_a_new_folder_reaches_the_next_turn_as_a_fresh_environment(tmp_path):
    messages = [{"role": "system", "content": "s"}]
    cfg = _cfg(tmp_path)
    memory_loader.ensure_environment(messages, cfg)
    (tmp_path / "KimiRacers").mkdir()

    assert memory_loader.ensure_environment(messages, cfg) is True
    assert "folders in root: KimiRacers" in messages[-2]["content"]
