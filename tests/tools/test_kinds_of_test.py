"""The kinds of test a project's own files point to (tools/testing.detect_kinds)."""

import json

from minni_code.tools import testing
from tests.cases import each_case


def _kinds(files, expected, tmp_path):
    for name, text in files.items():
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    assert testing.detect_kinds(str(tmp_path)) == expected


def test_the_kinds_of_test_a_project_points_to(tmp_path):
    scripts = {
        "test": "vitest run",
        "test:unit": "vitest run unit",
        "test:e2e": "playwright test",
        "lint": "eslint .",
    }
    each_case(
        _kinds,
        "files, expected",
        [
            (
                {"package.json": json.dumps({"scripts": scripts})},
                [("unit", "npm run test:unit"), ("e2e", "npm run test:e2e"), ("all", "npm test")],
            ),
            (
                {"tests/test_a.py": "", "tests/integration/test_b.py": "", "conftest.py": ""},
                [
                    ("unit", "python -m pytest -q --ignore=tests/integration"),
                    ("integration", "python -m pytest -q tests/integration"),
                    ("all", "python -m pytest -q"),
                ],
            ),
            (
                {
                    "pyproject.toml": (
                        "[tool.pytest.ini_options]\nmarkers = [\n"
                        '  "integration: talks to the database",\n]\n'
                    ),
                    "tests/test_a.py": "",
                },
                [
                    ("unit", 'python -m pytest -q -m "not integration"'),
                    ("integration", "python -m pytest -q -m integration"),
                    ("all", "python -m pytest -q"),
                ],
            ),
            ({"Cargo.toml": "[package]\n"}, [("unit", "cargo test --lib"), ("all", "cargo test")]),
            ({"go.mod": "module x\n"}, [("all", "go test ./...")]),
            ({"README.md": "# words only\n"}, []),
        ],
        tmp_path=tmp_path,
    )
