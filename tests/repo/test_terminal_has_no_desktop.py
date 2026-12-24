"""The terminal holds no feature of MinniCode Desktop, and nothing in its environment turns one on.
Every switch Desktop, a fleet or
an old development checkout ever set is set here, and the real program is started with them, as a
person's shell could.

The suite runs it on this checkout (`python -m minni_code`). It also runs on a program that is
installed or built (the wheel: tests/integration/wheel_build.mjs; the exe: release.py):

    python tests/repo/test_terminal_has_no_desktop.py <program> [its first arguments]
    python tests/repo/test_terminal_has_no_desktop.py --desktops-own <MinniCode.exe>

`--desktops-own`: Desktop starts that same exe as its engine, so there `serve` refuses only a
terminal. Everything else must hold for it too: typed in a terminal it is the terminal.

No model, key or network: the model is a stand-in on 127.0.0.1, and the scratch home holds a
sign-in saved a moment before, which MinniCode takes without asking minniai.com."""

import json
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
PROGRAM_ENV = "TERMINAL_UNDER_TEST"  # a JSON list; this test's own, read by nothing else
DESKTOPS_OWN_ENV = "TERMINAL_UNDER_TEST_IS_DESKTOPS"
PROGRAM = json.loads(os.environ.get(PROGRAM_ENV) or "null") or [sys.executable, "-m", "minni_code"]
ELSEWHERE = bool(os.environ.get(PROGRAM_ENV))
DESKTOPS_OWN = os.environ.get(DESKTOPS_OWN_ENV) == "1"
CLOSED = "minnicode_" + "desktop"

# What turned Desktop's features on in an engine Desktop started, or in a development checkout.
DESKTOP = {
    "MINNICODE_DESKTOP": "1",
    "MINNICODE_TERMINAL_FLEET": "1",
    "MINNICODE_BROWSER_MCP": "http://127.0.0.1:9/mcp",
    "MINNICODE_BROWSER_TOKEN": "token-for-a-browser-that-is-not-there",
}
TICKED = "npm install left-pad --dry-run --offline"
# What a fleet sets in its child agents.
CHILD = {
    "MINNI_FLEET_CHILD": "x",
    "MINNI_FLEET_ROOM": "1",
    "MINNI_FLEET_HANDOFF": "1",
    "MINNI_FLEET_OUTSIDE": "1",
    "MINNI_FLEET_TASK_LIST": "python -m pytest",
    "MINNI_FLEET_ALLOWED": json.dumps([TICKED]),
    "MINNI_FLEET_TOOLS": "read,edit,shell",
    "MINNI_FLEET_MCP": "{}",
    "MINNI_FLEET_PLUGINS": "[]",
    "MINNI_FLEET_NOTES": "{}",
}
EVERY = {**DESKTOP, **CHILD}
SIGN_IN = (
    "from minni_code import account; "
    "account._keep({'email': 'tester@example.com', 'refresh_token': 'not-a-real-token'})"
)

SERVE_REFUSED = "minnicode serve is for MinniCode Desktop. Run `minnicode` for the terminal."
FLEET_LINE = "Agent fleets are in MinniCode Desktop: open its Fleet tab."
# Tools only Desktop's sessions and a fleet's agents have, by how their names start.
CLOSED_TOOL = re.compile(
    r"\b(?:room_|safe_room_|step_output\b|browser_|fleet|playbook|pipeline)\w*"
)
# Desktop's features by name, in what the terminal shows or tells the model about itself.
CLOSED_WORDS = re.compile(
    r"/fleet|safe room|\bfleets?\b|\bpipelines\b|\bplaybooks?\b|night shift|\bbacklog\b|merge queue"
    r"|MinniBrowser|review pane",
    re.IGNORECASE,
)
# How a section of Desktop's help names the guide it is from (scripts/render/render_help.py).
CLOSED_GUIDES = ("(Desktop guide", "(Desktop runbook", "(Fleets guide")

checkout_only = pytest.mark.skipif(ELSEWHERE, reason="looks inside this checkout's own modules")


