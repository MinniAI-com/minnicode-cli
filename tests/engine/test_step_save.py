"""Save after each step: a turn's finished rounds are on disk before the next
model call, flagged as interrupted until the turn ends, and a resume says where it stopped."""

import io

from rich.console import Console

from minni_code.core import config as config_module
from minni_code.engine import session_life


def test_a_resume_of_an_interrupted_session_says_where_it_stopped(tmp_path, monkeypatch):
    monkeypatch.setenv("MINNI_NVIDIA_API_KEY", "test-key")
    buf = io.StringIO()
    cfg = config_module.Config(provider="nvidia", model=None, root=str(tmp_path))
    resume = {
        "id": "20261026-120000-abcd1234",
        "messages": [],
        "usage": {},
        "turns": 1,
        "interrupted_at_step": 7,
    }
    state, _ = session_life.start_session(cfg, Console(file=buf, width=120), None, resume=resume)
    try:
        assert "The last turn stopped part way, at step 7." in buf.getvalue()
    finally:
        session_life.end_session(state)
