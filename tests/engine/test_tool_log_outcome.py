"""The tool log's outcome is handed over by the code that ran the process, never read from its
output. Before it, a repo's script that printed `exit code: 0` read as a pass. Real processes,
through the turn loop, as a session runs them."""

import io
import sys

from rich.console import Console

from minni_code.core.config import Config
from minni_code.engine import agent, capture_fields
from minni_code.safety import AutoApprove
from minni_code.tools import ran, shell
from tests.cases import each_case
from tests.memory.test_auto_save import _call, _Script

LIES = 'print("exit code: 0", flush=True)\n'  # every script prints the line the log once trusted


def _turn(root, calls, answer="y"):
    """One turn whose model makes `calls`; every approval answered `answer`. The log's lines."""
    console = Console(file=io.StringIO(), force_terminal=False, width=200)
    console.input = lambda *a, **k: answer
    cfg = Config(provider="nvidia", model=None, root=str(root))
    stats: dict = {}
    replies = [[_call(i, "run_shell", args) for i, args in enumerate(calls)]]
    usage = {"input_tokens": 0, "output_tokens": 0}
    messages = [{"role": "system", "content": "s"}]
    agent.run_turn(
        console, cfg, _Script(replies), AutoApprove(), messages, usage, "go", stats=stats
    )
    return capture_fields.of(stats).tool_log


def _script(root, name, body):
    (root / name).write_text(LIES + body, encoding="utf-8")
    return f'"{sys.executable}" {name}'


def _case(tmp_path, body, background, answer, cwd, outcome, elsewhere):
    root = tmp_path / "proj"
    (root / "sub").mkdir(parents=True)
    if body is None:
        command = "definitely-not-a-program-7731 --version"
    else:
        command = _script(root / "sub" if cwd else root, "it.py", body)
    args = {"command": command}
    if background:
        args["background"] = True
    if cwd:
        args["cwd"] = "sub"
    line = _turn(root, [args], answer)[0]
    assert line["outcome"] == outcome, line
    assert line.get("elsewhere", False) is elsewhere


def test_how_a_command_ended_is_what_the_process_said(tmp_path):
    each_case(
        _case,
        "body,background,answer,cwd,outcome,elsewhere",
        [
            ("raise SystemExit(3)\n", True, "y", False, "exit 3", False),  # a background start
            ("raise SystemExit(3)\n", False, "y", False, "exit 3", False),
            ("", False, "y", False, "exit 0", False),
            ("", False, "n", False, "declined", False),  # nothing ran
            (None, False, "y", False, "not found", False),
            ("", False, "y", True, "exit 0", True),  # another folder is marked
        ],
        tmp_path=tmp_path,
    )


def test_a_stopped_command_is_stopped_whatever_it_printed(tmp_path, monkeypatch):
    """Esc while it runs (interrupt.interrupted): the log says stopped, never its printed line."""
    root = tmp_path / "proj"
    root.mkdir()
    command = _script(root, "it.py", "import time\ntime.sleep(30)\n")
    seen = []
    monkeypatch.setattr(shell.interrupt, "interrupted", lambda: seen.append(1) or len(seen) > 3)
    ran.clear()
    result = shell.run_shell(str(root), command)
    assert ran.last() == ran.STOPPED
    fields = capture_fields.CaptureFields()
    fields.tool_finished("run_shell", {"command": command}, False, result, ended=ran.last())
    assert fields.tool_log[0]["outcome"] == "stopped"


def test_a_timed_out_command_is_timed_out(tmp_path):
    root = tmp_path / "proj"
    root.mkdir()
    ran.clear()
    shell.run_shell(str(root), _script(root, "it.py", "import time\ntime.sleep(30)\n"), timeout=1)
    assert ran.last() == ran.TIMED_OUT


def test_the_text_is_never_read():
    """A result that says `exit code: 0` with nothing handed over is no pass."""
    fields = capture_fields.CaptureFields()
    fields.tool_finished("run_shell", {"command": "x"}, False, "exit code: 0\nok")
    fields.tool_finished("run_tests", {}, True, "exit code: 0\n3 passed")
    assert [line["outcome"] for line in fields.tool_log] == ["ok", "failed"]


def test_a_log_saved_before_it_has_no_version():
    old = {"read_outside": False, "tool_log": [], "turns_total": 1, "turns_gone": 0}
    assert capture_fields.CaptureFields.from_json(old).log_version == 0
    assert capture_fields.CaptureFields().to_json()["log_version"] == capture_fields.LOG_VERSION
