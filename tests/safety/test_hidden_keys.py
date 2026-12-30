"""A key that a command prints never reaches the model, and the person still sees it. Offline: a
scripted model. That nobody loses a key because of it is in test_hidden_key_writes.py."""

import io
import json
import re
import sys

import pytest
from rich.console import Console

from minni_code.core import tool_records
from minni_code.core.config import Config
from minni_code.engine import agent as agent_mod
from minni_code.engine import session_life
from minni_code.safety import AutoApprove, redact
from minni_code.tools import shell, testing
from tests import fake_keys
from tests.engine.test_capture_fields import _state
from tests.memory.test_project_facts import Scripted

KEYS = fake_keys.every()
KEY = KEYS["Stripe key"]
MARK = redact.MARK.format("Stripe key")


@pytest.fixture(autouse=True)
def _stop_everything():
    yield
    shell.stop_all_background()
    testing.configure(None)


def _python(root, body: str, name="say.py") -> str:
    (root / name).write_text(body, encoding="utf-8")
    return f'"{sys.executable}" {name}'


def _turn(monkeypatch, root, *calls, mode="auto"):
    """One message in which the model makes these calls, one after the other: (their results as
    the model got them, the person's screen, what the person was asked)."""
    asked = []
    if mode == "normal":
        approve = lambda c, name, *a: asked.append(name) or True  # noqa: E731
        monkeypatch.setattr(agent_mod, "confirm_action", approve)
    console = Console(file=io.StringIO(), force_terminal=False, width=2000)
    messages, usage = [], {"input_tokens": 0, "output_tokens": 0}
    client = Scripted([*([call] for call in calls), "Done."])
    cfg = Config(provider="fake", model=None, root=str(root))
    auto = AutoApprove(root=str(root), auto_mode=mode == "auto")
    assert agent_mod.run_turn(console, cfg, client, auto, messages, usage, "Go.", stats={})
    said = [m["content"] for m in messages if m.get("role") == "tool"]
    said = [text.replace("\r\n", "\n") for text in said]  # as Windows ends a line
    if not any(name in tool_records.EDITS_TEXT for name, _args in calls):  # they show the file
        assert KEY not in json.dumps(messages)
    return said, console.file.getvalue(), asked


def test_a_command_gives_the_model_everything_but_the_key(monkeypatch, tmp_path):
    lines = ["HOME=/home/ann", f"STRIPE_KEY={KEY}", "PASSWORD=test"]
    command = _python(tmp_path, f"print({chr(10).join(lines)!r})")
    (said,), screen, _ = _turn(monkeypatch, tmp_path, ("run_shell", {"command": command}))
    assert said == f"exit code: 0\nHOME=/home/ann\nSTRIPE_KEY={MARK}\nPASSWORD=test"
    assert KEY in screen and MARK not in screen  # the person's own screen: as it was printed


def test_every_kind_is_hidden_in_a_turn(monkeypatch, tmp_path):
    text = "\n".join(f"{n} {key}" for n, key in enumerate(KEYS.values()))
    command = _python(tmp_path, f"print({text!r})")
    (said,), _, _ = _turn(monkeypatch, tmp_path, ("run_shell", {"command": command}))
    marks = "\n".join(f"{n} {redact.MARK.format(name)}" for n, name in enumerate(KEYS))
    assert said == f"exit code: 0\n{marks}"


def test_the_project_s_tests_give_it_hidden_too(monkeypatch, tmp_path):
    failed = f"E   assert '{KEY}' == ''\n=== 1 failed in 0.1s ==="
    command = _python(tmp_path, f"print({failed!r}); raise SystemExit(1)")
    testing.configure(command)
    (said,), _, _ = _turn(monkeypatch, tmp_path, ("run_tests", {}))
    assert f"E   assert '{MARK}' == ''" in said


def test_a_key_across_the_cut_of_a_long_output_leaves_no_half(monkeypatch, tmp_path):
    start = shell.HEAD_OUTPUT_CHARS
    for before in range(start - len(KEY) - 4, start + 4, 7):
        text = "w " * (before // 2) + KEY + " x" * 4000
        command = _python(tmp_path, f"print({text!r})")
        (said,), _, _ = _turn(monkeypatch, tmp_path, ("run_shell", {"command": command}))
        assert KEY[:14] not in said and KEY[-14:] not in said, before


def test_what_the_person_runs_is_whole_on_the_screen_and_hidden_for_the_model(
    monkeypatch, tmp_path
):
    state = _state(tmp_path, monkeypatch)
    tmp_path = tmp_path / "proj"
    console = state.console = Console(file=io.StringIO(), force_terminal=False, width=2000)
    session_life._shell_escape(state, _python(tmp_path, f"print({'key ' + KEY + ' end'!r})"))
    assert f"key {KEY} end" in console.file.getvalue()
    sent = json.dumps(state.messages)
    assert KEY not in sent and f"key {MARK} end" in sent


def test_a_key_printed_in_two_pieces_comes_whole_or_not_at_all(monkeypatch, tmp_path):
    # As a program does that empties its buffer every 4,096 bytes.
    half = len(KEY) // 2
    body = (
        "import sys, time, os\n"
        f"sys.stdout.write('up\\nkey {KEY[:half]}'); sys.stdout.flush(); time.sleep(3)\n"
        f"while not os.path.exists('go'): time.sleep(0.05)\n"
        f"sys.stdout.write('{KEY[half:]} end\\n'); sys.stdout.flush(); time.sleep(60)\n"
    )
    out = shell.run_shell(str(tmp_path), _python(tmp_path, body), background=True)
    pid = int(re.search(r"pid (\d+)", out).group(1))
    first = shell.read_output(str(tmp_path), pid, wait_for="up", seconds=20)
    assert "up" in first and KEY[:12] not in first and first.endswith(shell.HALF_A_KEY)
    (tmp_path / "go").write_text("", encoding="utf-8")
    read = ("read_output", {"pid": pid, "wait_for": "end", "seconds": 20})
    (said,), screen, _ = _turn(monkeypatch, tmp_path, read)
    assert said.endswith(f"\n{MARK} end") and KEY[half:] not in said
    assert f"{KEY} end" in screen


def test_a_command_that_is_stopped_leaves_no_half_of_a_key(monkeypatch, tmp_path):
    for size in (12, 20, len(KEY)):
        gave = (None, f"key {KEY[:size]}", "interrupted")
        monkeypatch.setattr(shell, "_run_process", lambda *a, gave=gave: gave)
        for said in (shell.run_shell(str(tmp_path), "x"), shell.execute(str(tmp_path), "x")[1]):
            assert KEY[:12] not in redact.hide(said), size


def test_what_a_file_holds_is_read_as_it_is(monkeypatch, tmp_path):
    (tmp_path / "pay.js").write_text(f'const key = "{KEY}";\n', encoding="utf-8")
    out, failed = agent_mod._invoke_tool(
        Config(provider="fake", model=None, root=str(tmp_path)), "read_file", {"path": "pay.js"}
    )
    assert KEY in out and not failed
