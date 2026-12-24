"""The harness audit fixes: run_tests offered only with a test command, pytest
through run_shell condensed, /review sees new files, /remember kind with a colon, the cost
script's call count, removed provider keys dropped from the user config."""

# The audit's tests are split by what each one protects; the rest:
#  tests/cli/test_harness_audit.py, tests/core/test_harness_audit.py,
#  tests/engine/test_harness_audit.py, tests/memory/test_harness_audit.py,
#  tests/repo/test_harness_audit.py, tests/support/test_harness_audit.py

from minni_code.tools import shell

PYTEST_VERBOSE = (
    "============================= test session starts =============================\n"
    "platform win32 -- Python 3.13.0, pytest-8.3.0\n"
    "collected 3 items\n\n"
    "test_x.py::test_a PASSED                                                 [ 33%]\n"
    "test_x.py::test_b PASSED                                                 [ 66%]\n"
    "test_x.py::test_c FAILED                                                 [100%]\n\n"
    "=================================== FAILURES ===================================\n"
    "___________________________________ test_c ____________________________________\n\n"
    "    def test_c():\n"
    ">       assert 1 == 2\n"
    "E       assert 1 == 2\n\n"
    "test_x.py:9: AssertionError\n"
    "=========================== short test summary info ===========================\n"
    "FAILED test_x.py::test_c - assert 1 == 2\n"
    "========================= 1 failed, 2 passed in 0.03s =========================\n"
)


# --- pytest through run_shell is condensed ------------------------------------------------


def test_run_shell_pytest_output_is_summarized(tmp_path, monkeypatch):
    monkeypatch.setattr(
        shell, "_run_process", lambda command, cwd, timeout: (1, PYTEST_VERBOSE, "done")
    )
    out = shell.run_shell(str(tmp_path), "python -m pytest test_x.py -v")
    first_two = "\n".join(out.splitlines()[:2])
    assert first_two.startswith("exit code: 1\n") and "1 failed, 2 passed in 0.03s" in first_two
    assert "FAILED test_x.py::test_c" in out
    assert "E       assert 1 == 2" in out
    assert "test session starts" not in out
    assert "test_a PASSED" not in out


def test_run_shell_other_commands_keep_their_output(tmp_path, monkeypatch):
    monkeypatch.setattr(
        shell, "_run_process", lambda command, cwd, timeout: (0, "hello\nworld\n", "done")
    )
    assert shell.run_shell(str(tmp_path), "echo hello") == "exit code: 0\nhello\nworld"


def test_is_pytest_command_shapes():
    assert shell._is_pytest_command("pytest -q")
    assert shell._is_pytest_command("python -m pytest test_x.py -v")
    assert shell._is_pytest_command(".venv/Scripts/python -m pytest")
    assert not shell._is_pytest_command("python app.py")
    assert not shell._is_pytest_command("npm test")
