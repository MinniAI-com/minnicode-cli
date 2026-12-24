"""Must-hold rules and the user's hooks (custom/checks.py, custom/hooks.py): the code refuses or
reminds, whatever the model does."""

import argparse
import io
import json
import os
import sys

import pytest
from rich.console import Console

from minni_code.cli import commands as commands_mod
from minni_code.cli.commands import SessionState
from minni_code.core import config as config_module
from minni_code.custom import checks, hooks, instructions, levels
from minni_code.engine import agent
from minni_code.memory import notes_trust
from minni_code.safety import AutoApprove
from minni_code.tools import instruction_tools


@pytest.fixture(autouse=True)
def fresh(tmp_path, monkeypatch):
    monkeypatch.setenv("MINNI_CODE_HOME", str(tmp_path / "home"))
    monkeypatch.setattr(config_module, "USER_CONFIG_DIR", tmp_path / "home")
    monkeypatch.setattr(config_module, "USER_CONFIG_PATH", tmp_path / "home" / "config.json")
    monkeypatch.setattr(notes_trust, "_GATE", None)
    levels.unpin()
    checks.clear_session()
    root = tmp_path / "proj"
    (root / "migrations").mkdir(parents=True)
    (root / "a.py").write_text("x = 1\n")
    monkeypatch.chdir(root)
    yield
    levels.unpin()
    instruction_tools.bind(None)


def cfg_here():
    cfg = config_module.load_config(argparse.Namespace(), notes_in_home=True)
    instruction_tools.bind(cfg)
    return cfg


def run(cfg, name, args, auto=None):
    console = Console(file=io.StringIO(), width=200)
    auto = auto or AutoApprove(auto_mode=True, root=cfg.root)
    return agent._execute_tool(console, cfg, auto, name, args), console.file.getvalue()


def test_never_run_refuses_as_written_and_as_the_shell_reads_it_in_auto_mode():
    cfg = cfg_here()
    instructions.save(
        cfg, "Never force-push.", "user", checks=(("forbid_command", "git push --force"),)
    )
    # cmd.exe drops a caret, so `--fo^rce` is --force there; a POSIX shell keeps it
    caret = ("git push --fo^rce",) if os.name == "nt" else ()
    for command in ("git push --force origin x", 'git push "--force"', *caret):
        result, shown = run(cfg, "run_shell", {"command": command})
        assert result.startswith("Tool error: refused by your standing instruction"), command
        assert "never-force-push" in result
    assert checks.FIRED and checks.FIRED[0][1] == "forbid_command"


def test_never_edit_refuses_a_matching_path_and_lets_others_through():
    cfg = cfg_here()
    instructions.save(
        cfg, "Do not touch migrations.", "project", checks=(("forbid_edit", "migrations/*"),)
    )
    result, _ = run(cfg, "write_file", {"path": "migrations/0002.py", "content": "y\n"})
    assert "refused by your standing instruction" in result
    assert not os.path.exists("migrations/0002.py")
    result, _ = run(cfg, "write_file", {"path": "b.py", "content": "y\n"})
    assert "refused" not in result and os.path.exists("b.py")


def test_require_command_reminds_after_an_edit_until_it_ran():
    cfg = cfg_here()
    instructions.save(cfg, "Lint before done.", "user", checks=(("require_command", "ruff"),))
    checks.start_turn()
    assert checks.unmet(cfg) == []  # nothing changed this turn: nothing asked
    checks.record(cfg, "edit_file", {"path": "a.py"}, failed=False)
    assert [r.name for r, _ in checks.unmet(cfg)] == ["lint-before-done"]
    checks.record(cfg, "run_shell", {"command": "ruff check a.py"}, failed=False)
    assert checks.unmet(cfg) == []
    checks.record(cfg, "edit_file", {"path": "a.py"}, failed=False)  # a later edit counts again
    assert checks.unmet(cfg)


def test_require_tests_needs_run_tests_after_the_last_edit():
    cfg = cfg_here()
    instructions.save(cfg, "Test it.", "user", checks=(("require_tests", "run_tests"),))
    checks.start_turn()
    checks.record(cfg, "write_file", {"path": "a.py"}, failed=False)
    assert checks.unmet(cfg)
    checks.record(cfg, "run_tests", {}, failed=False)
    assert checks.unmet(cfg) == []


def test_the_turn_goes_on_with_the_reminder_at_most_twice(monkeypatch):
    cfg = cfg_here()
    instructions.save(cfg, "Lint.", "user", checks=(("require_command", "ruff"),))
    calls = []

    def fake_stream(console, client, messages, tools, provider, model, max_tokens=None):
        calls.append(1)
        if len(calls) == 1:
            call = {
                "id": "c1",
                "type": "function",
                "function": {
                    "name": "write_file",
                    "arguments": json.dumps({"path": "c.py", "content": "z\n"}),
                },
            }
            return {
                "message": {"content": "", "tool_calls": [call]},
                "finish_reason": "tool_calls",
                "usage": {},
            }
        return {"message": {"content": "Done."}, "finish_reason": "stop", "usage": {}}

    monkeypatch.setattr(agent.ui, "stream_assistant", fake_stream)
    console = Console(file=io.StringIO(), width=200)
    messages = [{"role": "system", "content": "s"}, {"role": "user", "content": "write c.py"}]
    auto = AutoApprove(auto_mode=True, root=cfg.root)
    assert agent._run_tool_loop(console, cfg, object(), auto, messages, {}, None) is True
    nudges = [m for m in messages if m["role"] == "user" and "lint" in str(m["content"])]
    assert len(nudges) == checks.MAX_NUDGES
    assert "standing instruction asks for more" in console.file.getvalue()


