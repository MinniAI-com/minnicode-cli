"""scripts/quick_tests.py, the quick check for a pull request (the full set per PR takes too
long): which test files a change picks."""

import importlib.util
import os
import pathlib
import re
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("quick_tests", ROOT / "scripts" / "quick_tests.py")
quick = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(quick)


def test_a_shared_test_file_or_the_dependencies_run_every_test():
    for path in ("tests/conftest.py", "tests/cases.py", "pyproject.toml", "requirements.lock"):
        picked, why = quick.pick(["src/minni_code/engine/agent.py", path])
        assert picked is None and "every test" in why[0]


def test_the_safety_files_always_run_even_for_a_docs_change():
    picked, _ = quick.pick(["README.md"])
    assert "tests/tools/test_shell_jail.py" in picked and "tests/core/test_keys.py" in picked
    assert "tests/repo/test_quick_tests.py" not in picked


def test_a_changed_test_file_and_the_tests_named_for_a_module_run():
    picked, _ = quick.pick(["tests/repo/test_quick_tests.py", "src/minni_code/cli/model_search.py"])
    assert "tests/repo/test_quick_tests.py" in picked
    assert "tests/cli/test_model_search.py" in picked


def test_a_test_file_is_named_in_every_folder_tests_are_in():
    assert quick.TEST_FILE.fullmatch("tests/core/test_keys.py")
    for path in ("tests/conftest.py", "app/tests/unit/os.test.ts", "tests/cases.py"):
        assert not quick.TEST_FILE.fullmatch(path), path
    on_disk = set((ROOT / "tests").rglob("test_*.py"))
    assert len(on_disk) > 200 and set(quick.test_files()) == on_disk


def test_a_changed_test_file_runs_the_files_that_take_its_helpers():
    picked, _ = quick.pick(["tests/memory/test_memory_save_step.py"])
    assert "tests/repo/test_memory_use.py" in picked


def test_with_no_fork_point_every_importer_of_a_changed_module_runs():
    picked, _ = quick.pick(["src/minni_code/workspace/folder_move.py"])
    assert "tests/tools/test_change_folder.py" in picked  # imports folder_move, not named for it


def test_a_module_path_names_its_module():
    assert quick.module_of("src/minni_code/llm/plan.py") == "minni_code.llm.plan"
    assert quick.module_of("src/minni_code/help/__init__.py") == "minni_code.help"
    assert quick.module_of("scripts/quick_tests.py") is None


def test_a_change_inside_a_function_names_that_function_only():
    source = (
        '"""Doc."""\n\nX = 1\n\n\ndef a():\n    return 1\n\n\n'
        "class B:\n    def c(self):\n        return 2\n"
    )
    ranges = quick._ranges(source)
    assert ("", 1, 1) in [(n, a, b) for a, b, n in ranges]
    assert {n for _, _, n in ranges} == {"", "X", "a", "B", "c"}


def test_a_touched_function_also_touches_everything_that_reaches_it():
    source = (
        "def step():\n    return 1\n\n\n"
        "def loop():\n    return step()\n\n\n"
        "def entry():\n    return loop()\n\n\n"
        "def apart():\n    return 2\n\n\n"
        "class Runner:\n    def go(self):\n        return mod.entry()\n"
    )
    assert quick.with_callers(source, {"step"}) == {"step", "loop", "entry", "Runner"}
    assert quick.with_callers(source, {"apart"}) == {"apart"}
    assert quick.with_callers("def broken(:\n", {"x"}) == {"x"}


def test_a_change_at_the_end_of_the_turn_loop_reaches_the_tests_that_call_run_turn():
    # agent._facts_nudge is called where a turn ends. When it was added, no picked test named
    # it, and five tests that call run_turn broke on main.
    source = (quick.ROOT / "src" / "minni_code" / "engine" / "agent.py").read_text(encoding="utf-8")
    reached = quick.with_callers(source, {"_facts_nudge"})
    assert {"_drive_tool_loop", "_run_tool_loop", "run_turn"} <= reached
    text = (quick.ROOT / "tests" / "engine" / "test_anchored_edits.py").read_text(encoding="utf-8")
    assert any(re.search(rf"\b{re.escape(n)}\b", text) for n in reached)
    assert reached & quick.LOOP_ENTRIES  # so the full set is asked for


def test_a_change_to_a_part_of_the_turn_loop_is_a_change_to_the_loop(monkeypatch):
    """What the loop is made of stands in files of its own. A change to one asks for the full set,
    and picks the tests that call run_turn, as when all of it was in agent.py."""
    path = "src/minni_code/engine/turn_record.py"
    assert path in quick.LOOP_FILES
    monkeypatch.setattr(
        quick, "touched", lambda point, f: {"_note_failure"} if f == path else set()
    )
    assert "run_turn" in quick.in_loop([path], "x") and quick.in_the_loop([path], "x")
    chosen, _why = quick.pick([path], "x")
    assert "tests/engine/test_anchored_edits.py" in chosen
    assert not quick.in_the_loop(["src/minni_code/engine/stuck.py"], "x")
    for file in quick.LOOP_FILES:
        assert (quick.ROOT / file).exists(), file


def test_a_change_to_the_package_always_runs_the_layers_check():
    chosen, _why = quick.pick(["src/minni_code/memory/contradict.py"])
    assert quick.LAYERS_TESTS <= set(chosen)
    docs_only, _why = quick.pick(["docs/SKILLS.md"])
    assert not quick.LAYERS_TESTS & set(docs_only)


def test_no_origin_main_is_one_sentence_and_not_a_traceback(monkeypatch, capsys):
    def no_such_ref(*args):
        raise subprocess.CalledProcessError(128, ["git", *args])

    monkeypatch.setattr(quick, "_git", no_such_ref)
    assert quick.main([]) == 2
    assert "git fetch origin" in capsys.readouterr().err


def test_quick_tests_prints_what_a_cp1252_console_cannot():
    code = (
        "import sys; sys.argv=['q']; sys.path.insert(0, r'%s');"
        "import importlib.util as u;"
        "s=u.spec_from_file_location('q', r'%s'); m=u.module_from_spec(s); s.loader.exec_module(m);"
        "m.pick = lambda files, point='': ([], ['none']);"
        "m.changed = lambda base: [];"
        "m._git = lambda *a: ['HEAD'];"
        "sys.exit(m.main(['--list']) or print('\u2192 \u2014'))"
    ) % (ROOT, ROOT / "scripts" / "quick_tests.py")
    env = {**os.environ, "PYTHONIOENCODING": "cp1252"}
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, env=env, cwd=ROOT)
    assert done.returncode == 0, done.stderr.decode("utf-8", "replace")[-500:]
    assert "→".encode("utf-8") in done.stdout
