"""The repo keeps its shape: the package's top holds only its entry points and folders, every
test is in the folder of the thing it protects, every script is in the folder of its job, and
nothing is left at an old path.

A new folder is added to the set here in the same change."""

import pathlib
import re

ROOT = pathlib.Path(__file__).resolve().parents[2]
PACKAGE = ROOT / "src" / "minni_code"

# The package's top: the entry points, what may be plugged in, and one old path kept on
# purpose until a release after 0.22 (an installed 0.21.0 runs it by that name).
TOP_FILES = {
    "__init__.py",
    "__main__.py",
    "extensions.py",
    "winicon.py",
    "THIRD_PARTY_NOTICES.txt",
}
PACKAGE_FOLDERS = set(
    "core safety tools memory custom mcp workspace llm engine cli account support "
    "install _generated help assets".split()
)
OPEN_TEST_FOLDERS = {"repo", "scenarios", "fixtures", "integration"}
TEST_FOLDERS = (PACKAGE_FOLDERS - {"_generated", "assets"}) | OPEN_TEST_FOLDERS
TEST_HELPERS = {
    "__init__.py",
    "conftest.py",
    "cases.py",
    "child_env.py",
    "waits.py",
    "fake_keys.py",
    "gateways.py",
    "slow_rules.py",
    "slow_tests.txt",
}
SCRIPT_FOLDERS = {"render", "measure"}


def _names(folder: pathlib.Path) -> set:
    skip = ("__pycache__", ".pytest_cache", ".ruff_cache")
    return {p.name for p in folder.iterdir() if p.name not in skip and not p.name.endswith(".pyc")}


def _tracked_py(folder: pathlib.Path) -> list:
    return [p for p in folder.rglob("*.py") if "__pycache__" not in p.parts]


def test_the_package_top_holds_only_the_entry_points():
    names = _names(PACKAGE)
    files = {n for n in names if (PACKAGE / n).is_file()}
    assert files - {"_release.py"} == TOP_FILES
    assert {n for n in names if (PACKAGE / n).is_dir()} == PACKAGE_FOLDERS


def test_no_module_is_left_at_an_old_path():
    assert not (ROOT / "minni_code").exists() or _tracked_py(ROOT / "minni_code") == []
    for old in ("installer", "Interfaces", "docs/records", "MinniCode.ico", "RELEASE_TAG"):
        assert not (ROOT / old).exists(), old


def test_every_test_is_in_the_folder_of_what_it_protects():
    names = _names(ROOT / "tests")
    assert {n for n in names if n.startswith("test_")} == set()
    folders = {n for n in names if (ROOT / "tests" / n).is_dir()}
    assert folders == TEST_FOLDERS
    assert {n for n in names if (ROOT / "tests" / n).is_file()} == TEST_HELPERS
    for folder in TEST_FOLDERS - {"scenarios", "fixtures", "integration"}:
        assert (ROOT / "tests" / folder / "__init__.py").is_file(), folder


def test_every_script_is_in_the_folder_of_its_job():
    names = _names(ROOT / "scripts")
    assert {n for n in names if (ROOT / "scripts" / n).is_file()} == {"quick_tests.py"}
    assert {n for n in names if (ROOT / "scripts" / n).is_dir()} == SCRIPT_FOLDERS


def test_the_contributors_map_names_every_folder():
    """CONTRIBUTING.md, Where things are: each folder of the package and of tests/ has its line."""
    text = (ROOT / "CONTRIBUTING.md").read_text(encoding="utf-8")
    listed = set(re.findall(r"^\| `(\w+)/` \| ", text, re.M))
    assert listed == PACKAGE_FOLDERS | OPEN_TEST_FOLDERS


def test_no_test_file_is_named_for_a_day():
    """A walk's tests live in the folders of what they protect, under the walk's name; the day
    is in the file's first lines. A new walk's file is split the same way, not dated."""
    dated = sorted(
        p.relative_to(ROOT).as_posix()
        for p in (ROOT / "tests").rglob("test_*.py")
        if re.search(r"_20\d\d_\d\d_\d\d\.py$", p.name)
    )
    assert not dated, dated


def test_the_open_source_files_are_there_and_name_no_email():
    """What a public repo needs at its top: a security report goes through
    GitHub's private form, a conduct report through GitHub's "Report content". Neither file
    names an email address, and every issue template sends security reports to SECURITY.md."""
    for name in ("SECURITY.md", "CODE_OF_CONDUCT.md", ".editorconfig"):
        assert (ROOT / name).is_file(), name
    templates = ROOT / ".github" / "ISSUE_TEMPLATE"
    assert {p.name for p in templates.iterdir()} == {
        "bug_report.yml",
        "feature_request.yml",
        "question.yml",
        "config.yml",
    }
    for name in ("SECURITY.md", "CODE_OF_CONDUCT.md"):
        text = (ROOT / name).read_text(encoding="utf-8")
        assert not re.search(r"[\w.+-]+@[\w-]+\.[\w.]+", text), name
        assert "INSERT" not in text, name
    assert "security/advisories/new" in (ROOT / "SECURITY.md").read_text(encoding="utf-8")
    assert "version 2.1" in (ROOT / "CODE_OF_CONDUCT.md").read_text(encoding="utf-8")
    assert "security/advisories/new" in (templates / "config.yml").read_text(encoding="utf-8")
    for name in ("bug_report.yml", "feature_request.yml", "question.yml"):
        text = (templates / name).read_text(encoding="utf-8")
        assert "SECURITY.md" in text, name
        # GitHub sorts a new issue by its form: with no label, nobody sees which kind it is.
        assert re.search(r'^labels: \["(bug|enhancement|question)"\]$', text, re.M), name


def test_editorconfig_says_what_the_formatters_say():
    """.editorconfig sets no style of its own: the line length is black's, the line ending is
    .gitattributes'."""
    text = (ROOT / ".editorconfig").read_text(encoding="utf-8")
    project = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    lengths = re.findall(r"^line-length = (\d+)$", project, re.M)
    assert len(lengths) == 2 and len(set(lengths)) == 1  # ruff's and black's
    black = int(lengths[0])
    assert text.count(f"max_line_length = {black}") == 2
    assert "end_of_line = lf" in text
    assert "* text=auto eol=lf" in (ROOT / ".gitattributes").read_text(encoding="utf-8")
