"""Harness audit fixes: run_tests offered only with a test command, pytest
through run_shell condensed, /review sees new files, /remember kind with a colon, the cost
script's call count, removed provider keys dropped from the user config."""

# The audit's tests are split by what each one protects; the rest:
#  tests/cli/test_harness_audit.py, tests/engine/test_harness_audit.py,
#  tests/memory/test_harness_audit.py, tests/repo/test_harness_audit.py,
#  tests/support/test_harness_audit.py, tests/tools/test_harness_audit.py

import json

from minni_code.core import config

# --- removed provider keys leave the user config ----------------------------------------------


def test_merge_user_config_drops_removed_keys(tmp_path):
    path = tmp_path / "config.json"
    path.write_text(
        json.dumps(
            {
                "openrouter_api_key": "k",
                "minniai_password": "p",
                "backend_url": "http://127.0.0.1:5003",
                "model": "m",
            }
        ),
        encoding="utf-8",
    )

    config._merge_user_config(path, {"model": "n"})

    data = json.loads(path.read_text(encoding="utf-8"))
    assert data == {"openrouter_api_key": "k", "model": "n"}
