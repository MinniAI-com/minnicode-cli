"""One change in every file a pattern matches: one call, one preview that names every file, one
yes, one /undo, and none missed. Offline, on real files, through the turn loop."""

import io
import os

import pytest
from rich.console import Console

from minni_code import safety
from minni_code.cli import event_fields, ui
from minni_code.custom import checks as custom_checks
from minni_code.safety import AutoApprove
from minni_code.tools import bulk_edit, fs
from minni_code.tools.fs import ToolError
from tests.cases import each_case
from tests.engine.test_undo_whole_turn import session  # noqa: F401 - a fixture

LINE = "# Copyright Minni AI Corp."


def _files(root, files):
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text if isinstance(text, bytes) else text.encode("utf-8"))


def _call(**args):
    return ("multi_edit", args)


def _result(session):  # noqa: F811
    return next(m["content"] for m in reversed(session.state.messages) if m["role"] == "tool")


def test_one_line_in_173_files_is_one_call_and_one_undo(session):  # noqa: F811
    """The audit's job. Done file by file it took 361 calls, and 9 files were missed."""
    names = [f"pkg{i // 20}/m{i}.py" for i in range(172)] + [".github/check.py"]
    _files(session.root, {name: f"x = {i}\n" for i, name in enumerate(names)})
    _files(session.root, {"notes.md": "x\n", "node_modules/a/setup.py": "x\n"})

    session.do([_call(files="**/*.py", at="top", new_text=LINE)])

    assert all(session.text(name).startswith(LINE + "\nx = ") for name in names)
    assert session.text("notes.md") == "x\n" and session.text("node_modules/a/setup.py") == "x\n"
    assert "Changed 173 files of the 173 that match **/*.py, all in one step." in _result(session)
    assert len(session.state.history) == 1

    said = session.undo()
    assert "Undid the last changes to 173 files: " in said and "and 153 more." in said
    assert all(session.text(name).startswith("x = ") for name in names)


def test_the_approval_names_every_file_and_asks_once(session, monkeypatch):  # noqa: F811
    _files(session.root, {f"m{i}.py": "x = 1\n" for i in range(60)})
    _files(session.root, {"done.py": LINE + "\n", ".env.py.pem": "KEY\n"})
    session.state.auto = AutoApprove(root=str(session.root))
    asked = []

    def ask(console, name, args, preview, auto=None):
        whole = io.StringIO()
        box = safety.approval_box(Console(file=whole, width=100), name, args, preview, whole=True)
        Console(file=whole, width=100).print(box)
        asked.append((args, preview, whole.getvalue()))
        return True

    monkeypatch.setattr("minni_code.engine.agent.confirm_action", ask)
    session.do([_call(files="*.p*", at="top", new_text=LINE)])

    ((args, preview, box),) = asked
    flat = " ".join(box.replace("│", " ").split())
    for text in (preview, flat, str(safety._remote_diff("multi_edit", args, preview)["rows"])):
        for i in range(60):
            assert f"m{i}.py" in text
        assert "Nothing to change in: done.py" in text
        assert "Left out, a secrets file: .env.py.pem" in text
    assert "The same change in 60 files of the 62 that match *.p*" in flat
    assert "Do you want to make this change in 60 files?" in flat
    assert box.count(LINE) == 1 and preview.count("+" + LINE) == 1
    assert "exceed the terminal width" not in box


def test_a_file_name_is_never_read_as_a_line_of_the_diff(tmp_path):
    _files(tmp_path, {f"{'-+'[i % 2]}n{i:02}-with-a-longer-name.txt": "x\n" for i in range(12)})
    change = {"files": "*.txt", "at": "top", "new_text": LINE}
    preview = bulk_edit.preview_multi_edit(str(tmp_path), **change)
    assert ui.diff_rows(preview)[:2] == (1, 0)


def test_text_is_replaced_everywhere_and_only_where_it_is(session):  # noqa: F811
    _files(session.root, {"a.js": "old()\nold()\n", "b/c.js": "no\n", "d.js": "x old() y"})
    session.do([_call(files="**/*.js", old_text="old()", new_text="new()")])
    assert session.text("a.js") == "new()\nnew()\n" and session.text("d.js") == "x new() y"
    assert "Changed 2 files of the 3" in _result(session)
    assert "Nothing to change in: b/c.js" in _result(session)


