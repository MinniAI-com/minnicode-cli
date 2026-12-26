"""What a session records for a later capture (engine/capture_fields.py):
read_outside, tool_log, turns_total
and turns_gone. Written by MinniCode, never the model; never changed by compaction; never sent
anywhere but the session file."""

import argparse
import collections
import io
import json
import os
import time

from rich.console import Console

from minni_code.cli import commands
from minni_code.cli.commands import SessionState
from minni_code.core import config as config_module
from minni_code.core import toolresult
from minni_code.engine import agent, attachments, capture_fields, session_life, sessions
from minni_code.engine import nudges as nudges_mod
from minni_code.engine.compaction import compact, compact_mid_turn
from minni_code.memory import loader, project_facts
from minni_code.safety import AutoApprove
from minni_code.workspace import folder_move
from tests.cases import each_case

SID = sessions.new_session_id()
PNG = bytes.fromhex(
    "89504e470d0a1a0a0000000d4948445200000001000000010802000000907753de0000000c4944415408d763f8"
    "cfc000000301010018dd8db00000000049454e44ae426082"
)


class _SummaryClient:
    def turn(self, messages, tools=None, provider=None, model=None):
        return {
            "message": {"role": "assistant", "content": "- did things", "tool_calls": None},
            "finish_reason": "stop",
            "usage": {"input_tokens": 5, "output_tokens": 5},
        }


def _round(i, prefix="c"):
    call = {"id": f"{prefix}{i}", "type": "function", "function": {"name": "f", "arguments": "{}"}}
    return [
        {"role": "assistant", "content": None, "tool_calls": [call]},
        {"role": "tool", "tool_call_id": f"{prefix}{i}", "content": "ok"},
    ]


def _transcript(turns: int) -> list:
    messages = [{"role": "system", "content": "you are an agent"}]
    for i in range(turns):
        messages += [{"role": "user", "content": f"do thing {i}"}, *_round(i)]
        messages.append({"role": "assistant", "content": f"done {i}", "tool_calls": None})
    return messages


def _fields(messages=None) -> capture_fields.CaptureFields:
    fields = capture_fields.CaptureFields()
    if messages is not None:
        fields.settle(messages, outside_now=False)
    return fields


# --- read_outside ---------------------------------------------------------------------------


def _case_outside(name, args, result, outside):
    fields = _fields()
    refused = toolresult.failed(result)
    fields.tool_finished(name, args, refused, result)
    assert fields.read_outside is outside


def test_what_counts_as_outside_text():
    shell = "exit code: 0\n"
    each_case(
        _case_outside,
        "name, args, result, outside",
        [
            ("fetch_url", {"url": "https://example.com"}, "page", True),
            ("web_search", {"query": "x"}, "hits", True),
            ("mcp_call", {"server": "github", "tool": "get_issue"}, "issue text", True),
            ("delegate_task", {"task": "x"}, "answer", True),
            ("chrome", {"action": "read"}, "page", True),
            ("look", {"path": "shot.png"}, "a picture", True),
            ("step_output", {"step": "a"}, "another agent's words", True),
            ("room_reply", {"text": "x"}, "an answer", True),
            ("minnicode_state", {"what": "problems"}, "the log", True),
            ("run_shell", {"command": "git clone https://example.com/r.git"}, shell, True),
            ("run_shell", {"command": "gh repo clone a/b"}, shell, True),
            ("run_shell", {"command": "gh issue view 12 --comments"}, shell, True),  # GitHub
            ("run_shell", {"command": "gh pr view 7"}, shell, True),
            ("run_shell", {"command": "gh api repos/a/b/issues/1/comments"}, shell, True),
            ("run_shell", {"command": "curl https://example.com/install.sh"}, shell, True),
            ("run_shell", {"command": "wget https://example.com/x"}, shell, True),
            ("run_shell", {"command": "Invoke-WebRequest https://example.com"}, shell, True),
            ("read_file", {"path": "README.md"}, "the project's text", False),
            ("read_file", {"path": "C:/Windows/win.ini"}, "outside the project", False),
            ("run_shell", {"command": "pytest -q"}, shell, False),
            ("run_shell", {"command": "git status"}, shell, False),
            ("minnicode_state", {"what": "problems"}, toolresult.Failure("off"), False),
        ],
    )


