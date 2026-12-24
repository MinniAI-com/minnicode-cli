"""Offline measurement of the project memory split: the always-loaded core in tokens (characters /
4) before and after /memory apply's split, per file, plus the median, so one big file cannot carry
the result. No model call, no network.

    python scripts/measure/measure_project_memory.py [file ...]
    (default: tests/fixtures/project_memory/*.md, SOURCES.md excluded)
"""

import statistics
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from minni_code.memory import compile as memory_compile  # noqa: E402

FIXTURES = Path(__file__).resolve().parents[2] / "tests" / "fixtures" / "project_memory"


def rows(files) -> list[tuple[str, int, int]]:
    """(file name, core tokens before, core tokens after) per file; SOURCES.md is skipped."""
    layout = memory_compile.layouts("MINNI.md")[0]
    out = []
    for path in files:
        if path.name == "SOURCES.md":
            continue
        plan = memory_compile.plan_text(layout, path.read_bytes().decode("utf-8"))
        out.append((path.name, plan.core_before, plan.core_after))
    return out


def main(argv: list[str]) -> int:
    files = [Path(a) for a in argv] or sorted(FIXTURES.glob("*.md"))
    table = rows(files)
    print("| file | core before | core after | saved |")
    print("|---|---|---|---|")
    saved = []
    for name, before, after in table:
        share = 100 * (before - after) / before if before else 0.0
        saved.append(share)
        print(f"| {name} | {before:,} | {after:,} | {share:.1f}% |")
    if saved:
        print(f"\nmedian saved: {statistics.median(saved):.1f}% over {len(saved)} files")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