def test_what_the_guard_refuses_stays_out_and_is_named(session, monkeypatch):  # noqa: F811
    _files(
        session.root,
        {
            "a.txt": "x\n",
            ".env": "x\n",
            "id_rsa": "x\n",
            ".minnicode.json": "{}\n",
            ".minnicode/archive/a.txt": "x\n",
            "logo.png": b"\x89PNG\0",
            "latin.txt": b"caf\xe9\n",
            "open.txt": "x\n",
        },
    )
    if os.name == "posix":
        os.symlink(session.root / "a.txt", session.root / "link.txt")
    fs.set_unsaved(str(session.root), ["open.txt"])
    try:
        found = bulk_edit.spread(str(session.root), {"files": "**/*", "at": "end", "new_text": "y"})
    finally:
        fs.set_unsaved(str(session.root), [])
    assert [e["path"] for e in found["edits"]] == ["a.txt"]
    why = dict(found["edits"].left)
    assert why[".env"] == why["id_rsa"] == bulk_edit.SECRET
    assert why[".minnicode.json"] == bulk_edit.REFUSED
    assert why[".minnicode/archive/a.txt"] == bulk_edit.OWN
    assert why["logo.png"] == why["latin.txt"] == bulk_edit.NOT_TEXT
    assert why["open.txt"] == bulk_edit.OPEN
    assert os.name != "posix" or why["link.txt"] == bulk_edit.LINK


def test_a_rule_of_the_persons_keeps_its_files_out(session, monkeypatch):  # noqa: F811
    _files(session.root, {"a.py": "x\n", "legal/b.py": "x\n"})

    def before(cfg, name, args):
        paths = custom_checks._paths(cfg.root, args)
        return "refused by your standing instruction" if "legal/b.py" in paths else None

    monkeypatch.setattr(custom_checks, "before_tool", before)
    session.do([_call(files="**/*.py", at="end", new_text="y")])
    assert session.text("a.py") == "x\ny\n" and session.text("legal/b.py") == "x\n"
    assert "Left out, your standing instruction: legal/b.py" in _result(session)


def _case_top_and_end(at, content, expected):
    assert bulk_edit.added(content, "NEW", at) == expected
    assert bulk_edit.added(expected, "NEW", at) == expected  # a second time adds nothing


def test_the_text_lands_where_it_can_and_once():
    each_case(
        _case_top_and_end,
        "at, content, expected",
        [
            ("top", "", "NEW\n"),
            ("top", "x", "NEW\nx"),
            ("top", "a\r\nb\r\n", "NEW\r\na\r\nb\r\n"),
            ("top", "#!/bin/sh\necho\n", "#!/bin/sh\nNEW\necho\n"),
            ("top", "#!/bin/sh", "#!/bin/sh\nNEW\n"),
            (
                "top",
                "#!/usr/bin/python\n# coding: utf-8\nx\n",
                "#!/usr/bin/python\n# coding: utf-8\nNEW\nx\n",
            ),
            ("top", "# -*- coding: latin-1 -*-\nx\n", "# -*- coding: latin-1 -*-\nNEW\nx\n"),
            ("top", "\ufeffx\n", "\ufeffNEW\nx\n"),
            ("top", "<?php\necho 1;\n", "<?php\nNEW\necho 1;\n"),
            ("top", "<!DOCTYPE html>\n<html>\n", "<!DOCTYPE html>\nNEW\n<html>\n"),
            ("end", "", "NEW\n"),
            ("end", "x", "x\nNEW\n"),
            ("end", "x\n", "x\nNEW\n"),
            ("end", "a\r\n", "a\r\nNEW\r\n"),
            ("end", "aNEW\n", "aNEW\nNEW\n"),
        ],
    )


def _case_a_call_that_cannot_run(session, args, said):  # noqa: F811
    _files(session.root, {"a.py": "x\n"})
    session.do([_call(**args)])
    assert said in _result(session), _result(session)
    assert session.text("a.py") == "x\n" and len(session.state.history) == 0