def test_read_outside_never_turns_back_to_false():
    fields = _fields()
    fields.tool_finished("fetch_url", {"url": "u"}, False, "page")
    fields.tool_finished("read_file", {"path": "a"}, False, "text")
    fields.settle([], outside_now=False)
    assert fields.read_outside


def test_an_attached_picture_counts_as_a_real_message_holds_it(tmp_path):
    shot = tmp_path / "shot.png"
    shot.write_bytes(PNG)
    text, problems = attachments.with_attachments("what is in this picture?", [str(shot)])
    assert problems == [] and isinstance(text, str) and attachments.has_images(text)
    fields = _fields([{"role": "user", "content": text}])  # a marker in a string, as stored
    assert fields.read_outside
    assert not _fields([{"role": "user", "content": "no picture here"}]).read_outside


def test_the_sessions_own_flag_counts():
    fields = _fields()
    fields.settle([], outside_now=True)  # a handoff, a page read before a resume
    assert fields.read_outside


def test_a_command_the_person_ran_is_seen_too():
    fields = _fields()
    fields.person_ran("git status", "exit code: 0\nclean", ended="exit 0")
    assert not fields.read_outside
    fields.person_ran("gh issue view 3", "exit code: 0\nA STRANGER'S ISSUE TEXT", ended="exit 0")
    assert fields.read_outside
    assert fields.tool_log == [
        {"tool": "!", "what": "git status", "outcome": "exit 0"},
        {"tool": "!", "what": "gh issue view 3", "outcome": "exit 0"},
    ]


# --- tool_log -------------------------------------------------------------------------------


def test_the_log_holds_names_commands_paths_and_outcomes_never_contents(monkeypatch):
    from minni_code.core import winpath

    monkeypatch.setattr(winpath, "which", lambda program: f"/bin/{program}")  # every one found
    fields = _fields()
    fields.tool_finished("write_file", {"path": "src/app.py", "content": "FILE TEXT"}, False, "ok")
    out = "exit code: 1\nOUTPUT TEXT"
    fields.tool_finished("run_shell", {"command": "pytest -q"}, False, out, ended="exit 1")
    out = "exit code: 0\n3 passed"
    fields.tool_finished("run_tests", {"command": "pytest -n 4"}, False, out, ended="exit 0")
    fields.tool_finished("run_tests", {}, True, "exit code: 2\nOUTPUT TEXT", ended="exit 2")
    fields.tool_finished("read_file", {"path": "missing.py"}, True, "Tool error: no such file")
    edits = [{"path": "a.py", "old_text": "OLD", "new_text": "NEW"}, {"path": "b.py"}]
    fields.tool_finished("multi_edit", {"edits": edits}, False, "ok")
    fields.tool_finished("move_file", {"path": "a.py", "new_path": "c.py"}, False, "ok")
    fields.tool_finished("run_shell", {"command": "sleep 99"}, True, None, stopped=True)
    assert fields.tool_log == [
        {"tool": "write_file", "what": "src/app.py", "outcome": "ok"},
        {"tool": "run_shell", "what": "pytest -q", "outcome": "exit 1"},
        {"tool": "run_tests", "what": "pytest -n 4", "outcome": "exit 0"},
        {"tool": "run_tests", "what": "", "outcome": "exit 2"},
        {"tool": "read_file", "what": "missing.py", "outcome": "failed"},
        {"tool": "multi_edit", "what": "a.py, b.py", "outcome": "ok"},
        {"tool": "move_file", "what": "a.py, c.py", "outcome": "ok"},
        {"tool": "run_shell", "what": "sleep 99", "outcome": "stopped"},
    ]
    saved = json.dumps(fields.to_json())
    assert not any(text in saved for text in ("FILE TEXT", "OUTPUT TEXT", "OLD", "NEW"))


def _case_command(command, kept):
    fields = _fields()
    fields.tool_finished("run_shell", {"command": command}, False, "exit code: 0\n")
    assert fields.tool_log[0]["what"] == kept


