"""The model may not replace a whole file this session has neither read nor written, nor one that
changed since, in any mode: it reads first, or edits a part. Offline: a scripted client."""

import base64
import io
import json

from rich.console import Console

from minni_code.cli import commands
from minni_code.core.config import Config
from minni_code.engine import agent as agent_mod
from minni_code.engine import attachments, session_life, sessions, turn_record
from minni_code.safety import AutoApprove, was_not_asked
from minni_code.tools import fs
from tests.cases import each_case
from tests.engine.test_capture_fields import _start, _state
from tests.engine.test_stop_reason import RUN, Watching, _json_run
from tests.memory.test_project_facts import Scripted

OLD = "one\ntwo\n"
NEW = "three\n"
CHANGED = "changed since you last read or wrote it, so it was not written over"
REFUSED = "already exists and was not read in this session, so it was not replaced"
SKILL = ".minnicode/skills/ship.md"


def _write(path="old.js", content=NEW):
    return [("write_file", {"path": path, "content": content})]


def _read(path="old.js"):
    return [("read_file", {"path": path})]


def _files(root):
    (root / "old.js").write_text(OLD, encoding="utf-8")
    (root / "empty.js").write_text("", encoding="utf-8")


def _turn(monkeypatch, root, script, mode="normal", said="Fix it.", auto=None):
    """One message, start to finish. Returns the tool results, the approvals asked and the
    session's approval object."""
    asked = []
    if mode == "normal":
        approve = lambda c, name, *a: asked.append(name) or True  # noqa: E731
        monkeypatch.setattr(agent_mod, "confirm_action", approve)
    auto = auto or AutoApprove(root=str(root), auto_mode=mode == "auto")
    console = Console(file=io.StringIO(), force_terminal=False, width=200)
    cfg, messages = Config(provider="fake", model=None, root=str(root)), []
    client, usage = Scripted([*script, "Done."]), {"input_tokens": 0, "output_tokens": 0}
    assert agent_mod.run_turn(console, cfg, client, auto, messages, usage, said, stats={})
    return [m["content"] for m in messages if m.get("role") == "tool"], asked, auto


def _case_what_a_write_does(monkeypatch, capsys, tmp_path, script, path, refused, left):
    root = tmp_path / "proj"
    for mode in ("normal", "auto", "-p"):
        root.mkdir(exist_ok=True)
        _files(root)
        (root / "new.js").unlink(missing_ok=True)
        if mode == "-p":
            data, results, _client = _p_run(monkeypatch, capsys, root, script)
            assert data["ok"] is True and data["result"] == "Done."
        else:
            results, asked, _auto = _turn(monkeypatch, root, script, mode)
            changes = sum(len(step) for step in script) - sum(s == _read() for s in script)
            if mode == "normal":  # a refused call is never put to the person
                assert len(asked) == changes - refused, mode
        assert any(REFUSED in r for r in results) is refused, mode
        assert (root / path).read_text(encoding="utf-8") == left, mode


def _p_run(monkeypatch, capsys, root, script):
    script = [*script, "Done."]
    _code, data, client = _json_run(monkeypatch, capsys, root, script, client=Watching)
    return data, [m["content"] for m in client.seen[-1] if m.get("role") == "tool"], client


def test_what_a_write_does(monkeypatch, capsys, tmp_path):
    whole = {"path": "old.js", "start_line": 1, "end_line": 2, "new_text": NEW}
    edit = {"path": "old.js", "old_text": "one\n", "new_text": NEW}
    move = [("move_file", {"path": "old.js", "new_path": "new.js"})]
    each_case(
        _case_what_a_write_does,
        "script,path,refused,left",
        [
            ([_write()], "old.js", True, OLD),
            ([_write("./old.js")], "old.js", True, OLD),
            ([[("replace_lines", whole)]], "old.js", True, OLD),
            ([_read(), _write()], "old.js", False, NEW),
            ([_read(), [("replace_lines", whole)]], "old.js", False, NEW),
            # Its own files, and a file it edited.
            ([_write("new.js", OLD), _write("new.js")], "new.js", False, NEW),
            ([[("edit_file", edit)], _write()], "old.js", False, NEW),
            ([_write("empty.js")], "empty.js", False, NEW),
            # A part of a file stays as it was.
            ([[("edit_file", edit)]], "old.js", False, "three\ntwo\n"),
            ([[("replace_lines", {**whole, "end_line": 1})]], "old.js", False, "three\ntwo\n"),
            # Moving a file is not reading it, and forgets nothing.
            ([move, _write("new.js")], "new.js", True, OLD),
            ([_read(), move, _write("new.js")], "new.js", False, NEW),
        ],
        monkeypatch=monkeypatch,
        capsys=capsys,
        tmp_path=tmp_path,
    )