def test_a_call_that_changes_nothing_says_why_and_asks_nothing(session, monkeypatch):  # noqa: F811
    monkeypatch.setattr(
        "minni_code.engine.agent.confirm_action", lambda *a, **k: pytest.fail("asked")
    )
    each_case(
        _case_a_call_that_cannot_run,
        "args, said",
        [
            ({"files": "*.rs", "at": "top", "new_text": "y"}, "no file matches *.rs"),
            ({"files": "../*.py", "at": "top", "new_text": "y"}, "no file matches ../*.py"),
            ({"files": "*.py", "old_text": "zz", "new_text": "y"}, "none of them holds old_text"),
            ({"files": "*.py", "at": "top", "new_text": "x"}, "the text is already there"),
            ({"files": "*.py", "new_text": "y"}, "either old_text"),
            ({"files": "*.py", "old_text": "x", "at": "top", "new_text": "y"}, "either old_text"),
            ({"files": "*.py", "at": "middle", "new_text": "y"}, 'at is "top" or "end"'),
            (
                {"files": "*.py", "at": "top", "new_text": "y", "edits": [{"path": "a.py"}]},
                "not both",
            ),
        ],
        session=session,
    )


def test_a_folder_too_big_to_search_whole_changes_nothing(session, monkeypatch):  # noqa: F811
    _files(session.root, {"a/a.py": "x\n", "b/b.py": "x\n"})
    monkeypatch.setattr("minni_code.tools.search.WALK_FOLDERS", 1)
    with pytest.raises(ToolError, match="too big to find every file in"):
        bulk_edit.spread(str(session.root), {"files": "**/*.py", "at": "top", "new_text": "y"})


def test_one_file_that_cannot_be_written_is_named_and_the_rest_go_back(
    session, monkeypatch  # noqa: F811
):
    _files(session.root, {"a.py": "x\n", "b.py": "x\n", "c.py": "x\n"})
    real = fs._write_raw

    def locked(full, content):
        if full.endswith("b.py"):
            raise PermissionError(13, "Permission denied")
        real(full, content)

    monkeypatch.setattr(fs, "_write_raw", locked)
    session.do([_call(files="*.py", at="end", new_text="y")])
    assert "Changed 2 files of the 3" in _result(session)
    assert "Left out, Permission denied: b.py" in _result(session)
    monkeypatch.setattr(fs, "_write_raw", real)
    session.undo()
    assert [session.text(n) for n in ("a.py", "b.py", "c.py")] == ["x\n"] * 3


def test_a_file_the_change_breaks_is_said(session):  # noqa: F811
    _files(session.root, {"a.py": "x = 1\n", "b.py": "y = (1)\n"})
    session.do([_call(files="*.py", old_text="(1)", new_text="(1")])
    assert "SYNTAX ERROR in b.py" in _result(session)


def test_the_screen_and_the_app_show_the_count_and_the_change_once(session):  # noqa: F811
    _files(session.root, {f"m{i}.py": "x = 1\n" for i in range(30)})
    session.do([_call(files="*.py", at="top", new_text=LINE)])
    screen = session.state.console.file.getvalue()
    assert "Update(*.py, 30 files)" in screen
    assert "Changed 30 files of the 30 that match *.py, all in one step." in screen
    assert screen.count(f"+ {LINE}") == 1

    edits = bulk_edit.Bulk([{"path": "m1.py"}], "*.py", 1, [], [])
    fields = event_fields.tool_result_fields("multi_edit", {"edits": edits}, "Changed 1 file", "")
    assert fields["summary"] == "Changed 1 file"
    assert ui.tool_label("multi_edit", {"files": "*.py"}) == "Update(*.py)"


def test_a_long_list_of_files_tells_the_model_of_the_one_call(tmp_path):
    from minni_code.tools import search

    _files(tmp_path, {f"m{i}.py": "" for i in range(search.MAX_GLOB_RESULTS + 5)})
    assert "for one change in all of them call multi_edit with files" in search.glob(
        str(tmp_path), "*.py"
    )


def test_a_call_from_elsewhere_changes_the_same_files(tmp_path):
    _files(tmp_path, {"a.py": "x\n", ".env": "x\n"})
    change = {"files": "*", "at": "end", "new_text": "y"}
    assert "Left out, a secrets file: .env" in bulk_edit.preview_multi_edit(str(tmp_path), **change)
    assert "Changed 1 file of the 2" in bulk_edit.multi_edit(str(tmp_path), **change)
    assert (tmp_path / ".env").read_text(encoding="utf-8") == "x\n"
