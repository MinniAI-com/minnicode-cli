"""A live walk of the dev terminal: what the screen showed that it should not. Each test names
its item."""

# The walk's tests are split by what each one protects; the rest:
#  tests/cli/test_terminal_walk.py, tests/engine/test_terminal_walk.py,
#  tests/llm/test_terminal_walk.py, tests/memory/test_terminal_walk.py

# --- 20, 23: a background process that ended, and what its pid is ---------------------------


def test_stopping_an_ended_background_process_says_it_ended(monkeypatch):
    from minni_code.tools import shell

    class Done:
        returncode = 0

        def poll(self):
            return 0

    monkeypatch.setattr(shell, "_BACKGROUND", {1932: {"proc": Done(), "command": "python g.py"}})
    monkeypatch.setattr(shell, "_ENDED", {})
    monkeypatch.setattr(shell, "_forget_if_done", lambda proc: None)
    out = shell.stop_background(".", 1932)
    assert "has already ended (exit code 0)" in out and "not a background process" not in out


def test_the_background_result_says_the_pid_is_its_shell():
    import inspect

    from minni_code.tools import shell

    source = inspect.getsource(shell)
    assert "the shell that runs it" in source and "stop_background with no pid lists" in source
