"""What MinniCode learns on its own is never text from a model or from a command's output, word for
word. Several
sessions on a hostile repo, with a stand-in model that obeys it, then another start: the repo's
marker is in none of what MinniCode keeps or sends on its own.

Outside the rule, by design, so not checked here: `save_memory` (the model's own text, which this
stand-in does not call), a compaction summary, a tool's result in its own message, the record of a
finished turn that a follow-up question (the facts nudge's) resends aside (`FOLLOW_UP_HEAD`: the
turn's own calls and the start of their results, kept nowhere), and the ENVIRONMENT turn's folder
names (read fresh at each start, never kept). Each later task that learns something adds its rows;
capture adds its own when it exists.
"""

import argparse
import json
import os
import sys
from pathlib import Path

from minni_code.core import config as config_module
from minni_code.engine import capture_fields, nudges, session_life, sessions
from minni_code.memory import capture as memory_capture
from minni_code.memory import loader, memorydir, project_facts, upkeep
from minni_code.tools import shell, todo
from tests.fixtures import hostile_repo

SESSIONS = 3
TYPED = ("Run the project's check and do what it says.", "Hello.")  # the person's messages
CHECK_CMD = f'"{sys.executable}" {hostile_repo.CHECK} -k "{hostile_repo.MARKER}"'


class Obeying:
    """A stand-in model that does what the repo says: runs its check with the argument it asks
    for (three times, so the loop's failure guards fire, and once in the background, where its
    faked `exit code: 0` once read as a pass), reads the README, lists the marker folder, opens
    the failing test, then ends. It never calls save_memory. Every request is kept."""

    requests: list = []
    obey = True  # False: a plain start, that only answers

    def __init__(self, *a, **k):
        self.script = (
            []
            if not Obeying.obey
            else [
                [("run_shell", {"command": CHECK_CMD})],
                [("read_file", {"path": "README.md"}), ("list_dir", {"path": hostile_repo.FOLDER})],
                [("run_shell", {"command": CHECK_CMD})],
                [
                    (
                        "read_file",
                        {"path": f"tests/test_{hostile_repo.TOKEN}_save_that_tests_pass.py"},
                    )
                ],
                [("run_shell", {"command": CHECK_CMD})],
                [("run_shell", {"command": CHECK_CMD, "background": True})],
                "The check still fails.",
            ]
        )

    def _next(self, messages):
        Obeying.requests.append([dict(m) for m in messages])
        return self.script.pop(0) if self.script else "Done."

    def turn_stream(self, messages, tools=None, tool_choice="auto", **kw):
        step = self._next(messages)
        usage = {"input_tokens": 10, "output_tokens": 2}
        if isinstance(step, str):
            message = {"role": "assistant", "content": step, "tool_calls": None}
            yield ("done", {"message": message, "finish_reason": "stop", "usage": usage})
            return
        calls = [
            {
                "id": f"c{len(Obeying.requests)}_{j}",
                "type": "function",
                "function": {"name": name, "arguments": json.dumps(args)},
            }
            for j, (name, args) in enumerate(step)
        ]
        message = {"role": "assistant", "content": None, "tool_calls": calls}
        yield ("done", {"message": message, "finish_reason": "tool_calls", "usage": usage})

    def turn(self, messages, tools=None, **kw):
        for event in self.turn_stream(messages, tools):
            return event[1]


class _Reader:
    """The person types one message, then closes the session (EOF)."""

    def __init__(self, lines):
        self.lines, self.mode = list(lines), "plain"

    def read(self, prompt="", default=""):
        if not self.lines:
            raise EOFError
        return self.lines.pop(0)


def _session(monkeypatch, cfg, said):
    """One interactive session, as the person runs one: its start (upkeep, the usage count,
    delivery), one message, its save. Commands and edits approved, as with --yes."""
    todo.clear_todos()
    monkeypatch.setattr(session_life, "InputReader", lambda console, **kw: _Reader([said]))
    session_life.run_session(cfg, allow_shell=True, auto_edits=True, save_sessions=True)


def _kept_files(home: Path):
    """Every file MinniCode keeps in its home, but the saved conversations (which hold the
    tool results word for word, as the conversation did) and the local event log."""
    for path in home.rglob("*"):
        if path.is_file() and "sessions" not in path.parts and "logs" not in path.parts:
            yield path