class Terminal:
    """The program under test in a scratch home and project, on a stand-in model."""

    def __init__(self, folder: Path, script: list, switches: dict):
        from tests.scenarios.harness import MODEL, StandIn

        self.stand_in = StandIn(script)
        self.home, self.project = folder / "home", folder / "work"
        claude = folder / "claude"
        for made in (self.home, self.project, claude):
            made.mkdir(parents=True)
        config = {
            "local_port": self.stand_in.port,
            "local_model": MODEL,
            "start_provider": "local",
            "github_prompt": "never",
            "memory_capture": "off",
            # Answered before, so the helper reads what it may without a person to ask.
            "helper_reads_errors": True,
        }
        (self.home / "config.json").write_text(json.dumps(config), encoding="utf-8")
        ours = ("MINNI", "PYTHONPATH", "PYTEST", "TERMINAL_UNDER_TEST")
        self.env = {
            **{k: v for k, v in os.environ.items() if not k.upper().startswith(ours)},
            "MINNI_CODE_HOME": str(self.home),
            "MINNI_CODE_TOKEN_STORE": "file",
            "MINNICODE_CLAUDE_DIR": str(claude),
            "MINNICODE_NO_NOTICES": "1",  # nor the check for a newer release
            "PYTHONUTF8": "1",
            **switches,
        }
        # Signed in just now, written by MinniCode's own writer into this home's file: a built or
        # installed program takes it without asking minniai.com (account.check), and ignores
        # MINNICODE_NO_ACCOUNT, which only a development checkout honours.
        subprocess.run(
            [sys.executable, "-c", SIGN_IN],
            env={k: v for k, v in self.env.items() if k not in DESKTOP and k not in CHILD},
            check=True,
            timeout=60,
        )

    def run(self, *args, typed: str = "", program=None) -> subprocess.CompletedProcess:
        return subprocess.run(
            [*(program or PROGRAM), *args],
            input=typed,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=self.env,
            cwd=self.project,
            timeout=120,
        )

    def results(self) -> dict:
        """{tool: what its calls answered}, from the messages the model was sent."""
        names, found = {}, {}
        messages = self.stand_in.bodies[-1]["messages"] if self.stand_in.bodies else []
        for message in messages:
            for call in message.get("tool_calls") or []:
                names[call["id"]] = call["function"]["name"]
            if message.get("role") == "tool":
                name = names.get(message.get("tool_call_id"), "")
                found[name] = found.get(name, "") + str(message.get("content") or "") + "\n"
        return found


@pytest.fixture
def terminal():
    """terminal(switches, script) -> Terminal. Its folder is short: the banner prints the path."""
    made = []

    def make(switches: dict, script: list = ()) -> Terminal:
        folder = tempfile.TemporaryDirectory(prefix="minni-term-", ignore_cleanup_errors=True)
        found = Terminal(Path(folder.name), list(script), switches)
        made.append((found, folder))
        return found

    yield make
    for found, folder in made:
        found.stand_in.close()
        folder.cleanup()


def _in_a_console(terminal: Terminal, *args) -> tuple:
    """(what it printed, its exit code) in a Windows pseudo-console."""
    from winpty import PtyProcess

    proc = PtyProcess.spawn(
        [*PROGRAM, *args], cwd=str(terminal.project), env=terminal.env, dimensions=(30, 200)
    )
    text, end = "", time.monotonic() + 60
    while time.monotonic() < end:
        try:
            text += proc.read(4096)
        except EOFError:
            break
    if proc.isalive():
        proc.terminate(force=True)
    return re.sub(r"\x1b\[[0-?]*[ -/]*[@-~]", "", text), proc.exitstatus


def test_serve_is_refused(terminal):
    hello = '{"type": "hello", "protocol": 1, "app_version": "test", "resume": null}\n'
    for switches in ({}, EVERY):
        here = terminal(switches)
        if DESKTOPS_OWN:
            printed, code = _in_a_console(here, "serve", "--control")
            assert SERVE_REFUSED in printed and code == 2, printed
            continue
        for args in (
            ("serve", "--control"),
            ("serve", "--session", "--root", str(here.project)),
            ("serve",),
        ):
            done = here.run(*args, typed=hello)
            assert done.returncode == 2, (args, done)
            assert done.stdout == "", args  # not one line of the app's protocol
            assert done.stderr.strip() == SERVE_REFUSED, args


def test_the_commands_and_the_help_name_nothing_of_desktops(terminal):
    typed = "/fleet\n/fleet go\n/fleet status\n/help\n/help all\n/exit\n"
    for switches in ({}, DESKTOP):
        done = terminal(switches).run("--no-save", typed=typed)
        assert done.returncode == 0, done
        lines = [line.lstrip("> ").rstrip() for line in done.stdout.splitlines()]
        assert lines.count(FLEET_LINE) == 3, done.stdout
        rest = "\n".join(line for line in lines if line != FLEET_LINE)
        assert "/settings" in rest  # the help did print
        named = [line for line in rest.splitlines() if CLOSED_WORDS.search(line)]
        # The terminal's own /skills line calls a skill a Markdown playbook.
        assert [line for line in named if not line.lstrip().startswith("/skills")] == []


ASKS = [
    {"tool": "minnicode_state", "args": {"what": "fleet"}},
    {"tool": "minnicode_state", "args": {"what": "setup"}},
    {"tool": "minnicode_help", "args": {"query": "start a fleet of agents"}},
    {"tool": "minnicode_help", "args": {"query": "Safe Room"}},
    {"tool": "minnicode_help", "args": {"query": "make a pipeline and schedule it"}},
    {"tool": "minnicode_help", "args": {"query": "backlog night shift merge queue"}},
    {"tool": "minnicode_help", "args": {"query": "review pane accept reject"}},
    {"tool": "room_post", "args": {"text": "hello"}},
    {"tool": "safe_room_status", "args": {}},
    {"tool": "step_output", "args": {"data": {}}},
    {"tool": "browser_navigate", "args": {"url": "http://127.0.0.1:9/"}},
    {"text": "Done."},
]