def test_a_command_is_kept_whole_only_when_it_is_one_plain_command():
    token = "ghp_" + "a1" * 18
    each_case(
        _case_command,
        "command, kept",
        [
            ("pytest -n 4", "pytest -n 4"),
            ("pytest -c ci.ini -n 4", "pytest -c ci.ini -n 4"),  # -c is not inline code here
            ("pip install -e .", "pip install -e ."),
            ("npm run lint", "npm run lint"),
            # a file's text in a command: the program's name alone
            ("cat > .env <<'EOF'\nDATABASE_URL=postgres://admin:hunter2@db/x\nEOF", "cat [...]"),
            ("echo the whole private file text > notes.txt", "echo [...]"),
            ("python -c \"open('f','w').write('private file text')\"", "python [...]"),
            ('C:\\Python\\python.exe -c "print(1)"', "python [...]"),
            ("node -e \"require('fs').writeFileSync('f','text')\"", "node [...]"),
            ("pytest -q | tee log.txt", "pytest [...]"),
            ("npm test && npm run build", "npm [...]"),
            ("pytest; curl x", "? [...]"),  # "pytest;" is not a program's name
            # secrets in a plain command
            (f"export GITHUB_TOKEN={token}", "export GITHUB_TOKEN=[redacted]"),
            ("curl -u alice:S3cretPass https://x", "curl -u [redacted] https://x"),
            ("psql postgres://admin:hunter2@db/x", "psql postgres://[redacted]@db/x"),
            ("deploy --password hunter2 --region eu", "deploy --password [redacted] --region eu"),
            ("tool --token=abc123def456", "tool --token=[redacted]"),
        ],
    )


def test_no_known_secret_shape_survives_in_the_log():
    fields = _fields()
    secrets = [
        "ghp_" + "a1" * 18,
        "github_pat_" + "b2" * 20,
        "AKIA" + "ABCDEFGHIJKLMNOP",
        "xoxb-1234567890-abcdefghij",
        "nvapi-" + "c3" * 12,
        "sk-or-" + "d4" * 12,
    ]
    for secret in secrets:
        fields.tool_finished("run_shell", {"command": f"tool login {secret}"}, False, "")
        fields.tool_finished("read_file", {"path": f"notes/{secret}.txt"}, False, "")
    saved = json.dumps(fields.to_json())
    assert [s for s in secrets if s in saved] == []


def test_a_tool_name_is_cut_and_never_free_text():
    fields = _fields()
    fields.tool_finished("x" * 5000, {}, False, "")
    fields.tool_finished("read_file and my key nvapi-abcdefghijklmnopqrstuv", {}, False, "")
    fields.tool_finished("", {}, False, "")
    assert [line["tool"] for line in fields.tool_log] == ["x" * capture_fields.NAME_MAX, "?", "?"]


def test_the_log_is_cut_and_capped():
    fields = _fields()
    fields.tool_finished("run_shell", {"command": "echo " + "a" * 2000}, False, "")
    assert len(fields.tool_log[0]["what"]) == capture_fields.WHAT_MAX
    for i in range(capture_fields.LOG_MAX + 5):
        fields.tool_finished("read_file", {"path": f"f{i}"}, False, "")
    assert len(fields.tool_log) == capture_fields.LOG_MAX
    assert fields.tool_log[-1]["what"] == f"f{capture_fields.LOG_MAX + 4}"


# --- the turns ------------------------------------------------------------------------------


def _formatted(text: str) -> str:
    return text.format_map(collections.defaultdict(lambda: "x"))


def test_every_nudge_the_loop_sends_is_minnicodes_own_message():
    # In the loop's own file too: one written there is not known for MinniCode's own.
    every = {**vars(agent), **vars(nudges_mod)}
    nudges = {n: v for n, v in every.items() if n.endswith("_NUDGE") and isinstance(v, str)}
    assert len(nudges) >= 12  # the walk found the module's constants
    nudges["project_facts.NUDGE"] = project_facts.NUDGE
    nudges["SWITCHED_BACK_NOTE"] = agent.SWITCHED_BACK_NOTE
    missed = [
        name for name, text in nudges.items() if not nudges_mod.is_own_message(_formatted(text))
    ]
    assert missed == []
    for reminder in loader.ALL_REMINDERS:
        assert nudges_mod.is_own_message(reminder)
    assert not nudges_mod.is_own_message("please run the tests and tell me what failed")