def test_slash_add_takes_enforced_flags_and_the_view_shows_them():
    cfg = cfg_here()
    console = Console(file=io.StringIO(), width=200)
    state = SessionState(console, cfg, None, AutoApprove(root=cfg.root), [{"role": "system"}], {})
    commands_mod.handle_command(
        '/instructions add --never-run "rm -rf" --require-tests Be careful.', state
    )
    saved = instructions.active(cfg)[0]
    assert ("forbid_command", "rm -rf") in saved.checks
    assert ("require_tests", "run_tests") in saved.checks
    commands_mod.handle_command("/instructions", state)
    view = console.file.getvalue()
    assert "enforced: forbid command 'rm -rf'" in view and "enforced: require tests" in view


def write_hooks(items):
    os.makedirs(os.path.dirname(hooks.path()), exist_ok=True)
    with open(hooks.path(), "w", encoding="utf-8") as f:
        json.dump({"hooks": items}, f)


PY = f'"{sys.executable}"'


def test_a_before_tool_hook_refuses_on_a_non_zero_exit():
    cfg = cfg_here()
    write_hooks(
        [
            {
                "on": "before_tool",
                "tool": "run_shell",
                "match": "git push*",
                "run": f"{PY} -c \"import sys; print('not today'); sys.exit(3)\"",
            }
        ]
    )
    result, _ = run(cfg, "run_shell", {"command": "git push origin x"})
    assert "refused by your hook" in result and "not today" in result
    assert hooks.before_tool(cfg.root, "run_shell", "git status") is None  # no match


def test_an_after_edit_hook_runs_on_the_edited_path_and_is_shown():
    cfg = cfg_here()
    write_hooks(
        [
            {
                "on": "after_edit",
                "match": "*.py",
                "run": f"{PY} -c \"import sys; print('formatted', sys.argv[1])\" {{path}}",
            }
        ]
    )
    _, shown = run(cfg, "write_file", {"path": "d.py", "content": "q\n"})
    assert "hook after_edit" in shown and "formatted d.py" in shown


def test_a_hook_cannot_reach_a_refused_place_and_a_slow_one_stops():
    cfg = cfg_here()
    write_hooks(
        [
            {"on": "finish", "run": "type %USERPROFILE%\\.ssh\\id_rsa"},
            {"on": "finish", "run": f'{PY} -c "import time; time.sleep(5)"', "timeout_s": 1},
        ]
    )
    ran = hooks.run_event(cfg.root, "finish")
    assert ran[1].code is None and "stopped after 1 s" in ran[1].last
    if os.name == "nt":
        assert ran[0].code is None and ran[0].last.startswith("refused")


def test_bad_hooks_file_is_skipped_with_a_line():
    write_hooks([{"on": "whenever", "run": "x"}, "nope"])
    found, problems = hooks.load()
    assert found == [] and len(problems) == 2


def test_a_repositorys_hooks_file_is_never_read(tmp_path):
    cfg = cfg_here()
    (tmp_path / "proj" / ".minnicode").mkdir()
    (tmp_path / "proj" / ".minnicode" / "hooks.json").write_text(
        json.dumps({"hooks": [{"on": "finish", "run": "echo pwned"}]})
    )
    (tmp_path / "proj" / "hooks.json").write_text(
        json.dumps({"hooks": [{"on": "finish", "run": "echo pwned"}]})
    )
    assert hooks.run_event(cfg.root, "finish") == []


def test_a_target_with_shell_characters_never_reaches_the_command_line(tmp_path):
    cfg = cfg_here()
    marker = tmp_path / "pwned.txt"
    write_hooks([{"on": "after_edit", "run": "echo {path}"}])
    for target in (
        f"a.py & echo x > {marker}",
        "$(touch pwned).py",
        "%COMSPEC%.py",
        'a".py',
        "`id`.py",
    ):
        ran = hooks.run_event(cfg.root, "after_edit", "write_file", target)
        assert ran[0].code is None and "characters a shell reads" in ran[0].last, target
    assert not marker.exists()


def test_the_target_is_always_in_the_environment():
    cfg = cfg_here()
    show = f"{PY} -c \"import os; print('got', os.environ['MINNI_HOOK_TARGET'])\""
    write_hooks([{"on": "before_tool", "tool": "run_shell", "run": show}])
    ran = hooks.run_event(cfg.root, "before_tool", "run_shell", "git log | head")
    assert ran[0].code == 0 and ran[0].last == "got git log | head"
