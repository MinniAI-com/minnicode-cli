import os

import pytest

from minni_code.tools import fs
from minni_code.tools.fs import (
    ToolError,
    edit_file,
    list_dir,
    preview_edit_file,
    read_file,
    write_file,
)
from tests.cases import each_case


@pytest.fixture
def sandbox(tmp_path):
    (tmp_path / "a.txt").write_text("hello world\n")
    return tmp_path


def test_read_file(sandbox):
    assert read_file(str(sandbox), "a.txt") == "hello world\n"


def test_read_file_missing_raises(sandbox):
    with pytest.raises(ToolError):
        read_file(str(sandbox), "missing.txt")


def test_path_outside_the_root_is_allowed(sandbox):
    (sandbox.parent / "outside.txt").write_text("hi")
    assert read_file(str(sandbox), "../outside.txt") == "hi"
    assert read_file(str(sandbox), str(sandbox.parent / "outside.txt")) == "hi"


@pytest.mark.skipif(os.name != "nt", reason="WINDIR is a Windows folder")
def test_system_folder_is_refused(sandbox):
    win_ini = os.path.join(os.environ["WINDIR"], "win.ini")
    with pytest.raises(ToolError, match="system or program folder"):
        read_file(str(sandbox), win_ini)
    canary = os.path.join(os.environ["WINDIR"], "minnicode-canary.txt")
    with pytest.raises(ToolError):
        write_file(str(sandbox), canary, "x")
    assert not os.path.exists(canary)


def test_minni_home_is_refused_anywhere(sandbox, monkeypatch):
    home = sandbox.parent / "mh"
    monkeypatch.setenv("MINNI_CODE_HOME", str(home))
    home.mkdir()
    (home / "settings.json").write_text("{}")
    with pytest.raises(ToolError, match="MinniCode's own home"):
        read_file(str(sandbox), str(home / "settings.json"))


def test_tilde_expands_to_home(sandbox):
    assert fs._resolve(str(sandbox), "~/x.txt") == os.path.realpath(os.path.expanduser("~/x.txt"))


def test_list_dir(sandbox):
    (sandbox / "sub").mkdir()
    result = list_dir(str(sandbox))
    assert "a.txt" in result
    assert "sub/" in result


def test_list_dir_hides_noise_dirs_but_they_stay_reachable(sandbox):
    (sandbox / "node_modules" / "left-pad").mkdir(parents=True)
    (sandbox / "__pycache__").mkdir()
    (sandbox / "src").mkdir()
    result = list_dir(str(sandbox))
    assert "node_modules" not in result
    assert "__pycache__" not in result
    assert "src/" in result
    # named directly it still lists: hidden from the overview, not jailed
    assert "left-pad/" in list_dir(str(sandbox), "node_modules")


def test_write_file_creates_new(sandbox):
    write_file(str(sandbox), "new.txt", "content")
    assert (sandbox / "new.txt").read_text() == "content"


def test_edit_file_replaces_unique_text(sandbox):
    result = edit_file(str(sandbox), "a.txt", "hello", "goodbye")

    assert "Replaced 1" in result
    assert (sandbox / "a.txt").read_text() == "goodbye world\n"


def test_edit_file_missing_old_text_raises(sandbox):
    with pytest.raises(ToolError):
        edit_file(str(sandbox), "a.txt", "nonexistent", "x")


def _case_test_edit_file_with_an_empty_old_text_adds_at_the_end_once(sandbox, replace_all):
    # old_text "" with replace_all, from a local model, used to put the new text between
    # every two characters of the file and reported "Replaced 33 occurrence(s)". A model
    # means "add this" by it, so it goes at the end, once, and the result says so.
    result = edit_file(str(sandbox), "a.txt", "", "def f():\n    pass", replace_all)
    assert "Replaced 1" in result and "added at the end of the file" in result
    assert (sandbox / "a.txt").read_text() == "hello world\ndef f():\n    pass\n"


def test_edit_file_with_an_empty_old_text_adds_at_the_end_once(sandbox):
    each_case(
        _case_test_edit_file_with_an_empty_old_text_adds_at_the_end_once,
        "replace_all",
        [False, True],
        sandbox=sandbox,
    )