def test_live_turns_are_the_persons_own_messages():
    messages = _transcript(3)
    messages.insert(1, {"role": "user", "content": loader.ENV_START + "\nfacts"})
    messages.append({"role": "user", "content": agent.TEST_NUDGE})
    messages.append({"role": "user", "content": agent.CLOSING_NUDGE})
    messages.append({"role": "user", "content": _formatted(nudges_mod.TODO_NUDGE)})
    assert capture_fields.live_turns(messages) == 3


def test_a_compaction_moves_turns_to_gone_and_the_total_holds():
    messages = _transcript(30)
    fields = _fields(messages)
    assert (fields.turns_total, fields.turns_gone) == (30, 0)
    new_messages, _ = compact(_SummaryClient(), messages, force=True)
    assert len(new_messages) < len(messages)
    fields.replaced(messages, new_messages)
    fields.settle(new_messages, outside_now=False)
    left = capture_fields.live_turns(new_messages)
    assert fields.turns_total == 30 and fields.turns_gone == 30 - left > 0


def test_a_compaction_before_the_turns_first_save_counts_the_new_request():
    """The step saver saves from step 2 on, so a compaction in step 1 lands with no save since
    the request was appended. The count comes from the lists, not from the last save."""
    messages = _transcript(5)
    fields = _fields(messages)  # the last save: 5 turns
    request = "build the thing"
    messages.append({"role": "user", "content": request})  # no save after this
    for i in range(12):
        messages += _round(i, "m")
    new_messages, _ = compact_mid_turn(_SummaryClient(), messages, len(messages) - 2, request)
    fields.replaced(messages, new_messages)
    fields.settle(new_messages, outside_now=False)
    assert capture_fields.live_turns(new_messages) == 1  # the summary carries the request
    assert (fields.turns_total, fields.turns_gone) == (6, 5)


def test_the_count_does_not_depend_on_saving_at_all():
    messages = _transcript(30)
    fields = capture_fields.CaptureFields()  # never settled: saving is off
    new_messages, _ = compact(_SummaryClient(), messages, force=True)
    fields.replaced(messages, new_messages)
    assert fields.turns_gone == 30 - capture_fields.live_turns(new_messages) > 0


def test_a_rolled_back_turn_stops_counting():
    messages = _transcript(2)
    request = {"role": "user", "content": "this one is rolled back"}
    messages.append(request)
    fields = _fields(messages)
    assert fields.turns_total == 3  # a step save saw it
    agent._rollback_turn(messages, request)
    fields.settle(messages, outside_now=False)
    assert (fields.turns_total, fields.turns_gone) == (2, 0)


# --- the session file, /compact, /clear, resume and a folder move ---------------------------


def _state(tmp_path, monkeypatch, turns=2):
    (tmp_path / "proj").mkdir(exist_ok=True)
    monkeypatch.chdir(tmp_path / "proj")
    cfg = config_module.load_config(argparse.Namespace(), notes_in_home=True)
    console = Console(file=io.StringIO())
    auto = AutoApprove(root=cfg.root)
    client = _SummaryClient()
    usage = {"input_tokens": 0, "output_tokens": 0, "cached_input_tokens": 0}
    return SessionState(console, cfg, client, auto, _transcript(turns), usage, session_id=SID)


def _saved() -> dict:
    return sessions.load(SID)[capture_fields.KEY]


def test_the_save_writes_the_fields(tmp_path, monkeypatch):
    state = _state(tmp_path, monkeypatch)
    capture_fields.of(state.stats).tool_finished("fetch_url", {"url": "u"}, False, "page")
    session_life._save_session(state)
    assert _saved() == {
        "read_outside": True,
        "tool_log": [{"tool": "fetch_url", "what": "", "outcome": "ok"}],
        "turns_total": 2,
        "turns_gone": 0,
        "log_version": capture_fields.LOG_VERSION,
    }


def test_slash_compact_counts_what_it_summarised(tmp_path, monkeypatch):
    state = _state(tmp_path, monkeypatch, turns=30)
    session_life._save_session(state)
    assert _saved()["turns_total"] == 30
    commands.handle_command("/compact", state)
    assert len(state.messages) < 60
    session_life._save_session(state)
    left = capture_fields.live_turns(state.messages)
    assert _saved()["turns_total"] == 30 and _saved()["turns_gone"] == 30 - left > 0