def test_the_model_gets_no_desktop_tool_and_the_helper_knows_nothing_of_desktops(terminal):
    here = terminal(DESKTOP, ASKS)
    done = here.run("--no-save", "-p", "hello")
    assert done.returncode == 0, done
    for body in here.stand_in.bodies:
        assert CLOSED_TOOL.findall(json.dumps(body["tools"])) == []
    first = "\n".join(str(m.get("content") or "") for m in here.stand_in.bodies[0]["messages"])
    assert CLOSED_TOOL.findall(first) == []
    assert not re.search(r"safe room:|MinniBrowser", first)

    said = here.results()
    fleet, _, setup = said["minnicode_state"].partition("BEGIN UNTRUSTED")
    assert "Tool error: what must be one of setup, problems, reports." in fleet
    assert "in the terminal" in fleet + setup
    for guide in CLOSED_GUIDES:
        assert guide not in said["minnicode_help"]
    for name in ("room_post", "safe_room_status", "step_output", "browser_navigate"):
        assert re.search(r"(?i)tool error|unknown tool|not available", said[name]), said[name]


CHILD_CALLS = [
    {"tool": "write_file", "args": {"path": "made.txt", "content": "x"}},
    {"tool": "run_shell", "args": {"command": "mkdir made-by-shell"}},
    {"tool": "run_shell", "args": {"command": TICKED}},
]


def test_a_childs_switches_offer_nothing_and_run_nothing_unasked(terminal):
    """Set by a person's shell, a fleet's switches may only take tools away: the edits and ticked
    commands a plan's approval covers are Desktop's to let through. One call a run: a
    run nobody watches ends at the first call that needs a yes."""
    for call in CHILD_CALLS:
        here = terminal(EVERY, [call])
        here.run("--no-save", "-p", "hello")
        assert here.stand_in.bodies  # the model was asked, and made its call
        for body in here.stand_in.bodies:
            assert CLOSED_TOOL.findall(json.dumps(body["tools"])) == []
        assert sorted(p.name for p in here.project.iterdir()) == [], call
        assert "exit code" not in here.results().get("run_shell", ""), call


LOADED = """
import atexit, json, pkgutil, importlib, sys
out, args = sys.argv[1], sys.argv[2:]
def seen():
    open(out, "w").write(json.dumps([n for n in sys.modules if n.startswith({closed!r})]))
atexit.register(seen)
sys.argv = ["minnicode", *args]
import minni_code
if args:
    from minni_code.__main__ import main
    main()
for found in pkgutil.walk_packages(minni_code.__path__, "minni_code."):
    if "_vendor" not in found.name and not found.name.endswith("__main__"):
        importlib.import_module(found.name)
"""


def test_no_module_of_desktops_is_loaded(terminal):
    if PROGRAM[1:] != ["-m", "minni_code"]:
        pytest.skip("only a Python can be asked what it loaded")
    script = LOADED.format(closed=CLOSED)
    for switches, args, steps in (
        (DESKTOP, ["--no-save", "-p", "hello"], ASKS),
        (EVERY, ["--no-save", "-p", "hello"], []),
        (EVERY, [], []),  # every module of the open engine, imported
    ):
        here = terminal(switches, steps)
        out = here.home / "loaded.json"
        done = here.run("-c", script, str(out), *args, program=PROGRAM[:1])
        assert done.returncode == 0, done
        assert json.loads(out.read_text()) == [], args


@checkout_only
def test_every_switch_there_is_is_set_here():
    """A new switch joins the lists above, so what it does in a plain terminal is looked at."""
    named = re.compile(r"\b(?:MINNI_FLEET_[A-Z]+(?:_[A-Z]+)*|MINNICODE_(?:DESKTOP|BROWSER_\w+))\b")
    found = set()
    for path in (ROOT / "src").rglob("*.py"):
        found |= set(named.findall(path.read_text(encoding="utf-8")))
    assert found and found <= set(EVERY)


@checkout_only
def test_the_slash_menu_names_nothing_of_desktops(monkeypatch):
    from minni_code.cli import input as input_mod

    for name, value in DESKTOP.items():
        monkeypatch.setenv(name, value)
    shown = [f"{c} {input_mod.COMMAND_HINTS.get(c, '')}" for c in input_mod.SLASH_COMMANDS]
    assert [line for line in shown if CLOSED_WORDS.search(line)] == []
    assert "/fleet" not in input_mod.shown_commands() and "/fleet" not in input_mod.COMMAND_HINTS


def _main(argv: list) -> int:
    own = argv[:1] == ["--desktops-own"]
    program = argv[1:] if own else argv
    if not program:
        print(__doc__)
        return 2
    os.environ[PROGRAM_ENV] = json.dumps(program)
    os.environ[DESKTOPS_OWN_ENV] = "1" if own else ""
    here = str(Path(__file__).resolve())
    config = ["-c", str(ROOT / "pyproject.toml"), "--rootdir", str(ROOT)]
    return pytest.main([here, *config, "-q", "-m", "", "-p", "no:cacheprovider"])


if __name__ == "__main__":
    sys.exit(_main(sys.argv[1:]))
