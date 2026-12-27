import os
import re
import runpy
import subprocess
import tempfile
from pathlib import Path

# The suite must never touch the real ~/.minni_code: every test process gets
# its own throwaway home before minni_code is imported anywhere.
os.environ.setdefault("MINNI_CODE_HOME", tempfile.mkdtemp(prefix="minni_code_home_"))
# Claude Code's own folder (skills, commands): an empty one, never the developer's ~/.claude.
os.environ.setdefault("MINNICODE_CLAUDE_DIR", tempfile.mkdtemp(prefix="minni_claude_dir_"))
# No test signs in or reaches minniai.com: honoured only in a checkout (account.required).
os.environ["MINNICODE_NO_ACCOUNT"] = "1"
# A folder of tests may need the same for what it tests, in the engines a test starts too, so it
# is set here, before anything is imported, whichever tests run.
for _environment in sorted(Path(__file__).parent.glob("*/environment.py")):
    runpy.run_path(str(_environment))
# Run from Claude Code or the Claude app's terminal, the suite must still see a plain terminal
# (claude_host.inside_claude_code picks defaults from these); a test sets them itself.
os.environ.pop("CLAUDECODE", None)
os.environ.pop("CLAUDE_CODE_ENTRYPOINT", None)
os.environ.pop("CLAUDE_CODE_LAUNCHED_BY_SESSION_IDS", None)
# Nor does the caller's terminal reach a test: NO_COLOR made Rich drop colour and
# ui.can_draw_images say no, and banner tests failed; TERM_PROGRAM and WT_SESSION decide
# the banner's image. Cleared before any
# minni_code import, so a console made at import and every child engine see none of them.
# A test that needs one sets it itself.
os.environ.pop("NO_COLOR", None)
os.environ.pop("FORCE_COLOR", None)
os.environ.pop("CLICOLOR", None)
os.environ.pop("CLICOLOR_FORCE", None)
os.environ.pop("COLORTERM", None)
os.environ.pop("TERM_PROGRAM", None)
os.environ.pop("TERM_PROGRAM_VERSION", None)
os.environ.pop("WT_SESSION", None)
os.environ.pop("WT_PROFILE_ID", None)

import pytest  # noqa: E402

from minni_code import account as _account  # noqa: E402
from minni_code.core import notices as _notices  # noqa: E402

# No test opens a browser: a Google sign-in under test passes its own `open_browser`.
_account._open_browser = lambda url: False
# Nor asks minniai.com which sign-ins are on, unless it brings its own fake service: with
# none, Google is off and the email ways are on. (Guarding only google_on is not enough:
# the sign-in reads methods(), and tests break when minniai.com offers Google only.)
_methods = _account.methods
_OFFLINE_WAYS = {"google": False, "password": True, "signup": True}
_account.methods = lambda http=None: _methods(http) if http is not None else dict(_OFFLINE_WAYS)

# Nor a real notice on the screen, in this process or in an engine a test starts: the switch inside
# show_notice, inherited through the environment.
os.environ[_notices.NO_NOTICES_ENV] = "1"


@pytest.fixture
def tmp_path(tmp_path_factory):
    """A plain project folder; the root guardrails no longer require a
    specific name."""
    root = tmp_path_factory.mktemp("case") / "project"
    root.mkdir()
    return root


@pytest.fixture(autouse=True)
def nothing_plugged_in():
    """Every test starts as the terminal does, with nothing plugged in (extensions.py). A folder
    of tests that needs more plugs it in from its own conftest."""
    from minni_code import extensions

    extensions.unplug()
    yield
    extensions.unplug()


@pytest.fixture(autouse=True)
def no_real_local_setup(monkeypatch):
    """The local model setup can install Ollama, start it and download gigabytes. No test
    does that to the computer it runs on: without a stand-in machine there is none."""
    from minni_code.install import local_setup

    monkeypatch.setattr(local_setup, "this_machine", lambda: None)


@pytest.fixture(autouse=True)
def no_terminal_probe(monkeypatch):
    """The banner asks Windows or the terminal whether it draws images (ui._sixel_by_probe).
    A test run inside Windows Terminal would get the icon; no test depends on where it runs.
    tests/cli/test_banner_logo.py tests the probe itself."""
    from minni_code.cli import ui

    monkeypatch.setattr(ui, "_sixel_by_probe", lambda: False)


