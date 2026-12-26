"""/run: the terminal's Run button, the counterpart of Desktop's Run button on a one-line
command block.

A reply that holds a one-line command gets a line under it naming /run; the command runs only
when the person types /run, the way `!` runs what they type, with the same refusals. Which
block counts is engine/run_blocks.py; the same rules as Desktop's button.
"""

import io
import os

import pytest
from rich.console import Console

from minni_code.cli import ui
from minni_code.cli.commands import SessionState, handle_command, offer_run
from minni_code.cli.input import COMMAND_HINTS, SLASH_COMMANDS
from minni_code.core.config import Config
from minni_code.engine import run_blocks
from minni_code.safety import AutoApprove
from minni_code.tools import shell
from tests.cases import each_case

WINDOWS = os.name == "nt"
FENCE = "```"


def _block(language, *lines):
    return "\n".join([f"{FENCE}{language}", *lines, FENCE])


def _reply(*blocks):
    return "Run this to check it:\n\n" + "\n\nThen:\n\n".join(blocks) + "\n"


def _state(root, reply=None, width=200):
    buf = io.StringIO()
    console = Console(file=buf, force_terminal=False, width=width)
    messages = [{"role": "system", "content": "s"}, {"role": "user", "content": "how many?"}]
    if reply is not None:
        messages.append({"role": "assistant", "content": reply, "tool_calls": None})
    state = SessionState(
        console=console,
        cfg=Config(provider="openrouter", model=None, root=str(root)),
        client=None,
        auto=AutoApprove(),
        messages=messages,
        session_usage={"input_tokens": 0, "output_tokens": 0},
        session_id="20261207-120000",
    )
    return state, buf


# --- which blocks count ---------------------------------------------------------------------


def _case_test_a_one_line_shell_block_is_a_command(language, windows, kind):
    found = run_blocks.commands_in(_reply(_block(language, "echo hi")), windows=windows)
    assert [c.kind for c in found] == ([kind] if kind else [])


def test_a_one_line_shell_block_is_a_command():
    each_case(
        _case_test_a_one_line_shell_block_is_a_command,
        "language, windows, kind",
        [
            ("powershell", True, run_blocks.POWERSHELL),
            ("ps1", True, run_blocks.POWERSHELL),
            ("PowerShell", True, run_blocks.POWERSHELL),
            ("cmd", True, run_blocks.CMD),
            ("bat", True, run_blocks.CMD),
            ("bash", False, run_blocks.POSIX),
            ("sh", False, run_blocks.POSIX),
            # a shell this computer's terminal does not run gets no /run
            ("bash", True, None),
            ("powershell", False, None),
            ("cmd", False, None),
            # code is not a command
            ("python", True, None),
            ("json", False, None),
            ("", True, None),
        ],
    )


def _case_test_a_block_the_person_cannot_read_whole_and_plain_is_not_offered(body):
    assert run_blocks.commands_in(_reply(_block("powershell", body)), windows=True) == []


def test_a_block_the_person_cannot_read_whole_and_plain_is_not_offered():
    each_case(
        _case_test_a_block_the_person_cannot_read_whole_and_plain_is_not_offered,
        "body",
        [
            "cd somewhere\nRemove-Item x",  # two lines are not one yes
            "   ",
            "x" * (run_blocks.MAX_RUN_CHARS + 1),
            "echo ok\x1b[2K; Remove-Item x",  # an escape that would hide the rest
            "echo ok\x03",
            "echo\tok",
            "echo ok\u200b; Remove-Item x",  # zero width
            "echo ok\u202e; Remove-Item x",  # right-to-left override
            "echo ok\u2066",
            "echo ok\u2028Remove-Item x",  # a line separator that is not \n
            "echo ok\x85",
        ],
    )


def test_the_line_is_kept_exactly_and_other_letters_are_fine():
    line = "Get-ChildItem 'C:\\Apps\\café ü' -Directory | Sort-Object LastWriteTime"
    found = run_blocks.commands_in(_reply(_block("powershell", line)), windows=True)
    assert found == [run_blocks.Command(line, run_blocks.POWERSHELL)]


def test_commands_come_in_the_replys_order_and_text_outside_a_block_is_never_one():
    reply = _reply(
        _block("powershell", "echo one"),
        _block("python", "print('no')"),
        _block("cmd", "echo two"),
        "Just type `echo not-a-block` yourself.",
    )
    assert [c.line for c in run_blocks.commands_in(reply, windows=True)] == ["echo one", "echo two"]


def test_the_last_reply_is_the_models_not_minnicodes_own_noted():
    messages = [
        {"role": "assistant", "content": "first"},
        {"role": "user", "content": "(I ran `x` myself.)"},
        {"role": "assistant", "content": "Noted.", "tool_calls": None},
    ]
    assert run_blocks.last_reply(messages) == "first"
    assert run_blocks.last_reply([{"role": "user", "content": "hi"}]) == ""
    assert run_blocks.last_reply([{"role": "assistant", "content": None}]) == ""


