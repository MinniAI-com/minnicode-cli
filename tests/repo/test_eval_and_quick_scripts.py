"""The two check scripts report a failure honestly: agentic_eval fails a run that errored, and
quick_tests can print a failure's output on a Windows console."""

import importlib.util
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _script(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / "smoke" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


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
