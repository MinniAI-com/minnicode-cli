"""Writes tests/slow_tests.txt from a timed run.

usage: pytest -n auto -m "" --durations=0 --durations-min=0.5 > durations.log
       python scripts/render/render_slow_tests.py durations.log

A test is slow when its setup, call and teardown take SLOW_S seconds or more, unless its file is a
safety file (`tests/slow_rules.SAFETY`): those always run, in every local run
(`tests/repo/test_slow_list.py`).
"""

import collections
import pathlib
import re
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2]))

from tests.slow_rules import SLOW_S, is_safety  # noqa: E402

LIST = pathlib.Path(__file__).resolve().parents[2] / "tests" / "slow_tests.txt"
HEADER = """\
# Tests marked `slow` (conftest): skipped by a plain local `pytest`, run by `pytest -m ""`, CI,
# and a release. Written by scripts/render/render_slow_tests.py from
# a timed run: SLOW_S seconds or more, never a safety file (tests/slow_rules.py). Do not hand-edit.
"""


def main(log):
    took = collections.defaultdict(float)
    for line in pathlib.Path(log).read_text(encoding="utf-8", errors="replace").splitlines():
        m = re.match(r"^([0-9.]+)s (setup|call|teardown)\s+(\S+)", line)
        if m:
            took[m.group(3).replace("\\", "/")] += float(m.group(1))
    slow = sorted(n for n, s in took.items() if s >= SLOW_S and not is_safety(n))
    LIST.write_text(HEADER + "".join(n + "\n" for n in slow), encoding="utf-8", newline="\n")
    print(f"{len(slow)} slow tests written to {LIST.name}")


if __name__ == "__main__":
    main(sys.argv[1])
