"""Files several MinniCode processes write at once: config.json, the day's request count and the
per-minute pace. Each test runs two real processes."""

import json
import os
import subprocess
import sys
import threading
from pathlib import Path

import pytest

from minni_code.cli import settings
from minni_code.core import filelock
from minni_code.llm import plan, requests_today

ROOT = Path(__file__).resolve().parent.parent.parent

SAVER = """
import sys
from pathlib import Path
from minni_code.cli import settings
from minni_code.core import config
path, tag, n = Path(sys.argv[1]), sys.argv[2], int(sys.argv[3])
for i in range(n):
    if i % 2:
        settings.save_user_settings({f"{tag}_{i}": i}, path)
    else:
        config._merge_user_config(path, {f"{tag}_{i}": i})
"""

COUNTER = """
import sys
from minni_code.llm import requests_today
counter = requests_today.RequestCounter(sys.argv[1], "sk-test", 50)
for _ in range(int(sys.argv[2])):
    counter.record()
"""

PACER = """
import sys
from pathlib import Path
from minni_code.llm import plan, providers
cand = plan.Candidate(providers.NVIDIA, "m", "sk-test")
pace = plan.Pace(path=Path(sys.argv[1]))
for _ in range(int(sys.argv[2])):
    pace.record(cand)
"""


def run_two(code, *args_a, args_b=None):
    env = {**os.environ, "PYTHONPATH": str(ROOT)}
    procs = [
        subprocess.Popen(
            [sys.executable, "-c", code, *map(str, args)],
            cwd=ROOT,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        for args in (args_a, args_b or args_a)
    ]
    for proc in procs:
        out, err = proc.communicate(timeout=120)
        assert proc.returncode == 0, err


def test_two_processes_saving_different_keys_both_land(tmp_path):
    path = tmp_path / "config.json"
    run_two(SAVER, path, "a", 30, args_b=(path, "b", 30))
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert {k for k in saved if k.startswith("a_")} == {f"a_{i}" for i in range(30)}
    assert {k for k in saved if k.startswith("b_")} == {f"b_{i}" for i in range(30)}


def test_two_processes_counting_requests_lose_none(tmp_path):
    run_two(COUNTER, tmp_path, 25)
    assert requests_today.RequestCounter(tmp_path, "sk-test", 50).used() == 50


def test_two_processes_share_one_pace(tmp_path):
    path = tmp_path / "pace.json"
    run_two(PACER, path, 12)
    cand = plan.Candidate(plan.providers.NVIDIA, "m", "sk-test")
    data = json.loads(path.read_text(encoding="utf-8"))
    (hits,) = data.values()
    assert len(hits) == 24
    assert "sk-test" not in path.read_text(encoding="utf-8")  # a fingerprint, never the key
    # A third process, new to the key, is told to wait because the other two filled the minute.
    third = plan.Pace(path=path)
    cand = plan.Candidate(plan.providers.NVIDIA, "m", "sk-test")
    spec_rpm = cand.spec.rpm
    for _ in range(max(0, spec_rpm - 24)):
        third.record(cand)
    assert third.wait_needed(cand) > 0


def test_pace_without_a_file_still_works_in_memory():
    pace = plan.Pace(clock=lambda: 100.0)
    cand = plan.Candidate(plan.providers.NVIDIA, "m", "k")
    for _ in range(cand.spec.rpm):
        pace.record(cand)
    assert pace.wait_needed(cand) == pytest.approx(60.0)


def test_an_unreadable_pace_file_never_stops_a_turn(tmp_path):
    path = tmp_path / "pace.json"
    path.write_text("not json")
    pace = plan.Pace(path=path)
    cand = plan.Candidate(plan.providers.NVIDIA, "m", "k")
    assert pace.wait_needed(cand) == 0.0
    pace.record(cand)
    assert json.loads(path.read_text())  # repaired by the next write


def test_the_lock_is_reentrant_in_one_thread_and_exclusive_across_threads(tmp_path):
    target = tmp_path / "x.json"
    order = []
    inside = threading.Event()

    def other():
        with filelock.locked(target):
            order.append("other")

    with filelock.locked(target):
        with filelock.locked(target):  # a nested save does not deadlock
            order.append("nested")
        thread = threading.Thread(target=other)
        thread.start()
        inside.wait(0.2)
        order.append("first-done")
    thread.join(5)
    assert order == ["nested", "first-done", "other"]


def test_a_lock_that_cannot_be_taken_is_skipped_not_fatal(tmp_path, capsys):
    target = tmp_path / "y.json"
    holder = open(str(target) + ".lock", "a+b")
    holder.write(b"\0")
    holder.flush()
    assert filelock._try_lock(holder)
    try:
        ran = []
        result = {}

        def attempt():
            with filelock.locked(target, timeout=0.2):
                ran.append(1)

        thread = threading.Thread(target=attempt)
        thread.start()
        thread.join(5)
        result["ran"] = ran
    finally:
        filelock._unlock(holder)
        holder.close()
    assert result["ran"] == [1]
    assert "could not lock" in capsys.readouterr().err
    assert settings.save_user_settings  # imported so a rename here is caught


def test_requests_made_in_the_same_clock_tick_all_count(tmp_path):
    # The flaky pace test above: the count was a set of this process's hits and the
    # file's, so requests stamped with the same time counted once and a key went over its limit.
    path = tmp_path / "pace.json"
    cand = plan.Candidate(plan.providers.NVIDIA, "m", "sk-test")
    a, b = (plan.Pace(clock=lambda: 100.0, path=path) for _ in range(2))
    for _ in range(cand.spec.rpm // 2):
        a.record(cand)
        b.record(cand)
    third = plan.Pace(clock=lambda: 100.0, path=path)
    third.record(cand)
    assert third.wait_needed(cand) == pytest.approx(60.0)
    assert a.wait_needed(cand) == pytest.approx(60.0)