@pytest.fixture(autouse=True)
def no_remembered_claude_model(monkeypatch):
    """The status line names the Claude model an earlier session saw (claudecli.known_model),
    read from the home once per process: tests share a home, so none reads it unless it asks."""
    from minni_code.llm import claudecli

    # raising=False: the public repo's claudecli.py is a stand-in that remembers nothing.
    monkeypatch.setattr(claudecli, "_SEEN", [None], raising=False)


@pytest.fixture(autouse=True)
def no_claude_signed_in(monkeypatch):
    """A test machine may have Claude Code signed in, and the Models screen asks it. A test of
    the Claude row passes its own answer (models_screen.run(claude=...))."""
    from minni_code.cli import models_screen
    from minni_code.llm import claudecli

    monkeypatch.setattr(models_screen, "_claude_status", lambda: (False, claudecli.INSTALL_HELP))


@pytest.fixture
def claude_plan_on(monkeypatch):
    """MinniCode on a Claude plan's sign-in is switched off (config.CLAUDE_PLAN); its code and
    these tests of it stay. A file or test of it asks for this."""
    from minni_code.core import config

    monkeypatch.setattr(config, "CLAUDE_PLAN", True)


@pytest.fixture(autouse=True)
def no_key_read_left_over():
    """keys.py remembers what a run read, so macOS asks once per run; tests share a process."""
    from minni_code.core import keys

    keys._READ.clear()
    keys._SAID.clear()
    keys.UNREAD.clear()
    yield
    keys._READ.clear()
    keys._SAID.clear()


@pytest.fixture(autouse=True)
def no_one_shot_left_over(monkeypatch):
    """A session started with -p sets it for the process; tests share one."""
    from minni_code.tools import shell

    monkeypatch.setattr(shell, "ONE_SHOT", False)


@pytest.fixture(autouse=True)
def no_wsl_bash(monkeypatch):
    """On many Windows machines PATH finds WSL's bash.exe before Git Bash, and the shell gate
    refuses it (shell._bash_is_wsl). No test depends on which one this machine has;
    tests/tools/test_shell_closed_gaps.py sets it."""
    from minni_code.tools import shell

    monkeypatch.setattr(shell, "_bash_is_wsl", lambda: False)


@pytest.fixture(autouse=True)
def no_menu_key_guard(monkeypatch):
    """An approval menu takes no answer in its first half second (input.KEY_GUARD_S); tests
    send their keys at once. A test of the guard sets it back. Whatever a menu kept of a typed
    line is cleared afterwards, so it never reaches the next test."""
    from minni_code.cli import input as input_mod
    from minni_code.core import interrupt

    monkeypatch.setattr(input_mod, "KEY_GUARD_S", 0.0)
    yield
    interrupt.take_leftover()


@pytest.fixture(autouse=True)
def no_facts_nudge(request, monkeypatch):
    """The once-a-session request to save what was learned about a project (project_facts.py)
    adds a model call to a turn that did real work. Tests script their model call by call, so
    everywhere but its own file the step is off: a turn makes exactly the calls its script
    holds. tests/memory/test_project_facts.py is where it runs, and
    tests/memory/test_learned_text.py, which checks that its words carry nothing a repo wrote."""
    if request.module.__name__.rsplit(".", 1)[-1] in ("test_project_facts", "test_learned_text"):
        return
    from minni_code.memory import project_facts

    monkeypatch.setattr(project_facts, "due", lambda *_a, **_k: False)


@pytest.fixture(autouse=True)
def no_key_facts_read(request, monkeypatch):
    """A session with an OpenRouter key reads what OpenRouter says about it at launch
    (llm/key_facts.refresh_soon). No test reaches openrouter.ai: everywhere but its own file the
    read is off. tests/llm/test_key_facts.py stands in for OpenRouter's reply."""
    if request.module.__name__.rsplit(".", 1)[-1] == "test_key_facts":
        return
    from minni_code.llm import key_facts

    monkeypatch.setattr(key_facts, "refresh_soon", lambda *_a, **_k: None)


@pytest.fixture(autouse=True)
def no_real_uv(monkeypatch):
    """`minnicode update` and `uninstall` on Windows run uv on MinniCode's own install, and a
    uv run while MinniCode is open deletes the tool's packages (winuv.py). No test reaches the
    computer's uv, downloads uv, or leaves a helper behind; tests/install/test_winuv.py stands in
    for each piece. An exe install moves to uv only in a test that asks for it."""
    from minni_code.install import winuv

    def refused(*_a, **_k):
        raise RuntimeError("tests never run the real uv")

    monkeypatch.setattr(winuv, "find_uv", lambda: None)
    monkeypatch.setattr(winuv, "get_uv", refused)
    monkeypatch.setattr(winuv, "tool_dirs", refused)
    monkeypatch.setattr(winuv, "_spawn_after_exit", refused)
    monkeypatch.setattr(winuv, "exe_install_moves", lambda exe: False)


