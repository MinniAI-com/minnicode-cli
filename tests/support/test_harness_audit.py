"""Harness audit fixes: run_tests offered only with a test command, pytest
through run_shell condensed, /review sees new files, /remember kind with a colon, the cost
script's call count, removed provider keys dropped from the user config."""

# The audit's tests are split by what each one protects; the rest:
#  tests/cli/test_harness_audit.py, tests/core/test_harness_audit.py,
#  tests/engine/test_harness_audit.py, tests/memory/test_harness_audit.py,
#  tests/repo/test_harness_audit.py, tests/tools/test_harness_audit.py

import json

from minni_code.support import diagnose

# --- removed provider keys leave the user config ----------------------------------------------


def test_diagnose_names_removed_keys(tmp_path):
    (tmp_path / "config.json").write_text(
        json.dumps({"openrouter_api_key": "k", "minniai_password": "p"}), encoding="utf-8"
    )

    findings = diagnose.setup_findings(tmp_path, {}, which=lambda _: "x", port_open=lambda _: True)

    titles = [f.title for f in findings]
    assert any("removed provider" in t for t in titles)
    hit = next(f for f in findings if "removed provider" in f.title)
    assert "minniai_password" in hit.why and "backend_url" not in hit.why
