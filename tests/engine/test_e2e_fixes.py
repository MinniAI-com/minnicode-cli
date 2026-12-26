"""Bugs found driving the interactive session end to end."""

# The end-to-end walk's tests are split by what each one protects; the rest:
#  tests/cli/test_e2e_fixes.py, tests/llm/test_e2e_fixes.py, tests/tools/test_e2e_fixes.py

import io

from rich.console import Console

from minni_code.core.config import Config
from minni_code.engine import agent as agent_mod
from minni_code.engine import session_life


# 2. The banner blamed a --allow-shell flag nobody passed.
def test_banner_names_auto_approve_all_not_the_flag(repo, monkeypatch):
    buf = io.StringIO()
    console = Console(file=buf, force_terminal=False, width=200)
    cfg = Config(provider="openrouter", model=None, root=str(repo), auto_approve_all=True)

    class _Client:
        def turn(self, *a, **k):
            return {"message": {"role": "assistant", "content": "ok"}, "usage": {}}

    monkeypatch.setattr(session_life, "make_client", lambda cfg, counter: _Client())
    monkeypatch.setattr(session_life, "run_turn", lambda *a, **k: True)
    monkeypatch.setattr(agent_mod.ui, "ReplayConsole", lambda **k: console)
    session_life.run_session(cfg, one_shot="hi", save_sessions=False)
    out = buf.getvalue()
    assert "auto_approve_all: every tool runs without asking." in out
    assert "--allow-shell" not in out