# --- the line under a reply ------------------------------------------------------------------


def test_a_reply_with_a_command_gets_a_line_naming_run(tmp_path):
    kind = "powershell" if WINDOWS else "bash"
    state, buf = _state(tmp_path, _reply(_block(kind, "echo one"), _block(kind, "echo two")))
    offer_run(state)
    out = buf.getvalue()
    assert f"{ui.RUN_MARK} /run runs: echo one" in out
    assert f"{ui.RUN_MARK} /run 2 runs: echo two" in out


def test_a_reply_with_no_command_gets_no_line(tmp_path):
    state, buf = _state(tmp_path, _reply(_block("python", "print(1)")))
    offer_run(state)
    assert buf.getvalue() == ""


def test_a_long_command_is_cut_in_the_hint_and_only_three_are_listed():
    commands = [run_blocks.Command(f"echo {n} " + "x" * 200, run_blocks.CMD) for n in range(5)]
    lines = run_blocks.hint_lines(commands, width=60)
    assert len(lines) == 4 and all(len(line) <= 60 for line in lines)
    assert lines[0].endswith("…") and lines[3] == "/run 4 to /run 5 run the others"


def test_printing_the_hint_runs_nothing(tmp_path, monkeypatch):
    ran = []
    monkeypatch.setattr(shell, "run_shell", lambda *a, **k: ran.append(a) or "exit code: 0\n")
    monkeypatch.setattr(shell, "run_powershell_line", lambda *a, **k: ran.append(a) or "")
    kind = "powershell" if WINDOWS else "bash"
    state, _ = _state(tmp_path, _reply(_block(kind, "echo one")))
    offer_run(state)
    assert ran == []


# --- /run ------------------------------------------------------------------------------------


@pytest.fixture
def runs(monkeypatch):
    """What /run started, without starting it: (how, command)."""
    seen = []

    def plain(root, command, **kw):
        seen.append(("shell", command))
        return f"exit code: 0\nran {command}"

    def powershell(root, command, **kw):
        seen.append(("powershell", command))
        return f"exit code: 0\nran {command}"

    monkeypatch.setattr(shell, "run_shell", plain)
    monkeypatch.setattr(shell, "run_powershell_line", powershell)
    return seen


def test_run_runs_the_first_command_and_run_n_the_nth(tmp_path, runs, monkeypatch):
    monkeypatch.setattr(run_blocks, "kinds_here", lambda windows=None: ("powershell", "cmd"))
    reply = _reply(_block("powershell", "Get-Date"), _block("cmd", "echo two"))
    state, buf = _state(tmp_path, reply)
    assert handle_command("/run", state) is True
    assert handle_command("/run 2", state) is True
    # a PowerShell line goes to PowerShell; `!` alone would hand it to cmd.exe
    assert runs == [("powershell", "Get-Date"), ("shell", "echo two")]
    out = buf.getvalue()
    assert "$ Get-Date" in out and "ran Get-Date" in out and "ran echo two" in out


def test_after_a_run_the_same_reply_is_still_the_one_run_reads(tmp_path, runs, monkeypatch):
    """A run adds MinniCode's own "Noted." to the conversation; /run 2 still means the reply."""
    monkeypatch.setattr(run_blocks, "kinds_here", lambda windows=None: ("cmd",))
    state, _ = _state(tmp_path, _reply(_block("cmd", "echo one"), _block("cmd", "echo two")))
    handle_command("/run", state)
    handle_command("/run 2", state)
    assert [command for _, command in runs] == ["echo one", "echo two"]


def test_the_output_goes_to_the_model_as_data_the_way_a_typed_command_does(tmp_path, runs):
    kind = "powershell" if WINDOWS else "bash"
    state, _ = _state(tmp_path, _reply(_block(kind, "echo one")))
    handle_command("/run", state)
    assert "I ran `echo one` myself" in state.messages[-2]["content"]
    assert "BEGIN COMMAND OUTPUT" in state.messages[-2]["content"]


def _case_test_run_says_why_when_there_is_nothing_to_run(tmp_path, runs, monkeypatch, arg, said):
    monkeypatch.setattr(run_blocks, "kinds_here", lambda windows=None: ("cmd",))
    blocks = [] if said.startswith("The last reply has no") else [_block("cmd", "echo one")]
    state, buf = _state(tmp_path, _reply(*blocks, _block("python", "print(1)")))
    handle_command(f"/run {arg}".strip(), state)
    assert said in buf.getvalue()
    assert runs == []


