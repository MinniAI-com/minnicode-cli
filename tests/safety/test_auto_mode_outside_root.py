"""safety.leaves_root and careful_mode_asks: a call that reaches outside the working root, a
publish, inline code. Auto mode runs them unasked and asks only for a PR or a merge."""

import io
import os
import sys

import pytest
from rich.console import Console

from minni_code.cli.input import set_active_reader
from minni_code.safety import AutoApprove, confirm_action, leaves_root
from tests.cases import each_case


@pytest.fixture(autouse=True)
def _no_active_reader():
    set_active_reader(None)
    yield
    set_active_reader(None)


def _console(answers=()):
    buf = io.StringIO()
    console = Console(file=buf, force_terminal=False, width=120)
    it = iter(answers)
    console.input = lambda prompt="", **k: (buf.write(str(prompt)), next(it))[1]
    return console, buf


INSIDE_CALLS = [
    ("write_file", {"path": "a.txt"}),
    ("edit_file", {"path": "src/x.py"}),
    ("move_file", {"path": "a.txt", "new_path": "b/a.txt"}),
    ("multi_edit", {"edits": [{"path": "a.py"}, {"path": "src/b.py"}]}),
    ("run_shell", {"command": "pytest -q"}),
    ("run_shell", {"command": "python -m pytest tests/test_x.py::test_a -q"}),
    ("run_shell", {"command": "git log main..HEAD --oneline"}),
    ("run_shell", {"command": "git diff HEAD~1"}),
    ("run_shell", {"command": "cd src && pytest"}),
    ("run_shell", {"command": "pip install pillow"}),
    ("run_shell", {"command": "npm test 2>&1"}),
    ("run_shell", {"command": "echo done: 50%"}),
    ("run_shell", {"command": "pytest", "cwd": "src"}),
    ("fetch_url", {"url": "https://example.com/a/b"}),
    ("git_commit", {"message": "fix ../x and ~/y in the text"}),
]


def _case_test_calls_inside_the_root_stay_unasked(tmp_path, tool, args):
    assert leaves_root(str(tmp_path), tool, args) is False


def test_calls_inside_the_root_stay_unasked(tmp_path):
    each_case(
        _case_test_calls_inside_the_root_stay_unasked,
        "tool, args",
        INSIDE_CALLS,
        tmp_path=tmp_path,
        autouse=("_no_active_reader",),
    )


def _outside_calls(tmp_path):
    outside = str(tmp_path.parent / "elsewhere" / "x.txt")
    return [
        ("write_file", {"path": outside}),
        ("write_file", {"path": "../x.txt"}),
        ("delete_file", {"path": "~/Documents/notes.txt"}),
        ("move_file", {"path": "a.txt", "new_path": "../a.txt"}),
        ("multi_edit", {"edits": [{"path": "a.py"}, {"path": outside}]}),
        ("run_shell", {"command": "dir", "cwd": ".."}),
        ("run_shell", {"command": f"type {outside}"}),
        ("run_shell", {"command": "rm -rf ../other"}),
        ("run_shell", {"command": "cd .. && dir"}),
        ("run_shell", {"command": "rm -rf ~/Documents"}),
        ("run_shell", {"command": "dir %USERPROFILE%"}),
        ("run_shell", {"command": "echo $HOME"}),
        ("run_shell", {"command": "cd"}),
        ("run_shell", {"command": "D:"}),
    ]


def test_calls_outside_the_root_are_flagged(tmp_path):
    for tool, args in _outside_calls(tmp_path):
        assert leaves_root(str(tmp_path), tool, args) is True, (tool, args)


def test_absolute_path_inside_the_root_is_not_flagged(tmp_path):
    inside = os.path.join(str(tmp_path), "src", "main.py")
    assert leaves_root(str(tmp_path), "write_file", {"path": inside}) is False
    assert leaves_root(str(tmp_path), "run_shell", {"command": f'type "{inside}"'}) is False


def test_the_program_itself_may_live_outside_the_root(tmp_path):
    command = f'"{sys.executable}" -c "print(1)"'
    assert leaves_root(str(tmp_path), "run_shell", {"command": command}) is False