def test_the_same_write_goes_through_once_the_file_was_read(monkeypatch, tmp_path):
    """The refusal is no dead end: it is not kept as a failed call."""
    _files(tmp_path)
    script = [_write() + _write(), _read(), _write()]
    results, _asked, _auto = _turn(monkeypatch, tmp_path, script)

    assert results[0] == agent_mod.UNREAD_REFUSED.format(path="old.js") + turn_record.UNREAD_TEXT
    assert REFUSED in results[1]
    assert results[-1].startswith("Wrote ")
    assert (tmp_path / "old.js").read_text(encoding="utf-8") == NEW


def test_the_refusal_is_not_a_step_nobody_could_say_yes_to(monkeypatch, capsys, tmp_path):
    for i in range(3):
        (tmp_path / f"f{i}.js").write_text(OLD, encoding="utf-8")
    script = [[RUN]] * 3 + [_write(f"f{i}.js") for i in range(3)]
    _data, results, client = _p_run(monkeypatch, capsys, tmp_path, script)

    assert all(REFUSED in r and not was_not_asked(r) for r in results[3:])
    assert {"write_file", "read_file"} <= client.offered[-1]


def test_an_attached_file_is_not_a_read_one(monkeypatch, tmp_path):
    """It reaches the model as its path only (attachments.py)."""
    _files(tmp_path)
    said, _problems = attachments.with_attachments("Fix it.", [str(tmp_path / "old.js")])
    assert "old.js" in said and OLD not in said
    results, _asked, _auto = _turn(monkeypatch, tmp_path, [_write()], said=said)
    assert REFUSED in results[0]
    assert (tmp_path / "old.js").read_text(encoding="utf-8") == OLD


def _tool(state, name, **args):
    """One call in the state's session, as the loop runs it. Returns its result."""
    call = {"id": f"c{len(state.messages)}", "type": "function"}
    call["function"] = {"name": name, "arguments": json.dumps(args)}
    state.messages.append({"role": "assistant", "content": "", "tool_calls": [call]})
    agent_mod._run_tool_calls(
        state.console, state.cfg, state.auto, state.messages, [call], None, state.stats, None, []
    )
    return state.messages[-1]["content"]


def test_a_read_is_remembered_through_a_compact_and_forgotten_on_clear(monkeypatch, tmp_path):
    monkeypatch.setattr(agent_mod, "confirm_action", lambda *a, **k: True)
    state = _state(tmp_path, monkeypatch, turns=30)
    _files(tmp_path / "proj")
    _tool(state, "read_file", path="old.js")
    for i in range(30):
        state.messages += [
            {"role": "user", "content": f"more {i}"},
            {"role": "assistant", "content": "ok"},
        ]
    commands.handle_command("/compact", state)
    assert OLD not in str(state.messages) and "read_file" not in str(state.messages)
    assert _tool(state, "write_file", path="old.js", content=OLD).startswith("Wrote ")

    commands.handle_command("/clear", state)
    assert REFUSED in _tool(state, "write_file", path="old.js", content=NEW)


