"""What MinniCode says auto mode asks for is what it asks for (the banner and /help used to say
"git push and PRs still ask", while auto mode asks only for a pull request or a merge)."""

import inspect
import io
import re
from pathlib import Path

from rich.console import Console

from minni_code import safety
from minni_code.cli import commands
from minni_code.cli import input as input_mod
from minni_code.engine import agent


def test_auto_mode_runs_a_push_unasked_and_asks_for_a_pr_or_a_merge(tmp_path):
    root = str(tmp_path)
    assert safety.auto_mode_asks(root, "git_push", {}) is None
    assert safety.auto_mode_asks(root, "run_shell", {"command": "git push origin main"}) is None
    assert safety.auto_mode_asks(root, "pr_create", {})
    assert safety.auto_mode_asks(root, "run_shell", {"command": "gh pr merge 3"})
    assert safety.auto_mode_asks(root, "run_shell", {"command": "git merge feature"})


def test_no_message_says_a_push_still_asks_in_auto_mode():
    texts = [
        inspect.getsource(agent),
        commands.SHORT_HELP,
        inspect.getsource(commands),
        str(input_mod.__dict__),
    ]
    for text in texts:
        assert "git push and PRs still ask" not in text
        assert "push/PR still ask" not in text
    # The startup line no longer says it; /auto still does.
    assert commands.AUTO_WHY.count("pull requests, merges and a few risky steps still ask") == 1


def test_every_place_says_a_few_risky_steps_ask_too(tmp_path):
    """Printing a saved sign-in asks in auto mode, and so does a startup file: "except pull
    requests and merges" was false in the terminal, Desktop and README."""
    root = Path(__file__).resolve().parents[2]
    places = [root / "README.md", *(root / "docs").glob("*.md")]
    places += (root / "src").rglob("*.py")
    places += (root / "src/minni_code/memory/OnDemandMemory").glob("*.md")
    old = re.compile(r"(except|but|only (for|before)) pull requests and\W+merges", re.IGNORECASE)
    said = [p.name for p in places if old.search(" ".join(p.read_text("utf-8").split()))]
    assert said == []
    assert safety.auto_mode_asks(str(tmp_path), "write_file", {"path": "~/.zshrc"})
    auto = safety.AutoApprove(root=str(tmp_path), non_interactive=True)
    auto.auto_mode = True
    quiet = Console(file=io.StringIO())
    for command, runs in (("gh auth token", False), ("git status", True)):
        asked = safety.confirm_action(quiet, "run_shell", {"command": command}, "", auto)
        assert asked is runs, command
