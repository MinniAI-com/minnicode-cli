"""glob, the grep options on search_files, and repo_map."""

import os
import time

import pytest

from minni_code.tools import EXECUTORS, search
from minni_code.tools.fs import ToolError
from minni_code.tools.schemas import DANGER_CLASS, TOOL_SCHEMAS


@pytest.fixture
def project(tmp_path):
    files = {
        "src/app.py": (
            "import os\n\nclass App:\n    def run(self):\n        return 1\n\n\n"
            "def main():\n    App().run()\n"
        ),
        "src/util/helpers.py": (
            "def add(a, b):\n    return a + b\n\n\ndef Sub(a, b):\n    return a - b\n"
        ),
        "src/web/index.ts": "export function render() {}\nexport class View {}\n",
        "tests/test_app.py": "from src.app import main\n\ndef test_main():\n    main()\n",
        "README.md": "# demo\nTODO: write docs\n",
        ".env": "SECRET=1\n",
        "node_modules/pkg/index.js": "function hidden() {}\n",
    }
    for rel, text in files.items():
        p = tmp_path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    old = time.time() - 1000
    for rel in files:
        os.utime(tmp_path / rel, (old, old))
    os.utime(tmp_path / "src/util/helpers.py", None)  # the most recently edited file
    return tmp_path


def test_new_tools_are_registered_safe_and_described():
    names = {t["function"]["name"] for t in TOOL_SCHEMAS}
    for name in ("glob", "repo_map"):
        assert name in names and name in EXECUTORS and DANGER_CLASS[name] == "safe"


# --- glob ---


def test_glob_with_double_star_and_newest_first(project):
    out = search.glob(str(project), "src/**/*.py").splitlines()
    assert out == ["src/util/helpers.py", "src/app.py"]


def test_glob_without_a_slash_matches_at_any_depth_and_skips_noise(project):
    out = search.glob(str(project), "*.py")
    assert "tests/test_app.py" in out and "src/app.py" in out
    assert "node_modules" not in search.glob(str(project), "*.js")


def test_glob_relative_to_a_folder(project):
    assert search.glob(str(project), "*.ts", path="src/web") == "src/web/index.ts"


def test_glob_needs_a_pattern_and_stays_in_the_root(project):
    with pytest.raises(ToolError):
        search.glob(str(project), "  ")
    if os.name == "nt":
        with pytest.raises(ToolError, match="system or program folder"):
            search.glob(str(project), "*.py", path=os.environ["WINDIR"])


# --- grep options ---


def test_case_insensitive_search(project):
    assert search.search_files(str(project), pattern="todo") == "(no matches)"
    out = search.search_files(str(project), pattern="todo", case_insensitive=True, context=0)
    assert out == "README.md:2: TODO: write docs"


def test_a_search_with_few_matches_shows_the_lines_after_each(tmp_path):
    # Rig, free Nemotron: a search for a definition was followed by a read of
    # the lines under it, two model calls where one does; the model never set `context`.
    body = ["import os", "", "def target(x):"] + [f"    step{n} = x + {n}" for n in range(40)]
    (tmp_path / "mod.py").write_text("\n".join(body) + "\n", encoding="utf-8")
    out = search.search_files(str(tmp_path), pattern="def target")
    assert out.startswith("(1 match: the lines after each are shown; read_file for more)")
    assert "mod.py:3: def target(x):" in out
    assert "mod.py-1- import os" in out  # FEW_HITS_BEFORE lines before
    assert f"mod.py-{3 + search.FEW_HITS_AFTER}- " in out
    assert f"mod.py-{4 + search.FEW_HITS_AFTER}- " not in out


def test_many_matches_or_an_explicit_context_keep_the_plain_list(tmp_path):
    (tmp_path / "a.py").write_text("x = 1\n" * 5, encoding="utf-8")
    out = search.search_files(str(tmp_path), pattern="x = 1")
    assert out.splitlines()[0] == "a.py:1: x = 1" and len(out.splitlines()) == 5
    (tmp_path / "b.py").write_text("def f():\n    pass\n", encoding="utf-8")
    assert search.search_files(str(tmp_path), pattern="def f", context=0) == "b.py:1: def f():"


def test_context_lines_are_marked_like_grep(project):
    out = search.search_files(str(project), glob="app.py", pattern="class App", context=1)
    assert out.splitlines() == [
        "src/app.py-2- ",
        "src/app.py:3: class App:",
        "src/app.py-4-     def run(self):",
    ]


def test_files_and_count_output_modes(project):
    files = search.search_files(str(project), glob="*.py", pattern="def ", output="files")
    assert set(files.splitlines()) == {"src/app.py", "src/util/helpers.py", "tests/test_app.py"}
    counts = search.search_files(str(project), glob="*.py", pattern="def ", output="count")
    assert "src/util/helpers.py: 2" in counts.splitlines()


def test_bad_regex_and_bad_mode_are_clear_tool_errors(project):
    with pytest.raises(ToolError, match="Invalid regex"):
        search.search_files(str(project), pattern="(")
    with pytest.raises(ToolError, match="output must be"):
        search.search_files(str(project), pattern="x", output="everything")


def test_secrets_are_still_never_grepped(project):
    assert search.search_files(str(project), pattern="SECRET") == "(no matches)"


# --- repo_map ---


def test_repo_map_lists_symbols_newest_first(project):
    lines = search.repo_map(str(project)).splitlines()
    assert lines[0] == "src/util/helpers.py (6 lines): add(), Sub()"
    assert "src/app.py (9 lines): class App, main()" in lines
    assert "src/web/index.ts (2 lines): function render, class View" in lines
    assert not any("node_modules" in line or ".env" in line or "README" in line for line in lines)


def test_repo_map_respects_its_size_cap(project):
    for n in range(80):
        (project / f"mod{n}.py").write_text(f"def f{n}():\n    pass\n", encoding="utf-8")
    out = search.repo_map(str(project), max_chars=500)
    assert len(out) < 700
    assert "more files" in out.splitlines()[-1]


def test_repo_map_skips_python_that_does_not_parse(project):
    (project / "broken.py").write_text("def (:\n", encoding="utf-8")
    assert "broken.py (1 lines)" in search.repo_map(str(project))


def test_search_never_walks_into_a_refused_folder(tmp_path, monkeypatch):
    """_resolve judges only the start; a search from the home folder used to return what was
    inside .aws/."""
    home = tmp_path / "home"
    (home / ".aws").mkdir(parents=True)
    (home / ".aws" / "credentials").write_text("aws_secret=CANARY\n", encoding="utf-8")
    (home / "notes.txt").write_text("CANARY in a normal file\n", encoding="utf-8")
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("HOME", str(home))
    root = str(tmp_path / "proj")
    os.makedirs(root)
    out = search.search_files(root, pattern="CANARY", path=str(home))
    assert "notes.txt" in out and "aws_secret" not in out and ".aws" not in out
    assert ".aws" not in search.glob(root, "**/*", path=str(home))


def test_a_file_named_as_the_path_is_searched_on_its_own(project):
    # qwen2.5-coder 7b called search_files(path="app.py") and read "No such directory" as
    # "the file is not there".
    out = search.search_files(str(project), pattern="def add", path="src/util/helpers.py")
    assert "helpers.py" in out and "def add" in out and "app.py" not in out
    with pytest.raises(ToolError, match="No such directory"):
        search.search_files(str(project), pattern="x", path="src/missing.py")
    # A secrets file named directly is still never grepped into the conversation.
    assert search.search_files(str(project), pattern="SECRET", path=".env") == "(no matches)"
