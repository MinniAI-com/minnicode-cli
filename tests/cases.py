"""Run one test over a table of inputs, as one test.

With `@pytest.mark.parametrize` every row of a table is its own test, which inflates the
count of tests far past the count of test functions. `each_case` runs every row inside one
test and reports every row that failed, not only the first. Each row starts as a separate test
did: the first in the test's own fixtures, every later one in fresh ones (a new home and module
state as conftest's autouse fixtures give, a new `tmp_path` and `monkeypatch`, and the test's own
fixtures and its file's autouse fixtures built again). Set MINNICODE_CASE_LOG to a folder to
record how many rows each test ran, to check a fold kept every row.
"""

from __future__ import annotations

import inspect
import itertools
import os
import pathlib
import traceback

import pytest

_SKIPPED = pytest.skip.Exception
_XFAILED = pytest.xfail.Exception
_FAILED = pytest.fail.Exception  # `pytest.raises` that saw nothing raised; not an Exception
_BUILT_IN = {"tmp_path", "monkeypatch", "capsys"}


def _rows(argnames, argvalues):
    if isinstance(argnames, str):
        names = [n.strip() for n in argnames.split(",") if n.strip()]
    else:
        names = list(argnames)
    out = []
    for value in argvalues:
        marks = ()
        if hasattr(value, "values") and hasattr(value, "marks"):  # pytest.param(...)
            value, marks = value.values, value.marks
            if len(names) == 1:
                value = value[0]
        if len(names) == 1:
            out.append(({names[0]: value}, marks))
        else:
            out.append((dict(zip(names, value, strict=True)), marks))
    return out


def _skipped_by(marks):
    for mark in marks:
        if mark.name == "skip":
            return mark.kwargs.get("reason", "skipped")
        if mark.name == "skipif" and mark.args and mark.args[0]:
            return mark.kwargs.get("reason", "skipped")
    return None


def _xfail(marks):
    return any(mark.name == "xfail" for mark in marks)


def _log(count):
    folder = os.environ.get("MINNICODE_CASE_LOG")
    if not folder:
        return
    node = os.environ.get("PYTEST_CURRENT_TEST", "?").rsplit(" (", 1)[0]
    path = pathlib.Path(folder) / f"cases-{os.getpid()}.txt"
    with path.open("a", encoding="utf-8") as f:
        f.write(f"{node}\t{count}\n")


def _base_home():
    """The test's own home (conftest.isolated_home), read from config, which a test's
    `delenv("MINNI_CODE_HOME")` leaves alone."""
    from minni_code.core import config

    return pathlib.Path(config.USER_CONFIG_DIR)


def _definition(name, module):
    """The fixture `name` as pytest would find it for a test in `module`: the module's own,
    else conftest's."""
    from tests import conftest

    for where in (module, vars(conftest)):
        found = where.get(name)
        if found is not None and hasattr(found, "_get_wrapped_function"):
            return found._get_wrapped_function()
    raise TypeError(f"each_case cannot build the fixture {name!r} again")


class _Row:
    """Fresh fixtures for one row, built on demand, torn down after it."""

    def __init__(self, module, base_tmp, index, capsys):
        self.module, self.index, self.capsys = module, index, capsys
        self.mp = pytest.MonkeyPatch()
        self.built, self.teardown = {}, []
        self.base_tmp = base_tmp

    def tmp_path(self):
        if "tmp_path" not in self.built:
            if self.base_tmp is None:  # only a fixture asked: beside the row's own home
                home = _base_home()
                path = home.parent / f"{home.name}-case" / "project"
            else:
                case = self.base_tmp.parent
                path = case.parent / f"{case.name}-row{self.index}" / self.base_tmp.name
            path.mkdir(parents=True)
            self.built["tmp_path"] = path
        return self.built["tmp_path"]

    def get(self, name):
        if name == "tmp_path":
            return self.tmp_path()
        if name == "monkeypatch":
            return self.mp
        if name == "capsys" and self.capsys is not None:
            return self.capsys
        if name in self.built:
            return self.built[name]
        fn = _definition(name, self.module)
        args = {a: self.get(a) for a in inspect.signature(fn).parameters}
        value = fn(**args)
        if inspect.isgenerator(value):
            gen = value
            value = next(gen)
            self.teardown.append(gen)
        self.built[name] = value
        return value

    def close(self):
        for gen in reversed(self.teardown):
            try:
                next(gen)
            except StopIteration:
                pass
        self.mp.undo()


def each_case(fn, *tables, autouse=(), capsys=None, **fixtures):
    """Call `fn(**row, **fixtures)` for every row of the tables (several tables: every
    combination, as stacked parametrize). `fixtures` are the test's own fixture values, used
    as they are for the first row and built again for every later row; `autouse` names the
    test file's autouse fixtures, built again for every later row too. Fails once, listing
    every failed row."""
    if len(tables) % 2:
        raise TypeError("each_case takes (argnames, argvalues) pairs")
    module = fn.__globals__
    groups = [_rows(tables[i], tables[i + 1]) for i in range(0, len(tables), 2)]
    failures, ran, skipped, index = [], 0, [], -1
    for index, combo in enumerate(itertools.product(*groups)):
        row, marks = {}, ()
        for values, row_marks in combo:
            row.update(values)
            marks += tuple(row_marks)
        reason = _skipped_by(marks)
        if reason:
            skipped.append(reason)
            continue
        fresh = None
        if index:
            from tests import conftest

            fresh = _Row(module, fixtures.get("tmp_path"), index, capsys)
            conftest.fresh_state()
            home = _base_home()
            row_home = home.parent / f"{home.name}-row{index}"
            row_home.mkdir()
            conftest.fresh_home(fresh.mp, row_home)
        ran += 1
        try:
            if fresh is None:
                kwargs = dict(fixtures)
            else:
                for name in autouse:
                    fresh.get(name)
                kwargs = {name: fresh.get(name) for name in fixtures}
            if capsys is not None:
                capsys.readouterr()
                kwargs["capsys"] = capsys
            fn(**row, **kwargs)
        except _SKIPPED as exc:
            ran -= 1
            skipped.append(str(exc))
        except _XFAILED:
            pass
        except (Exception, _FAILED) as exc:  # noqa: BLE001 - every row's failure is reported
            if not _xfail(marks):
                failures.append((row, exc, traceback.format_exc()))
        else:
            if _xfail(marks) and any(m.kwargs.get("strict") for m in marks if m.name == "xfail"):
                failures.append((row, AssertionError("expected to fail"), ""))
        finally:
            if fresh is not None:
                fresh.close()
    _log(index + 1 if groups else 0)
    if failures:
        lines = [f"{len(failures)} of {ran} rows failed:"]
        for row, exc, _tb in failures:
            lines.append(f"- {row!r}: {type(exc).__name__}: {exc}")
        lines.append("")
        lines.append("First failure:")
        lines.append(failures[0][2])
        raise AssertionError("\n".join(lines))
    if not ran and skipped:
        pytest.skip(skipped[0])