@pytest.fixture(autouse=True)
def no_leftover_typing():
    """What a test typed into the Esc watcher (a steering draft, a queued message) is the
    module's state; it must never become the next test's prompt or steering message."""
    from minni_code.core import interrupt

    interrupt.take_leftover()
    interrupt.WATCHER.fired.clear()  # a failed Esc test must not interrupt every later test
    yield
    interrupt.take_leftover()
    interrupt.WATCHER.fired.clear()


@pytest.fixture(autouse=True)
def no_reader_left_active():
    """The session's line reader (input.set_active_reader) is module state, and it answers every
    approval while it is set. One left by a test, or by a session a test started, must never
    answer the next test's."""
    from minni_code.cli.input import set_active_reader

    set_active_reader(None)
    yield
    set_active_reader(None)


@pytest.fixture(autouse=True)
def no_leftover_editor_state():
    """The unsaved-files list (fs._UNSAVED) and the editor's Problems check
    (agent.PROBLEMS_CHECK) are module state set by `minnicode serve`; a test that set them,
    or failed before resetting them, must never hand them to the next test."""
    from minni_code.engine import agent
    from minni_code.tools import fs

    fs._UNSAVED = frozenset()
    agent.PROBLEMS_CHECK = None
    yield
    fs._UNSAVED = frozenset()
    agent.PROBLEMS_CHECK = None


@pytest.fixture(autouse=True)
def no_notes_gate_left_over():
    """The question about a project's own notes (notes_trust._GATE) is module state a session
    sets when it starts. Left by a served session whose MINNI.md nobody said yes to, it kept
    every later test's project notes out of the prompt."""
    from minni_code.memory import notes_trust

    notes_trust._GATE = None
    yield
    notes_trust._GATE = None


@pytest.fixture(autouse=True)
def isolated_home(monkeypatch, tmp_path_factory):
    """A fresh MinniCode home per test, so settings/sessions/history from one
    test can never leak into another (or into the real ~/.minni_code)."""
    return fresh_home(monkeypatch, tmp_path_factory.mktemp("home"))


def fresh_state():
    """The module state the autouse fixtures clear before a test; tests.cases runs it before
    every row of a folded table too, so a row starts as a test did."""
    from minni_code.cli.input import set_active_reader
    from minni_code.core import interrupt, keys
    from minni_code.engine import agent
    from minni_code.memory import notes_trust
    from minni_code.tools import fs

    set_active_reader(None)
    notes_trust._GATE = None
    keys._READ.clear()
    keys._SAID.clear()
    keys.UNREAD.clear()
    interrupt.take_leftover()
    interrupt.WATCHER.fired.clear()
    fs._UNSAVED = frozenset()
    agent.PROBLEMS_CHECK = None


