"""One saved conversation, open in two windows: neither writes over the other."""

import json
import os
import shutil

from minni_code.core import events
from minni_code.engine import session_life, sessions
from tests.engine.test_step_save import chat  # noqa: F401 - the fixture


def _files():
    found = sorted(sessions.SESSIONS_DIR.glob("*.json"))
    return {path.stem: path.read_text(encoding="utf-8") for path in found}


def _start(chat, *answers, resume=None):  # noqa: F811
    state, screen = chat.start(answers, resume=resume)
    state.step_saver()
    state.step_saver = None  # _say gives it one: a window hears only its own steps
    return state, screen


def _open(chat, *answers):  # noqa: F811
    return _start(chat, *answers, resume=sessions.latest_for_root(str(chat.folder)))


def _say(state, text):
    stop = events.subscribe(session_life._step_saver(state))
    session_life.handle_input(state, text)
    stop()


def test_both_windows_keep_what_was_said_in_them(chat):  # noqa: F811
    first, _ = _start(chat, "hello")
    _say(first, "the start")
    a, screen_a = _open(chat, "one", "two")
    b, screen_b = _open(chat, "three", "four")
    _say(a, "FROM_A")
    _say(b, "FROM_B")
    _say(a, "AGAIN_A")
    _say(b, "AGAIN_B")

    files = _files()
    assert len(files) == 2 and a.session_id == first.session_id != b.session_id
    said = {
        name: [w for w in ("FROM_A", "AGAIN_A", "FROM_B", "AGAIN_B") if w in text]
        for name, text in files.items()
    }
    assert said == {a.session_id: ["FROM_A", "AGAIN_A"], b.session_id: ["FROM_B", "AGAIN_B"]}
    assert all("the start" in text for text in files.values())
    titles = {json.loads(text)["title"] for text in files.values()}
    assert titles == {"the start"}
    assert screen_b.getvalue().count("open in another window") == 1  # said once
    assert "another window" not in screen_a.getvalue()


def test_one_window_keeps_its_name(chat, tmp_path):  # noqa: F811
    first, _ = _start(chat, "hello")
    _say(first, "the start")
    again, screen = _open(chat, "one", "two", "three")
    path = sessions.SESSIONS_DIR / f"{first.session_id}.json"
    _say(again, "more")
    # A backup that touched or copied the file changed nothing in it.
    os.utime(path, (1, 1))
    _say(again, "and more")
    shutil.copy(path, tmp_path / "copy.json")
    os.replace(tmp_path / "copy.json", path)
    _say(again, "and the last")
    # Deleted, for example in the app's list: it is saved again as before.
    path.unlink()
    _say(again, "after all")
    assert list(_files()) == [first.session_id]
    assert "another window" not in screen.getvalue()


def test_looking_at_a_saved_conversation_is_not_opening_it(chat):  # noqa: F811
    """/sessions and the search read every file, the open one too."""
    first, _ = _start(chat, "hello")
    _say(first, "the start")
    a, _ = _open(chat, "one")
    b, _ = _open(chat, "two")
    _say(a, "FROM_A")
    assert sessions.search("FROM_A") and sessions.load(b.session_id)
    _say(b, "FROM_B")
    assert len(_files()) == 2
