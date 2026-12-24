"""A session's title from its saved messages (engine/transcript.py)."""

from minni_code.engine import agent, transcript
from minni_code.memory import loader

ENV = {"role": "user", "content": f"{loader.ENV_START}\nprovider: x\n{loader.ENV_END}"}


def test_user_title_is_the_first_real_message_cut_to_60():
    assert transcript.user_title(ENV["content"]) == ""
    assert transcript.user_title(agent.TEST_NUDGE) == ""
    assert transcript.user_title("  fix   the\nlogin bug ") == "fix the login bug"
    assert len(transcript.user_title("x" * 200)) == 60
