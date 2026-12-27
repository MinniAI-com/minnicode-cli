"""A program that prints without end: its start and its end are kept as it comes, and Esc or the
time limit gives the screen back at once."""

import io
import sys
import threading
import time

import pytest

from minni_code.core import kept_output
from minni_code.core.kept_output import KeptOutput
from minni_code.custom import hooks
from minni_code.safety import redact
from minni_code.tools import shell, testing
from tests.cases import each_case


def _in_a_file(tmp_path, body):
    path = tmp_path / "prints.py"
    path.write_text(body)
    return f'"{sys.executable}" "{path}"'


FOREVER = "import sys\nprint('first')\nwhile True:\n    sys.stdout.write('x' * 9999 + '\\n')\n"
# Its line ends are the same on Windows, so what is left out can be counted.
MUCH = (
    "import sys\nsys.stdout.reconfigure(newline='\\n')\n"
    "print('first')\nfor n in range(900):\n    print('y' * 9999)\nprint('last')\n"
)


def test_esc_ends_an_endless_command_at_once(tmp_path, monkeypatch):
    """After 10 s of printing the memory held 1.6 GB, and Esc took 20 s."""
    pressed = time.monotonic() + 1.5
    monkeypatch.setattr(shell.interrupt, "interrupted", lambda: time.monotonic() > pressed)
    code, output, how = shell._run_process(_in_a_file(tmp_path, FOREVER), str(tmp_path), 60)
    took = time.monotonic() - pressed
    assert how == "interrupted" and code is None
    assert took < 2, took
    assert output.startswith("first")
    assert len(output) < kept_output.KEEP_START + kept_output.KEEP_END + 200_000


def test_the_time_limit_ends_one_too(tmp_path):
    started = time.monotonic()
    result = shell.run_shell(str(tmp_path), _in_a_file(tmp_path, FOREVER), timeout=1)
    assert "timed out after 1s" in result and time.monotonic() - started < 5


def test_a_long_output_keeps_its_start_and_its_end(tmp_path):
    result = shell.run_shell(str(tmp_path), _in_a_file(tmp_path, MUCH))
    assert result.startswith("exit code: 0\nfirst\n") and result.endswith("last")
    assert len(result) < shell.MAX_OUTPUT_CHARS + 200
    left = int(result.split("[...")[1].split(" chars omitted")[0])
    printed = len("first\nlast\n") + 900 * 10_000
    assert abs(left + shell.MAX_OUTPUT_CHARS - printed) < 200


def test_a_short_output_is_whole():
    text = b"one\ntwo\n" * 1000
    kept = KeptOutput(io.BufferedReader(io.BytesIO(text)))
    assert kept.ended(5) and kept.data() == text


def test_a_background_programs_long_output_is_read_in_part(tmp_path, monkeypatch):
    monkeypatch.setattr(kept_output, "KEEP_START", 10)
    monkeypatch.setattr(kept_output, "KEEP_END", 20)
    log = tmp_path / "log"
    log.write_bytes(b"a" * 50 + b"b" * 50)
    entry = {"path": str(log), "read": 0}
    data, upto = shell._read_from(entry)
    assert data == b"a" * 10 + kept_output.left_out(70) + b"b" * 20 and upto == 100
    entry["read"] = upto
    assert shell._read_from(entry) == (b"", 100)


def test_a_hook_that_prints_without_end_is_stopped(tmp_path):
    hook = hooks.Hook(on="finish", run=_in_a_file(tmp_path, FOREVER), timeout_s=1)
    ran = hooks._run(str(tmp_path), hook)
    assert ran.code is None and ran.last == "stopped after 1 s"
    ran = hooks._run(str(tmp_path), hooks.Hook(on="finish", run=_in_a_file(tmp_path, MUCH)))
    assert ran.code == 0 and ran.last == "last"


def test_a_test_runs_one_long_line_is_cut():
    assert len(testing.summarize_output("z" * 1_000_000, 1)) < testing.MAX_CHARS + 100


# What a hook starts, and what that starts: a second program that prints and writes a file.
STARTS_ANOTHER = """import subprocess, sys, time
subprocess.Popen([sys.executable, "-c", '''import time
while True:
    print("on and on", flush=True)
    open("beats", "a").write(".")
    time.sleep(0.02)
'''])
time.sleep(60)
"""


def _beats(tmp_path):
    beats = tmp_path / "beats"
    return beats.stat().st_size if beats.exists() else 0


def _reading():
    return [t for t in threading.enumerate() if t.name == "output" and t.is_alive()]


def test_a_stopped_hook_ends_with_everything_it_started(tmp_path):
    """`yes | cat`: only the shell between was ended, and both went on until MinniCode closed."""
    hook = hooks.Hook(on="finish", run=_in_a_file(tmp_path, STARTS_ANOTHER), timeout_s=2)
    before = len(_reading())
    assert hooks._run(str(tmp_path), hook).last == "stopped after 2 s"
    beats = _beats(tmp_path)
    assert beats > 0 and len(_reading()) == before
    time.sleep(0.3)
    assert _beats(tmp_path) == beats


def test_ctrl_c_while_a_hook_runs_ends_the_hook(tmp_path, monkeypatch):
    class Pressed(KeptOutput):
        def ended(self, timeout):
            if _beats(tmp_path):
                return super().ended(timeout)
            while not _beats(tmp_path):
                time.sleep(0.01)
            raise KeyboardInterrupt

    monkeypatch.setattr(hooks, "KeptOutput", Pressed)
    hook = hooks.Hook(on="finish", run=_in_a_file(tmp_path, STARTS_ANOTHER), timeout_s=30)
    with pytest.raises(KeyboardInterrupt):
        hooks._run(str(tmp_path), hook)
    beats = _beats(tmp_path)
    time.sleep(0.3)
    assert _beats(tmp_path) == beats


SECRET = "sk-" + "Ab3dE9fGh1" * 6
PLAIN = "hunter" + "TwoHunterTwo" * 3
PRINTED = [
    (f"key {SECRET} is used\n", SECRET),
    (f'{{"n":1,"key":"{SECRET}"}},', SECRET),
    (f'{{"n": 1, "token": "{PLAIN}", "m": 2}}, ', PLAIN),
    (f"clone https://sam:{PLAIN}@example.com/x.git now ", PLAIN),
    (f"sent Authorization : Bearer {PLAIN} and more of it ", PLAIN),
]


def _no_piece(text, secret):
    text = redact.clean_output(text)
    return not any(secret[i : i + 8] in text for i in range(len(secret) - 7))


def test_no_cut_of_a_long_output_leaves_half_a_key():
    """Half a key is not known as a key, so nothing hides it later. Cut at every place of it."""

    def case(printed, secret):
        text, size = printed * 20, len(printed)
        assert _no_piece(text, secret)
        for at in range(size):
            kept = kept_output._joined(text[: 3 * size + at].encode(), 1, text[at:].encode())
            assert _no_piece(kept.decode(), secret), (at, kept)
            long = printed * (testing.MAX_CHARS // size + 2) + "." * at
            said = testing.summarize_output(long.replace("\n", " "), 1)
            assert _no_piece(said, secret), (at, said[:200])

    each_case(case, "printed, secret", PRINTED)


def test_what_is_dropped_at_the_edges_is_counted():
    start, end = b"one\ntwo\nthr", b"ee\nfour\nfive\n"
    joined = kept_output._joined(start, 100, end)
    assert joined == b"one\ntwo" + kept_output.left_out(100 + 4 + 3) + b"four\nfive\n"
