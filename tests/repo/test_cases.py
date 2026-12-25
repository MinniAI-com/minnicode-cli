"""tests/cases.py runs a table of inputs as one test: a failure must name every row that failed."""

import pytest

from tests.cases import each_case


def _case_row(tmp_path, kind):
    assert list(tmp_path.iterdir()) == []  # a row never sees what another left
    (tmp_path / "left").write_text("x")
    if kind == "wrong":
        raise AssertionError("not equal")
    if kind == "silent":
        with pytest.raises(ValueError):
            pass


def test_every_row_that_failed_is_named_and_the_rest_still_run(tmp_path):
    with pytest.raises(AssertionError) as failed:
        each_case(_case_row, "kind", ["silent", "fine", "wrong"], tmp_path=tmp_path)
    said = str(failed.value)
    assert said.startswith("2 of 3 rows failed:")
    assert "- {'kind': 'silent'}: Failed: DID NOT RAISE" in said
    assert "- {'kind': 'wrong'}: AssertionError: not equal" in said
    assert "'fine'" not in said