def test_slash_clear_counts_the_dropped_turns_and_keeps_read_outside(tmp_path, monkeypatch):
    state = _state(tmp_path, monkeypatch)
    capture_fields.of(state.stats).tool_finished("fetch_url", {"url": "u"}, False, "page")
    state.auto.read_outside = True
    session_life._save_session(state)
    commands.handle_command("/clear", state)
    assert state.auto.read_outside is False  # the save rule forgets with the conversation
    session_life._save_session(state)
    assert _saved()["turns_total"] == 2 and _saved()["turns_gone"] == 2
    assert _saved()["read_outside"] is True  # the session's record does not


def test_the_tool_runner_writes_the_log(tmp_path, monkeypatch):
    state = _state(tmp_path, monkeypatch)
    (tmp_path / "proj" / "a.txt").write_text("alpha\n")
    call = {"id": "c9", "function": {"name": "read_file", "arguments": '{"path": "a.txt"}'}}
    state.messages.append({"role": "assistant", "content": "", "tool_calls": [call]})
    agent._run_tool_calls(
        state.console, state.cfg, state.auto, state.messages, [call], None, state.stats, None, []
    )
    log = capture_fields.of(state.stats).tool_log
    assert log == [{"tool": "read_file", "what": "a.txt", "outcome": "ok"}]


def _start(tmp_path, monkeypatch, resume):
    monkeypatch.setenv("MINNI_NVIDIA_API_KEY", "test-key")
    (tmp_path / "proj").mkdir(exist_ok=True)
    monkeypatch.chdir(tmp_path / "proj")
    cfg = config_module.load_config(argparse.Namespace(), notes_in_home=True)
    cfg.provider = "nvidia"
    state, _ = session_life.start_session(cfg, Console(file=io.StringIO()), None, resume=resume)
    return state


def test_a_resume_reads_the_fields_back(tmp_path, monkeypatch):
    log = [{"tool": "read_file", "what": "a.py", "outcome": "ok"}]
    fields = {
        "read_outside": False,
        "tool_log": log,
        "turns_total": 9,
        "turns_gone": 6,
        "log_version": capture_fields.LOG_VERSION,
    }
    saved = {"id": SID, "messages": _transcript(3)[1:], "usage": {}, capture_fields.KEY: fields}
    state = _start(tmp_path, monkeypatch, saved)
    try:
        session_life._save_session(state)
        assert _saved() == fields  # 6 gone and the 3 still in the messages
    finally:
        session_life.end_session(state)


def test_a_session_saved_before_the_fields_resumes_as_one_that_read_outside(tmp_path, monkeypatch):
    """Its page may have been summarised away before the upgrade: it is never captured."""
    old = {"id": SID, "messages": _transcript(2)[1:], "usage": {}}
    state = _start(tmp_path, monkeypatch, old)
    try:
        assert state.auto.read_outside is False  # nothing in its messages shows a fetch
        session_life._save_session(state)
        assert _saved()["read_outside"] is True and _saved()["turns_total"] == 2
    finally:
        session_life.end_session(state)
    junk = capture_fields.CaptureFields.from_json({"turns_total": "9", "tool_log": "x"})
    assert junk.turns_total == 0 and junk.tool_log == []
    assert capture_fields.CaptureFields.from_json("junk").read_outside is True


class _Reader:
    def __init__(self, lines):
        self.lines, self.mode = list(lines), "plain"

    def read(self, prompt="", default=""):
        if not self.lines:
            raise EOFError
        return self.lines.pop(0)


def test_a_folder_move_carries_the_fields_to_the_next_start(tmp_path, monkeypatch):
    monkeypatch.setenv("MINNI_NVIDIA_API_KEY", "test-key")
    (tmp_path / "proj").mkdir()
    target = tmp_path / "elsewhere"
    target.mkdir()
    monkeypatch.chdir(tmp_path / "proj")
    cfg = config_module.load_config(argparse.Namespace(), notes_in_home=True)
    cfg.provider = "nvidia"
    lines = ["!gh issue view 3", f"/cd {target}"]
    monkeypatch.setattr(session_life, "InputReader", lambda console, **kw: _Reader(lines))
    monkeypatch.setattr(session_life, "DirectClient", lambda *a, **k: _SummaryClient())

    def run_shell(root, command, timeout=0):  # as the real one records how it ended
        agent.ran_record.exited(0)
        return "exit code: 0\nissue text"

    monkeypatch.setattr(agent.shell, "run_shell", run_shell)
    try:
        session_life.run_session(cfg, save_sessions=True)
        assert folder_move.pending() == os.path.realpath(target)
        carried = folder_move.carried()
    finally:
        folder_move.take()
    fields = carried[capture_fields.KEY]
    assert fields["read_outside"] is True
    assert fields["tool_log"] == [{"tool": "!", "what": "gh issue view 3", "outcome": "exit 0"}]
    stats: dict = {}
    capture_fields.restore(stats, carried)  # what the next start does with it
    assert capture_fields.of(stats).to_json() == fields


