"""What a saved command rule covers, and where (safety/saved_rules.py)."""

import io

from rich.console import Console

from minni_code.safety import AutoApprove, confirm_action, suggest_rule
from minni_code.tools import testing
from tests.cases import each_case


def _case_covered(tmp_path, rule, command, covered):
    (tmp_path / "src").mkdir(exist_ok=True)
    auto = AutoApprove(commands=[rule], root=str(tmp_path))
    assert auto.command_allowed(command) is covered
    testing.configure(None, [rule])
    try:
        assert testing._command_permitted(command, str(tmp_path)) is covered
    finally:
        testing.configure(None, [])


def test_an_option_not_on_the_short_list_asks(tmp_path):
    each_case(
        _case_covered,
        "rule, command, covered",
        [
            # Everyday work keeps running.
            ("git status", "git status -sb", True),
            ("git diff", "git diff --stat src", True),
            ("git log", "git log --oneline -5", True),
            ("git grep", "git grep -n WORD", True),
            ("git grep", "git grep -n 'end$' -- src", True),
            ("git commit", 'git commit -m "a message"', True),
            ("git push", "git push -u origin feature", True),
            ("find", "find . -name '*.py' -type f", True),
            ("pytest", "pytest -q -k word src/test_a.py::test_b", True),
            ("python -m pytest", "python -m pytest -x --tb=short", True),
            (".venv/bin/python -m pytest", ".venv/bin/python -m pytest -q", True),
            ("uv run pytest", "uv run pytest -q", True),
            ("npm run lint", "npm run lint src", True),
            ("make test", "make test -j4", True),
            ("cargo test", "cargo test name --release", True),
            # An option that is not known, however it is spelled.
            ("git grep", "git grep -Oprogram WORD", False),
            ("git grep", "git grep {-Oprogram,WORD}", False),
            ("git grep", "git grep \"\"$'-Oprogram' WORD", False),
            ("git grep", "git grep \\-Oprogram WORD", False),
            ("git fetch", "git fetch --upload-pack=program .", False),
            ("git fetch", "git fetch origin +main:main", False),
            ("git log", "git log --output=file", False),
            ("git diff", "git diff --outp=file", False),
            ("find", "find . -name a -exec program {} +", False),
            ("find", "find . -delete", False),
            ("pytest", "pytest -p plugin", False),
            ("pytest", "pytest @arguments", False),
            ("npm test", "npm test -- --config=x", False),
            # A program not on the list: word for word only.
            ("sed", "sed -n 1p file", False),
            ("curl", "curl https://example.com -o file", False),
            ("git clone", "git clone https://example.com/a", False),
            ("git config", "git config core.pager program", False),
            ("git", "git status", False),
            ("npm run", "npm run deploy", False),
            ("make test", "make test deploy", False),
            ("sed -n 1p file", "sed -n 1p file", True),
        ],
        tmp_path=tmp_path,
    )


def test_a_file_named_like_an_option_asks(tmp_path):
    auto = AutoApprove(commands=["git grep"], root=str(tmp_path))
    assert auto.command_allowed("git grep WORD *")
    (tmp_path / "-Oprogram").write_text("", encoding="utf-8")
    assert not auto.command_allowed("git grep WORD *")


def test_the_rule_offered_always_covers_its_command():
    for command in ("sed -n 1p file", "npm test -- --watch", "git -C src status", "git --version"):
        assert suggest_rule(command) == command


def test_a_rule_counts_only_in_its_own_folder(tmp_path):
    (tmp_path / "vendor").mkdir()
    saved = []
    auto = AutoApprove(
        commands=["make test"], root=str(tmp_path), save_rule=saved.append, non_interactive=True
    )
    quiet = Console(file=io.StringIO())

    def runs(**args):
        return confirm_action(quiet, "run_shell", {"command": "make test", **args}, "", auto)

    assert runs() and runs(cwd=".") and runs(cwd=str(tmp_path))
    assert not runs(cwd="vendor") and not runs(cwd=str(tmp_path.parent))
    for command in ("make -C vendor test", "make test -C vendor", "make test -f vendor/Makefile"):
        assert not runs(command=command)
    auto.commands = ["npm test"]
    assert runs(command="npm test") and not runs(command="npm test --prefix vendor")
    # Nor is a rule offered for a command that runs elsewhere.
    auto.non_interactive = False
    quiet.input = lambda *a, **k: "s"
    assert not runs(cwd="vendor") and saved == []
