import re

import pytest

from minni_code.tools import search
from minni_code.tools.search import search_files
from tests.cases import each_case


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


@pytest.fixture
def minified(tmp_path):
    (tmp_path / "static").mkdir()
    for n in range(4):
        line = "".join(f"function a{i}(b){{return b*{i}}};" for i in range(9000))
        line = line[: len(line) // 2] + "THE_TOTAL=1;" + line[len(line) // 2 :]
        (tmp_path / "static" / f"app{n}.js").write_text(line + "\nshort();\n")
    return str(tmp_path)


def _fits_and_shows_the_match(args, minified):
    found = search.search_files(minified, path="static", pattern="THE_TOTAL", **args)
    assert len(found) < 6_000 and found.count("THE_TOTAL=1;") == 4
    assert "[cut: this line has" in found


def test_a_long_line_is_cut_around_its_match(minified):
    """One search in minified files gave 1.4 million characters, more than any model reads."""
    rows = [{}, {"context": 2}, {"case_insensitive": True}]
    each_case(_fits_and_shows_the_match, "args", rows, minified=minified)
    few = search.search_files(minified, path="static/app1.js", pattern="THE_TOTAL")
    assert "THE_TOTAL=1;" in few and "short();" in few and len(few) < 1_500


def test_a_whole_result_is_capped_and_says_so(tmp_path):
    for n in range(20):
        (tmp_path / f"{n:02}.txt").write_text(("word " * 60 + "\n") * 100)
    found = search.search_files(str(tmp_path), pattern="word", max_results=5_000)
    assert len(found) < search.MAX_RESULT_CHARS + 200
    assert "[...capped at 20,000 characters, there is more: narrow the pattern" in found
    assert found.splitlines()[-2].endswith("word")  # whole lines only


def test_an_ordinary_line_is_shown_as_it_is(tmp_path):
    line = "x = " + "1 + " * 90 + "1"
    (tmp_path / "a.py").write_text(line + "\n")
    assert f"a.py:1: {line}" in search.search_files(str(tmp_path), pattern="x =")


def test_a_match_at_either_end_of_a_long_line_is_shown():
    line = "START" + "-" * 5_000 + "END"
    for word in ("START", "END"):
        assert word in search._cut(line, re.search(word, line)).split(" [cut")[0]


def test_a_cut_line_never_shows_half_a_key():
    """Half a key is not known as a key, so nothing hides it when the result goes on, as into a
    report. A key that is whole in the line stays as it is."""
    from minni_code.safety import redact

    key = "sk-" + "ant-" + "Ab3dE9fGh1" * 9
    word = "hunter" + "TwoHunterTwo" * 3
    token = "eyJ" + ".".join("hbGciOiJIUzI1NiJ9" * 20 for _ in range(3))
    rows = [
        (f'k="{key}";', key, "NEEDLE"),
        (f'{{"password": "{word}"}}', word, "NEEDLE"),
        (f"fetch('https://sam:{word}@example.com/x')", word, "NEEDLE"),
        (f'a.b="{token}"', token, "NEEDLE"),
        (f'a.b="{token}"', token, token[400:410]),  # the match is inside a key longer than the cut
    ]

    def case(held, secret, needle):
        whole = 0
        for gap in range(0, 420, 3):
            for text in (held + "z" * gap + ";NEEDLE;", ";NEEDLE;" + "z" * gap + held):
                line = "var a=1;" * 60 + text + "var b=2;" * 60
                shown = search._cut(line, re.search(re.escape(needle), line))
                left = redact.clean_output(shown)
                pieces = [secret[i : i + 10] for i in range(len(secret) - 9)]
                assert not any(p in left for p in pieces), (gap, shown)
                assert len(shown) < search.MAX_LINE_CHARS + 60 + len(redact.MARK)
                whole += secret in shown
        assert whole or len(secret) > search.MAX_LINE_CHARS

    each_case(case, "held, secret, needle", rows)