def test_a_resumed_session_keeps_what_it_read(monkeypatch, tmp_path):
    """From the saved record. A session saved before it reads its files again."""
    monkeypatch.setattr(agent_mod, "confirm_action", lambda *a, **k: True)
    state = _state(tmp_path, monkeypatch)
    root = tmp_path / "proj"
    _files(root)
    (root / "other.js").write_text(OLD, encoding="utf-8")
    _tool(state, "read_file", path="old.js")
    _tool(state, "read_file", path="gone.js")
    _tool(state, "write_file", path="other.js", content=NEW)  # refused: not read
    session_life._save_session(state)
    saved = sessions.load(state.session_id)
    before = {k: v for k, v in saved.items() if k != "known_files"}
    assert saved["known_files"] == {
        fs.file_key(str(root), "old.js"): fs.digest(str(root), "old.js")
    }
    summarised = {**saved, "messages": saved["messages"][:1]}

    for resume, known in ((summarised, True), (before, False), (summarised, True)):
        again = _start(tmp_path, monkeypatch, resume)
        try:
            written = _tool(again, "write_file", path="old.js", content=OLD)
            assert written.startswith("Wrote ") if known else REFUSED in written
            assert REFUSED in _tool(again, "write_file", path="other.js", content=NEW)
        finally:
            session_life.end_session(again)
    (root / "old.js").write_text("typed after the session was saved\n", encoding="utf-8")
    again = _start(tmp_path, monkeypatch, summarised)
    try:
        assert CHANGED in _tool(again, "write_file", path="old.js", content=NEW)
    finally:
        session_life.end_session(again)


def test_a_helpers_read_is_its_own(monkeypatch, tmp_path):
    _files(tmp_path)

    class Helped(Scripted):
        def turn(self, messages, **kw):
            call = {"id": "h1", "type": "function"}
            call["function"] = {"name": "read_file", "arguments": '{"path": "old.js"}'}
            done = messages[-1]["role"] == "tool"
            message = {"role": "assistant", "content": "It has two lines." if done else None}
            return {"message": message if done else {**message, "tool_calls": [call]}}

    monkeypatch.setattr("tests.engine.test_unread_replace.Scripted", Helped)
    script = [[("delegate_task", {"task": "What is in old.js?"})], _write()]
    results, _asked, _auto = _turn(monkeypatch, tmp_path, script)
    assert "It has two lines." in results[0] and REFUSED in results[1]


def test_the_other_tools_that_replace_a_whole_file(monkeypatch, tmp_path):
    """Chrome's screenshot and download, and a project skill: refused before Chrome is asked or
    the skill is written. What read_file cannot read has its own way on."""
    (tmp_path / "shot.png").write_bytes(b"\x89PNG\r\n\x1a\n" + bytes(range(256)))
    (tmp_path / "data.csv").write_text(OLD, encoding="utf-8")
    (tmp_path / SKILL).parent.mkdir(parents=True)
    (tmp_path / SKILL).write_text(OLD, encoding="utf-8")
    ship = {"kind": "skill", "name": "ship", "value": NEW, "scope": "project"}
    down = {"action": "download", "url": "https://example.com/d", "path": "data.csv"}
    ran = []

    def chrome(root, action, path, **kw):
        ran.append(path)
        (tmp_path / path).write_bytes(base64.b64decode("bmV3"))
        return f"Saved {path}."

    monkeypatch.setitem(agent_mod.EXECUTORS, "chrome", chrome)
    script = [
        [("chrome", {"action": "screenshot", "path": "shot.png"})],
        [("chrome", down)],
        [("customize", ship)],
        [("chrome", {"action": "screenshot", "path": "new.png"})],
        [("chrome", {"action": "screenshot", "path": "new.png"})],
    ]
    results, asked, _auto = _turn(monkeypatch, tmp_path, script)
    assert [REFUSED in r for r in results] == [True, True, True, False, False]
    assert results[0].endswith(turn_record.UNREAD_OTHER)
    assert results[1].endswith(turn_record.UNREAD_TEXT) and SKILL in results[2]
    assert ran == ["new.png", "new.png"] and "customize" not in asked
    assert (tmp_path / SKILL).read_text(encoding="utf-8") == OLD


TYPED = "one\ntwo\ntyped by hand\n"


