"""Memories save without a question, except once the session has read the web or an MCP server: then
every save asks, until /clear (safety.silent_save). Driven through run_turn with a scripted
model."""

import io
import json

import pytest
from rich.console import Console

from minni_code import safety
from minni_code.cli import input as input_mod
from minni_code.core.config import Config
from minni_code.engine import agent as agent_mod
from minni_code.engine import session_life
from minni_code.memory import memorydir
from minni_code.safety import AutoApprove
from minni_code.tools import fs


def _call(i, name, args):
    return {
        "id": f"c{i}",
        "type": "function",
        "function": {"name": name, "arguments": json.dumps(args)},
    }


class _Script:
    """Each turn_stream call answers with the next reply: tool calls, then a final word."""

    def __init__(self, replies):
        self.replies = list(replies)

    def turn_stream(self, messages, tools=None, tool_choice="auto", **kwargs):
        calls = self.replies.pop(0) if self.replies else None
        yield (
            "done",
            {
                "message": {
                    "role": "assistant",
                    "content": "" if calls else "done",
                    "tool_calls": calls,
                },
                "finish_reason": "tool_calls" if calls else "stop",
                "usage": {"input_tokens": 1, "output_tokens": 1},
            },
        )


def _save(i, scope, name):
    return _call(
        i,
        "save_memory",
        {
            "name": name,
            "description": f"{name} desc",
            "type": "note",
            "content": "x",
            "scope": scope,
        },
    )


def _turn(tmp_path, auto, replies, asked):
    console = Console(file=io.StringIO(), force_terminal=False, width=200)

    def answer(*a, **k):
        asked.append(a)
        return "n"

    console.input = answer
    cfg = Config(provider="nvidia", model=None, root=str(tmp_path))
    ok = agent_mod.run_turn(
        console,
        cfg,
        _Script(replies),
        auto,
        [{"role": "system", "content": "s"}],
        {"input_tokens": 0, "output_tokens": 0},
        "go",
    )
    assert ok
    return console.file.getvalue()


def test_after_an_mcp_read_every_save_asks_until_clear(tmp_path):
    """The page stays in the conversation after its message, and a project memory loads into every
    later session, so after a web or MCP read every save asks, for the rest of the session, until
    /clear."""
    auto, asked = AutoApprove(), []
    out = _turn(
        tmp_path,
        auto,
        [
            [_call(1, "mcp_call", {"server": "nothing", "tool": "x", "arguments": {}})],
            [_save(2, "user", "from-page"), _save(3, "project", "a-fact")],
        ],
        asked,
    )
    assert len(asked) == 2  # both asked; both answered "n"
    assert not memorydir.on_demand_dir(str(tmp_path), "user").exists()
    assert "Remembered" not in out

    # The next message read nothing new, but the page is still in the conversation.
    asked.clear()
    _turn(tmp_path, auto, [[_save(4, "project", "later")]], asked)
    assert len(asked) == 1

    # With the guard off (/clear turns it off: tests/engine/test_session_ux.py) saves are silent.
    asked.clear()
    auto.read_outside = False
    out = _turn(tmp_path, auto, [[_save(5, "user", "a_pref")]], asked)
    assert asked == []
    assert "MinniCode's own note for you: a_pref desc" in out
    assert "/forget a-pref removes it" in out  # the saved slug, as /memory lists it


def test_a_resumed_session_that_read_the_web_still_asks():
    messages = [
        {"role": "system", "content": "s"},
        {"role": "assistant", "content": "", "tool_calls": [_call(1, "fetch_url", {"url": "x"})]},
    ]
    assert session_life.read_outside(messages) is True
    assert session_life.read_outside(messages[:1]) is False


def test_every_outside_tool_is_named():
    for name in ("fetch_url", "web_search", "mcp_call", "mcp_tools", "delegate_task"):
        assert safety.reads_outside(name)
    for name in ("read_file", "run_tests", "save_memory", "search_files"):
        assert not safety.reads_outside(name)


@pytest.fixture
def notes(tmp_path, monkeypatch):
    """The project's notes in MinniCode's home, as the terminal keeps them."""
    folder = tmp_path / "home" / "projects" / "p"
    folder.mkdir(parents=True)
    monkeypatch.setattr(fs, "_NOTES", frozenset())
    fs.allow_notes(str(folder))
    (folder / "MINNI.md").write_text("# p\n\nold line\n", encoding="utf-8")
    return folder / "MINNI.md"


def _edit(i, path, new, old="old line"):
    return _call(i, "edit_file", {"path": str(path), "old_text": old, "new_text": new})


def test_after_an_outside_read_the_projects_notes_ask_as_a_save_does(tmp_path, notes):
    """/init and any edit of MINNI.md land in every later session's prompt, as a memory does. The
    `a` for edits covered them after a web read, when it did not cover a save."""
    root = tmp_path / "project"
    root.mkdir()
    (root / "MINNI.md").write_text("old line\n", encoding="utf-8")  # an ordinary file there
    auto, asked = AutoApprove(), []
    auto.files, auto.root = True, str(root)
    _turn(root, auto, [[_edit(1, notes, "before")]], asked)
    assert asked == [] and "before" in notes.read_text(encoding="utf-8")
    auto.read_outside = True
    _turn(root, auto, [[_edit(2, notes, "from the page", "before")]], asked)
    assert len(asked) == 1 and "from the page" not in notes.read_text(encoding="utf-8")
    _turn(root, auto, [[_edit(3, root / "MINNI.md", "fine")]], asked)
    assert len(asked) == 1 and "fine" in (root / "MINNI.md").read_text(encoding="utf-8")


