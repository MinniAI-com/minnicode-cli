"""The bare word "issue", said about a racing game's track, loaded GitHub's tool list."""

# The session's tests are split by what each one protects; the rest:
#  tests/engine/test_kimiracers_walk.py, tests/memory/test_kimiracers_walk.py,
#  tests/tools/test_kimiracers_walk.py

from minni_code.mcp import github
from minni_code.memory import loader as memory_loader
from tests.cases import each_case


def test_the_bare_word_issue_does_not_load_githubs_tools():
    def check(said, loads):
        hit = memory_loader._word_hit(tuple(github.ENTRY["triggers"]), said)
        assert hit is loads, said

    each_case(
        check,
        "said, loads",
        [
            ("Theres a big issue, the track is blue and not coloured", False),
            ("the actions a player can take", False),
            ("open an issue for this bug", True),
            ("look at the github issues", True),
            ("make a pull request", True),
            ("check the GitHub Actions run", True),
        ],
    )
