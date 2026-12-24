import pytest

from minni_code.tools.search import search_files


@pytest.fixture
def project(tmp_path):
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "main.py").write_text("def foo():\n    return 1\n")
    (tmp_path / "src" / "util.py").write_text("def bar():\n    return 2\n")
    (tmp_path / "README.md").write_text("# hi\n")
    (tmp_path / ".git").mkdir()
    (tmp_path / ".git" / "config").write_text("should not be searched\n")
    return tmp_path


def test_lists_files_by_glob(project):
    result = search_files(str(project), glob="*.py")

    assert "src/main.py" in result
    assert "src/util.py" in result
    assert "README.md" not in result


def test_lists_all_files_by_default(project):
    result = search_files(str(project))

    assert "README.md" in result
    assert "src/main.py" in result


def test_skips_dotgit_directory(project):
    result = search_files(str(project))

    assert ".git" not in result


def test_grep_content(project):
    result = search_files(str(project), glob="*.py", pattern="def foo")

    assert "src/main.py:1:" in result
    assert "src/util.py" not in result


def test_grep_no_matches_returns_placeholder(project):
    result = search_files(str(project), pattern="nonexistent_xyz")

    assert result == "(no matches)"


def test_grep_respects_max_results(project):
    for i in range(5):
        (project / f"f{i}.py").write_text("target\n")

    result = search_files(str(project), glob="*.py", pattern="target", max_results=2)

    assert "capped at 2 results" in result


def test_missing_directory_raises(project):
    from minni_code.tools.fs import ToolError

    with pytest.raises(ToolError):
        search_files(str(project), path="nonexistent")


def test_a_pattern_that_is_a_file_name_points_at_the_file(project):
    # "fix calc.py": the model grepped contents for the name, then listed the folder
    # in a live run. The empty result now names the file.
    result = search_files(str(project), pattern=r"main\.py")

    assert result.startswith("(no matches in file contents)")
    assert "src/main.py" in result
    assert "read_file" in result


def test_a_pattern_found_in_contents_is_not_turned_into_a_name_hint(project):
    (project / "notes.txt").write_text("see main.py\n")

    result = search_files(str(project), pattern=r"main\.py", context=0)  # the plain list

    assert result == "notes.txt:1: see main.py"
    assert "name" not in search_files(str(project), pattern=r"main\.py")  # with lines, no hint


def test_no_name_and_no_contents_is_still_no_matches(project):
    assert search_files(str(project), pattern=r"nothing\.py") == "(no matches)"


def test_a_secret_file_is_never_named(project):
    (project / ".env").write_text("KEY=1\n")

    assert search_files(str(project), pattern=r"\.env") == "(no matches)"