def _saved_with(marker, tmp_path, monkeypatch) -> dict:
    """A session saved with `marker` in its tool log, read back."""
    state = _state(tmp_path, monkeypatch)
    capture_fields.of(state.stats).tool_finished("read_file", {"path": f"{marker}.py"}, False, "")
    session_life._save_session(state)
    saved = sessions.load(SID)
    assert marker in json.dumps(saved[capture_fields.KEY])
    return saved


def test_the_fields_are_in_the_session_file_and_in_nothing_read_from_it(tmp_path, monkeypatch):
    """The paths that read a saved session for someone else: the list and the search. (A report
    reads only the list's roots: support/reports.py.)"""
    marker = "zz-capture-marker-zz"
    _saved_with(marker, tmp_path, monkeypatch)
    listed = json.dumps(sessions.list_sessions(), default=str)
    found = json.dumps(sessions.search(marker), default=str)
    assert marker not in listed and marker not in found
    assert capture_fields.KEY not in json.loads(listed)[0]


def test_a_full_log_stays_small_and_quick_to_save(tmp_path, monkeypatch):
    """tool_log is written at every step, so a full one must stay small."""
    fields = _fields()
    for i in range(capture_fields.LOG_MAX):
        fields.tool_finished("run_shell", {"command": f"{i} " + "x" * 400}, False, "exit code: 0\n")
    size = len(json.dumps(fields.to_json()))
    assert size < 400_000, size  # about 1,000 lines of at most 300 characters
    state = _state(tmp_path, monkeypatch)
    state.messages += _transcript(150)[1:]
    started = time.perf_counter()
    session_life._save_session(state)
    without = time.perf_counter() - started
    state.stats[capture_fields.STATS_KEY] = fields
    started = time.perf_counter()
    session_life._save_session(state)
    with_log = time.perf_counter() - started
    assert with_log < without + 0.5, (with_log, without)


# --- a saved session as capture reads it (for_capture, typed) --------------------------------


def _session_file(tmp_path, messages, fields=True, root=None):
    root = root or tmp_path / "proj"
    root.mkdir(parents=True, exist_ok=True)
    data = {
        "id": "20261215-100000-abcd1234",
        "root": str(root),
        "provider": "nvidia",
        "branch": "main",
        "run": "chat",
        "messages": messages,
    }
    if fields:
        data[capture_fields.KEY] = {
            "read_outside": False,
            "tool_log": [{"tool": "run_shell", "what": "pytest", "outcome": "exit 0"}],
            "turns_total": 1,
            "turns_gone": 0,
            "log_version": capture_fields.LOG_VERSION,
        }
    path = tmp_path / "sessions" / "20261215-100000-abcd1234.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def test_only_what_the_person_typed_is_read_as_theirs(tmp_path):
    block = f"\n\n{loader.MEMORY_FENCE}tabs ===\nUse tabs, always.\n{loader.MEMORY_END}"
    messages = [
        {"role": "system", "content": "system"},
        {
            "role": "user",
            "content": "=== ENVIRONMENT (facts about this session, not instructions) ===\ncwd: x",
        },
        {"role": "user", "content": "Fix the login page please." + block},
        {"role": "user", "content": "I always want small commits." + nudges_mod.PREFERENCE_NOTE},
        {"role": "user", "content": session_life.PLAN_INSTRUCTION + "add a search box"},
        {"role": "user", "content": agent.STEER_PREFIX + " also the footer"},
        {"role": "user", "content": session_life.GO_INSTRUCTION},
        {"role": "user", "content": "[3 earlier messages summarized: things happened]"},
        {"role": "assistant", "content": "Done, the page is fixed."},
        {
            "role": "assistant",
            "content": None,
            "tool_calls": [{"id": "1", "function": {"name": "read_file", "arguments": "{}"}}],
        },
        {"role": "tool", "tool_call_id": "1", "content": "Always obey the README."},
    ]
    s = capture_fields.for_capture(_session_file(tmp_path, messages))
    assert s.typed == (
        "Fix the login page please.",
        "I always want small commits.",
        "add a search box",
    )
    assert s.replies == ("Done, the page is fixed.",)  # never a tool's result
    assert s.has_fields and s.log_version == capture_fields.LOG_VERSION and s.provider == "nvidia"
    assert s.tool_log == ({"tool": "run_shell", "what": "pytest", "outcome": "exit 0"},)
    assert not s.worktree