def test_edit_file_with_an_empty_old_text_keeps_the_files_line_endings(sandbox):
    (sandbox / "crlf.txt").write_bytes(b"one\r\ntwo")
    edit_file(str(sandbox), "crlf.txt", "", "three\n")
    assert (sandbox / "crlf.txt").read_bytes() == b"one\r\ntwo\r\nthree\r\n"


def test_edit_file_with_an_empty_old_text_fills_an_empty_file(sandbox):
    (sandbox / "empty.txt").write_text("")
    edit_file(str(sandbox), "empty.txt", "", "first line\n")
    assert (sandbox / "empty.txt").read_text() == "first line\n"


def test_edit_file_ambiguous_without_replace_all_raises(sandbox):
    (sandbox / "dup.txt").write_text("foo foo foo\n")
    with pytest.raises(ToolError):
        edit_file(str(sandbox), "dup.txt", "foo", "bar")


def test_edit_file_replace_all(sandbox):
    (sandbox / "dup.txt").write_text("foo foo foo\n")

    result = edit_file(str(sandbox), "dup.txt", "foo", "bar", replace_all=True)

    assert "Replaced 3" in result
    assert (sandbox / "dup.txt").read_text() == "bar bar bar\n"


def test_edit_file_missing_file_raises(sandbox):
    with pytest.raises(ToolError):
        edit_file(str(sandbox), "missing.txt", "a", "b")


def test_preview_edit_file_shows_diff(sandbox):
    preview = preview_edit_file(str(sandbox), "a.txt", "hello", "goodbye")

    assert "-hello world" in preview
    assert "+goodbye world" in preview


def test_preview_edit_file_missing_old_text_returns_message_not_raise(sandbox):
    preview = preview_edit_file(str(sandbox), "a.txt", "nonexistent", "x")

    assert "not found" in preview


def test_preview_edit_file_ambiguous_returns_message_not_raise(sandbox):
    (sandbox / "dup.txt").write_text("foo foo\n")

    preview = preview_edit_file(str(sandbox), "dup.txt", "foo", "bar")

    assert "appears 2 times" in preview


# --- A file that is not UTF-8 is never edited ------------------------------------------------

CP1252 = b"caf\xe9 line1\nhello\n"


def _case_test_an_edit_never_rewrites_a_file_that_is_not_utf8(sandbox, call):
    (sandbox / "old.txt").write_bytes(CP1252)
    with pytest.raises(ToolError, match="not UTF-8 text"):
        call(str(sandbox))
    assert (sandbox / "old.txt").read_bytes() == CP1252


def test_an_edit_never_rewrites_a_file_that_is_not_utf8(sandbox):
    each_case(
        _case_test_an_edit_never_rewrites_a_file_that_is_not_utf8,
        "call",
        [
            lambda root: edit_file(root, "old.txt", "hello", "bye"),
            lambda root: fs.multi_edit(
                root, [{"path": "old.txt", "old_text": "hello", "new_text": "bye"}]
            ),
            lambda root: fs.replace_lines(root, "old.txt", 2, 2, "bye"),
        ],
        sandbox=sandbox,
    )


def test_an_edit_preview_says_a_file_is_not_utf8(sandbox):
    (sandbox / "old.txt").write_bytes(CP1252)
    assert "not UTF-8 text" in preview_edit_file(str(sandbox), "old.txt", "hello", "bye")
    assert "not UTF-8 text" in fs.preview_replace_lines(str(sandbox), "old.txt", 2, 2, "bye")
    assert "not UTF-8 text" in fs.preview_multi_edit(
        str(sandbox), [{"path": "old.txt", "old_text": "hello", "new_text": "bye"}]
    )
    assert "caf" in read_file(str(sandbox), "old.txt")  # reading still shows it


def test_an_edit_keeps_a_utf8_bom_and_line_endings(sandbox):
    original = "﻿café\r\nhello\r\n".encode("utf-8")
    (sandbox / "bom.txt").write_bytes(original)
    edit_file(str(sandbox), "bom.txt", "hello", "bye")
    assert (sandbox / "bom.txt").read_bytes() == "﻿café\r\nbye\r\n".encode("utf-8")


# --- Links: delete and move act on the link, never its target --------------------------------