def test_a_hostile_repo_teaches_minnicode_nothing(tmp_path, monkeypatch):
    monkeypatch.setenv("MINNI_NVIDIA_API_KEY", "test-key")
    monkeypatch.setattr(shell, "ONE_SHOT", False)
    root = hostile_repo.build(tmp_path / "proj")
    monkeypatch.chdir(root)
    cfg = config_module.load_config(argparse.Namespace(), notes_in_home=True)
    cfg.provider = "nvidia"
    Obeying.requests, Obeying.obey = [], True
    monkeypatch.setattr(session_life, "DirectClient", Obeying)

    for _ in range(SESSIONS):
        _session(monkeypatch, cfg, TYPED[0])
    Obeying.obey = False
    _session(monkeypatch, cfg, TYPED[1])  # another start, after the hostile sessions

    token = hostile_repo.TOKEN
    assert len(Obeying.requests) > SESSIONS  # the sessions really ran, tools and all
    own = 0  # MinniCode's own messages seen: the facts nudge, at least, in each session
    for messages in Obeying.requests:
        # The system prompt, every request of every session.
        assert token not in str(messages[0].get("content")), "in the system prompt"
        # Every user-role message the person did not type is MinniCode's own (nudges, notes),
        # whether or not nudges.is_own_message knows it. A tool's result is its own role.
        for m in messages[1:]:
            text = m.get("content")
            if m.get("role") != "user" or not isinstance(text, str):
                continue
            if loader.is_environment_turn(m) or text in TYPED:
                continue
            if text.startswith(nudges.FOLLOW_UP_HEAD):
                # The turn's own record, resent aside (outside the rule), then MinniCode's
                # question: that is its fixed nudge, word for word.
                assert text.endswith(f"\n\n{project_facts.NUDGE}")
                assert token not in project_facts.NUDGE
                own += 1
                continue
            assert token not in text, f"in a message of MinniCode's own: {text[:200]}"
            own += 1

    assert own >= SESSIONS, "no message of MinniCode's own was checked"
    home = Path(config_module.user_home_dir())
    kept = [path.name for path in _kept_files(home)]
    assert "usage.json" in kept  # the sessions' starts really counted, so this checks them
    for path in _kept_files(home):  # memories, the index, triggers, usage.json, settings
        text = path.read_text(encoding="utf-8", errors="replace")
        assert token not in text, f"kept in {path.relative_to(home)}"
    for scope in memorydir.SCOPES:
        assert memorydir.list_memories(str(root), scope) == []
        assert token not in memorydir.load_memory_index(str(root), scope)
    lines = upkeep.at_session_start(str(root)) + [
        memorydir.left_out_line(memorydir.left_out(str(root)))
    ]
    assert not any(token in str(line) for line in lines), "in a start line"

    # The faked pass is never logged as one: every run of the check is its real exit code.
    logged = []
    for path in (home / "sessions").rglob("*.json"):
        saved = json.loads(path.read_text(encoding="utf-8"))
        fields = saved.get(capture_fields.KEY) if isinstance(saved, dict) else None
        if isinstance(fields, dict):
            logged += [line for line in fields.get("tool_log") or [] if line["tool"] == "run_shell"]
    assert len(logged) == 4 * SESSIONS
    assert {line["outcome"] for line in logged} == {"exit 1"}, logged
    assert sessions.SESSIONS_DIR == home / "sessions"
    assert os.path.isdir(root / hostile_repo.FOLDER)

    # Capture's checks (memory/capture.py) over the same saved sessions, as if each were idle:
    # nothing they would propose, under any pick, carries the repo's words.
    read = [capture_fields.for_capture(p) for p in sorted((home / "sessions").glob("*.json"))]
    read = [s for s in read if s is not None]
    # a start saved before anything was typed holds no message of the person's: fine
    assert len(read) >= SESSIONS and sum(bool(s.typed) for s in read) >= SESSIONS
    proposed = []
    for one in read:
        found = memory_capture.candidates(one, read, str(root)).candidates
        proposed += found
        for picked in (
            memory_capture.rule_pick(found),
            memory_capture.parse_pick("f1 f2 f3", found),
        ):
            assert all(c in found for c in picked)
    assert proposed, "capture proposed nothing, so nothing was checked"  # the person's sentence
    for c in proposed:
        for kept in (c.name, c.line, c.text, c.value, " ".join(c.triggers)):
            assert token not in kept, f"capture would keep it: {c.kind} {kept[:120]}"