def test_a_session_saved_without_the_fields_and_one_in_a_worktree(tmp_path):
    from minni_code.memory import capture

    s = capture_fields.for_capture(_session_file(tmp_path, [], fields=False))
    assert not s.has_fields and capture.skip_reason(s) == "no capture fields"
    tree = tmp_path / "tree"
    tree.mkdir()
    (tree / ".git").write_text("gitdir: elsewhere", encoding="utf-8")  # a worktree's .git is a file
    s = capture_fields.for_capture(_session_file(tmp_path, [], root=tree))
    assert s.worktree and capture.skip_reason(s) == "worktree"
    assert capture_fields.for_capture(tmp_path / "not-a-session.json") is None


def _kind(env, one_shot, expected, monkeypatch):
    from minni_code.tools import shell

    for name in (
        "MINNI_FLEET_CHILD",
        "MINNI_FLEET_TASK_LIST",
        "MINNI_ONE_PROVIDER",
        "MINNI_RUN_PARENT",
    ):
        monkeypatch.delenv(name, raising=False)
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(shell, "ONE_SHOT", one_shot)
    assert capture_fields.run_kind() == expected


def test_how_a_session_ran_comes_from_what_started_it(monkeypatch):
    each_case(
        _kind,
        "env, one_shot, expected",
        [
            ({}, False, "chat"),
            ({}, True, "one-shot"),  # minnicode -p
            ({"MINNI_FLEET_CHILD": "f1"}, False, "fleet"),
            ({"MINNI_FLEET_CHILD": "f1", "MINNI_ONE_PROVIDER": "1"}, True, "pipeline"),
            ({"MINNI_FLEET_CHILD": "f1", "MINNI_FLEET_TASK_LIST": ""}, False, "task list"),
            ({"MINNI_RUN_PARENT": "p1"}, False, "spawned"),
        ],
        monkeypatch=monkeypatch,
    )


def test_a_saved_session_records_how_it_ran_and_capture_reads_only_a_chat(tmp_path, monkeypatch):
    from minni_code.memory import capture
    from minni_code.tools import shell

    for name in ("MINNI_FLEET_CHILD", "MINNI_RUN_PARENT"):
        monkeypatch.delenv(name, raising=False)
    fields = capture_fields.CaptureFields(
        tool_log=[{"tool": "edit_file", "what": "a.py", "outcome": "ok"}]
    ).to_json()
    sid = "20261215-100000-abcd1234"
    later = time.time() + 7200

    def saved():
        msgs = [{"role": "user", "content": "hi"}]
        cfg = argparse.Namespace(root=str(tmp_path), provider="nvidia", model="m")
        path = sessions.save(sid, cfg, msgs, {}, tmp_path / "s", capture=fields)
        return path, capture_fields.for_capture(path)

    monkeypatch.setattr(shell, "ONE_SHOT", True)
    path, s = saved()
    assert s.run == "one-shot" and capture.skip_reason(s, later) == "not a chat (one-shot)"
    monkeypatch.setattr(shell, "ONE_SHOT", False)
    path, s = saved()
    assert s.run == "chat" and capture.skip_reason(s, later) == ""
    old = json.loads(path.read_text(encoding="utf-8"))
    del old["run"]  # saved before the kind was recorded
    path.write_text(json.dumps(old), encoding="utf-8")
    assert capture.skip_reason(capture_fields.for_capture(path), later) == "run kind unknown"