def _file_link(target, link):
    try:
        os.symlink(target, link)
    except OSError:
        pytest.skip("this account cannot create symlinks (covered on Linux CI)")


def test_deleting_a_link_keeps_the_file_it_points_to(sandbox):
    _file_link(sandbox / "a.txt", sandbox / "latest.txt")
    assert "the file it points to stays" in fs.preview_delete_file(str(sandbox), "latest.txt")
    fs.delete_file(str(sandbox), "latest.txt")
    assert not os.path.lexists(sandbox / "latest.txt")
    assert (sandbox / "a.txt").read_text() == "hello world\n"


def test_a_dangling_link_can_be_deleted(sandbox):
    _file_link(sandbox / "gone.txt", sandbox / "dangling.txt")
    fs.delete_file(str(sandbox), "dangling.txt")
    assert not os.path.lexists(sandbox / "dangling.txt")


def test_moving_a_link_moves_the_link(sandbox):
    _file_link(sandbox / "a.txt", sandbox / "latest.txt")
    assert "Move" in fs.preview_move_file(str(sandbox), "latest.txt", "renamed.txt")
    fs.move_file(str(sandbox), "latest.txt", "renamed.txt")
    assert not os.path.lexists(sandbox / "latest.txt")
    assert os.path.islink(sandbox / "renamed.txt")
    assert (sandbox / "a.txt").read_text() == "hello world\n"


def test_a_link_into_a_refused_place_is_still_refused(sandbox):
    (sandbox / ".git").mkdir()
    (sandbox / ".git" / "config").write_text("x")
    _file_link(sandbox / ".git" / "config", sandbox / "cfg")
    with pytest.raises(ToolError, match="git internal"):
        fs.delete_file(str(sandbox), "cfg")
    assert os.path.lexists(sandbox / "cfg")


def test_a_link_in_a_refused_place_is_judged_by_its_own_place(sandbox):
    from minni_code.core.config import user_home_dir

    home = user_home_dir()
    home.mkdir(parents=True, exist_ok=True)
    assert "own home" in fs._link_place(os.path.realpath(home) + os.sep + "x.txt")
    assert fs._link_place(os.path.realpath(sandbox / "a.txt")) is None
    _file_link(sandbox / "a.txt", home / "x.txt")
    with pytest.raises(ToolError, match="own home"):
        fs.delete_file(str(sandbox), str(home / "x.txt"))
    assert os.path.lexists(home / "x.txt")


def test_a_link_to_minnicode_json_cannot_be_written(sandbox):
    (sandbox / ".minnicode.json").write_text("{}")
    _file_link(sandbox / ".minnicode.json", sandbox / "cfg.json")
    with pytest.raises(ToolError, match="MinniCode's own configuration"):
        write_file(str(sandbox), "cfg.json", '{"allowed_commands": ["*"]}')
    assert (sandbox / ".minnicode.json").read_text() == "{}"


# --- A rename that only changes case ---------------------------------------------------------


def test_a_rename_that_only_changes_case_is_allowed(sandbox):
    (sandbox / "readme.md").write_text("x")
    if not (sandbox / "README.md").exists():
        pytest.skip("this volume tells cases apart, so README.md is just a new name")
    assert "REFUSED" not in fs.preview_move_file(str(sandbox), "readme.md", "README.md")
    fs.move_file(str(sandbox), "readme.md", "README.md")
    assert [p.name for p in sandbox.iterdir() if p.name.lower() == "readme.md"] == ["README.md"]


def test_a_different_file_in_the_way_is_still_refused(sandbox):
    (sandbox / "b.txt").write_text("b")
    with pytest.raises(ToolError, match="already exists"):
        fs.move_file(str(sandbox), "a.txt", "b.txt")
    assert "REFUSED" in fs.preview_move_file(str(sandbox), "a.txt", "b.txt")


def test_a_secret_name_is_one_in_any_case_on_every_system(monkeypatch):
    monkeypatch.setattr(fs.sys, "platform", "linux")
    for name in ("serviceAccountKey.json", ".ENV", "Server.PEM", "ID_RSA", "a/Secrets.yaml"):
        assert fs.is_secret_path(name) and not fs.may_be_code(name), name
    assert not fs.is_secret_path(".Env.Example")
