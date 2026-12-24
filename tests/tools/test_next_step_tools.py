"""A tool result that comes back partial or empty says what to do next, so the model does not
guess and does not read the wrong folders and files."""

import pytest

from minni_code.tools import fs
from minni_code.tools.fs import ToolError


def _big(path, lines=900):
    path.write_text("".join(f"def f{i}():\n    return {i}\n\n" for i in range(lines // 3)))


def test_a_partial_read_of_a_big_file_points_to_the_outline(tmp_path):
    _big(tmp_path / "big.py")
    out = fs.read_file(str(tmp_path), "big.py", start_line=1, end_line=240)
    assert out.endswith(
        "(lines 1-240 of 900; to find the part you need, file_outline lists its functions and "
        "classes with line numbers and search_files finds a name)"
    )


def test_a_small_file_keeps_the_short_note(tmp_path):
    (tmp_path / "small.py").write_text("x = 1\n" * 50)
    out = fs.read_file(str(tmp_path), "small.py", start_line=1, end_line=10)
    assert out.endswith("(lines 1-10 of 50)")


def test_a_truncated_read_points_to_the_outline(tmp_path, monkeypatch):
    monkeypatch.setattr(fs, "MAX_READ_CHARS", 200)
    _big(tmp_path / "big.py")
    out = fs.read_file(str(tmp_path), "big.py")
    assert "file_outline lists its functions" in out and "truncated at 200 chars" in out


def _error(call) -> str:
    with pytest.raises(ToolError) as e:
        call()
    return str(e.value)


def test_a_missing_file_names_the_file_of_that_name_nearby(tmp_path):
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "TODO.md").write_text("- ship it\n")
    for call in (
        lambda: fs.read_file(str(tmp_path), "notes/todo.md"),
        lambda: fs.file_outline(str(tmp_path), "notes/todo.md"),
        lambda: fs.edit_file(str(tmp_path), "notes/todo.md", "a", "b"),
    ):
        text = _error(call)
        assert text.startswith("No such file: notes/todo.md. Files named 'todo.md' nearby: ")
        assert str(tmp_path / "docs" / "TODO.md") in text and "ask them" in text


def test_a_missing_file_with_nothing_nearby_says_glob(tmp_path):
    text = _error(lambda: fs.read_file(str(tmp_path), "nowhere.md"))
    assert "glob with part of its name finds it" in text


def test_a_folder_read_as_a_file_says_list_dir(tmp_path):
    (tmp_path / "src").mkdir()
    text = _error(lambda: fs.read_file(str(tmp_path), "src"))
    assert text == "src is a folder, not a file: list_dir shows what is in it."


def test_secrets_hidden_and_noise_are_never_offered(tmp_path):
    for p in (".git/config.md", "node_modules/x/config.md"):
        (tmp_path / p).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / p).write_text("x")
    (tmp_path / "keys").mkdir()
    (tmp_path / "keys" / ".env").write_text("SECRET=1")
    _, found = fs.find_files(str(tmp_path / "gone" / "config.md"))
    assert found == []
    _, found = fs.find_files(str(tmp_path / "gone" / ".env"))
    assert found == []


def test_a_search_too_big_stops_and_says_what_to_do(tmp_path, monkeypatch):
    from minni_code.tools import search

    for i in range(6):
        (tmp_path / f"d{i}").mkdir()
        (tmp_path / f"d{i}" / "a.py").write_text("x = 1\n")
    monkeypatch.setattr(search, "WALK_FOLDERS", 3)
    for out in (
        search.glob(str(tmp_path), "**/*.py"),
        search.search_files(str(tmp_path), pattern="x =", output="files"),
        search.repo_map(str(tmp_path)),
    ):
        assert "[stopped after searching 3 folders: this folder is too big" in out
        assert "ask the person where it is]" in out
    monkeypatch.setattr(search, "WALK_FOLDERS", 100)
    assert "stopped" not in search.glob(str(tmp_path), "**/*.py")


def test_a_search_stops_on_time_too(tmp_path, monkeypatch):
    from minni_code.tools import search

    (tmp_path / "d").mkdir()
    monkeypatch.setattr(search, "WALK_SECONDS", -1)
    assert "[stopped after searching 0 folders" in search.glob(str(tmp_path), "*.py")