class _Typing(Scripted):
    """A person types in old.js (TYPED, or `text`) before the model's reply number `at`."""

    def __init__(self, script, root, at, text=TYPED):
        super().__init__(script)
        self.root, self.at, self.text, self.replies = root, at, text, 0

    def turn_stream(self, *a, **k):
        self.replies += 1
        if self.replies == self.at:
            (self.root / "old.js").write_text(self.text, encoding="utf-8")
        yield from super().turn_stream(*a, **k)


def test_a_file_that_changed_since_it_was_read_is_read_again_first(monkeypatch, tmp_path):
    first = {"path": "old.js", "start_line": 1, "end_line": 1, "new_text": NEW}
    edit = {"path": "old.js", "old_text": "one\n", "new_text": NEW}
    move = [("move_file", {"path": "old.js", "new_path": "new.js"})]

    def check(script, at, refused, left):
        for mode in ("normal", "auto"):
            root = tmp_path / f"{mode}{len(list(tmp_path.iterdir()))}"
            root.mkdir()
            _files(root)
            make = lambda steps, root=root: _Typing(steps, root, at)  # noqa: E731
            monkeypatch.setattr("tests.engine.test_unread_replace.Scripted", make)
            results, _asked, _auto = _turn(monkeypatch, root, script, mode)
            assert [CHANGED in r for r in results].count(True) == refused, (mode, results)
            path = "new.js" if (root / "new.js").exists() else "old.js"
            assert (root / path).read_text(encoding="utf-8") == left, (mode, results)

    real = Scripted
    each_case(
        check,
        "script, at, refused, left",
        [
            ([_read(), _write()], 2, 1, TYPED),
            ([_read(), [("replace_lines", first)]], 2, 1, TYPED),
            # Its own write counts as seen, and a hand's change after it does not.
            ([_read(), _write(content="mine\n"), _write()], 3, 1, TYPED),
            # Read again, it goes through, and the same read is not answered with the old one.
            ([_read(), _write(), _read(), _write(content=TYPED + NEW)], 2, 1, TYPED + NEW),
            # An edit matches the text, so it goes through; the rest stays unseen.
            ([_read(), [("edit_file", edit)]], 2, 0, "three\ntwo\ntyped by hand\n"),
            (
                [_read(), [("edit_file", edit)], _write()],
                2,
                1,
                "three\ntwo\ntyped by hand\n",
            ),
            ([_read(), move, _write("new.js")], 2, 1, TYPED),
        ],
    )
    monkeypatch.setattr("tests.engine.test_unread_replace.Scripted", real)


def test_a_file_changed_while_the_box_was_open_is_not_written_over(monkeypatch, tmp_path):
    _files(tmp_path)

    def yes_after_typing(console, name, *a):
        (tmp_path / "old.js").write_text(TYPED, encoding="utf-8")
        return True

    auto = AutoApprove(root=str(tmp_path))
    results, _asked, _auto = _turn(monkeypatch, tmp_path, [_read()], auto=auto)
    monkeypatch.setattr(agent_mod, "confirm_action", yes_after_typing)
    console = Console(file=io.StringIO(), force_terminal=False, width=200)
    cfg, args = Config(provider="fake", model=None, root=str(tmp_path)), dict(_write()[0][1])
    result = agent_mod._execute_tool(console, cfg, auto, "write_file", args)

    assert CHANGED in result and result.endswith(turn_record.CHANGED_TEXT)
    assert (tmp_path / "old.js").read_text(encoding="utf-8") == TYPED


def test_a_file_put_back_to_what_was_read_can_be_written(monkeypatch, tmp_path):
    """The read is answered "unchanged", and that answer counts as a read too."""
    _files(tmp_path)
    make = lambda steps: _Typing(steps, tmp_path, 3, OLD)  # noqa: E731
    monkeypatch.setattr("tests.engine.test_unread_replace.Scripted", make)
    script = [_read(), _write(content="mine\n"), _write(), _read(), _write()]
    results, _asked, _auto = _turn(monkeypatch, tmp_path, script)
    assert CHANGED in results[2] and results[4].startswith("Wrote ")
    assert (tmp_path / "old.js").read_text(encoding="utf-8") == NEW