def test_run_says_why_when_there_is_nothing_to_run(tmp_path, runs, monkeypatch):
    each_case(
        _case_test_run_says_why_when_there_is_nothing_to_run,
        "arg, said",
        [
            ("", "The last reply has no one-line command to run."),
            ("2", "usage: /run [number]. The last reply has 1."),
            ("0", "usage: /run [number]. The last reply has 1."),
            ("all", "usage: /run [number]. The last reply has 1."),
            ("echo mine", "usage: /run [number]. The last reply has 1."),
        ],
        tmp_path=tmp_path,
        runs=runs,
        monkeypatch=monkeypatch,
    )


def test_run_before_any_reply_runs_nothing(tmp_path, runs):
    state, buf = _state(tmp_path)
    handle_command("/run", state)
    assert "no one-line command" in buf.getvalue() and runs == []


def test_a_refused_command_is_a_message_and_nothing_reaches_the_model(tmp_path):
    """The gate reads the line /run would run, as it reads `!` and every tool call."""
    (tmp_path / ".env").write_text("K=canary\n")
    kind, read = ("powershell", "Get-Content .env") if WINDOWS else ("bash", "cat .env")
    state, buf = _state(tmp_path, _reply(_block(kind, read)))
    before = len(state.messages)
    handle_command("/run", state)
    out = buf.getvalue()
    assert "secrets file" in out and "canary" not in out
    assert len(state.messages) == before


# --- where it is listed ----------------------------------------------------------------------


def test_run_is_in_the_menu_and_help_and_not_in_the_app():
    assert "/run" in SLASH_COMMANDS and len(COMMAND_HINTS["/run"]) <= 44
    from minni_code.cli import commands

    assert "/run [n]" in commands.HELP


# --- a whole session: the reply, its line, then /run for real -------------------------------


class _Client:
    """A model that answers every message with the same reply."""

    def __init__(self, reply):
        self.reply, self.asked = reply, []

    def turn_stream(self, messages, tools=None, tool_choice="auto", **kwargs):
        self.asked.append(messages[-1]["content"])
        yield (
            "done",
            {
                "message": {"role": "assistant", "content": self.reply, "tool_calls": None},
                "finish_reason": "stop",
                "usage": {"input_tokens": 10, "output_tokens": 5},
            },
        )


class _Reader:
    def __init__(self, lines):
        self.lines, self.mode = list(lines), "plain"

    def read(self, prompt=""):
        if not self.lines:
            raise EOFError
        return self.lines.pop(0)


def _session(monkeypatch, tmp_path, reply, lines):
    from minni_code.engine import session_life

    client = _Client(reply)
    monkeypatch.setattr(session_life, "DirectClient", lambda *a, **k: client)
    monkeypatch.setattr(session_life, "InputReader", lambda console, **kw: _Reader(lines))
    cfg = Config(provider="nvidia", model=None, root=str(tmp_path))
    assert session_life.run_session(cfg, save_sessions=False) == 0
    return client


def test_in_a_session_the_reply_is_followed_by_its_run_line_and_run_runs_it(
    monkeypatch, tmp_path, capsys
):
    """The real loop and a real shell: nothing runs with the reply; /run runs the line once."""
    marker = tmp_path / "ran.txt"
    if WINDOWS:
        kind, line = "powershell", "Add-Content ran.txt ok; Write-Output run-walk-done"
    else:
        kind, line = "bash", "echo ok >> ran.txt; echo run-walk-done"
    reply = _reply(_block(kind, line))
    client = _session(monkeypatch, tmp_path, reply, ["give me the command"])
    out = capsys.readouterr().out
    assert f"/run runs: {line}" in out
    assert not marker.exists()  # the reply and its line ran nothing
    assert client.asked == ["give me the command"]

    client = _session(monkeypatch, tmp_path, reply, ["give me the command", "/run"])
    out = capsys.readouterr().out
    assert marker.read_text().split() == ["ok"]
    assert out.index("/run runs:") < out.index(f"$ {line}") < out.rindex("run-walk-done")
    assert client.asked == ["give me the command"]  # /run asked the model nothing


def test_a_reply_with_no_command_adds_no_line_to_the_session(monkeypatch, tmp_path, capsys):
    _session(monkeypatch, tmp_path, "All good, nothing to run.", ["status?"])
    assert "/run" not in capsys.readouterr().out


def test_the_run_line_never_wraps_at_any_width(tmp_path):
    kind = "powershell" if WINDOWS else "bash"
    long = (
        "Get-ChildItem somewhere -Directory | Select-Object Name, LastWriteTime | Sort-Object Name"
    )
    for width in (40, 60, 80, 96, 120, 200):
        state, buf = _state(tmp_path, _reply(_block(kind, long), _block(kind, "echo two")), width)
        offer_run(state)
        lines = buf.getvalue().splitlines()
        assert lines[0] == "" and len(lines) == 3, (width, lines)  # a gap, then one line each
        assert all(len(line) < width for line in lines), (width, lines)
        assert lines[1].startswith(f"  {ui.RUN_MARK} /run runs: Get-ChildItem")
        assert lines[1].endswith("…") == (width < 120)