def test_auto_mode_runs_a_delete_outside_the_root_unasked(tmp_path):
    console, buf = _console()
    auto = AutoApprove(auto_mode=True, root=str(tmp_path))
    args = {"path": str(tmp_path.parent / "x.txt")}
    assert confirm_action(console, "delete_file", args, "", auto) is True
    assert "Do you want to" not in buf.getvalue()


def test_auto_mode_runs_a_command_outside_the_root_unasked(tmp_path):
    console, buf = _console()
    auto = AutoApprove(auto_mode=True, root=str(tmp_path))
    assert confirm_action(console, "run_shell", {"command": "cd .. && dir"}, "", auto) is True
    assert "Do you want to" not in buf.getvalue()


def test_auto_mode_still_runs_calls_inside_the_root_unasked(tmp_path):
    console, buf = _console()  # no answers: a prompt would raise StopIteration
    auto = AutoApprove(auto_mode=True, root=str(tmp_path))
    assert confirm_action(console, "delete_file", {"path": "a.txt"}, "", auto) is True
    assert confirm_action(console, "run_shell", {"command": "pytest -q"}, "", auto) is True
    assert "Do you want to" not in buf.getvalue()


# --- publishes and inline code -------------------------------

from minni_code.safety import auto_mode_asks, careful_mode_asks  # noqa: E402


def _case_test_careful_mode_names_a_publish_through_the_shell(tmp_path, command):
    why = careful_mode_asks(str(tmp_path), "run_shell", {"command": command})
    assert why and "publishes" in why


def test_careful_mode_names_a_publish_through_the_shell(tmp_path):
    each_case(
        _case_test_careful_mode_names_a_publish_through_the_shell,
        "command",
        [
            "git push",
            "git push origin feature/x",
            "git -C sub push --force",
            "gh pr create --fill",
            "gh pr merge 12 --merge",
            "gh release create v1.0",
            "npm publish",
            "uv publish",
            "twine upload dist/*",
            "docker push me/app",
            "pytest -q && git push",
        ],
        tmp_path=tmp_path,
        autouse=("_no_active_reader",),
    )


def _case_test_careful_mode_names_inline_interpreter_code(tmp_path, command):
    why = careful_mode_asks(str(tmp_path), "run_shell", {"command": command})
    assert why and "inline code" in why


def test_careful_mode_names_inline_interpreter_code(tmp_path):
    each_case(
        _case_test_careful_mode_names_inline_interpreter_code,
        "command",
        [
            pytest.param(
                "python -c \"import os; open(os.environ['USERPROFILE'] + '/x', 'w')\"",
                marks=pytest.mark.skipif(
                    os.name != "nt", reason="a Windows path spelling"
                ),  # elsewhere '/x' reads as a path outside the root, which also asks
            ),
            'python3 -c "print(1)"',
            "node -e \"require('fs').writeFileSync('x', '')\"",
            "perl -e 'print 1'",
            'powershell -Command "Remove-Item x"',
            'pwsh -c "Get-ChildItem"',
        ],
        tmp_path=tmp_path,
        autouse=("_no_active_reader",),
    )


def _case_test_ordinary_commands_still_run_unasked_in_auto_mode(tmp_path, command):
    assert auto_mode_asks(str(tmp_path), "run_shell", {"command": command}) is None


def test_ordinary_commands_still_run_unasked_in_auto_mode(tmp_path):
    each_case(
        _case_test_ordinary_commands_still_run_unasked_in_auto_mode,
        "command",
        [
            "pytest -q",
            "python app.py",
            "python -m pytest tests/test_x.py",
            "node server.js",
            "git status",
            "git log --oneline -5",
            "git commit -m 'fix'",
            "gh pr view 12",
            "npm test",
            "npm run build",
        ],
        tmp_path=tmp_path,
        autouse=("_no_active_reader",),
    )


def test_auto_mode_runs_git_push_but_asks_for_a_merge(tmp_path):
    console, buf = _console(["n"])
    auto = AutoApprove(auto_mode=True, root=str(tmp_path))
    assert confirm_action(console, "run_shell", {"command": "git push"}, "", auto) is True
    assert confirm_action(console, "run_shell", {"command": "gh pr merge 3"}, "", auto) is False
    assert "auto mode asks: a pull request or a merge" in buf.getvalue()
