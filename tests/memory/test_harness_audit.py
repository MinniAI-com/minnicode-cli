"""The harness audit fixes: run_tests offered only with a test command, pytest
through run_shell condensed, /review sees new files, /remember kind with a colon, the cost
script's call count, removed provider keys dropped from the user config."""

# The audit's tests are split by what each one protects; the rest:
#  tests/cli/test_harness_audit.py, tests/core/test_harness_audit.py,
#  tests/engine/test_harness_audit.py, tests/repo/test_harness_audit.py,
#  tests/support/test_harness_audit.py, tests/tools/test_harness_audit.py

from minni_code.core.config import Config
from minni_code.memory import loader


def _cfg(root, **kw) -> Config:
    base = dict(
        provider="nvidia",
        model=None,
        root=str(root),
        user_memory_path=str(root / "no-user-memory.md"),
    )
    base.update(kw)
    return Config(**base)


# --- run_tests only with a test command -------------------------------------------------


def test_environment_says_run_tests_is_missing_without_a_test_command(tmp_path):
    block = loader.environment_block(_cfg(tmp_path))
    assert "no run_tests tool, use run_shell" in block
    block = loader.environment_block(_cfg(tmp_path, test_command="pytest -q"))
    assert "tests: pytest -q" in block
