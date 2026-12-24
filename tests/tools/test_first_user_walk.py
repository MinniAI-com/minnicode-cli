"""Dead ends found by a first-time-user walk (CLI and Desktop, Claude Haiku through the user's
own Claude login, sealed MINNI_CODE_HOME). One test per fix."""

# The walk's tests are split by what each one protects; the rest:
#  tests/cli/test_first_user_walk.py, tests/memory/test_first_user_walk.py

from minni_code.tools import shell

PYTEST_THEN_APP = "....  [100%]\n4 passed in 0.03s\n5\n"


def test_chained_pytest_command_keeps_the_other_commands_output(tmp_path, monkeypatch):
    # Walk step: "make a small Python app ... and run the test". Haiku ran
    # `python -m pytest -q && python app.py 2 3`; the pytest condensation kept only
    # "4 passed", so the app's "5" never reached the model and it told the user to run it
    # themselves.
    monkeypatch.setattr(
        shell, "_run_process", lambda command, cwd, timeout: (0, PYTEST_THEN_APP, "done")
    )
    out = shell.run_shell(str(tmp_path), "python -m pytest -q && python app.py 2 3")
    assert out.splitlines()[0] == "exit code: 0"
    assert "4 passed in 0.03s" in out
    assert out.rstrip().endswith("5")


def test_a_plain_pytest_command_is_still_condensed(tmp_path, monkeypatch):
    monkeypatch.setattr(
        shell, "_run_process", lambda command, cwd, timeout: (0, PYTEST_THEN_APP, "done")
    )
    out = shell.run_shell(str(tmp_path), "python -m pytest -q")
    assert out == "exit code: 0\n4 passed in 0.03s"