def fresh_home(monkeypatch, home):
    """isolated_home's body, for a given folder; tests.cases gives every row of a folded table
    its own, as the separate tests had."""
    from minni_code.cli import input as input_module
    from minni_code.core import config as config_module
    from minni_code.core import events
    from minni_code.engine import sessions
    from minni_code.tools import todo as todo_module

    todo_module.mark_message_start(None)  # no message running: the whole list shows
    # The list itself is module state too: a test's todos must never show under the next
    # test's spinner (`-m ui` in one process), nor its listeners hear the change.
    todo_module._TODOS.clear()
    todo_module._LISTENERS.clear()
    # Nor does a session that a test left open save itself at the next test's steps, in its folder.
    monkeypatch.setattr(events, "_SUBSCRIBERS", [])
    monkeypatch.setenv("MINNI_CODE_HOME", str(home))
    from minni_code.memory import signing

    signing.reset()  # each test's home has its own memory signing key
    # Run tracking reads the orchestrator CLI's home. A test must never read the
    # developer's real ~/.minni, so it gets an empty one: tracking is off by default.
    monkeypatch.setenv("MINNI_HOME", str(home / "minni-cli-home"))
    monkeypatch.setenv("MINNI_API_URL", "http://127.0.0.1:9")
    for name in ("MINNI_RUN_ID", "MINNI_RUN_PARENT", "MINNI_RUN_TITLE", "MINNI_RUN_BRANCH"):
        monkeypatch.delenv(name, raising=False)
    # A test run inside a child agent (safety/child_rules.py) must not run every test as a child.
    for name in [n for n in os.environ if re.fullmatch(r"MINNI_[A-Z]+_CHILD", n)]:
        monkeypatch.delenv(name)  # core/child_agent.py: any name makes this a child agent
    monkeypatch.setattr(config_module, "USER_CONFIG_DIR", home)
    monkeypatch.setattr(config_module, "USER_ENV_PATH", home / ".env")
    monkeypatch.setattr(config_module, "USER_CONFIG_PATH", home / "config.json")
    monkeypatch.setattr(config_module, "USER_MEMORY_PATH", home / "MINNI.md")
    from minni_code.tools import fs as fs_module

    # The notes folders one test opened (fs.allow_notes) are never open in the next.
    monkeypatch.setattr(fs_module, "_NOTES", frozenset())
    monkeypatch.setattr(fs_module, "_NOTES_OF", {})
    monkeypatch.setattr(fs_module, "_TOP_OF", {})
    monkeypatch.setattr(sessions, "SESSIONS_DIR", home / "sessions")
    monkeypatch.setattr(input_module, "HISTORY_PATH", home / "history")
    # Never a real catalog fetch: a session's background refresh of model limits is a no-op.
    from minni_code.llm import limits as limits_module

    monkeypatch.setattr(limits_module.ModelLimits, "refresh_in_background", lambda self, f: None)
    # Never the developer's real Claude Code config: MCP reads its server list (mcp/external.py).
    from minni_code.mcp import external as mcp_external

    monkeypatch.setattr(mcp_external, "CLAUDE_USER_CONFIG", home / ".claude.json")
    # Nor any other tool's (Cursor, VS Code, Windsurf, Gemini CLI, Codex, Claude Desktop).
    monkeypatch.setattr(mcp_external, "HOME", home)
    monkeypatch.setattr(mcp_external, "APP_DATA", home / "appdata")
    monkeypatch.delenv("CODEX_HOME", raising=False)
    monkeypatch.delenv("COPILOT_HOME", raising=False)
    # Never the developer's real credential store: sign-in tokens go to the test home's file.
    monkeypatch.setenv("MINNI_CODE_TOKEN_STORE", "file")
    from minni_code.mcp import tokens as mcp_tokens

    mcp_tokens.reset()
    # Never the developer's real Apps & features entry: an update writes the Setup install's
    # DisplayVersion (selfmanage.set_setup_version) under this key.
    from minni_code.install import selfmanage

    monkeypatch.setattr(
        selfmanage, "SETUP_UNINSTALL_KEY", r"Software\MinniCodeTests\NoSuchUninstallKey"
    )
    # Never the developer's real browser: /mcp login github opened GitHub's new-token page in
    # Chrome on every full run.
    from minni_code.mcp import oauth

    monkeypatch.setattr("webbrowser.open", lambda *a, **k: True)
    monkeypatch.setattr(oauth, "open_browser", lambda *a, **k: True)
    return home


def _git(cwd, *args):
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True)


@pytest.fixture
def repo(tmp_path):
    """A real local git repo with one commit, branch forced to 'main'
    regardless of the local git install's default branch name."""
    root = tmp_path
    _git(root, "init", "-q")
    _git(root, "config", "user.email", "test@example.com")
    _git(root, "config", "user.name", "Test")
    (root / "hello.txt").write_text("hi\n")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "initial commit")
    _git(root, "branch", "-M", "main")
    return root


@pytest.fixture
def bare_remote(tmp_path):
    """A local bare repo standing in for 'origin' -- real git push/fetch
    over a file:// URL, no network or GitHub credentials involved."""
    remote = tmp_path / "remote.git"
    subprocess.run(["git", "init", "-q", "--bare", str(remote)], check=True, capture_output=True)
    return remote


def pytest_collection_modifyitems(config, items):
    """The `ui` and `slow` markers (tests/slow_rules.py, tests/slow_tests.txt)."""
    from pathlib import Path

    from tests.slow_rules import is_ui

    listed = Path(__file__).with_name("slow_tests.txt").read_text(encoding="utf-8")
    slow = {line for line in listed.splitlines() if line and not line.startswith("#")}
    for item in items:
        if is_ui(item.nodeid.replace("\\", "/")):
            item.add_marker(pytest.mark.ui)
        if item.nodeid.replace("\\", "/") in slow:
            item.add_marker(pytest.mark.slow)
