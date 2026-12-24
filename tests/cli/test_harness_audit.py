"""The harness audit fixes: run_tests offered only with a test command, pytest through run_shell
condensed, /review sees new files, /remember kind with a colon, the cost script's call count,
removed provider keys dropped from the user config."""

# The audit's tests are split by what each one protects; the rest:
#  tests/core/test_harness_audit.py, tests/engine/test_harness_audit.py,
#  tests/memory/test_harness_audit.py, tests/repo/test_harness_audit.py,
#  tests/support/test_harness_audit.py, tests/tools/test_harness_audit.py

import io

from rich.console import Console

from minni_code.cli.commands import SessionState, _session_diff, handle_command
from minni_code.core.config import Config
from minni_code.engine import agent
from minni_code.engine.history import FileHistory
from minni_code.memory import memorydir
from minni_code.safety import AutoApprove


def _cfg(root, **kw) -> Config:
    base = dict(
        provider="nvidia",
        model=None,
        root=str(root),
        user_memory_path=str(root / "no-user-memory.md"),
    )
    base.update(kw)
    return Config(**base)


def _state(cfg, history=None):
    console = Console(file=io.StringIO(), force_terminal=False, width=200)
    return SessionState(
        console=console,
        cfg=cfg,
        client=None,
        auto=AutoApprove(),
        messages=[{"role": "system", "content": "s"}],
        session_usage={"input_tokens": 0, "output_tokens": 0},
        history=history or FileHistory(),
    )


# --- /review sees the files this session created -------------------------------------------


def test_review_prompt_uses_the_session_diff_with_new_files(tmp_path):
    cfg = _cfg(tmp_path)
    history = FileHistory()
    history.snapshot(str(tmp_path), "game.py")  # a file that did not exist yet
    (tmp_path / "game.py").write_text("def play():\n    return 7\n", encoding="utf-8")
    state = _state(cfg, history=history)

    diff = _session_diff(state, None)
    prompt = agent.review_prompt(cfg, diff=diff)

    assert prompt is not None
    assert "+def play():" in prompt
    assert "+    return 7" in prompt


# --- /remember kind with a colon --------------------------------------------------------------


def test_remember_rule_with_colon_is_the_kind_form(tmp_path):
    cfg = _cfg(tmp_path)
    state = _state(cfg)

    handle_command("/remember rule: always run python -m pytest -q", state)

    text = (tmp_path / "MINNI.md").read_text(encoding="utf-8")
    assert "- always run python -m pytest -q" in text
    assert memorydir.list_memories(str(tmp_path)) == []
    assert "python -m pytest -q" in cfg.auto_approve_commands


def test_remember_other_slug_with_colon_still_names_a_memory(tmp_path):
    cfg = _cfg(tmp_path)
    state = _state(cfg)

    handle_command("/remember deploy-steps: run the release script first", state)

    assert not (tmp_path / "MINNI.md").exists()
    names = [m["name"] for m in memorydir.list_memories(str(tmp_path))]
    assert names == ["deploy-steps"]