def test_a_key_never_goes_into_the_projects_notes(tmp_path, notes):
    key = "sk-or-v1-" + "a1b2c3d4" * 8
    auto, asked = AutoApprove(), []
    auto.files = True
    for replies in (
        [[_edit(1, notes, f"key: {key}")]],
        [[_call(1, "write_file", {"path": str(notes), "content": f"# p\n{key}\n"})]],
    ):
        out = _turn(tmp_path, auto, replies, asked)
        assert "credential-shaped" in out and key not in notes.read_text(encoding="utf-8")
    notes.write_text(f"# p\n\n{key}\n", encoding="utf-8")
    _turn(tmp_path, auto, [[_edit(2, notes, "gone", key)]], asked)  # taking one out is fine
    assert notes.read_text(encoding="utf-8") == "# p\n\ngone\n"


def _asks(tmp_path, mode, call, outside=True):
    auto, asked = AutoApprove(), []
    auto.root, auto.read_outside = str(tmp_path), outside
    if mode:
        setattr(auto, mode, True)
    out = _turn(tmp_path, auto, [[call]], asked)
    return len(asked), out


def test_after_an_outside_read_a_save_asks_in_every_mode(tmp_path, notes):
    """In auto mode too. A page could plant a line that every later session
    reads, and nobody saw it."""
    for mode in (None, "files", "auto_mode", "full_auto"):
        for n, call in enumerate((_save(1, "project", "planted"), _edit(1, notes, "planted"))):
            count, out = _asks(tmp_path, mode, call)
            assert count == 1, (mode, n)
            assert ("every later session would read" in " ".join(out.split())) is (
                mode == "auto_mode"
            )
        assert "planted" not in notes.read_text(encoding="utf-8")
    assert not memorydir.on_demand_dir(str(tmp_path), "project").exists()
    for mode in ("auto_mode", "full_auto"):  # nothing was read: as before
        assert _asks(tmp_path, mode, _save(1, "project", f"fine-{mode[:4]}"), outside=False)[0] == 0
        assert _asks(tmp_path, mode, _edit(1, tmp_path / "other.md", "x"))[0] == 0  # no notes


def test_a_run_without_a_person_refuses_the_save_and_says_so(tmp_path, notes):
    for call in (_save(1, "user", "planted"), _edit(1, notes, "planted")):
        auto, asked = AutoApprove(), []
        auto.root, auto.read_outside = str(tmp_path), True
        auto.auto_mode = auto.non_interactive = True
        messages = [{"role": "system", "content": "s"}]
        console = Console(file=io.StringIO(), force_terminal=False, width=200)
        cfg = Config(provider="nvidia", model=None, root=str(tmp_path))
        usage = {"input_tokens": 0, "output_tokens": 0}
        agent_mod.run_turn(console, cfg, _Script([[call]]), auto, messages, usage, "go")
        said = [m["content"] for m in messages if m.get("role") == "tool"]
        assert said == [safety.OUTSIDE_NOT_ASKED] and asked == []
        assert safety.was_not_asked(said[0])
        assert "planted" not in notes.read_text(encoding="utf-8")
    assert not memorydir.on_demand_dir(str(tmp_path), "user").exists()
    assert safety.one_shot_flag("save_memory", {}) == ""  # no flag would allow it
    assert safety.one_shot_flag("write_file", {"path": "MINNI.md"}, outside=True) == ""


class _Menu:
    """A terminal's menu, or an app's card: says what it was offered, and takes the default."""

    def __init__(self, remote):
        self.remote, self.seen = remote, []

    def can_choose(self):
        return True

    def choose(self, options, default=None, letters=None, header=None, guard=False):
        self.seen.append((default, [value for value, _ in options], letters))
        return default

    def approve(self, request):
        self.seen.append((request["default"], request["options"], {}))
        return request["default"]


def test_a_stray_enter_does_not_save_after_an_outside_read(tmp_path, notes, monkeypatch):
    """The question starts on No, in the terminal and in an app, in auto mode and outside it, and
    offers no yes for more than this one."""
    save = ("save_memory", {"name": "x", "content": "y", "scope": "project"})
    edit = ("edit_file", {"path": str(notes), "old_text": "old line", "new_text": "y"})
    for remote in (False, True):
        for auto_mode in (False, True):
            for tool, args in (save, edit):
                auto = AutoApprove(auto_mode=auto_mode)
                auto.root, auto.read_outside = str(tmp_path), True
                menu = _Menu(remote)
                monkeypatch.setattr(input_mod, "_ACTIVE", menu)
                console = Console(file=io.StringIO(), width=120)
                case = (remote, auto_mode, tool)
                assert safety.confirm_action(console, tool, args, "", auto) is False, case
                [(default, options, letters)] = menu.seen
                assert default == "no" and "a" not in letters, case
                assert not {"all_edits", "edits_this_session"} & set(options), case
    # An ordinary edit still starts on Yes.
    auto, menu = AutoApprove(), _Menu(False)
    auto.root, auto.read_outside = str(tmp_path), True
    monkeypatch.setattr(input_mod, "_ACTIVE", menu)
    assert safety.confirm_action(console, "write_file", {"path": "a.txt"}, "", auto) is True
    # Where there is no menu, Enter alone and `a` are no yes either.
    monkeypatch.setattr(input_mod, "_ACTIVE", None)
    for typed in ("", "a"):
        console.input = lambda *a, typed=typed, **k: typed
        assert safety.confirm_action(console, *save, "", auto) is False and not auto.files
